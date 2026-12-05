"""Grad-CAM 그림 (vision/bottle/gradcam.py, classifier._TimmModel.cam), 앙상블 판정.

numpy는 requirements-hw.txt에만 있어서, CI(requirements-dev.txt)에는 없으면 이 파일을 건너뛴다.
"""
import pytest

np = pytest.importorskip("numpy")

from PIL import Image  # noqa: E402

from vision.bottle.gradcam import jet, overlay, panel  # noqa: E402


def test_jet_and_overlay():
    c = jet(np.array([[0.0, 1.0]]))
    assert c[0, 0, 2] > c[0, 0, 0] and c[0, 1, 0] > c[0, 1, 2]      # 낮음 = 파랑, 높음 = 빨강
    img = Image.new("RGB", (224, 224), (128, 128, 128))
    cam = np.zeros((7, 7))
    cam[3, 3] = 1.0                                                     # 작은 지도도 사진 크기로 늘림
    out = np.asarray(overlay(img, cam))
    assert out.shape == (224, 224, 3) and out[112, 112, 0] > out[0, 0, 0]
    p = panel(img, {"color": np.ones((224, 224)), "label": None}, {"color": "color: clear 97%"}, size=100)
    assert p.size == (200, 126)                                         # 입력 + 색 모델 (라벨 없음)


def test_timm_cam_keeps_weights():
    """작은 timm 모델로: 특징 지도 기울기로 열 지도를 만들고, 가중치는 그대로."""
    torch = pytest.importorskip("torch")
    timm = pytest.importorskip("timm")
    from vision.bottle.classifier import _TimmModel

    m = timm.create_model("resnet10t", pretrained=False, num_classes=2)
    ckpt = {"timm": "resnet10t", "state": m.state_dict(), "classes": ["clear", "color"],
            "mean": [0.485, 0.456, 0.406], "std": [0.229, 0.224, 0.225], "imgsz": 224}
    tm = _TimmModel(ckpt, 224)
    before = {k: v.clone() for k, v in tm.model.state_dict().items()}
    img = Image.new("RGB", (224, 224), (114, 114, 114))
    img.paste((240, 240, 240), (80, 60, 150, 170))
    cam = tm.cam(img)
    assert cam.shape == (224, 224) and 0 <= cam.min() and cam.max() <= 1
    assert all(torch.equal(before[k], v) for k, v in tm.model.state_dict().items())
    assert tm.top1(img)[0] in (0, 1)


def test_ensemble_vote_averages_members():
    """앙상블: 구성원 확률을 (가중)평균. 모델마다 클래스 번호 순서가 달라도 이름으로 맞춘다."""
    from vision.bottle.classifier import SplitClassifier

    class Fake:
        def __init__(self, p):
            self.p = p

        def probs(self, img):
            return np.array(self.p)

    c = SplitClassifier.__new__(SplitClassifier)
    c.imgsz, c.color_lb = 224, (114, 114, 114)
    c.members = {
        "color": [("convnext", Fake([0.9, 0.1]), {0: "clear", 1: "color"}, 1.0),
                  ("effnet", Fake([0.3, 0.7]), {0: "color", 1: "clear"}, 1.0),          # 번호 순서가 반대
                  ("clip_zeroshot", Fake([0.2, 0.8]), {0: "clear", 1: "color"}, 1.0)],
        "label": [("convnext", Fake([0.2, 0.8]), {0: "label", 1: "nolabel"}, 1.0),
                  ("clip_zeroshot", Fake([1.0, 0.0]), {0: "label", 1: "nolabel"}, 3.0)],
    }
    cls, conf, d = c.predict_image(Image.new("RGB", (50, 80)))
    assert d["color"] == "clear" and d["color_conf"] == round((0.9 + 0.7 + 0.2) / 3, 3)
    assert d["label"] == "label" and d["label_conf"] == round((0.2 + 3.0) / 4, 3)       # 제로샷 비중 3
    assert cls == "clear_label"
    assert [m["model"] for m in d["members"]["color"]] == ["convnext", "effnet", "clip_zeroshot"]
    assert d["members"]["color"][1] == {"model": "effnet", "value": "clear", "conf": 0.7}


def test_model_status_counts_ensemble(tmp_path):
    from vision.bottle.classifier import model_status

    for f in ("c.pt", "l.pt", "ce.pt"):
        (tmp_path / f).write_bytes(b"x")
    v = {"color_model": {"weights": str(tmp_path / "c.pt"), "extra": [str(tmp_path / "ce.pt")], "zeroshot": True},
         "label_model": {"weights": str(tmp_path / "l.pt"), "extra": [str(tmp_path / "없음.pt")]}}
    assert model_status(v) == "색 + 라벨 모델 (앙상블: 색 3개)"
