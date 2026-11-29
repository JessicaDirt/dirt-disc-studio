# SPDX-FileCopyrightText: 2026 Dirt Disc Studio contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Build a sector-aligned CD-DA image and disc layouts from local audio files."""

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import wave
import zipfile
from pathlib import Path

from source_audio import input_options

SECTORS_PER_SECOND = 75
SECTOR_BYTES = 2352
MIN_TRACK_SECTORS = 300


def timestamp(sectors):
    seconds, frame = divmod(sectors, SECTORS_PER_SECOND)
    minutes, second = divmod(seconds, 60)
    return f"{minutes:02}:{second:02}:{frame:02}"


def cd_text(value, field, warnings):
    latin = "".join(char if 32 <= ord(char) <= 126 or 160 <= ord(char) <= 255
                    else "?" for char in value)[:80]
    if latin != value:
        warnings.append(f"{field}: TOC CD-TEXT uses {latin!r}. Original preserved in manifest.")
    toc = "".join(char if 32 <= ord(char) <= 126 and char not in ('"', chr(92))
                  else chr(92) + format(ord(char), "03o") for char in latin)
    cue = "".join("'" if char == '"' else char if 32 <= ord(char) <= 126
                  and char != chr(92) else "?" for char in latin)
    if cue != latin:
        warnings.append(f"{field}: CUE text uses {cue!r}. The TOC retains {latin!r}.")
    return f'"{toc}"', f'"{cue}"'


def convert(source, target, converter, normalize=False, cancelled=lambda: False):
    if converter == "ffmpeg":
        command = [
            os.environ.get("FFMPEG", "ffmpeg"), "-nostdin", "-v", "error", "-xerror",
            *input_options(source), "-i", str(source),
            "-map", "0:a:0", "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le",
            *(["-af", "loudnorm=I=-18:LRA=11:TP=-1.5"] if normalize else []),
            "-f", "s16le", str(target),
        ]
    else:
        command = [
            "sox", str(source), "-t", "raw", "-L", "-r", "44100",
            "-e", "signed-integer", "-b", "16", "-c", "2", str(target),
        ]
        if normalize:
            command += ["gain", "-n", "-1"]
    run_cancellable(command, cancelled)


def run_cancellable(command, cancelled):
    if cancelled():
        raise InterruptedError("Build cancelled.")
    with tempfile.TemporaryFile() as errors, subprocess.Popen(command, stderr=errors) as process:
        while process.poll() is None:
            if cancelled():
                process.kill()
                process.wait()
                raise InterruptedError("Build cancelled.")
            time.sleep(0.05)
        if process.returncode:
            errors.seek(0)
            raise subprocess.CalledProcessError(process.returncode, command, stderr=errors.read().decode(errors="replace"))


