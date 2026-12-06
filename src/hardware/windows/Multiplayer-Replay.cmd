@echo off
rem Windows launcher: replay a recorded WAV through the multiplayer pipeline (drag a WAV onto this file).
cd /d "%~dp0..\.."
if "%~1"=="" (
  echo Drag a PCM WAV recording onto this file, or run it with a recording path.
  pause
  exit /b 1
)
python app.py --multiplayer --audio-file "%~f1" --replay-azimuth 90
pause
