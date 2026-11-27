@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" call setup_windows.bat --auto --skip-test
if not exist ".venv\Scripts\python.exe" goto nobase
echo AI 음소 분석 엔진(PyTorch + transformers)을 설치합니다. 용량이 커서 몇 분 걸립니다...
".venv\Scripts\python.exe" setup_env.py --with-ai --skip-test --auto
if errorlevel 1 goto fail
echo.
echo 설치가 끝났습니다. run_windows.bat 으로 실행한 뒤 화면에서 "AI 엔진" 을 체크하고 분석하세요.
echo 첫 분석 때 음향모델(약 1GB)을 인터넷에서 한 번 내려받습니다.
pause
exit /b 0
:nobase
echo 기본 환경 설정에 실패했습니다. setup_windows.bat 을 먼저 실행하고 오류 메시지를 확인하세요.
pause
exit /b 1
:fail
echo AI 엔진 설치에 실패했습니다. 위 로그를 확인하세요. 기본 기능은 AI 없이도 동작합니다.
pause
exit /b 1
