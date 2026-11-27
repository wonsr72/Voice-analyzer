@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
echo ============================================================
echo  Voice Pronunciation Analyzer - 환경 자동 설정 (Windows)
echo ============================================================
call :findpy
if not defined PYCMD (
  echo [안내] 사용 가능한 Python 3.10~3.13 64비트 버전을 찾지 못했습니다.
  where winget >nul 2>nul
  if errorlevel 1 (
    echo  https://www.python.org/downloads/ 에서 Python 3.11 64비트 버전을 설치하세요.
    echo  설치 화면에서 "Add python.exe to PATH" 를 반드시 체크한 뒤 이 파일을 다시 실행하세요.
    pause
    exit /b 1
  )
  set /p ANS="winget 으로 Python 3.11 을 지금 설치할까요? [Y/N] "
  if /i not "%ANS%"=="Y" ( pause & exit /b 1 )
  winget install -e --id Python.Python.3.11 --accept-source-agreements --accept-package-agreements
  echo.
  echo Python 설치가 끝났습니다. 환경변수 갱신을 위해 이 창을 닫고 setup_windows.bat 를 다시 실행하세요.
  pause
  exit /b 0
)
echo 사용할 Python: %PYCMD%
%PYCMD% setup_env.py %*
set RC=%ERRORLEVEL%
echo.
if "%RC%"=="0" (echo 설정이 완료되었습니다.) else (echo 설정 중 문제가 있었습니다. 위 메시지를 확인하세요. 코드: %RC%)
if not "%~1"=="--auto" pause
exit /b %RC%


:findpy
set "PYCMD="
for %%V in (3.12 3.11 3.10 3.13) do (
  if not defined PYCMD (
    py -%%V -c "import sys;sys.exit(0 if sys.maxsize>2**32 else 1)" >nul 2>nul && set "PYCMD=py -%%V"
  )
)
if not defined PYCMD (
  python -c "import sys;sys.exit(0 if (3,10)<=sys.version_info[:2]<=(3,13) and sys.maxsize>2**32 else 1)" >nul 2>nul && set "PYCMD=python"
)
exit /b 0
