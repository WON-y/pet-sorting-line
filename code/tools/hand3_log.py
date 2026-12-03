"""손 3 분석 기록(MY_DATA.HTM) 정리.

손 3(`code/microbit/hand3_signal.ts`, LOG_ON = true)이 micro:bit 안에 남긴 기록을 읽어
"모드가 왜 바뀌었는지", "카메라가 무엇으로 읽었는지", "초음파가 몇 mm에서 걸렸는지"를 보여 준다.

    py code/tools/hand3_log.py E:/MY_DATA.HTM          # micro:bit 드라이브에서 바로
    py code/tools/hand3_log.py 저장한기록.csv --save   # --save: data/hand3_logs/에 CSV로 저장

MY_DATA.HTM 안에는 빈 틀용 머리줄과 다른 프로그램의 옛 기록이 섞여 있을 수 있어서,
두 번째 칸이 "H3"인 줄만 골라 쓴다.
"""

from __future__ import annotations

import argparse
import datetime as dt
from collections import Counter
from pathlib import Path

COLS = ["time", "test", "src", "ev", "raw", "id", "conf", "n", "mm", "mode", "dng", "why"]

# 수신호 모드(F)의 WonderCam 특징 학습 ID 이름 (hand3_signal.ts 머리 주석과 같게)
# 2026-12-02부터 모드 번호가 1 자동, 2 일시 정지, 3 점검 잠금 (저속 없앰). 그 전 기록은 예전 번호다.
# raw(학습 ID)는 그대로, id(번호)는 1·2·3 모드 (4 도움 요청 카드는 2026-12-03 없앰. 그 전 기록에만 있음).
# 2026-12-02 학습 ID를 모드 번호와 같게 다시 매김 (그 전 기록은 1 OK, 2 엄지 척, 3 주먹, 4 손바닥, 5 빈 배경).
SIGN = {0: "없음", 1: "OK", 2: "주먹", 3: "손바닥", 4: "빈 배경", 5: "사람만", 6: "사람만"}
MODE = {1: "자동", 2: "일시 정지", 3: "점검 잠금"}
WHY = {
    "sonar": "초음파 정지 거리",
    "btnA": "A 버튼",
    "btnAB": "A+B 비상용 잠금 해제",
    "face": "관리자 얼굴 + OK 2초 잠금 해제",
    "up1": "OK 2초 유지 + 예고",
    "cam2": "카메라가 주먹으로 읽음",
    "cam3": "카메라가 손바닥으로 읽음",
    "card2": "카드 2",
    "card3": "카드 3",
}
REJ = {
    "lock": "잠금 중이라 거절",
    "noauth": "관리자 얼굴 확인 없이 잠금 해제 시도",
    "near": "정지 거리에 사람이 있어 출발·해제 금지",
    "cancel": "예고 취소",
}
# ev "auth" = 손 4의 관리자 얼굴 확인을 처음 받음 (why "face", 2026-12-03). 예전 기록의 ev "help"(도움 요청)는 없앰
LOOKBACK_S = 1.5  # 모드가 바뀌기 전 몇 초 동안 카메라가 읽은 값을 보여 줄지


def parse(raw: bytes | str) -> list[dict]:
    """MY_DATA.HTM 또는 CSV 내용 → 기록 줄 목록 (시간순)."""
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
    text = text.replace("\xff", "\n").replace("\ufffd", "\n")
    rows = []
    for line in text.splitlines():
        parts = [p.strip() for p in line.strip().split(",")]
        if len(parts) != len(COLS) or parts[1] != "H3":
            continue
        row = dict(zip(COLS, parts, strict=True))
        try:
            row["time"] = float(row["time"])
            for k in ("raw", "id", "conf", "n", "mm", "mode", "dng"):
                row[k] = int(float(row[k]))
        except ValueError:
            continue
        rows.append(row)
    return sessions(rows)


def sessions(rows: list[dict]) -> list[dict]:
    """전원을 켤 때마다 시간이 0부터 다시 시작하므로 'boot' 줄로 회차(session)를 붙인다."""
    s = 0
    for r in rows:
        if r["ev"] == "boot":
            s += 1
        r["session"] = max(s, 1)
    return rows


def frame_runs(rows: list[dict]) -> list[dict]:
    """'f' 줄은 값이 바뀔 때만 남는다. 각 값이 몇 프레임 이어졌는지(다음 'f' 줄의 n)를 붙인다."""
    frames = [r for r in rows if r["ev"] == "f"]
    out = []
    for i, r in enumerate(frames):
        nxt = frames[i + 1] if i + 1 < len(frames) else None
        same = nxt is not None and nxt["session"] == r["session"]
        out.append({**r, "len": nxt["n"] if same else None})
    return out


def sign_name(src: str, i: int) -> str:
    if src == "N":
        return f"카드{i}" if i else "없음"
    return SIGN.get(i, f"ID{i}")


def describe_frames(runs: list[dict]) -> str:
    parts = []
    for r in runs:
        n = f"×{r['len']}" if r["len"] else ""
        mark = "" if r["id"] else " (무시)"
        parts.append(f"{sign_name(r['src'], r['raw'])} {r['conf']}%{n}{mark}")
    return " → ".join(parts) if parts else "(기록 없음)"


