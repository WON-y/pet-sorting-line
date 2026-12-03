"""전처리·확정 규칙·손짓 확정 (모델 없이)."""
from PIL import Image

from vision.bottle.decide import decide
from vision.bottle.preprocess import crop_roi, letterbox
from vision.gesture.gesture import GestureConfirmer


def test_letterbox_keeps_ratio_and_pads_gray():
    img = Image.new("RGB", (400, 200), (255, 0, 0))
    out = letterbox(img, 224, (114, 114, 114))
    assert out.size == (224, 224)
    assert out.getpixel((112, 2)) == (114, 114, 114)   # 위쪽 여백
    assert out.getpixel((112, 112)) == (255, 0, 0)     # 가운데는 원본


def test_crop_roi():
    img = Image.new("RGB", (640, 480))
    assert crop_roi(img, [100, 50, 300, 250]).size == (200, 200)
    assert crop_roi(img, None).size == (640, 480)


def test_decide_single_frame():
    # 기본: 벨트 정지 후 1프레임 판정 (vision.frames: 1)
    assert decide([("clear_nolabel", 0.9)]) == ("clear_nolabel", "OK")
    assert decide([("clear_label", 0.9)]) == ("clear_label", "NG")
    assert decide([("color_label", 0.9)]) == ("color_label", "CO")      # 유색은 라벨과 상관없이 CO
    assert decide([("color_nolabel", 0.9)]) == ("color_nolabel", "CO")
    assert decide([("clear_nolabel", 0.59)])[1] == "RE"                 # 신뢰도 < 0.6 → 재검사
    assert decide([("clear_nolabel", 0.6)])[1] == "OK"                  # 기준과 같으면 통과
    assert decide([])[1] == "RE"                                       # 프레임 없음
    assert decide([("clear_content", 0.9)])[1] == "RE"                  # 규격에서 뺀 클래스


def test_decide_multi_frame_still_supported():
    assert decide([("clear_label", 0.9)] * 3, frames=3) == ("clear_label", "NG")
    assert decide([("clear_label", 0.9), ("clear_label", 0.9), ("clear_nolabel", 0.9)], frames=3)[1] == "RE"
    assert decide([("clear_nolabel", 0.9), ("clear_nolabel", 0.5), ("clear_nolabel", 0.9)], frames=3)[1] == "RE"
    assert decide([("clear_nolabel", 0.9)] * 2, frames=3)[1] == "RE"   # 프레임 부족


def test_gesture_needs_consecutive_frames():
    g = GestureConfirmer(confirm_frames=3)
    assert [g.update(3) for _ in range(3)] == [None, None, 3]
    assert g.update(3) is None            # 같은 손짓은 한 번만 확정
    assert [g.update(2) for _ in range(3)] == [None, None, None]   # 2개(예전 저속)는 규칙에 없음


# ---------- 색 모델 + 라벨 모델 (vision.model_mode: split) ----------
import pytest  # noqa: E402

from vision.bottle.classifier import COLOR_VALUES, LABEL_VALUES, combine, load_classifier, map_names, model_status  # noqa: E402


def test_combine_two_models_into_four_classes():
    assert combine("clear", 0.9, "nolabel", 0.8) == ("clear_nolabel", 0.8)   # 투명: 두 모델 중 낮은 값
    assert combine("clear", 0.9, "label", 0.95) == ("clear_label", 0.9)
    assert combine("color", 0.9, "label", 0.3) == ("color_label", 0.9)       # 유색: 라벨 모델과 상관없이 CO
    # 투명인데 라벨 모델이 확신 못 하면 재검사 (라벨 있는 병을 적합으로 통과시키지 않게)
    cls, conf = combine("clear", 0.99, "nolabel", 0.5)
    assert decide([(cls, conf)])[1] == "RE"
    cls, conf = combine("color", 0.99, "nolabel", 0.5)
    assert decide([(cls, conf)]) == ("color_nolabel", "CO")


