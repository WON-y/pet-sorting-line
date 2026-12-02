"""시리얼 연결. 한 줄 = 한 메시지 (docs/spec/protocol.md 2·4절).

실제 연결(SerialLink)과 모의 연결(FakeLink)이 같은 메서드를 가진다:
  send(text)       : 한 줄 보내기 (끝에 \\n 포함)
  read_lines()     : 지금까지 받은 줄 목록 (막히지 않음)
"""
from __future__ import annotations

from collections import deque

MICROBIT_VID = 0x0D28   # micro:bit USB(DAPLink) 제조사 번호


def find_microbit_port(ports=None) -> str | None:
    """USB로 꽂힌 micro:bit가 딱 하나면 그 포트 이름(예: COM5). 없거나 여러 개면 None.

    게이트웨이 포트(serial.gateway_port)를 비워 두었을 때 쓴다. 손 micro:bit를 같이 꽂아 두면
    어느 것이 게이트웨이인지 모르므로 고르지 않는다. ports: 시험용 (list_ports.comports() 대신).
    """
    if ports is None:
        from serial.tools import list_ports  # pyserial, 사용할 때만 import

        ports = list_ports.comports()
    found = [p.device for p in ports if getattr(p, "vid", None) == MICROBIT_VID]
    return found[0] if len(found) == 1 else None


class SerialLink:
    def __init__(self, port: str, baud: int = 115200):
        import serial  # pyserial, 사용할 때만 import

        self.ser = serial.Serial(port, baud, timeout=0)
        self._buf = b""

    def send(self, text: str) -> None:
        self.ser.write(text.encode("ascii"))

    def read_lines(self) -> list[str]:
        self._buf += self.ser.read(self.ser.in_waiting or 0)
        *lines, self._buf = self._buf.split(b"\n")
        return [ln.decode("ascii", "ignore").strip() for ln in lines if ln.strip()]


class FakeLink:
    """하드웨어 없이 시험·모의 실행용. inject()로 받은 줄을 흉내 내고, sent에 보낸 줄이 쌓인다."""

    def __init__(self):
        self.sent: list[str] = []
        self._incoming: deque[str] = deque()

    def inject(self, line: str) -> None:
        self._incoming.append(line)

    def send(self, text: str) -> None:
        self.sent.append(text.strip())

    def read_lines(self) -> list[str]:
        out = list(self._incoming)
        self._incoming.clear()
        return out
