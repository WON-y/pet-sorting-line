"""노트북 통합 실행 — 라인 + 대시보드를 한 프로그램으로 (도커 없이).

    python -m app --mock              # 웹캠·벨트 없이 가짜 화면으로 전체 흐름 (대시보드 http://localhost:8000)
    python -m app                     # 웹캠 + YOLO. 우노 포트가 없으면 가상 벨트로 시험
    python -m app --video test.mp4    # 웹캠 대신 녹화 영상
    python -m app --phone             # 웹캠 대신 휴대폰 카메라 (대시보드의 QR로 접속)
    python -m app --no-web            # 대시보드 없이 (도커 simulator 등)

역할: 웹캠·우노·게이트웨이를 상태 머신에 연결하고, 기록은 SQLite(app.record: local) 또는 MQTT(mqtt)로 보낸다.
정지 경로에 끼지 않는다 (docs/spec/safety_rules.md). 이 프로그램이 죽어도 벨트는 우노가 멈춘다.
"""
from __future__ import annotations

import argparse
import logging
import os
import threading

from app.controller import LineController
from app.line import LineRunner, LocalRecorder
from common.config import ROOT, load_env_file, load_settings

log = logging.getLogger("app")
MOCK_DIR = "data/mock"          # 모의 실행 기록·사진 (실제 기록과 분리)


def _path(value: str) -> str:
    """settings.yaml의 상대 경로는 저장소 맨 위 기준."""
    return value if os.path.isabs(value) else str(ROOT / value)


