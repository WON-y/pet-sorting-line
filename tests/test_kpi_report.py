"""KPI 집계 도구 (tools/kpi_report.py) — 대시보드 Store로 만든 기록으로 시험."""
from dashboard.app.store import Store
from tools.kpi_report import load, report, wilson


def judgment(i, cls, code, conf=0.9, shots=None):
    p = {"ts": f"2026-12-04T13:{i:02d}:00+09:00", "src": "app", "id": i, "cls": cls, "code": code,
         "conf": conf, "frames": 1, "trigger": "CAM", "img": f"x/{i}.jpg"}
    if shots:
        p |= {"shots": shots, "ms": 120 + i}
    return p


def test_wilson():
    assert wilson(0, 0) == (0.0, 0.0)
    lo, hi = wilson(9, 10)
    assert 0.55 < lo < 0.6 and 0.98 < hi <= 1.0


def test_report_counts_accuracy_recheck_and_leak(tmp_path):
    db = tmp_path / "pet.db"
    s = Store(str(db))
    rows = [("clear_nolabel", "OK"), ("clear_label", "NG"), ("clear_nolabel", "OK"),   # 3번: 라벨 병이 OK로 샘
            ("color_label", "CO"), ("clear_nolabel", "RE")]
    for i, (cls, code) in enumerate(rows, 1):
        shots = [{"cls": cls, "conf": 0.9, "sharp": 300.0, "used": True},
                 {"cls": "clear_label", "conf": 0.5, "sharp": 50.0, "used": False}]
        s.add("pet/judgment", "JUDGMENT", judgment(i, cls, code, shots=shots))
    s.add("pet/safety", "STOP", {"ts": "2026-12-04T13:10:00+09:00", "level": 2, "event": "STOP", "cause": "HB"})
    truth = ["clear_nolabel", "clear_label", "clear_label", "color_label", "clear_nolabel"]
    with s.lock:
        for i, t in enumerate(truth, 1):
            s.conn.execute("UPDATE captures SET label=? WHERE bottle=?", (t, i))
        s.conn.commit()

    judg, caps, others = load(db)
    assert len(judg) == 5 and len(caps) == 5 and others[0]["type"] == "STOP"
    text = report(judg, caps, others, name="시험")
    assert "재검사율 (N11, 목표 10% 이하)**: 20.0% (1/5" in text
    assert "(목표 0회)**: 1회 (clear_label)" in text
    assert "| clear_label | 50.0% (1/2" in text
    assert "판정에 쓴 장: 5/10장" in text and "HB 1회" in text

    # 기간 필터
    judg2, caps2, _ = load(db, since="2026-12-04T13:03", until="2026-12-04T13:05")
    assert [j["id"] for j in judg2] == [3, 4] and len(caps2) == 2


def test_report_without_labels(tmp_path):
    db = tmp_path / "pet.db"
    Store(str(db)).add("pet/judgment", "JUDGMENT", judgment(1, "clear_nolabel", "OK"))
    assert "정답 단 사진이 없습니다" in report(*load(db))
