"""시리얼 연결. 한 줄 = 한 메시지 (docs/spec/protocol.md 2·4절).

실제 연결(SerialLink)과 모의 연결(FakeLink)이 같은 메서드를 가진다:
  send(text)       : 한 줄 보내기 (끝에 \\n 포함)
  read_lines()     : 지금까지 받은 줄 목록 (막히지 않음)
"""
from __future__ import annotations

import logging
import time
from collections import deque

log = logging.getLogger("serial_link")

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


class ReconnectingLink:
    """게이트웨이 USB가 빠지거나 잠깐 끊겨도 앱이 꺼지지 않게 SerialLink를 감싼다 (2026-12-05).

    - 읽기·쓰기에서 시리얼 오류(OSError, pyserial SerialException 포함)가 나면 포트를 닫고
      앱에 `LINK,LOST`를 한 번 넘긴다 → 상태 머신은 신호 끊김(ERROR LINK_LOST)으로 기록하고,
      간단 벨트 펌웨어면 ModeFollower가 벨트를 멈춘다. (팀 펌웨어는 게이트웨이 하트비트가 끊겨 우노가 스스로 멈춤)
      새 메시지가 아니다: 게이트웨이가 손 3 신호를 놓쳤을 때 보내는 것과 같은 줄이다.
    - 끊긴 동안 보내는 줄(판정 J0~J4 등)은 버리고 경고만 남긴다 (손이 날개판을 움직이지 않음).
    - `retry_ms`마다 다시 연다. find_port가 있으면(포트를 정하지 않았을 때) 매번 micro:bit 포트를 다시 찾는다
      (다시 꽂으면 COM 번호가 바뀔 수 있음). 다시 연결되면 게이트웨이가 MODE·LINK를 다시 보낸다.
    처음 열 때 실패해도 끊긴 상태로 시작한다.
    """

    def __init__(self, port: str | None, baud: int = 115200, retry_ms: int = 2000, find_port=None,
                 open_link=None, clock=time.monotonic):
        self.port, self.baud = port, baud
        self.retry_s = retry_ms / 1000
        self.find_port = find_port
        self.open_link = open_link or SerialLink
        self.clock = clock
        self.link = None
        self._pending: list[str] = []
        self._next_try = 0.0
        try:
            self.link = self.open_link(port, baud)
        except OSError as e:
            self._drop(e)

    @property
    def connected(self) -> bool:
        return self.link is not None

    def _drop(self, err: Exception) -> None:
        log.warning("게이트웨이 연결 끊김 (%s): %s. %.0f초마다 다시 연결합니다", self.port, err, self.retry_s)
        ser = getattr(self.link, "ser", None)
        if ser is not None:
            try:
                ser.close()
            except Exception:  # noqa: BLE001  (이미 빠진 포트는 닫기도 실패할 수 있음)
                pass
        self.link = None
        self._pending.append("LINK,LOST")
        self._next_try = self.clock() + self.retry_s

    def _try_reopen(self) -> None:
        now = self.clock()
        if now < self._next_try:
            return
        self._next_try = now + self.retry_s
        port = (self.find_port() if self.find_port else None) or self.port
        if not port:
            return
        try:
            self.link = self.open_link(port, self.baud)
        except OSError:
            return
        self.port = port
        log.info("게이트웨이 다시 연결: %s", port)

    def send(self, text: str) -> None:
        if self.link is None:
            log.warning("게이트웨이 끊김: %s 보내지 못함", text.strip())
            return
        try:
            self.link.send(text)
        except OSError as e:
            self._drop(e)

    def read_lines(self) -> list[str]:
        if self.link is None:
            self._try_reopen()
        lines: list[str] = []
        if self.link is not None:
            try:
                lines = self.link.read_lines()
            except OSError as e:
                self._drop(e)
        out, self._pending = self._pending + lines, []
        return out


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
