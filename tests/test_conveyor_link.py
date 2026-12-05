"""간단 벨트 펌웨어 번역기 (communication/serial_bridge/conveyor_link.py) 시험. 하드웨어 없음."""
from communication.serial_bridge.conveyor_link import ConveyorIrLink, ModeFollower
from communication.serial_bridge.links import FakeLink


class FakeSerial:
    """pyserial 흉내: write로 보낸 글자가 sent에 쌓이고, feed로 우노 출력을 넣는다."""

    def __init__(self):
        self.sent = ""
        self._rx = b""

    def feed(self, text: str) -> None:
        self._rx += (text + "\r\n").encode("utf-8")

    @property
    def in_waiting(self) -> int:
        return len(self._rx)

    def read(self, n: int) -> bytes:
        out, self._rx = self._rx[:n], self._rx[n:]
        return out

    def write(self, data: bytes) -> None:
        self.sent += data.decode("ascii")


def make():
    t = [0.0]
    ser = FakeSerial()
    link = ConveyorIrLink(ser=ser, clock=lambda: t[0])
    return link, ser, t


def events(lines):
    return [ln for ln in lines if not ln.startswith("STATE")]


def test_power_on_then_start_and_hold():
    link, ser, _ = make()
    ser.feed("r: 시작 / s: 정지 (적외선 센서 감지 시 자동 정지)")
    assert events(link.read_lines()) == ["EVT,STOP,POWERON"]
    link.send("RESET\n")
    assert ser.sent == "r"
    ser.feed("시작")
    assert events(link.read_lines()) == ["EVT,RUN"]
    assert link.run == "RUN"
    link.send("HOLD\n")
    assert ser.sent == "rs"
    ser.feed("정지")
    assert events(link.read_lines()) == ["EVT,STOP,HOLD"]


def test_ir_emergency_stop_and_refused_restart():
    link, ser, _ = make()
    link.send("RESET\n")
    ser.feed("시작")
    link.read_lines()
    ser.feed("사람 감지됨")
    ser.feed("비상정지")
    assert events(link.read_lines()) == ["EVT,STOP,IR"]
    assert link.ir and link.latch == "IR"
    link.send("RESET\n")
    ser.feed("센서 감지 중이라 시작할 수 없음")
    assert events(link.read_lines()) == ["RESET,REFUSED,IR"]


def test_pause_and_go():
    link, ser, _ = make()
    link.send("RESET\n")
    ser.feed("시작")
    link.read_lines()
    link.send("PAUSE\n")
    ser.feed("정지")
    assert events(link.read_lines()) == ["EVT,PAUSE"]
    link.send("GO\n")
    assert ser.sent.endswith("r")


def test_state_line_and_ping():
    link, ser, t = make()
    assert link.read_lines() == ["STATE,STOP,N"]
    assert link.read_lines() == []          # 1초 안에는 다시 안 냄
    t[0] = 1.5
    link.send("PING\n")
    assert link.read_lines() == ["PONG", "STATE,STOP,N"]
    assert ser.sent == ""                    # PING은 우노에 보내지 않음


def test_stop_when_already_stopped_sends_nothing():
    link, ser, _ = make()
    link.send("HOLD\n")
    assert ser.sent == ""


def test_mode_follower_stops_belt():
    link, ser, _ = make()
    link.send("RESET\n")
    ser.feed("시작")
    link.read_lines()
    gw = FakeLink()
    follow = ModeFollower(gw, link)
    gw.inject("MODE,2")
    assert follow.read_lines() == ["MODE,2"]     # 줄은 그대로 앱에 넘김
    assert ser.sent == "rs"
    ser.feed("정지")
    assert events(link.read_lines()) == ["EVT,STOP,MODE"]
    follow.send("J1\n")
    assert gw.sent == ["J1"]


def running_follower():
    link, ser, _ = make()
    link.send("RESET\n")
    ser.feed("시작")
    link.read_lines()
    gw = FakeLink()
    return link, ser, gw, ModeFollower(gw, link)


def test_pause_then_ok_restarts_belt():
    link, ser, gw, follow = running_follower()
    gw.inject("MODE,2")
    follow.read_lines()
    ser.feed("정지")
    link.read_lines()
    gw.inject("MODE,1")
    follow.read_lines()
    assert ser.sent == "rsr"                     # 일시 정지 → OK면 다시 r
    ser.feed("시작")
    assert events(link.read_lines()) == ["EVT,RUN"]


def test_pause_while_stopped_does_not_start():
    link, ser, _ = make()                        # 벨트가 멈춰 있을 때 모드 2 → 1
    gw = FakeLink()
    follow = ModeFollower(gw, link)
    gw.inject("MODE,2")
    gw.inject("MODE,1")
    follow.read_lines()
    assert ser.sent == ""


def test_lockout_then_face_then_ok_restarts_belt():
    # 2026-12-05: 손바닥(3) → 관리자 얼굴(손 3이 2로) → 따봉(1)이면 다시 출발
    link, ser, gw, follow = running_follower()
    gw.inject("MODE,3")
    follow.read_lines()
    ser.feed("정지")
    link.read_lines()
    gw.inject("MODE,2")
    gw.inject("MODE,1")
    follow.read_lines()
    assert ser.sent == "rsr"
    assert gw.sent == []                         # 손바닥은 손 3이 이미 3이라 L3을 보내지 않음


def test_ir_detect_while_idle_does_not_lock_hands():
    # 2026-12-05: 벨트가 멈춰 있을 때 손을 넣는 것(병 빼기 등)은 점검 잠금으로 바꾸지 않는다
    link, ser, _ = make()
    gw = FakeLink()
    follow = ModeFollower(gw, link)
    ser.feed("사람 감지됨")
    link.read_lines()
    follow.read_lines()
    assert gw.sent == []
    assert link.ir is True


