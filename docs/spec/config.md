# 설정 규격

## 원칙

- 실험 중 바꾸는 숫자(거리, 기준값, 좌표, 포트)는 코드에 직접 쓰지 않고 `config/settings.yaml`에 둔다.
- 컴퓨터마다 다른 값(시리얼 포트 이름, 비밀 값)은 `.env`에 둔다. `.env`는 깃허브에 올리지 않고 `.env.example`만 올린다.
- 파이썬은 `common/config.py`의 `load_settings()`로 읽는다. 환경 변수가 있으면 yaml 값보다 우선한다.
- micro:bit·아두이노 펌웨어는 yaml을 읽지 못한다. **같은 값을 펌웨어 상단 상수로 적고**, 바꿀 때 양쪽을 함께 고친다. 상수 옆에 `// settings.yaml: safety.stop_distance_cm` 처럼 출처를 주석으로 단다.

## 키 목록

| 키 | 기본값 | 쓰는 곳 | 설명 |
| --- | --- | --- | --- |
| `radio.group` | 73 | 모든 micro:bit | 라디오 그룹. micro:bit 코드의 `RADIO_GROUP`과 같게 |
| `serial.gateway_port` | "" | app | 게이트웨이 시리얼 포트 (`GATEWAY_PORT`). 둘 다 비면 USB에 꽂힌 micro:bit가 하나일 때 그 포트 |
| `serial.arduino_port` | "" | app | 우노 시리얼 포트 (`ARDUINO_PORT`) |
| `serial.baud` | 115200 | app, 펌웨어 | |
| `serial.arduino_firmware` | belt_controller | app | 우노 펌웨어 종류 (`ARDUINO_FIRMWARE`). `conveyor_ir`: 간단 r·s 펌웨어(`code/arduino/conveyor_ir_one`)를 `communication/serial_bridge/conveyor_link.py`가 번역. 손 3 정지를 노트북이 대신 보내므로 시험·시연용 |
| `serial.arduino_baud` | 9600 | app, 펌웨어 | `conveyor_ir` 펌웨어의 시리얼 속도 |
| `serial.reconnect_interval_ms` | 2000 | app | 게이트웨이 USB가 끊기면 앱을 끄지 않고 `LINK,LOST`로 처리한 뒤 이 간격으로 다시 연결 (`ReconnectingLink`). 끊긴 동안 판정은 손에 가지 않음 |
| `mqtt.host` / `mqtt.port` | localhost / 1883 | app | 도커 안에서는 `MQTT_HOST=mqtt` |
| `vision.camera_index` | 1 | vision/bottle, vision/webtest | 판정용 USB 웹캠 번호 (`CAMERA_INDEX`). 노트북마다, 웹캠을 다시 꽂을 때마다 바뀔 수 있음 → 노트북별로 `.env`에 적기 |
| `vision.model_mode` | split | vision/bottle | `split` 색 모델 + 라벨 모델 / `single` 4클래스 모델 하나 |
| `vision.color_model.weights` | training/weights/color_best.pt | vision/bottle | 색 모델 (clear/color) |
| `vision.color_model.names` | {} | vision/bottle | 모델 클래스 이름 → clear·color (이름이 다를 때만) |
| `vision.label_model.weights` | training/weights/label_best.pt | vision/bottle | 라벨 모델 (label/nolabel) |
| `vision.label_model.names` | {} | vision/bottle | 모델 클래스 이름 → label·nolabel (이름이 다를 때만) |
| `vision.color_model.extra`, `vision.label_model.extra` | [..._effnet.pt] | vision/bottle | 앙상블에 더할 모델 (확률 평균). 파일이 없으면 경고 후 빼고 판정 |
| `vision.color_model.zeroshot`, `vision.label_model.zeroshot` | false | vision/bottle | CLIP 제로샷도 앙상블에 (`vision/bottle/zeroshot.py`) |
| `vision.zeroshot.model` / `pretrained` | ViT-B-32 / laion2b_s34b_b79k | vision/bottle | CLIP 모델 |
| `vision.zeroshot.cache_dir` | data/models/clip | vision/bottle | CLIP 가중치(약 600MB) 저장 위치. 미리 받기: `py -m vision.bottle.zeroshot` |
| `vision.zeroshot.weight` | 1.0 | vision/bottle | 앙상블에서 제로샷 비중 (다른 모델은 1) |
| `vision.weights` | training/weights/best.pt | vision/bottle, webtest | 예전 4클래스 모델 (`single`일 때, 웹 테스트) |
| `vision.roi` | null | vision/bottle, training | 판정 구역 [x1,y1,x2,y2] |
| `vision.letterbox_color` | [114,114,114] | vision/bottle, training | 학습 전처리와 같아야 함 |
| `vision.frames` | 1 | vision/bottle | 판정 프레임 수 (벨트 정지 후 1프레임) |
| `vision.conf_threshold` | 0.6 | vision/bottle | 재검사 기준 |
| `vision.camera_size` | [1920, 1080] | vision/bottle | 웹캠 해상도 요청 |
| `vision.lock_exposure` | true | vision/bottle | 웹캠 자동 노출 끄기. 지원 안 하면 경고만 |
| `vision.exposure` | -3 | vision/bottle | `lock_exposure`일 때 노출 값 (작을수록 어두움, 조명에 맞춤) |
| `vision.lock_wb` | true | vision/bottle | 웹캠 자동 화이트밸런스 끄기. 지원 안 하면 경고만 |
| `vision.reconnect_fail_frames` | 10 | vision/bottle | 연속으로 못 읽으면 웹캠 끊김 (앱은 계속, 도착 감지 멈춤) |
| `vision.reconnect_interval_ms` | 3000 | vision/bottle | 끊김일 때 웹캠 다시 여는 간격 |
| `vision.video_file` | "" | app | 웹캠 대신 녹화 영상 (`--video`와 같음) |
| `vision.crop_mode` | box | vision/bottle | `box` 병 둘레 / `roi` 판정 구역 전체 |
| `vision.crop_margin` | 0.20 | vision/bottle | box 자르기 여백 |
| `vision.gradcam` | true | app | 판정 뒤 Grad-CAM 그림을 별도 스레드에서 만들어 대시보드 '최근 판정'에 표시 (`data/captures/cam/`) |
| `vision.capture_dir` | data/captures | app | 판정 사진 저장 폴더 (재학습용) |
| `vision.detect.diff_thresh` | 60 | vision/bottle/detect | 기준 사진과 밝기 차이 기준 (2026-11-29 40 → 60) |
| `vision.detect.min_area_frac` | 0.03 | vision/bottle/detect | 물체로 볼 최소 크기 (구역 대비) |
| `vision.detect.max_blob_width_frac` | 0.9 | vision/bottle/detect | 구역 폭의 이 비율 이상인 가로로 긴 덩어리는 벨트 띠로 보고 뺌 |
| `vision.detect.trigger` | line | vision/bottle/detect | 판정 시점. `line`: 병 박스 중심이 판정선을 넘으면 / `box`: 병 전체가 구역 안에 들어오면 |
| `vision.detect.line_x` | null | vision/bottle/detect | 판정선 x (화면 픽셀). null이면 판정 구역 가운데 |
| `vision.detect.line_tol` | 40 | vision/bottle/detect | 중심이 선에서 이 픽셀 안이면 판정 위치 |
| `vision.detect.line_need_tail` | true | vision/bottle/detect | (line) 병 박스가 들어오는 쪽 구역 가장자리에서 `edge_margin` 넘게 떨어져야 판정 (병 뒤쪽이 화면 밖일 때 입구만 보고 판정하지 않게). 구역보다 긴 병이면 false |
| `vision.detect.edge_margin` | 10 | vision/bottle/detect | (box) 가장자리에서 떨어져야 하는 픽셀. (line_need_tail) 들어오는 쪽 가장자리 여백 |
| `vision.detect.edge_axis` | x | vision/bottle/detect | 가장자리 검사 방향 `x` 좌우 / `y` 위아래 / `xy` 네 방향 |
| `vision.detect.stable_frames` | 5 | vision/bottle/detect | 완전히 들어온 상태가 이만큼 이어지면 멈춤 |
| `vision.detect.clear_frames` | 10 | vision/bottle/detect | 구역이 이만큼 비어야 다음 병 |
| `vision.detect.baseline_s` | 20 | vision/bottle/detect | 빈 벨트 기준 만들기(벨트가 돌 때): 모으는 시간. 벨트가 한 바퀴 이상 돌 시간 |
| `vision.detect.baseline_frames` | 60 | vision/bottle/detect | 그동안 모을 사진 수 |
| `vision.detect.verify_s` | 10 | vision/bottle/detect | 만든 뒤 빈 벨트로 오감지를 세는 시간 |
| `vision.detect.tol_extra` | 10 | vision/bottle/detect | 자리별 허용치 = 모으는 동안 그 자리가 흔들린 최대값(손·병이 찍힌 사진은 뺌) + 이 값 |
| `vision.detect.tol_min` | 25 | vision/bottle/detect | 자리별 허용치 최소값. `diff_thresh`는 1장 기준일 때만 |
| `phone.port` | 8443 | app (`--phone`) | 휴대폰 카메라 https 포트 (0.0.0.0, 같은 와이파이) |
| `phone.host_ip` | "" | app | QR에 넣을 노트북 주소. 비우면 자동 |
| `phone.send_width` | 1280 | 휴대폰 페이지 | 휴대폰이 보내는 사진 폭 |
| `phone.jpeg_quality` | 0.85 | 휴대폰 페이지 | JPEG 화질 (0~1) |
| `phone.interval_ms` | 100 | 휴대폰 페이지 | 한 장 보낸 뒤 다음 장까지 쉬는 시간 |
| `phone.timeout_ms` | 2000 | vision/bottle/phone.py | 사진이 이 시간 안 오면 끊김 (도착·비었음 신호 안 냄) |
| `webtest.port` | 8100 | vision/webtest | 카메라 인식 웹 테스트 포트 |
| `webtest.interval_ms` | 500 | vision/webtest | 자동 인식 간격 |
| `webtest.fallback_model` | yolo11n-cls.pt | vision/webtest | 학습 가중치가 없을 때 쓰는 기본 분류 모델 |
| `gesture.*` | | vision/gesture | 손짓 인식 |
| ~~`safety.warn_distance_cm`~~ | (40) | (없음) | 2026-12-03 없앰. 접근 경고를 없애 손 3 `WARN_MM`도 지웠고 파이썬에서도 읽지 않는다. yaml에는 주석으로만 남김 |
| `safety.stop_distance_cm` | 20 | 손 3 | 위험 정지 거리 |
| `safety.heartbeat_period_ms` | 200 | 손 3 | |
| `safety.heartbeat_timeout_ms` | 600 | 우노 | 게이트웨이가 0.1초마다 토글 |
| `app.record` | local | app | `local` SQLite 바로 기록 / `mqtt` 도커 대시보드로 발행 (`RECORD`) |
| `app.sorting` | true | app | 판정을 손 1·2에 보내 분기할지 |
| `app.stop_to_judge` | false | app | false: 벨트를 멈추지 않고 판정 / true: 예전처럼 멈추고 판정 |
| `app.settle_ms` | 400 | app | (`stop_to_judge: true`) 벨트 멈춘 뒤 촬영까지 대기 |
| `app.resume_delay_ms` | 2000 | app | (`stop_to_judge: true`) 판정 뒤 자동 출발까지 대기 |
| `app.flow.speed_mm_s` | {N: null} | app | 벨트 속도 mm/초 (보통 `N`. 저속은 2026-12-02 없앰). 실측 |
| `app.flow.hand1_mm` / `hand2_mm` | null | app | 판정 구역 들어오는 쪽 가장자리 → 손 1·2 날개판 앞끝. 실측 |
| `app.flow.flap_mm` | null | app | 날개판이 벨트를 따라 차지하는 길이. 실측 |
| `app.flow.bottle_mm` | 250 | app | 가장 긴 병 길이 |
| `app.flow.flap_ms` | 400 | app, 손 1·2 | 날개판 회전 시간 (`WRIST_MOVE_MS`) |
| `app.flow.margin_ms` | 300 | app | 전송·라디오 지연 여유 |
| `app.ack_timeout_ms` | 1500 | app | 손 ACK 대기 |
| `app.sort_hold_ms` | 1200 | 손 1·2 | 날개판 유지 시간 |
| `dashboard.host` | 127.0.0.1 | app | 다른 기기에서 보려면 0.0.0.0. 로그인이 설정돼 있어야 열림 (protocol.md 6.1) |
| `dashboard.port` | 8000 | app | |
| `dashboard.db_path` | data/logs/pet.db | app, dashboard | SQLite 파일 (`DB_PATH`) |
| `dashboard.preview_ms` | 200 | app | 실시간 화면 갱신 간격 |
| `dashboard.local_start` | true | app | 실제 벨트 "출발" 버튼을 노트북 앞 화면에만 (우노에 `RESET`). false면 리셋 버튼으로만 |
| `dashboard.https` | true | app | 다른 기기에 열 때 https (자체 서명 인증서) |
| `dashboard.auth.trust_local` | true | dashboard | 노트북 자신(127.0.0.1)은 로그인 없이 관리자 |
| `dashboard.auth.viewer_live` | true | dashboard | 일반 계정도 실시간 화면을 봄 |
| `dashboard.auth.session_hours` | 8 | dashboard | 로그인 유지 최대 시간 |
| `dashboard.auth.idle_minutes` | 120 | dashboard | 요청이 없으면 로그아웃되는 시간 |
| `dashboard.auth.login_max_fail` | 5 | dashboard | 같은 주소·이메일 로그인 실패 허용 횟수 |
| `dashboard.auth.login_lock_s` | 300 | dashboard | 실패가 많을 때 로그인 막는 시간 |
| `dashboard.auth.control_lock_s` | 60 | dashboard | 조작권 유지 시간 (정지는 예외) |
| `supabase.bucket` | captures | dashboard | Supabase 사본: 판정 사진 Storage 버킷 (비공개) |
| `supabase.upload_images` | true | dashboard | false면 표만 올림 |
| `supabase.queue_max` | 1000 | dashboard | 인터넷이 끊겼을 때 쌓아 둘 기록 수 |

