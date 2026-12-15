@echo off
chcp 65001 >nul
cd /d "%~dp0"
REM Optional: start local Qwen3-TTS server on port 8789 if you have it installed
REM start /min "Qwen3-TTS" "path\to\python.exe" "path\to\tts_server.py" --model-dir "path\to\Qwen3-TTS-12Hz-1.7B-VoiceDesign" --port 8789 --output-dir "%~dp0app\audio_cache" --idle-timeout 1800
timeout /t 1 /nobreak >nul
start "" http://127.0.0.1:8788/admin
".venv\Scripts\python.exe" "app\server.py"
pause
