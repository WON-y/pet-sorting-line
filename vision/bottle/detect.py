"""웹캠 병 도착 감지 (docs/spec/modes_and_states.md 5절).

빈 벨트 기준 사진과 지금 화면을 비교해, 판정 구역 안에 물체가 '완전히' 들어왔는지 본다.
- 완전히 들어온 상태가 `stable_frames` 이상 이어지는 동안 arrived (그 프레임으로 판정)
- 구역이 `clear_frames` 이상 비어 있는 동안 cleared (다음 병을 받을 준비)
두 값은 '지금 그런 상태인가'를 매 프레임 알려 준다. 한 병을 한 번만 판정하는 일은 app 상태 머신이 맡는다.

빈 벨트 기준은 두 가지:
- 여러 장 (벨트가 돌 때, 기본): `baseline_s` 동안 `baseline_frames`장을 모아 자리마다 중앙값(평균 모습)과
  허용치(그 자리가 원래 흔들린 정도 + `tol_extra`, 최소 `tol_min`)를 만든다. 벨트 반사·이음매가 지나가도
  병으로 보지 않는다. 그 뒤 `verify_s` 동안 빈 벨트를 보며 오감지를 세어 결과(check)를 남긴다.
- 1장 (벨트가 멈춰 있을 때): 그 화면 1장과 비교, 모든 자리에 `diff_thresh` 하나.

감지 순서 (ArrivalDetector.analyze):
1. 판정 구역을 회색·흐림 처리 → 전체 밝기를 기준에 맞춤 → 기준과 차이가 허용치(tol 또는 diff_thresh) 넘는 픽셀 = mask
2. 작은 점 지우기(open) → 투명 병 조각을 합치려고 넓히기(dilate) → 덩어리(윤곽) 찾기
3. 덩어리 고르기 (select_blobs): 너무 작은 것(min_area_frac 미만)과, 구역 폭의 max_blob_width_frac 이상인
   가로로 긴 띠(벨트 표면·이음매가 통째로 '달라짐'으로 잡히는 것)는 뺀다
4. 남은 덩어리를 모두 감싸는 박스 = 병 → 도착 판단 (trigger)
   - "line" (2026-12 기본): 박스 **중심**이 판정선(세로선)을 넘었는가 (line_status).
     line_need_tail(기본 켬, 2026-12-05)이면 박스가 들어오는 쪽 구역 가장자리에서 edge_margin 넘게 떨어져야 판정
     (tail_in. 병 뒤쪽이 화면 밖인데 입구만 보고 판정하는 것을 막음). 끄면 구역보다 큰 병도 판정
   - "box" (예전): 박스가 구역 가장자리에서 떨어져 완전히 들어왔는가 (box_inside, edge_axis 방향만)

2026-11-29 변경
- edge_axis (기본 "x"): 벨트가 화면 가로로 흐르므로 좌우 가장자리만 검사한다.
  병이 벨트보다 길어 비스듬히 놓여 위아래 가장자리에 닿아도 '완전히 들어옴'이 된다. 예전 동작은 "xy".
- max_blob_width_frac (기본 0.9): 벨트 띠 무시. 1.01 이상이면 끈 것과 같다.
- diff_thresh 기본 40 → 60 (1장 기준일 때만 쓴다).
- 디버그용 last_mask(차이 픽셀), last_excluded(벨트 띠로 뺀 덩어리)를 남긴다 → 대시보드 mask 화면.

정지 경로가 아니다 (안전 정지는 우노·센서·전선).
OpenCV·numpy는 ArrivalDetector를 쓸 때만 import 한다 (모의 실행·CI를 가볍게).
"""
from __future__ import annotations

import time
from dataclasses import dataclass

Box = tuple[int, int, int, int]   # x, y, w, h (화면 좌표)
EDGE_AXES = ("x", "y", "xy")
TRIGGERS = ("line", "box")


@dataclass
class Detection:
    status: str            # NO_BASELINE, LEARNING, EMPTY, EDGE(가장자리에 걸침, box), APPROACH(판정선 전, line), INSIDE
    box: Box | None = None
    arrived: bool = False  # 완전히 들어온 상태가 충분히 이어짐
    cleared: bool = False  # 빈 상태가 충분히 이어짐