def test_map_model_names():
    assert map_names({0: "clear", 1: "color"}, None, COLOR_VALUES) == {0: "clear", 1: "color"}
    assert map_names(["투명", "유색"], {"투명": "clear", "유색": "color"}, COLOR_VALUES) == {0: "clear", 1: "color"}
    with pytest.raises(ValueError):
        map_names({0: "with_label", 1: "no_label"}, None, LABEL_VALUES)       # 이름이 안 맞으면 바로 알림
    with pytest.raises(ValueError):
        map_names({0: "label", 1: "label"}, None, LABEL_VALUES)               # 한쪽 클래스가 없음


def test_missing_weights_reported_not_crash(tmp_path):
    vcfg = {"model_mode": "split", "color_model": {"weights": str(tmp_path / "c.pt")},
            "label_model": {"weights": str(tmp_path / "l.pt")}}
    assert "가중치 없음" in model_status(vcfg)
    with pytest.raises(FileNotFoundError):
        load_classifier(vcfg)


def test_runner_records_recheck_when_model_fails(tmp_path, monkeypatch):
    from app.controller import LineController
    from app.line import LineRunner
    from app.mock import MockVision
    from app.sim_belt import SimBelt

    belt = SimBelt()
    vision = MockVision(belt)

    def broken(_img):
        raise FileNotFoundError("색 모델 가중치가 없습니다")

    monkeypatch.setattr(vision, "classify", broken)
    msgs = []

    class Rec:
        def publish(self, topic, payload, retain=False):
            msgs.append((topic, payload))

    ctl = LineController(settle_ms=0)
    r = LineRunner({"app": {}, "vision": {}}, vision, belt, ctl, Rec(), capture_dir=tmp_path)
    r.execute(ctl.on_manual(0))
    r.execute(ctl.tick(0))
    j = [m for t, m in msgs if t == "pet/judgment"][0]
    assert j["code"] == "RE" and "img" in j                    # 사진은 남기고 재검사
    assert "가중치" in r.last_error


# ---------- 웹캠 끊김 → 다시 열기 (가짜 웹캠) ----------


def test_camera_reconnects_without_crashing(monkeypatch):
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    from vision.bottle import pipeline

    script = {"plan": []}                # True = 읽기 성공, False = 실패. 비면 성공
    opened = []

    class FakeCap:
        def __init__(self, source):
            opened.append(source)

        def isOpened(self):
            return True

        def set(self, *_):
            return True

        def get(self, *_):
            return 0

        def read(self):
            ok = script["plan"].pop(0) if script["plan"] else True
            return (ok, np.full((60, 80, 3), 90, np.uint8) if ok else None)

        def release(self):
            pass

    monkeypatch.setattr(cv2, "VideoCapture", FakeCap)
    v = pipeline.CameraVision({"camera_index": 1, "reconnect_fail_frames": 3, "reconnect_interval_ms": 0,
                               "camera_size": [80, 60], "model_mode": "single", "weights": "없음.pt"})
    v.set_baseline()
    assert v.grab().status == "EMPTY" and not v.lost
    script["plan"] = [False] * 5
    for _ in range(2):
        det = v.grab()
        assert not det.arrived and not det.cleared and not v.lost   # 몇 번 실패는 아직 끊김 아님
    v.grab()
    assert v.lost and v.info()["camera"] == "lost" and len(opened) >= 2   # 끊김 → 다시 엶
    with pytest.raises(RuntimeError):
        v.capture()                                                    # 옛 화면으로 판정하지 않음
    assert v.preview_jpeg("x")                                         # 화면은 계속 나옴
    for _ in range(3):
        v.grab()
    assert not v.lost and v.info()["camera"] == "ok"                  # 다시 읽히면 복구


# ---- 여러 장 판정 (벨트를 멈추지 않고 찍을 때, vision.frames·vote·sharp_keep) ----
from vision.bottle.decide import aggregate, mean_vote, select_sharp  # noqa: E402
from vision.bottle.preprocess import sharpness  # noqa: E402


def split(color, cc, label, lc):
    """색·라벨 모델 결과 한 장 (classifier.SplitClassifier.predict_image와 같은 모양)."""
    from vision.bottle.classifier import combine

    cls, conf = combine(color, cc, label, lc)
    return cls, conf, {"color": color, "color_conf": cc, "label": label, "label_conf": lc}


