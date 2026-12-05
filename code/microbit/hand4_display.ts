// =====================================================================
//  신호 손 (원격 표시) - 손 4
//  - 라인에서 떨어진 관리자 쪽에서, 라디오로 받은 모드·위험 상태를
//    손가락, LED, 소리로 보여 준다. 센서 입력 없음.
//  - 2026-12-02: 모드 1 자동, 2 일시 정지, 3 점검 잠금 (저속 없앰)
//  - 2026-12-03: 도움 요청·접근 경고 표시를 없애고(안전 기능 정리), 관리자 얼굴 확인을 추가.
//    점검 잠금(3) 중 WonderCam이 관리자 얼굴(학습 ID ADMIN_FACE_ID)을 FACE_NEED프레임 연속으로 보면
//    라디오 "auth"=1을 보낸다. 손 3은 이것을 받으면 바로 일시 정지(2)로 푼다 (2026-12-05).
//    얼굴 사진은 WonderCam 본체에만 학습해 두고 노트북·깃허브에 남기지 않는다.
//  - 2026-12-05: 점검 잠금 중 관리자가 아닌 얼굴(학습 안 된 얼굴, 관리자 말고 다른 번호로 학습된 얼굴)이
//    STRANGER_NEED프레임 연속 보이면 이 손만 손목을 좌우로 흔든다("아니요", 도리도리). 라디오는 보내지 않는다.
//  필요한 확장: https://github.com/Hiwonder/StartbitV2
//              https://github.com/Hiwonder/WonderCam (FACE_ON = true일 때)
// =====================================================================

// ---------------- 설정 (★ 표시는 실물에 맞춰 꼭 확인) ----------------
const RADIO_GROUP = 73       // ★ 손 4대 + 게이트웨이 모두 같은 값
const LINK_TIMEOUT_MS = 2000 // 신호 손(3) 신호가 이 시간 끊기면 "?" 표시

// 관리자 얼굴 확인 (점검 잠금 해제용)
// ★ WonderCam을 손 4에 연결하지 않았으면 false (true인데 카메라가 없으면 "E"를 띄우고 멈춘다)
const FACE_ON = true
const ADMIN_FACE_ID = 1      // ★ WonderCam 본체 얼굴 인식에서 관리자를 학습한 번호
const FACE_NEED = 8          // ★ 연속 n프레임(약 0.8초) 보여야 확인 (지나가는 얼굴 오인 방지)
const FACE_PERIOD = 100      // 얼굴 읽기 간격 ms
const STRANGER_NEED = 15     // ★ 관리자가 아닌 얼굴이 연속 n프레임(약 1.5초) 보이면 도리도리. 관리자도 처음 몇 프레임은
                             //   학습 안 된 얼굴로 읽힐 수 있어 FACE_NEED보다 길게 둔다
const SHAKE_GAP_MS = 3000    // 도리도리 뒤 이 시간 동안은 다시 흔들지 않음 (계속 서 있어도 3초마다 한 번)
const SHAKE_DEG = 35         // ★ 손목을 가운데에서 좌우로 돌리는 각도
const SHAKE_TIMES = 3        // 좌우 왕복 횟수

const WRIST_CENTER = 90
const OPEN_THUMB = 50
const CLOSE_THUMB = 130
const OPEN_FINGER = 130
const CLOSE_FINGER = 50

// ---------------- 상태 ----------------
let mode = 2
let danger = 0               // 0 정상, 2 정지 거리 (손 3이 보냄)
let linkOk = false
let lastLinkMs = 0
let posedKey = -1
let blinkOn = false
let faceN = 0                // 관리자 얼굴이 연속으로 보인 프레임 수
let faceOk = false           // 지금 관리자 얼굴을 확인한 상태 (auth를 보내는 중)
let strangerN = 0            // 관리자가 아닌 얼굴이 연속으로 보인 프레임 수
let shakeReq = false         // 손 동작 루프에 도리도리를 부탁함
let lastShakeMs = -SHAKE_GAP_MS

