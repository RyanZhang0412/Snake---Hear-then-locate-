@echo off
cd /d "%~dp0"
if "%~1"=="" (
  echo Drag a PCM WAV recording onto this file, or run it with a recording path.
  pause
  exit /b 1
)
python app.py --multiplayer --audio-file "%~f1" --replay-azimuth 90
pause
