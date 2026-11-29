#!/usr/bin/env bash
# Uses an isolated Compose project and synthetic fixtures. Never mounts the user's library.
set -eu
cd "$(dirname "$0")"
dirt_root=$(mktemp -d)
dirt_project="dirt-smoke-$(basename "$dirt_root" | tr -cd 'a-z0-9')-$$"
export MUSIC_PATH="$dirt_root/music" CONFIG_PATH="$dirt_root/config"
export OUTPUT_PATH="$dirt_root/output" CACHE_PATH="$dirt_root/cache"
export BIND_IP=127.0.0.1 PORT="${SMOKE_PORT:-18787}"
export MUSIC_DIRS=/music PUID="$(id -u)" PGID="$(id -g)"
export DSS_IMAGE="${DSS_IMAGE:-dirt-disc-studio:0.1.0}" APP_PORT=8787 CONFIG_DIR=/config OUTPUT_DIR=/output CACHE_DIR=/cache ALLOWED_HOSTS=
compose() { docker compose --env-file /dev/null -p "$dirt_project" "$@"; }
cleanup() {
  compose down --timeout 5 || true
  rm -rf -- "$dirt_root"
}
trap cleanup EXIT
mkdir "$MUSIC_PATH" "$CONFIG_PATH" "$OUTPUT_PATH" "$CACHE_PATH"
python3 - "$MUSIC_PATH" <<'PY'
from pathlib import Path
import sys
from demo import fixture

for index in range(1, 4):
    fixture(Path(sys.argv[1]) / f"tone-{index}.wav", 22050, index * 110, 130000)
PY
compose up --pull never --wait --wait-timeout 120
compose exec -T dirt-disc-studio sh -ec '
  for tool in sox ffmpeg ffprobe cdrdao xorriso; do command -v "$tool"; done
  test "$(id -u)" -ne 0
  if touch /music/.writable; then exit 1; fi
'
python3 browser_smoke.py --url "http://$BIND_IP:$PORT" "$@"
compose restart
python3 - "http://$BIND_IP:$PORT" <<'PY'
import json
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen

base = sys.argv[1]
for _ in range(60):
    try:
        urlopen(base + "/health", timeout=2).close()
        break
    except (URLError, OSError):
        time.sleep(1)
else:
    raise SystemExit("Container did not become healthy after restart.")
with urlopen(base + "/api/projects") as response:
    project = next(item for item in json.load(response) if item["title"] == "Browser cassette smoke")
with urlopen(base + "/api/projects/" + project["id"]) as response:
    assert json.load(response)["cassette_layout"] == "fill_a"
with urlopen(base + "/api/jobs") as response:
    jobs = {item["filename"]: item for item in json.load(response)}
assert jobs["Browser-cassette-smoke.zip"]["stage"] == "Export deleted"
assert "download" not in jobs["Browser-cassette-smoke.zip"]
with urlopen(base + jobs["Browser-smoke.zip"]["download"]) as response:
    assert response.read(4) == b"PK\x03\x04"
with urlopen(base + jobs["Browser-MP3-smoke.iso"]["download"]) as response:
    assert response.read(16 * 2048 + 6)[16 * 2048 + 1:] == b"CD001"
print("Project, downloadable exports, and deletion state survived the container restart.")
PY
