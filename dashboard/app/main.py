"""대시보드: 기록 저장(SQLite), API, 웹 화면 (docs/spec/protocol.md 5·6절).

두 가지로 쓸 수 있다.
1) 노트북 하나 (기본): `python -m app`이 이 앱을 같은 프로그램 안에서 띄우고, handle_message로 바로 기록한다.
   attach_line()으로 라인 실행기를 붙이면 실시간 화면·시험 버튼(/api/line/...)이 열린다.
2) 도커 (선택): uvicorn으로 따로 띄우면 MQTT `pet/#`을 구독해 기록한다. 이때 /api/line은 503.

로그인·권한 (auth.py, protocol.md 6.1절): init(..., guard=)로 Guard를 주면 켜진다.
관리자는 시험 버튼·사진 정답, 일반 계정은 보기만. guard가 없으면 예전처럼 모두 허용 → 노트북 안(127.0.0.1)에만 연다.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from . import auth
from .store import LABELS, MANIFEST_COLUMNS, Store

log = logging.getLogger("dashboard")
STATIC = Path(__file__).resolve().parents[1] / "static"
PREFIX = os.environ.get("TOPIC_PREFIX", "pet")
LEAF_TO_TYPE = {"judgment": "JUDGMENT", "sort": "SORT", "mode": "MODE", "hand": "HAND"}

store: Store
capture_dir: Path
latest_state: dict = {}
line = None            # app.line.LineRunner (노트북 하나로 실행할 때만)
mirror = None          # supabase_mirror.SupabaseMirror (SUPABASE_URL·키가 있을 때만, 사본 기록)
guard: auth.Guard | None = None   # 로그인·권한 (SUPABASE_URL·SUPABASE_ANON_KEY가 있을 때만)


def init(db_path: str, captures: str = "data/captures", supabase=None, login: auth.Guard | None = None) -> None:
    """DB 파일과 사진 폴더를 정한다. 폴더가 없으면 만든다. supabase: 사본을 올릴 SupabaseMirror (선택).
    login: 로그인·권한 Guard (선택). 없으면 모두 허용 (노트북 안에서만 열 것)."""
    global store, capture_dir, mirror, guard
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    store = Store(db_path)
    capture_dir = Path(captures)
    mirror = supabase
    guard = login


def attach_line(runner) -> None:
    global line
    line = runner


init(os.environ.get("DB_PATH", "data/logs/pet.db"), os.environ.get("CAPTURE_DIR", "data/captures"))


def handle_message(topic: str, payload: dict) -> None:
    """기록 한 건 처리 (MQTT 메시지 또는 같은 프로그램의 app). 시험에서도 직접 부른다."""
    global latest_state
    leaf = topic.split("/")[1] if "/" in topic else topic
    if leaf == "state":
        latest_state = payload
        return
    etype = str(payload.get("event", "ERROR")) if leaf == "safety" else LEAF_TO_TYPE.get(leaf, "ERROR")
    store.add(topic, etype, payload)
    if mirror is not None:
        mirror.add(topic, etype, payload)     # 큐에 넣기만 함 (기다리지 않음)


def start_mqtt() -> None:
    try:
        import paho.mqtt.client as mqtt
    except ImportError:
        log.warning("paho-mqtt 없음: MQTT 구독 안 함")
        return

    def on_connect(client, *_):
        client.subscribe(f"{PREFIX}/#", qos=1)

    def on_message(_client, _userdata, msg):
        try:
            handle_message(msg.topic, json.loads(msg.payload))
        except Exception as e:  # 잘못된 메시지 하나로 대시보드가 죽지 않게
            log.warning("메시지 처리 실패 %s: %s", msg.topic, e)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="pet-dashboard")
    client.on_connect, client.on_message = on_connect, on_message
    try:
        client.connect(os.environ.get("MQTT_HOST", "localhost"), int(os.environ.get("MQTT_PORT", 1883)))
        client.loop_start()
    except Exception as e:
        log.warning("MQTT 연결 실패: %s", e)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # 노트북 하나로 실행할 때(line이 붙어 있음)는 MQTT를 구독하지 않는다 (기록이 두 번 들어가지 않게)
    if os.environ.get("DISABLE_MQTT") != "1" and line is None:
        start_mqtt()
    yield


app = FastAPI(title="pet-sorting-line dashboard", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


# ---------- 로그인·권한 (auth.py) ----------
def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _audit(ip: str, user: auth.User | None, action: str, ok: bool, detail: str = "") -> None:
    try:
        store.add_audit(_now(), ip, user.email if user else "", user.role if user else "", action, ok, detail)
    except Exception as e:  # 기록 실패로 화면이 죽지 않게
        log.warning("감사 기록 실패: %s", e)


def _deny(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status, headers={"Cache-Control": "no-store"})


@app.middleware("http")
async def access_control(request: Request, call_next):
    """모든 요청을 여기서 먼저 검사한다: 쿠키 세션 → 역할 → (조작이면) 조작권. 목록에 없는 경로는 관리자만."""
    if guard is None:
        return await call_next(request)
    method, path = request.method, request.url.path
    ip = request.client.host if request.client else ""
    if not auth.csrf_ok(method, request.headers, request.headers.get("host")):
        _audit(ip, None, f"{method} {path}", False, "CSRF")
        return _deny(403, "허용되지 않은 요청입니다 (대시보드 화면을 새로 고치세요)")
    need = auth.required_role(method, path, guard.viewer_live)
    if need == "public":
        return await call_next(request)
    user = guard.current(request.cookies.get(auth.COOKIE), ip)
    if user is None:
        if method == "GET" and not path.startswith(("/api/", "/captures/")):
            return RedirectResponse("/login", status_code=303)
        return _deny(401, "로그인이 필요합니다")
    if need == "admin" and not user.admin:
        if method != "GET":
            _audit(ip, user, f"{method} {path}", False, "관리자 아님")
        return _deny(403, "관리자만 할 수 있습니다")
    if auth.needs_control(method, path):
        try:
            guard.take_control(user)
        except auth.AuthError as e:
            return _deny(e.status, str(e))
    request.state.user = user
    resp = await call_next(request)
    if method == "POST" and not path.startswith("/api/auth/"):
        _audit(ip, user, f"POST {path}", resp.status_code < 400, str(resp.status_code))
    return resp


def _user(request: Request) -> auth.User:
    return getattr(request.state, "user", None) or auth.User("노트북(로컬)", "admin", "local")


@app.get("/login")
def login_page() -> Response:
    if guard is None:
        return RedirectResponse("/", status_code=303)
    return FileResponse(STATIC / "login.html", headers={"Cache-Control": "no-store"})


@app.post("/api/auth/login")
def login(request: Request, email: str = Body(""), password: str = Body("")) -> Response:
    if guard is None:
        raise HTTPException(404, "로그인이 꺼져 있습니다")
    ip = request.client.host if request.client else ""
    try:
        user = guard.sign_in(email, password, ip)
    except auth.AuthError as e:
        _audit(ip, auth.User(email.strip().lower()[:254], ""), "로그인", False, str(e))
        return _deny(e.status, str(e))
    _audit(ip, user, "로그인", True)
    resp = JSONResponse({"ok": True, "email": user.email, "role": user.role})
    resp.set_cookie(auth.COOKIE, user.sid, max_age=int(guard.session_s), httponly=True, samesite="strict",
                    secure=guard.secure_cookie, path="/")
    return resp


@app.post("/api/auth/logout")
def logout(request: Request) -> Response:
    user = _user(request)
    if guard is not None and user.sid != "local":
        guard.sign_out(user.sid)
        _audit(request.client.host if request.client else "", user, "로그아웃", True)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE, path="/")
    return resp


@app.get("/api/auth/me")
def me(request: Request) -> dict:
    user = _user(request)
    return {"email": user.email, "role": user.role, "login": guard is not None, "local": user.sid == "local",
            "viewer_live": guard.viewer_live if guard else True, "local_start": local_start,
            "control": guard.control_info(user) if guard else None}


@app.post("/api/auth/control/release")
def release_control(request: Request) -> dict:
    if guard is not None:
        guard.release_control(_user(request))
    return {"ok": True}


@app.get("/api/audit")
def audit_log(limit: int = 100) -> list[dict]:
    return store.audit(min(limit, 500))



@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/summary")
def summary() -> dict:
    return store.summary() | {"state": latest_state, "line": line is not None,
                              "supabase": mirror.info() if mirror is not None else None}


@app.post("/api/stats/reset")
def stats_reset() -> dict:
    """집계 초기화: 지금부터 다시 셈. 기록(SQLite·Supabase)·사진·정답은 지우지 않는다 (되돌리기 가능)."""
    return {"ok": True, "since": store.reset_stats(_now())}


@app.post("/api/stats/restore")
def stats_restore() -> dict:
    """초기화 되돌리기: 처음부터 다시 셈."""
    store.restore_stats()
    return {"ok": True}


@app.get("/api/events")
def events(type: str | None = None, limit: int = 50) -> list[dict]:
    return store.events(type, min(limit, 500))


# ---------- 촬영 사진 (재학습용) ----------
@app.get("/api/captures")
def captures(limit: int = 24, unlabeled: bool = False) -> list[dict]:
    return store.captures(min(limit, 500), unlabeled)


@app.post("/api/captures/{capture_id}/label")
def set_label(capture_id: int, label: str = Body(..., embed=True)) -> dict:
    if label not in LABELS:
        raise HTTPException(400, f"정답은 {LABELS} 중 하나")
    if not store.set_label(capture_id, label):
        raise HTTPException(404, "사진이 없습니다")
    if mirror is not None:
        img = store.capture_img(capture_id)
        if img:
            mirror.set_label(img, label)
    return {"ok": True}


@app.get("/api/captures.csv")
def captures_csv() -> Response:
    """정답을 단 사진 목록 (training/manifest.csv와 같은 열)."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=MANIFEST_COLUMNS, lineterminator="\n")
    w.writeheader()
    w.writerows(store.manifest_rows())
    return Response(buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=belt_manifest.csv"})


@app.get("/captures/{path:path}")
def capture_file(path: str) -> FileResponse:
    root = capture_dir.resolve()
    f = (root / path).resolve()
    if not f.is_relative_to(root) or not f.is_file() or f.suffix.lower() != ".jpg":
        raise HTTPException(404, "사진이 없습니다")
    return FileResponse(f, media_type="image/jpeg")


# ---------- 라인 실시간 화면·시험 버튼 (노트북 하나로 실행할 때만) ----------
def _line():
    if line is None:
        raise HTTPException(503, "라인이 연결되지 않았습니다 (python -m app 으로 실행)")
    return line


@app.get("/api/line")
def line_status() -> dict:
    return _line().status()


@app.get("/api/line/frame.jpg")
def line_frame() -> Response:
    jpeg = _line().preview()
    if not jpeg:
        raise HTTPException(503, "아직 화면이 없습니다")
    return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


def _phone_feed():
    """python -m app --phone 일 때만 있다 (vision/bottle/phone.py PhoneFeed)."""
    return getattr(line.vision, "feed", None) if line is not None else None


@app.get("/api/phone")
def phone_status() -> dict:
    feed = _phone_feed()
    return {"enabled": False} if feed is None else {"enabled": True} | feed.info()


@app.get("/api/phone/qr.svg")
def phone_qr(i: int = 0) -> Response:
    """휴대폰 접속 주소(토큰 포함) QR. 대시보드 화면에서만 보여 준다."""
    feed = _phone_feed()
    if feed is None or not 0 <= i < len(feed.urls):
        raise HTTPException(404, "휴대폰 카메라 모드가 아닙니다 (python -m app --phone)")
    try:
        import qrcode
        from qrcode.image.svg import SvgPathImage
    except ImportError as e:
        raise HTTPException(503, "qrcode 패키지가 없습니다 (pip install -r requirements-hw.txt)") from e
    svg = qrcode.make(feed.urls[i], image_factory=SvgPathImage, box_size=10, border=2).to_string()
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


local_start = True     # 실제 벨트 출발 버튼 (노트북 앞에서만). app이 settings dashboard.local_start로 정함


def _is_local(request: Request) -> bool:
    """노트북 자신(127.0.0.1)에서 연 화면인지. 로그인 계정이 다른 기기에서 보낸 요청은 아님."""
    host = request.client.host if request.client else ""
    user = getattr(request.state, "user", None)
    return host in auth.LOCAL_HOSTS and (user is None or user.sid == "local")


@app.post("/api/line/{action}")
def line_action(action: str, request: Request, body: Annotated[dict | None, Body()] = None) -> dict:
    """시험 버튼. 실제 우노: 모드는 막고, 재가동(reset)은 노트북 앞에서 연 화면만.
    우노가 리셋 버튼과 같은 조건(모드 1, 하트비트, 비상정지)을 다시 검사한다."""
    r = _line()
    body = body or {}
    from app.line import now_ms

    sim = r.is_sim
    try:
        if action == "baseline":   # 벨트가 돌면 여러 장 기준 (vision.detect.baseline_s), 멈춰 있으면 1장
            moving = r.call(lambda: r.ctl.belt == "RUN")
            r.call(lambda: r.vision.set_baseline(moving))
            return {"ok": True, "result": "LEARNING" if moving else "SINGLE"}
        elif action == "roi":
            roi = body.get("roi")
            if roi is not None and (not isinstance(roi, list) or len(roi) != 4):
                raise HTTPException(400, "roi는 [x1, y1, x2, y2] 또는 null")
            r.call(lambda: r.vision.set_roi(roi))
        elif action == "judge-line":   # 판정선 위치 {"x": 화면 x} 또는 {"x": null}(구역 가운데)
            x = body.get("x")
            if x is not None and (not isinstance(x, (int, float)) or isinstance(x, bool)):
                raise HTTPException(400, "x는 숫자 또는 null")
            r.call(lambda: r.vision.set_line(x))
        elif action == "mask":
            on = body.get("on")
            if not isinstance(on, bool):
                raise HTTPException(400, "on은 true 또는 false")
            r.call(lambda: r.vision.set_mask_view(on))
        elif action == "capture":
            r.call(lambda: r.execute(r.ctl.on_manual(now_ms())))
        elif action == "hold":
            r.call(lambda: r.execute([("arduino", "HOLD")]))
        elif action == "reset":
            if sim:
                return {"ok": True, "result": r.call(r.belt.press_reset)}
            if not local_start:
                raise HTTPException(403, "실제 우노는 리셋 버튼으로만 재가동합니다 (dashboard.local_start: false)")
            if not _is_local(request):
                raise HTTPException(403, "실제 벨트 출발은 노트북 앞에서 연 대시보드에서만 할 수 있습니다")

            def send_reset():
                r.ctl.reset_refused = None
                r.execute([("arduino", "RESET")])
            r.call(send_reset)
            return {"ok": True, "result": "SENT"}   # 결과는 우노가 EVT,RUN 또는 RESET,REFUSED로 알려 줌
        elif action == "mode":
            if not sim:
                raise HTTPException(403, "실제 라인의 모드는 손 3 수신호·카드로만 바꿉니다")
            mode = int(body.get("mode", 0))
            r.call(lambda: r.belt.set_mode(mode))
        else:
            raise HTTPException(404, "모르는 동작")
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True}


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")