def build(cfg: dict, mock: bool, video: str | None = None, web: bool = True,
          phone: bool = False) -> tuple[LineRunner, object]:
    vcfg, acfg, scfg = cfg["vision"], cfg["app"], cfg["serial"]
    ctl = LineController(ack_timeout_ms=acfg["ack_timeout_ms"], settle_ms=acfg.get("settle_ms", 400),
                         resume_delay_ms=acfg.get("resume_delay_ms", 2000), sorting=bool(acfg.get("sorting")),
                         stop_to_judge=bool(acfg.get("stop_to_judge", False)), flow=acfg.get("flow"))
    if ctl.sorting and not ctl.stop_to_judge and not ctl.flow_ready():
        log.warning("app.flow 실측값이 비어 있어 판정을 바로 보냅니다. 병 간격을 넓게 두세요 (app/README.md)")
    capture_dir = _path(vcfg.get("capture_dir", "data/captures"))
    db_path = _path(cfg["dashboard"]["db_path"])
    if mock:   # 가짜 사진·기록이 실제 벨트 사진(재학습용)과 섞이지 않게 따로 둔다
        capture_dir, db_path = _path(MOCK_DIR + "/captures"), _path(MOCK_DIR + "/pet.db")
    helpers: list = []

    # 벨트: 우노 포트가 있으면 실제 우노, 없으면 가상 벨트 (대시보드 시험 버튼으로 조작)
    firmware = scfg.get("arduino_firmware", "belt_controller")
    if scfg.get("arduino_port") and not mock and firmware == "conveyor_ir":
        from communication.serial_bridge.conveyor_link import ConveyorIrLink

        belt = ConveyorIrLink(scfg["arduino_port"], int(scfg.get("arduino_baud", 9600)))
        log.warning("간단 벨트 펌웨어(conveyor_ir)로 연결: %s. 우노가 손 3 모드 핀을 읽지 않아 "
                    "손 3 정지는 노트북이 대신 보냅니다 (시험·시연용, 정지 경로 아님)", scfg["arduino_port"])
    elif scfg.get("arduino_port") and not mock:
        from communication.serial_bridge.links import SerialLink

        belt = SerialLink(scfg["arduino_port"], scfg["baud"])
    else:
        from app.sim_belt import SimBelt

        belt = SimBelt()
        if not mock:
            log.warning("우노 포트가 없어 가상 벨트로 실행합니다 (대시보드 '시험' 버튼으로 조작)")

    # 게이트웨이: 포트가 있으면 연결해 손 3 모드·위험·도움 요청을 기록. 판정은 sorting일 때만 보냄
    gateway = None
    if mock:
        if ctl.sorting:
            from app.mock import MockGateway

            gw = MockGateway()
            gateway = gw.link
            helpers.append(gw)
    else:
        from communication.serial_bridge.links import ReconnectingLink, find_microbit_port

        fixed = scfg.get("gateway_port")
        port = fixed or find_microbit_port()   # 비어 있으면 꽂힌 micro:bit 하나를 찾음
        if port:
            log.info("게이트웨이 연결: %s (판정 전송 %s)", port, "켜짐" if ctl.sorting else "꺼짐")
            # USB가 빠져도 앱은 계속 (신호 끊김으로 기록 → 다시 연결). 포트를 안 정했으면 다시 찾음
            gateway = ReconnectingLink(port, scfg["baud"], int(scfg.get("reconnect_interval_ms", 2000)),
                                       find_port=None if fixed else find_microbit_port)
            if firmware == "conveyor_ir" and not getattr(belt, "is_sim", False):
                from communication.serial_bridge.conveyor_link import ModeFollower

                gateway = ModeFollower(gateway, belt)   # 손 3 모드 2·3, 신호 끊김, 정지 거리 → 벨트 s
        elif ctl.sorting:
            log.warning("게이트웨이 micro:bit를 찾지 못해 판정을 손에 보내지 않습니다 "
                        "(하나만 꽂거나 .env의 GATEWAY_PORT에 포트를 적으세요)")

    # 영상
    if mock:
        from app.mock import MockOperator, MockVision

        vision = MockVision(belt, vcfg)
        helpers.append(MockOperator(belt))
    elif phone:
        from vision.bottle.phone import PhoneFeed, PhoneVision

        vision = PhoneVision(vcfg, PhoneFeed(int(cfg.get("phone", {}).get("timeout_ms", 2000))))
    else:
        from vision.bottle.pipeline import CameraVision

        vision = CameraVision(vcfg, video)

    # 기록
    dash = None
    if acfg.get("record", "local") == "mqtt":
        from communication.serial_bridge.mqtt_pub import MqttPublisher

        mcfg = cfg["mqtt"]
        publisher = MqttPublisher(mcfg["host"], int(mcfg["port"]))
    else:
        import dashboard.app.main as dash
        from dashboard.app import auth
        from dashboard.app.supabase_mirror import from_env

        # Supabase 사본: .env에 SUPABASE_URL·SUPABASE_SERVICE_KEY가 있고 모의 실행이 아닐 때만
        mirror = None if mock else from_env(dict(os.environ), capture_dir, cfg.get("supabase", {}))
        if mirror is not None:
            log.info("Supabase 사본 기록 켜짐: %s", mirror.base)
        # 로그인·권한: .env에 SUPABASE_URL·SUPABASE_ANON_KEY가 있으면 켜짐 (없으면 노트북 안에서만 열림)
        guard = auth.from_env(dict(os.environ), cfg["dashboard"].get("auth", {}), https=False)
        if guard is not None:
            log.info("대시보드 로그인 켜짐 (관리자/일반 계정)")
        dash.init(db_path, capture_dir, mirror, guard)
        publisher = LocalRecorder(dash.handle_message)

    runner = LineRunner(cfg, vision, belt, ctl, publisher, gateway, capture_dir, helpers)
    if dash is not None and web:
        dash.attach_line(runner)
        dash.local_start = bool(cfg["dashboard"].get("local_start", True))
    return runner, dash


LOCAL_ONLY = ("127.0.0.1", "localhost", "::1")


def web_plan(dash, dcfg: dict) -> tuple[str, bool]:
    """(실제로 열 host, https 여부). 다른 기기에 열 때는 로그인과 https가 둘 다 있어야 한다.

    로그인이 없으면 시험 버튼이 같은 와이파이 전체에 열리므로, 설정이 0.0.0.0이어도 127.0.0.1로만 연다.
    """
    host = str(dcfg.get("host", "127.0.0.1"))
    if host in LOCAL_ONLY:
        return host, False
    if dash.guard is None:
        log.error("로그인이 설정되지 않아 다른 기기 접속을 막고 노트북 안(127.0.0.1)에만 엽니다 "
                  "(.env에 SUPABASE_URL·SUPABASE_ANON_KEY를 적으세요)")
        return "127.0.0.1", False
    if not dcfg.get("https", True):
        log.warning("https가 꺼져 있어 비밀번호가 와이파이에 암호화 없이 오갑니다 (dashboard.https: true 권장)")
        return host, False
    return host, True


