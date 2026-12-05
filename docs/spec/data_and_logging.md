# 데이터·기록 규격

## 1. 이벤트 기록 (SQLite, dashboard 컨테이너)

DB 파일: `data/logs/pet.db` (`dashboard.db_path`). 기본은 노트북 `python -m app` 한 프로그램 안에서 대시보드 모듈(`dashboard/app/store.py`)이 저장한다. 도커로 띄울 때만 dashboard가 MQTT를 구독해 저장한다. 모의 실행(`--mock`)은 `data/mock/pet.db`, `data/mock/captures/`에 따로 저장한다.
Supabase에는 이 기록의 **사본**을 함께 올린다 (6절, 2026-11-29). SQLite가 기본 저장소이고 대시보드 화면·API는 SQLite를 읽는다.

```sql
CREATE TABLE events (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  ts       TEXT NOT NULL,      -- ISO 8601, KST
  topic    TEXT NOT NULL,      -- pet/judgment, pet/safety ...
  type     TEXT NOT NULL,      -- JUDGMENT, SORT, MODE, HAND, WARN, STOP, RUN, CLEAR, ERROR
  bottle   INTEGER,            -- 병 id (해당될 때)
  payload  TEXT NOT NULL       -- 받은 JSON 그대로
);
CREATE INDEX idx_events_ts ON events(ts);
CREATE INDEX idx_events_type ON events(type);
```

```sql
-- 판정 사진 (재학습용). JUDGMENT 이벤트에 img가 있으면 함께 들어간다
CREATE TABLE captures (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id INTEGER,            -- events.id
  ts       TEXT NOT NULL,
  bottle   INTEGER,
  img      TEXT NOT NULL,      -- 병 사진 (사진 폴더 기준 경로)
  full     TEXT,               -- 전체 화면 사진
  pred_cls TEXT, conf REAL, code TEXT, trigger TEXT,
  label    TEXT NOT NULL DEFAULT ''   -- 사람이 확인한 정답: 4클래스 / exclude / '' (미확인)
);
```

- `pet/state`는 화면 표시용이라 저장하지 않는다(최신 값만 메모리).
- 아차사고(선택 S8) = `type IN ('WARN','STOP')` 집계로 계산한다. 따로 테이블을 만들지 않는다.

## 2. 대시보드 집계 정의

| 항목 | 계산 |
| --- | --- |
| 통별 개수 | `JUDGMENT`의 code별 개수 (OK·CO·NG·RE) |
| 재검사 비율 (N11) | RE 수 / JUDGMENT 수 |
| 정지 횟수 | `STOP` 수, cause별 |
| 아차사고 | `WARN` + `STOP` 수, 시간대별 |
| 모드 변경 기록 | `MODE` 목록 |

- **집계 초기화** (대시보드 버튼, 관리자): 기록을 지우지 않고 SQLite `meta` 표에 `stats_since = {"id": 누른 순간의 마지막 이벤트 id, "ts": 시각}`만 남긴다. 집계(`/api/summary`)와 최근 이벤트는 이 id보다 뒤의 것만 센다. 사진 수·정답 수는 재학습용이라 초기화와 상관없이 전체. "되돌리기"는 표시를 지운다. Supabase 사본은 그대로.

## 3. 학습 데이터 (training)

- 원본 이미지는 **깃허브에 올리지 않는다.** 팀 공유 드라이브에 둔다.
- 깃허브에는 `training/manifest.csv`(정답 기준표)와 출처·라이선스 목록만 올린다.

`manifest.csv` 열:

| 열 | 뜻 | 값 |
| --- | --- | --- |
| `file` | 파일 이름 | `P_B07_003.jpg` |
| `group` | 같은 병 묶음 (분할 단위) | `B07` |
| `source` | 출처 | `phone` / `belt` / `online:aihub` / `online:roboflow:<데이터셋>` |
| `license` | 라이선스 (재배포 가능 여부 포함) | `CC0`, `CC BY 4.0`, `aihub`(재배포 불가), `team` 등 |
| `is_pet` | 페트병인가 | 1/0 |
| `is_clear` | 무색투명인가 | 1/0 |
| `has_label` | 라벨이 있는가 | 1/0 |
| `has_content` | 내용물이 남았는가 (기록용, 클래스에 쓰지 않음) | 1/0 |
| `split` | 분할 | `train`/`val`/`test` |
| `removed` | 제외 이유 | 빈칸 또는 `blur`/`crop`/`dup`/`review` |

