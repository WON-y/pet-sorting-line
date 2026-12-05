// =====================================================================
//  신호 손 (지시) - 손 3
//  - WonderCam 특징 학습으로 작업자 수신호를 읽어 모드를 정하고 라디오로 전송
//    (aihand-factory T7 v3 수신호 인식을 옮겨 옴, 2026-11-25)
//  - 숫자 카드 인식으로 바꿔 쓸 수 있음 (로고 길게 누르기). 카드 1~3 = 모드
//  - 2026-12-02: 저속을 없애고 모드를 1 자동, 2 일시 정지, 3 점검 잠금으로 새로 매김. 엄지 척 수신호 없앰
//  - 2026-12-02: 학습 ID를 모드 번호와 같게 다시 매김 (ID 1 OK, 2 주먹, 3 활짝, 4 빈 배경).
//    빈 화면에서 멈추던 문제: 새 번호로 학습한 빈 배경(ID 4)을 예전 변환표가 점검 잠금(3)으로 바꾼 것으로 보임
//  - 2026-12-03: 안전 기능을 핵심만 남김. 접근 경고(주의 거리·"멈춰" 손짓)와 도움 요청(카드 4·로고 터치) 없앰.
//    초음파는 정지 거리만 본다. 점검 잠금(3) 해제 = 손 4의 관리자 얼굴 확인(라디오 auth) + 여기서 OK 2초
//    (A+B 버튼은 비상용으로 남김)
//  - 손가락으로 모드를 복창(사람 수신호를 그대로 따라 함), 초음파로 정지 거리 감지
//  - 이 손이 모드의 "기준"이다. 0.3초마다 모드를 다시 보내고(살아 있음 신호),
//    이 신호가 끊기면 다른 손과 벨트는 스스로 멈춘다.
//  필요한 확장: https://github.com/Hiwonder/StartbitV2
//              https://github.com/Hiwonder/WonderCam
//              datalogger (확장 목록에서 "datalogger" 검색. 분석 기록용, LOG_ON = false면 안 씀)
//
//  분석 기록 (LOG_ON = true): 모드가 왜 바뀌었는지, 카메라가 몇 번으로 읽었는지, 초음파 거리를
//    micro:bit 안(MY_DATA.HTM)에 남긴다. USB로 꽂고 MICROBIT 드라이브의 MY_DATA.HTM을 브라우저로 열면
//    표로 보인다. 정리: py code/tools/hand3_log.py E:/MY_DATA.HTM  (code/README.md 6.2절)
//    서보 쓰는 손은 USB 시리얼을 못 쓰므로(startbit_Init) 기록은 datalogger로만 한다.
// =====================================================================
//
//  WonderCam 특징 학습(본체에서 미리 학습, 카메라 높이·거리를 시연 때와 같게):
//    ID 1 = OK 사인        → 1 자동
//    ID 2 = 주먹           → 2 일시 정지
//    ID 3 = 손바닥 활짝    → 3 점검 잠금
//    ID 4 = 빈 배경, ID 5·6 = 사람만 서 있음(선택) → "없음"으로 처리 (4 이상은 모두 없음)
//  학습 ID = 모드 번호 (2026-12-02). 숫자 카드도 번호 그대로 (1~3 모드)
//  ※ 빈 배경을 꼭 학습할 것. 학습하지 않으면 빈 화면이 가장 가까운 수신호(주먹 등)로 읽혀 멈출 수 있다.
//  카메라는 작업대(화이트보드)를 내려다보게 고정해 몸이 화면에 안 들어오게 한다.
//
//  올라가기(일시 정지 → 자동):
//    ① OK 사인을 2초 유지, 그 동안 프레임 80% 이상 → ② 접근 위험이 없을 때만
//    → ③ 재가동 예고 3초 (노랑, LED 3·2·1, 손가락 3→2→1개, 삐) → 모드 변경·전송
//    ①·③ 중 활짝·A 버튼·정지 거리 감지면 바로 취소, 주먹은 약 1초 연속이면 취소 (OK 사인 오인식 대비)
//  일시 정지: 약 0.5초 연속이면 즉시. 점검 잠금: 약 1초 연속.
//
//  점검 잠금 해제(점검 잠금 → 일시 정지, 2026-12-03):
//    ① 손 4 WonderCam이 관리자 얼굴을 확인 → 라디오 "auth"=1 (손 4가 보냄)
//    ② 받은 뒤 AUTH_MS(10초) 안에 여기서 OK 사인을 2초 유지(80% 이상) + 정지 거리에 사람 없음
//    → 일시 정지(2). 벨트는 그대로 멈춰 있고, 출발은 OK 2초 + 예고 3초 + 우노 리셋 버튼
//      (점검 잠금(11)은 우노를 잠그므로 리셋 버튼이 필요. 그냥 일시 정지는 2026-12-05부터 OK만으로 다시 돎).
//    얼굴 확인 없이 OK를 보이면 거절(noauth). A+B 버튼은 비상용 해제로 남김.