class StreakCounter:
    """INSIDE·EMPTY 연속 프레임 수를 세서 도착·비었음을 알려 준다 (하드웨어 없이 시험 가능)."""

    def __init__(self, stable_frames: int = 5, clear_frames: int = 10):
        self.stable_frames, self.clear_frames = stable_frames, clear_frames
        self.inside = self.empty = 0

    def reset(self) -> None:
        self.inside = self.empty = 0

    def update(self, status: str, box: Box | None = None) -> Detection:
        self.inside = self.inside + 1 if status == "INSIDE" else 0
        self.empty = self.empty + 1 if status == "EMPTY" else 0
        return Detection(status, box, arrived=self.inside >= self.stable_frames,
                         cleared=self.empty >= self.clear_frames)


def box_inside(box: Box, roi: Box, edge_margin: int, edge_axis: str = "xy") -> bool:
    """box가 roi(x, y, w, h) 가장자리에서 edge_margin 이상 떨어져 안에 있는가.

    edge_axis: "x"는 좌우 가장자리만, "y"는 위아래만, "xy"는 네 방향 모두 검사한다.
    """
    if edge_axis not in EDGE_AXES:
        raise ValueError(f"edge_axis는 {EDGE_AXES} 중 하나: {edge_axis!r}")
    x, y, w, h = box
    rx, ry, rw, rh = roi
    ok_x = x - rx > edge_margin and rx + rw - (x + w) > edge_margin
    ok_y = y - ry > edge_margin and ry + rh - (y + h) > edge_margin
    return (edge_axis == "y" or ok_x) and (edge_axis == "x" or ok_y)


def line_status(cx: float, line_x: float, tol: float, start_side: int | None) -> tuple[str, int | None]:
    """판정선 방식: 박스 중심 cx가 세로선 line_x를 넘었는가 (벨트 방향과 상관없음).

    start_side: 물체가 처음 보였을 때 중심이 선의 어느 쪽이었나 (-1 왼쪽, +1 오른쪽, None 아직 모름).
    - 중심이 선에서 tol 픽셀 안이면 INSIDE (선 위에 있음)
    - 처음 보인 쪽의 반대편으로 넘어갔으면 INSIDE (빨리 지나가 선 근처 프레임을 놓쳐도 됨)
    - 아니면 APPROACH (선으로 오는 중)
    돌려주는 값: (상태, 갱신한 start_side)
    """
    d = cx - line_x
    if abs(d) <= tol:
        return "INSIDE", start_side
    side = 1 if d > 0 else -1
    if start_side is None:
        return "APPROACH", side
    return ("INSIDE" if side != start_side else "APPROACH"), start_side


def tail_in(local: Box, roi_w: int, start_side: int | None, edge_margin: int) -> bool:
    """판정선 방식 보완: 병 뒤끝이 들어오는 쪽 구역 가장자리에서 edge_margin 넘게 떨어졌는가.

    local은 구역 좌표 박스. start_side -1(왼쪽에서 옴)이면 왼쪽 가장자리, +1이면 오른쪽 가장자리를 본다.
    처음 보인 쪽을 모르면(선 위에서 처음 보임 = 가장자리로 들어온 것이 아님) 검사하지 않는다.
    2026-12-05: 병 뒤쪽이 화면 밖인데 입구 쪽만 보고 판정하던 문제 (판정 사진 030~050).
    """
    x, _, w, _ = local
    if start_side == -1:
        return x > edge_margin
    if start_side == 1:
        return roi_w - (x + w) > edge_margin
    return True


def is_belt_band(rect: Box, roi_w: int, max_blob_width_frac: float) -> bool:
    """구역 폭의 max_blob_width_frac 이상이고 가로로 긴 덩어리 = 벨트 띠로 본다."""
    _, _, w, h = rect
    return w >= max_blob_width_frac * roi_w and w > h


def select_blobs(rects: list[Box], areas: list[float], roi_w: int, roi_h: int, min_area_frac: float,
                 max_blob_width_frac: float) -> tuple[Box | None, list[Box]]:
    """덩어리(구역 좌표 박스·넓이) → (남은 덩어리를 모두 감싸는 박스 또는 None, 벨트 띠로 뺀 박스들).

    투명 병은 여러 조각으로 잡히므로 남은 조각을 모두 감싼 박스를 병 하나로 본다.
    """
    keep: list[Box] = []
    band: list[Box] = []
    for rect, area in zip(rects, areas, strict=True):
        if area < min_area_frac * roi_w * roi_h:
            continue
        (band if is_belt_band(rect, roi_w, max_blob_width_frac) else keep).append(rect)
    if not keep:
        return None, band
    x1 = min(r[0] for r in keep)
    y1 = min(r[1] for r in keep)
    x2 = max(r[0] + r[2] for r in keep)
    y2 = max(r[1] + r[3] for r in keep)
    return (x1, y1, x2 - x1, y2 - y1), band


