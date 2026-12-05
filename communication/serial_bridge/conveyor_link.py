"""간단 벨트 펌웨어(code/arduino/conveyor_ir_one) 번역기.

이 펌웨어는 팀 규격 펌웨어(safety/belt_controller)와 말이 다르다.
  노트북 → 우노: r 시작, s 정지 (9600bps, 줄바꿈 없음)
  우노 → 노트북: 한글 문장 ("시작", "정지", "사람 감지됨", "비상정지", "감지 해제",
                 "센서 감지 중이라 시작할 수 없음", 켤 때 "r: 시작 / s: 정지 ...")
그래서 앱(LineRunner·LineController)이 쓰는 규격 메시지(protocol.md 4절)로 서로 바꿔 준다.
  RESET → r,  HOLD → s,  PAUSE → s,  GO → r,  PING → (노트북이 바로 PONG)
  "시작" → EVT,RUN   "정지" → EVT,STOP,<원인> 또는 EVT,PAUSE   "비상정지" → EVT,STOP,IR
  "센서 감지 중이라 시작할 수 없음" → RESET,REFUSED,IR   켤 때 문구 → EVT,STOP,POWERON
  1초마다 STATE,<RUN|PAUSE|STOP>,N 을 만들어 넣는다 (펌웨어는 주기 출력이 없음)

★ 안전: 이 펌웨어는 게이트웨이 모드 핀·하트비트를 읽지 않는다. 손 3 모드 2·3, 신호 끊김, 정지 거리에서
  벨트를 멈추는 것은 ModeFollower가 노트북에서 s를 보내는 것뿐이다 (노트북이 죽으면 이 정지는 없다).
  우노 안에서 동작하는 정지는 적외선 센서(D12)와 비상정지 버튼(전원 차단)뿐이다.
  safety_rules.md의 정지 경로를 만족하지 않으므로 시험·시연용으로만 쓴다.
"""
from __future__ import annotations

import logging
import time
from collections import deque

from common import protocol as p

log = logging.getLogger("conveyor_link")


