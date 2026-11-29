# SPDX-FileCopyrightText: 2026 Dirt Disc Studio contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Persistent music index and safe source resolution."""

import hashlib
import json
import os
import sqlite3
import subprocess
from contextlib import contextmanager
from pathlib import Path

import mutagen

from source_audio import DEMUXERS, input_options

EXTENSIONS = DEMUXERS.keys()
GROUPS = {"artist", "album", "genre", "folder"}
FFMPEG = os.environ.get("FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("FFPROBE", "ffprobe")


class Library:
    def __init__(self, database, roots):
        self.database = database
        self.roots = tuple(Path(root).resolve() for root in roots)
        with self.db() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS tracks(
                    id TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL, size INTEGER NOT NULL,
                    mtime INTEGER NOT NULL, title TEXT NOT NULL, artist TEXT NOT NULL,
                    album TEXT NOT NULL, genre TEXT NOT NULL, folder TEXT NOT NULL,
                    filename TEXT NOT NULL, duration REAL NOT NULL, format TEXT NOT NULL,
                    sample_rate INTEGER, bit_depth INTEGER, channels INTEGER,
                    artwork INTEGER NOT NULL, songwriter TEXT NOT NULL,
                    composer TEXT NOT NULL, isrc TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS artists ON tracks(artist, album, title);
                CREATE INDEX IF NOT EXISTS albums ON tracks(album, title);
                CREATE INDEX IF NOT EXISTS genres ON tracks(genre, title);
                CREATE INDEX IF NOT EXISTS folders ON tracks(folder, filename);
                CREATE VIRTUAL TABLE IF NOT EXISTS track_search USING fts5(
                    title, artist, album, filename, content='tracks', content_rowid='rowid',
                    tokenize='trigram'
                );
                CREATE TRIGGER IF NOT EXISTS tracks_insert_search AFTER INSERT ON tracks BEGIN
                    INSERT INTO track_search(rowid,title,artist,album,filename)
                    VALUES(new.rowid,new.title,new.artist,new.album,new.filename);
                END;
                CREATE TRIGGER IF NOT EXISTS tracks_delete_search AFTER DELETE ON tracks BEGIN
                    INSERT INTO track_search(track_search,rowid,title,artist,album,filename)
                    VALUES('delete',old.rowid,old.title,old.artist,old.album,old.filename);
                END;
                CREATE TABLE IF NOT EXISTS projects(
                    id TEXT PRIMARY KEY, data TEXT NOT NULL, created TEXT NOT NULL,
                    updated TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS jobs(
                    id TEXT PRIMARY KEY, project TEXT NOT NULL, snapshot TEXT NOT NULL,
                    status TEXT NOT NULL, stage TEXT NOT NULL, completed INTEGER NOT NULL,
                    total INTEGER NOT NULL, error TEXT, filename TEXT, created TEXT NOT NULL
                );
            """)
            if version < 1:
                db.execute("INSERT INTO track_search(track_search) VALUES ('rebuild')")
                db.execute("PRAGMA user_version=1")

    @contextmanager
    def db(self):
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        connection.create_function("casefold", 1, str.casefold)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def source(self, value):
        path = Path(value)
        resolved = path.resolve(strict=True)
        if resolved != path or not resolved.is_file() or not any(
            resolved.is_relative_to(root) for root in self.roots
        ):
            raise ValueError("Source is outside the configured library or is a symbolic link.")
        return resolved

    def track(self, track_id):
        with self.db() as db:
            row = db.execute("SELECT * FROM tracks WHERE id=?", (track_id,)).fetchone()
        if row is None:
            raise ValueError("The source track is missing from the library.")
        return row

    def scan(self, update):
        with self.db() as db:
            indexed = {row["path"]: (row["size"], row["mtime"]) for row in
                       db.execute("SELECT path,size,mtime FROM tracks")}
        seen = set()
        errors = []
        failed_roots = set()
        processed = 0
        changed = 0
        for root in self.roots:
            def walk_error(error):
                failed_roots.add(root)
                errors.append(str(error))

            for folder, _, files in os.walk(root, onerror=walk_error):
                for name in files:
                    source = Path(folder) / name
                    if source.suffix.lower() not in EXTENSIONS:
                        continue
                    processed += 1
                    update(processed, changed, errors)
                    try:
                        path = self.source(source)
                        stat = path.stat()
                        fingerprint = (stat.st_size, stat.st_mtime_ns)
                        if indexed.get(str(path)) != fingerprint:
                            row = inspect(path)
                            if fingerprint != (path.stat().st_size, path.stat().st_mtime_ns):
                                raise ValueError("File changed during scan.")
                            relative = path.parent.relative_to(root)
                            folder_name = str(relative) if len(self.roots) == 1 else str(Path(root.name) / relative)
                            values = (hashlib.sha256(os.fsencode(path)).hexdigest(), str(path),
                                      *fingerprint, *row[:4], folder_name, name, *row[4:])
                            with self.db() as db:
                                db.execute("DELETE FROM tracks WHERE id=?", (values[0],))
                                db.execute("INSERT INTO tracks VALUES (" +
                                           ",".join("?" for _ in values) + ")", values)
                            changed += 1
                        seen.add(str(path))
                    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                        errors.append(f"{name}: {error}")
        stale = ((name,) for name in indexed.keys() - seen if not any(
            Path(name).is_relative_to(root) for root in failed_roots
        ))
        with self.db() as db:
            db.executemany("DELETE FROM tracks WHERE path=?", stale)
        update(processed, changed, errors)


def probe(path):
    try:
        result = subprocess.run([
            FFPROBE, "-v", "error", *input_options(path), "-select_streams", "a:0", "-show_streams",
            "-show_format", "-of", "json", str(path),
        ], capture_output=True, text=True, check=True, timeout=30)
        data = json.loads(result.stdout)
        return data.get("streams", [{}])[0], data.get("format", {})
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return {}, {}


def inspect(path):
    try:
        audio = mutagen.File(path, easy=True)
    except (mutagen.MutagenError, OSError, ValueError):
        audio = None
    info = audio.info if audio is not None else None
    needs_probe = (not info or not getattr(info, "bits_per_sample", None)
                   or path.suffix.lower() in {".wav", ".aiff", ".aif"})
    stream, container = probe(path) if needs_probe else ({}, {})
    tags = {key.lower(): str(value) for source in (container, stream)
            for key, value in source.get("tags", {}).items()}

    def tag(name, fallback=""):
        if audio is not None and audio.tags and audio.tags.get(name):
            return str(audio.tags[name][0])
        return tags.get(name, fallback)

    duration = float(getattr(info, "length", 0) or stream.get("duration") or container.get("duration") or 0)
    if not 0 < duration < float("inf"):
        raise ValueError("Audio duration unavailable.")
    return (tag("title", path.stem), tag("artist"), tag("album"), tag("genre"), duration,
            path.suffix[1:].upper(), int(getattr(info, "sample_rate", 0) or stream.get("sample_rate") or 0),
            int(getattr(info, "bits_per_sample", 0) or stream.get("bits_per_raw_sample") or
                stream.get("bits_per_sample") or 0),
            int(getattr(info, "channels", 0) or stream.get("channels") or 0),
            bool(artwork(path)), tag("lyricist", tag("songwriter")), tag("composer"), tag("isrc"))


def artwork(path):
    try:
        audio = mutagen.File(path)
        if audio is None:
            return None
        if getattr(audio, "pictures", None):
            picture = audio.pictures[0]
            return picture.data
        tags = audio.tags or {}
        if tags.get("covr"):
            return bytes(tags["covr"][0])
        for key, value in tags.items():
            if key.startswith("APIC:"):
                return value.data
        if tags.get("metadata_block_picture"):
            from base64 import b64decode
            return mutagen.flac.Picture(b64decode(tags["metadata_block_picture"][0])).data
    except (OSError, ValueError, mutagen.MutagenError):
        return None
    return None
