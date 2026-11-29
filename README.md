# Dirt Disc Studio

**Version 0.1.0** · Self-hosted CD and cassette mastering for your local music library.

Dirt Disc Studio turns a playlist into an audio CD, an MP3 data CD, or two cassette sides. Browse and preview your tracks, arrange a compilation, save it, and download files to use at your recording or burning workstation.

![Dirt Disc Studio cassette workspace, showing generated test tracks and a balanced side split](docs/screenshots/studio.png)

| Mode | Export |
| --- | --- |
| Audio CD | CD-DA ZIP with CD-TEXT, WAV, CUE and cdrdao TOC |
| MP3 data CD | ISO grouped by artist and album. Existing MP3s are unchanged, and other files are encoded at 320 kbps. |
| Cassette | Two continuous WAVs for C60, C90 or C120. Balance sides or fill Side A first. Add optional gaps and normalization. |

The library is mounted read-only by default. Projects and export history persist across restarts. You can delete an export after confirmation without deleting the project or source audio.

<details>
<summary>Audio CD and MP3 data CD screenshots</summary>

![Audio CD workspace with track order and CD-TEXT editing](docs/screenshots/audio-cd.png)

![MP3 data CD workspace showing capacity in MiB](docs/screenshots/mp3-data-cd.png)

</details>

## Quick start

Use Docker Engine and Docker Compose on Linux. Create a small test music folder or point the app at an existing library. Use a user ID that can read your library and write the data directories.

```sh
cp .env.example .env
mkdir -p music data/config data/output data/cache
docker build --target production -t dirt-disc-studio:0.1.0 .
docker compose up -d --wait
```

Open **http://127.0.0.1:8787** and click **Rescan**. Edit `.env` to use an existing library, set the container UID and GID, or enable trusted LAN access. For a registry install, set `DSS_IMAGE` to the published image reported on the release page, then run `docker compose pull` and `docker compose up -d --wait`.

No burner or tape deck is needed to build images. Allow free disk space for the final exports and several gigabytes of temporary audio for longer builds. Mastering uses one background job at a time. Native AMD64 and ARM64 validation is part of the publishing gate. The app has no accounts and binds to loopback by default.

## Documentation

- [Docker Compose, Portainer, configuration and troubleshooting](docs/configuration.md)
- [Audio CD, MP3 data CD and cassette mastering](docs/mastering.md)
- [Testing and hardware limitations](docs/testing.md)
- [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [License](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)

## License

Copyright © 2026 Dirt Disc Studio contributors. Dirt Disc Studio is available under the GNU General Public License, version 3 or any later version. See [LICENSE](LICENSE) and [third-party notices](THIRD_PARTY_NOTICES.md).