## 환경 변수 (.env)

| 변수 | 예 | 설명 |
| --- | --- | --- |
| `GATEWAY_PORT` | COM5 | 게이트웨이 micro:bit 포트 |
| `ARDUINO_PORT` | COM6 | 우노 포트 |
| `MQTT_HOST` | localhost | |
| `MQTT_PORT` | 1883 | |
| `DB_PATH` | data/logs/pet.db | 대시보드 DB 위치 (도커 안에서는 /data/pet.db) |
| `RECORD` | local | 기록 방식 (`app.record`) |
| `SUPABASE_URL` | https://xxxx.supabase.co | Supabase 사본 기록 (둘 다 있을 때만 켜짐, 모의 실행은 안 올림) |
| `SUPABASE_SERVICE_KEY` | sb_secret_… | Supabase secret(service_role) 키. **비밀**: 브라우저·깃허브에 두지 않음 |
| `SUPABASE_ANON_KEY` | sb_publishable_… | 대시보드 로그인용 공개 키 (`SUPABASE_URL`과 같이 있을 때 로그인 켜짐). 노트북 서버만 씀 |

- `python -m app`은 시작할 때 저장소 맨 위 `.env`를 읽는다 (`common/config.load_env_file`, 2026-11-29). 이미 있는 환경 변수가 우선이고 빈 값은 무시한다. pytest는 `.env`를 읽지 않는다.
