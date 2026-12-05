"""가상 벨트·도착 감지·실행기 (하드웨어·웹캠·모델 없이)."""
import pytest

from app.controller import LineController
from app.line import LineRunner
from app.mock import MockVision
from app.sim_belt import SimBelt
from vision.bottle.detect import StreakCounter, box_inside
from vision.bottle.preprocess import bottle_image, crop_box

# ---------- 가상 벨트: 우노 펌웨어와 같은 규칙 ----------


def test_sim_belt_starts_latched_and_needs_reset_in_mode_1_or_2():
    b = SimBelt(mode=2)
    assert b.run == "STOP" and b.read_lines() == ["EVT,STOP,POWERON"]
    assert b.press_reset() == "MODE_NOT_1" and b.run == "STOP"
    b.set_mode(1)
    assert b.run == "STOP"                       # 모드만 바꿔서는 출발하지 않음
    assert b.press_reset() == "OK" and b.run == "RUN"


def test_sim_belt_pause_go_and_stops():
    b = SimBelt()
    b.press_reset()
    b.read_lines()
    b.send("PAUSE\n")
    assert b.run == "PAUSE" and "EVT,PAUSE" in b.read_lines()
    b.send("GO\n")
    assert b.run == "RUN"
    b.set_mode(2)                                # 손 3 일시 정지 (사람 접근 등)
    assert b.run == "STOP" and "EVT,STOP,MODE" in b.read_lines()
    b.set_mode(1)
    b.send("GO\n")
    assert b.run == "STOP"                       # GO로는 잠김이 풀리지 않음
    b.press_reset()
    b.send("HOLD\n")
    assert b.run == "STOP" and b.latch == "HOLD"


# ---------- 도착 감지 ----------


def test_streak_counter_levels():
    c = StreakCounter(stable_frames=3, clear_frames=2)
    assert [c.update("INSIDE").arrived for _ in range(4)] == [False, False, True, True]
    assert not c.update("EDGE").arrived
    assert [c.update("EMPTY").cleared for _ in range(3)] == [False, True, True]


def test_box_inside():
    roi = (0, 0, 100, 100)
    assert box_inside((20, 20, 50, 50), roi, 10)
    assert not box_inside((5, 20, 50, 50), roi, 10)     # 왼쪽 가장자리에 걸침
    assert not box_inside((20, 20, 75, 50), roi, 10)    # 오른쪽 가장자리에 걸침


def test_box_inside_edge_axis():
    roi = (0, 0, 100, 100)
    tall = (20, 0, 50, 100)                              # 비스듬한 긴 병: 위아래에 닿음, 좌우는 떨어짐
    assert box_inside(tall, roi, 10, "x")
    assert not box_inside(tall, roi, 10, "xy")
    assert not box_inside(tall, roi, 10, "y")
    left = (5, 20, 50, 50)                               # 왼쪽에 걸침
    assert not box_inside(left, roi, 10, "x")
    assert box_inside(left, roi, 10, "y")
    with pytest.raises(ValueError):
        box_inside(left, roi, 10, "z")


def test_select_blobs_ignores_belt_band_and_unions_pieces():
    from vision.bottle.detect import select_blobs

    # 구역 200×100. 벨트 띠(폭 190 = 95%), 병 조각 두 개, 아주 작은 점 하나
    rects = [(5, 40, 190, 20), (60, 30, 30, 40), (100, 35, 40, 30), (150, 5, 3, 3)]
    areas = [190 * 20, 30 * 40, 40 * 30, 9]
    box, band = select_blobs(rects, areas, 200, 100, 0.03, 0.9)
    assert band == [(5, 40, 190, 20)]
    assert box == (60, 30, 80, 40)                       # 조각 두 개를 모두 감싼 박스
    box, band = select_blobs(rects[:1], areas[:1], 200, 100, 0.03, 0.9)
    assert box is None and band                          # 벨트 띠만 있으면 비어 있음
    box, _ = select_blobs(rects[:1], areas[:1], 200, 100, 0.03, 1.01)
    assert box == (5, 40, 190, 20)                       # 1.01이면 띠 무시를 끈 것