// ---------------- 설정 (★ 표시는 실물에 맞춰 꼭 확인) ----------------
const RADIO_GROUP = 73       // ★ 손 4대 + 게이트웨이 모두 같은 값

// 정지 거리 (mm). 초음파 시험 뒤 확정. 1번만 감지해도 즉시 멈춤 (주의 거리·경고는 2026-12-03 없앰)
const STOP_MM = 200          // ★ 정지: 일시 정지(모드 2)로 전환

// 점검 잠금 해제: 손 4의 관리자 얼굴 확인(auth)을 받은 뒤 이 시간 안에 OK 2초 유지
const AUTH_MS = 10000        // ★

// ★★ 초음파 접근 감지 켜기/끄기 (2026-11-29 탁상 통신 시험용으로 추가)
// false면 초음파를 읽지 않아 위험 단계가 늘 0이다 → 사람이 다가와도 멈추지 않는다.
// 2026-12-05 다시 끔: 다른 물건까지 잡고, 켜도 일시 정지(2)라서 우노가 잠그지 않는다(OK만으로 풀림).
// 벨트 쪽 손 감지는 우노 IR 손 감지 센서(D12)가 맡는다. 다시 켜면 정지 시험(N1~N5)을 다시 한다.
const SONAR_ON = false

// 인식 (T7 v3 값)
const CONF = 0.5             // ★ 이 신뢰도 이상만 인정 (T7: 틀릴 때도 0.8~0.9라 이것만으로는 못 거름)
const NEED = 5               // 같은 번호 연속 n프레임이면 확정 (약 0.5초)
const LOCK_NEED = 10         // 점검 잠금(3)은 오인식 대비 더 길게 (약 1초)
const PERIOD = 80            // 읽기 간격 ms (읽기 자체 시간 포함 약 0.1초)
// 빈 배경(ID 4)·사람만(5·6)은 readOnce()에서 0(없음)으로 바꾼다
const HOLD_MS = 2000         // ★ 올라가기 유지 시간 (2026-11-29 3초→2초)
const HOLD_PCT = 80          // 유지 시간 동안 같은 수신호 프레임 비율(%) 기준
const COUNT_MS = 3000        // 재가동 예고(카운트다운) 시간

// 분석 기록 (시연 때는 false로 바꿔도 된다)
const LOG_ON = true

// 손 자세
const WRIST_CENTER = 90
const OPEN_THUMB = 50
const CLOSE_THUMB = 130
const OPEN_FINGER = 130
const CLOSE_FINGER = 50

// ---------------- 약속 (모든 프로그램 공통) ----------------
// 모드: 1 자동, 2 일시 정지, 3 점검 잠금 (2026-12-02 저속 없앰)
// 라디오: 보냄 "mode"=1~3, "dng"=0 정상/2 정지거리 (1 주의는 2026-12-03 없앰)
//         받음 "auth"=1 손 4가 관리자 얼굴을 확인함 (점검 잠금 해제에만 씀)
// 아래 "번호"(cand, last, onCommand의 c)는 1·2·3 = 모드, 0 = 없음

// ---------------- 상태 ----------------
let mode = 2                 // 켜지면 일시 정지로 시작 → 수신호 1(OK)로 출발
let danger = 0               // 0 정상, 2 정지 거리 안
let src = 0                  // 0 = 수신호(특징 학습), 1 = 숫자 카드
let posedKey = -1
let blinkOn = false
let authUntil = 0            // 관리자 얼굴 확인이 유효한 시각 (control.millis 기준, 0 = 없음)

