"""대시보드 기록(SQLite)으로 KPI를 계산해 표로 낸다 (docs/tests/measurement_plan.md).

    py tools/kpi_report.py                                  # data/logs/pet.db 전체
    py tools/kpi_report.py --since 2026-12-04T13:00 --until 2026-12-04T13:30 --name "이동, 3장 평균"
    py tools/kpi_report.py --out docs/tests/results/2026-12-04_run1.md

- 정확도(N10)는 대시보드 '사진 정답 달기'로 사람이 정답(label)을 단 사진만 센다. `exclude`는 뺀다.
- 재검사율(N11) = 판정 코드 RE ÷ 전체 판정.
- 비율마다 95% 윌슨 신뢰구간을 붙인다. 표본이 적으면 구간이 넓다 → "몇 개로 쟀는지"를 같이 적기 위해서.
- 판정 기록의 shots(장별 결과, 2026-12-03)가 있으면 장 수·선명도·판정 시간도 낸다.
하드웨어·모델 없이 돈다 (표준 라이브러리만).
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
from collections import Counter
from pathlib import Path

CLASSES = ("clear_nolabel", "clear_label", "color_nolabel", "color_label")   # modes_and_states.md 4절
CLASS_TO_CODE = {"clear_nolabel": "OK", "clear_label": "NG", "color_nolabel": "CO", "color_label": "CO"}


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """비율 k/n의 95% 윌슨 신뢰구간 (0~1). n = 0이면 (0, 0)."""
    if n == 0:
        return 0.0, 0.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def pct(k: int, n: int) -> str:
    if n == 0:
        return "— (0개)"
    lo, hi = wilson(k, n)
    return f"{100 * k / n:.1f}% ({k}/{n}, 95% 구간 {100 * lo:.0f}~{100 * hi:.0f}%)"


def load(db: str | Path, since: str | None = None,
         until: str | None = None) -> tuple[list[dict], list[dict], list[dict]]:
    """(판정 payload 목록, 정답 단 사진 목록, 그 밖의 이벤트 목록). 시각은 ISO 문자열 앞부분 비교."""
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    where, args = [], []
    if since:
        where.append("ts >= ?")
        args.append(since)
    if until:
        where.append("ts < ?")
        args.append(until)
    w = (" WHERE " + " AND ".join(where)) if where else ""
    ev = [dict(r) for r in conn.execute(f"SELECT ts, type, payload FROM events{w} ORDER BY id", args)]
    caps = [dict(r) for r in conn.execute(
        f"SELECT ts, pred_cls, code, conf, label FROM captures{w} ORDER BY id", args)]
    conn.close()
    judg = [json.loads(e["payload"]) for e in ev if e["type"] == "JUDGMENT"]
    others = [e | {"payload": json.loads(e["payload"])} for e in ev if e["type"] != "JUDGMENT"]
    return judg, caps, others


def report(judg: list[dict], caps: list[dict], others: list[dict], name: str = "") -> str:
    out: list[str] = [f"# KPI 결과{' — ' + name if name else ''}", ""]
    if judg:
        out.append(f"- 기간: {judg[0].get('ts', '')} ~ {judg[-1].get('ts', '')}")
    out += [f"- 판정 수: {len(judg)}", ""]

    # N11 재검사율, 판정 코드 분포 (N14 대조용)
    codes = Counter(j.get("code") for j in judg)
    out += ["## 판정 코드 분포 (N11·N14)", "", "| 코드 | 개수 |", "| --- | --- |"]
    out += [f"| {c} | {codes.get(c, 0)} |" for c in ("OK", "NG", "CO", "RE")]
    out += ["", f"- **재검사율 (N11, 목표 10% 이하)**: {pct(codes.get('RE', 0), len(judg))}", ""]

    # N10 정확도 (사람 정답 기준)
    lab = [c for c in caps if c["label"] in CLASSES]
    out += ["## 분류 정확도 (N10, 사람이 정답 단 사진만)", ""]
    if not lab:
        out += ["- 정답 단 사진이 없습니다. 대시보드 '사진 정답 달기'에서 정답을 단 뒤 다시 돌리세요.", ""]
    else:
        out += ["| 정답 \\ 예측 | " + " | ".join(CLASSES) + " | 재검사(RE) |",
                "| --- |" + " --- |" * (len(CLASSES) + 1)]
        for t in CLASSES:
            row = [c for c in lab if c["label"] == t]
            cells = [str(sum(1 for c in row if c["code"] != "RE" and c["pred_cls"] == p)) for p in CLASSES]
            cells.append(str(sum(1 for c in row if c["code"] == "RE")))
            out.append(f"| {t} | " + " | ".join(cells) + " |")
        out.append("")
        out += ["| 클래스 | 정확도 (RE는 틀림으로 셈, 목표 90% 이상) |", "| --- | --- |"]
        for t in CLASSES:
            row = [c for c in lab if c["label"] == t]
            ok = sum(1 for c in row if c["code"] != "RE" and c["pred_cls"] == t)
            out.append(f"| {t} | {pct(ok, len(row))} |")
        # 판정 코드 기준 (분기 결과가 맞았는지): RE는 부적합 슈트로 가므로 '안전한 쪽'
        code_ok = sum(1 for c in lab if c["code"] == CLASS_TO_CODE[c["label"]])
        # 치명 오류: 라벨 있는 투명 병(또는 유색)이 적합(OK)으로 통과 → 재생원료 오염
        leak = [c for c in lab if c["label"] != "clear_nolabel" and c["code"] == "OK"]
        out += ["", f"- 판정 코드 일치율: {pct(code_ok, len(lab))}",
                f"- **부적합 병이 적합(OK)으로 통과 (목표 0회)**: {len(leak)}회 "
                f"({', '.join(sorted(Counter(c['label'] for c in leak))) or '없음'})", ""]

    # 여러 장 판정 (shots, 2026-12-03)
    sh = [j for j in judg if j.get("shots")]
    if sh:
        n_frames = [len(j["shots"]) for j in sh]
        sharp = [s["sharp"] for j in sh for s in j["shots"]]
        used = sum(1 for j in sh for s in j["shots"] if s.get("used"))
        ms = sorted(j["ms"] for j in sh if "ms" in j)
        changed = sum(1 for j in sh if len({s["cls"] for s in j["shots"]}) > 1)
        out += ["## 여러 장 판정", "",
                f"- 판정당 찍은 장 수: 평균 {sum(n_frames) / len(n_frames):.2f}장",
                f"- 장별 선명도: 중앙값 {sorted(sharp)[len(sharp) // 2]:.0f}, 최소 {min(sharp):.0f}",
                f"- 판정에 쓴 장: {used}/{len(sharp)}장 (나머지는 흐려서 뺌)",
                f"- 장마다 클래스가 달랐던 병: {pct(changed, len(sh))}"]
        if ms:
            out.append(f"- 찍고 판정하는 시간: 중앙값 {ms[len(ms) // 2]} ms, 최대 {ms[-1]} ms")
        out.append("")

    # 정지·모드·오류 (N1·N5·N7 기록 보조)
    types = Counter(e["type"] for e in others)
    stops = Counter(e["payload"].get("cause") for e in others if e["type"] == "STOP")
    out += ["## 그 밖의 이벤트", "", "| 종류 | 개수 |", "| --- | --- |"]
    out += [f"| {t} | {n} |" for t, n in sorted(types.items())]
    if stops:
        out += ["", "정지 원인: " + ", ".join(f"{k} {v}회" for k, v in stops.most_common())]
    late = sum(1 for e in others if e["type"] == "SORT" and e["payload"].get("late"))
    if late:
        out.append(f"\n- 판정을 늦게 보낸 병(late, 잘못 갔을 수 있음): {late}개")
    out.append("")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="대시보드 기록으로 KPI 표 만들기")
    ap.add_argument("--db", default="data/logs/pet.db")
    ap.add_argument("--since", help="이 시각부터 (예: 2026-12-04T13:00)")
    ap.add_argument("--until", help="이 시각 전까지")
    ap.add_argument("--name", default="", help="시험 이름 (조건). 예: '이동, 3장 평균, 노출 -5'")
    ap.add_argument("--out", help="마크다운 파일로 저장")
    a = ap.parse_args(argv)
    if not Path(a.db).is_file():
        raise SystemExit(f"기록 파일이 없습니다: {a.db} (앱을 돌린 노트북에서 실행하거나 --db로 경로를 주세요)")
    text =report(*load(a.db, a.since, a.until), name=a.name)
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(text, encoding="utf-8")
        print(f"저장: {a.out}")
    else:
        print(text)


if __name__ == "__main__":
    main()
