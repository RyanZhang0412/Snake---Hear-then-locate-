@echo off
rem Windows launcher: multiplayer game with the live dual XVF3800 array.
cd /d "%~dp0..\.."
python app.py --multiplayer --live %*
