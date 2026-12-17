# Standalone player contract

From the project root with uv and Google Chrome installed, run

```sh
uv run --locked --with playwright --with imageio-ffmpeg python tests/player/browser.py
uv run --locked --with playwright --with imageio-ffmpeg python -m mypy tests/player/browser.py
uv run ruff check tests/player
```

The harness renders the Jinja partial in headless Chrome. It generates a temporary
90-second MP4, intercepts the metadata, media range and notes requests, and checks
timing, seeking, failed saves, retries and mobile width. It runs independently
of Compose, the database and the generated development clips.

To embed the player, link `/static/player/player.css`, load
`/static/player/player.js` once with `defer`, and use
`{% include "player/player.html" %}` with `cut.id` and `cut.title`.
The player emits bubbling `notes:loaded` and `note:saved` events. Their
`detail` values are the initial array of notes and the saved note, respectively.