def test_crop_box_square_with_margin():
    from PIL import Image

    img = Image.new("RGB", (640, 480))
    assert crop_box(img, (100, 100, 100, 50), 0.2).size == (140, 140)
    assert crop_box(img, (0, 0, 100, 50), 0.2).size == (120, 95)   # 화면 밖은 잘림
    assert bottle_image(img, None, [0, 0, 200, 100], "box").size == (200, 100)   # 박스 없으면 판정 구역


def test_arrival_detector_with_opencv():
    np = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    from vision.bottle.detect import ArrivalDetector

    d = ArrivalDetector(roi=[50, 50, 350, 250], stable_frames=2, clear_frames=2, trigger="box")   # 예전 방식
    empty = np.full((300, 400, 3), 90, np.uint8)
    assert d.update(empty).status == "NO_BASELINE"
    d.set_baseline(empty)
    assert d.update(empty).status == "EMPTY"
    frame = empty.copy()
    frame[120:180, 150:260] = 230                        # 구역 한가운데 밝은 병
    det = d.update(frame)
    assert det.status == "INSIDE" and not det.arrived
    det = d.update(frame)
    assert det.arrived
    x, y, w, h = det.box
    assert 50 < x < 150 and 50 < y < 120                 # 화면 좌표 (구역 원점 더함)
    edge = empty.copy()
    edge[120:180, 40:120] = 230                          # 구역 왼쪽 가장자리에 걸침
    assert d.update(edge).status == "EDGE"
    tall = empty.copy()
    tall[40:260, 150:200] = 230                          # 위아래로 튀어나온 병: 좌우 기준(x)이면 안에 있음
    assert d.update(tall).status == "INSIDE"
    band = empty.copy()
    band[130:170, 50:350] = 230                          # 구역 폭 전체를 덮는 가로 띠 = 벨트로 보고 뺌
    assert d.update(band).status == "EMPTY"
    assert d.last_mask is not None and d.last_excluded


def test_arrival_detector_line_trigger_big_bottle():
    """판정선 방식: line_need_tail을 끄면 구역보다 큰 병도 중심이 선을 넘으면 판정."""
    np = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    from vision.bottle.detect import ArrivalDetector

    d = ArrivalDetector(roi=[50, 50, 350, 250], stable_frames=2, clear_frames=2,
                        line_need_tail=False)                # 기본 trigger=line, 선 x=200
    empty = np.full((300, 400, 3), 90, np.uint8)
    d.set_baseline(empty)

    def bottle(x1, x2):
        f = empty.copy()
        f[120:180, x1:x2] = 230
        return f
    assert d.update(bottle(0, 120)).status == "APPROACH"       # 왼쪽에서 들어오는 큰 병 (구역 밖까지 걸침)
    assert d.update(bottle(20, 300)).status == "INSIDE"        # 중심 ≈ 175~200: 선 근처
    assert d.update(bottle(40, 300)).arrived     # 구역 왼쪽 가장자리를 넘는 큰 병도 판정 (box 방식은 EDGE)
    assert d.update(empty).status == "EMPTY"
    d.set_line(320)
    assert d.update(bottle(100, 200)).status == "APPROACH"


def test_arrival_detector_from_config():
    pytest.importorskip("cv2")
    from vision.bottle.detect import ArrivalDetector

    d = ArrivalDetector.from_config({})
    assert (d.diff_thresh, d.edge_axis, d.max_blob_width_frac) == (60, "x", 0.9)
    d = ArrivalDetector.from_config({"roi": [0, 0, 10, 10], "detect": {"edge_axis": "xy", "diff_thresh": 40}})
    assert (d.diff_thresh, d.edge_axis) == (40, "xy")
    with pytest.raises(ValueError):
        ArrivalDetector.from_config({"detect": {"edge_axis": "z"}})


# ---------- 실행기: 모의 화면으로 병이 들어와 멈추고, 찍고, 기록하고, 다시 출발 ----------


class Recorder:
    def __init__(self):
        self.msgs = []

    def publish(self, topic, payload, retain=False):
        self.msgs.append((topic, payload))


