@echo off
cd /d "%~dp0"
if not exist config.json (
  copy config.example.json config.json >nul
  echo Created config.json - open it, fill in your Telegram bot token, then run start.bat again.
  notepad config.json
  exit /b
)
python -X utf8 bridge.py
pause
