# Off Script

For a private copy of an existing episode, follow the [local pilot guide](PILOT.md).
The following instructions run the synthetic development environment.

Review two short videos, pin notes to exact frames, and follow revisions as
they move through a queue. With Docker and Compose v2 or newer running, start
the development stack from the repository root.

```sh
docker compose up --build
```

Open [Off Script](http://localhost:8000) once the app starts. The first run builds
the images and generates two clips. Later runs reuse the media and database
volumes. The app serves [HTMX 2.0.8](https://github.com/bigskysoftware/htmx/tree/v2.0.8)
from `app/static` alongside its license. No frontend build or host FFmpeg is needed.

## Try a review

1. Open **After the Rain** or **Night Train**. Each clip runs for 90 seconds at
   30 fps. The video shows both the timecode and the zero-based frame number.
2. Pause at 1:13 and start typing. Continue playing and save at 1:20. The note
   keeps frame 2190. Click it to jump back. Notes appear in frame order.
3. **Submit notes** sends all open notes on this cut that have never been assigned
   to this chain. Add and submit another note while the first request runs.
   The queue updates every second. The second job uses the first draft as input.
4. Follow **View draft** and then **View original**. The development worker
   simulates editing. Each draft has its own ID, notes and media version but
   plays the original file. No AI, rendering service or GPU is involved.
5. **Cancel** skips one request. **Cancel all** stops pending and active work
   across all drafts of that video. The other video continues. Submitted notes
   remain open, including notes on canceled requests.

## How Compose starts the services

Compose automatically merges [compose.yaml](compose.yaml) and
[compose.override.yaml](compose.override.yaml). Inspect the result or follow a run
from another terminal.

```sh
docker compose config
docker compose ps -a
docker compose logs flyway seed media worker
```

- **db** starts PostgreSQL 17 using the persistent `devdata` volume.
  The TCP health check waits through the temporary socket-only startup server.
- **flyway** waits for a healthy database and applies pending versions from
  `db/migrations`. V2 preserves existing integer IDs and backfills V1 timing.
  Add a new migration for later changes. Leave applied files intact.
- **seed** runs only after Flyway succeeds. The first run records a marker in
  `dev_seeds` and inserts two development cuts into an empty table. Edits and
  deletions survive ordinary restarts.
- **media** runs independently. The [Python generator](tools/dev_media/README.md)
  writes `cut-1.mp4` and `cut-2.mp4` to the development-only `clips` volume.
- **app** waits for migration, seeding and media generation to succeed. It
  mounts the clips read-only. Only the app publishes a port, on loopback.
- **worker** starts after seeding. It uses one PostgreSQL session lock to
  coordinate development scheduling. Videos can run concurrently, with one
  active request per chain. After a restart the scheduler recovers interrupted
  work and rejects results from previous attempts.

Flyway, seed and media should show `Exited (0)`. To simulate a first-attempt
failure on request 3, use the following command in a fresh development project.
The delay is in seconds. Normal defaults are eight seconds and no failures.

```sh
OFFSCRIPT_JOB_SECONDS=5 OFFSCRIPT_FAIL_REQUEST=3 docker compose up --build
```

The base configuration is separate. Run
`docker compose -p offscript-prod -f compose.yaml config --services` to inspect
it without the development override. It uses `pgdata`, requires a nonempty
`POSTGRES_PASSWORD` for a new database, and excludes development seeding,
media generation, the fake worker and host ports. The base media adapter
looks for a separate `/media/cut-<id>.mp4` for each cut. Deployment and real
rendering are outside this project stage.

## API and queue behavior

See [interactive API docs](http://localhost:8000/docs), the
[OpenAPI examples](http://localhost:8000/openapi.json), and
[shared Python types](app/contracts.py). The HTML and JSON routes use the
same catalog and revision services. These commands create a real development
note and request.

```sh
cut=http://localhost:8000/api/v1/cuts/1
curl -sS "$cut"
curl -sS "$cut/notes" -H 'Content-Type: application/json' \
  -d '{"at_frame":2190,"body":"Tighten this pause."}'
curl -sS "$cut/notes?status=open"
curl -sS -X POST "$cut/revision-requests" -H 'Idempotency-Key: review-1'
curl -sS "$cut/revision-requests"
```

- Capture `floor(seconds × fps_num / fps_den)` once on first input. Frames
  start at zero and must be less than `total_frames`. The media endpoint
  accepts byte ranges for browser seeks.
- Use a fresh nonblank `Idempotency-Key` (up to 256 characters) per deliberate
  submission on a cut. Send no body. The transaction locks the source cut,
  freezes the selected notes and source timing, and inserts the job. Empty
  batches return 409. Reusing a key returns the original 202 receipt. The
  browser retains the key across an uncertain response so you can retry safely.
- Poll the receipt's `status_url` or list requests on any draft. The source
  cut ID identifies the chain. `POST /api/v1/revision-requests/{id}/cancel`
  cancels queued requests immediately (200). Running work enters `canceling`
  (202). Publication and successors wait for stop confirmation. The next job
  continues from the last good draft or the source.
- `POST /api/v1/cuts/{id}/revision-requests/cancel-all` cancels pending work
  and signals active work in one transaction. Canceled edits stay assigned.
- A worker failure marks later requests with `failed_dependency`. Use
  **Retry chain** or `POST /api/v1/revision-requests/{id}/retry` on the
  original failure. The worker uses retained snapshots and leaves earlier
  successful drafts and canceled requests untouched.

## Check persistence

```sh
docker compose exec db psql -U offscript -c "UPDATE cuts SET title = 'Night Train (revised)' WHERE title = 'Night Train';"
docker compose down
docker compose up -d
docker compose exec db psql -U offscript -c "SELECT id, title FROM cuts ORDER BY id;"
docker compose exec db psql -U offscript -c "SELECT version, installed_on, success FROM flyway_schema_history;"
docker compose logs flyway
```

Reload the page. Expect the revised title and one successful entry each for V1,
V2 and V3. Ordinary `down` removes containers and the network while retaining data.

## Reset development explicitly

**This deletes the default development database and generated clips**, including
all notes, drafts and history. Only run it to restore the original samples.

```sh
docker compose -p offscript-dev -f compose.yaml -f compose.override.yaml down -v
docker compose up --build
```

## Verification

Install uv for Python checks. The two browser runs use headless Google Chrome.
To use the Playwright browser instead, install it with
`uv run playwright install chromium` and export `PLAYER_BROWSER=chromium`.

```sh
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run mypy
bash tests/contracts.sh -q
bash tests/smoke.sh
uv run python tests/player/browser.py
bash tests/review.sh
```

The Compose suites use disposable projects with separate volumes, dynamic
ports and exit cleanup. The contract suite clones the seeded database per test.
The smoke suite checks upgrade from V1, replay across recreation, reset, a
seed-free base stack and a deliberately broken migration. Only the failure
project mounts `tests/broken`. The standalone player harness uses mocked HTTP
responses. The review suite exercises the real app, clips and worker, drops
one committed submission response, forces a failure and verifies persistence.

For independent FFmpeg timing, visible digit and decoded frame hash checks,
follow the [media test instructions](tools/dev_media/README.md#verification).
