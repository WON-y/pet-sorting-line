"""웹캠(또는 녹화 영상) → 도착 감지 → 촬영 → 판정을 묶은 실제 비전 경로 (app/line.py가 사용).

모의 실행용 같은 모양의 클래스는 app/mock.py의 MockVision이다. 두 클래스는 같은 메서드를 가진다:
  grab(belt_moving)     새 프레임을 읽고 Detection을 돌려준다
  capture()             (전체 사진, 병 사진, 박스) — PIL 이미지, 레터박스 전
  classify(bottle)      (4클래스, 신뢰도, 세부) — 세부: 색·라벨 모델 각각의 결과
  preview_jpeg(text)    대시보드 실시간 화면용 JPEG (판정 구역·박스 표시)
  set_baseline(moving) / set_roi(roi) / set_mask_view(on) / info()   moving=True면 여러 장 기준 (벨트가 돌 때)
OpenCV·ultralytics는 이 파일을 쓸 때만 필요하다 (requirements-hw.txt).
"""
from __future__ import annotations

import logging
import time

from PIL import Image

from .classifier import load_classifier, model_status
from .detect import ArrivalDetector, Detection
from .preprocess import bottle_image

log = logging.getLogger(__name__)
PREVIEW_WIDTH = 960      # 대시보드로 보내는 미리보기 폭 (전송량을 줄이려고 줄임)


