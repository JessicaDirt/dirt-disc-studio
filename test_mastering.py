# SPDX-FileCopyrightText: 2026 Dirt Disc Studio contributors
# SPDX-License-Identifier: GPL-3.0-or-later

import ctypes
import ctypes.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from zipfile import ZipFile
from unittest.mock import patch

from demo import demo, fixture
from mastering import SECTOR_BYTES, build


class MasteringTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.converter = next((tool for tool in ("ffmpeg", "sox")
                               if shutil.which(os.environ.get(tool.upper(), tool))), None)
        if self.converter is None:
            self.skipTest("FFmpeg or SoX required")

    def export(self, gap):
        output = self.folder / "demo.zip"
        manifest = demo(output, self.converter, gap)
        with ZipFile(output) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(len(archive.namelist()), 6)
            archive.extractall(self.folder)
        self.assertEqual(manifest, json.loads((self.folder / "manifest.json").read_text()))
        return manifest

    def test_pcm_and_track_boundaries(self):
        for gap in (0, 150, 225):
            with self.subTest(gap=gap):
                manifest = self.export(gap)
                with wave.open(str(self.folder / "disc.wav"), "rb") as audio:
                    self.assertEqual((audio.getframerate(), audio.getsampwidth(), audio.getnchannels()),
                                     (44100, 2, 2))
                    self.assertEqual(audio.getnframes(), manifest["total_sectors"] * 588)
                    pcm = audio.readframes(audio.getnframes())
                previous_end = 0
                for track in manifest["tracks"]:
                    index = track["index01_sector"]
                    self.assertEqual(index - previous_end, gap if previous_end else 0)
                    self.assertEqual(pcm[previous_end * SECTOR_BYTES:index * SECTOR_BYTES],
                                     bytes((index - previous_end) * SECTOR_BYTES))
                    self.assertTrue(any(pcm[index * SECTOR_BYTES:(index + 1) * SECTOR_BYTES]))
                    previous_end = index + track["audio_sectors"]
                self.assertEqual(previous_end * SECTOR_BYTES, len(pcm))
                (self.folder / "demo.zip").unlink()

    @unittest.skipUnless(shutil.which("cdrdao"), "cdrdao required")
    def test_cdrdao_reads_every_sector(self):
        manifest = self.export(150)
        for command in ("show-toc", "read-test"):
            result = subprocess.run(["cdrdao", command, "disc.toc"], cwd=self.folder,
                                    capture_output=True, text=True, check=True)
            combined = result.stdout + result.stderr
            if command == "show-toc":
                starts = [int(sector) for sector in re.findall(r"START\s+\S+\(\s*(\d+)\)", combined)]
                self.assertEqual(starts, [track["index01_sector"] for track in manifest["tracks"]])
            else:
                self.assertIn(f"Read {manifest['total_sectors']} blocks.", combined)

    @unittest.skipUnless(ctypes.util.find_library("cue"), "libcue required")
    def test_cue_parser_reads_track_starts(self):
        manifest = self.export(150)
        library = ctypes.CDLL(ctypes.util.find_library("cue"))
        library.cue_parse_string.argtypes = [ctypes.c_char_p]
        library.cue_parse_string.restype = ctypes.c_void_p
        library.cd_get_ntrack.argtypes = [ctypes.c_void_p]
        library.cd_get_track.argtypes = [ctypes.c_void_p, ctypes.c_int]
        library.cd_get_track.restype = ctypes.c_void_p
        library.track_get_start.argtypes = [ctypes.c_void_p]
        library.track_get_start.restype = ctypes.c_long
        library.cd_delete.argtypes = [ctypes.c_void_p]
        cd = library.cue_parse_string((self.folder / "disc.cue").read_bytes())
        self.assertTrue(cd)
        self.addCleanup(library.cd_delete, cd)
        self.assertEqual(library.cd_get_ntrack(cd), 3)
        for track in manifest["tracks"]:
            parsed = library.cd_get_track(cd, track["number"])
            self.assertTrue(parsed)
            self.assertEqual(library.track_get_start(parsed), track["index01_sector"])

    @unittest.skipUnless(shutil.which(os.environ.get("FFMPEG", "ffmpeg")), "FFmpeg required")
    def test_ffmpeg_mastering(self):
        manifest = demo(self.folder / "ffmpeg.zip", "ffmpeg")
        self.assertEqual(len(manifest["tracks"]), 3)
        self.assertTrue(all(track["converter"] == "ffmpeg" for track in manifest["tracks"]))

    def test_exact_capacity_rejects_one_sector_over(self):
        source = self.folder / "source.wav"
        source.touch()
        for minutes in (74, 80):
            def oversized(_source, raw, *_):
                with raw.open("wb") as stream:
                    stream.truncate((minutes * 60 * 75 + 1) * SECTOR_BYTES)

            output = self.folder / "too-long.zip"
            with patch("mastering.convert", oversized):
                with self.assertRaisesRegex(ValueError, f"{minutes}-minute capacity"):
                    build({"title": "Capacity", "artist": "Test", "capacity_minutes": minutes,
                           "tracks": [{"file": source}]}, output, self.converter)
            self.assertFalse(output.exists())
            self.assertFalse(list(self.folder.glob(".master-*")))

    def test_text_and_export_collision(self):
        source = self.folder / "unusual name.wav"
        fixture(source, 22050, 220, 300)
        project = {"title": 'Héllo "world"', "artist": "Studio", "tracks": [{"file": source}]}
        output = self.folder / "test.zip"
        manifest = build(project, output, self.converter)
        self.assertEqual(manifest["title"], project["title"])
        self.assertTrue(manifest["warnings"])
        self.assertEqual(manifest["total_sectors"], 300)
        with ZipFile(output) as archive:
            self.assertIn(rb'TITLE "H\351llo \042world\042"', archive.read("disc.toc"))
            self.assertIn(b'TITLE "H?llo \'world\'"', archive.read("disc.cue"))
        with self.assertRaises(FileExistsError):
            build(project, output, self.converter)
        self.assertTrue(output.is_file())


if __name__ == "__main__":
    unittest.main()
