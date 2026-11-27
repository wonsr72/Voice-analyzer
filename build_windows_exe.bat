@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" call setup_windows.bat --auto --skip-test
if not exist ".venv\Scripts\python.exe" ( echo 기본 환경 설정에 실패했습니다. & pause & exit /b 1 )
call ".venv\Scripts\activate.bat"
pip install -r requirements-extras.txt
pyinstaller --noconfirm --clean --onedir --name VoicePronunciationAnalyzer --add-data "app;app" --collect-all faster_whisper --collect-all ctranslate2 --collect-all av --collect-all tokenizers --collect-all huggingface_hub --collect-all librosa --collect-all numba --collect-all llvmlite --collect-all imageio_ffmpeg --collect-all cryptography app_launcher.py
if errorlevel 1 ( echo EXE 패키징 실패. 위 로그를 확인하세요. & pause & exit /b 1 )
echo.
echo 배포 폴더: dist\VoicePronunciationAnalyzer\
echo VoicePronunciationAnalyzer.exe 를 실행하세요. (FFmpeg 는 imageio-ffmpeg 가 포함됩니다)
echo 휴대폰 접속은 VoicePronunciationAnalyzer.exe --mobile 로 실행하세요.
echo ※ WhisperX/Demucs/PyTorch 는 용량이 매우 커서 EXE 에 포함하지 않았습니다(필요 시 --collect-all 추가).
pause
