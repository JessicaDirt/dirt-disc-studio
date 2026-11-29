# SPDX-FileCopyrightText: 2026 Dirt Disc Studio contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Generate three synthetic sources and master the sample export."""

import argparse
import math
import struct
import tempfile
import wave
from pathlib import Path

from mastering import build


def fixture(path, rate, frequency, frames):
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        audio.writeframes(b"".join(
            struct.pack("<h", round(4000 * math.sin(math.tau * frequency * frame / rate)))
            for frame in range(frames)
        ))


def demo(output, converter, gap=150):
    with tempfile.TemporaryDirectory() as temp:
        tracks = []
        for number, (rate, frequency) in enumerate(((22050, 220), (32000, 330), (48000, 440)), 1):
            path = Path(temp) / f"{number} — tone.wav"
            fixture(path, rate, frequency, rate * 4 + 301)
            tracks.append({"file": path, "title": f"Tone {number} ({frequency} Hz)"})
        return build({"title": "Dirt Disc Studio Demo", "artist": "Dirt Disc Studio",
                      "gap_sectors": gap, "tracks": tracks}, output, converter)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--converter", choices=("ffmpeg", "sox"), default="ffmpeg")
    args = parser.parse_args()
    manifest = demo(args.output, args.converter)
    print(f"{args.output}: {manifest['total_sectors']} sectors")
