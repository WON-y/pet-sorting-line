"""CLIP 제로샷 판정 (앙상블 구성원, vision/bottle/classifier.py).

학습 없이, 클래스를 영어 문장으로 설명하고 사진과 가장 비슷한 문장을 고른다 (clip_zeroshot_compare.ipynb와 같은 문장).
- 우리 데이터로 학습한 가중치는 없다. **CLIP 사전학습 가중치(약 600MB)**를 처음 한 번 인터넷에서 받아
  `vision.zeroshot.cache_dir`(기본 data/models/clip, 깃허브에 안 올림)에 둔다. 시연장 인터넷이 없을 수 있으니 미리 받기:
      py -m vision.bottle.zeroshot
- 사진 벡터는 사진 1장에 한 번만 계산해 색·라벨 두 작업이 같이 쓴다 (두 작업을 합쳐도 시간은 한 번).
- 판정과 같은 224 레터박스 사진을 넣고, 그 뒤 처리는 CLIP 자체 전처리(크기·정규화)를 쓴다.

open_clip_torch는 이 기능을 켤 때만 필요하다 (requirements-hw.txt).
"""
from __future__ import annotations

import logging

from PIL import Image

log = logging.getLogger("vision.zeroshot")

DEFAULTS = {"model": "ViT-B-32", "pretrained": "laion2b_s34b_b79k", "cache_dir": "data/models/clip"}

PROMPTS = {
    "label": {
        "label":   ["a photo of a plastic bottle with a label",
                    "a plastic bottle with a printed label wrapped around it",
                    "a PET bottle with a sticker or a piece of a label on it", "a drink bottle with a brand label"],
        "nolabel": ["a photo of a plastic bottle without a label", "a bare plastic bottle with no label or sticker",
                    "a plain transparent PET bottle with the label removed", "an unlabeled empty plastic bottle"],
    },
    "color": {
        "clear": ["a photo of a clear transparent plastic bottle", "a colorless see-through PET bottle",
                  "a transparent water bottle"],
        "color": ["a photo of a colored plastic bottle", "a green, brown or blue tinted plastic bottle",
                  "an opaque white plastic bottle", "a colored PET bottle"],
    },
}


class ClipBackbone:
    """CLIP 모델 하나를 색·라벨 작업이 같이 쓴다. 마지막 사진의 벡터를 기억해 다시 계산하지 않는다."""

    def __init__(self, zcfg: dict | None = None):
        import open_clip
        import torch

        from common.config import ROOT

        c = DEFAULTS | (zcfg or {})
        cache = c["cache_dir"] if str(c["cache_dir"]).startswith(("/", "\\")) or ":" in str(c["cache_dir"]) \
            else str(ROOT / c["cache_dir"])
        self.model, _, self.preprocess = open_clip.create_model_and_transforms(
            c["model"], pretrained=c["pretrained"], cache_dir=cache)
        self.model.eval()
        self.tokenizer = open_clip.get_tokenizer(c["model"])
        self.scale = float(self.model.logit_scale.exp().item())
        self.prompts = c.get("prompts") or PROMPTS
        self._torch = torch
        self._last: tuple[int, object] | None = None
        self._text: dict[str, object] = {}

    def image_vec(self, img: Image.Image):
        if self._last is not None and self._last[0] == id(img):
            return self._last[1]
        torch = self._torch
        with torch.no_grad():
            v = self.model.encode_image(self.preprocess(img.convert("RGB")).unsqueeze(0)).float()[0]
        v = v / v.norm()
        self._last = (id(img), v)
        return v

    def text_vecs(self, task: str, classes: tuple[str, ...]):
        if task not in self._text:
            torch, rows = self._torch, []
            with torch.no_grad():
                for c in classes:
                    t = self.model.encode_text(self.tokenizer(self.prompts[task][c])).float()
                    t = (t / t.norm(dim=-1, keepdim=True)).mean(0)
                    rows.append(t / t.norm())
            self._text[task] = torch.stack(rows)
        return self._text[task]


class ZeroShotMember:
    """앙상블 구성원 하나 (작업 하나). probs()는 classes 순서의 확률."""

    def __init__(self, backbone: ClipBackbone, task: str, classes: tuple[str, ...]):
        self.backbone, self.task, self.classes = backbone, task, classes
        self.names = dict(enumerate(classes))
        self.kind = "clip_zeroshot"

    def probs(self, img: Image.Image):
        b = self.backbone
        logits = b.scale * (b.text_vecs(self.task, self.classes) @ b.image_vec(img))
        return b._torch.softmax(logits, 0).numpy()

    def cam(self, img: Image.Image, index: int | None = None):
        return None


if __name__ == "__main__":       # 시연 전에 CLIP 가중치 미리 받기
    from common.config import load_settings

    logging.basicConfig(level=logging.INFO)
    ClipBackbone(load_settings().get("vision", {}).get("zeroshot"))
    print("CLIP 가중치 준비 완료:", DEFAULTS["cache_dir"])
