@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
echo 프로그램을 종료합니다...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*app_launcher.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
echo 종료했습니다. (실행 중이 아니었다면 아무 일도 일어나지 않습니다.)
timeout /t 2 >nul
