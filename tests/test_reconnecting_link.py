"""게이트웨이 USB가 끊겨도 앱이 꺼지지 않게 (communication/serial_bridge/links.py ReconnectingLink). 하드웨어 없음."""
from communication.serial_bridge.conveyor_link import ConveyorIrLink, ModeFollower
from communication.serial_bridge.links import ReconnectingLink


class FlakyPort:
    """SerialLink 흉내. broken이면 읽기·쓰기에서 OSError (pyserial SerialException도 OSError)."""

    def __init__(self):
        self.lines: list[str] = []
        self.sent: list[str] = []
        self.broken = False

    def read_lines(self):
        if self.broken:
            raise OSError("ClearCommError failed")
        out, self.lines = self.lines, []
        return out

    def send(self, text):
        if self.broken:
            raise OSError("WriteFile failed")
        self.sent.append(text.strip())


class Opener:
    """open_link 흉내: available이 False면 포트 열기 실패. 연 포트 이름을 기록."""

    def __init__(self):
        self.available = True
        self.opened: list[str] = []
        self.port = FlakyPort()

    def __call__(self, port, baud):
        if not self.available:
            raise OSError(f"could not open port {port}")
        self.opened.append(port)
        self.port = FlakyPort()
        return self.port


def make(**kw):
    t = [0.0]
    op = Opener()
    link = ReconnectingLink("COM5", 115200, retry_ms=2000, open_link=op, clock=lambda: t[0], **kw)
    return link, op, t


def test_unplug_reports_link_lost_once_and_keeps_running():
    link, op, t = make()
    op.port.lines = ["MODE,1"]
    assert link.read_lines() == ["MODE,1"]
    op.port.broken = True                       # USB 뽑힘
    op.available = False
    assert link.read_lines() == ["LINK,LOST"]   # 앱은 꺼지지 않고 신호 끊김으로 받음
    assert not link.connected
    assert link.read_lines() == []              # 한 번만
    link.send("J1\n")                            # 끊긴 동안 판정은 버림 (예외 없음)
    t[0] = 5.0
    assert link.read_lines() == []              # 아직 못 염


def test_reconnects_after_interval():
    link, op, t = make()
    op.port.broken = True
    op.available = False
    link.read_lines()
    op.available = True                          # 다시 꽂음
    t[0] = 1.0
    link.read_lines()
    assert not link.connected                    # 2초 전에는 다시 열지 않음
    t[0] = 2.5
    link.read_lines()
    assert link.connected and op.opened == ["COM5", "COM5"]
    op.port.lines = ["MODE,1", "LINK,OK"]
    assert link.read_lines() == ["MODE,1", "LINK,OK"]
    link.send("J3\n")
    assert op.port.sent == ["J3"]


def test_send_failure_also_drops():
    link, op, _ = make()
    op.port.broken = True
    link.send("J0\n")
    assert not link.connected
    assert link.read_lines() == ["LINK,LOST"]


def test_finds_new_port_when_not_fixed():
    link, op, t = make(find_port=lambda: "COM7")      # 처음은 COM5로 열고, 다시 찾을 때는 COM7
    op.port.broken = True
    link.read_lines()                            # 끊김
    t[0] = 3.0
    link.read_lines()                            # 다시 꽂으니 COM 번호가 바뀜
    assert link.connected and op.opened[-1] == "COM7" and link.port == "COM7"


def test_start_without_port_open():
    t = [0.0]
    op = Opener()
    op.available = False
    link = ReconnectingLink("COM5", open_link=op, clock=lambda: t[0])
    assert not link.connected
    assert link.read_lines() == ["LINK,LOST"]
    op.available = True
    t[0] = 2.0
    link.read_lines()
    assert link.connected


class FakeSerial:
    def __init__(self):
        self.sent = ""
        self._rx = b""

    def feed(self, text):
        self._rx += (text + "\r\n").encode("utf-8")

    @property
    def in_waiting(self):
        return len(self._rx)

    def read(self, n):
        out, self._rx = self._rx[:n], self._rx[n:]
        return out

    def write(self, data):
        self.sent += data.decode("ascii")


def test_unplug_stops_simple_belt():
    """간단 벨트 펌웨어: 게이트웨이가 빠지면 ModeFollower가 벨트에 s (신호 끊김 HB)."""
    ser = FakeSerial()
    belt = ConveyorIrLink(ser=ser, clock=lambda: 0.0)
    belt.send("RESET\n")
    ser.feed("시작")
    belt.read_lines()
    link, op, _ = make()
    follow = ModeFollower(link, belt)
    op.port.broken = True
    op.available = False
    assert follow.read_lines() == ["LINK,LOST"]
    assert ser.sent == "rs"
    ser.feed("정지")
    assert "EVT,STOP,HB" in belt.read_lines()
