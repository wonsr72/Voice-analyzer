@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" (
  echo 처음 실행입니다. 필요한 환경을 자동으로 준비합니다...
  call setup_windows.bat --auto --skip-test
  if errorlevel 1 ( echo 환경 설정에 실패했습니다. & pause & exit /b 1 )
)
echo [문제 확인용] 창이 보이는 통합 실행입니다. (평소에는 VoiceAnalyzer.vbs 를 더블클릭하세요)
echo 이 PC 는 토큰 없이, 휴대폰은 QR/주소의 토큰으로 접속합니다.
echo 휴대폰이 접속되지 않으면 open_firewall_windows.bat 를 "관리자 권한으로 실행" 하세요.
".venv\Scripts\python.exe" app_launcher.py --mobile %*
if errorlevel 1 pause
