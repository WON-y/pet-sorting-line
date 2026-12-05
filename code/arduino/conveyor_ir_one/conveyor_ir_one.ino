// 컨베이어 스텝모터 시리얼 제어 + 적외선 센서 1개 비상정지 (TB6600 드라이버 + 아두이노 우노)
// 시리얼 모니터에서 r 입력 -> 시작, s 입력 -> 정지
// 센서에서 사람이 감지되면 "사람 감지됨" 출력 (벨트 상태와 무관), 벨트가 돌고 있었다면 즉시 정지
// 정지 후에는 r을 다시 입력해야 재시작 (감지 중에는 재시작 불가)
// 드라이버 설정: 마이크로스텝 16 (3200펄스/바퀴)

const int PUL_PIN = 5;   // PUL+
const int DIR_PIN = 2;   // DIR+
const int ENA_PIN = 8;   // ENA+ (연결 안 했으면 그대로 둬도 됨). 2026-12-05 받은 파일에서 이 줄이 빠져 컴파일 오류 → 예전 값(D8)으로 되살림


const int IR_PIN = 12;   // 적외선 센서 OUT

// 센서가 감지했을 때 OUT 핀 값 (테스트 결과: 손을 대면 LOW)
const int DETECT_LEVEL = LOW;

const int PULSE_US = 160;  // 펄스 간격(us). 2026-12-02 80 → 160 (벨트 속도 약 절반, 판정 구역에서 5프레임 확보). 작을수록 빠름, 모터가 떨기만 하면 값을 키울 것

bool running = false;
bool emergency = false;  // 직전 루프에서 사람이 감지 중이었는지 기억 (메시지 중복 출력 방지)

bool personDetected() {
  return digitalRead(IR_PIN) == DETECT_LEVEL;
}

void setup() {
  pinMode(PUL_PIN, OUTPUT);
  pinMode(DIR_PIN, OUTPUT);
  pinMode(ENA_PIN, OUTPUT);
  pinMode(IR_PIN, INPUT);

  digitalWrite(ENA_PIN, LOW);   // 모터 활성화. 안 돌면 HIGH로 바꿔서 테스트
  digitalWrite(DIR_PIN, HIGH);  // 회전 방향. 반대로 돌면 LOW로 변경

  Serial.begin(9600);
  Serial.println("r: 시작 / s: 정지 (적외선 센서 감지 시 자동 정지)");
}

void loop() {
  // 1) 센서 확인: 감지되면 즉시 정지 (가장 먼저 검사)
  bool detected = personDetected();

  if (detected && !emergency) {          // 감지되기 시작한 순간 한 번만
    Serial.println("사람 감지됨");
    if (running) {
      running = false;
      Serial.println("비상정지");
    }
  }
  if (!detected && emergency) {          // 감지가 풀린 순간 한 번만
    Serial.println("감지 해제");
  }
  emergency = detected;

  // 2) 시리얼 입력 확인
  if (Serial.available() > 0) {
    char cmd = Serial.read();
    if (cmd == 'r' || cmd == 'R') {
      if (detected) {
        Serial.println("센서 감지 중이라 시작할 수 없음");
      } else {
        running = true;
        Serial.println("시작");
      }
    } else if (cmd == 's' || cmd == 'S') {
      running = false;
      Serial.println("정지");
    }
  }

  // 3) 시작 상태일 때만 펄스 1번 출력
  if (running) {
    digitalWrite(PUL_PIN, HIGH);
    delayMicroseconds(PULSE_US);
    digitalWrite(PUL_PIN, LOW);
    delayMicroseconds(PULSE_US);
  }
}
