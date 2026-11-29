# SPDX-FileCopyrightText: 2026 Dirt Disc Studio contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Balance and render ordered cassette sides using decoded PCM lengths."""

import json
import tempfile
import wave
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from mastering import convert

RATE = 44_100
FRAME_BYTES = 4
CHUNK = 1024 * 1024


def split_sides(lengths, capacity, gap, layout="balance"):
    """Return the split and side totals in the same units as the input lengths."""
    total = sum(lengths)
    prefix = 0
    best = None
    for cut, length in enumerate(lengths, 1):
        prefix += length
        if layout == "balance" and cut == len(lengths) and cut > 1:
            break
        left = prefix + (cut - 1) * gap
        right = total - prefix + max(0, len(lengths) - cut - 1) * gap
        if max(left, right) <= capacity:
            score = -cut if layout == "fill_a" else abs(left - right)
            candidate = (score, cut, left, right)
            if best is None or candidate < best:
                best = candidate
    if best is None:
        raise ValueError("The tracks do not fit in order on two sides. Try a longer tape or reorder the tracks.")
    return best[1:]


def copy_audio(source, write, cancelled):
    with source.open("rb") as stream:
        while chunk := stream.read(CHUNK):
            if cancelled():
                raise InterruptedError("Build cancelled.")
            write(chunk)


def build_cassette(project, output, *, progress, cancelled):
    tracks = project["tracks"]
    capacity = project["cassette_minutes"] * 30 * RATE
    gap = (3 if project["cassette_gap"] else 0) * RATE
    lengths = []
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".master-") as temporary:

        work = Path(temporary)
        files = []
        for index, track in enumerate(tracks, 1):
            source = track["file"]
            before = source.stat()
            if [before.st_size, before.st_mtime_ns] != track["fingerprint"]:
                raise ValueError(f"Source changed before processing track {index}.")
            raw = work / f"{index}.pcm"
            progress(f"Preparing track {index}", index - 1)
            convert(source, raw, "ffmpeg", project["normalize"], cancelled)
            after = source.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError(f"Source changed during processing track {index}.")
            size = raw.stat().st_size
            if not size or size % FRAME_BYTES:
                raise ValueError(f"Track {index} decoded to empty or invalid PCM.")
            files.append(raw)
            lengths.append(size // FRAME_BYTES)
            if lengths[-1] > capacity or sum(lengths) > 2 * capacity:
                raise ValueError("The decoded audio exceeds the cassette capacity.")

        layout = project.get("cassette_layout", "balance")
        cut, left, right = split_sides(lengths, capacity, gap, layout)
        image = work / "cassette.zip"
        with ZipFile(image, "w", ZIP_DEFLATED) as archive:
            for side, sources in (("A", files[:cut]), ("B", files[cut:])):
                progress(f"Rendering Side {side}", len(tracks))
                wav = work / f"Side-{side}.wav"
                with wave.open(str(wav), "wb") as audio:
                    audio.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
                    for index, raw in enumerate(sources):
                        if index and gap:
                            audio.writeframesraw(bytes(gap * FRAME_BYTES))
                        copy_audio(raw, audio.writeframesraw, cancelled)
                        raw.unlink()
                with archive.open(wav.name, "w") as member:
                    copy_audio(wav, member.write, cancelled)
                wav.unlink()
            archive.writestr("manifest.json", json.dumps({
                "format": "cassette",
                "cassette_minutes": project["cassette_minutes"],
                "cassette_layout": layout,
                "gap_seconds": gap / RATE,
                "normalized": project["normalize"],
                "duration_seconds": (left + right) / RATE,
                "side_seconds": [left / RATE, right / RATE],
                "side_tracks": [[track["title"] for track in tracks[:cut]],
                                [track["title"] for track in tracks[cut:]]],
                "warnings": [],
            }, indent=2))
        if cancelled():
            raise InterruptedError("Build cancelled.")
        output.hardlink_to(image)
