#!/usr/bin/env bash
# Serve the game and open it in the browser (WSL opens the Windows browser).
# Usage: ./run.sh            the game with its start menu (single / two players, camera / audio / keyboard)
#        ./run.sh [camera|keyboard|audio]   skip the menu: single player in that mode.   Ctrl+C to stop.
cd "$(dirname "$0")"
[ -f vendor/mediapipe/hand_landmarker.task ] || { echo "first run: downloading MediaPipe (~37 MB)"; ./tools/fetch_vendor.sh; }
PORT=8000
while ss -ltn 2>/dev/null | grep -q ":$PORT "; do PORT=$((PORT + 1)); done
MODE=${1:-}
URL="http://localhost:$PORT/game.html"
[ -n "$MODE" ] && URL="$URL?players=1&input=$MODE&start=1"
[ "$MODE" = audio ] && URL="$URL&audio=ws://localhost:8765"
echo "Acoustic Snake 3D -> $URL      (hand direction bench: http://localhost:$PORT/hand3d.html)"
echo "Ctrl+C to stop."
(sleep 1; cmd.exe /c start "" "${URL//&/^&}" >/dev/null 2>&1 || xdg-open "$URL" >/dev/null 2>&1 || open "$URL" 2>/dev/null) &
exec python3 -c '
import functools, http.server, pathlib, sys
front = pathlib.Path.cwd()
levels = (front.parent / "mapping" / "levels").resolve()
class Handler(http.server.SimpleHTTPRequestHandler):
    def translate_path(self, path):
        clean = path.split("?", 1)[0].split("#", 1)[0]
        if clean.startswith("/levels/"):
            return str(levels / clean[len("/levels/"):])
        return super().translate_path(path)
http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
' "$PORT"
