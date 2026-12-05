"""병 사진 → 4클래스·신뢰도 (docs/spec/modes_and_states.md 4절).

판정 방식 (`vision.model_mode`)
- split (기본): **색 모델**(clear/color)과 **라벨 모델**(label/nolabel)을 따로 돌려 4클래스로 합친다.
- single: 예전 4클래스 모델 하나 (`vision.weights`).

합치는 규칙 (combine)
- 클래스 = "<색>_<라벨>" (예: clear + label → clear_label)
- 신뢰도: 유색이면 색 모델 신뢰도만 본다 (유색은 라벨과 상관없이 CO). 투명이면 두 모델 중 낮은 값.
  → 투명 병은 라벨 모델이 확신하지 못해도 재검사(RE)가 된다.

가중치 형식 (파일을 열어 자동으로 구분)
- Ultralytics YOLO 분류 모델 (.pt): 예전 방식
- timm 모델 (.pt, 학습 노트북 model_compare_timm.ipynb가 저장한 것):
  {"timm", "state", "classes", "mean", "std", "imgsz"}
  → 노트북과 같은 레터박스 사진을 넣고 저장된 mean/std로 정규화한다.

앙상블 (2026-12, split만): 작업마다 기본 모델(weights) + 추가 모델(extra) + CLIP 제로샷(zeroshot: true)의
확률을 평균(가중치 vision.zeroshot.weight, 나머지 1)해서 판정한다. 추가 모델 파일이 없거나 CLIP을 못 불러오면
경고만 하고 그 구성원을 빼고 판정한다 (라인이 멈추지 않게). Grad-CAM은 기본 모델로만 그린다.

ultralytics·torch·timm은 모델을 불러올 때만 import 한다 (CI를 가볍게).
"""
from __future__ import annotations

import logging
from pathlib import Path

from PIL import Image

from .preprocess import letterbox, prepare

log = logging.getLogger("vision.classifier")
COLOR_VALUES = ("clear", "color")
LABEL_VALUES = ("label", "nolabel")


def combine(color: str, color_conf: float, label: str, label_conf: float) -> tuple[str, float]:
    """색 모델·라벨 모델 결과 → (4클래스 이름, 판정에 쓰는 신뢰도)."""
    conf = color_conf if color == "color" else min(color_conf, label_conf)
    return f"{color}_{label}", conf


def map_names(model_names: dict | list, aliases: dict | None, allowed: tuple[str, ...]) -> dict[int, str]:
    """모델 클래스 번호 → 정해진 값. 모델 클래스 이름이 다르면 aliases({모델이름: 값})로 맞춘다.

    맞지 않는 클래스가 있으면 ValueError (잘못된 모델을 넣었을 때 바로 알 수 있게).
    """
    names = dict(enumerate(model_names)) if isinstance(model_names, list) else dict(model_names)
    aliases = aliases or {}
    out = {i: aliases.get(n, n) for i, n in names.items()}
    bad = sorted({v for v in out.values() if v not in allowed})
    if bad or set(out.values()) != set(allowed):
        raise ValueError(f"모델 클래스 {sorted(names.values())}를 {allowed}로 맞출 수 없습니다. "
                         f"settings.yaml의 names로 이름을 맞춰 주세요")
    return out


def _weights_path(path: str) -> Path:
    from common.config import ROOT

    p = Path(path)
    return p if p.is_absolute() else ROOT / p


class _YoloModel:
    def __init__(self, weights: str, imgsz: int, what: str):
        path = _weights_path(weights)
        if not path.is_file():
            raise FileNotFoundError(f"{what} 가중치가 없습니다: {weights}")
        from ultralytics import YOLO  # 무거운 import는 여기서

        self.model = YOLO(str(path))
        self.imgsz = imgsz

    @property
    def names(self):
        return self.model.names

    def top1(self, img: Image.Image) -> tuple[int, float]:
        r = self.model.predict(img, imgsz=self.imgsz, verbose=False)[0]
        return int(r.probs.top1), float(r.probs.top1conf)

    def probs(self, img: Image.Image):
        return self.model.predict(img, imgsz=self.imgsz, verbose=False)[0].probs.data.cpu().float().numpy()

    def cam(self, img: Image.Image, index: int | None = None):
        return None          # YOLO 가중치는 Grad-CAM을 지원하지 않음


