// =====================================================================
//  [진단용] AIHand에 꽂으면 계속 삐 소리가 나는 원인 가려내기
//  - 손 프로그램이 아니다. 원인을 확인한 뒤 원래 손 프로그램을 다시 올릴 것.
//  - 의심: StartbitV2 확장의 startbit_Init()이 만드는 반복 루프가
//    배터리 전압이 6.8V보다 낮으면 2초마다 988Hz 소리를 낸다 (저전압 경고).
//    손 1~4 프로그램은 모두 시작할 때 startbit_Init()을 부른다.
//  필요한 확장: https://github.com/Hiwonder/StartbitV2
//  사용법: MakeCode 새 프로젝트 → 확장 추가 → JavaScript 탭에 전체 붙여넣기
//
//  시험 순서 (AIHand에 꽂고 전원 켬)
//   1단계 (화면 "1"): 확장보드 초기화를 아직 안 한 상태. 약 10초 들어 본다.
//        - 여기서 이미 울리면 → 확장 저전압 경고가 아님. 결과를 알려 줄 것
//   2단계 (A 버튼 → 화면 "2"): startbit_Init()만 부른다. 서보는 안 움직인다. 약 10초 들어 본다.
//        - 2초 간격으로 "삐-" 울리기 시작하면 → 배터리 저전압 경고 (배터리 충전·교체)
//   3단계 (B 버튼 → 화면 "M"): micro:bit 스피커와 P0 소리 출력을 끈다.
//        - 소리가 멈추면 → micro:bit의 music 소리가 맞음 (2단계 결과 확인용)
// =====================================================================

let step = 1

// P0은 확장보드 부저와 이어질 수 있어서 낮게 고정해 둔다
pins.digitalWritePin(DigitalPin.P0, 0)
basic.showNumber(1)

// 2단계: 확장보드 초기화 (저전압 감시 루프가 여기서 시작됨)
input.onButtonPressed(Button.A, function () {
    if (step != 1) return
    step = 2
    StartbitV2.startbit_Init()
    basic.showNumber(2)
})

// 3단계: 소리 출력 끄기
input.onButtonPressed(Button.B, function () {
    music.setBuiltInSpeakerEnabled(false)
    pins.setAudioPinEnabled(false)
    step = 3
    basic.showString("M")
})