let cand = 0                 // 지금 연속으로 보이는 번호 (0 = 없음)
let candN = 0
let candStart = 0
let last = 0                 // 마지막으로 확정한 번호 (계속 보여 줘도 한 번만 반응)
let hold = 0                 // 2초 유지 확인 중인 수신호 (1 = OK). 점검 잠금 중이면 해제, 아니면 출발
let holdStart = 0
let holdHit = 0
let holdTotal = 0
let holdCol = 0
let count = 0                // 재가동 예고 중인 목표 모드 (1), 0이면 없음
let countStart = 0
let countN = 0               // 예고 남은 초 (3·2·1), 손 동작 루프가 손가락으로 보여 줌
let lastMm = 0               // 마지막 초음파 거리 (기록용)
let logOk = LOG_ON           // 기록 공간이 차면 false
let rawId = 0                // 카메라가 준 원래 ID·신뢰도 (기록용, readOnce가 채움)
let rawConf = 0
let prevRaw = -1             // 바로 전 프레임 값 (바뀔 때만 기록)
let prevId = -1
let runN = 0                 // 바로 전 값이 몇 프레임 이어졌는지

// ---------------- 시작 (라디오·버튼 처리보다 먼저) ----------------
StartbitV2.startbit_Init()
wondercam.wondercam_init(wondercam.DEV_ADDR.x32)   // 카메라가 없으면 "E"를 띄우며 기다림
if (LOG_ON) {
    datalogger.mirrorToSerial(false)   // 시리얼은 확장보드로 가 있으므로 켜지 말 것
    // setColumnTitles·log는 인자를 10개까지만 받는다. 열이 11개라 배열을 받는 setColumns/logData를 쓴다.
    datalogger.setColumns(["test", "src", "ev", "raw", "id", "conf", "n", "mm", "mode", "dng", "why"])
    datalogger.onLogFull(function () { logOk = false })
}
setSrc(0)
radio.setGroup(RADIO_GROUP)
radio.setTransmitPower(7)
updateLed()
basic.showNumber(mode)
logEv("boot", "")

// ---------------- 서보·자세 ----------------
function servo(index: number, angle: number, ms: number) {
    StartbitV2.setPwmServo(StartbitV2.startbit_servorange.range1, index, angle, ms)
}

// open: 엄지, 검지, 중지, 약지, 새끼 순서로 편 상태면 true
function fingers(t: boolean, i: boolean, m: boolean, r: boolean, p: boolean, ms: number) {
    servo(1, t ? OPEN_THUMB : CLOSE_THUMB, ms)
    servo(2, i ? OPEN_FINGER : CLOSE_FINGER, ms)
    servo(3, m ? OPEN_FINGER : CLOSE_FINGER, ms)
    servo(4, r ? OPEN_FINGER : CLOSE_FINGER, ms)
    servo(5, p ? OPEN_FINGER : CLOSE_FINGER, ms)
}

// 사람 수신호를 그대로 따라 함 (손 4도 같은 자세)
function poseForMode(m: number) {
    if (m == 1) fingers(false, false, true, true, true, 400)        // OK 사인 (엄지·검지 접고 3·4·5 폄)
    else if (m == 3) fingers(true, true, true, true, true, 400)     // 손바닥 활짝 (점검 잠금)
    else fingers(false, false, false, false, false, 400)            // 주먹 (2 일시 정지)
    // 손목은 모든 모드에서 가운데. 점검 잠금에서 손목을 돌리면 카메라에 비치는 배경이 바뀌어
    // 수신호 인식이 흔들렸다 (2026-11-29). 손 4는 그대로 손목을 돌려 표시한다.
    servo(6, WRIST_CENTER, 500)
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
    if (count != 0) setColor(255, 160, 0, StartbitRGBColors.Yellow)  // 재가동 예고
    else if (mode == 1) setColor(0, 255, 0, StartbitRGBColors.Green)
    else setColor(255, 0, 0, StartbitRGBColors.Red)                  // 2, 3(깜빡임은 아래 루프)
}

function beep(freq: number, ms: number) {
    control.inBackground(function () {
        music.playTone(freq, ms)
    })
}