class _TimmModel:
    """timm 분류 모델 (model_compare_timm.ipynb가 저장한 체크포인트). 입력은 이미 레터박스한 사진."""

    def __init__(self, ckpt: dict, imgsz: int):
        import timm
        import torch

        kw = {"img_size": ckpt.get("imgsz", imgsz)} if "vit" in ckpt["timm"] else {}
        self.model = timm.create_model(ckpt["timm"], pretrained=False, num_classes=len(ckpt["classes"]), **kw)
        self.model.load_state_dict({k: v.float() for k, v in ckpt["state"].items()})
        self.model.eval()
        self.classes = list(ckpt["classes"])
        self.mean = torch.tensor(ckpt["mean"]).view(3, 1, 1)
        self.std = torch.tensor(ckpt["std"]).view(3, 1, 1)
        self.imgsz = ckpt.get("imgsz", imgsz)
        self._torch = torch

    @property
    def names(self):
        return dict(enumerate(self.classes))

    def _tensor(self, img: Image.Image):
        import numpy as np

        torch = self._torch
        if img.size != (self.imgsz, self.imgsz):
            img = letterbox(img, self.imgsz)
        x = torch.from_numpy(np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0).permute(2, 0, 1)
        return ((x - self.mean) / self.std).unsqueeze(0)

    def cam(self, img: Image.Image, index: int | None = None):
        """Grad-CAM 열 지도 (imgsz×imgsz, 0~1 numpy). index=None이면 모델이 고른 클래스. 과정은 gradcam.py 머리말.

        특징 지도를 떼어 내(detach) 그것에 대한 기울기만 구하므로 가중치·판정에 영향이 없고,
        판정 스레드와 같이 써도 된다.
        """
        torch = self._torch
        x = self._tensor(img)
        with torch.enable_grad():
            feats = self.model.forward_features(x)
            if feats.ndim != 4:                   # ViT(DINOv2) 등 칸 모양이 아닌 특징은 지원 안 함
                return None
            feats = feats.detach().requires_grad_(True)
            logits = self.model.forward_head(feats)
            i = int(logits.argmax(1)) if index is None else int(index)
            (grad,) = torch.autograd.grad(logits[0, i], feats)
        w = grad.mean(dim=(2, 3), keepdim=True)               # 채널 중요도
        cam = torch.relu((w * feats.detach()).sum(1, keepdim=True))
        cam = torch.nn.functional.interpolate(cam, size=(self.imgsz, self.imgsz), mode="bilinear",
                                              align_corners=False)
        cam = cam[0, 0]
        cam = cam / cam.max() if float(cam.max()) > 0 else cam
        return cam.numpy()

    def probs(self, img: Image.Image):
        torch = self._torch
        with torch.no_grad():
            return torch.softmax(self.model(self._tensor(img)).float(), dim=1)[0].numpy()

    def top1(self, img: Image.Image) -> tuple[int, float]:
        torch = self._torch
        x = self._tensor(img)
        with torch.no_grad():
            p = torch.softmax(self.model(x).float(), dim=1)[0]
        conf, i = p.max(0)
        return int(i), float(conf)


def _load_model(weights: str, imgsz: int, what: str):
    """가중치 파일을 열어 timm 체크포인트면 _TimmModel, 아니면 Ultralytics YOLO."""
    path = _weights_path(weights)
    if not path.is_file():
        raise FileNotFoundError(f"{what} 가중치가 없습니다: {weights}")
    try:
        import torch

        ckpt = torch.load(str(path), map_location="cpu", weights_only=False)
    except Exception:
        ckpt = None
    if isinstance(ckpt, dict) and "timm" in ckpt and "state" in ckpt:
        return _TimmModel(ckpt, imgsz)
    return _YoloModel(weights, imgsz, what)


