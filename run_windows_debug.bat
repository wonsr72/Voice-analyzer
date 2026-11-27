@echo off
rem 문제 확인용: 콘솔 창을 보이게 실행합니다. 평소에는 run_windows.bat 또는 VoiceAnalyzer.vbs 를 쓰세요.
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" (
  echo 처음 실행입니다. 필요한 환경을 자동으로 준비합니다...
  call setup_windows.bat --auto --skip-test
  if errorlevel 1 ( echo 환경 설정에 실패했습니다. & pause & exit /b 1 )
)
".venv\Scripts\python.exe" app_launcher.py %*
if errorlevel 1 pause