// ---------------- 분석 기록 ----------------
// ev: boot 시작, f 카메라 읽은 값이 바뀜, mode 모드 바뀜(why = 원인), dng 접근 단계 바뀜,
//     rej 거절·취소(why = 이유), up 2초 유지 시작, count 예고 시작, auth 관리자 얼굴 확인 받음, src 입력 전환
function logRow(ev: string, raw: number, id: number, conf: number, n: number, why: string) {
    if (!logOk) return
    datalogger.logData([
        datalogger.createCV("test", "H3"),
        datalogger.createCV("src", src == 0 ? "F" : "N"),
        datalogger.createCV("ev", ev),
        datalogger.createCV("raw", raw),
        datalogger.createCV("id", id),
        datalogger.createCV("conf", Math.round(conf * 100)),
        datalogger.createCV("n", n),
        datalogger.createCV("mm", lastMm),
        datalogger.createCV("mode", mode),
        datalogger.createCV("dng", danger),
        datalogger.createCV("why", why)
    ])
}

function logEv(ev: string, why: string) {
    logRow(ev, -1, -1, 0, 0, why)
}

// ---------------- 모드 바꾸기 + 전송 ----------------
function broadcast() {
    radio.sendValue("mode", mode)
    radio.sendValue("dng", danger)
}

// 모드를 바꾸면 진행 중인 올라가기(유지 확인·예고)는 끝낸다
// why = 바꾼 원인 (기록용): cam2·cam3 수신호, card2·card3 숫자 카드,
//       up1 2초 유지+예고 끝, sonar 초음파 정지 거리, btnA, btnAB 잠금 해제(비상용), face 얼굴+OK 잠금 해제
function setMode(m: number, why: string) {
    hold = 0
    count = 0
    if (m == mode) { updateLed(); basic.showNumber(mode); return }
    mode = m
    updateLed()
    broadcast()                  // 전송을 먼저 (화면·기록보다)
    basic.showNumber(mode)
    logEv("mode", why)
}

// 관리자 얼굴 확인이 아직 유효한지
function authed(): boolean {
    return authUntil != 0 && control.millis() < authUntil
}

// why: lock 잠금 중, noauth 얼굴 확인 없이 잠금 해제 시도, near 정지 거리에 사람,
//      pctNN 2초 유지 비율 부족(NN%), cancel 예고 취소
function reject(why: string) {
    logEv("rej", why)
    beep(220, 300)
    basic.showIcon(IconNames.No)
    basic.pause(300)
    basic.showNumber(mode)
}

// 2초 유지·재가동 예고를 그만둠 (모드는 그대로)
function cancelUp() {
    if (hold == 0 && count == 0) return
    hold = 0
    count = 0
    updateLed()
    reject("cancel")
}

// ---------------- 입력 바꾸기 (수신호 ↔ 숫자 카드) ----------------
function setSrc(s: number) {
    src = s
    wondercam.ChangeFunc(src == 0 ? wondercam.Functions.FeatureLearning : wondercam.Functions.NumberRecognition)
    cand = 0; candN = 0; last = 0
    hold = 0; count = 0
}

// 수신호 학습 ID = 모드 번호. 1~3만 쓰고 4 빈 배경·5·6 사람만(그 밖도)은 0(없음)
const SIGN_MAX = 3

// 한 프레임 읽기 → 번호 1~4 (0 = 없음)
function readOnce(): number {
    wondercam.UpdateResult()
    let id = 0
    let conf = 0
    if (src == 0) {
        id = wondercam.FlMaxConfidenceID()
        conf = wondercam.FlMaxConfidence()
        rawId = id
        if (id < 1 || id > SIGN_MAX) id = 0
    } else {
        id = wondercam.NumberWithMaxConfidence()
        conf = wondercam.MaxConfidenceOfNumber()
        rawId = id
        if (id < 1 || id > 3) id = 0               // 카드 1~3 모드 (카드 4 도움 요청은 2026-12-03 없앰)
    }
    rawConf = conf
    return conf >= CONF ? id : 0
}