class ConveyorIrLink:
    """SerialLink 자리에 넣는다 (send / read_lines). is_sim=False라 대시보드에는 '실제 우노'로 보인다."""

    is_sim = False

    def __init__(self, port: str | None = None, baud: int = 9600, state_period_ms: int = 1000, ser=None,
                 clock=time.monotonic):
        if ser is None:
            import serial  # pyserial, 사용할 때만 import

            ser = serial.Serial(port, baud, timeout=0)     # 포트를 열면 우노가 재부팅된다 (정지 상태로 시작)
        self.ser = ser
        self.clock = clock
        self.state_period_s = state_period_ms / 1000
        self.run = "STOP"
        self.latch: str | None = "POWERON"
        self.ir = False                    # 적외선 센서가 지금 사람을 보는 중
        # ModeFollower가 가져가는 적외선 사건 (2026-12-05)
        self.ir_lock_pending = False       # 돌던 벨트를 적외선이 멈춤 → 손 3을 점검 잠금(3)으로 (게이트웨이 L3)
                                           # 멈춰 있을 때의 사람 감지는 잠그지 않는다 (병 빼기 등, 2026-12-05)
        self.ir_halted = False             # 적외선이 돌던 벨트를 멈춤 → 얼굴·따봉으로 다시 출발할 수 있음
        self._stop_why: str | None = None  # 우리가 s를 보낸 이유 (HOLD, PAUSE, MODE, HB, ULTRASONIC)
        # 손 3 모드 (ModeFollower가 채움, 2026-12-05). 게이트웨이가 붙어 있으면 손 3이 모드 1일 때만 출발한다.
        # 팀 펌웨어가 "모드 핀 01일 때만 RESET"(RESET,REFUSED,mode not 1)인 것과 같게. 게이트웨이 없이 벨트만
        # 시험할 때(require_hand = False)는 막지 않는다.
        self.require_hand = False
        self.hand_mode: int | None = None  # None = 손 3 신호 없음
        self._buf = b""
        self._out: deque[str] = deque()
        self._last_state = -1e9

    # ---------- 노트북 → 우노 ----------
    def _write(self, ch: str) -> None:
        self.ser.write(ch.encode("ascii"))

    def send(self, text: str) -> None:
        cmd = text.strip()
        if cmd == "PING":
            self._out.append("PONG")
        elif cmd == "RESET":
            if self.run == "RUN":
                self._out.append("RESET,REFUSED,not latched")
            elif not self.hand_ok():
                self._out.append("RESET,REFUSED,mode not 1" if self.hand_mode is not None
                                 else "RESET,REFUSED,no heartbeat")
            else:
                self._write("r")
        elif cmd == "GO":
            if self.run == "PAUSE" and self.hand_ok():
                self._write("r")
        elif cmd == "PAUSE":
            if self.run == "RUN":
                self._stop_why = "PAUSE"
                self._write("s")
        elif cmd == "HOLD":
            self.stop("HOLD")

    def hand_ok(self) -> bool:
        """출발해도 되는 손 3 모드인가 (게이트웨이가 없으면 늘 True)."""
        return not self.require_hand or self.hand_mode == p.Mode.AUTO

    def stop(self, cause: str) -> None:
        """벨트를 멈추고 잠김으로 둔다 (다시 돌리려면 대시보드 '벨트 출발' = r)."""
        if self.run == "STOP":
            if self.latch in ("MODE", "IR") and cause != "MODE":
                self.latch = cause      # 일시 정지·적외선 정지 중 대시보드 정지 등 → 손 3 OK로 다시 출발하지 않게
            return
        self._stop_why = cause
        self._write("s")

    # ---------- 우노 → 노트북 ----------
    def _on_line(self, text: str) -> None:
        if text.startswith("r:"):                         # 켤 때 안내 문구 = 재부팅됨
            self.run, self.latch, self._stop_why = "STOP", "POWERON", None
            self._out.append("EVT,STOP,POWERON")
        elif text == "시작":
            self.run, self.latch, self._stop_why = "RUN", None, None
            self._out.append("EVT,RUN")
        elif text == "비상정지":
            self.run, self.latch = "STOP", "IR"
            self.ir_lock_pending = self.ir_halted = True
            self._out.append("EVT,STOP,IR")
        elif text == "정지":
            why, self._stop_why = self._stop_why, None
            if why == "PAUSE":
                self.run = "PAUSE"
                self._out.append("EVT,PAUSE")
            elif self.run != "STOP":
                self.run, self.latch = "STOP", why or "HOLD"
                self._out.append(f"EVT,STOP,{self.latch}")
        elif text == "사람 감지됨":
            self.ir = True
            log.warning("우노 적외선 센서: 사람 감지")
        elif text == "감지 해제":
            self.ir = False
            log.info("우노 적외선 센서: 감지 해제")
        elif text.startswith("센서 감지 중"):
            self._out.append("RESET,REFUSED,IR")
        else:
            log.info("우노: %s", text)

    def read_lines(self) -> list[str]:
        self._buf += self.ser.read(self.ser.in_waiting or 0)
        *lines, self._buf = self._buf.split(b"\n")
        for ln in lines:
            text = ln.decode("utf-8", "ignore").strip()
            if text:
                self._on_line(text)
        now = self.clock()
        if now - self._last_state >= self.state_period_s:
            self._last_state = now
            self._out.append(f"STATE,{self.run},N")
        out = list(self._out)
        self._out.clear()
        return out


