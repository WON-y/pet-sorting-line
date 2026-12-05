"""Grad-CAM: 모델이 사진의 어디를 보고 판정했는지 열 지도로 보여 준다 (대시보드 '최근 판정', 설명용).

과정 (classifier._TimmModel.cam)
1. 판정과 똑같이 224 레터박스 사진 → 정규화 → 모델의 특징 추출부(forward_features)
   → 마지막 특징 지도 A (채널 C × 7 × 7, ConvNeXt는 C=768). 칸 하나가 사진의 32×32 픽셀 쯤을 본다.
2. 분류부(forward_head)로 점수를 내고, 고른 클래스 점수 y를 A로 미분 → 기울기 dy/dA
   (그 칸의 그 채널이 커지면 점수가 얼마나 오르나)
3. 채널마다 기울기 평균 = 채널 중요도 w_c
4. CAM = ReLU(Σ_c w_c · A_c) → 7×7 → 0~1로 맞추고 224로 늘림 (빨강 = 판정에 크게 기여한 곳)

- 판정(슈트)에는 쓰지 않는다. 판정이 끝난 뒤 별도 스레드에서 만들어 판정 시간이 늘지 않는다 (app/line.py).
- 모델 가중치는 바꾸지 않는다 (특징 지도에 대한 기울기만 구함). timm 모델만 지원, YOLO 가중치는 None.
- 대략적인 설명이다: 7×7 칸이라 위치가 거칠고, '왜'가 아니라 '어디'만 보여 준다.

안전 경로가 아니다.
"""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw

ALPHA = 0.45          # 열 지도 진하기


def jet(cam: np.ndarray) -> np.ndarray:
    """0~1 값 → JET 색 (파랑 낮음 → 빨강 높음), uint8 RGB. OpenCV 없이."""
    v = np.clip(cam, 0, 1)[..., None]
    r = np.clip(1.5 - np.abs(4 * v - 3), 0, 1)
    g = np.clip(1.5 - np.abs(4 * v - 2), 0, 1)
    b = np.clip(1.5 - np.abs(4 * v - 1), 0, 1)
    return (np.concatenate([r, g, b], axis=-1) * 255).astype(np.uint8)


def overlay(img: Image.Image, cam: np.ndarray, alpha: float = ALPHA) -> Image.Image:
    """모델 입력 사진(224 레터박스) 위에 열 지도를 겹친다. cam은 사진과 같은 크기(H×W, 0~1)."""
    base = np.asarray(img.convert("RGB"), dtype=np.float32)
    if cam.shape != base.shape[:2]:
        cam = np.asarray(Image.fromarray((np.clip(cam, 0, 1) * 255).astype(np.uint8)).resize(
            (base.shape[1], base.shape[0]), Image.BILINEAR), dtype=np.float32) / 255
    heat = jet(cam).astype(np.float32)
    return Image.fromarray(((1 - alpha) * base + alpha * heat).clip(0, 255).astype(np.uint8))


def panel(img: Image.Image, cams: dict, captions: dict, size: int = 300) -> Image.Image:
    """[모델 입력 | 색 모델 CAM | 라벨 모델 CAM] 한 장. captions는 영문(기본 글꼴에 한글이 없음)."""
    tiles = [("input", img.convert("RGB"))]
    for key in ("color", "label"):
        if cams.get(key) is not None:
            tiles.append((captions.get(key, key), overlay(img, cams[key])))
    bar = 26
    out = Image.new("RGB", (size * len(tiles), size + bar), (20, 20, 20))
    d = ImageDraw.Draw(out)
    for i, (cap, tile) in enumerate(tiles):
        out.paste(tile.resize((size, size), Image.BILINEAR), (i * size, bar))
        d.text((i * size + 8, 6), cap, fill=(255, 255, 255))
    return out
