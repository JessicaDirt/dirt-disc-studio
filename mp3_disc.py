# SPDX-FileCopyrightText: 2026 Dirt Disc Studio contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Build a Joliet / ISO 9660 data disc containing MP3 files."""

import os
import re
import tempfile
import unicodedata
from pathlib import Path

from mastering import run_cancellable
from source_audio import input_options

MIB = 1024 * 1024
MP3_BYTES_PER_SECOND = 40_000
ISO_OVERHEAD_ESTIMATE = 2 * MIB
MAX_DATA_TRACKS = 999
RESERVED = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", re.I)


def component(value, fallback, limit=50):
    ascii_text = unicodedata.normalize("NFKD", value).encode("ascii", errors="ignore").decode()
    name = re.sub(r'[^A-Za-z0-9 ._()-]+', "_", ascii_text).strip(" ._")
    name = name[:limit].rstrip(" .") or fallback
    return "_" + name[:limit - 1] if RESERVED.match(name) else name


def directory(parent, label, fallback, folders):
    key = (parent, label)
    if key not in folders:
        base = component(label, fallback)
        path = parent / base
        used = {folder.name.casefold() for folder in folders.values() if folder.parent == parent}
        suffix = 1
        while path.name.casefold() in used:
            suffix += 1
            path = parent / f"{base} ({suffix})"
        path.mkdir()
        folders[key] = path
    return folders[key]


def build_mp3_disc(project, output, *, progress, cancelled):
    tracks = project["tracks"]
    if not 1 <= len(tracks) <= MAX_DATA_TRACKS:
        raise ValueError(f"An MP3 disc needs between 1 and {MAX_DATA_TRACKS} tracks.")
    capacity = project["capacity_mib"] * MIB
    folders = {}
    sectors_bytes = 0
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".master-") as temp:
        work = Path(temp)
        files = work / "music"
        files.mkdir()
        for number, track in enumerate(tracks, 1):
            if cancelled():
                raise InterruptedError("Build cancelled.")
            source = track["file"]
            before = source.stat()
            if [before.st_size, before.st_mtime_ns] != track["fingerprint"]:
                raise ValueError(f"Source changed before processing track {number}.")
            artist = track["artist"].strip()
            album = track["album"].strip()
            title = track["title"].strip() or source.stem
            artist_dir = directory(files, artist, "Unknown Artist", folders)
            album_dir = directory(artist_dir, album, "Unknown Album", folders)
            destination = album_dir / f"{number:03d} - {component(title, 'Track')}.mp3"
            if source.suffix.lower() == ".mp3":
                progress(f"Copying track {number}", number - 1)
                with source.open("rb") as original, destination.open("wb") as copy:
                    while chunk := original.read(MIB):
                        if cancelled():
                            raise InterruptedError("Build cancelled.")
                        if copy.tell() + len(chunk) + sectors_bytes > capacity:
                            raise ValueError("The MP3 files exceed the selected disc capacity.")
                        copy.write(chunk)
            else:
                progress(f"Encoding track {number}", number - 1)
                run_cancellable([
                    os.environ.get("FFMPEG", "ffmpeg"), "-nostdin", "-v", "error", "-xerror",
                    *input_options(source), "-i", str(source), "-map", "0:a:0", "-map_metadata", "-1",
                    "-c:a", "libmp3lame", "-b:a", "320k", "-ar", "44100", "-ac", "2",
                    "-id3v2_version", "3", "-metadata", f"title={title}", "-metadata", f"artist={artist}",
                    "-metadata", f"album={album}", "-metadata", f"track={number}", str(destination),
                ], cancelled)
            after = source.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError(f"Source changed during processing track {number}.")
            size = destination.stat().st_size
            if not size:
                raise ValueError(f"Track {number} produced an empty MP3.")
            sectors_bytes += (size + 2047) // 2048 * 2048
            if sectors_bytes > capacity:
                raise ValueError("The MP3 files exceed the selected disc capacity.")

        progress("Creating ISO", len(tracks))
        image = work / "disc.iso"
        label = re.sub(r"[^A-Z0-9_]", "_", component(project["title"], "MP3_DISC", 32).upper())
        run_cancellable(["xorriso", "-as", "mkisofs", "-quiet", "-iso-level", "2", "-J",
                         "-V", label, "-o", str(image), str(files)], cancelled)
        if image.stat().st_size > capacity:
            raise ValueError(f"The completed ISO exceeds the {project['capacity_mib']} MiB disc capacity.")
        if cancelled():
            raise InterruptedError("Build cancelled.")
        output.hardlink_to(image)
