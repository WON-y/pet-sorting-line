// [손 2 전용 시험] hand12_sort_test.ts를 HAND_ID = 2로 고정해 복사한 파일. 시험 동작을 고칠 때는 두 파일을 함께 고친다.
// =====================================================================
//  [시험용] 작업 손 단독 분류 시험 - 손 3·아두이노 없이 날개판 분류만 시험
//  - hand12_sorter.ts에서 "모드·신호 끊김 검사"만 뺀 것. 손 3이 없어도 판정이 오면 바로 움직인다.
//  - 판정 받는 길 두 가지:
//    1) 무선: 판정 "jdg"를 받는다. 노트북 쪽에는 확장보드 없는 micro:bit 하나에
//       gateway_bridge.ts를 그대로 올려 USB로 꽂으면 된다 (손 3·아두이노 없어도 판정은 중계함).
//       노트북에서 J0~J4 한 줄 → 게이트웨이가 무선 전송 → 이 손이 날개판을 돌림.
//    2) 버튼: 노트북 없이 A(분기 판정)·B(적합 판정)로 흉내.
//  - 로고 터치 = 각도 찾기 모드 (A/B로 손목을 5°씩 돌리며 각도 숫자 확인)
//  - 손 micro:bit는 USB 시리얼을 못 쓴다 (startbit_Init이 시리얼을 확장보드로 돌림). 그래서 무선을 쓴다.
//  - 실제 라인에서는 꼭 hand12_sorter.ts로 되돌릴 것 (이 파일은 손 3 정지 신호를 따르지 않음).
//  필요한 확장: https://github.com/Hiwonder/StartbitV2
//  사용법: MakeCode 새 프로젝트 → 확장 추가 → JavaScript 탭에 전체 붙여넣기
// =====================================================================

// ---------------- 설정 (★ 표시는 실물에 맞춰 꼭 확인. hand12_sorter.ts와 같은 값) ----------------
const HAND_ID: number = 2    // 손 2 전용 (바꾸지 말 것)
const RADIO_GROUP = 73       // ★ 게이트웨이와 같은 값

// 기본(통과) = 손 1은 손바닥이, 손 2는 손등이 앞을 보는 자세 (12-02). 분기 = 거기서 손목을 튼 자세
// 트는 방향: 손 1은 왼쪽, 손 2는 오른쪽. 날개판 때문에 손 1은 손바닥이, 손 2는 손등이 벨트를 향하게
// 달려 있어서, 날개판이 같은 쪽으로 비스듬해지려면 손 2는 반대(오른쪽)로 돌려야 한다 (12-02 실물)
const WRIST_PALM_FRONT = 90  // ★ 손바닥이 앞을 보는 손목 각도 (통과 위치)
const WRIST_BACK_FRONT = 180 // ★ 손등이 앞을 보는 손목 각도 (손바닥 자세에서 반 바퀴. 손 2 통과 위치)
const WRIST_LEFT_TURN = 45   // ★ 분기할 때 트는 양 (도). 방향은 WRIST_TURN_DIR
const WRIST_LEFT_SIGN = 1    // ★ (12-02 실물: -1이면 오른쪽으로 돌아서 왼쪽으로 바꿈) 각도가 커질 때 손목이 왼쪽으로 돌면 1, 오른쪽으로 돌면 -1
const WRIST_PARALLEL = HAND_ID == 2 ? WRIST_BACK_FRONT : WRIST_PALM_FRONT  // 통과 (손 1 손바닥 앞, 손 2 손등 앞)
const WRIST_TURN_DIR = HAND_ID == 2 ? -1 : 1   // 분기 때 트는 방향: 1 왼쪽(손 1), -1 오른쪽(손 2)
const WRIST_DIVERT = WRIST_PARALLEL + WRIST_LEFT_SIGN * WRIST_TURN_DIR * WRIST_LEFT_TURN  // 분기 (손 1 왼쪽, 손 2 오른쪽으로 튼)
const WRIST_MOVE_MS = 400    // 날개판 회전 시간

const REST_THUMB = 50        // ★ 손가락 쉬는 자세 (고정 장치와 부딪히지 않게)
const REST_FINGER = 130

// ---------------- 약속 (hand12_sorter.ts와 같음) ----------------
// 판정: 0 재검사, 1 투명 적합, 2 내용물 남음, 3 라벨 있음, 4 유색·불투명
// 라디오 "jdg" = 순번*10+판정 (게이트웨이가 3번 반복 전송, 순번으로 중복 제거)

// ---------------- 상태 ----------------
let wristNow = -1
let lastSeq = -1
let count = 0                // 받은 판정 수
let divertCount = 0          // 분기한 수
let calMode = false          // 각도 찾기 모드 (로고 터치로 켜고 끔)
let calAngle = WRIST_PARALLEL

