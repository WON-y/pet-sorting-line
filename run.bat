@echo off
rem 페트병 선별 라인 실행: 최신화 - 패키지 설치 - .env 준비 - 앱 + 대시보드
rem 더블클릭으로 실행. 옵션을 붙이려면 명령창에서: run.bat --mock / run.bat --phone
rem ※ 이 파일은 CP949(ANSI)로 저장한다. UTF-8로 저장하면 명령창에서 한글이 깨진다.
cd /d "%~dp0"

echo [1/4] 저장소 최신화 (git pull)
git pull
if errorlevel 1 echo   - git pull 실패: 인터넷 연결이나 고친 파일을 확인하세요. 지금 코드로 계속합니다.

echo [2/4] 패키지 확인 (requirements-hw.txt)
py -m pip install -q -r requirements-hw.txt
if errorlevel 1 (
  echo   - 패키지 설치 실패. 위 오류를 확인하세요.
  pause
  exit /b 1
)

echo [3/4] .env 확인
if not exist .env (
  copy .env.example .env >nul
  echo   - .env를 새로 만들었습니다. 우노를 쓰려면 ARDUINO_PORT를 적으세요.
)

rem 우노 펌웨어(ARDUINO_FIRMWARE)가 비어 있으면 한 번 묻고 .env 끝에 적는다 (2026-12-05)
findstr /r /b /c:"ARDUINO_FIRMWARE=[a-z]" .env >nul
if not errorlevel 1 goto fw_done
echo.
echo   우노에 어떤 벨트 펌웨어를 올렸나요? (.env에 적어 두고 다음부터는 묻지 않습니다)
echo     1 = 간단 펌웨어 (code/arduino/conveyor_ir_one, r/s, 시험·시연용)
echo     2 = 팀 펌웨어 (safety/belt_controller)
choice /c 12 /n /m "  번호를 누르세요 [1/2]: "
if errorlevel 2 goto fw_team
>>.env echo(
>>.env echo ARDUINO_FIRMWARE=conveyor_ir
echo   - .env에 ARDUINO_FIRMWARE=conveyor_ir 를 적었습니다.
goto fw_done
:fw_team
>>.env echo(
>>.env echo ARDUINO_FIRMWARE=belt_controller
echo   - .env에 ARDUINO_FIRMWARE=belt_controller 를 적었습니다.
:fw_done
echo   - 바꾸려면 .env의 ARDUINO_FIRMWARE 줄을 고치세요 (conveyor_ir 또는 belt_controller).

echo [4/4] 실행 - 대시보드 https://localhost:8000 (끄려면 Ctrl+C)
start "" /b cmd /c "ping -n 9 127.0.0.1 >nul & start https://localhost:8000"
py -m app %*

echo.
echo 프로그램이 끝났습니다. 오류가 있으면 위 내용을 확인하세요.
pause
