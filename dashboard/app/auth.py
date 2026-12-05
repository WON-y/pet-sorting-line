"""대시보드 로그인·권한 (docs/spec/protocol.md 6.1절, data_and_logging.md 7절).

- 계정·비밀번호는 Supabase Auth가 관리한다 (비밀번호 해싱·저장은 Supabase). 이 파일은 비밀번호를 저장하지 않는다.
- 역할: Supabase 사용자의 app_metadata.role == "admin" 이면 관리자, 아니면 일반(viewer).
  app_metadata는 secret 키로만 바꿀 수 있다 → 사용자가 스스로 관리자가 될 수 없다 (python -m dashboard.users).
- 로그인하면 노트북이 무작위 세션 값을 만들어 HttpOnly 쿠키로 준다. Supabase 토큰은 브라우저에 주지 않는다.
- 브라우저에는 어떤 Supabase 키도 넣지 않는다. 로그인 요청도 노트북 서버가 대신 보낸다.
- 노트북 자신(127.0.0.1)에서 연 화면은 로그인 없이 관리자 (auth.trust_local). 인터넷이 끊겨도 현장 조작이 되게.

안전 경로가 아니다. 벨트 정지는 센서·전선으로만 한다 (safety_rules.md). 여기서 막는 것은 웹 화면의 시험 버튼뿐이다.
"""
from __future__ import annotations

import json
import logging
import secrets
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field

log = logging.getLogger("dashboard.auth")

COOKIE = "pet_session"
CSRF_HEADER = "x-requested-with"
CSRF_VALUE = "pet-dashboard"
LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost")

# request(method, url, headers, body) -> (status, 응답 본문 bytes). 네트워크 오류는 OSError
Requester = Callable[[str, str, dict, bytes | None], tuple[int, bytes]]


def _urllib_request(method: str, url: str, headers: dict, body: bytes | None, timeout: float = 10.0
                    ) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class AuthError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


@dataclass
class User:
    email: str
    role: str                  # "admin" | "viewer"
    sid: str = ""              # 세션 id ("local" = 노트북 자신)
    created: float = 0.0
    last: float = 0.0

    @property
    def admin(self) -> bool:
        return self.role == "admin"


class SupabaseLogin:
    """Supabase Auth 비밀번호 로그인 (POST /auth/v1/token?grant_type=password). 공개(anon/publishable) 키를 쓴다."""

    def __init__(self, url: str, anon_key: str, request: Requester | None = None):
        self.base, self.key = url.rstrip("/"), anon_key
        self.request = request or _urllib_request

    def sign_in(self, email: str, password: str) -> tuple[str, str]:
        """(email, role). 틀리면 AuthError(401), Supabase에 못 닿으면 AuthError(503)."""
        body = json.dumps({"email": email, "password": password}).encode()
        headers = {"apikey": self.key, "Content-Type": "application/json"}
        try:
            status, data = self.request("POST", f"{self.base}/auth/v1/token?grant_type=password", headers, body)
        except OSError as e:
            log.warning("Supabase 로그인 연결 실패: %s", e)
            raise AuthError(503, "로그인 서버(Supabase)에 연결하지 못했습니다. 인터넷을 확인하세요") from e
        if status >= 500:
            raise AuthError(503, "로그인 서버(Supabase) 오류입니다. 잠시 뒤 다시 하세요")
        if status == 429:
            raise AuthError(429, "로그인 시도가 너무 많습니다. 잠시 뒤 다시 하세요")
        if status != 200:
            raise AuthError(401, "이메일 또는 비밀번호가 맞지 않습니다")
        try:
            user = json.loads(data)["user"]
        except (ValueError, KeyError, TypeError) as e:
            raise AuthError(503, "로그인 서버 응답을 읽지 못했습니다") from e
        role = "admin" if (user.get("app_metadata") or {}).get("role") == "admin" else "viewer"
        return str(user.get("email") or email), role