// ---------------- 확정된 번호 처리 ----------------
function onCommand(c: number) {
    if (mode == 3) {
        // 점검 잠금: OK(1)만 받는다. 관리자 얼굴 확인(auth)이 유효할 때만 2초 유지 확인 시작 → 일시 정지(2)
        if (c != 1) {
            if (hold != 0) cancelUp()
            else reject("lock")
            return
        }
        if (hold != 0) return
        if (!authed()) { reject("noauth"); return }
        if (danger != 0) { reject("near"); return }
        hold = c; holdStart = candStart; holdHit = NEED; holdTotal = NEED; holdCol = 0
        basic.clearScreen()
        logEv("up", "unlock")
        return
    }
    if (c == 2 && mode == 2) {                 // 이미 일시 정지: 진행 중인 올라가기만 취소 (X 표시·기록)
        cancelUp()
        return
    }
    if (c == 2 || c == 3) {                    // 일시 정지·점검 잠금: 즉시
        setMode(c, (src == 0 ? "cam" : "card") + c)
        beep(c == 2 ? 523 : 330, 600)
        return
    }
    // c == 1 (자동으로 출발)
    if (c == mode || c == count || c == hold) return
    if (danger != 0) { reject("near"); return }  // 사람이 가까이 있으면 출발 금지
    // 올라가기 = 2초 유지 확인 시작. 이미 연속으로 본 NEED 프레임도 셈
    hold = c; holdStart = candStart; holdHit = NEED; holdTotal = NEED; holdCol = 0
    count = 0
    basic.clearScreen()
    logEv("up", "to" + c)
}

// ---------------- 인식 루프 ----------------
basic.forever(function () {
    let id = readOnce()
    let now = control.millis()
    // 기록: 카메라가 읽은 값이 바뀔 때만 (n = 바로 전 값이 이어진 프레임 수)
    if (rawId != prevRaw || id != prevId) {
        logRow("f", rawId, id, rawConf, runN, "")
        prevRaw = rawId
        prevId = id
        runN = 1
    } else {
        runN++
    }
    if (id == cand) candN++
    else { cand = id; candN = 1; candStart = now }

    // ① 2초 유지 확인 (LED 막대가 0.4초마다 한 칸씩 참)
    if (hold != 0) {
        holdTotal++
        if (id == hold) holdHit++
        let el = now - holdStart
        let col = Math.min(5, Math.idiv(el * 5, HOLD_MS))
        while (holdCol < col) {
            for (let y = 0; y < 5; y++) led.plot(holdCol, y)
            holdCol++
            beep(880, 40)
        }
        if (el >= HOLD_MS) {
            let pct = Math.idiv(holdHit * 100, holdTotal)
            let h = hold
            hold = 0
            if (mode == 3) {
                // 점검 잠금 해제: 얼굴 확인이 아직 유효하고 정지 거리에 사람이 없을 때만 → 일시 정지(2)
                if (pct >= HOLD_PCT && danger == 0 && authed()) {
                    authUntil = 0                           // 한 번 쓰면 끝 (다시 잠그면 얼굴부터 다시)
                    setMode(2, "face")
                    beep(523, 150)
                    beep(784, 150)
                } else {
                    reject(danger != 0 ? "near" : (authed() ? "pct" + pct : "noauth"))
                    last = 0; cand = 0; candN = 0
                }
            } else if (pct >= HOLD_PCT && danger == 0) {
                count = h; countStart = now; countN = 0     // ③ 재가동 예고 시작
                updateLed()
                logEv("count", "pct" + pct)
            } else {
                reject(danger != 0 ? "near" : "pct" + pct)  // 80% 못 넘음 또는 사람 접근
                last = 0; cand = 0; candN = 0               // 계속 보이고 있으면 처음부터 다시 셈
            }
        }
    }

    // ③ 재가동 예고: 1초마다 3·2·1, 끝나면 모드 변경. 사람이 오면 취소
    if (count != 0) {
        let n = Math.idiv(COUNT_MS, 1000) - Math.idiv(now - countStart, 1000)
        if (danger != 0) {
            cancelUp()
        } else if (n <= 0) {
            let m = count
            setMode(m, "up" + m)
            beep(880, 120)
        } else if (n != countN) {
            countN = n
            basic.showNumber(n)
            beep(988, 80)
        }
    }

    // 확정: 같은 번호가 NEED(잠금은 LOCK_NEED)프레임 연속
    // 이미 일시 정지(2)인데 올라가기·예고 중이면 주먹도 약 1초 봐야 취소한다.
    // 출발 수신호가 잠깐 주먹으로 읽혀 출발이 계속 취소되던 문제 (2026-11-29). 달리는 중(1)의 주먹은 그대로 0.5초
    let need = NEED
    if (cand == 3 || (cand == 2 && mode == 2 && (hold != 0 || count != 0))) need = LOCK_NEED
    if (candN == need) {
        if (cand == 0) last = 0                   // 치웠음 → 같은 번호를 다시 보이면 다시 반응
        else if (cand != last) { last = cand; onCommand(cand) }
    }
    basic.pause(PERIOD)
})

