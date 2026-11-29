# SPDX-FileCopyrightText: 2026 Dirt Disc Studio contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Local HTTP interface for library indexing, projects and mastering."""

import json
import logging
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator
from starlette.background import BackgroundTask

from cassette import FRAME_BYTES, RATE, build_cassette
from library import FFMPEG, GROUPS, Library, artwork
from mastering import SECTOR_BYTES, build
from mp3_disc import ISO_OVERHEAD_ESTIMATE, MAX_DATA_TRACKS, MP3_BYTES_PER_SECOND, build_mp3_disc
from source_audio import input_options

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
VERSION = (ROOT / "VERSION").read_text().strip()
MAX_REQUEST_BYTES = 5 * 1024 * 1024
DIRECT_AUDIO = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg",
                ".opus": "audio/ogg", ".flac": "audio/flac", ".m4a": "audio/mp4"}
Text = Annotated[str, Field(max_length=250)]
log = logging.getLogger(__name__)


class Track(BaseModel):
    id: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    title: Text
    artist: Text = ""
    songwriter: Text = ""
    composer: Text = ""
    isrc: Annotated[str, Field(pattern=r"^(?:[A-Z]{2}[A-Z0-9]{3}[0-9]{7})?$")] = ""
    fingerprint: tuple[int, str]