def test_mean_vote_recovers_from_one_blurry_frame():
    # 흐린 1장이 라벨 모델을 헷갈려도, 나머지 2장이 확실하면 평균으로 확정
    shots = [split("clear", 0.95, "label", 0.90), split("clear", 0.93, "nolabel", 0.55),
             split("clear", 0.96, "label", 0.88)]
    cls, code, conf, detail = aggregate(shots)
    assert (cls, code) == ("clear_label", "NG")
    assert abs(detail["label_conf"] - (0.90 + 0.45 + 0.88) / 3) < 1e-3
    assert abs(conf - min(detail["color_conf"], detail["label_conf"])) < 1e-3


def test_mean_vote_all_rule_would_recheck():
    # 예전 규칙(all)은 한 장만 달라도 재검사
    shots = [split("clear", 0.95, "label", 0.90), split("clear", 0.93, "nolabel", 0.55),
             split("clear", 0.96, "label", 0.88)]
    assert aggregate(shots, vote="all")[1] == "RE"


def test_mean_vote_low_confidence_is_recheck():
    shots = [split("clear", 0.9, "label", 0.6), split("clear", 0.9, "nolabel", 0.6)]   # P(label) = 0.5
    assert aggregate(shots)[1] == "RE"


def test_mean_vote_color_ignores_label():
    cls, code, _, _ = aggregate([split("color", 0.9, "label", 0.51), split("color", 0.8, "nolabel", 0.99)])
    assert code == "CO" and cls.startswith("color_")


def test_mean_vote_single_model():
    cls, conf, detail = mean_vote([("clear_nolabel", 0.9, {}), ("clear_nolabel", 0.8, {}), ("clear_label", 0.7, {})])
    assert cls == "clear_nolabel" and abs(conf - 1.7 / 3) < 1e-6 and detail == {}


def test_aggregate_empty_and_one_frame_same_as_before():
    assert aggregate([]) == ("", "RE", 0.0, {})
    for cls, conf in [("clear_nolabel", 0.9), ("clear_label", 0.9), ("clear_nolabel", 0.59)]:
        assert aggregate([(cls, conf, {})])[1] == decide([(cls, conf)])[1]


def test_select_sharp_drops_blurry():
    shots = [("a", 1, {})] * 3
    assert select_sharp(shots, [100.0, 20.0, 80.0], 0.5) == [0, 2]
    assert select_sharp(shots, [100.0, 20.0, 80.0], 0.0) == [0, 1, 2]     # 끔
    assert select_sharp(shots, [0.0, 0.0, 0.0], 0.5) == [0, 1, 2]         # 모두 0이면 모두 남김


def test_sharpness_blur_is_lower():
    from PIL import ImageFilter

    img = Image.new("L", (200, 200), 0)
    for x in range(0, 200, 10):                       # 세로 줄무늬
        img.paste(255, (x, 0, x + 5, 200))
    assert sharpness(img) > sharpness(img.filter(ImageFilter.BoxBlur(4))) * 3
    assert sharpness(Image.new("RGB", (2, 2))) == 0.0


def test_runner_multi_frame_records_shots(tmp_path):
    from app.controller import LineController
    from app.line import LineRunner
    from app.mock import MockVision
    from app.sim_belt import SimBelt

    belt = SimBelt()
    vision = MockVision(belt)
    msgs = []

    class Rec:
        def publish(self, topic, payload, retain=False):
            msgs.append((topic, payload))

    ctl = LineController(settle_ms=0)
    r = LineRunner({"app": {}, "vision": {"frames": 3, "vote": "mean", "sharp_keep": 0.5}},
                   vision, belt, ctl, Rec(), capture_dir=tmp_path)
    r.execute(ctl.on_manual(0))
    r.execute(ctl.tick(0))
    j = [m for t, m in msgs if t == "pet/judgment"][0]
    assert 1 <= j["frames"] <= 3 and len(j["shots"]) == j["frames"]
    assert all({"cls", "conf", "sharp", "used"} <= set(s) for s in j["shots"])
    assert any(s["used"] for s in j["shots"]) and "img" in j and "ms" in j
