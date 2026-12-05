@echo off
rem 페트병 선별 라인 실행: 최신화 - 패키지 설치 - .env 준비 - 앱 + 대시보드
rem 더블클릭으로 실행. 옵션을 붙이려면 명령창에서: run.bat --mock / run.bat --phone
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

echo [4/4] 실행 - 대시보드 https://localhost:8000 (끄려면 Ctrl+C)
start "" /b cmd /c "ping -n 9 127.0.0.1 >nul & start https://localhost:8000"
py -m app %*

echo.
echo 프로그램이 끝났습니다. 오류가 있으면 위 내용을 확인하세요.
pause
