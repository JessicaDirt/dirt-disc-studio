# Testing Dirt Disc Studio

The automated suite uses generated audio. It checks input formats, library scans, previews and Range requests, saved projects, cancellation, capacity, CD-DA layouts, MP3 ISO contents, cassette side splits and export deletion.

```sh
docker build --target test -t dirt-disc-studio:test .
docker run --rm --network none dirt-disc-studio:test
docker build --target production -t dirt-disc-studio:0.1.0 .
python -m pip install -r requirements-test.txt
python -m playwright install chromium
./container-smoke.sh
```

The container smoke test creates a separate Compose project with a synthetic library, exercises the normal browser workflow for all three modes, checks the read-only music bind, and verifies project and export persistence across a restart. It uses loopback port 18787 by default. Set `SMOKE_PORT` to change it.

Native AMD64 and ARM64 test jobs are part of the release workflow. An architecture is release-qualified only after its job passes. Physical CD burning and playback, player-specific MP3 support, tape recording, and Portainer UI deployment require separate hardware or installation checks.
