# 비전: 페트병 판정 (R4)

- 실행 위치: 노트북 (도커 아님, 웹캠 때문)
- 카메라: USB 웹캠 Coms TB591 (1080p, LED 조명 내장), 클램프 스탠드 + 매직암으로 벨트 위 30~40cm에 고정, 수직으로 내려찍음
- 모델: Ultralytics YOLO 분류 모델(사진 전체 분류, 탐지 아님), 입력 224×224. 여러 모델을 비교해 고른다 → `training/README.md`
- 모델 2개: **색 모델**(clear/color) + **라벨 모델**(label/nolabel) → 합쳐서 4클래스 (`classifier.py`의 `combine`)
- 가중치: `training/weights/color_best.pt`, `label_best.pt` (`settings.yaml: vision.color_model`, `vision.label_model`). 아직 없으면 모두 재검사(RE). 예전 4클래스 `best.pt`는 `vision.model_mode: single`
- WonderCam에는 직접 학습한 모델을 올릴 방법이 문서에 없어, 판정은 노트북에서 한다.

## 흐름

웹캠 도착 감지(빈 벨트 기준과 비교, 병이 판정 구역 안에 완전히 들어옴) → 벨트 `PAUSE` → **1프레임** 촬영 → 병 둘레 자르기(`crop_mode: box`) + 224×224 회색 레터박스 → 4클래스 분류 → 신뢰도 ≥ 0.6이면 확정, 아니면 `RE`(재검사 → 부적합 슈트) → 사진 저장(`data/captures/`) → 자동 출발

- IR 도착 센서는 나중에 보조로 쓴다 (우노 `USE_IR_ARRIVE`, `EVT,ARRIVE`).

### 도착 감지 조정 (2026-11-29, `settings.yaml` `vision.detect`·`vision`)

| 증상 | 설정 |
| --- | --- |
| 병이 벨트 방향으로 다 들어왔는데 계속 "가장자리에 걸침" | `edge_axis: x` (기본) — 좌우 가장자리만 본다. 비스듬한 긴 병이 위아래에 닿아도 됨. 예전 동작은 `xy` |
| 벨트가 돌면 감지 박스가 벨트 띠 전체를 덮음 | `max_blob_width_frac: 0.9` (기본) — 구역 폭 90% 이상인 가로 띠는 벨트로 보고 뺌. 그래도 잡히면 `diff_thresh`(기본 60)를 올림 |
| 웹캠 밝기가 저절로 바뀌어 화면 전체가 '달라짐' | `lock_exposure: true`, `exposure: -3`, `lock_wb: true` — 지원 안 하는 웹캠은 경고만 출력 |

- 웹캠은 OpenCV 기본 백엔드로 연다. 윈도우는 백엔드마다 카메라 번호가 달라 `CAP_DSHOW`로 열면 `camera_index`가 다른 카메라(내장 카메라)를 가리킬 수 있다.
- 노출 값은 조명에 따라 고른다. 실내 USB Camera 기준 평균 밝기: -6 = 57(너무 어두움), -4 = 100, -3 = 137, 자동 ≈ 163. 학습 사진과 밝기가 너무 다르면 판정이 흔들린다.
- 이 USB Camera는 기본 백엔드에서 화이트밸런스 고정을 지원하지 않는다 (경고만 출력).

- 대시보드 **"차이 화면(mask) 보기"**: 판정 구역 자리에 흰색 = 기준과 달라진 픽셀, 파란 테두리 = 벨트 띠로 뺀 덩어리.
  병 없이 벨트만 돌릴 때 거의 검은색이어야 한다.
- 병이 벨트 띠 덩어리에 붙으면 병도 같이 빠질 수 있다 (감지 "비어 있음"). mask 화면을 보고 `diff_thresh`를 올리거나 노출을 고정한다.
- 판정용 자르기는 그대로: 전체 화면에서 병 박스 + 여백 20% 정사각형 → 224 회색 레터박스 (학습과 같음).
- 노출 값을 바꾸면 "빈 벨트 기준 저장"을 다시 누른다.
- 감지는 카메라가 **고정**돼 있어야 한다. 손으로 든 휴대폰 영상은 화면 전체가 움직여 계속 "가장자리에 걸침"이 된다.

- 벨트가 멈춘 상태라 흔들림이 없어 여러 프레임을 모으지 않는다 (`vision.frames: 1`).
- 4클래스와 2단계 분기(손 1: 유색 → 기타, 손 2: 투명·라벨 → 부적합)는 `docs/spec/modes_and_states.md` 4절.
- 병마다 4클래스 이름·판정 코드·신뢰도·시각을 `pet/judgment`로 대시보드에 기록한다.

## 파일

| 파일 | 내용 |
| --- | --- |
| `preprocess.py` | `crop_roi`, `letterbox`, `prepare` — **학습과 판정이 같이 쓰는 전처리** |
| `classifier.py` | `SplitClassifier`(색 + 라벨 모델), `BottleClassifier`(4클래스 하나), `load_classifier`, `combine` (ultralytics는 사용할 때만 import) |
| `decide.py` | 신뢰도 기준 판정 규칙 → (클래스, 판정 코드). 기본 1프레임 |
| `camera.py` | OpenCV 웹캠 읽기 (RGB) |
| `detect.py` | 웹캠 병 도착 감지 (`ArrivalDetector`, 하드웨어 없이 시험하는 `StreakCounter`) |
| `pipeline.py` | `CameraVision` — 웹캠·녹화 영상 → 감지 → 촬영 → 판정 → 대시보드 미리보기 (app이 사용) |
| `phone.py` | `PhoneVision` — 웹캠 대신 휴대폰 카메라 사진으로 같은 일 (`python -m app --phone`, `app/README.md`) |

## 규칙

- 클래스·코드 대응은 `docs/spec/modes_and_states.md` 4절, `common/protocol.CLASS_TO_CODE`.
- `letterbox_color`와 `roi`는 `settings.yaml`에서만 바꾼다. 학습 때와 다르면 정확도가 떨어진다.
- 촬영 환경: 판정 구역 둘레에 가림막을 세우고, 정면 조명과 측면 조명을 비교해 하나로 고정한다.
- 카메라 높이·각도·노출·조명을 바꾸면 다시 학습(미세조정)한다.
- 색이 정답 정보이므로 색조 변경·무작위 지우기 증강은 쓰지 않는다.
- 시험: `tests/test_vision.py` (모델 없이 전처리·판정 규칙 확인)

## 성능 목표 (벨트 위 사진으로만 평가)

| 지표 | 목표 | KPI |
| --- | --- | --- |
| 클래스당 정확도 | 90% 이상 | N10 |
| 라벨 있는 투명 병을 적합으로 통과 | 0회 | N10 |
| 재검사 비율 | 10% 이하 | N11 |

## 예비 경로

YOLO가 목표에 못 미치면 WonderCam 색 인식으로 **투명/유색 2분류만** 시연한다(라벨 판정 없음).

## 할 일

- [ ] 벨트 설치 후 `vision.roi` 정하기
- [ ] 가림막 설치, 정면 조명 vs 측면 조명 50장 비교 후 고정
- [ ] 벨트 데이터로 미세조정(v1), 같은 병은 학습/평가에 섞지 않기, 평가는 벨트 사진으로만 (N10, N11)