- 학습 폴더(`dataset/train/<class>/`)는 이 표에서 스크립트로 만든다. 클래스 규칙은 `modes_and_states.md` 4절.
- 분할은 `group` 단위. 같은 병이 train과 val·test에 함께 들어가면 안 된다 (벨트 사진도 같은 병끼리 묶는다).
- 학습 데이터: AI Hub·Roboflow 이미지를 전처리해 쓰고, 재료 도착 후 시연 조명·카메라 그대로 찍은 벨트 사진(`W`)으로 미세조정한다.
- **최종 평가(N10·N11)는 벨트 사진(`source=belt`)으로만** 한다.
- 재배포가 제한된 이미지(AI Hub 등)는 저장소에 올리지 않는다. 출처·라이선스는 manifest에 반드시 적는다.
- 파일 이름 규칙: `출처_병번호_순번.jpg` (출처 `P` 휴대폰, `W` 벨트 웹캠, `O` 온라인). 한글·공백 금지.

### 벨트 촬영 사진 (자동 저장)

- 라인이 판정할 때마다 `vision.capture_dir`(기본 `data/captures/`)에 날짜 폴더로 저장한다: `YYYYMMDD/W_YYYYMMDD-HHMMSS_<병id>_crop.jpg`(병 사진, 레터박스 전) + `..._full.jpg`(전체 화면). 깃허브에 올리지 않는다(`.gitignore`).
- 병 번호를 모르므로 시각과 app 병 id를 이름에 쓴다. `group`(같은 병 묶음)은 사람이 정리할 때 채운다.
- 대시보드 "촬영 사진"에서 정답을 고르면 `captures.label`에 저장되고, `/api/captures.csv`로 manifest와 같은 열의 목록을 받는다(`source=belt`, `license=team`). 학습에서 뺄 사진은 `exclude` → `removed=review`.
- Grad-CAM 그림 (`vision.gradcam`, 2026-12): 판정 뒤 별도 스레드가 `cam/YYYYMMDD/W_..._cam.jpg`로 저장한다 ([모델 입력 | 색 모델 | 라벨 모델] 한 장). **학습용 사진 폴더와 섞이지 않게 `cam/` 아래**에 두고, 이벤트·Supabase에는 넣지 않는다. 앞 그림을 만드는 중이면 그 병은 건너뛴다. 설명용이며 판정에 쓰지 않는다.

## 4. 사진 전처리 규칙 (학습·판정 공통)

- 판정 구역(ROI)만 자른다: `vision.roi`. 웹캠 감지로 병 박스를 찾았으면 박스 둘레 정사각형(`vision.crop_margin`)을 자른다(`vision.crop_mode: box`, `preprocess.crop_box`). 온라인 학습 사진(병 둘레로 자른 사진)과 구도를 맞추기 위해서다.
- 비율 유지 + 224×224 회색 레터박스: `vision.letterbox_color`.
- 학습과 판정은 **같은 함수**(`vision/bottle/preprocess.py`)를 쓴다.
- 색이 정답 정보이므로 색조 증강 금지(`hsv_h=0`), RandAugment·무작위 지우기(`erasing=0`) 금지.

## 5. 올리면 안 되는 것

- 사람 얼굴·손이 나온 사진과 영상 (손짓 데이터 포함)
- 연락처·주소가 들어간 문서 (재료 신청서 등)
- `data/logs/`, `runs/`, 학습 이미지, `.env`

## 6. Supabase 사본 기록 (선택)

`dashboard/app/supabase_mirror.py`. SQLite에 기록할 때마다 같은 내용을 큐에 넣고, 백그라운드 스레드가 Supabase REST로 보낸다.

- **바꿔 끼우지 않고 사본으로 둔 이유**: 인터넷이 끊겨도 라인·대시보드가 그대로 돌아야 하고, 판정 루프가 네트워크를 기다리면 안 된다.
- 켜는 법: `.env`에 `SUPABASE_URL`, `SUPABASE_SERVICE_KEY` (config.md). 모의 실행(`--mock`)은 올리지 않는다.
- 끊기면 기다렸다가 같은 항목을 다시 보낸다 (네트워크 오류·5xx·429). 이미 보낸 단계(이벤트 행, 올린 사진)는 다시 보내지 않는다.
  요청이 틀린 4xx는 버리고 경고. 큐가 `supabase.queue_max`를 넘으면 오래된 것부터 버린다.