class SplitClassifier:
    """색 모델 + 라벨 모델. 작업마다 여러 모델의 확률을 평균할 수 있다 (앙상블, 위 머리말)."""

    def __init__(self, color_cfg: dict, label_cfg: dict, imgsz: int = 224, letterbox_color=(114, 114, 114),
                 zcfg: dict | None = None):
        self.imgsz, self.color_lb = imgsz, tuple(letterbox_color)
        self.color = _load_model(color_cfg["weights"], imgsz, "색 모델")       # 기본 모델 (Grad-CAM도 이것)
        self.label = _load_model(label_cfg["weights"], imgsz, "라벨 모델")
        self.color_names = map_names(self.color.names, color_cfg.get("names"), COLOR_VALUES)
        self.label_names = map_names(self.label.names, label_cfg.get("names"), LABEL_VALUES)
        self._clip = None
        self.members = {
            "color": self._members("color", color_cfg, self.color, self.color_names, COLOR_VALUES, zcfg),
            "label": self._members("label", label_cfg, self.label, self.label_names, LABEL_VALUES, zcfg),
        }

    def _members(self, task, cfg, primary, names, values, zcfg) -> list:
        """[(이름, 모델, {모델 번호: 값}, 가중치)]. 못 불러온 추가 구성원은 경고 후 뺀다."""
        what = "색 모델" if task == "color" else "라벨 모델"
        out = [(Path(cfg["weights"]).stem, primary, names, 1.0)]
        for w in cfg.get("extra") or []:
            try:
                m = _load_model(w, self.imgsz, f"{what} 앙상블")
                out.append((Path(w).stem, m, map_names(m.names, cfg.get("names"), values), 1.0))
            except Exception as e:
                log.warning("앙상블에서 뺌 (%s): %s", w, e)
        if cfg.get("zeroshot"):
            try:
                from .zeroshot import ClipBackbone, ZeroShotMember

                if self._clip is None:
                    self._clip = ClipBackbone(zcfg)
                z = ZeroShotMember(self._clip, task, values)
                out.append(("clip_zeroshot", z, dict(enumerate(values)), float((zcfg or {}).get("weight", 1.0))))
            except Exception as e:
                log.warning("앙상블에서 CLIP 제로샷을 뺌 (%s): %s", task, e)
        if len(out) > 1:
            log.info("%s 앙상블: %s", what, ", ".join(n for n, *_ in out))
        return out

    def _vote(self, task: str, img: Image.Image) -> tuple[str, float, list]:
        import numpy as np

        values = COLOR_VALUES if task == "color" else LABEL_VALUES
        total, wsum, per = np.zeros(len(values)), 0.0, []
        for name, model, mapping, w in self.members[task]:
            p = model.probs(img)
            q = np.zeros(len(values))
            for i, v in mapping.items():
                q[values.index(v)] += float(p[i])
            total += w * q
            wsum += w
            per.append({"model": name, "value": values[int(q.argmax())], "conf": round(float(q.max()), 3)})
        total /= wsum
        i = int(total.argmax())
        return values[i], float(total[i]), per

    def predict_image(self, bottle: Image.Image) -> tuple[str, float, dict]:
        img = letterbox(bottle, self.imgsz, self.color_lb)
        color, cc, cper = self._vote("color", img)
        label, lc, lper = self._vote("label", img)
        cls, conf = combine(color, cc, label, lc)
        detail = {"color": color, "color_conf": round(cc, 3), "label": label, "label_conf": round(lc, 3)}
        if len(cper) > 1 or len(lper) > 1:
            detail["members"] = {"color": cper, "label": lper}     # 구성원별 결과 (대시보드·기록용)
        return cls, conf, detail

    def explain(self, bottle: Image.Image, detail: dict | None = None) -> Image.Image | None:
        """Grad-CAM 그림 [모델 입력 | 색 모델 | 라벨 모델]. 두 모델 모두 지원 안 하면 None (gradcam.py)."""
        from .gradcam import panel

        img = letterbox(bottle, self.imgsz, self.color_lb)
        cams = {"color": self.color.cam(img), "label": self.label.cam(img)}
        if all(c is None for c in cams.values()):
            return None
        d = detail or {}
        caps = {k: f"{k}: {d.get(k, '?')} {d.get(k + '_conf', 0) * 100:.0f}%" for k in ("color", "label")}
        return panel(img, cams, caps)


class BottleClassifier:
    """예전 4클래스 모델 하나 (model_mode: single)."""

    def __init__(self, weights: str, roi=None, imgsz: int = 224, letterbox_color=(114, 114, 114)):
        self.yolo = _YoloModel(weights, imgsz, "4클래스 모델")
        self.model = self.yolo.model
        self.roi, self.imgsz, self.color = roi, imgsz, tuple(letterbox_color)

    def _run(self, img: Image.Image) -> tuple[str, float]:
        i, conf = self.yolo.top1(img)
        return self.model.names[i], conf

    def predict(self, frame_rgb) -> tuple[str, float]:
        """frame_rgb: numpy RGB 배열 (OpenCV는 BGR이므로 변환해서 넣기). 판정 구역(roi)을 잘라 판정."""
        return self._run(prepare(Image.fromarray(frame_rgb), self.roi, self.imgsz, self.color))

    def predict_image(self, bottle: Image.Image) -> tuple[str, float, dict]:
        """이미 잘라 낸 병 사진(preprocess.bottle_image)을 레터박스해서 판정."""
        cls, conf = self._run(letterbox(bottle, self.imgsz, self.color))
        return cls, conf, {}


def model_status(vcfg: dict) -> str:
    """대시보드 표시용: 어떤 모델을 쓰는지, 가중치 파일이 있는지 (모델은 불러오지 않음)."""
    if vcfg.get("model_mode", "split") == "single":
        ok = _weights_path(vcfg["weights"]).is_file()
        return "4클래스 모델" + ("" if ok else " (가중치 없음)")
    missing = [what for what, key in (("색", "color_model"), ("라벨", "label_model"))
               if not _weights_path(vcfg[key]["weights"]).is_file()]
    if missing:
        return f"색 + 라벨 모델 ({'·'.join(missing)} 가중치 없음 → 모두 재검사)"
    ens = []
    for what, key in (("색", "color_model"), ("라벨", "label_model")):
        c = vcfg[key]
        n = 1 + sum(_weights_path(w).is_file() for w in c.get("extra") or []) + bool(c.get("zeroshot"))
        if n > 1:
            ens.append(f"{what} {n}개")
    return "색 + 라벨 모델" + (f" (앙상블: {', '.join(ens)})" if ens else "")


def load_classifier(vcfg: dict):
    """settings.yaml vision 설정으로 판정기를 만든다. predict_image(병 사진) → (클래스, 신뢰도, 세부)."""
    imgsz, lb = vcfg.get("imgsz", 224), vcfg.get("letterbox_color", (114, 114, 114))
    if vcfg.get("model_mode", "split") == "single":
        return BottleClassifier(vcfg["weights"], None, imgsz, lb)
    return SplitClassifier(vcfg["color_model"], vcfg["label_model"], imgsz, lb, vcfg.get("zeroshot"))
