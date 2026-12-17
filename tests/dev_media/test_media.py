"""Run with unittest so development media never needs Postgres fixtures."""

import importlib.util
import itertools
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

COMMAND = [sys.executable, "-m", "tools.dev_media"]


def decoded_hashes(path: Path) -> list[bytes]:
    output = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", path, "-f", "framehash", "-"]
    )
    return [
        line.split()[-1] for line in output.splitlines() if not line.startswith(b"#")
    ]


class GeneratorTests(unittest.TestCase):
    def test_missing_executables(self) -> None:
        with TemporaryDirectory() as temp:
            for tool in ("ffmpeg", "ffprobe"):
                result = subprocess.run(
                    COMMAND,
                    check=False,
                    env={**os.environ, "PATH": temp},
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn(f"{tool} is required", result.stderr)
                (Path(temp) / tool).symlink_to(sys.executable)

    @unittest.skipUnless(
        shutil.which("ffmpeg")
        and shutil.which("ffprobe")
        and importlib.util.find_spec("PIL"),
        "requires FFmpeg, ffprobe and Pillow",
    )
    def test_deterministic_media(self) -> None:
        with TemporaryDirectory() as a, TemporaryDirectory() as b:
            for folder in (a, b):
                subprocess.run([*COMMAND, "--output-dir", folder], check=True)
            for filename in ("cut-1.mp4", "cut-2.mp4"):
                path = Path(a) / filename
                self.check_timing(path)
                self.check_visible_digits(path)
                hashes = decoded_hashes(path)
                self.assertEqual(len(hashes), 2700)
                self.assertListEqual(hashes, decoded_hashes(Path(b) / filename))
            (Path(a) / "cut-1.mp4").unlink()
            self.check_timing(Path(a) / "cut-2.mp4")

    def check_timing(self, path: Path) -> None:
        metadata = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-count_frames",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=codec_name,pix_fmt,duration,nb_read_frames,r_frame_rate,avg_frame_rate:frame=pts",
                "-of",
                "json",
                path,
            ]
        )
        decoded = json.loads(metadata)
        stream = decoded["streams"][0]
        self.assertEqual(stream["codec_name"], "h264")
        self.assertEqual(stream["pix_fmt"], "yuv420p")
        self.assertEqual(stream["r_frame_rate"], "30/1")
        self.assertEqual(stream["avg_frame_rate"], "30/1")
        self.assertEqual(float(stream["duration"]), 90)
        self.assertEqual(int(stream["nb_read_frames"]), 2700)
        pts = [frame["pts"] for frame in decoded["frames"]]
        self.assertEqual(
            len({second - first for first, second in itertools.pairwise(pts)}), 1
        )

    def check_visible_digits(self, path: Path) -> None:
        from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageStat

        # Compare each decoded glyph with the expected numeral. A whole-frame
        # comparison would miss a single wrong digit in the timecode.
        data = subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                path,
                "-vf",
                r"select=eq(n\,0)+eq(n\,2190)+eq(n\,2699),crop=768:50:0:0",
                "-fps_mode",
                "passthrough",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "gray",
                "-",
            ]
        )
        frames = Image.frombytes("L", (768, 150), data)
        font = ImageFont.load_default(size=22)
        for row, (tc, counter) in enumerate(
            [("00:00:00:00", "0000"), ("00:01:13:00", "2190"), ("00:01:29:29", "2699")]
        ):
            for x, expected in [(390, tc), (680, counter)]:
                for index, char in enumerate(expected):
                    left, top = x + 16 * index, 50 * row
                    decoded = frames.crop((left, top, left + 16, top + 50))
                    reference = Image.new("L", (16, 50), 22)
                    ImageDraw.Draw(reference).text(
                        (0, 25), char, 255, font, anchor="lm"
                    )
                    rms = ImageStat.Stat(ImageChops.difference(decoded, reference)).rms[
                        0
                    ]
                    self.assertLess(rms, 8, f"{path} {tc} expected {char} at x={left}")