// ---------------- 시작 (라디오 수신보다 먼저) ----------------
StartbitV2.startbit_Init()
// 소리 끄기 (12-02): startbit_Init()이 배터리 6.8V 미만이면 2초마다 경고음을 내서 끔. 손 1·2는 원래 소리를 안 씀
// 주의: 저전압 경고도 같이 꺼진다. 날개판이 덜 돌거나 떨리면 배터리부터 충전할 것
music.setBuiltInSpeakerEnabled(false)
pins.setAudioPinEnabled(false)
radio.setGroup(RADIO_GROUP)
radio.setTransmitPower(7)
restFingers()
moveWrist(WRIST_PARALLEL)
setColor(0, 0, 255, StartbitRGBColors.Blue)    // 파랑 = 시험 프로그램, 판정 기다림
basic.showString("T" + HAND_ID)                // T1 / T2 = 시험 프로그램

// ---------------- 서보 ----------------
function servo(index: number, angle: number, ms: number) {
    StartbitV2.setPwmServo(StartbitV2.startbit_servorange.range1, index, angle, ms)
}

function restFingers() {
    servo(1, REST_THUMB, 600)
    for (let i = 2; i <= 5; i++) servo(i, REST_FINGER, 600)
}

function moveWrist(angle: number) {
    if (angle == wristNow) return
    servo(6, angle, WRIST_MOVE_MS)
    wristNow = angle
}

// ---------------- LED ----------------
function setColor(r: number, g: number, b: number, board: StartbitRGBColors) {
    RGBSonar.SETRGB(RGBSonar.RGBMode.rgb, RGBSonar.RGBNum.all, r, g, b)
    StartbitV2.startbit_setPixelRGB(StartbitLights.All, board)
    StartbitV2.startbit_showLight()
}

// ---------------- 분류 ----------------
function shouldDivert(cls: number): boolean {
    if (HAND_ID == 1) return cls == 4                       // 유색·불투명
    return cls == 0 || cls == 2 || cls == 3                 // 재검사·내용물·라벨
}

function onJudgement(cls: number) {
    count += 1
    if (shouldDivert(cls)) {
        moveWrist(WRIST_DIVERT)
        divertCount += 1
        setColor(255, 160, 0, StartbitRGBColors.Orange)     // 주황 = 분기 자세
    } else {
        moveWrist(WRIST_PARALLEL)
        setColor(0, 255, 0, StartbitRGBColors.Green)        // 초록 = 통과 자세
    }
    basic.showNumber(cls)                                   // 날개판을 움직인 뒤 표시
}

// ---------------- 라디오 ----------------
radio.onReceivedValue(function (name: string, value: number) {
    if (name != "jdg") return        // mode·help·dng는 무시 (시험용)
    if (calMode) return              // 각도 찾기 중에는 판정 무시
    let seq = Math.idiv(value, 10)
    if (seq == lastSeq) return       // 반복 전송된 같은 판정
    lastSeq = seq
    let cls = value % 10
    if (cls >= 0 && cls <= 4) onJudgement(cls)
})

// ---------------- 버튼: 노트북 없이 시험 ----------------
// A: 이 손이 분기할 판정 (손 1 → 4 유색, 손 2 → 2 내용물)
// B: 1 적합 (통과)
// A+B: 받은 판정 수(N) / 분기 수(D) 표시
input.onButtonPressed(Button.A, function () {
    if (calMode) { calStep(-5); return }
    onJudgement(HAND_ID == 1 ? 4 : 2)
})
input.onButtonPressed(Button.B, function () {
    if (calMode) { calStep(5); return }
    onJudgement(1)
})
input.onButtonPressed(Button.AB, function () {
    if (calMode) { basic.showNumber(calAngle); return }
    basic.showString("N" + count + "D" + divertCount)
})

// ---------------- 각도 찾기 모드 (로고 터치로 켜고 끔) ----------------
// 손바닥(→ WRIST_PALM_FRONT)·손등(→ WRIST_BACK_FRONT)이 앞을 보는 각도와 왼쪽으로 튼 각도를 실물에서 찾을 때 쓴다.
// A: 5° 줄임, B: 5° 늘림, A+B: 지금 각도 다시 표시. 움직일 때마다 각도 숫자를 보여 준다.
// 각도가 커질 때 손목이 왼쪽으로 돌면 WRIST_LEFT_SIGN = 1, 오른쪽이면 -1
// 끄면 통과 위치(WRIST_PARALLEL)로 돌아간다.
function calStep(d: number) {
    calAngle = Math.max(0, Math.min(180, calAngle + d))
    servo(6, calAngle, 200)
    wristNow = calAngle
    basic.showNumber(calAngle)
}
input.onLogoEvent(TouchButtonEvent.Pressed, function () {
    calMode = !calMode
    if (calMode) {
        calAngle = wristNow >= 0 ? wristNow : WRIST_PARALLEL
        setColor(255, 255, 255, StartbitRGBColors.White)   // 흰색 = 각도 찾기
        basic.showString("C")
        basic.showNumber(calAngle)
    } else {
        moveWrist(WRIST_PARALLEL)
        setColor(0, 0, 255, StartbitRGBColors.Blue)
        basic.showString("T" + HAND_ID)
    }
})
