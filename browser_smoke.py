# SPDX-FileCopyrightText: 2026 Dirt Disc Studio contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise a running test instance with Playwright and a generated fixture library."""

import argparse
import json
import re
import time
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright


def wait_for_audio(page, position):
    audio = page.locator("audio")
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if audio.evaluate("(audio) => audio.currentTime") >= position:
            return
        time.sleep(.05)
    raise AssertionError(f"Audio did not reach {position} seconds.")


def smoke(url, executable):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=executable)
        page = browser.new_page(accept_downloads=True, viewport={"width": 1280, "height": 900})
        failures = []
        page.on("pageerror", lambda error: failures.append(str(error)))
        page.goto(url)
        page.get_by_role("button", name="Rescan").click()
        expect(page.locator("#stats")).to_contain_text("3 tracks", timeout=15000)
        page.get_by_role("searchbox").fill("tone-2")
        expect(page.locator("#library li")).to_have_count(1)
        page.get_by_role("button", name="Play", exact=True).click()
        wait_for_audio(page, .1)
        page.locator("audio").evaluate("(audio) => { audio.currentTime = 2; }")
        wait_for_audio(page, 2)
        page.get_by_role("searchbox").clear()
        expect(page.locator("#library li")).to_have_count(3)
        for item in page.locator("#library input").all():
            item.check()
        page.get_by_role("button", name="Add selected").click()
        expect(page.locator("#compilation li")).to_have_count(3)
        page.locator("#compilation .handle").nth(2).drag_to(page.locator("#compilation li").first)
        expect(page.locator("#compilation li").first).to_contain_text("tone-3")
        page.get_by_label("Disc title").fill("Browser smoke")
        page.get_by_label("Disc artist").fill("Test fixtures")
        page.locator("#compilation summary").first.click()
        page.locator("#compilation li").first.get_by_label("Track title").fill("Moved first")
        page.get_by_role("button", name="Save project").click()
        expect(page.locator("#notice")).to_have_text("Project saved.")
        page.reload()
        page.get_by_label("Saved projects").select_option(label="Browser smoke")
        page.get_by_role("button", name="Load", exact=True).click()
        expect(page.locator("#compilation li").first).to_contain_text("Moved first")
        page.get_by_role("button", name="Build CD").click()
        link = page.get_by_role("link", name="Download ZIP").first
        expect(link).to_be_visible(timeout=20000)
        with page.expect_download() as event:
            link.click()
        download = event.value
        assert re.fullmatch(r"Browser-smoke\.zip", download.suggested_filename), download.suggested_filename
        with ZipFile(download.path()) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["title"] == "Browser smoke", manifest
            assert [track["title"] for track in manifest["tracks"]] == ["Moved first", "tone-1", "tone-2"], manifest
        page.get_by_label("Disc type").select_option("mp3")
        expect(page.locator("#capacity-text")).to_contain_text("MiB")
        expect(page.get_by_label("Gap (seconds)")).to_be_hidden()
        page.get_by_label("Disc title").fill("Browser MP3 smoke")
        page.get_by_role("button", name="Build MP3 ISO").click()
        iso = page.get_by_role("link", name="Download ISO").first
        expect(iso).to_be_visible(timeout=20000)
        with page.expect_download() as iso_event:
            iso.click()
        assert iso_event.value.suggested_filename == "Browser-MP3-smoke.iso"
        with open(iso_event.value.path(), "rb") as image:
            image.seek(16 * 2048 + 1)
            assert image.read(5) == b"CD001"
        page.get_by_label("Disc type").select_option("cassette")
        page.get_by_label("Tape length").select_option("60")
        expect(page.locator("#capacity-text")).to_contain_text("30:00 per side")
        page.get_by_label("Insert 3 seconds of silence between songs").uncheck()
        page.get_by_label("Normalize track loudness").check()
        page.get_by_label("Side layout").select_option("fill_a")
        expect(page.locator("#capacity-text")).to_contain_text("Side B 0:00")
        page.get_by_label("Disc title").fill("Browser cassette smoke")
        page.get_by_role("button", name="Build cassette").click()
        tape = page.get_by_role("link", name="Download side WAVs").first
        expect(tape).to_be_visible(timeout=20000)
        with page.expect_download() as tape_event:
            tape.click()
        with ZipFile(tape_event.value.path()) as archive:
            assert {"Side-A.wav", "Side-B.wav"}.issubset(archive.namelist())
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["cassette_minutes"] == 60 and manifest["normalized"] and not manifest["gap_seconds"]
            assert manifest["cassette_layout"] == "fill_a" and manifest["side_tracks"][1] == []
        tape_row = page.locator("#jobs li").filter(has_text="Browser-cassette-smoke.zip")
        page.once("dialog", lambda dialog: dialog.accept())
        tape_row.get_by_role("button", name="Delete export").click()
        expect(tape_row).to_contain_text("Export deleted")
        expect(tape_row.get_by_role("link")).to_have_count(0)
        expect(page.get_by_label("Saved projects")).to_have_value(
            page.get_by_label("Saved projects").locator("option", has_text="Browser cassette smoke").get_attribute("value")
        )
        # Delete a disposable saved project while leaving the original project intact.
        projects = page.get_by_label("Saved projects")
        page.get_by_role("button", name="Duplicate project").click()
        expect(projects.locator("option", has_text="Browser cassette smoke (copy)")).to_have_count(1)
        page.once("dialog", lambda dialog: dialog.accept())
        page.get_by_role("button", name="Delete saved project").click()
        expect(page.locator("#notice")).to_contain_text("Saved project deleted")
        expect(projects.locator("option", has_text="Browser cassette smoke (copy)")).to_have_count(0)
        expect(projects.locator("option", has_text="Browser cassette smoke")).to_have_count(1)
        expect(page.get_by_role("link", name="Download ISO")).to_be_visible()
        page.set_viewport_size({"width": 390, "height": 844})
        overflow = page.evaluate("""() => [...document.querySelectorAll('body *')]
           .filter(el => el.getBoundingClientRect().right > innerWidth + 1)
           .map(el => [el.tagName, el.id, el.className, el.getBoundingClientRect().right])""")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), overflow
        assert not failures, failures
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8787")
    parser.add_argument("--browser")
    args = parser.parse_args()
    smoke(args.url, args.browser)
    print("Browser smoke passed.")