class CameraVision:
    lost = False         # 웹캠 끊김 (다시 여는 중). PhoneVision은 이 값을 쓰지 않는다

    def __init__(self, vcfg: dict, video_file: str | None = None):
        import cv2

        self.cv2 = cv2
        self.vcfg = vcfg
        self.source = video_file or vcfg.get("video_file") or int(vcfg.get("camera_index", 0))
        self.is_file = isinstance(self.source, str)
        # 웹캠이 잠깐 끊겨도(USB 전원·허브 문제) 앱이 꺼지지 않게: 연속 실패하면 끊김으로 보고 주기적으로 다시 연다
        self.reconnect_fail_frames = int(vcfg.get("reconnect_fail_frames", 10))
        self.reconnect_interval_s = float(vcfg.get("reconnect_interval_ms", 3000)) / 1000
        self._fails, self._next_reopen = 0, 0.0
        self.cap = self._open()
        if not self.cap.isOpened():          # 시작할 때는 바로 알린다 (번호가 틀렸을 때 등)
            raise RuntimeError(f"영상을 열 수 없습니다: {self.source}")
        self.frame_period = 1.0 / (self.cap.get(cv2.CAP_PROP_FPS) or 30) if self.is_file else 0.0
        self._next_frame_at = 0.0
        self.detector = ArrivalDetector.from_config(vcfg)
        self.show_mask = False
        self.frame = None
        self.det = Detection("NO_BASELINE")
        self._clf = None
        self._read()
        log.info("영상 입력: %s, %sx%s", self.source, *self.size())

    def _open(self):
        """영상을 연다. 웹캠이면 해상도·노출 설정까지 (다시 열 때도 같은 설정)."""
        cv2 = self.cv2
        # 백엔드는 바꾸지 않는다: 윈도우는 백엔드마다 카메라 번호가 달라서 (MSMF 1번 = DirectShow 0번 등)
        # CAP_DSHOW로 열면 camera_index가 다른 카메라를 가리킬 수 있다 (2026-11-29 실제로 내장 카메라가 열림).
        cap = cv2.VideoCapture(self.source)
        if cap.isOpened() and not self.is_file:
            w, h = self.vcfg.get("camera_size", [1920, 1080])
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
            self.cap = cap
            self._lock_camera(self.vcfg)
        return cap

    def _lock_camera(self, vcfg: dict) -> None:
        """자동 노출·화이트밸런스를 끈다. 웹캠이 지원하지 않으면 경고만 하고 계속 (감지 정확도만 떨어짐).

        자동 노출이 바뀌면 빈 벨트 기준 사진과 화면 전체 밝기가 달라져 '달라진 부분'이 늘어난다.
        윈도우 기본 백엔드(MSMF)에서 노출은 되고 화이트밸런스는 안 되는 웹캠이 많다 (2026-11-29 USB Camera).
        읽은 값(get)은 믿을 수 없어서 set 성공 여부만 본다. 바뀐 값은 웹캠 드라이버에 남을 수 있다.
        """
        cv2 = self.cv2
        if vcfg.get("lock_exposure", False):
            exposure = float(vcfg.get("exposure", -3))
            ok = self.cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25)   # 0.25 = 수동 (0.75 = 자동)
            ok = self.cap.set(cv2.CAP_PROP_EXPOSURE, exposure) and ok
            if ok:
                log.info("웹캠 노출 고정: %s", exposure)
            else:
                log.warning("웹캠이 노출 고정을 지원하지 않습니다 (자동 노출로 계속)")
        if vcfg.get("lock_wb", False):
            if self.cap.set(cv2.CAP_PROP_AUTO_WB, 0):
                log.info("웹캠 화이트밸런스 고정 (지금 값 유지)")
            else:
                log.warning("웹캠이 화이트밸런스 고정을 지원하지 않습니다 (자동으로 계속)")

    # ---- 입력 ----
    def _read(self) -> None:
        ok, frame = self.cap.read()
        if not ok and self.is_file:                     # 영상 끝 → 처음부터 다시
            self.cap.set(self.cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = self.cap.read()
        if not ok:
            raise RuntimeError("영상 프레임을 읽지 못했습니다")
        self.frame = frame

    def _read_live(self) -> bool:
        """웹캠 한 장. 실패해도 예외 없이 False (마지막 화면 유지).

        reconnect_fail_frames번 연속 실패하면 끊김(lost)으로 보고, reconnect_interval_ms마다 웹캠을 다시 연다.
        다시 여는 동안(1~2초) 이 루프가 잠깐 멈출 수 있다. 정지 경로가 아니므로 괜찮다 (안전 정지는 우노).
        """
        ok, frame = self.cap.read()
        if ok and frame is not None:
            if self.lost:
                log.warning("웹캠 다시 연결됨")
            self.frame, self.lost, self._fails = frame, False, 0
            return True
        self._fails += 1
        if not self.lost and self._fails >= self.reconnect_fail_frames:
            self.lost = True
            log.warning("웹캠 끊김: %s번 연속 못 읽음 → %.0f초마다 다시 엶 (USB 연결 확인)",
                        self._fails, self.reconnect_interval_s)
        if self.lost and time.monotonic() >= self._next_reopen:
            self._next_reopen = time.monotonic() + self.reconnect_interval_s
            try:
                self.cap.release()
            except Exception:  # noqa: BLE001  (이미 망가진 장치)
                pass
            self.cap = self._open()
        return False

    def size(self) -> tuple[int, int]:
        h, w = self.frame.shape[:2]
        return w, h

    def grab(self, belt_moving: bool = True) -> Detection:
        """녹화 영상은 벨트가 멈추면 영상도 멈춘다 (실제 벨트처럼 보이게).

        웹캠을 못 읽은 프레임은 감지하지 않고, 도착·비었음 신호도 내지 않는다 (마지막 상태만 보여 줌).
        """
        if not self.is_file:
            if not self._read_live():
                return Detection(self.det.status, self.det.box)
        elif belt_moving and time.monotonic() >= self._next_frame_at:
            self._next_frame_at = time.monotonic() + self.frame_period
            self._read()
        self.det = self.detector.update(self.frame)
        return self.det

    # ---- 설정 ----
    def set_baseline(self, moving: bool = False) -> None:
        """빈 벨트 기준. 벨트가 돌면 여러 장(vision.detect.baseline_s 동안), 멈춰 있으면 지금 화면 1장."""
        if moving:
            d = self.vcfg.get("detect", {})
            self.detector.start_learning(d.get("baseline_s", 20), d.get("baseline_frames", 60), d.get("verify_s", 10))
        else:
            self.detector.set_baseline(self.frame)

    def set_roi(self, roi) -> None:
        if roi:
            w, h = self.size()
            x1, y1, x2, y2 = (int(v) for v in roi)
            x1, x2 = sorted((max(0, min(w, x1)), max(0, min(w, x2))))
            y1, y2 = sorted((max(0, min(h, y1)), max(0, min(h, y2))))
            if x2 - x1 < 20 or y2 - y1 < 20:
                raise ValueError("판정 구역이 너무 작습니다")
            roi = [x1, y1, x2, y2]
        self.detector.set_roi(roi)

    def set_line(self, x) -> None:
        """판정선 위치 (화면 x). None이면 판정 구역 가운데."""
        if x is not None:
            w, _h = self.size()
            x = int(x)
            if not 0 <= x < w:
                raise ValueError("판정선이 화면 밖입니다")
        self.detector.set_line(x)

    def set_mask_view(self, on: bool) -> None:
        """대시보드 실시간 화면에 차이(mask)를 보여 줄지 (디버그용)."""
        self.show_mask = bool(on)

    def info(self) -> dict:
        w, h = self.size()
        return {"source": str(self.source), "mock": False, "width": w, "height": h,
                "roi": self.detector.roi, "baseline": self.detector.baseline is not None,
                "learning": self.detector.learning_info(), "baseline_check": self.detector.check,
                "detect": self.det.status, "box": self.det.box, "model": model_status(self.vcfg),
                "mask": self.show_mask, "camera": "lost" if self.lost else "ok",
                "trigger": self.detector.trigger,
                "line_x": self.detector.effective_line_x(w) if self.detector.trigger == "line" else None,
                "line_set": self.detector.line_x is not None}

    # ---- 촬영·판정 ----
    def capture(self) -> tuple[Image.Image, Image.Image, tuple | None]:
        if self.lost:                      # 끊긴 동안의 옛 화면으로 판정하지 않는다 → app이 재검사(RE)로 처리
            raise RuntimeError("웹캠이 끊겨 촬영할 수 없습니다")
        full = Image.fromarray(self.cv2.cvtColor(self.frame, self.cv2.COLOR_BGR2RGB))
        box = self.det.box
        bottle = bottle_image(full, box, self.detector.roi, self.vcfg.get("crop_mode", "box"),
                              self.vcfg.get("crop_margin", 0.2))
        return full, bottle, box

    def explain(self, bottle: Image.Image, detail: dict | None = None) -> Image.Image | None:
        """Grad-CAM 그림 (판정 뒤 별도 스레드에서 부름). 판정기가 없거나 지원 안 하면 None."""
        clf = self._clf
        return clf.explain(bottle, detail) if clf is not None and hasattr(clf, "explain") else None

    def classify(self, bottle: Image.Image) -> tuple[str, float, dict]:
        if self._clf is None:   # 처음 판정할 때 불러온다. 가중치가 없으면 예외 → app이 재검사(RE)로 처리
            self._clf = load_classifier(self.vcfg)
        return self._clf.predict_image(bottle)

    def preview_jpeg(self, text: str = "") -> bytes:
        cv2 = self.cv2
        if self.lost:
            text = "camera: DISCONNECTED (reconnecting, check USB) | " + text
        show = self.frame.copy()
        roi = self.detector.roi
        if self.show_mask:
            self._draw_mask(show)
        if roi:
            cv2.rectangle(show, (roi[0], roi[1]), (roi[2], roi[3]), (0, 255, 255), 3)
        if self.detector.trigger == "line":                 # 판정선 (분홍 세로선)
            lx = self.detector.effective_line_x(show.shape[1])
            y1, y2 = (roi[1], roi[3]) if roi else (0, show.shape[0])
            cv2.line(show, (lx, y1), (lx, y2), (255, 0, 255), 3)
        if self.det.box:
            x, y, w, h = self.det.box
            color = (0, 255, 0) if self.det.status == "INSIDE" else (255, 200, 0)
            cv2.rectangle(show, (x, y), (x + w, y + h), color, 3)
            if self.detector.trigger == "line":             # 박스 중심 (이 점이 선을 넘으면 판정)
                cv2.circle(show, (x + w // 2, y + h // 2), 8, color, -1)
        scale = PREVIEW_WIDTH / show.shape[1]
        if scale < 1:
            show = cv2.resize(show, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        if text:
            cv2.putText(show, text, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 4)
            cv2.putText(show, text, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
        ok, buf = cv2.imencode(".jpg", show, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return buf.tobytes() if ok else b""

    def _draw_mask(self, show) -> None:
        """판정 구역 자리에 mask를 그린다: 검정 = 기준과 같음, 흰색 = 달라진 픽셀, 파란 테두리 = 벨트 띠로 뺀 덩어리."""
        cv2 = self.cv2
        mask = self.detector.last_mask
        if mask is None:
            return
        x1, y1 = self.detector.roi_origin()
        h, w = mask.shape
        show[y1:y1 + h, x1:x1 + w] = cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)
        for x, y, bw, bh in self.detector.last_excluded:
            cv2.rectangle(show, (x, y), (x + bw, y + bh), (255, 80, 0), 3)

    def close(self) -> None:
        self.cap.release()