// ---------------- 시작 (라디오 수신보다 먼저) ----------------
StartbitV2.startbit_Init()
if (FACE_ON) {
    wondercam.wondercam_init(wondercam.DEV_ADDR.x32)   // 카메라가 없으면 "E"를 띄우며 기다림
    wondercam.ChangeFunc(wondercam.Functions.FaceDetect)
}
radio.setGroup(RADIO_GROUP)
updateLed()
basic.showString("?")

// ---------------- 서보·자세 ----------------
function servo(index: number, angle: number, ms: number) {
    StartbitV2.setPwmServo(StartbitV2.startbit_servorange.range1, index, angle, ms)
}

function fingers(t: boolean, i: boolean, m: boolean, r: boolean, p: boolean, ms: number) {
    servo(1, t ? OPEN_THUMB : CLOSE_THUMB, ms)
    servo(2, i ? OPEN_FINGER : CLOSE_FINGER, ms)
    servo(3, m ? OPEN_FINGER : CLOSE_FINGER, ms)
    servo(4, r ? OPEN_FINGER : CLOSE_FINGER, ms)
    servo(5, p ? OPEN_FINGER : CLOSE_FINGER, ms)
}

// 손 3과 같은 자세 (작업자 수신호를 그대로 따라 함)
function poseForMode(m: number) {
    if (m == 1) fingers(false, false, true, true, true, 400)        // OK 사인 (엄지·검지 접고 3·4·5 폄)
    else if (m == 3) fingers(true, true, true, true, true, 400)     // 손바닥 활짝 (점검 잠금)
    else fingers(false, false, false, false, false, 400)            // 주먹 (2 일시 정지, 신호 끊김)
    servo(6, WRIST_CENTER, 500)  // 손목은 모든 모드에서 가운데 (2026-12-05 점검 잠금 손목 돌림 없앰, 손 3과 같게)
}

// ---------------- LED·소리 ----------------
function setColor(r: number, g: number, b: number, board: StartbitRGBColors) {
    RGBSonar.SETRGB(RGBSonar.RGBMode.rgb, RGBSonar.RGBNum.all, r, g, b)
    StartbitV2.startbit_setPixelRGB(StartbitLights.All, board)
    StartbitV2.startbit_showLight()
}

function ledOff() {
    RGBSonar.SETRGB(RGBSonar.RGBMode.rgb, RGBSonar.RGBNum.all, 0, 0, 0)
    StartbitV2.startbit_clearLight()
}

function updateLed() {
    if (!linkOk) setColor(80, 0, 80, StartbitRGBColors.Violet)
    else if (faceOk) setColor(0, 0, 255, StartbitRGBColors.Blue)     // 관리자 확인됨 (손 3이 일시 정지로 풂)
    else if (mode == 1) setColor(0, 255, 0, StartbitRGBColors.Green)
    else setColor(255, 0, 0, StartbitRGBColors.Red)
}

function beep(freq: number, ms: number) {
    control.inBackground(function () {
        music.playTone(freq, ms)
    })
}

function showState() {
    if (!linkOk) basic.showString("?")
    else if (danger == 2) basic.showIcon(IconNames.No)
    else if (faceOk) basic.showIcon(IconNames.Yes)
    else basic.showNumber(mode)
}

// ---------------- 라디오 ----------------
radio.onReceivedValue(function (name: string, value: number) {
    let changed = false
    if (name == "mode") {
        lastLinkMs = control.millis()
        if (!linkOk) { linkOk = true; changed = true }
        if (value >= 1 && value <= 3 && value != mode) { mode = value; changed = true }
    } else if (name == "dng") {
        let d = value == 2 ? 2 : 0                // 1(주의)은 2026-12-03 없앰. 혹시 오면 정상으로 본다
        if (d != danger) {
            if (d == 2) beep(1200, 600)           // 정지 거리 진입 경고
            danger = d
            changed = true
        }
    }
    if (changed) {
        updateLed()
        showState()
    }
})

