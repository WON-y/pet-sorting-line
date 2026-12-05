"""SQLite 저장·집계 (docs/spec/data_and_logging.md 1·2절).

이 SQLite가 기본 저장소다. Supabase는 바꿔 끼우지 않고 사본으로 함께 올린다 (supabase_mirror.py, 2026-11-29):
인터넷이 끊겨도 기록·대시보드가 그대로 동작하고, 판정 루프가 네트워크를 기다리지 않게 하려고.
"""
from __future__ import annotations

import json
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL, topic TEXT NOT NULL, type TEXT NOT NULL,
  bottle INTEGER, payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
CREATE INDEX IF NOT EXISTS idx_events_type ON events(type);
CREATE TABLE IF NOT EXISTS captures (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id INTEGER, ts TEXT NOT NULL, bottle INTEGER,
  img TEXT NOT NULL, full TEXT,
  pred_cls TEXT, conf REAL, code TEXT, trigger TEXT,
  label TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_captures_label ON captures(label);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL, ip TEXT, email TEXT, role TEXT,
  action TEXT NOT NULL, ok INTEGER NOT NULL, detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit(ts);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

CLASSES = ("clear_nolabel", "clear_label", "color_nolabel", "color_label")   # modes_and_states.md 4절
LABELS = CLASSES + ("exclude", "")       # exclude = 학습에서 뺌 (흐림·잘림 등), "" = 아직 확인 안 함
MANIFEST_COLUMNS = ("file", "group", "source", "license", "is_pet", "is_clear", "has_label", "has_content",
                    "split", "removed")


class Store:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.conn.executescript(SCHEMA)

    def add(self, topic: str, etype: str, payload: dict) -> int:
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO events (ts, topic, type, bottle, payload) VALUES (?,?,?,?,?)",
                (payload.get("ts", ""), topic, etype, payload.get("id"), json.dumps(payload, ensure_ascii=False)),
            )
            event_id = cur.lastrowid
            if etype == "JUDGMENT" and payload.get("img"):
                self.conn.execute(
                    "INSERT INTO captures (event_id, ts, bottle, img, full, pred_cls, conf, code, trigger)"
                    " VALUES (?,?,?,?,?,?,?,?,?)",
                    (event_id, payload.get("ts", ""), payload.get("id"), payload["img"], payload.get("full"),
                     payload.get("cls"), payload.get("conf"), payload.get("code"), payload.get("trigger")),
                )
            self.conn.commit()
        return event_id

    # ---------- 집계 초기화 (기록은 지우지 않고 "여기부터 센다" 표시만) ----------
    def since(self) -> dict | None:
        """집계 시작 표시 {"id": 이 id보다 큰 이벤트만 셈, "ts": 누른 시각} 또는 None(처음부터)."""
        with self.lock:
            row = self.conn.execute("SELECT value FROM meta WHERE key = 'stats_since'").fetchone()
        return json.loads(row[0]) if row else None

    def reset_stats(self, ts: str) -> dict:
        with self.lock:
            last = self.conn.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0]
            mark = {"id": last, "ts": ts}
            self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('stats_since', ?)", (json.dumps(mark),))
            self.conn.commit()
        return mark

    def restore_stats(self) -> None:
        with self.lock:
            self.conn.execute("DELETE FROM meta WHERE key = 'stats_since'")
            self.conn.commit()

    def _since_id(self) -> int:
        s = self.since()
        return int(s["id"]) if s else 0

    def events(self, etype: str | None = None, limit: int = 50) -> list[dict]:
        q, args = "SELECT * FROM events WHERE id > ?", [self._since_id()]
        if etype:
            q, args = q + " AND type = ?", [*args, etype]
        q += " ORDER BY id DESC LIMIT ?"
        with self.lock:
            rows = self.conn.execute(q, [*args, limit]).fetchall()
        return [dict(r) | {"payload": json.loads(r["payload"])} for r in rows]

    def summary(self) -> dict:
        since = self.since()
        sid = int(since["id"]) if since else 0
        with self.lock:
            codes = {r[0]: r[1] for r in self.conn.execute(
                "SELECT json_extract(payload,'$.code'), COUNT(*) FROM events WHERE type='JUDGMENT' AND id > ?"
                " GROUP BY 1", (sid,))}
            stops = {r[0]: r[1] for r in self.conn.execute(
                "SELECT json_extract(payload,'$.cause'), COUNT(*) FROM events WHERE type='STOP' AND id > ? GROUP BY 1",
                (sid,))}
            warns = self.conn.execute("SELECT COUNT(*) FROM events WHERE type='WARN' AND id > ?", (sid,)).fetchone()[0]
            caps = self.conn.execute(
                "SELECT COUNT(*), SUM(label != ''), SUM(label != '' AND label != 'exclude' AND label != pred_cls)"
                " FROM captures").fetchone()
        total = sum(codes.values())
        return {
            "bins": {c: codes.get(c, 0) for c in ("OK", "CO", "NG", "RE")},
            "total": total,
            "recheck_rate": round(codes.get("RE", 0) / total, 3) if total else 0.0,
            "stops": sum(stops.values()), "stops_by_cause": stops,
            "near_miss": warns + sum(stops.values()),
            "captures": {"total": caps[0] or 0, "labeled": caps[1] or 0, "wrong": caps[2] or 0},
            "since": since,          # 집계 초기화 시각 (None = 처음부터). 사진·정답 수는 초기화와 상관없이 전체
        }

    # ---------- 재학습용 사진 ----------
    def captures(self, limit: int = 50, unlabeled: bool = False) -> list[dict]:
        q = "SELECT * FROM captures" + (" WHERE label = ''" if unlabeled else "") + " ORDER BY id DESC LIMIT ?"
        with self.lock:
            return [dict(r) for r in self.conn.execute(q, [limit]).fetchall()]

    def capture_img(self, capture_id: int) -> str | None:
        """사진 경로 (Supabase 사본에서 같은 사진을 찾는 열쇠)."""
        with self.lock:
            row = self.conn.execute("SELECT img FROM captures WHERE id = ?", (capture_id,)).fetchone()
        return row[0] if row else None

    def set_label(self, capture_id: int, label: str) -> bool:
        if label not in LABELS:
            raise ValueError(f"정답은 {LABELS} 중 하나")
        with self.lock:
            cur = self.conn.execute("UPDATE captures SET label = ? WHERE id = ?", (label, capture_id))
            self.conn.commit()
        return cur.rowcount == 1

    def manifest_rows(self) -> list[dict]:
        """사람이 정답을 단 사진만 training/manifest.csv 형식으로 (source=belt)."""
        with self.lock:
            rows = self.conn.execute("SELECT img, label FROM captures WHERE label != '' ORDER BY id").fetchall()
        out = []
        for img, label in rows:
            known = label in CLASSES
            out.append({
                "file": img, "group": "", "source": "belt", "license": "team", "is_pet": 1,
                "is_clear": int(label.startswith("clear")) if known else "",
                "has_label": int(label.endswith("_label")) if known else "",
                "has_content": "", "split": "", "removed": "" if known else "review",
            })
        return out

    # ---------- 감사 기록 (로그인·조작, dashboard/app/auth.py) ----------
    def add_audit(self, ts: str, ip: str, email: str, role: str, action: str, ok: bool, detail: str = "") -> None:
        """누가·언제·무엇을 했는지. 비밀번호·세션 값은 넣지 않는다."""
        with self.lock:
            self.conn.execute("INSERT INTO audit (ts, ip, email, role, action, ok, detail) VALUES (?,?,?,?,?,?,?)",
                              (ts, ip, email, role, action, int(ok), detail))
            self.conn.commit()

    def audit(self, limit: int = 100) -> list[dict]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) | {"ok": bool(r["ok"])} for r in rows]
