// =====================================================================
//  (시험용) 손 3 초음파 정지 거리 시험 - 센서 배치·배선·정지 거리 정하기
//  - 초음파(RGBSonar, I2C 0x77)만 읽는다. 무선을 쓰지 않으므로 라인에 영향이 없다.
//    대신 정지도 걸지 않는다. 실제 라인에서는 반드시 hand3_signal.ts로 되돌린다.
//  - 판단 규칙은 hand3_signal.ts의 정지 거리 감지 루프와 같다:
//    0(측정 실패)은 무시하고 직전 상태 유지, 정지 거리보다 가까우면 "정지".
//  - StartbitV2 초기화(startbit_Init)를 하지 않아 USB 시리얼이 살아 있다.
//    MakeCode에서 WebUSB로 연결 → "콘솔 보기(장치)"에 거리 그래프(mm)와 2초마다 통계가 나온다.
//    (서보는 쓰지 않는다. 손가락이 힘없이 있어도 정상)
//  필요한 확장: https://github.com/Hiwonder/RGBSonar (또는 StartbitV2를 넣으면 같이 들어옴)
//  사용법: MakeCode 새 프로젝트 → 확장 추가 → JavaScript 탭에 전체 붙여넣기 → 손 3 micro:bit에 올림
// =====================================================================

// ---------------- 설정 ----------------
// 정지 거리 후보 (mm). B 버튼으로 바꾼다. 라인 값은 settings.yaml: safety.stop_distance_cm (지금 20cm)
const STOP_CHOICES = [100, 150, 200, 250, 300]
let stopIdx = 2                  // 처음 200mm (라인과 같은 값)
const PERIOD = 60                // 읽기 간격 ms (hand3_signal.ts와 같음)
const SHOW_MAX_MM = 600          // 화면 막대: 이 거리 이상이면 0줄, 가까울수록 줄이 늘어남
const FLICKER_MS = 500           // 정지가 풀렸다가 이 시간 안에 다시 걸리면 "깜빡임"으로 셈
const NO_SENSOR_MS = 1000        // 이 시간 동안 계속 0이면 센서 없음(배선 확인)으로 봄
const STAT_MS = 2000             // 통계 출력 간격

// ---------------- 상태 ----------------
let lastMm = 0                   // 마지막 정상 측정값
let stop = false                 // 지금 정지 거리 안인가
let lastOkMs = control.millis()  // 마지막으로 0이 아닌 값을 읽은 시각
let lastExitMs = -100000         // 정지가 마지막으로 풀린 시각
let sonarColor = -1              // 센서 LED 색 (0 초록, 1 빨강, 2 꺼짐) - 바뀔 때만 보냄
let busyShow = false             // 버튼으로 숫자 보여 주는 중 (화면 그리기 멈춤)
// 통계 (A+B로 0으로)
let reads = 0
let fails = 0
let minMm = 99999
let maxMm = 0
let enters = 0                   // 정지 거리에 들어간 횟수
let flickers = 0                 // 풀렸다가 FLICKER_MS 안에 다시 걸린 횟수 (값이 흔들림)
let lastStatMs = control.millis()

basic.showString("S")
serial.writeLine("sonar test start, stop=" + STOP_CHOICES[stopIdx] + "mm")

// ---------------- 함수 ----------------
function setSonarColor(c: number) {
    if (c == sonarColor) return
    sonarColor = c
    if (c == 0) RGBSonar.SETRGB(RGBSonar.RGBMode.rgb, RGBSonar.RGBNum.all, 0, 80, 0)
    else if (c == 1) RGBSonar.SETRGB(RGBSonar.RGBMode.rgb, RGBSonar.RGBNum.all, 255, 0, 0)
    else RGBSonar.SETRGB(RGBSonar.RGBMode.rgb, RGBSonar.RGBNum.all, 0, 0, 0)
}

function beep(freq: number, ms: number) {
    control.inBackground(function () {
        music.playTone(freq, ms)
    })
}

// 가까울수록 아래에서부터 줄이 찬다 (0~5줄)
function drawLevel(mm: number) {
    let n = 0
    if (mm > 0 && mm < SHOW_MAX_MM) n = 5 - Math.idiv(mm * 5, SHOW_MAX_MM)
    for (let y = 0; y < 5; y++) {
        let on = (4 - y) < n
        for (let x = 0; x < 5; x++) {
            if (on) led.plot(x, y)
            else led.unplot(x, y)
        }
    }
}

function resetStats() {
    reads = 0; fails = 0; minMm = 99999; maxMm = 0; enters = 0; flickers = 0
}

function showCm(mm: number) {
    busyShow = true
    basic.showNumber(Math.idiv(mm, 10))
    busyShow = false
}

// ---------------- 읽기 루프 ----------------
basic.forever(function () {
    let d = RGBSonar.GETDISTANCE()      // mm, 0 = 측정 실패
    let now = control.millis()
    reads++
    if (d == 0) {
        fails++
        // 계속 0이면 센서가 안 붙은 것 (점퍼선 접촉·선 순서 확인)
        if (now - lastOkMs >= NO_SENSOR_MS && !busyShow) {
            basic.showString("?")
            setSonarColor(2)
        }
    } else {
        lastOkMs = now
        lastMm = d
        if (d < minMm) minMm = d
        if (d > maxMm) maxMm = d
        serial.writeValue("mm", d)      // MakeCode 콘솔에 그래프로 보임
        let newStop = d < STOP_CHOICES[stopIdx]
        if (newStop && !stop) {
            enters++
            if (now - lastExitMs < FLICKER_MS) flickers++
            beep(1200, 150)
            serial.writeLine("STOP in  mm=" + d)
        } else if (!newStop && stop) {
            lastExitMs = now
            serial.writeLine("STOP out mm=" + d)
        }
        stop = newStop
        setSonarColor(stop ? 1 : 0)
        if (!busyShow) {
            if (stop) basic.showIcon(IconNames.No, 0)
            else drawLevel(d)
        }
    }
    if (now - lastStatMs >= STAT_MS) {
        lastStatMs = now
        let failPct = reads > 0 ? Math.idiv(fails * 100, reads) : 0
        serial.writeLine("stat stop=" + STOP_CHOICES[stopIdx] + "mm last=" + lastMm
            + " min=" + (minMm == 99999 ? 0 : minMm) + " max=" + maxMm
            + " fail=" + failPct + "% enter=" + enters + " flicker=" + flickers)
    }
    basic.pause(PERIOD)
})

// ---------------- 버튼 ----------------
// A: 지금 거리(cm) 보기
input.onButtonPressed(Button.A, function () {
    showCm(lastMm)
})
// B: 정지 거리 바꾸기 (10 → 15 → 20 → 25 → 30cm → 10 …)
input.onButtonPressed(Button.B, function () {
    stopIdx = (stopIdx + 1) % STOP_CHOICES.length
    serial.writeLine("stop distance -> " + STOP_CHOICES[stopIdx] + "mm")
    showCm(STOP_CHOICES[stopIdx])
})
// A+B: 통계 보기 (정지 들어간 횟수 E, 깜빡임 F) 후 0으로
input.onButtonPressed(Button.AB, function () {
    busyShow = true
    basic.showString("E" + enters + "F" + flickers)
    busyShow = false
    serial.writeLine("reset stats")
    resetStats()
})
