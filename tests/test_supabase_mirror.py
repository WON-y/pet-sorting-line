"""Supabase 사본 기록 시험 (인터넷 없이 가짜 HTTP로)."""
import json
import os

import pytest

from common.config import load_env_file
from dashboard.app.supabase_mirror import PermanentError, SupabaseMirror, from_env

JUDGMENT = {"ts": "2026-11-29T14:03:05+09:00", "src": "app", "id": 12, "cls": "clear_label", "code": "NG",
            "conf": 0.93, "trigger": "CAM", "img": "20261129/W_20261129-140305_012_crop.jpg",
            "full": "20261129/W_20261129-140305_012_full.jpg"}


class FakeHttp:
    """요청을 기록한다. script 순서대로 None = 정상, "net" = 연결 끊김, 숫자 = 그 상태 코드 (비면 정상)."""

    def __init__(self, script=None):
        self.calls, self.script, self.next_id = [], list(script or []), 100

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        step = self.script.pop(0) if self.script else None
        if step == "net":
            raise OSError("연결 안 됨")
        if step is not None:
            return step, b'{"message":"err"}'
        if "/rest/v1/events" in url:
            self.next_id += 1
            return 201, json.dumps([{"id": self.next_id}]).encode()
        return 201, b""


def _photos(tmp_path):
    for key in ("img", "full"):
        f = tmp_path / JUDGMENT[key]
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"\xff\xd8jpeg")


def test_judgment_uploads_photos_then_rows(tmp_path):
    _photos(tmp_path)
    http = FakeHttp()
    m = SupabaseMirror("https://x.supabase.co/", "sb_secret_abc", tmp_path, request=http)
    m.process({"kind": "event", "topic": "pet/judgment", "type": "JUDGMENT", "payload": JUDGMENT})
    methods_urls = [(c[0], c[1].split("?")[0]) for c in http.calls]
    assert methods_urls == [
        ("POST", "https://x.supabase.co/rest/v1/events"),
        ("POST", "https://x.supabase.co/storage/v1/object/captures/20261129/W_20261129-140305_012_crop.jpg"),
        ("POST", "https://x.supabase.co/storage/v1/object/captures/20261129/W_20261129-140305_012_full.jpg"),
        ("POST", "https://x.supabase.co/rest/v1/captures"),
    ]
    event = json.loads(http.calls[0][3])
    assert event["type"] == "JUDGMENT" and event["bottle"] == 12 and event["payload"]["code"] == "NG"
    cap = json.loads(http.calls[3][3])
    assert cap["event_id"] == 101 and cap["pred_cls"] == "clear_label" and cap["img"] == JUDGMENT["img"]
    h = http.calls[0][2]
    assert h["apikey"] == "sb_secret_abc" and "Authorization" not in h   # 새 secret 키는 apikey로만


def test_legacy_jwt_key_also_in_authorization(tmp_path):
    http = FakeHttp()
    m = SupabaseMirror("https://x.supabase.co", "eyJhbGciOi.test", tmp_path, request=http)
    m.process({"kind": "event", "topic": "pet/safety", "type": "STOP", "payload": {"ts": "t", "cause": "HB"}})
    assert http.calls[0][2]["Authorization"] == "Bearer eyJhbGciOi.test"


def test_retry_does_not_duplicate_finished_steps(tmp_path):
    _photos(tmp_path)
    http = FakeHttp([None, None, "net"])            # 이벤트·사진1 성공, 사진2에서 끊김
    item = {"kind": "event", "topic": "pet/judgment", "type": "JUDGMENT", "payload": JUDGMENT}
    m = SupabaseMirror("https://x.supabase.co", "k", tmp_path, request=http)
    with pytest.raises(OSError):
        m.process(item)
    m.process(item)                                 # 다시: 이벤트·사진1은 건너뛰고 사진2·captures만
    urls = [c[1].split("?")[0].rsplit("/", 1)[-1] for c in http.calls]
    assert urls.count("events") == 1
    assert urls.count("W_20261129-140305_012_crop.jpg") == 1
    assert urls.count("W_20261129-140305_012_full.jpg") == 2 and urls[-1] == "captures"


def test_bad_request_is_permanent_server_error_retries(tmp_path):
    m = SupabaseMirror("https://x.supabase.co", "k", tmp_path, request=FakeHttp([400]))
    with pytest.raises(PermanentError):
        m.process({"kind": "event", "topic": "pet/mode", "type": "MODE", "payload": {"ts": "t"}})
    m = SupabaseMirror("https://x.supabase.co", "k", tmp_path, request=FakeHttp([503]))
    with pytest.raises(OSError):
        m.process({"kind": "event", "topic": "pet/mode", "type": "MODE", "payload": {"ts": "t"}})


def test_background_thread_retries_and_drops_bad_requests(tmp_path):
    http = FakeHttp(["net", None, 400])              # 1번째: 끊김 → 다시 → 성공, 2번째: 형식 오류 → 버림
    m = SupabaseMirror("https://x.supabase.co", "k", tmp_path, request=http)
    m.start()
    m.add("pet/safety", "WARN", {"ts": "t"})
    m.add("pet/mode", "MODE", {"ts": "t", "mode": 2})
    m.close(flush_s=5)
    assert m.pending() == 0
    assert m.dropped == 1 and m.sent == 1


def test_label_patch_by_img(tmp_path):
    http = FakeHttp()
    m = SupabaseMirror("https://x.supabase.co", "k", tmp_path, request=http)
    m.process({"kind": "label", "img": "20261129/W_a b_crop.jpg", "label": "clear_label"})
    method, url, _, body = http.calls[0]
    assert method == "PATCH" and "img=eq.20261129%2FW_a%20b_crop.jpg" in url
    assert json.loads(body) == {"label": "clear_label"}


def test_from_env_needs_both_values(tmp_path):
    assert from_env({}, tmp_path) is None
    assert from_env({"SUPABASE_URL": "https://x.supabase.co"}, tmp_path) is None
    m = from_env({"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_KEY": "k"}, tmp_path,
                 {"bucket": "b", "queue_max": 5})
    try:
        assert m is not None and m.bucket == "b" and m._q.maxlen == 5
    finally:
        m.close(flush_s=0)


def test_load_env_file_does_not_override(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("# 주석\nPET_T_A=1\nPET_T_B=\nPET_T_C='x y'\nPET_T_D=new\n", encoding="utf-8")
    for k in ("PET_T_A", "PET_T_B", "PET_T_C"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("PET_T_D", "old")
    assert load_env_file(f) == ["PET_T_A", "PET_T_C"]
    assert os.environ["PET_T_A"] == "1" and os.environ["PET_T_C"] == "x y"
    assert "PET_T_B" not in os.environ and os.environ["PET_T_D"] == "old"
    for k in ("PET_T_A", "PET_T_C"):
        monkeypatch.delenv(k)