// ---------------- 신호 감시 + 잠금 깜빡임 ----------------
basic.forever(function () {
    if (linkOk && control.millis() - lastLinkMs > LINK_TIMEOUT_MS) {
        linkOk = false
        updateLed()
        showState()
        beep(330, 400)
    }
    if (linkOk && !faceOk && mode == 3) {
        blinkOn = !blinkOn
        if (blinkOn) setColor(255, 0, 0, StartbitRGBColors.Red)
        else ledOff()
    }
    basic.pause(400)
})

// ---------------- 손 동작 루프 (서보는 이 루프만 움직임) ----------------
basic.forever(function () {
    // 도리도리: 관리자가 아닌 얼굴 (점검 잠금 중, 손가락은 활짝 그대로 손목만 좌우)
    if (shakeReq) {
        shakeReq = false
        for (let k = 0; k < SHAKE_TIMES; k++) {
            servo(6, WRIST_CENTER - SHAKE_DEG, 150)
            basic.pause(200)
            servo(6, WRIST_CENTER + SHAKE_DEG, 150)
            basic.pause(200)
        }
        servo(6, WRIST_CENTER, 200)
        basic.pause(200)
        showState()
        return
    }
    // 모드 자세 (신호 끊김이면 주먹)
    let key = linkOk ? mode : 2
    if (posedKey != key) {
        poseForMode(key)
        posedKey = key
    }
    basic.pause(100)
})

// ---------------- 관리자 얼굴 확인 루프 (점검 잠금 중에만) ----------------
// 얼굴을 확인하는 동안 0.3초마다 auth=1을 보낸다. 손 3은 받으면 바로 일시 정지(2)로 푼다 (2026-12-05).
// 이 손은 모드를 바꾸지 않는다. 모드의 기준은 계속 손 3이다.
let lastAuthMs = 0
basic.forever(function () {
    if (!FACE_ON) { basic.pause(500); return }
    let seen = false
    let stranger = false
    if (linkOk && mode == 3) {
        wondercam.UpdateResult()
        // 이번 프레임에 학습된 얼굴이 하나 이상 있을 때만 ID를 찾는다 (2026-12-05).
        // IsDetectedFace()는 얼굴 수와 상관없이 결과 칸 29개를 다 뒤져서, 빈 칸에 남은 예전 번호를 잘못 볼 수 있다.
        // 확장의 결과 버퍼는 밖에서 읽을 수 없어서, 이번 프레임의 학습된 얼굴 수(LearnedFaceNum)로 먼저 거른다.
        seen = wondercam.LearnedFaceNum() > 0 && wondercam.IsDetectedFace(ADMIN_FACE_ID)
        // 얼굴은 있는데 관리자는 없음 = 학습 안 된 얼굴 또는 관리자 말고 다른 번호로 학습된 얼굴
        stranger = !seen && wondercam.FaceNum() > 0
    }
    faceN = seen ? faceN + 1 : 0
    strangerN = stranger ? strangerN + 1 : 0
    if (strangerN >= STRANGER_NEED && !faceOk && control.millis() - lastShakeMs >= SHAKE_GAP_MS) {
        lastShakeMs = control.millis()
        strangerN = 0
        shakeReq = true
        beep(220, 400)
        basic.showIcon(IconNames.No)        // 손 동작 루프가 흔든 뒤 원래 표시로 돌림
    }
    let ok = faceN >= FACE_NEED
    if (ok != faceOk) {
        faceOk = ok
        if (faceOk) beep(1047, 120)
        updateLed()
        showState()
    }
    if (faceOk && control.millis() - lastAuthMs >= 300) {
        lastAuthMs = control.millis()
        radio.sendValue("auth", 1)
    }
    basic.pause(FACE_PERIOD)
})