@dataclass
class Guard:
    """세션·로그인 시도 제한·조작권 잠금. 메모리에만 둔다 (프로그램을 다시 켜면 다시 로그인)."""

    login: SupabaseLogin | None             # None이면 로그인 불가 (노트북 자신만 접속)
    session_s: float = 8 * 3600             # 로그인 유지 최대 시간
    idle_s: float = 2 * 3600                # 이 시간 동안 요청이 없으면 로그아웃
    trust_local: bool = True
    viewer_live: bool = True                # 일반 계정도 실시간 화면을 봄
    max_fail: int = 5                       # 이 횟수만큼 틀리면
    lock_s: float = 300                     # 이 시간 동안 로그인 막음
    control_s: float = 60                   # 조작권: 마지막 조작 후 이 시간이 지나면 풀림
    secure_cookie: bool = False             # https면 True
    clock: Callable[[], float] = time.time
    sessions: dict[str, User] = field(default_factory=dict)
    fails: dict[str, list[float]] = field(default_factory=dict)
    control: tuple[str, str, float] | None = None     # (sid, email, 마지막 조작 시각)

    def __post_init__(self):
        self.lock = threading.Lock()

    # ---------- 로그인 ----------
    def _blocked(self, key: str, now: float) -> float:
        recent = [t for t in self.fails.get(key, []) if now - t < self.lock_s]
        self.fails[key] = recent
        return self.lock_s - (now - recent[-self.max_fail]) if len(recent) >= self.max_fail else 0.0

    def sign_in(self, email: str, password: str, ip: str) -> User:
        email = (email or "").strip().lower()
        if not email or not password or len(email) > 254 or len(password) > 256:
            raise AuthError(400, "이메일과 비밀번호를 입력하세요")
        if self.login is None:
            raise AuthError(503, "로그인이 설정되지 않았습니다 (.env의 SUPABASE_URL·SUPABASE_ANON_KEY)")
        now = self.clock()
        with self.lock:
            wait = max(self._blocked("ip:" + ip, now), self._blocked("email:" + email, now))
        if wait > 0:
            raise AuthError(429, f"로그인 실패가 많아 {int(wait) + 1}초 동안 막았습니다")
        try:
            email, role = self.login.sign_in(email, password)
        except AuthError as e:
            if e.status == 401:
                with self.lock:
                    for key in ("ip:" + ip, "email:" + email):
                        self.fails.setdefault(key, []).append(now)
            raise
        user = User(email, role, secrets.token_urlsafe(32), now, now)
        with self.lock:
            self.fails.pop("email:" + email, None)
            self.sessions[user.sid] = user
        return user

    def sign_out(self, sid: str) -> None:
        with self.lock:
            self.sessions.pop(sid, None)
            if self.control and self.control[0] == sid:
                self.control = None

    def current(self, sid: str | None, client_host: str | None) -> User | None:
        """쿠키의 세션 → 사용자. 노트북 자신이면 관리자."""
        now = self.clock()
        if sid:
            with self.lock:
                u = self.sessions.get(sid)
                if u and (now - u.created > self.session_s or now - u.last > self.idle_s):
                    del self.sessions[sid]
                    u = None
                if u:
                    u.last = now
                    return u
        if self.trust_local and client_host in LOCAL_HOSTS:
            return User("노트북(로컬)", "admin", "local", now, now)
        return None

    # ---------- 조작권 (한 번에 한 관리자) ----------
    def take_control(self, user: User) -> None:
        """다른 관리자가 조작 중이면 AuthError(409)."""
        now = self.clock()
        with self.lock:
            c = self.control
            if c and c[0] != user.sid and now - c[2] < self.control_s:
                raise AuthError(409, f"{c[1]}님이 조작 중입니다 ({int(self.control_s - (now - c[2])) + 1}초 뒤 풀림)")
            self.control = (user.sid, user.email, now)

    def release_control(self, user: User) -> None:
        with self.lock:
            if self.control and self.control[0] == user.sid:
                self.control = None

    def control_info(self, user: User) -> dict | None:
        now = self.clock()
        with self.lock:
            c = self.control
        if not c or now - c[2] >= self.control_s:
            return None
        return {"email": c[1], "mine": c[0] == user.sid, "left_s": int(self.control_s - (now - c[2])) + 1}


# ---------- 경로별 권한 ----------
PUBLIC = {"/health", "/login", "/api/auth/login", "/static/login.html"}
VIEWER_GET = {"/", "/api/summary", "/api/events", "/api/line", "/api/auth/me", "/static/index.html"}
NO_CONTROL_LOCK = {"/api/line/hold", "/api/auth/logout", "/api/auth/control/release"}   # 정지는 언제나 됨


def required_role(method: str, path: str, viewer_live: bool) -> str:
    """'public' | 'viewer' | 'admin'. 목록에 없는 것은 모두 관리자 (기본 거부)."""
    if path in PUBLIC:
        return "public"
    if method in ("GET", "HEAD") and (path in VIEWER_GET or (viewer_live and path == "/api/line/frame.jpg")):
        return "viewer"
    if path in ("/api/auth/logout", "/api/auth/control/release"):
        return "viewer"
    return "admin"


def needs_control(method: str, path: str) -> bool:
    """벨트·판정 구역을 바꾸는 요청만 조작권이 필요 (사진 정답 달기는 아님)."""
    return method == "POST" and path.startswith("/api/line/") and path not in NO_CONTROL_LOCK


def csrf_ok(method: str, headers, host: str | None) -> bool:
    """POST는 우리 화면에서만: 직접 정한 헤더 + Origin이 있으면 같은 호스트."""
    if method in ("GET", "HEAD", "OPTIONS"):
        return True
    if headers.get(CSRF_HEADER) != CSRF_VALUE:
        return False
    origin = headers.get("origin")
    return origin is None or origin.split("://", 1)[-1] == host


def from_env(env: dict, cfg: dict, https: bool) -> Guard | None:
    """SUPABASE_URL + SUPABASE_ANON_KEY가 있으면 로그인을 켠 Guard. 없으면 None (노트북 자신만 접속)."""
    url, key = env.get("SUPABASE_URL", ""), env.get("SUPABASE_ANON_KEY", "")
    if not (url and key):
        return None
    return Guard(SupabaseLogin(url, key), session_s=float(cfg.get("session_hours", 8)) * 3600,
                 idle_s=float(cfg.get("idle_minutes", 120)) * 60, trust_local=bool(cfg.get("trust_local", True)),
                 viewer_live=bool(cfg.get("viewer_live", True)), max_fail=int(cfg.get("login_max_fail", 5)),
                 lock_s=float(cfg.get("login_lock_s", 300)), control_s=float(cfg.get("control_lock_s", 60)),
                 secure_cookie=https)
