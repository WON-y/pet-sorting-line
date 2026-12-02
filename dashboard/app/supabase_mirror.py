"""Supabase 사본 기록 (docs/spec/data_and_logging.md 4절).

로컬 SQLite(Store)가 기본 저장소이고, 이 클래스는 같은 기록을 Supabase에 **백그라운드로** 한 번 더 올린다.
- 판정 루프를 막지 않는다: add()·set_label()은 큐에 넣기만 하고, 별도 스레드가 HTTP로 보낸다.
- 인터넷이 끊기면 기다렸다가 다시 보낸다 (네트워크 오류·5xx·429). 큐가 꽉 차면 오래된 것부터 버리고 경고.
- 요청 형식이 틀린 4xx는 다시 보내도 안 되므로 경고 후 버린다.
- 사진은 Storage 버킷에 같은 경로(YYYYMMDD/W_..._crop.jpg)로 올리고, captures.img·full에는 경로만 넣는다.

필요한 것 (Supabase 쪽 준비는 data_and_logging.md 4절의 SQL):
- 환경 변수 SUPABASE_URL, SUPABASE_SERVICE_KEY (.env, 깃허브에 올리지 않음).
  비밀 키라 브라우저(대시보드 HTML)에는 절대 넣지 않는다.
- 추가 패키지 없음 (표준 라이브러리 urllib만 사용).

안전 경로가 아니다. 기록·표시용이다.
"""
from __future__ import annotations

import collections
import json
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger("dashboard.supabase")

# request(method, url, headers, body) -> (status, 응답 본문 bytes). 네트워크 오류는 OSError로 올린다.
Requester = Callable[[str, str, dict, bytes | None], tuple[int, bytes]]


def _urllib_request(method: str, url: str, headers: dict, body: bytes | None, timeout: float = 10.0
                    ) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class PermanentError(Exception):
    """다시 보내도 성공하지 않는 오류 (요청 형식·권한). 그 항목은 버린다."""


def _retryable(status: int) -> bool:
    return status >= 500 or status in (408, 429)