class ModeFollower:
    """게이트웨이 링크를 감싼다. 손 3이 멈추라고 하면 간단 펌웨어 벨트에 s를 보낸다.

    팀 펌웨어는 게이트웨이 모드 핀·하트비트로 스스로 멈추지만, 간단 펌웨어는 핀을 읽지 않기 때문이다.
    모드 2·3, 신호 끊김(LINK,LOST), 정지 거리(DNG,2)에서 멈춘다.

    적외선 → 손 모드 (2026-12-05): 벨트가 도는 중 우노 적외선이 사람을 감지해 멈추면("비상정지") 게이트웨이에
    L3을 보내 손 3을 점검 잠금(3)으로 바꾼다 (라디오 lock). 벨트가 멈춰 있을 때의 감지는 잠그지 않는다.
    벨트는 우노가 이미 멈췄고, 손 모드를 벨트와 맞추는 용도다 (정지 수단 아님).

    다시 출발 (2026-12-05 팀 요청): 벨트가 돌던 중 모드 2(주먹)·모드 3(손바닥)·적외선으로 멈췄으면, 그 뒤 손 3이
    모드 1(따봉)이 될 때 r. 손 3은 모드 3에서 바로 1로 가지 않으므로 비상은 관리자 얼굴(→ 2) → 따봉(→ 1) 순서가 된다.
    신호 끊김·정지 거리·대시보드 정지로 멈췄으면 저절로 출발하지 않는다 (대시보드 '벨트 출발').
    대시보드 '벨트 출발'(RESET)도 손 3이 모드 1일 때만 r (아니면 RESET,REFUSED,mode not 1, 신호 없으면 no heartbeat).
    ★ 팀 규격(safety_rules.md: 재가동은 리셋 버튼으로만)과 다르다. 간단 펌웨어 시험·시연에서만 쓴다.
    """

    def __init__(self, gateway, belt: ConveyorIrLink):
        self.gateway, self.belt = gateway, belt
        belt.require_hand = True        # 대시보드 '벨트 출발'도 손 3이 모드 1일 때만 (2026-12-05)
        self.resume_on_auto = False     # 돌던 벨트를 모드 2·3·적외선이 멈췄음 → 모드 1이 되면 다시 출발

    def send(self, text: str) -> None:
        self.gateway.send(text)

    def _halt(self, cause: str) -> None:
        self.resume_on_auto = False
        self.belt.stop(cause)

    def _take_ir(self) -> None:
        if self.belt.ir_halted:
            self.belt.ir_halted = False
            self.resume_on_auto = True
        if self.belt.ir_lock_pending:
            self.belt.ir_lock_pending = False
            log.warning("우노 적외선 사람 감지 → 손 3 점검 잠금(3) 요청 (%s)", p.gateway_lock())
            self.gateway.send(p.gateway_lock() + "\n")

    def read_lines(self) -> list[str]:
        self._take_ir()
        lines = self.gateway.read_lines()
        for line in lines:
            msg = p.parse_gateway_line(line)
            if msg is None:
                continue
            if msg.kind == "MODE":
                self.belt.hand_mode = msg.a
            elif msg.kind == "LINK" and not msg.a:
                self.belt.hand_mode = None
            if msg.kind == "MODE" and msg.a in (p.Mode.PAUSE, p.Mode.LOCKOUT):
                if self.belt.run == "RUN":
                    self.resume_on_auto = True
                self.belt.stop("MODE")
            elif msg.kind == "MODE" and msg.a == p.Mode.AUTO:
                # 멈춘 뒤 다른 이유(신호 끊김·대시보드 정지 등)로 바뀌었으면 다시 출발하지 않는다
                if self.resume_on_auto and self.belt.run == "STOP" and self.belt.latch in ("MODE", "IR"):
                    log.info("손 3 따봉(모드 1) → 주먹·손바닥·적외선으로 멈췄던 벨트 다시 출발")
                    self.belt.send("RESET")
                self.resume_on_auto = False
            elif msg.kind == "MODE":
                self._halt("MODE")
            elif msg.kind == "LINK" and not msg.a:
                self._halt("HB")
            elif msg.kind == "DANGER" and msg.a == p.Danger.STOP:
                self._halt("MODE")
        return lines
