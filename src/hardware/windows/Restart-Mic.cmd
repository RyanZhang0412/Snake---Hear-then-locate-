@echo off
rem One-click microphone restart for the Jetson box: resets the ESP32 and both XVF3800 boards and restarts the
rem same pipeline (settings kept). Uses the Jetson's HTTP API, no SSH needed. Optional argument: the Jetson's IP.
rem (waits with ping instead of timeout, which fails without a console)
setlocal
set "JETSON=%~1"
if "%JETSON%"=="" set "JETSON=192.168.137.234"
echo Restarting the microphones on %JETSON% ...
curl.exe -s -m 5 -X POST -H "X-Array-UI: local" "http://%JETSON%:8000/api/restart_mic"
if errorlevel 1 (
  echo.
  echo Cannot reach http://%JETSON%:8000 . Is the Jetson connected and the laptop on 192.168.137.x?
  pause
  exit /b 1
)
echo.
for /l %%i in (1,1,25) do (
  ping -n 2 127.0.0.1 >nul
  curl.exe -s -m 3 "http://%JETSON%:8000/api/state" > "%TEMP%\jetson_state.json"
  findstr /c:"\"boards\": [true, true]" "%TEMP%\jetson_state.json" >nul && (
    echo Both boards are back. Done.
    ping -n 3 127.0.0.1 >nul
    exit /b 0
  )
  echo   waiting for both boards... %%i s
)
echo Boards not back after 25 s: check the ESP32 USB cable and power, then run this again.
pause
exit /b 1