def report(rows: list[dict]) -> str:
    if not rows:
        return "H3 기록이 없습니다. 손 3에 LOG_ON = true 코드가 들어 있었는지, 드라이브가 맞는지 확인하세요."
    out = []
    runs = frame_runs(rows)
    n_sess = rows[-1]["session"]
    out.append(f"기록 {len(rows)}줄, 전원 켠 횟수 {n_sess}")

    # 1. 모드가 바뀐 순간과 그 직전 카메라 값
    out.append("\n[1] 모드가 바뀐 순간 (회차 | 시각 | 바뀐 모드 | 원인 | 직전 카메라 읽기)")
    for r in rows:
        if r["ev"] != "mode":
            continue
        before = [
            f for f in runs if f["session"] == r["session"] and r["time"] - LOOKBACK_S <= f["time"] <= r["time"]
        ]
        why = WHY.get(r["why"], r["why"])
        extra = f" (초음파 {r['mm']}mm)" if r["why"] == "sonar" else ""
        out.append(
            f"  {r['session']} | {r['time']:.1f}s | {r['mode']} {MODE.get(r['mode'], '')} | {why}{extra}"
            f" | {describe_frames(before)}"
        )

    # 2. 원인별 횟수
    causes = Counter(WHY.get(r["why"], r["why"]) for r in rows if r["ev"] == "mode")
    if causes:
        out.append("\n[2] 모드 변경 원인별 횟수")
        for k, v in causes.most_common():
            out.append(f"  {k}: {v}")

    # 3. 거절·취소
    rej = [r for r in rows if r["ev"] == "rej"]
    if rej:
        out.append("\n[3] 거절·취소")
        for k, v in Counter(r["why"] for r in rej).most_common():
            name = REJ.get(k) or (f"2초 유지 비율 부족 ({k[3:]}%, 80% 필요)" if k.startswith("pct") else k)
            out.append(f"  {name}: {v}")

    # 4. 카메라가 읽은 값 분포 (프레임 수 기준)
    dist: Counter = Counter()
    for r in runs:
        dist[sign_name(r["src"], r["raw"])] += r["len"] or 1
    if dist:
        total = sum(dist.values())
        out.append("\n[4] 카메라가 읽은 값 (프레임 수)")
        for k, v in dist.most_common():
            out.append(f"  {k}: {v} ({v * 100 // total}%)")

    # 5. 초음파
    dng = [r for r in rows if r["ev"] == "dng"]
    if dng:
        out.append("\n[5] 초음파 위험 단계 변화 (0 정상, 2 정지 20cm. 1 경고 40cm는 2026-12-03 없앰)")
        for r in dng:
            out.append(f"  {r['session']} | {r['time']:.1f}s | 단계 {r['dng']} | {r['why'].removeprefix('mm')}mm")

    # 6. 짚이는 원인
    out.append("\n[6] 짚이는 원인")
    hints = []
    if causes.get(WHY["sonar"]):
        hints.append(
            "초음파가 손을 사람 접근으로 봤습니다. "
            "수신호를 초음파 정면 20cm 밖에서 보이거나 초음파를 벨트 쪽으로 돌리세요."
        )
    if causes.get(WHY["cam2"]):
        hints.append(
            "카메라가 주먹으로 읽어 멈췄습니다. "
            "[1]의 직전 읽기에서 OK를 보일 때 '주먹'이 섞였는지 보고, 그 자리에서 다시 학습하세요."
        )
    if causes.get(WHY["cam3"]):
        hints.append(
            "카메라가 손바닥으로 읽어 잠겼습니다. "
            "손을 뺄 때·빈 화면이 '손바닥'으로 읽히면 그 장면을 ID 4(빈 배경)·5·6(사람만)으로 학습하세요."
        )
    if any(r["why"] == "noauth" for r in rej):
        auths = sum(1 for r in rows if r["ev"] == "auth")
        hints.append(
            f"점검 잠금 중 얼굴 확인 없이 OK를 보였습니다 (얼굴 확인 받음 {auths}번). "
            "손 4 카메라에 관리자 얼굴을 먼저 보이고, 확인(✓) 뒤 10초 안에 OK를 2초 보이세요."
        )
    if any(r["why"].startswith("pct") for r in rej):
        hints.append("2초 유지 중 같은 수신호 비율이 80%에 못 미쳤습니다. [4]에서 다른 값이 얼마나 섞이는지 보세요.")
    out.extend(f"  - {h}" for h in hints or ["특이한 점이 없습니다."])
    return "\n".join(out)


def save_csv(rows: list[dict], root: Path) -> Path:
    folder = root / "data" / "hand3_logs"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{dt.datetime.now():%Y-%m-%d_%H%M%S}_hand3.csv"
    lines = [",".join(COLS + ["session"])]
    lines += [",".join(str(r[k]) for k in COLS + ["session"]) for r in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="손 3 분석 기록 정리")
    ap.add_argument("path", help="MY_DATA.HTM 또는 CSV (예: E:/MY_DATA.HTM)")
    ap.add_argument("--save", action="store_true", help="data/hand3_logs/에 CSV로 저장")
    a = ap.parse_args(argv)
    rows = parse(Path(a.path).read_bytes())
    print(report(rows))
    if a.save and rows:
        print(f"\n저장: {save_csv(rows, Path(__file__).resolve().parents[2])}")


if __name__ == "__main__":
    main()