def test_ir_stop_while_running_locks_hands_once():
    link, ser, gw, follow = running_follower()
    ser.feed("사람 감지됨")
    ser.feed("비상정지")
    link.read_lines()
    follow.read_lines()
    follow.read_lines()
    assert gw.sent == ["L3"]                     # 한 번 멈춤에 한 번만


def test_ir_stop_then_face_then_ok_restarts_belt():
    link, ser, gw, follow = running_follower()
    ser.feed("사람 감지됨")
    ser.feed("비상정지")
    assert events(link.read_lines()) == ["EVT,STOP,IR"]
    follow.read_lines()
    assert gw.sent == ["L3"]                     # 손 3 → 점검 잠금
    gw.inject("MODE,3")
    follow.read_lines()
    assert ser.sent == "r"                       # 이미 멈춤 → s 안 보냄
    assert link.latch == "IR"
    gw.inject("MODE,2")                          # 관리자 얼굴 → 일시 정지
    follow.read_lines()
    assert ser.sent == "r"
    gw.inject("MODE,1")                          # 따봉 → 다시 출발
    follow.read_lines()
    assert ser.sent == "rr"
    ser.feed("시작")
    assert events(link.read_lines()) == ["EVT,RUN"]


def test_pause_then_ir_detect_stays_pause_and_ok_restarts():
    link, ser, gw, follow = running_follower()
    gw.inject("MODE,2")
    follow.read_lines()
    ser.feed("정지")
    link.read_lines()
    ser.feed("사람 감지됨")                      # 일시 정지 중 손을 넣음 (벨트는 이미 멈춤) → 잠그지 않음
    link.read_lines()
    follow.read_lines()
    assert gw.sent == []
    ser.feed("감지 해제")
    link.read_lines()
    gw.inject("MODE,1")                          # 따봉 한 번으로 다시 출발
    follow.read_lines()
    assert ser.sent == "rsr"


def test_ir_stop_then_dashboard_hold_then_ok_does_not_start():
    link, ser, gw, follow = running_follower()
    ser.feed("비상정지")
    link.read_lines()
    follow.read_lines()
    link.send("HOLD\n")                          # 대시보드 정지 → 손으로는 다시 출발 안 함
    gw.inject("MODE,3")
    gw.inject("MODE,2")
    gw.inject("MODE,1")
    follow.read_lines()
    assert ser.sent == "r"


def test_pause_then_dashboard_hold_then_ok_does_not_start():
    link, ser, gw, follow = running_follower()
    gw.inject("MODE,2")
    follow.read_lines()
    ser.feed("정지")
    link.read_lines()
    link.send("HOLD\n")                          # 일시 정지 중 대시보드 정지
    gw.inject("MODE,1")
    follow.read_lines()
    assert ser.sent == "rs"
    assert link.latch == "HOLD"


def test_pause_then_ir_stop_then_ok_does_not_start():
    link, ser, gw, follow = running_follower()
    gw.inject("MODE,2")
    follow.read_lines()
    ser.feed("정지")
    link.read_lines()
    gw.inject("LINK,LOST")                       # 일시 정지 중 신호 끊김
    gw.inject("MODE,1")
    follow.read_lines()
    assert ser.sent == "rs"


def test_mode_follower_link_lost_and_mode1_does_not_start():
    link, ser, _ = make()
    link.send("RESET\n")
    ser.feed("시작")
    link.read_lines()
    gw = FakeLink()
    follow = ModeFollower(gw, link)
    gw.inject("LINK,LOST")
    follow.read_lines()
    ser.feed("정지")
    assert events(link.read_lines()) == ["EVT,STOP,HB"]
    gw.inject("MODE,1")
    follow.read_lines()
    assert ser.sent == "rs"                      # 모드 1로 돌아와도 저절로 출발하지 않음


def test_dashboard_start_needs_hand_mode_1():
    # 2026-12-05: 게이트웨이가 붙어 있으면 대시보드 '벨트 출발'(RESET)도 손 3 모드 1일 때만
    link, ser, _ = make()
    gw = FakeLink()
    follow = ModeFollower(gw, link)
    link.send("RESET\n")                         # 손 3 신호를 아직 못 받음
    assert ser.sent == ""
    assert "RESET,REFUSED,no heartbeat" in link.read_lines()
    gw.inject("LINK,OK")
    gw.inject("MODE,3")
    follow.read_lines()
    link.send("RESET\n")                         # 손바닥(점검 잠금) 중
    assert ser.sent == ""
    assert "RESET,REFUSED,mode not 1" in link.read_lines()
    gw.inject("MODE,1")
    follow.read_lines()
    link.send("RESET\n")
    assert ser.sent == "r"


def test_dashboard_start_refused_after_link_lost():
    link, ser, _ = make()
    gw = FakeLink()
    follow = ModeFollower(gw, link)
    gw.inject("MODE,1")
    gw.inject("LINK,LOST")
    follow.read_lines()
    link.send("RESET\n")
    assert ser.sent == ""


def test_go_ignored_unless_hand_mode_1():
    link, ser, gw, follow = running_follower()
    gw.inject("MODE,1")
    follow.read_lines()
    link.send("PAUSE\n")                         # 검사용 멈춤
    ser.feed("정지")
    link.read_lines()
    assert ser.sent == "rs"
    gw.inject("MODE,2")                          # 멈춘 사이 주먹 → GO로 다시 돌지 않음
    follow.read_lines()
    link.send("GO\n")
    assert "r" not in ser.sent[2:]


def test_belt_alone_without_gateway_can_start():
    link, ser, _ = make()                        # 게이트웨이 없이 벨트만 시험
    link.send("RESET\n")
    assert ser.sent == "r"