// ---------------- 정지 거리 감지 루프 ----------------
basic.forever(function () {
    if (!SONAR_ON) { basic.pause(200); return }   // 탁상 시험: 감지 끔 (danger는 0 그대로)
    let d = RGBSonar.GETDISTANCE()      // mm, 0 = 측정 실패(무시)
    // 측정 실패(0)는 "멀어짐"이 아니다. 직전 위험 단계를 그대로 둔다.
    // 예전에는 0 한 번에 위험이 0으로 풀렸다 (2026-11-29 분석 기록: 손이 5~10cm일 때 2→0→2 깜빡임)
    if (d == 0) { basic.pause(60); return }
    lastMm = d
    let newDanger = d < STOP_MM ? 2 : 0
    if (newDanger == 2) {
        hold = 0
        count = 0
        if (mode != 3 && mode != 2) {
            setMode(2, "sonar")         // 정지: 사람이 물러나도 스스로 다시 돌지 않음
            beep(1200, 600)
        }
    }
    if (newDanger != danger) {
        danger = newDanger
        broadcast()
        logEv("dng", "mm" + d)
    }
    basic.pause(60)
})

// ---------------- 손 동작 루프 (서보는 이 루프만 움직임) ----------------
basic.forever(function () {
    if (count != 0 && countN > 0) {
        // 재가동 예고: 손가락 3→2→1개
        let key = 300 + countN
        if (posedKey != key) {
            fingers(false, true, countN >= 2, countN >= 3, false, 200)
            servo(6, WRIST_CENTER, 300)
            posedKey = key
        }
        basic.pause(100)
    } else {
        if (posedKey != mode) {
            poseForMode(mode)
            posedKey = mode
        }
        basic.pause(100)
    }
})

// ---------------- 살아 있음 신호 + 잠금 깜빡임 ----------------
basic.forever(function () {
    broadcast()
    if (mode == 3) {
        blinkOn = !blinkOn
        if (blinkOn) setColor(255, 0, 0, StartbitRGBColors.Red)
        else ledOff()
    }
    basic.pause(300)
})

// ---------------- 버튼·터치 ----------------
// A: 즉시 일시 정지 (수신호 없이 급히 멈출 때). 올라가기·예고 중이면 취소
input.onButtonPressed(Button.A, function () {
    if (mode != 3) {
        setMode(2, "btnA")
        beep(660, 200)
    }
})
// A+B: 비상용 점검 잠금 해제 → 일시 정지(2). 출발은 다시 수신호 1(OK)로
//      평소에는 손 4 관리자 얼굴 확인 + OK 2초로 푼다 (얼굴 인식이 안 될 때만 쓴다)
input.onButtonPressed(Button.AB, function () {
    if (mode == 3) {
        setMode(2, "btnAB")
        beep(523, 150)
        beep(784, 150)
    }
})
// 라디오: 손 4가 관리자 얼굴을 확인함 → AUTH_MS 동안 점검 잠금 해제(OK 2초)를 받는다
radio.onReceivedValue(function (name: string, value: number) {
    if (name == "auth" && value == 1 && mode == 3) {
        let first = !authed()
        authUntil = control.millis() + AUTH_MS
        if (first) {
            // OK를 얼굴 확인 전부터 들고 있었으면 그때 이미 noauth로 거절되고 last = 1로 남아
            // 계속 들고 있어도 다시 셈하지 않았다 (2026-12-05 실물: ✓ 뒤 OK가 안 먹힘). 확인을 받는 순간 처음부터 다시 센다
            cand = 0; candN = 0; last = 0
            logEv("auth", "face")
            beep(1047, 120)
            basic.showIcon(IconNames.Yes)
        }
    }
})
// 로고 길게 누르기: 입력 바꾸기 (수신호 F ↔ 숫자 카드 N). 바꾸면 진행 중인 올라가기는 취소
input.onLogoEvent(TouchButtonEvent.LongPressed, function () {
    setSrc(1 - src)
    logEv("src", src == 0 ? "F" : "N")
    basic.showString(src == 0 ? "F" : "N")
    updateLed()
    basic.showNumber(mode)
})
