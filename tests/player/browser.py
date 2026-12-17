"""Opt-in browser contract harness. See README.md for prerequisites."""

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

from imageio_ffmpeg import get_ffmpeg_exe  # type: ignore[import-untyped]
from jinja2 import Environment, FileSystemLoader
from playwright.sync_api import Page, Route, expect, sync_playwright

APP = Path(__file__).resolve().parents[2] / "app"
URL = "http://player.test"
CUT = "/api/v1/cuts/1"


def clip() -> bytes:
    with TemporaryDirectory() as folder:
        output = Path(folder) / "fixture.mp4"
        subprocess.run(
            [
                get_ffmpeg_exe(),
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=160x90:rate=30:duration=90",
                "-c:v",
                "libx264",
                "-movflags",
                "+faststart",
                str(output),
            ],
            check=True,
        )
        return output.read_bytes()


@dataclass
class Fixture:
    media: bytes
    rate: tuple[int, int] = (30, 1)
    posts: list[dict[str, int | str]] = field(default_factory=list)
    fail_save: bool = False
    ranges: int = 0

    def handle(self, route: Route) -> None:
        path = route.request.url.removeprefix(URL)
        if path == "/":
            env = Environment(
                loader=FileSystemLoader(APP / "templates"), autoescape=True
            )
            harness = env.from_string("""
              <!doctype html>
              <meta name="viewport" content="width=device-width,initial-scale=1">
              <link rel="stylesheet" href="/static/player/player.css">
              <script defer src="/static/player/player.js"></script>
              <body style="background:#131416;font:1rem system-ui">
              {% include 'player/player.html' %}
            """)
            route.fulfill(
                content_type="text/html",
                body=harness.render(cut={"id": 1, "title": "Test"}),
            )
        elif path in {"/static/player/player.js", "/static/player/player.css"}:
            route.fulfill(path=APP / path.lstrip("/"))
        elif path == CUT:
            route.fulfill(
                json={
                    "id": 1,
                    "title": "Test",
                    "fps_num": self.rate[0],
                    "fps_den": self.rate[1],
                    "total_frames": 2700,
                    "media_url": CUT + "/media",
                }
            )
        elif path == CUT + "/media":
            size = len(self.media)
            headers = {"Accept-Ranges": "bytes"}
            span = route.request.headers.get("range")
            if not span:
                route.fulfill(
                    content_type="video/mp4", body=self.media, headers=headers
                )
                return
            self.ranges += 1
            start, stop = span.removeprefix("bytes=").split("-")
            lo = int(start) if start else size - int(stop)
            hi = min(int(stop), size - 1) if start and stop else size - 1
            headers["Content-Range"] = f"bytes {lo}-{hi}/{size}"
            route.fulfill(
                status=206,
                content_type="video/mp4",
                headers=headers,
                body=self.media[lo : hi + 1],
            )
        elif path == CUT + "/notes" and route.request.method == "GET":
            route.fulfill(
                json=[
                    {
                        "id": 1,
                        "cut_id": 1,
                        "at_frame": 2400,
                        "status": "resolved",
                        "body": "Existing",
                    }
                ]
            )
        elif path == CUT + "/notes" and route.request.method == "POST":
            payload = route.request.post_data_json
            assert isinstance(payload, dict)
            self.posts.append(payload)
            if self.fail_save:
                route.fulfill(status=503)
                return
            route.fulfill(
                status=201,
                json={
                    "id": len(self.posts) + 1,
                    "cut_id": 1,
                    "status": "open",
                    **self.posts[-1],
                },
            )
        else:
            route.fulfill(status=404)


def exercise(page: Page, fixture: Fixture) -> None:
    page.route("**/*", fixture.handle)
    page.goto(URL)
    video = page.locator("video")
    note = page.get_by_role("textbox", name="New note")
    save = page.get_by_role("button", name="Save note")
    pin = page.locator("[data-pin]")
    expect(note).to_be_enabled()
    expect(page.locator("[data-notes]")).to_contain_text("Resolved")
    assert fixture.ranges > 0

    def seek(seconds: float) -> None:
        video.evaluate("(v,t) => {v.pause(); v.currentTime = t}", seconds)
        page.wait_for_function("!document.querySelector('video').seeking")
        assert abs(video.evaluate("v => v.currentTime") - seconds) < 0.001

    seek(83)
    note.focus()
    seek(73)
    note.fill("Tighten")
    expect(pin).to_have_attribute("data-frame", "2190")
    video.evaluate("v => { v.playbackRate = 4; return v.play() }")
    page.wait_for_function("document.querySelector('video').currentTime > 73.1")
    note.press("End")
    note.press_sequentially(" this pause.")
    page.wait_for_function("document.querySelector('video').currentTime >= 80")
    video.evaluate("v => v.pause()")
    assert int(video.evaluate("v => v.currentTime")) == 80
    save.click()
    expect(note).to_have_value("")
    assert fixture.posts == [{"body": "Tighten this pause.", "at_frame": 2190}]
    first = page.locator("[data-note-id]").first
    expect(first).to_have_attribute("data-note-id", "2")
    first.click()
    page.wait_for_function("!document.querySelector('video').seeking")
    assert video.evaluate("v => v.paused && v.currentTime === 73")

    note.fill("   ")
    expect(save).to_be_disabled()
    note.clear()
    seek(0)
    fixture.fail_save = True
    note.fill("Start")
    save.click()
    expect(page.locator("[data-save-error]")).to_contain_text("Try again")
    expect(note).to_have_value("Start")
    expect(pin).to_have_attribute("data-frame", "0")
    seek(89.99)
    fixture.fail_save = False
    save.click()
    expect(note).to_have_value("")
    assert fixture.posts[-2] == fixture.posts[-1] == {"body": "Start", "at_frame": 0}
    note.fill("Last")
    save.click()
    expect(note).to_have_value("")
    assert fixture.posts[-1]["at_frame"] == 2699

    fixture.rate = (30000, 1001)
    page.set_viewport_size({"width": 390, "height": 800})
    page.reload()
    expect(note).to_be_enabled()
    seek(73)
    note.fill("Fractional")
    save.click()
    expect(note).to_have_value("")
    assert fixture.posts[-1]["at_frame"] == 2187
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def main() -> None:
    fixture = Fixture(clip())
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel=os.getenv("PLAYER_BROWSER", "chrome")
        )
        page = browser.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        exercise(page, fixture)
        assert not errors, errors
        browser.close()
    print(
        "PASS: seekable playback, frame capture, note jumps, retry, boundaries and fractional fps"
    )


if __name__ == "__main__":
    main()
