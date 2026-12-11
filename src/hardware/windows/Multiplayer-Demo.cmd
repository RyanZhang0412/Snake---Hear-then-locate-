@echo off
rem Windows launcher: multiplayer demo with manual inputs (no microphone needed).
cd /d "%~dp0..\.."
python app.py --multiplayer %*
