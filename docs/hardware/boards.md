# micro:bit 보드 목록

어느 보드가 어느 역할인지 적어 둔다. MakeCode "연결" 창에는 시리얼 번호(Unique ID)만 보이므로, 이 표의 **끝 8자리**로 고르면 된다.

- 확인 방법: 보드 하나만 꽂고 MICROBIT 드라이브의 `DETAILS.TXT`에서 `Unique ID`를 본다.
- COM 번호는 꽂는 USB 포트에 따라 바뀔 수 있으니 참고만 한다.
- 보드에도 역할과 끝 8자리를 적은 이름표를 붙여 둔다.

| 역할 | 올린 프로그램 | Unique ID | 끝 8자리 | 확인한 날 · COM |
| --- | --- | --- | --- | --- |
| 게이트웨이 | `code/microbit/gateway_bridge.ts` | `99063602000528204064e2c0dc214dbb000000006e052820` | `4064e2c0` | 2026-11-29 · COM12 |
| 손 1 | `code/microbit/hand12_sorter.ts` (`HAND_ID = 1`) | `99063602000528206d02d83022fd5be2000000006e052820` | `6d02d830` | 2026-11-29 · COM13 |
| 손 3 | `code/microbit/hand3_signal.ts` | `990636020005282070eef54dd6603d0e000000006e052820` | `70eef54d` | 2026-11-29 · COM11 |
| 손 2 | `code/microbit/hand12_sorter.ts` (`HAND_ID = 2`) | | | |
| 손 4 | `code/microbit/hand4_display.ts` | | | |