- 사진은 Storage 버킷(`supabase.bucket`, 비공개)에 로컬과 같은 경로(`YYYYMMDD/W_..._crop.jpg`)로 올린다.
- 대시보드에서 단 정답(`label`)은 `img` 경로로 같은 사진을 찾아 고친다 (로컬 id와 Supabase id는 다르다).
- 상태: `/api/summary`의 `supabase` (`pending` 보낼 것, `sent`, `dropped`, `error`).
- `pet/state`는 SQLite와 같이 올리지 않는다.

Supabase SQL Editor에서 한 번 실행 (열은 1절과 같다. `ts`는 `timestamptz`, `payload`는 `jsonb`):

```sql
create table events (
  id       bigint generated always as identity primary key,
  ts       timestamptz not null,
  topic    text not null,
  type     text not null,
  bottle   integer,
  payload  jsonb not null
);
create index idx_events_ts on events (ts);
create index idx_events_type on events (type);

create table captures (
  id       bigint generated always as identity primary key,
  event_id bigint references events (id),
  ts       timestamptz not null,
  bottle   integer,
  img      text not null unique,      -- 정답 고칠 때 찾는 열쇠
  "full"   text,                      -- full은 예약어라 따옴표
  pred_cls text,
  conf     real,
  code     text,
  trigger  text,
  label    text not null default ''
);
create index idx_captures_label on captures (label);

-- 공개 키(anon)로는 읽기·쓰기 못 하게. 노트북은 secret(service_role) 키라 RLS를 거치지 않는다
alter table events   enable row level security;
alter table captures enable row level security;
```

Storage → New bucket → 이름 `captures`, **Public 끔**.

## 7. 대시보드 계정·접속 기록 (2026-12)

### 계정 (Supabase Auth)

- 계정·비밀번호는 **Supabase Auth**에 둔다. 비밀번호는 Supabase가 해싱해 저장하고, 노트북·SQLite에는 비밀번호를 저장하지 않는다.
- 받는 정보는 **이메일과 비밀번호뿐**이다 (이름·전화번호 받지 않음).
- 역할은 `app_metadata.role` (`admin` / 없으면 일반). secret 키로만 바뀌어 사용자가 스스로 관리자가 될 수 없다.
- 로그인하면 노트북이 무작위 세션 값을 만들어 쿠키로 준다. 세션은 노트북 메모리에만 있다 (프로그램을 다시 켜면 다시 로그인). Supabase 토큰·키는 브라우저에 주지 않는다.

Supabase 대시보드에서 한 번:

1. Authentication → Sign In / Providers → **Allow new users to sign up 끔** (아무나 가입 못 하게, 계정은 관리자가 만든다)
2. Project Settings → API Keys → publishable(또는 anon) 키를 노트북 `.env`의 `SUPABASE_ANON_KEY`에
3. 계정 만들기 (노트북에서):

```bash
py -m dashboard.users add 팀원@example.com --admin   # 관리자 (비밀번호는 화면에 안 보이게 두 번 입력)
py -m dashboard.users add 손님@example.com            # 일반 (보기만)
py -m dashboard.users list
py -m dashboard.users role 손님@example.com admin     # 역할 바꾸기 (다음 로그인부터)
py -m dashboard.users remove 손님@example.com
```

### 접속·조작 기록 (SQLite `audit`)

```sql
CREATE TABLE audit (
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  ts      TEXT NOT NULL,     -- ISO 8601, KST
  ip      TEXT,              -- 접속한 기기 주소
  email   TEXT, role TEXT,   -- 누가 (노트북 자신은 "노트북(로컬)")
  action  TEXT NOT NULL,     -- 로그인, 로그아웃, POST /api/line/hold ...
  ok      INTEGER NOT NULL,  -- 1 성공, 0 실패·거부
  detail  TEXT               -- 실패 이유, 응답 코드
);
```

- 로그인 성공·실패, 로그아웃, 관리자 조작(POST), 권한 없는 조작 시도, 다른 사이트에서 온 요청을 남긴다.
- **비밀번호·세션 값은 남기지 않는다.** Supabase에는 올리지 않는다 (노트북 SQLite에만). 대시보드 "접속·조작 기록"(관리자만)에서 본다.
