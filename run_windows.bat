@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\pythonw.exe" (
  echo 처음 실행입니다. 필요한 환경을 자동으로 준비합니다...
  call setup_windows.bat --auto --skip-test
  if errorlevel 1 ( echo 환경 설정에 실패했습니다. & pause & exit /b 1 )
)
rem 콘솔 창 없이 실행합니다. 종료는 화면의 [프로그램 종료] 버튼 또는 stop_windows.bat 입니다.
start "" ".venv\Scripts\pythonw.exe" app_launcher.py --hidden %*
exit /b 0
