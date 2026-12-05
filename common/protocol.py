"""통신·모드·판정 규격의 파이썬 구현.

기준 문서: docs/spec/protocol.md, docs/spec/modes_and_states.md
이 파일을 바꾸면 위 문서와 tests/test_protocol.py도 함께 고친다.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import IntEnum

KST = timezone(timedelta(hours=9))


# ---------- 운전 모드·안전 단계 (modes_and_states.md 1~3절) ----------
class Mode(IntEnum):
    """손 3이 라디오 `mode`로 보내는 번호 = 숫자 카드 번호. 도움 요청(카드 4)은 모드가 아니다(`help`).

    2026-12-02: 저속을 없애고 1 자동, 2 일시 정지, 3 점검 잠금으로 새로 매김.
    """
    AUTO = 1
    PAUSE = 2     # 일시 정지 (모드 핀 00, 우노 잠김)
    LOCKOUT = 3   # 점검 잠금 (모드 핀 11, 우노 잠김)


HELP_CARD = 4     # 예전 숫자 카드 4 = 도움 요청 (2026-12-03 없앰). 모드가 아님을 시험에서 확인하려고 남김


class Danger(IntEnum):
    NONE = 0
    WARN = 1
    STOP = 2


def effective_state(mode: Mode, danger: Danger) -> str:
    """우선순위: 위험 정지 > 점검 잠금 > 일시 정지 > 접근 경고 > 자동."""
    if danger == Danger.STOP:
        return "STOP"
    if mode == Mode.LOCKOUT:
        return "LOCKOUT"
    if mode == Mode.PAUSE:
        return "PAUSE"
    if danger == Danger.WARN:
        return "WARN"
    return "AUTO"


# ---------- 판정 (modes_and_states.md 4절, 4클래스·2단계 분기) ----------
CLASS_TO_CODE = {
    "clear_nolabel": "OK",
    "clear_label": "NG",
    "color_nolabel": "CO",
    "color_label": "CO",
}
RECHECK = "RE"
CODES = ("OK", "CO", "NG", "RE")
CODE_TO_HAND = {"OK": None, "CO": 1, "NG": 2, "RE": 2}

# 판정 번호 (protocol.md 1절). 게이트웨이 시리얼 J0~J4, 라디오 jdg 값의 끝자리, 손 1·2 분기 규칙에 쓰인다.
# 2(내용물 남음)는 손 2 코드에는 있지만 지금 모델에 없는 클래스라 노트북은 보내지 않는다.
CODE_TO_JDG = {"RE": 0, "OK": 1, "NG": 3, "CO": 4}
JDG_TO_CODE = {v: k for k, v in CODE_TO_JDG.items()}


# ---------- 라디오 (protocol.md 1절) ----------
# micro:bit radio.sendValue(이름, 숫자). 노트북은 라디오를 직접 쓰지 않고 게이트웨이 시리얼로만 본다.
# 2026-12-03: help(도움 요청) 없앰, auth(손 4 관리자 얼굴 확인 → 손 3 점검 잠금 해제) 추가. dng는 0/2만
# 2026-12-05: lock(게이트웨이 → 손 3 점검 잠금으로. 간단 벨트 펌웨어의 적외선 사람 감지) 추가
RADIO_NAMES = ("mode", "dng", "jdg", "auth", "lock")


def jdg_value(seq: int, code: str) -> int:
    """라디오 jdg 값 = 순번 × 10 + 판정 번호 (게이트웨이가 만든다. 모의·시험용)."""
    return (seq % 1000) * 10 + CODE_TO_JDG[code]


# ---------- 게이트웨이 시리얼 (protocol.md 2절) ----------
def encode_judgment(code: str) -> str:
    """노트북 → 게이트웨이 판정 한 줄 (줄바꿈은 보내는 쪽이 붙임). 예: NG → 'J3'."""
    if code not in CODE_TO_JDG:
        raise ValueError(f"판정 코드는 {CODES} 중 하나: {code!r}")
    return f"J{CODE_TO_JDG[code]}"


def gateway_lock() -> str:
    """노트북 → 게이트웨이: 손 3을 점검 잠금(3)으로 (라디오 lock = 1). 줄바꿈은 보내는 쪽이 붙임.

    간단 벨트 펌웨어(conveyor_ir)에서 돌던 벨트를 우노 적외선이 멈췄을 때만 보낸다 (2026-12-05).
    벨트가 멈춰 있을 때의 사람 감지에는 보내지 않는다.
    정지 수단이 아니다 (벨트는 우노가 이미 멈춤). 손 모드를 벨트와 맞추는 용도.
    """
    return "L3"


@dataclass(frozen=True)
class GatewayMsg:
    kind: str             # ACK, MODE, HELP, DANGER, LINK, ERR
    a: int | None = None  # ACK 순번, 모드 번호, 0/1, 위험 단계, LINK 1(OK)/0(LOST)
    b: int | None = None  # ACK 판정 번호


def parse_gateway_line(line: str) -> GatewayMsg | None:
    """게이트웨이 → 노트북 한 줄. 모르는 줄·범위 밖 값은 None (규격: 무시)."""
    parts = line.strip().split(",")
    head = parts[0]
    try:
        if head == "ACK" and len(parts) == 3:
            seq, jdg = int(parts[1]), int(parts[2])
            return GatewayMsg("ACK", seq, jdg) if 0 <= jdg <= 4 else None
        if head == "MODE" and len(parts) == 2:
            return GatewayMsg("MODE", int(Mode(int(parts[1]))))
        if head == "HELP" and len(parts) == 2 and parts[1] in ("0", "1"):
            return GatewayMsg("HELP", int(parts[1]))
        if head == "DNG" and len(parts) == 2:
            return GatewayMsg("DANGER", int(Danger(int(parts[1]))))
        if head == "LINK" and len(parts) == 2 and parts[1] in ("OK", "LOST"):
            return GatewayMsg("LINK", 1 if parts[1] == "OK" else 0)
        if head == "ERR":
            return GatewayMsg("ERR")
    except ValueError:
        return None
    return None


# ---------- 게이트웨이 → 우노 모드 핀 (protocol.md 3절) ----------
# (P1,P0) 2비트. 모드 번호 → 핀 값. 선이 빠지면 11(점검 잠금)로 읽혀 멈춘다.
# 10은 쓰지 않는다 (2026-12-02 저속 없앰). 우노는 10을 받으면 정지로 본다.
UNO_PIN_MODES = {1: 0b01, 2: 0b00, 3: 0b11}
UNO_RUN_MODES = (1,)            # 이 모드일 때만 리셋 버튼(또는 RESET 명령)으로 재가동할 수 있다

# ---------- 우노 시리얼 (protocol.md 4절) ----------
# RESET = 재가동 요청. 우노가 리셋 버튼과 같은 조건(모드 1, 하트비트, 비상정지)을 검사한다.
# 노트북은 대시보드를 노트북 앞(127.0.0.1)에서 연 사람이 누를 때만 보낸다 (safety_rules.md 1절 3, 2026-12).
ARDUINO_COMMANDS = ("PAUSE", "GO", "HOLD", "PING", "RESET")
STOP_CAUSES = ("POWERON", "HB", "MODE", "ESTOP", "HOLD", "IR")
BELT_STATES = ("RUN", "PAUSE", "STOP")


def arduino_cmd(cmd: str) -> str:
    if cmd not in ARDUINO_COMMANDS:
        raise ValueError(f"우노 명령은 {ARDUINO_COMMANDS} 중 하나: {cmd!r}")
    return cmd + "\n"


def parse_arduino_line(line: str) -> tuple[str, ...] | None:
    parts = tuple(line.strip().split(","))
    if not parts or parts[0] not in ("EVT", "STATE", "PONG", "RESET"):   # RESET,REFUSED,<이유>
        return None
    return parts


# ---------- MQTT (protocol.md 5절) ----------
TOPICS = ("judgment", "sort", "mode", "safety", "hand", "state")


def topic(name: str, prefix: str = "pet", sub: str | int | None = None) -> str:
    if name not in TOPICS:
        raise ValueError(f"토픽은 {TOPICS} 중 하나: {name!r}")
    return f"{prefix}/{name}" + (f"/{sub}" if sub is not None else "")


def now_iso() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


def event_type(topic_name: str, payload: dict) -> str:
    """MQTT 토픽 → DB events.type (data_and_logging.md 1절)."""
    leaf = topic_name.split("/")[1] if "/" in topic_name else topic_name
    if leaf == "safety":
        return str(payload.get("event", "STOP"))
    return {"judgment": "JUDGMENT", "sort": "SORT", "mode": "MODE", "hand": "HAND"}.get(leaf, "ERROR")