def test_runner_mock_end_to_end(tmp_path, monkeypatch):
    clock = {"t": 0}
    monkeypatch.setattr("app.line.now_ms", lambda: clock["t"])
    belt = SimBelt()
    belt.press_reset()
    vision = MockVision(belt)
    ctl = LineController(settle_ms=100, resume_delay_ms=200, stop_to_judge=True)
    rec = Recorder()
    r = LineRunner({"app": {}, "vision": {}}, vision, belt, ctl, rec, capture_dir=tmp_path)
    states = set()
    for _ in range(1500):                                 # 30초 흉내 (20ms 간격)
        clock["t"] += 20
        r.step()
        states.add(ctl.state)
        if sum(1 for t, _ in rec.msgs if t == "pet/judgment") >= 2:
            break
    judgments = [m for t, m in rec.msgs if t == "pet/judgment"]
    assert len(judgments) >= 2, states
    assert {"SETTLE", "RESUME_WAIT", "LEAVE"} <= states
    assert "PAUSE" in belt.sent and "GO" in belt.sent
    j = judgments[0]
    assert j["trigger"] == "CAM" and j["cls"] in ("clear_nolabel", "clear_label", "color_nolabel", "color_label")
    assert (tmp_path / j["img"]).is_file() and (tmp_path / j["full"]).is_file()
    assert j["img"].startswith(j["img"][:8] + "/W_")      # 날짜 폴더 / W_ 파일 이름
    assert r.preview()                                    # 대시보드 실시간 화면


def test_runner_mock_end_to_end_without_stopping(tmp_path, monkeypatch):
    """기본 방식: 병이 지나가는 동안 찍고, 우노에 PAUSE·GO를 한 번도 보내지 않는다."""
    clock = {"t": 0}
    monkeypatch.setattr("app.line.now_ms", lambda: clock["t"])
    belt = SimBelt()
    belt.press_reset()
    vision = MockVision(belt)
    ctl = LineController()
    rec = Recorder()
    r = LineRunner({"app": {}, "vision": {}}, vision, belt, ctl, rec, capture_dir=tmp_path)
    for _ in range(3000):                                 # 60초 흉내
        clock["t"] += 20
        r.step()
        if sum(1 for t, _ in rec.msgs if t == "pet/judgment") >= 3:
            break
    assert sum(1 for t, _ in rec.msgs if t == "pet/judgment") >= 3
    assert "PAUSE" not in belt.sent and "GO" not in belt.sent
    assert belt.run == "RUN"


def test_reset_command_same_rule_as_button():
    """노트북 RESET 명령은 리셋 버튼과 같은 조건: 모드 1일 때만, 거절 이유는 RESET,REFUSED로."""
    from app.controller import LineController
    from app.sim_belt import SimBelt
    from common import protocol as p

    b, c = SimBelt(mode=2), LineController()
    b.send("RESET\n")
    for line in b.read_lines():
        parts = p.parse_arduino_line(line)
        if parts:
            c.on_arduino(parts, 0)
    assert b.run == "STOP" and c.reset_refused == "mode not 1"
    b.set_mode(1)
    b.send("RESET\n")
    for line in b.read_lines():
        parts = p.parse_arduino_line(line)
        if parts:
            c.on_arduino(parts, 0)
    assert b.run == "RUN" and c.belt == "RUN" and c.reset_refused is None
    b.send("RESET\n")
    assert "RESET,REFUSED,not latched" in b.read_lines()


def test_runner_makes_gradcam_after_judgment(tmp_path, monkeypatch):
    """판정 뒤 별도 스레드에서 Grad-CAM 그림을 만들어 cam/ 폴더에 저장하고 last_judgment["cam"]에 경로."""
    import time as _time

    from PIL import Image

    clock = {"t": 0}
    monkeypatch.setattr("app.line.now_ms", lambda: clock["t"])
    belt = SimBelt()
    belt.press_reset()
    vision = MockVision(belt)
    seen = []
    vision.explain = lambda bottle, detail: seen.append(detail) or Image.new("RGB", (60, 30), (200, 0, 0))
    r = LineRunner({"app": {}, "vision": {}}, vision, belt, LineController(), Recorder(), capture_dir=tmp_path)
    for _ in range(3000):
        clock["t"] += 20
        r.step()
        if r.last_judgment:
            break
    for _ in range(100):                                  # 그림 스레드 기다리기
        if (r.last_judgment or {}).get("cam"):
            break
        _time.sleep(0.02)
    j = r.last_judgment
    assert j["cam"].startswith("cam/") and j["cam"].endswith("_cam.jpg")
    assert (tmp_path / j["cam"]).is_file() and seen and "color" in seen[0]
    assert not list((tmp_path / j["img"]).parent.glob("*_cam.jpg"))     # 학습용 사진 폴더와 섞이지 않음
