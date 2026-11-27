@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" call setup_windows.bat --auto --skip-test
if not exist ".venv\Scripts\python.exe" ( echo 기본 환경 설정에 실패했습니다. & pause & exit /b 1 )
echo 음성지문 기능(SpeechBrain + PyTorch)은 용량이 큽니다(수 GB). 잠시 걸립니다...
".venv\Scripts\python.exe" -m pip install -r requirements-speaker.txt
if errorlevel 1 ( echo 음성지문 기능 설치에 실패했습니다. 위 로그를 확인하세요. & pause & exit /b 1 )
echo.
echo 음성지문 기능 설치가 완료되었습니다. 다음 실행부터 run_windows.bat 으로 시작하세요.
echo (음성지문 없이도 "연습 프로필"로 교정 이력은 기록할 수 있습니다.)
pause
