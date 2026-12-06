@echo off
rem Windows launcher: multiplayer game with simulated players (no microphone needed).
cd /d "%~dp0..\.."
python app.py --multiplayer %*
