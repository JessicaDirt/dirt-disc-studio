# Deployment and configuration

Create the host directories before startup. The container's UID and GID need read access to the library and write access to its three state folders. Keep all four root directories separate, including the host-side bind mount sources. Keep the library mount read-only.

| Setting | Default | Purpose |
| --- | --- | --- |
| `DSS_IMAGE` | `dirt-disc-studio:0.1.0` | Image used by Compose or Portainer. Use a namespace for a registry image. |
| `BIND_IP`, `PORT` | `127.0.0.1`, `8787` | Host interface and port. |
| `APP_PORT` | `8787` | Internal port, including the image health check. |
| `ALLOWED_HOSTS` | Empty | Comma-separated additional hostnames or IP literals, without ports. Loopback addresses and localhost are always accepted. |
| `MUSIC_PATH`, `MUSIC_DIRS` | `./music`, `/music` | Host library path and colon-separated container library roots. |
| `CONFIG_PATH`, `CONFIG_DIR` | `./data/config`, `/config` | SQLite index, projects and job history. |
| `OUTPUT_PATH`, `OUTPUT_DIR` | `./data/output`, `/output` | Completed exports and temporary build files. |
| `CACHE_PATH`, `CACHE_DIR` | `./data/cache`, `/cache` | Temporary and cached audio previews. |
| `PUID`, `PGID` | `1000`, `1000` | Numeric non-root container user and group. |
| `PREVIEW_CACHE_BYTES` | `536870912` | Maximum retained preview files, in bytes. |
| `FFMPEG`, `FFPROBE` | Executables on PATH | Overrides for local development or custom images. |

Additional roots require an explicit read-only volume mapping in Compose and an update to `MUSIC_DIRS`. For LAN access, set `BIND_IP` to the intended LAN interface address and include the IP or hostname used in the browser in `ALLOWED_HOSTS`. When using a reverse proxy, preserve the public Host header and configure authentication and TLS there. The application does not need an optical drive, privileged mode, or a Docker socket. Set `BURN_DEVICE` on the separate Linux burning workstation if using the example command in [Mastering](mastering.md).

## Portainer on Docker Standalone

In **Stacks → Add stack**, paste the contents of `docker-compose.yml` into the web editor. Set `DSS_IMAGE` to the published image, or to a matching image already built on the selected Docker host. Use absolute host paths for `MUSIC_PATH`, `CONFIG_PATH`, `OUTPUT_PATH` and `CACHE_PATH`. Set `PUID` and `PGID` for that host, and choose the bind address and hostname settings. Deploy and check the container's health. Docker Swarm is outside this release's test coverage. [Portainer stack documentation](https://docs.portainer.io/user/docker/stacks/add)

## Back up and migrate

Stop the service before copying the host's config and output folders. Restore both before starting the new instance. Keep container-side library paths the same to retain track references. If source files acquire new modification times during transfer, rescan and re-add affected tracks to saved projects. The preview cache can be regenerated.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Empty or incomplete library | Confirm the mount path, the container UID's permissions, and the scan error count. Symbolic links are skipped. |
| Host header rejected | Add the hostname or IP you use in the browser to `ALLOWED_HOSTS` and recreate the service. |
| Permission denied at startup | Check ownership and access on the config, output and cache directories. |
| A saved track is missing or changed | Rescan and replace that reference with the current file. |
| Build exceeds capacity | Shorten the compilation, choose larger media, adjust gaps or change the cassette order. |
| Insufficient space | Check free space on the output filesystem. Full-length cassette builds can need several gigabytes of scratch space. |
| Preview cache is full | Clear it in the app or configure a larger limit. |
