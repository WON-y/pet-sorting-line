"""웹캠 병 도착 감지 (docs/spec/modes_and_states.md 5절).

빈 벨트 기준 사진과 지금 화면을 비교해, 판정 구역 안에 물체가 '완전히' 들어왔는지 본다.
- 완전히 들어온 상태가 `stable_frames` 이상 이어지는 동안 arrived (벨트 멈춤 신호)
- 구역이 `clear_frames` 이상 비어 있는 동안 cleared (다음 병을 받을 준비)
두 값은 '지금 그런 상태인가'를 매 프레임 알려 준다. 한 병을 한 번만 판정하는 일은 app 상태 머신이 맡는다.

감지 순서 (ArrivalDetector.analyze):
1. 판정 구역을 회색·흐림 처리 → 전체 밝기를 기준 사진에 맞춤 → 기준 사진과 차이가 diff_thresh 넘는 픽셀 = mask
2. 작은 점 지우기(open) → 투명 병 조각을 합치려고 넓히기(dilate) → 덩어리(윤곽) 찾기
3. 덩어리 고르기 (select_blobs): 너무 작은 것(min_area_frac 미만)과, 구역 폭의 max_blob_width_frac 이상인
   가로로 긴 띠(벨트가 돌 때 벨트 표면·이음매가 통째로 '달라짐'으로 잡히는 것)는 뺀다
4. 남은 덩어리를 모두 감싸는 박스 = 병 → 가장자리 검사 (box_inside, edge_axis 방향만)

2026-11-29 변경
- edge_axis (기본 "x"): 벨트가 화면 가로로 흐르므로 좌우 가장자리만 검사한다.
  병이 벨트보다 길어 비스듬히 놓여 위아래 가장자리에 닿아도 '완전히 들어옴'이 된다. 예전 동작은 "xy".
- max_blob_width_frac (기본 0.9): 벨트 띠 무시. 예전에는 없었음 (1.01 이상이면 끈 것과 같음).
- diff_thresh 기본 40 → 60.
- 디버그용 last_mask(차이 픽셀), last_excluded(벨트 띠로 뺀 덩어리)를 남긴다 → 대시보드 mask 화면.
- 주의: 병이 벨트 띠 덩어리와 붙어 한 덩어리가 되면 병까지 같이 빠진다(EMPTY). mask 화면으로 확인하고
  diff_thresh를 올리거나 웹캠 노출을 고정한다 (vision.lock_exposure).

정지 경로가 아니다. 판정을 위해 벨트를 잠깐 세우는 용도다 (안전 정지는 우노·센서·전선).
OpenCV·numpy는 ArrivalDetector를 쓸 때만 import 한다 (모의 실행·CI를 가볍게).
"""
from __future__ import annotations

from dataclasses import dataclass

Box = tuple[int, int, int, int]   # x, y, w, h (화면 좌표)
EDGE_AXES = ("x", "y", "xy")


@dataclass
class Detection:
    status: str            # NO_BASELINE, EMPTY, EDGE(가장자리에 걸침), INSIDE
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


class ArrivalDetector:
    """OpenCV 프레임(BGR)을 받아 Detection을 돌려준다. roi는 [x1, y1, x2, y2] 또는 None(화면 전체)."""

    def __init__(self, roi=None, diff_thresh: int = 60, min_area_frac: float = 0.03, edge_margin: int = 10,
                 stable_frames: int = 5, clear_frames: int = 10, edge_axis: str = "x",
                 max_blob_width_frac: float = 0.9):
        import cv2  # noqa: F401  (없으면 여기서 바로 알 수 있게)

        if edge_axis not in EDGE_AXES:
            raise ValueError(f"vision.detect.edge_axis는 {EDGE_AXES} 중 하나: {edge_axis!r}")
        self.roi = list(roi) if roi else None
        self.diff_thresh, self.min_area_frac, self.edge_margin = diff_thresh, min_area_frac, edge_margin
        self.edge_axis, self.max_blob_width_frac = edge_axis, max_blob_width_frac
        self.counter = StreakCounter(stable_frames, clear_frames)
        self.baseline = None
        self.last_mask = None                 # 디버그 화면용: 차이로 잡힌 픽셀 (구역 크기, 넓히기 전)
        self.last_excluded: list[Box] = []    # 디버그 화면용: 벨트 띠로 뺀 덩어리 (화면 좌표)

    @classmethod
    def from_config(cls, roi, d: dict) -> ArrivalDetector:
        """settings.yaml vision.detect 값으로 만든다 (기본값은 docs/spec/config.md와 같게)."""
        return cls(roi, d.get("diff_thresh", 60), d.get("min_area_frac", 0.03), d.get("edge_margin", 10),
                   d.get("stable_frames", 5), d.get("clear_frames", 10), d.get("edge_axis", "x"),
                   d.get("max_blob_width_frac", 0.9))

    # ---- 설정 ----
    def set_roi(self, roi) -> None:
        self.roi = list(roi) if roi else None
        self.baseline = None          # 구역이 바뀌면 기준 사진을 다시 찍어야 한다
        self.last_mask, self.last_excluded = None, []
        self.counter.reset()

    def set_baseline(self, frame_bgr) -> None:
        self.baseline = self._gray(self._region(frame_bgr))
        self.counter.reset()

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

    def roi_origin(self) -> tuple[int, int]:
        return (self.roi[0], self.roi[1]) if self.roi else (0, 0)

    # ---- 감지 ----
    def analyze(self, frame_bgr) -> tuple[str, Box | None]:
        """(상태, 화면 좌표 박스). 기준 사진이 없거나 크기가 다르면 NO_BASELINE."""
        import cv2
        import numpy as np

        region = self._region(frame_bgr)
        if self.baseline is None or region.shape[:2] != self.baseline.shape[:2]:
            self.last_mask, self.last_excluded = None, []
            return "NO_BASELINE", None
        g = self._gray(region).astype(np.int16)
        g += int(self.baseline.mean() - g.mean())              # 자동 노출로 전체 밝기가 변하는 것 보정
        diff = np.abs(g - self.baseline.astype(np.int16))
        mask = (diff > self.diff_thresh).astype(np.uint8) * 255
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        self.last_mask = mask
        mask = cv2.dilate(mask, np.ones((21, 21), np.uint8))   # 투명 병 조각 합치기
        h, w = mask.shape
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        rects = [cv2.boundingRect(c) for c in contours]
        areas = [cv2.contourArea(c) for c in contours]
        local, band = select_blobs(rects, areas, w, h, self.min_area_frac, self.max_blob_width_frac)
        ox, oy = self.roi_origin()
        self.last_excluded = [(ox + x, oy + y, bw, bh) for x, y, bw, bh in band]
        if local is None:
            return "EMPTY", None
        x, y, bw, bh = local                                     # 남은 조각을 모두 감싸는 박스 = 병 전체
        box = (ox + x, oy + y, bw, bh)
        inside = box_inside(local, (0, 0, w, h), self.edge_margin, self.edge_axis)
        return ("INSIDE" if inside else "EDGE"), box

    def update(self, frame_bgr) -> Detection:
        status, box = self.analyze(frame_bgr)
        if status == "NO_BASELINE":
            self.counter.reset()
            return Detection(status)
        return self.counter.update(status, box)
