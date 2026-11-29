#!/usr/bin/env bash
set -euo pipefail
image=${1:?Supply a local production image}
tmp=$(mktemp -d)
container=$(docker create "$image")
trap 'docker rm -v "$container" >/dev/null; rm -rf "$tmp"' EXIT
docker image inspect --format '{{.Config.User}}' "$image" | grep -Fx '1000:1000'
docker export "$container" > "$tmp/rootfs.tar"
tar -tf "$tmp/rootfs.tar" > "$tmp/paths"
if grep -E '^(app/.*(\.sqlite|\.iso$|\.zip$|\.wav$|\.mp3$|\.env|\.git|test_|deploy)|root/\.ssh/|root/\.docker/config\.json|home/.*/\.ssh/|(music|config|output|cache)/.+)' "$tmp/paths"; then
    printf 'Unexpected file in the production image.\n' >&2
    exit 1
fi
mkdir "$tmp/app"
tar -xf "$tmp/rootfs.tar" -C "$tmp/app" app/
diff -rq static "$tmp/app/app/static"
for file in VERSION LICENSE THIRD_PARTY_NOTICES.md requirements.txt requirements.lock app.py library.py mastering.py mp3_disc.py cassette.py source_audio.py; do
    cmp "$file" "$tmp/app/app/$file"
done
diff -u <(printf '%s\n' VERSION LICENSE THIRD_PARTY_NOTICES.md requirements.txt requirements.lock app.py library.py mastering.py mp3_disc.py cassette.py source_audio.py static | sort) \
    <(find "$tmp/app/app" -mindepth 1 -maxdepth 1 -printf '%f\n' | sort)
docker history --no-trunc --format '{{.CreatedBy}}' "$image" > "$tmp/history"
if grep -Ei '(BEGIN .*PRIVATE KEY|gh[pousr]_[[:alnum:]]{30,}|dckr_pat_[[:alnum:]_-]{20,})' "$tmp/history"; then
    printf 'Possible credential in image history.\n' >&2
    exit 1
fi
