# Off Script

With Docker and Compose v2 or newer running, start development from this directory:

```sh
docker compose up --build
```

Open [localhost:8000](http://localhost:8000). A fresh development database shows
**After the Rain** and **Night Train**. Refresh requests the page again and HTMX
swaps just the list. FastAPI queries PostgreSQL on every request and renders the
list with Jinja2. The app serves [HTMX 2.0.8](https://github.com/bigskysoftware/htmx/tree/v2.0.8)
from `app/static` alongside its license. No frontend build is needed.

## Playback and review contract

Explore the [interactive API](http://localhost:8000/docs) or download the
[OpenAPI schema with examples](http://localhost:8000/openapi.json). All routes
use `/api/v1`. The [Python contracts](app/contracts.py) define the data passed
between clients, the media store and workers.

Both development cuts are 90 seconds at 30/1 fps (2,700 frames). The home page
and JSON routes share the catalog service. Development mounts a [fixture notes
adapter](dev/fixtures.py) so you can try the API. The base image returns 501
for note operations until a notes implementation is supplied to `create_app`.
Media requests return 404 until a `MediaStore` maps the cut's media version to
a file and MIME type. The contract tests supply a byte fixture. This checkout
has no player, generated videos or live worker.

### Try a submission

The following commands create a note and queue a request in your development
database. The receipt includes a `status_url`. Repeating only the submission
with the same key returns the original receipt even if newer notes exist.

```sh
cut=http://localhost:8000/api/v1/cuts/1
curl -sS "$cut"
curl -sS "$cut/notes" -H 'Content-Type: application/json' \
  -d '{"at_frame":2190,"body":"Tighten this pause."}'
curl -sS "$cut/notes?status=open"
curl -sS -X POST "$cut/revision-requests" -H 'Idempotency-Key: review-1'
curl -sS "$cut/revision-requests"
```

Capture the frame **once when writing starts**. Use
`floor(seconds × fps_num / fps_den)`, as in `Timing.frame_at`. At 1:13 and
30 fps this gives frame 2190, even if playback continues while typing.
Frames start at zero and must be less than `total_frames`. Notes are ordered
by frame and then ID. Submission leaves their resolution status unchanged.

### Queue and worker behavior

- Use a fresh nonblank `Idempotency-Key` (up to 256 characters) per deliberate
  submission on a cut. Send no body. The transaction locks the source cut,
  assigns every eligible open note on the selected cut, freezes its timing,
  text and media context, and inserts the job. Empty batches return 409.
  A 202 receipt always describes initial admission. Poll for current state.
- The source cut ID is the chain ID. Source and draft URLs list the same queue.
  A worker repeatedly calls [PostgresDispatch.claim()](app/dispatch.py).
  The claim returns the previous successful draft as input, or the source for
  the first job. Each publication creates a new cut. The next eligible job is
  available on the next poll. Without a worker, jobs remain queued.
- `POST /revision-requests/{id}/cancel` skips queued work immediately (200).
  Running work moves to `canceling` (202). Workers poll `stopping(work)`, stop
  writing and call `stopped(work, discard)` with an idempotent cleanup function
  scoped to the request ID and attempt. Keep shared assets outside that private
  workspace. Publication is blocked while stopping. Confirmation reconnects the
  next job to the last surviving predecessor.
- `POST /cuts/{id}/revision-requests/cancel-all` atomically cancels queued
  requests and signals active work for that video. Canceled notes stay assigned.
- A genuine failure blocks later work with `failed_dependency`.
  `POST /revision-requests/{id}/retry` on the original failure retries it and
  its failed dependents with their retained snapshots. Attempt numbers reject
  stale worker results. Successful drafts and canceled requests stay untouched.

## Read the Compose files

Compose automatically merges `compose.yaml` and `compose.override.yaml` for
development. Run `docker compose config` to see the result. To follow startup,
run `docker compose ps -a` and `docker compose logs flyway seed` in another terminal.

1. **db** runs PostgreSQL 17. The named volume at `/var/lib/postgresql/data`
   outlives the container. The health check uses TCP so it waits through the
   temporary socket-only server used during database initialization.
2. **flyway** waits for `service_healthy`, connects to `db` over Compose's
   private network and runs `migrate` against the read-only `db/migrations`
   directory. It records versions and checksums in `flyway_schema_history`.
   Add new versioned SQL files for schema changes. Leave applied files intact.
3. **seed** exists only in the development override. It waits for Flyway to exit
   successfully, then runs `db/dev/seed.sql` with psql. A transaction records
   the first run in `dev_seeds` and inserts samples only into an empty table.
   Later runs preserve edits and deletions, even if all cuts were removed.
4. **app** requires `service_completed_successfully` for Flyway and, in
   development, the seed. Both jobs should show `Exited (0)`. A migration
   error blocks a fresh startup. The Dockerfile uses uv and `uv.lock` to
   install runtime dependencies. Only the app publishes a port, on loopback.

Development uses project `offscript-dev` and volume `devdata`. For a seed-free
configuration, explicitly select the base file with
`docker compose -p offscript-prod -f compose.yaml config --services`.
This excludes the override and uses a separate `pgdata` volume. The base
requires a nonempty `POSTGRES_PASSWORD` for a new database, has no published
ports, and the app image excludes the seed and fixture adapter. Production deployment
and credentials management are outside this starter stack.

## Check persistence

With the development stack running, use a second terminal:

```sh
docker compose exec db psql -U offscript -c "UPDATE cuts SET title = 'Night Train (revised)' WHERE title = 'Night Train';"
docker compose down
docker compose up -d
docker compose exec db psql -U offscript -c "SELECT * FROM cuts ORDER BY id;"
docker compose exec db psql -U offscript -c "SELECT version, installed_on, success FROM flyway_schema_history;"
docker compose logs flyway
```

Reload the page. Expect the revised title, two cuts and one successful entry each for V1 and V2.
Ordinary `down` removes containers and the project network while keeping data.

## Reset development explicitly

**This deletes all data in the default development database.** Run only when
you want the original samples back. The project and files are explicit to
target the development volume.

```sh
docker compose -p offscript-dev -f compose.yaml -f compose.override.yaml down -v
docker compose up --build
```

## Run checks

Install uv locally for the Python checks. It can fetch Python 3.13 automatically.

```sh
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run mypy
bash tests/contracts.sh -q
bash tests/smoke.sh
```

The contract suite starts a disposable Compose project, then clones the seeded
PostgreSQL database per test. It exercises real transactions with HTTP clients
and a fake worker. Pass pytest arguments to `bash tests/contracts.sh`, for
example `-k cancel`. The suite removes the test volume on exit.

The smoke test uses Docker Compose, Bash and curl. It creates disposable projects
with separate volumes and dynamic ports. It checks the page, local HTMX, a SQL
edit and idempotent replay across container recreation, unchanged migration
history, reset and the
seed-free base. Only the failure project mounts `tests/broken`. It must fail
with division by zero and leave both downstream containers unstarted.
The exit trap removes the test projects and their volumes.
