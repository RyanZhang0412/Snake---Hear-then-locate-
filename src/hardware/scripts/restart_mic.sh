#!/usr/bin/env bash
# One-command microphone restart on the Jetson: stops the capture, resets the ESP32 (RTS pulse), re-initialises
# both XVF3800 boards (DIAG / CONTROL / START) and starts the same pipeline again. Settings are kept.
#   bash scripts/restart_mic.sh            # on the Jetson
#   ssh jetson@192.168.137.234 'bash -s' < scripts/restart_mic.sh    # from the laptop
HOST=${1:-127.0.0.1}
curl -s -X POST -H "X-Array-UI: local" "http://$HOST:8000/api/restart_mic"; echo
for i in $(seq 20); do
  sleep 1
  S=$(curl -s "http://$HOST:8000/api/state" | python3 -c 'import json,sys; s=json.load(sys.stdin); print(s.get("pipeline"), s.get("boards"), s.get("status"))')
  echo "$S"
  case "$S" in *"[True, True]"*) echo "both boards back"; exit 0;; esac
done
echo "boards not back after 20 s: check the ESP32 USB cable and power"; exit 1