class Project(BaseModel):
    title: Text = ""
    artist: Text = ""
    disc_format: Literal["cdda", "mp3", "cassette"] = "cdda"
    capacity_minutes: Literal[74, 80] = 80
    capacity_mib: Literal[650, 700] = 700
    cassette_minutes: Literal[60, 90, 120] = 90
    cassette_gap: bool = True
    cassette_layout: Literal["balance", "fill_a"] = "balance"
    gap_sectors: int = Field(default=150, ge=0, le=750)
    normalize: bool = False
    tracks: list[Track] = Field(default_factory=list, max_length=MAX_DATA_TRACKS)

    @model_validator(mode="after")
    def check_audio_track_count(self):
        if self.disc_format == "cdda" and len(self.tracks) > 99:
            raise ValueError("A CD-DA disc can contain at most 99 tracks.")
        return self


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_app(config=None, output=None, cache=None, roots=None, allowed_hosts=None):
    config = Path(config or os.getenv("CONFIG_DIR", "/config")).resolve()
    output = Path(output or os.getenv("OUTPUT_DIR", "/output")).resolve()
    cache = Path(cache or os.getenv("CACHE_DIR", "/cache")).resolve()
    roots = roots if roots is not None else os.getenv("MUSIC_DIRS", "/music").split(os.pathsep)
    if not roots or any(not path for path in roots):
        raise ValueError("Configure at least one nonempty music directory.")
    roots = [Path(root).resolve() for root in roots]
    writable = [config, output, cache]
    for position, path in enumerate(writable):
        for other in [*writable[:position], *roots]:
            if (path.is_relative_to(other) or other.is_relative_to(path)
                    or (path.exists() and other.exists() and path.samefile(other))):
                raise ValueError("Music roots and writable storage directories must be separate.")
    hosts = {"localhost", "127.0.0.1", "::1"}
    configured_hosts = allowed_hosts if allowed_hosts is not None else os.getenv("ALLOWED_HOSTS", "").split(",")
    hosts.update(host.strip().lower().strip("[]") for host in configured_hosts if host.strip())
    cache_limit = int(os.getenv("PREVIEW_CACHE_BYTES", str(512 * 1024 * 1024)))
    if cache_limit < 1024:
        raise ValueError("The preview cache must be at least 1024 bytes.")
    scan_lock = threading.Lock()
    cache_lock = threading.Lock()
    job_lock = threading.Lock()
    scan = {"running": False, "processed": 0, "changed": 0, "errors": [], "error_count": 0}
    cancellations = {}

    @asynccontextmanager
    async def lifespan(app):
        nonlocal library, builds, scans
        for directory in (config, output, cache):
            directory.mkdir(parents=True, exist_ok=True)
        library = Library(config / "studio.sqlite3", roots)
        # Recover an export published just before interruption.
        with library.db() as db:
            for row in db.execute("SELECT id,filename FROM jobs WHERE status IN ('queued','running')").fetchall():
                if regular_export(export_path(row)):
                    db.execute("UPDATE jobs SET status='completed',stage='Ready',completed=total WHERE id=?", (row["id"],))
                else:
                    db.execute("UPDATE jobs SET status='failed',stage='Interrupted',error='Server restarted' WHERE id=?", (row["id"],))
        for parent, pattern in ((output, ".master-*"), (output, ".download-*"), (cache, ".preview-*"), (cache, ".stream-*")):
            for path in parent.glob(pattern):
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
        builds = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mastering")
        scans = ThreadPoolExecutor(max_workers=1, thread_name_prefix="library")
        yield
        with job_lock:
            for cancel in cancellations.values():
                cancel.set()
        builds.shutdown(wait=True)
        scans.shutdown(wait=True)

    library = builds = scans = None
    api = FastAPI(title="Dirt Disc Studio", version=VERSION, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    api.mount("/static", StaticFiles(directory=STATIC), name="static")

    @api.middleware("http")
    async def headers(request: Request, call_next):
        host = request.headers.get("host", "")
        try:
            authority = urlsplit("//" + host)
            valid_host = authority.hostname in hosts and not (
                authority.username or authority.path or authority.query or authority.fragment
            )
            # Validate the optional port as well as the hostname.
            authority.port
        except ValueError:
            valid_host = False
        if not valid_host:
            return JSONResponse({"detail": "Unconfigured Host header."}, status_code=400)
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            try:
                cross_origin = origin is not None and (
                    urlsplit(origin).scheme not in {"http", "https"}
                    or urlsplit(origin).netloc.casefold() != host.casefold()
                )
            except ValueError:
                cross_origin = True
            if cross_origin or request.headers.get("sec-fetch-site") == "cross-site":
                return JSONResponse({"detail": "Cross-origin writes are disabled."}, status_code=403)
            length = request.headers.get("content-length", "0")
            if (request.headers.get("transfer-encoding") or len(length) > 10
                    or not length.isascii() or not length.isdecimal() or int(length) > MAX_REQUEST_BYTES):
                return JSONResponse({"detail": "Request body exceeds the size limit."}, status_code=413)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'"
        )
        return response

    @api.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @api.get("/health")
    def health():
        with library.db() as db:
            db.execute("SELECT 1 FROM tracks LIMIT 1")
        return {"status": "ok"}

    @api.get("/api/scan")
    def scan_status():
        with scan_lock:
            result = dict(scan)
        with library.db() as db:
            row = db.execute("SELECT count(*) tracks,count(DISTINCT NULLIF(artist,'')) artists,"
                             "count(DISTINCT NULLIF(album,'')) albums FROM tracks").fetchone()
        return {**result, **dict(row)}

    @api.post("/api/scan", status_code=202)
    def scan_start():
        def update(processed, changed, errors):
            with scan_lock:
                scan.update(processed=processed, changed=changed, errors=errors[-10:], error_count=len(errors))

        def run():
            try:
                library.scan(update)
            except Exception as error:
                log.exception("Library scan failed")
                with scan_lock:
                    scan.update(errors=[str(error)], error_count=1)
            finally:
                with scan_lock:
                    scan["running"] = False

        with scan_lock:
            if not scan["running"]:
                scan.update(running=True, processed=0, changed=0, errors=[], error_count=0)
                scans.submit(run)
        return {"status": "scanning"}

    @api.get("/api/groups")
    def groups(group: str, q: str = Query(default="", max_length=250),
               offset: int = Query(default=0, ge=0)):
        if group not in GROUPS:
            raise HTTPException(422, "Unknown library group.")
        with library.db() as db:
            rows = db.execute(f"SELECT {group} name,count(*) count FROM tracks "
                              f"WHERE instr(casefold({group}), casefold(?)) > 0 OR ? = '' "
                              f"GROUP BY {group} ORDER BY name COLLATE NOCASE LIMIT 101 OFFSET ?",
                              (q, q, offset)).fetchall()
        return {"items": [dict(row) for row in rows[:100]], "more": len(rows) > 100}

    @api.get("/api/tracks")
    def tracks(q: str = Query(default="", max_length=250), group: str = "",
               value: str = "", offset: int = Query(default=0, ge=0),
               limit: int = Query(default=50, ge=1, le=99)):
        where = ["1"]
        params = []
        if len(q) >= 3 and "\x00" not in q:
            where.append("rowid IN (SELECT rowid FROM track_search WHERE track_search MATCH ?)")
            params.append('"' + q.replace('"', '""') + '"')
        elif q:
            where.append("(instr(casefold(title),casefold(?)) OR instr(casefold(artist),casefold(?)) "
                         "OR instr(casefold(album),casefold(?)) OR instr(casefold(filename),casefold(?)))")
            params.extend([q] * 4)
        if group:
            if group not in GROUPS:
                raise HTTPException(422, "Unknown library group.")
            where.append(f"{group} = ?")
            params.append(value)
        clause = " AND ".join(where)
        with library.db() as db:
            count = db.execute(f"SELECT count(*) FROM tracks WHERE {clause}", params).fetchone()[0]
            rows = db.execute(f"SELECT * FROM tracks WHERE {clause} "
                              "ORDER BY artist COLLATE NOCASE,album COLLATE NOCASE,"
                              "filename COLLATE NOCASE,id LIMIT ? OFFSET ?", (*params, limit, offset))
            items = []
            for row in rows:
                item = dict(row)
                item["fingerprint"] = [item.pop("size"), str(item.pop("mtime"))]
                del item["path"]
                items.append(item)
        return {"items": items, "total": count}

    @api.post("/api/references")
    def references(ids: Annotated[list[str], Field(max_length=MAX_DATA_TRACKS)]):
        if not ids:
            return {}
        parameters = ",".join("?" for _ in ids)
        with library.db() as db:
            return {row["id"]: {"duration": row["duration"], "artwork": row["artwork"], "format": row["format"]}
                    for row in db.execute(
                        f"SELECT id,duration,artwork,format FROM tracks WHERE id IN ({parameters})", ids
                    )}

    def source(track_id):
        try:
            track = library.track(track_id)
            path = library.source(track["path"])
            stat = path.stat()
            if (stat.st_size, stat.st_mtime_ns) != (track["size"], track["mtime"]):
                raise HTTPException(409, "Source changed. Rescan the library.")
            return track, path
        except (OSError, ValueError) as error:
            raise HTTPException(404, "Library source unavailable.") from error

    @api.get("/api/tracks/{track_id}/art")
    def cover(track_id: str):
        _, path = source(track_id)
        data = artwork(path)
        if data and data.startswith(b"\xff\xd8\xff"):
            mime = "image/jpeg"
        elif data and data.startswith(b"\x89PNG\r\n\x1a\n"):
            mime = "image/png"
        elif data and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            mime = "image/webp"
        else:
            raise HTTPException(404, "No supported artwork.")
        return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=3600"})

    def prune_cache(target_size):
        paths = sorted(cache.glob("*.mp3"), key=lambda path: path.stat().st_mtime)
        total = sum(path.stat().st_size for path in paths)
        for path in paths:
            if total <= target_size:
                break
            total -= path.stat().st_size
            path.unlink()
        return total

    @api.get("/api/tracks/{track_id}/audio")
    def audio(track_id: str, transcode: bool = False):
        track, path = source(track_id)
        if not transcode and path.suffix.lower() in DIRECT_AUDIO:
            return FileResponse(path, media_type=DIRECT_AUDIO[path.suffix.lower()])
        destination = cache / f"{track['id']}-{track['mtime']}.mp3"
        with cache_lock:
            if not destination.is_file():
                with tempfile.TemporaryDirectory(dir=cache, prefix=".preview-") as temporary:
                    preview = Path(temporary) / "preview.mp3"
                    try:
                        subprocess.run([FFMPEG, "-nostdin", "-v", "error", *input_options(path), "-i", str(path),
                                        "-map", "0:a:0", "-vn", "-ac", "2", "-b:a", "160k",
                                        "-fs", str(cache_limit + 1), str(preview)],
                                       capture_output=True, check=True, timeout=180)
                    except (OSError, subprocess.SubprocessError) as error:
                        raise HTTPException(422, "FFmpeg could not produce an audio preview.") from error
                    size = preview.stat().st_size
                    if size > cache_limit:
                        raise HTTPException(507, "Preview is larger than the configured cache.")
                    prune_cache(cache_limit - size)
                    preview.replace(destination)
            destination.touch()
            lease = Path(tempfile.mkdtemp(dir=cache, prefix=".stream-"))
            stream = lease / "preview.mp3"
            try:
                stream.hardlink_to(destination)
            except OSError:
                shutil.rmtree(lease)
                raise
        return FileResponse(stream, media_type="audio/mpeg",
                            background=BackgroundTask(shutil.rmtree, lease))

    @api.delete("/api/cache")
    def clear_cache():
        with cache_lock:
            prune_cache(0)
        return {"status": "cleared"}

    @api.get("/api/projects")
    def projects():
        with library.db() as db:
            return [{"id": row["id"], "title": json.loads(row["data"])["title"],
                     "created": row["created"], "updated": row["updated"]}
                    for row in db.execute("SELECT * FROM projects ORDER BY updated DESC,id")]

    def read_project(project_id):
        with library.db() as db:
            row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Project not found.")
        return {"id": project_id, **json.loads(row["data"]), "created": row["created"], "updated": row["updated"]}

    @api.get("/api/projects/{project_id}")
    def project(project_id: str):
        return read_project(project_id)

    @api.post("/api/projects", status_code=201)
    def create_project(project: Project):
        project_id = uuid4().hex
        with library.db() as db:
            db.execute("INSERT INTO projects VALUES (?,?,?,?)",
                       (project_id, project.model_dump_json(), now(), now()))
        return read_project(project_id)

    @api.put("/api/projects/{project_id}")
    def save_project(project_id: str, project: Project):
        with library.db() as db:
            result = db.execute("UPDATE projects SET data=?,updated=? WHERE id=?",
                                (project.model_dump_json(), now(), project_id))
            if result.rowcount != 1:
                raise HTTPException(404, "Project not found.")
        return read_project(project_id)

    @api.delete("/api/projects/{project_id}", status_code=204)
    def delete_project(project_id: str):
        with library.db() as db:
            db.execute("DELETE FROM projects WHERE id=?", (project_id,))

    def job_row(job_id):
        with library.db() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Build not found.")
        return row

    def export_suffix(row):
        return ".iso" if row["filename"].endswith(".iso") else ".zip"

    def export_path(row):
        if not re.fullmatch(r"[0-9a-f]{32}", row["id"]):
            raise HTTPException(404, "Build archive unavailable.")
        return output / (row["id"] + export_suffix(row))

    def regular_export(path):
        try:
            return stat.S_ISREG(path.lstat().st_mode)
        except FileNotFoundError:
            return False

    def job_view(row):
        job = dict(row)
        del job["snapshot"]
        job["progress"] = 100 if job["status"] == "completed" else min(
            99, round(job["completed"] * 95 / max(job["total"], 1))
        )
        if job["status"] == "completed":
            path = export_path(row)
            try:
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode):
                    raise FileNotFoundError(path)
                job["size_bytes"] = info.st_size
            except FileNotFoundError:
                job["stage"] = "Export deleted" if row["stage"] == "Export deleted" else "Export missing"
                return job
            job["download"] = f"/api/jobs/{job['id']}/download"
            if export_suffix(row) == ".iso":
                return job
            try:
                with ZipFile(path) as archive:
                    manifest = json.loads(archive.read("manifest.json"))
                    job["warnings"] = manifest["warnings"]
                    job["duration_seconds"] = manifest["duration_seconds"]
                    if manifest.get("format") == "cassette":
                        job["side_seconds"] = manifest["side_seconds"]
            except (OSError, ValueError, KeyError, BadZipFile):
                job["warnings"] = []
        return job

    @api.get("/api/jobs")
    def jobs(project: str | None = None, offset: int = Query(default=0, ge=0),
             limit: int = Query(default=50, ge=1, le=50)):
        with library.db() as db:
            return [job_view(row) for row in db.execute(
                "SELECT * FROM jobs WHERE (? IS NULL OR project=?) ORDER BY rowid DESC LIMIT ? OFFSET ?",
                (project, project, limit, offset))]

    @api.get("/api/jobs/{job_id}")
    def job(job_id: str):
        return job_view(job_row(job_id))

    def submit(project_id, snapshot):
        if not snapshot["tracks"]:
            raise HTTPException(422, "Add at least one track.")
        job_id = uuid4().hex
        disc_format = snapshot.get("disc_format", "cdda")
        mp3 = disc_format == "mp3"
        cassette = disc_format == "cassette"
        suffix = ".iso" if mp3 else ".zip"
        default_name = {"mp3": "mp3-disc", "cdda": "audio-cd", "cassette": "cassette"}[disc_format]
        filename = re.sub(r"[^\w.-]+", "-", snapshot["title"]).strip(".-")[:100] or default_name
        cancel = threading.Event()

        def update(status, stage, completed, error=None):
            with library.db() as db:
                db.execute("UPDATE jobs SET status=?,stage=?,completed=COALESCE(?,completed),error=? WHERE id=?",
                           (status, stage, completed, error, job_id))

        def run():
            try:
                update("running", "Checking sources", 0)
                source_tracks = []
                estimate = 0
                for track in snapshot["tracks"]:
                    if cancel.is_set():
                        raise InterruptedError("Build cancelled.")
                    row, path = source(track["id"])
                    if tuple(track["fingerprint"]) != (row["size"], str(row["mtime"])):
                        raise ValueError(f"{row['filename']} changed. Remove it and add the indexed version.")
                    source_tracks.append({
                        **track, "fingerprint": [row["size"], row["mtime"]], "file": path,
                        "album": row["album"], "artist": track["artist"] or row["artist"] if mp3 else track["artist"],
                    })
                    if mp3:
                        estimate += row["size"] if row["format"] == "MP3" else row["duration"] * MP3_BYTES_PER_SECOND
                    elif cassette:
                        estimate += (row["duration"] + (3 if snapshot["cassette_gap"] else 0)) * RATE * FRAME_BYTES
                    else:
                        estimate += (max(row["duration"], 4) * 75 + snapshot["gap_sectors"] + 1) * SECTOR_BYTES
                required = int((estimate + ISO_OVERHEAD_ESTIMATE) * 2 if mp3 else estimate * 3) + 32 * 1024 * 1024
                if shutil.disk_usage(output).free < required:
                    raise ValueError(f"The output volume needs approximately {required // (1024 * 1024)} MiB free.")
                project = {**snapshot, "tracks": source_tracks}
                target = output / (job_id + suffix)

                def progress(stage, done):
                    update("running", stage, done)

                if mp3:
                    build_mp3_disc(project, target, progress=progress, cancelled=cancel.is_set)
                elif cassette:
                    build_cassette(project, target, progress=progress, cancelled=cancel.is_set)
                else:
                    build(project, target, "auto", progress=progress, cancelled=cancel.is_set)
                update("completed", "Ready", len(source_tracks))
            except InterruptedError:
                update("cancelled", "Cancelled", None)
            except HTTPException as error:
                update("failed", "Failed", None, str(error.detail))
            except subprocess.CalledProcessError as error:
                update("failed", "Failed", None, (error.stderr or str(error))[-1500:])
            except (OSError, ValueError) as error:
                update("failed", "Failed", None, str(error))
            except Exception:
                log.exception("Unexpected mastering failure")
                update("failed", "Failed", None, "Unexpected mastering error. Check the server log.")
            finally:
                with job_lock:
                    cancellations.pop(job_id, None)

        with job_lock:
            if len(cancellations) >= 5:
                raise HTTPException(429, "The build queue is full.")
            with library.db() as db:
                db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (job_id, project_id, json.dumps(snapshot), "queued", "Queued",
                            0, len(snapshot["tracks"]), None, filename + suffix, now()))
            cancellations[job_id] = cancel
            builds.submit(run)
        return job_view(job_row(job_id))

    @api.post("/api/projects/{project_id}/build", status_code=202)
    def start_build(project_id: str):
        return submit(project_id, read_project(project_id))

    @api.post("/api/jobs/{job_id}/retry", status_code=202)
    def retry(job_id: str):
        row = job_row(job_id)
        if row["status"] not in {"failed", "cancelled"}:
            raise HTTPException(409, "Only failed or cancelled builds can be retried.")
        return submit(row["project"], json.loads(row["snapshot"]))

    @api.post("/api/jobs/{job_id}/cancel", status_code=202)
    def cancel_job(job_id: str):
        with job_lock:
            cancel = cancellations.get(job_id)
            if cancel is None:
                raise HTTPException(409, "The build has already stopped.")
            cancel.set()
        return {"status": "cancelling"}

    @api.delete("/api/jobs/{job_id}/download", status_code=204)
    def delete_export(job_id: str):
        row = job_row(job_id)
        if row["status"] != "completed":
            raise HTTPException(409, "Only completed exports can be deleted.")
        try:
            filename = export_path(row).name
            directory = os.open(output, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                info = os.stat(filename, dir_fd=directory, follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode):
                    raise HTTPException(409, "The export is not a regular file.")
                os.unlink(filename, dir_fd=directory)
            except FileNotFoundError:
                pass
            finally:
                os.close(directory)
        except OSError as error:
            raise HTTPException(500, "Could not delete the export. Check output folder permissions.") from error
        with library.db() as db:
            db.execute("UPDATE jobs SET stage='Export deleted' WHERE id=?", (job_id,))

    @api.get("/api/jobs/{job_id}/download")
    def download(job_id: str):
        row = job_row(job_id)
        suffix = export_suffix(row)
        if row["status"] != "completed":
            raise HTTPException(404, "Build archive unavailable.")
        # Keep an already-open download available if another client deletes the export.
        lease = tempfile.TemporaryDirectory(dir=output, prefix=".download-")
        destination = Path(lease.name) / ("export" + suffix)
        try:
            os.link(export_path(row), destination, follow_symlinks=False)
            if not regular_export(destination):
                raise FileNotFoundError(destination)
        except FileNotFoundError as error:
            lease.cleanup()
            raise HTTPException(404, "Build archive unavailable.") from error
        except OSError:
            lease.cleanup()
            raise
        media_type = "application/x-iso9660-image" if suffix == ".iso" else "application/zip"
        return FileResponse(destination, filename=row["filename"], media_type=media_type,
                            background=BackgroundTask(lease.cleanup))

    return api


app = create_app()
