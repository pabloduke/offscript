"""Generate deterministic development fixtures with no database or app."""

import argparse
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from . import FPS, FRAMES, HEIGHT, WIDTH


def valid(path: Path) -> bool:
    if not path.is_file():
        return False
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_streams",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        check=False,
    )
    if probe.returncode:
        return False
    streams = json.loads(probe.stdout)["streams"]
    return bool(
        streams
        and streams[0].get("nb_frames") == str(FRAMES)
        and streams[0].get("width") == WIDTH
        and streams[0].get("height") == HEIGHT
        and streams[0].get("r_frame_rate") == f"{FPS}/1"
        and streams[0].get("avg_frame_rate") == f"{FPS}/1"
        and streams[0].get("codec_name") == "h264"
        and streams[0].get("pix_fmt") == "yuv420p"
    )


def generate(folder: Path, *, force: bool = False) -> None:
    from .scene import background, render, skyline

    folder.mkdir(parents=True, exist_ok=True)
    for cut in (1, 2):
        path = folder / f"cut-{cut}.mp4"
        if not force and valid(path):
            print(f"Keeping {path}", flush=True)
            continue
        print(f"Generating {path}", flush=True)
        sky = background(night=cut == 2)
        city = skyline() if cut == 2 else None
        with TemporaryDirectory(dir=folder) as tmp:
            partial = Path(tmp) / path.name
            command = [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-s",
                f"{WIDTH}x{HEIGHT}",
                "-r",
                str(FPS),
                "-i",
                "pipe:0",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "18",
                "-threads",
                "2",
                "-g",
                str(FPS),
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(partial),
            ]
            with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
                assert encoder.stdin is not None
                for frame in range(FRAMES):
                    encoder.stdin.write(render(sky, city, frame).tobytes())
            if encoder.returncode or not valid(partial):
                raise RuntimeError(f"Failed to encode {path}")
            partial.replace(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir", type=Path, default=Path(__file__).parent / "output"
    )
    parser.add_argument(
        "--force", action="store_true", help="Regenerate existing clips"
    )
    args = parser.parse_args()
    for command in ("ffmpeg", "ffprobe"):
        if not shutil.which(command):
            parser.error(
                f"{command} is required. Install FFmpeg and ffprobe or use the development media Docker image."
            )
    try:
        generate(args.output_dir, force=args.force)
    except (OSError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
