# Development video fixtures

Run from the repository root. The generator needs Python 3.13, Pillow, FFmpeg
with libx264 and ffprobe. It runs independently of FastAPI, the database and
the seed step. On a machine with FFmpeg and ffprobe on PATH, use uv.

```sh
uv run --with pillow==13.0.0 python -m tools.dev_media
```

The default output directory is `tools/dev_media/output/`, ignored by Git.
Use `--output-dir PATH` to change it and `--force` to replace cached clips.
The generator checks the stream metadata on subsequent runs and regenerates
missing or invalid files. Each completed MP4 is moved into place atomically.

| Development cut | Output | Scene |
|---|---|---|
| 1 · After the Rain | `cut-1.mp4` | Gulls over water at sunset |
| 2 · Night Train | `cut-2.mp4` | Passing city lights |

Each clip is a silent, seekable H.264 MP4, 768 × 432, with 2,700 frames
at 30/1 fps (90 seconds). Frame numbers are zero-based. The top strip
shows hours, minutes, seconds, frames and the absolute frame number.

## Docker alternative

Docker packages the media toolchain. Run as your host user for a bind mount.

```sh
docker build -t offscript-dev-media tools/dev_media
mkdir -p tools/dev_media/output
docker run --rm --user "$(id -u):$(id -g)" \
  -v "$PWD/tools/dev_media/output:/output" offscript-dev-media
```

## Verification

Use the Docker image above or run the same tests locally.

```sh
docker run --rm -v "$PWD/tests/dev_media:/tests:ro" offscript-dev-media \
  python -m unittest discover -v -s /tests
uv run --with pillow==13.0.0 python -m unittest discover -v -s tests/dev_media
```

The full test requires FFmpeg and ffprobe. It generates both clips twice in
temporary directories, checks each decoded frame hash across runs using the
same toolchain, verifies timing and checks the visible digits at frames
0, 2190 and 2699. Different encoder or font versions may change frame hashes.