def build(project, output, converter="ffmpeg", *, progress=lambda stage, done: None,
          cancelled=lambda: False):
    tracks = project["tracks"]
    capacity = project.get("capacity_minutes", 80)
    gap = project.get("gap_sectors", 150)
    if not 1 <= len(tracks) <= 99:
        raise ValueError("A CD needs between 1 and 99 tracks.")
    if capacity not in (74, 80) or type(gap) is not int or not 0 <= gap <= 750:
        raise ValueError("Choose 74 or 80 minutes and a gap of 0–750 sectors.")
    if converter not in ("ffmpeg", "sox", "auto"):
        raise ValueError("Choose auto, ffmpeg or sox as the converter.")
    output = Path(output).resolve()
    maximum = capacity * 60 * SECTORS_PER_SECOND
    warnings = []
    title, cue_title = cd_text(project["title"], "Disc title", warnings)
    artist, cue_artist = cd_text(project["artist"], "Disc artist", warnings)
    toc = ["CD_DA", "", "CD_TEXT {", "  LANGUAGE_MAP { 0 : EN }",
           f"  LANGUAGE 0 {{ TITLE {title} PERFORMER {artist} }}", "}"]
    cue = [f"TITLE {cue_title}", f"PERFORMER {cue_artist}", 'FILE "disc.wav" WAVE']
    entries = []
    offset = 0
    progress("Mastering", 0)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".master-") as temp:
        folder = Path(temp)
        raw = folder / "track.pcm"
        with wave.open(str(folder / "disc.wav"), "wb") as audio:
            audio.setparams((2, 2, 44100, 0, "NONE", "not compressed"))
            for number, track in enumerate(tracks, 1):
                source = Path(track["file"]).resolve(strict=True)
                if cancelled():
                    raise InterruptedError("Build cancelled.")
                expected = track.get("fingerprint")
                source_stat = source.stat()
                if expected and expected != [source_stat.st_size, source_stat.st_mtime_ns]:
                    raise ValueError(f"Source changed before mastering track {number}.")
                selected = converter
                if selected == "auto":
                    selected = "sox" if source.suffix.lower() in {".wav", ".flac", ".aiff", ".aif"} else "ffmpeg"
                try:
                    convert(source, raw, selected, project.get("normalize", False), cancelled)
                except (FileNotFoundError, subprocess.CalledProcessError):
                    if converter != "auto" or selected != "sox":
                        raise
                    raw.unlink(missing_ok=True)
                    selected = "ffmpeg"
                    convert(source, raw, selected, project.get("normalize", False), cancelled)
                after = source.stat()
                if (source_stat.st_size, source_stat.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                    raise ValueError(f"Source changed during mastering track {number}.")
                size = raw.stat().st_size
                if size == 0 or size % 4:
                    raise ValueError(f"Track {number} decoded to empty or invalid PCM.")
                sectors = max(MIN_TRACK_SECTORS, (size + SECTOR_BYTES - 1) // SECTOR_BYTES)
                pregap = gap if number > 1 else 0
                end = offset + pregap + sectors
                if end > maximum:
                    raise ValueError(f"Track {number} exceeds the {capacity}-minute capacity.")
                audio.writeframesraw(bytes(pregap * SECTOR_BYTES))
                with raw.open("rb") as stream:
                    while chunk := stream.read(1024 * 1024):
                        audio.writeframesraw(chunk)
                audio.writeframesraw(bytes(sectors * SECTOR_BYTES - size))
                raw.unlink()

                track_title, cue_track_title = cd_text(track.get("title", source.stem), f"Track {number} title", warnings)
                performer, cue_performer = cd_text(track.get("artist", project["artist"]), f"Track {number} artist", warnings)
                optional_text = "".join(
                    f" {field} " + cd_text(track[field.lower()], f"Track {number} {field.lower()}", warnings)[0]
                    for field in ("SONGWRITER", "COMPOSER") if track.get(field.lower())
                )
                toc.extend(["", "TRACK AUDIO"])
                if track.get("isrc"):
                    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}[0-9]{7}", track["isrc"]):
                        raise ValueError(f"Track {number} has an invalid ISRC.")
                    toc.append(f'ISRC "{track["isrc"]}"')
                toc.extend(["CD_TEXT {",
                            f"  LANGUAGE 0 {{ TITLE {track_title} PERFORMER {performer}{optional_text} }}", "}",
                            f'FILE "disc.wav" {timestamp(offset)} {timestamp(pregap + sectors)}'])
                if pregap:
                    toc.append(f"START {timestamp(pregap)}")
                cue.extend([f"  TRACK {number:02} AUDIO", f"    TITLE {cue_track_title}",
                            f"    PERFORMER {cue_performer}"])
                if track.get("isrc"):
                    cue.append(f'    ISRC {track["isrc"]}')
                if pregap:
                    cue.append(f"    INDEX 00 {timestamp(offset)}")
                cue.append(f"    INDEX 01 {timestamp(offset + pregap)}")
                entries.append({
                    "number": number, "title": track.get("title", source.stem),
                    "artist": track.get("artist", project["artist"]), "pregap_sectors": pregap,
                    "index01_sector": offset + pregap, "audio_sectors": sectors,
                    "songwriter": track.get("songwriter", ""), "composer": track.get("composer", ""),
                    "isrc": track.get("isrc", ""), "converter": selected,
                    "decoded_frames": size // 4, "padding_frames": (sectors * SECTOR_BYTES - size) // 4,
                })
                offset = end
                progress("Mastering", number)
        manifest = {
            "title": project["title"], "artist": project["artist"], "converter": converter,
            "capacity_minutes": capacity, "first_track_pregap": "150 sectors supplied by the recorder",
            "sample_rate": 44100, "bits_per_sample": 16, "channels": 2,
            "byte_order": "little-endian", "bytes_per_sector": SECTOR_BYTES,
            "total_sectors": offset, "duration_seconds": offset / SECTORS_PER_SECOND,
            "tracks": entries, "warnings": warnings,
        }
        (folder / "disc.toc").write_text("\n".join(toc) + "\n", encoding="ascii")
        (folder / "disc.cue").write_text("\n".join(cue) + "\n", encoding="ascii")
        (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (folder / "tracklist.txt").write_text("\n".join(
            f"{entry['number']:02}. {entry['artist']} — {entry['title']} "
            f"({timestamp(entry['audio_sectors'])})" for entry in entries
        ) + "\n", encoding="utf-8")
        (folder / "README.txt").write_text(
            "Extract all files into one folder. The TOC is the authoritative CD-TEXT layout.\n"
            "Linux: run cdrdao show-toc disc.toc and cdrdao read-test disc.toc.\n"
            "To burn, use cdrdao write --device /dev/sr0 disc.toc on a machine with a burner.\n"
            "For a CUE-based burner, open disc.cue as an audio image in disc-at-once mode.\n"
            "CD-TEXT support depends on the burner and playback hardware.\n",
            encoding="utf-8",
        )
        progress("Validating", len(tracks))
        if shutil.which("cdrdao"):
            for command in ("show-toc", "read-test"):
                result = subprocess.run(["cdrdao", command, "disc.toc"], cwd=folder,
                                        capture_output=True, text=True, check=True)
                if command == "read-test" and f"Read {offset} blocks." not in result.stdout + result.stderr:
                    raise ValueError("cdrdao did not confirm the expected sector count.")
        progress("Packaging", len(tracks))
        package = folder / "export.zip"
        with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in ("disc.wav", "disc.cue", "disc.toc", "tracklist.txt", "manifest.json", "README.txt"):
                with (folder / name).open("rb") as stream, archive.open(name, "w") as member:
                    while chunk := stream.read(1024 * 1024):
                        if cancelled():
                            raise InterruptedError("Build cancelled.")
                        member.write(chunk)
        # Publish atomically, preserving any previous export at the chosen path.
        if cancelled():
            raise InterruptedError("Build cancelled.")
        output.hardlink_to(package)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--converter", choices=("ffmpeg", "sox", "auto"), default="ffmpeg")
    args = parser.parse_args()
    try:
        project = json.loads(args.project.read_text(encoding="utf-8"))
        for track in project["tracks"]:
            track["file"] = args.project.parent / track["file"]
        manifest = build(project, args.output, args.converter)
    except subprocess.CalledProcessError as error:
        parser.exit(1, f"Conversion failed: {error.stderr.strip()}\n")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Mastering failed: {error}\n")
    for warning in manifest["warnings"]:
        print(warning)
    print(f"{args.output}: {len(manifest['tracks'])} tracks, {manifest['total_sectors']} sectors")


if __name__ == "__main__":
    main()