def start_web(dash, host: str, port: int, https: bool = False):
    import uvicorn

    kw = {}
    if https:
        from app.phone_server import lan_ips
        from vision.webtest.__main__ import ensure_self_signed_cert

        cert, key = ensure_self_signed_cert(lan_ips())
        kw = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}
        if dash.guard is not None:
            dash.guard.secure_cookie = True      # 쿠키를 https로만 보냄
    server = uvicorn.Server(uvicorn.Config(dash.app, host=host, port=port, log_level="warning", **kw))
    threading.Thread(target=server.run, name="dashboard", daemon=True).start()
    return server


def run(mock: bool, duration_s: float | None = None, video: str | None = None, web: bool = True,
        phone: bool = False) -> None:
    keys = load_env_file()            # .env (포트, Supabase 주소·키). 이미 있는 환경 변수가 우선
    if keys:
        log.info(".env에서 읽음: %s", ", ".join(keys))
    cfg = load_settings()
    runner, dash = build(cfg, mock, video, web, phone)
    server = phone_server = None
    feed = getattr(runner.vision, "feed", None)
    if feed is not None:
        from app.phone_server import start_phone_server

        phone_server = start_phone_server(feed, cfg.get("phone", {}))
    if web and dash is not None:
        dcfg = cfg["dashboard"]
        host, https = web_plan(dash, dcfg)
        try:
            server = start_web(dash, host, int(dcfg["port"]), https)
        except ImportError:             # cryptography 없음 → https 인증서를 못 만듦
            log.error("https 인증서를 만들 수 없어 노트북 안(127.0.0.1)에만 엽니다 "
                      "(pip install -r requirements-hw.txt)")
            host, https = "127.0.0.1", False
            server = start_web(dash, host, int(dcfg["port"]))
        scheme = "https" if https else "http"
        log.info("대시보드: %s://localhost:%s (노트북에서는 로그인 없이 관리자)", scheme, dcfg["port"])
        if host not in LOCAL_ONLY:
            from app.phone_server import lan_ips

            for ip in lan_ips():
                log.info("같은 와이파이의 다른 기기: %s://%s:%s (로그인 필요)", scheme, ip, dcfg["port"])
    log.info("시작 (mock=%s)", mock)
    try:
        runner.run(duration_s)
    except KeyboardInterrupt:
        log.info("종료")
    finally:
        for srv in (server, phone_server):
            if srv is not None:
                srv.should_exit = True
        runner.vision.close()
        if dash is not None and dash.mirror is not None:
            dash.mirror.close()          # 남은 Supabase 기록을 잠깐 더 보내 보고 끝냄


def cli() -> None:
    ap = argparse.ArgumentParser(description="페트병 선별 라인 노트북 통합 실행 (라인 + 대시보드)")
    ap.add_argument("--mock", action="store_true", help="웹캠·벨트 없이 가짜 화면으로 실행")
    ap.add_argument("--video", default=None, help="웹캠 대신 녹화 영상 파일로 시험")
    ap.add_argument("--phone", action="store_true", help="웹캠 대신 휴대폰 카메라 (대시보드의 QR로 접속)")
    ap.add_argument("--no-web", action="store_true", help="대시보드 웹 서버를 켜지 않음")
    ap.add_argument("--duration", type=float, default=None, help="초 단위 실행 시간 (시험용)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    if args.phone and (args.mock or args.video):
        ap.error("--phone은 --mock·--video와 같이 쓸 수 없습니다")
    run(args.mock, args.duration, args.video, not args.no_web, args.phone)


if __name__ == "__main__":
    cli()
