@echo off
chcp 65001 >nul
net session >nul 2>nul
if errorlevel 1 (
  echo 관리자 권한이 필요합니다. 이 파일을 마우스 오른쪽 클릭 - "관리자 권한으로 실행" 하세요.
  pause
  exit /b 1
)
set PORT=8443
netsh advfirewall firewall delete rule name="VoicePronunciationAnalyzer" >nul 2>nul
netsh advfirewall firewall add rule name="VoicePronunciationAnalyzer" dir=in action=allow protocol=TCP localport=%PORT% profile=private
echo.
echo 개인(홈/회사) 네트워크에서 TCP %PORT% 포트 접속을 허용했습니다. (공용 네트워크는 허용하지 않음)
echo 되돌리려면:  netsh advfirewall firewall delete rule name="VoicePronunciationAnalyzer"
pause
