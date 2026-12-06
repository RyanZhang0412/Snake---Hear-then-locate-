@echo off
rem Windows launcher: start app.py (sphere preview + game server); extra arguments are passed through.
cd /d "%~dp0..\.."
if exist "%USERPROFILE%\miniconda3\python.exe" (
    "%USERPROFILE%\miniconda3\python.exe" app.py %*
) else (
    python app.py %*
)
if errorlevel 1 pause
