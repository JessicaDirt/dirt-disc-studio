# SPDX-FileCopyrightText: 2026 Dirt Disc Studio contributors
# SPDX-License-Identifier: GPL-3.0-or-later

import hashlib
import io
import json

import shutil
import subprocess
import tempfile
import time
import unittest
import wave
from pathlib import Path
from zipfile import ZipFile
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import create_app
from cassette import RATE, split_sides
from demo import fixture
from library import FFMPEG, FFPROBE


class StudioTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.music = self.root / "music"
        self.music.mkdir()
        self.source = self.music / "Café — test.wav"
        fixture(self.source, 22050, 220, 100000)
        self.original = hashlib.sha256(self.source.read_bytes()).hexdigest()

    def client(self):
        return TestClient(create_app(self.root / "config", self.root / "output",
                                     self.root / "cache", [self.music], allowed_hosts=["testserver"]))

    def wait_until(self, path, predicate, client):
        for _ in range(200):
            result = client.get(path).json()
            if predicate(result):
                return result
            time.sleep(.05)
        self.fail(f"{path} did not reach expected state: {result}")

    def scan(self, client):
        self.assertEqual(client.post("/api/scan").status_code, 202)
        return self.wait_until("/api/scan", lambda result: not result["running"], client)

    def project(self, client):
        item = client.get("/api/tracks").json()["items"][0]
        track = {"id": item["id"], "fingerprint": item["fingerprint"], "title": "First",
                 "artist": "The Artist", "composer": "Composer", "songwriter": "Writer",
                 "isrc": "USABC2612345"}
        result = client.post("/api/projects", json={"title": "Café disc", "gap_sectors": 75,
                             "tracks": [dict(track, title="Second"), track]})
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()["id"], item

    def test_rejects_untrusted_hosts_and_cross_origin_writes(self):
        with self.client() as client:
            self.assertEqual(client.get("/health", headers={"Host": "another.example"}).status_code, 400)
            self.assertEqual(client.post("/api/scan", headers={"Origin": "https://another.example"}).status_code, 403)
            self.assertEqual(client.post("/api/scan", headers={"Sec-Fetch-Site": "cross-site"}).status_code, 403)
            self.assertEqual(client.post("/api/scan", headers={"Content-Length": "6000000"}).status_code, 413)

    def test_rejects_writable_storage_overlapping_music(self):
        for path in (self.music, self.music / "exports", self.music.parent):
            with self.assertRaisesRegex(ValueError, "must be separate"):
                create_app(self.root / "config", path, self.root / "cache", [self.music])

    def test_scan_seek_build_download_restart_and_changed_source(self):
        with self.client() as client:
            self.assertEqual(client.get("/health").json(), {"status": "ok"})
            self.assertIn("Dirt Disc Studio", client.get("/").text)
            external = self.root / "outside.wav"
            shutil.copyfile(self.source, external)
            (self.music / "link.wav").symlink_to(external)
            scan = self.scan(client)
            self.assertEqual((scan["tracks"], scan["error_count"], scan["changed"]), (1, 1, 1))
            self.assertEqual(self.scan(client)["changed"], 0)
            self.assertEqual(client.get("/api/tracks", params={"q": "Café"}).json()["total"], 1)
            project, item = self.project(client)
            self.assertEqual(item["title"], self.source.stem)
            self.assertEqual(item["sample_rate"], 22050)
            audio = client.get(f"/api/tracks/{item['id']}/audio", headers={"Range": "bytes=0-15"})
            self.assertEqual((audio.status_code, len(audio.content)), (206, 16))
            self.assertTrue(audio.content.startswith(b"RIFF"))
            response = client.post(f"/api/projects/{project}/build")
            self.assertEqual(response.status_code, 202, response.text)
            job_id = response.json()["id"]
            job = self.wait_until("/api/jobs/" + job_id,
                                  lambda job: job["status"] not in {"queued", "running"}, client)
            self.assertEqual(job["status"], "completed", job)
            downloaded = client.get(job["download"])
            self.assertEqual(downloaded.status_code, 200)
            with ZipFile(io.BytesIO(downloaded.content)) as archive:
                manifest = json.loads(archive.read("manifest.json"))
                self.assertEqual([track["title"] for track in manifest["tracks"]], ["Second", "First"])
                self.assertIn(b'COMPOSER "Composer"', archive.read("disc.toc"))
                self.assertIn(b'ISRC "USABC2612345"', archive.read("disc.toc"))
                self.assertEqual(manifest["tracks"][1]["pregap_sectors"], 75)
            self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), self.original)
        with self.client() as client:
            self.assertEqual(client.get(f"/api/projects/{project}").json()["title"], "Café disc")
            self.assertEqual(client.get(job["download"]).content, downloaded.content)
            fixture(self.source, 22050, 330, 111000)
            self.scan(client)
            attempt = client.post(f"/api/projects/{project}/build").json()
            failure = self.wait_until("/api/jobs/" + attempt["id"], lambda job: job["status"] == "failed", client)
            self.assertIn("changed", failure["error"])
            self.assertEqual(client.post("/api/jobs/" + failure["id"] + "/retry").status_code, 202)

    def test_cancel_and_missing_sources(self):
        from threading import Event

        started = Event()

        def slow_build(*args, cancelled, **kwargs):
            started.set()
            for _ in range(200):
                if cancelled():
                    raise InterruptedError("Build cancelled.")
                time.sleep(.01)
            raise AssertionError("Cancellation did not reach the mastering engine.")

        with self.client() as client:
            self.scan(client)
            project, _ = self.project(client)
            with patch("app.build", slow_build):
                job = client.post(f"/api/projects/{project}/build").json()
                self.assertTrue(started.wait(5))
                self.assertEqual(client.post(f"/api/jobs/{job['id']}/cancel").status_code, 202)
                self.wait_until(f"/api/jobs/{job['id']}", lambda row: row["status"] == "cancelled", client)
            self.assertEqual(list((self.root / "output").iterdir()), [])
            self.source.unlink()
            retry = client.post(f"/api/jobs/{job['id']}/retry").json()
            failure = self.wait_until(f"/api/jobs/{retry['id']}", lambda row: row["status"] == "failed", client)
            self.assertIn("unavailable", failure["error"])

    def test_cassette_balances_without_reordering_and_rejects_overflow(self):
        self.assertEqual(split_sides([11, 5, 10, 7], 40, 3), (2, 19, 20))
        self.assertEqual(split_sides([11], 12, 3), (1, 11, 0))
        self.assertEqual(split_sides([11, 5, 10, 7], 27, 3, "fill_a"), (2, 19, 20))
        self.assertEqual(split_sides([11, 5, 10, 7], 33, 3, "fill_a"), (3, 32, 7))
        self.assertEqual(split_sides([11, 5], 20, 3, "fill_a"), (2, 19, 0))
        with self.assertRaises(ValueError):
            split_sides([7, 8, 7], 15, 3)

    @unittest.skipUnless(shutil.which(FFMPEG), "FFmpeg required")
    def test_cassette_exports_balanced_sides_with_gap_and_normalization(self):
        from array import array

        with self.client() as client:
            self.scan(client)
            item = client.get("/api/tracks").json()["items"][0]
            tracks = [{"id": item["id"], "fingerprint": item["fingerprint"], "title": str(number)}
                      for number in (1, 2, 3)]
            for normalize, gap in ((False, True), (True, False)):
                response = client.post("/api/projects", json={"title": "Tape test", "disc_format": "cassette",
                    "cassette_minutes": 60, "cassette_gap": gap, "normalize": normalize, "tracks": tracks})
                self.assertEqual(response.status_code, 201, response.text)
                result = client.post(f"/api/projects/{response.json()['id']}/build")
                self.assertEqual(result.status_code, 202, result.text)
                job = self.wait_until("/api/jobs/" + result.json()["id"],
                                      lambda row: row["status"] not in {"queued", "running"}, client)
                self.assertEqual(job["status"], "completed", job)
                with ZipFile(io.BytesIO(client.get(job["download"]).content)) as archive:
                    manifest = json.loads(archive.read("manifest.json"))
                    self.assertEqual(manifest["side_tracks"], [["1"], ["2", "3"]])
                    self.assertEqual(manifest["normalized"], normalize)
                    with wave.open(io.BytesIO(archive.read("Side-A.wav"))) as side_a:
                        self.assertEqual((side_a.getframerate(), side_a.getnchannels(), side_a.getsampwidth()),
                                         (RATE, 2, 2))
                        samples = array("h", side_a.readframes(side_a.getnframes()))
                        peak = max(map(abs, samples))
                    with wave.open(io.BytesIO(archive.read("Side-B.wav"))) as side_b:
                        frames = round(job["side_seconds"][0] * RATE)
                        self.assertEqual(side_b.getnframes(), 2 * frames + (3 * RATE if gap else 0))
                        if gap:
                            side_b.setpos(frames)
                            self.assertEqual(side_b.readframes(3 * RATE), bytes(3 * RATE * 4))
                if normalize:
                    self.assertGreater(peak, original_peak)
                else:
                    original_peak = peak

    @unittest.skipUnless(shutil.which(FFMPEG) and shutil.which("isoinfo") and shutil.which("xorriso"),
                         "FFmpeg, xorriso and isoinfo required")
    def test_mp3_iso_copies_existing_mp3_and_encodes_other_sources(self):
        from mutagen.mp3 import MP3

        source_mp3 = self.music / "Tagged.mp3"
        subprocess.run([FFMPEG, "-v", "error", "-i", str(self.source), "-b:a", "128k",
                        "-metadata", "artist=Artist / One", "-metadata", "album=First Album",
                        str(source_mp3)], check=True)
        original = source_mp3.read_bytes()
        with self.client() as client:
            self.assertEqual(self.scan(client)["tracks"], 2)
            items = sorted(client.get("/api/tracks").json()["items"], key=lambda item: item["format"])
            tracks = [{"id": item["id"], "fingerprint": item["fingerprint"],
                       "title": "Copied" if item["format"] == "MP3" else "Encoded"}
                      for item in items]
            result = client.post("/api/projects", json={"title": "MP3 test", "disc_format": "mp3",
                                                        "capacity_mib": 650, "tracks": tracks})
            self.assertEqual(result.status_code, 201, result.text)
            project = result.json()["id"]
            result = client.post(f"/api/projects/{project}/build")
            self.assertEqual(result.status_code, 202, result.text)
            job_id = result.json()["id"]
            job = self.wait_until(f"/api/jobs/{job_id}",
                                  lambda job: job["status"] not in {"queued", "running"}, client)
            self.assertEqual(job["status"], "completed", job)
            response = client.get(job["download"])
            self.assertEqual(response.headers["content-type"], "application/x-iso9660-image")
            self.assertIn(".iso", response.headers["content-disposition"])
            self.assertEqual(job["size_bytes"], len(response.content))
            image = self.root / "check.iso"
            image.write_bytes(response.content)
            command = ["isoinfo", "-J", "-i", str(image)]
            entries = subprocess.check_output([*command, "-f"], text=True).splitlines()
            paths = [path for path in entries if path.endswith(".mp3")]
            self.assertCountEqual(paths, ["/Artist _ One/First Album/001 - Copied.mp3",
                                          "/Unknown Artist/Unknown Album/002 - Encoded.mp3"])
            copied = subprocess.check_output([*command, "-x", next(path for path in paths if "Copied" in path)])
            self.assertEqual(copied, original)
            encoded = subprocess.check_output([*command, "-x",
                                               next(path for path in paths if "Encoded" in path)])
            self.assertEqual(MP3(io.BytesIO(encoded)).info.bitrate, 320000)
        with self.client() as client:
            self.assertEqual(client.get(f"/api/projects/{project}").json()["disc_format"], "mp3")
            self.assertEqual(client.get(job["download"]).content, image.read_bytes())
            export = self.root / "output" / (job_id + ".iso")
            export.unlink()
            export.symlink_to(source_mp3)
            self.assertEqual(client.get(job["download"]).status_code, 404)
            self.assertEqual(client.delete(job["download"]).status_code, 409)
            self.assertEqual(source_mp3.read_bytes(), original)
            export.unlink()
            export.write_bytes(image.read_bytes())
            self.assertEqual(client.get("/api/jobs?limit=1&offset=1").json(), [])
            self.assertEqual(client.delete(job["download"]).status_code, 204)
            self.assertEqual(client.delete(job["download"]).status_code, 204)
            self.assertEqual(client.get(job["download"]).status_code, 404)
            self.assertFalse((self.root / "output" / (job_id + ".iso")).exists())
            history = client.get(f"/api/jobs/{job_id}").json()
            self.assertEqual((history["status"], history["stage"]), ("completed", "Export deleted"))
            self.assertNotIn("download", history)
            self.assertEqual(client.get(f"/api/projects/{project}").status_code, 200)
            self.assertEqual(source_mp3.read_bytes(), original)

    @unittest.skipUnless(shutil.which(FFMPEG) and shutil.which(FFPROBE), "FFmpeg and FFprobe required")
    def test_ffmpeg_format_probe_and_preview_cache(self):
        formats = {
            "mp3": "libmp3lame", "flac": "flac", "ogg": "libvorbis",
            "opus": "libopus", "m4a": "alac", "aac": "aac",
            "wma": "wmav2", "aiff": "pcm_s16be",
        }
        for extension, codec in formats.items():
            command = [FFMPEG, "-v", "error", "-i", str(self.source), "-c:a", codec,
                       "-metadata", f"title={extension.upper()} source",
                       str(self.music / f"{extension.upper()} source.{extension}")]
            subprocess.run(command, check=True)
        with self.client() as client:
            self.assertEqual(self.scan(client)["tracks"], 1 + len(formats))
            item = client.get("/api/tracks?q=WMA").json()["items"][0]
            self.assertGreater(item["duration"], 4)
            result = client.get(f"/api/tracks/{item['id']}/audio", headers={"Range": "bytes=100-199"})
            self.assertEqual((result.status_code, len(result.content)), (206, 100))
            self.assertEqual(result.headers["content-type"], "audio/mpeg")
            cache = self.root / "cache"
            self.assertEqual(len(list(cache.glob("*.mp3"))), 1)
            self.assertEqual(client.delete("/api/cache").status_code, 200)
            self.assertFalse(list(cache.glob("*.mp3")))


if __name__ == "__main__":
    unittest.main()