class SupabaseMirror:
    def __init__(self, url: str, key: str, capture_dir: str | Path = "data/captures", bucket: str = "captures",
                 upload_images: bool = True, queue_max: int = 1000, retry_max_s: float = 30.0,
                 request: Requester | None = None):
        self.base = url.rstrip("/")
        self.key = key
        self.capture_dir = Path(capture_dir)
        self.bucket, self.upload_images = bucket, upload_images
        self.retry_max_s = retry_max_s
        self._request = request or _urllib_request
        self._q: collections.deque = collections.deque(maxlen=queue_max)
        self._cv = threading.Condition()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.sent = self.dropped = 0
        self.last_error: str | None = None

    # ---------- 헤더 ----------
    def _headers(self, extra: dict | None = None) -> dict:
        h = {"apikey": self.key}
        if self.key.startswith("eyJ"):        # 예전 service_role 키(JWT)만 Authorization에도 넣는다
            h["Authorization"] = f"Bearer {self.key}"
        return h | (extra or {})

    # ---------- 바깥에서 부르는 것 (다른 스레드, 바로 돌아옴) ----------
    def add(self, topic: str, etype: str, payload: dict) -> None:
        self._put({"kind": "event", "topic": topic, "type": etype, "payload": payload})

    def set_label(self, img: str, label: str) -> None:
        self._put({"kind": "label", "img": img, "label": label})

    def _put(self, item: dict) -> None:
        with self._cv:
            if len(self._q) == self._q.maxlen:
                self.dropped += 1
                log.warning("Supabase 큐가 꽉 차 오래된 기록 1건을 버립니다 (인터넷 연결 확인)")
            self._q.append(item)
            self._cv.notify()

    def pending(self) -> int:
        with self._cv:
            return len(self._q)

    def info(self) -> dict:
        return {"pending": self.pending(), "sent": self.sent, "dropped": self.dropped, "error": self.last_error}

    # ---------- 백그라운드 스레드 ----------
    def start(self) -> SupabaseMirror:
        self._thread = threading.Thread(target=self._run, name="supabase", daemon=True)
        self._thread.start()
        return self

    def close(self, flush_s: float = 3.0) -> None:
        """남은 기록을 flush_s초까지 보내 보고 멈춘다."""
        end = time.monotonic() + flush_s
        while self.pending() and time.monotonic() < end and self._thread and self._thread.is_alive():
            time.sleep(0.05)
        self._stop.set()
        with self._cv:
            self._cv.notify()
        if self._thread:
            self._thread.join(1.0)

    def _run(self) -> None:
        delay = 1.0
        while not self._stop.is_set():
            with self._cv:
                while not self._q and not self._stop.is_set():
                    self._cv.wait(0.5)
                if self._stop.is_set():
                    return
                item = self._q[0]
            try:
                self.process(item)
            except OSError as e:               # 인터넷 끊김·5xx: 잠시 뒤 같은 항목을 다시 (이미 보낸 단계는 건너뜀)
                self.last_error = f"연결 실패, {delay:.0f}초 뒤 다시: {e}"
                log.warning("Supabase %s", self.last_error)
                self._stop.wait(delay)
                delay = min(delay * 2, self.retry_max_s)
                continue
            except Exception as e:             # PermanentError, 응답 해석 실패 등: 그 항목만 버리고 계속
                log.warning("Supabase 기록 실패 (버림): %s", e)
                self.last_error, self.dropped = str(e), self.dropped + 1
            else:
                self.sent += 1
                self.last_error = None
            delay = 1.0
            with self._cv:
                if self._q and self._q[0] is item:
                    self._q.popleft()

    # ---------- 실제 전송 (시험에서 직접 부름) ----------
    def process(self, item: dict) -> None:
        """항목 하나를 보낸다. 중간에 실패해 다시 부르면 끝난 단계(event_id, 올린 사진)는 건너뛴다."""
        if item["kind"] == "event":
            payload = item["payload"]
            if item.get("event_id") is None:
                item["event_id"] = self._insert_event(item["topic"], item["type"], payload)
            if item["type"] == "JUDGMENT" and payload.get("img"):
                self._insert_capture(item, payload)
        elif item["kind"] == "label":
            self._call("PATCH", "/rest/v1/captures?img=eq." + urllib.parse.quote(item["img"], safe=""),
                       {"label": item["label"]}, {"Prefer": "return=minimal"})

    def _call(self, method: str, path: str, body, extra_headers: dict | None = None) -> bytes:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = self._headers({"Content-Type": "application/json"} | (extra_headers or {}))
        status, resp = self._request(method, self.base + path, headers, data)
        return self._check(status, resp, f"{method} {path.split('?')[0]}")

    @staticmethod
    def _check(status: int, resp: bytes, what: str) -> bytes:
        if 200 <= status < 300:
            return resp
        msg = f"{what} → {status} {resp[:200].decode('utf-8', 'replace')}"
        if _retryable(status):
            raise OSError(msg)
        raise PermanentError(msg)

    def _insert_event(self, topic: str, etype: str, payload: dict) -> int:
        row = {"ts": payload.get("ts"), "topic": topic, "type": etype, "bottle": payload.get("id"),
               "payload": payload}
        resp = self._call("POST", "/rest/v1/events?select=id", row, {"Prefer": "return=representation"})
        return int(json.loads(resp)[0]["id"])

    def _insert_capture(self, item: dict, payload: dict) -> None:
        uploaded = item.setdefault("uploaded", set())
        if self.upload_images:
            for key in ("img", "full"):
                if payload.get(key) and key not in uploaded:
                    self._upload(payload[key])
                    uploaded.add(key)
        row = {"event_id": item["event_id"], "ts": payload.get("ts"), "bottle": payload.get("id"),
               "img": payload["img"], "full": payload.get("full"), "pred_cls": payload.get("cls"),
               "conf": payload.get("conf"), "code": payload.get("code"), "trigger": payload.get("trigger")}
        self._call("POST", "/rest/v1/captures", row, {"Prefer": "return=minimal"})

    def _upload(self, rel_path: str) -> None:
        f = (self.capture_dir / rel_path).resolve()
        if not f.is_relative_to(self.capture_dir.resolve()) or not f.is_file():
            log.warning("Supabase 사진 올리기 건너뜀 (파일 없음): %s", rel_path)
            return
        path = f"/storage/v1/object/{self.bucket}/" + urllib.parse.quote(rel_path)
        headers = self._headers({"Content-Type": "image/jpeg", "x-upsert": "true"})
        status, resp = self._request("POST", self.base + path, headers, f.read_bytes())
        self._check(status, resp, f"사진 {rel_path}")


def from_env(env: dict, capture_dir: str | Path, scfg: dict | None = None) -> SupabaseMirror | None:
    """SUPABASE_URL·SUPABASE_SERVICE_KEY가 둘 다 있으면 시작한 SupabaseMirror, 아니면 None."""
    url, key = env.get("SUPABASE_URL", "").strip(), env.get("SUPABASE_SERVICE_KEY", "").strip()
    if not url or not key:
        return None
    scfg = scfg or {}
    return SupabaseMirror(url, key, capture_dir, scfg.get("bucket", "captures"), bool(scfg.get("upload_images", True)),
                          int(scfg.get("queue_max", 1000))).start()