# 자리별 허용치: 모은 사진(물체가 찍힌 사진은 뺀 뒤)에서 그 자리가 흔들린 최대값.
# 2026-11-28 빈 벨트 사진 370장 시험 (짝수로 만들고 홀수 185장으로 확인, tol_extra 10):
#   95% → 반사 구간(전체의 약 10%)을 버려 오감지 9~10장 / 99% → 오감지 1장 / 100% → 오감지 0장,
#   밝기 +30짜리 옅은 물체 37/37 감지. (1장 기준 diff_thresh 40: 오감지 15장, +30 물체 5/37)
TOL_PERCENTILE = 100
# 모으는 동안 확실한 물체(손·병)가 찍힌 사진은 허용치 계산에서 뺀다: 중앙값과 OUTLIER_DIFF 넘게 다른
# 덩어리가 있는 사진. 그냥 두면 그 자리의 허용치가 커져 나중에 거기 온 병을 놓친다.
# 시험 당시 diff_thresh 40 × 2 = 80. diff_thresh(1장 기준용)를 60으로 올려도 이 값은 그대로 둔다.
OUTLIER_DIFF = 80


class ArrivalDetector:
    """OpenCV 프레임(BGR)을 받아 Detection을 돌려준다. roi는 [x1, y1, x2, y2] 또는 None(화면 전체)."""

    def __init__(self, roi=None, diff_thresh: int = 60, min_area_frac: float = 0.03, edge_margin: int = 10,
                 stable_frames: int = 5, clear_frames: int = 10, tol_extra: int = 10, tol_min: int = 25,
                 edge_axis: str = "x", max_blob_width_frac: float = 0.9, trigger: str = "line",
                 line_x: int | None = None, line_tol: int = 40, line_need_tail: bool = True):
        import cv2  # noqa: F401  (없으면 여기서 바로 알 수 있게)

        if edge_axis not in EDGE_AXES:
            raise ValueError(f"vision.detect.edge_axis는 {EDGE_AXES} 중 하나: {edge_axis!r}")
        if trigger not in TRIGGERS:
            raise ValueError(f"vision.detect.trigger는 {TRIGGERS} 중 하나: {trigger!r}")
        self.trigger, self.line_x, self.line_tol = trigger, (int(line_x) if line_x is not None else None), line_tol
        self.line_need_tail = bool(line_need_tail)   # 판정선 방식: 병 뒤끝이 구역에 다 들어와야 판정
        self._side: int | None = None      # 판정선 방식: 지금 물체가 처음 보인 쪽
        self.roi = list(roi) if roi else None
        self.diff_thresh, self.min_area_frac, self.edge_margin = diff_thresh, min_area_frac, edge_margin
        self.tol_extra, self.tol_min = tol_extra, tol_min
        self.edge_axis, self.max_blob_width_frac = edge_axis, max_blob_width_frac
        self.counter = StreakCounter(stable_frames, clear_frames)
        self.baseline = None
        self.tol = None               # 자리별 허용치 (여러 장 기준일 때). None이면 diff_thresh 하나
        self.learn: dict | None = None   # 여러 장 기준을 만드는 중
        self.check: dict | None = None   # 마지막으로 만든 기준의 확인 결과
        self.last_mask = None                 # 디버그 화면용: 차이로 잡힌 픽셀 (구역 크기, 넓히기 전)
        self.last_excluded: list[Box] = []    # 디버그 화면용: 벨트 띠로 뺀 덩어리 (화면 좌표)

    @classmethod
    def from_config(cls, vcfg: dict) -> ArrivalDetector:
        """settings.yaml vision 값으로 만든다 (기본값은 docs/spec/config.md와 같게)."""
        d = vcfg.get("detect", {})
        return cls(vcfg.get("roi"), d.get("diff_thresh", 60), d.get("min_area_frac", 0.03), d.get("edge_margin", 10),
                   d.get("stable_frames", 5), d.get("clear_frames", 10), d.get("tol_extra", 10), d.get("tol_min", 25),
                   d.get("edge_axis", "x"), d.get("max_blob_width_frac", 0.9), d.get("trigger", "line"),
                   d.get("line_x"), d.get("line_tol", 40), d.get("line_need_tail", True))

    # ---- 설정 ----
    def set_roi(self, roi) -> None:
        self.roi = list(roi) if roi else None
        self.baseline = self.tol = self.learn = self.check = None   # 구역이 바뀌면 기준을 다시 만들어야 한다
        self.last_mask, self.last_excluded = None, []
        self.counter.reset()

    def set_line(self, x: int | None) -> None:
        """판정선 위치 (화면 x 좌표). None이면 판정 구역(없으면 화면) 가운데. 기준 사진은 다시 안 만들어도 된다."""
        self.line_x = int(x) if x is not None else None
        self._side = None
        self.counter.reset()

    def effective_line_x(self, frame_w: int) -> int:
        if self.line_x is not None:
            return self.line_x
        return (self.roi[0] + self.roi[2]) // 2 if self.roi else frame_w // 2

    def set_baseline(self, frame_bgr) -> None:
        """1장 기준 (벨트가 멈춰 있을 때)."""
        self.baseline, self.tol, self.learn = self._gray(self._region(frame_bgr)), None, None
        self.check = {"kind": "single"}
        self.counter.reset()

    def start_learning(self, collect_s: float = 20, frames: int = 60, verify_s: float = 10,
                       now: float | None = None) -> None:
        """여러 장 기준 만들기 시작 (빈 벨트가 돌고 있을 때). 이후 update()에 들어오는 프레임으로 진행한다."""
        now = time.monotonic() if now is None else now
        self.learn = {"phase": "collect", "start": now, "until": now + collect_s, "every": collect_s / max(1, frames),
                      "next": now, "frames": [], "verify_s": verify_s, "checked": 0, "false": 0}
        self.counter.reset()

    def learning_info(self, now: float | None = None) -> dict | None:
        if not self.learn:
            return None
        now = time.monotonic() if now is None else now
        return {"phase": self.learn["phase"], "left_s": round(max(0.0, self.learn["until"] - now), 1),
                "frames": len(self.learn["frames"])}

    # ---- 내부 ----
    def _region(self, frame_bgr):
        if not self.roi:
            return frame_bgr
        x1, y1, x2, y2 = self.roi
        return frame_bgr[y1:y2, x1:x2]

    @staticmethod
    def _gray(img_bgr):
        import cv2

        return cv2.GaussianBlur(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY), (9, 9), 0)

    @staticmethod
    def _level(g) -> float:
        """전체 밝기 (자동 노출 보정용). 평균이 아니라 중앙값: 큰 물체(손·병)가 있어도 벨트 밝기를 가리킨다."""
        import numpy as np

        return float(np.median(g[::4, ::4]))

    def roi_origin(self) -> tuple[int, int]:
        return (self.roi[0], self.roi[1]) if self.roi else (0, 0)

    def _blob(self, mask):
        """0/255 마스크 → (남은 조각을 모두 감싼 박스 또는 None, 벨트 띠로 뺀 박스들, open한 마스크). 구역 좌표."""
        import cv2
        import numpy as np

        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        opened = mask
        mask = cv2.dilate(mask, np.ones((21, 21), np.uint8))   # 투명 병 조각 합치기
        h, w = mask.shape
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        rects = [cv2.boundingRect(c) for c in contours]
        areas = [cv2.contourArea(c) for c in contours]
        local, band = select_blobs(rects, areas, w, h, self.min_area_frac, self.max_blob_width_frac)
        return local, band, opened

        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        mask = cv2.dilate(mask, np.ones((21, 21), np.uint8))   # 투명 병 조각 합치기
        h, w = mask.shape
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        return [c for c in contours if cv2.contourArea(c) >= self.min_area_frac * w * h]

    def _build(self, grays: list) -> int:
        """모은 사진 → 자리별 중앙값(기준)과 허용치. 물체가 찍혀 뺀 사진 수를 돌려준다."""
        import numpy as np

        stack = np.stack(grays).astype(np.float32)
        med = np.median(stack, axis=0)
        ref = self._level(med)
        offsets = np.array([ref - self._level(g) for g in stack], np.float32)
        stack += offsets[:, None, None]                    # 사진마다 전체 밝기 보정 (analyze와 같게)
        dev = np.abs(stack - med)
        limit = OUTLIER_DIFF
        keep = [i for i in range(len(dev)) if self._blob((dev[i] > limit).astype(np.uint8) * 255)[0] is None]
        if not keep:
            keep = list(range(len(dev)))
        self.baseline = np.clip(med, 0, 255).astype(np.uint8)
        tol = np.percentile(dev[keep], TOL_PERCENTILE, axis=0)
        self.tol = np.maximum(tol + self.tol_extra, self.tol_min).astype(np.float32)
        return len(dev) - len(keep)

    def _learn_step(self, frame_bgr, now: float) -> Detection:
        L = self.learn
        if L["phase"] == "collect":
            if now >= L["next"]:
                L["frames"].append(self._gray(self._region(frame_bgr)))
                L["next"] += L["every"]
            if now >= L["until"] and L["frames"]:
                L["collected"] = len(L["frames"])
                L["excluded"] = self._build(L["frames"])
                L.update(phase="verify", until=now + L["verify_s"], frames=[])
        else:
            status, _ = self.analyze(frame_bgr)
            L["checked"] += 1
            L["false"] += status != "EMPTY"
            if now >= L["until"]:
                # 모은 사진의 1/4 넘게 물체가 찍혔으면 빈 벨트가 아니었던 것 → 다시 만들기 권장
                ok = L["false"] == 0 and L["excluded"] * 4 <= L["collected"]
                self.check = {"kind": "multi", "frames": L["checked"], "false": L["false"], "ok": ok,
                              "collected": L["collected"], "excluded": L["excluded"],
                              "tol_mean": round(float(self.tol.mean()), 1), "tol_max": round(float(self.tol.max()), 1)}
                self.learn = None
                self.counter.reset()
        return Detection("LEARNING")

    # ---- 감지 ----
    def analyze(self, frame_bgr) -> tuple[str, Box | None]:
        """(상태, 화면 좌표 박스). 기준 사진이 없거나 크기가 다르면 NO_BASELINE."""
        import numpy as np

        region = self._region(frame_bgr)
        if self.baseline is None or region.shape[:2] != self.baseline.shape[:2]:
            self.last_mask, self.last_excluded = None, []
            return "NO_BASELINE", None
        g = self._gray(region).astype(np.int16)
        g += int(round(self._level(self.baseline) - self._level(g)))   # 자동 노출로 전체 밝기가 변하는 것 보정
        diff = np.abs(g - self.baseline.astype(np.int16))
        thresh = self.tol if self.tol is not None else self.diff_thresh
        local, band, self.last_mask = self._blob((diff > thresh).astype(np.uint8) * 255)
        h, w = diff.shape
        ox, oy = self.roi_origin()
        self.last_excluded = [(ox + x, oy + y, bw, bh) for x, y, bw, bh in band]
        if local is None:
            self._side = None                                    # 비면 다음 물체는 처음부터
            return "EMPTY", None
        x, y, bw, bh = local                                     # 남은 조각을 모두 감싸는 박스 = 병 전체
        box = (ox + x, oy + y, bw, bh)
        if self.trigger == "line":                               # 박스 중심이 판정선을 넘었나 (큰 병도 됨)
            status, self._side = line_status(box[0] + bw / 2, self.effective_line_x(frame_bgr.shape[1]),
                                             self.line_tol, self._side)
            if status == "INSIDE" and self.line_need_tail and not tail_in(local, w, self._side, self.edge_margin):
                status = "APPROACH"                              # 뒤끝이 아직 구역 가장자리에 걸림
            return status, box
        inside = box_inside(local, (0, 0, w, h), self.edge_margin, self.edge_axis)
        return ("INSIDE" if inside else "EDGE"), box

    def update(self, frame_bgr, now: float | None = None) -> Detection:
        if self.learn:
            return self._learn_step(frame_bgr, time.monotonic() if now is None else now)
        status, box = self.analyze(frame_bgr)
        if status == "NO_BASELINE":
            self.counter.reset()
            return Detection(status)
        return self.counter.update(status, box)
