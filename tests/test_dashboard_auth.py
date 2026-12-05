"""대시보드 로그인·권한 (Supabase 없이 가짜 응답으로)."""
import importlib
import json

import pytest

fastapi = pytest.importorskip("fastapi")

from dashboard.app import auth  # noqa: E402

H = {"X-Requested-With": "pet-dashboard"}
ACCOUNTS = {"admin@t.kr": ("pw-admin", "admin"), "view@t.kr": ("pw-view", None)}


def fake_supabase(calls):
    def request(method, url, headers, body):
        calls.append(url)
        assert headers["apikey"] == "anon-key" and "grant_type=password" in url
        d = json.loads(body)
        pw, role = ACCOUNTS.get(d["email"], (None, None))
        if pw is None or d["password"] != pw:
            return 400, b'{"error":"invalid_grant"}'
        meta = {"role": role} if role else {}
        return 200, json.dumps({"access_token": "x", "user": {"email": d["email"], "app_metadata": meta}}).encode()
    return request


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("CAPTURE_DIR", str(tmp_path / "cap"))
    monkeypatch.setenv("DISABLE_MQTT", "1")
    import dashboard.app.main as m
    m = importlib.reload(m)
    calls, clock = [], Clock()
    guard = auth.Guard(auth.SupabaseLogin("https://x.supabase.co", "anon-key", fake_supabase(calls)), clock=clock)
    m.init(str(tmp_path / "t.db"), str(tmp_path / "cap"), None, guard)
    return m, guard, calls, clock


def client(m, host="10.0.0.5"):
    from fastapi.testclient import TestClient
    return TestClient(m.app, client=(host, 50000))


def login(c, email, pw):
    return c.post("/api/auth/login", json={"email": email, "password": pw}, headers=H)


def test_needs_login(env):
    m, *_ = env
    c = client(m)
    assert c.get("/health").status_code == 200
    assert c.get("/api/summary").status_code == 401
    r = c.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert c.get("/login").status_code == 200
    assert c.get("/api/audit").status_code == 401
    assert c.get("/captures/x.jpg").status_code == 401


def test_viewer_sees_only(env):
    m, guard, calls, _ = env
    c = client(m)
    r = login(c, "VIEW@t.kr ", "pw-view")
    assert r.status_code == 200 and r.json()["role"] == "viewer"
    ck = r.headers["set-cookie"].lower()
    assert "httponly" in ck and "samesite=strict" in ck
    assert c.get("/api/summary").status_code == 200
    assert c.get("/api/events").status_code == 200
    assert c.get("/api/auth/me").json()["role"] == "viewer"
    assert c.get("/api/captures").status_code == 403          # 사진·정답·QR·기록은 관리자만
    assert c.get("/api/captures.csv").status_code == 403
    assert c.get("/api/phone").status_code == 403
    assert c.get("/api/audit").status_code == 403
    assert c.post("/api/line/hold", headers=H).status_code == 403
    assert c.post("/api/captures/1/label", json={"label": "exclude"}, headers=H).status_code == 403
    assert any(a["action"] == "POST /api/line/hold" and not a["ok"] for a in m.store.audit())


def test_admin_and_csrf(env):
    m, *_ = env
    c = client(m)
    assert login(c, "admin@t.kr", "pw-admin").json()["role"] == "admin"
    assert c.get("/api/captures").status_code == 200
    assert c.post("/api/line/hold").status_code == 403                      # 우리 화면 표시 헤더 없음
    assert c.post("/api/line/hold", headers=H | {"Origin": "https://evil.example"}).status_code == 403
    assert c.post("/api/line/hold", headers=H).status_code == 503          # 권한 통과 (라인 없음)
    acts = [(a["email"], a["action"], a["ok"]) for a in m.store.audit()]
    assert ("admin@t.kr", "로그인", True) in acts and ("admin@t.kr", "POST /api/line/hold", False) in acts
    assert c.post("/api/auth/logout", headers=H).status_code == 200
    assert c.get("/api/summary").status_code == 401


def test_login_lockout(env):
    m, guard, calls, clock = env
    c = client(m)
    for _ in range(5):
        assert login(c, "admin@t.kr", "wrong").status_code == 401
    n = len(calls)
    assert login(c, "admin@t.kr", "pw-admin").status_code == 429           # 맞아도 잠시 막음
    assert len(calls) == n                                                  # Supabase에 묻지도 않음
    clock.t += 301
    assert login(c, "admin@t.kr", "pw-admin").status_code == 200
    assert not any("pw-" in json.dumps(a) for a in m.store.audit())        # 비밀번호는 기록 안 함


def test_session_expiry(env):
    m, guard, _, clock = env
    c = client(m)
    login(c, "view@t.kr", "pw-view")
    clock.t += guard.idle_s + 1
    assert c.get("/api/summary").status_code == 401


def test_control_lock_and_local(env):
    m, guard, _, clock = env
    a, b = client(m), client(m, "10.0.0.6")
    login(a, "admin@t.kr", "pw-admin")
    ACCOUNTS["admin2@t.kr"] = ("pw-2", "admin")
    login(b, "admin2@t.kr", "pw-2")
    assert a.post("/api/line/capture", headers=H).status_code == 503         # a가 조작권을 가짐
    r = b.post("/api/line/capture", headers=H)
    assert r.status_code == 409 and "admin@t.kr" in r.json()["detail"]
    assert b.post("/api/line/hold", headers=H).status_code == 503          # 정지는 조작권 없이도
    r = b.post("/api/captures/9/label", json={"label": "exclude"}, headers=H)
    assert r.status_code == 404                                             # 정답 달기는 조작권 잠금 없음
    assert a.get("/api/auth/me").json()["control"]["mine"] is True
    clock.t += guard.control_s + 1
    assert b.post("/api/line/capture", headers=H).status_code == 503
    local = client(m, "127.0.0.1")                                          # 노트북 자신: 로그인 없이 관리자
    me = local.get("/api/auth/me").json()
    assert me["role"] == "admin" and me["local"] is True
    guard.trust_local = False
    assert local.get("/api/summary").status_code == 401


def test_unknown_path_is_admin_only():
    assert auth.required_role("GET", "/api/new-thing", True) == "admin"
    assert auth.required_role("GET", "/api/line/frame.jpg", False) == "admin"
    assert auth.required_role("GET", "/api/line/frame.jpg", True) == "viewer"


def test_supabase_down():
    def down(*_):
        raise OSError("no network")
    g = auth.Guard(auth.SupabaseLogin("https://x", "k", down))
    with pytest.raises(auth.AuthError) as e:
        g.sign_in("a@b.c", "pw", "1.2.3.4")
    assert e.value.status == 503 and not g.fails.get("ip:1.2.3.4")         # 네트워크 문제는 실패 횟수에 안 셈


def test_web_plan_refuses_open_without_login(env):
    import app.main as am
    m, guard, *_ = env
    assert am.web_plan(m, {"host": "0.0.0.0", "https": True}) == ("0.0.0.0", True)
    m.guard = None
    assert am.web_plan(m, {"host": "0.0.0.0"}) == ("127.0.0.1", False)
    assert am.web_plan(m, {"host": "127.0.0.1"}) == ("127.0.0.1", False)
