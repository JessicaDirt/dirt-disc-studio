# SPDX-FileCopyrightText: 2026 Dirt Disc Studio contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Input options for reading a local music file with FFmpeg or FFprobe."""

DEMUXERS = {
    ".mp3": "mp3", ".flac": "flac", ".wav": "wav", ".ogg": "ogg",
    ".opus": "ogg", ".m4a": "mov", ".aac": "aac", ".wma": "asf",
    ".aif": "aiff", ".aiff": "aiff", ".alac": "mov",
}


def input_options(path):
    demuxer = DEMUXERS.get(path.suffix.lower())
    return ["-protocol_whitelist", "file", *(["-f", demuxer] if demuxer else [])]
