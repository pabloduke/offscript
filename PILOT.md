# Local episode pilot

Use this separate stack to review copies of a legacy episode. Anyone on the
trusted LAN can read the episode, save test notes and control simulated jobs.
Use the original application for real work. There is no authentication, rendering,
AI, ongoing sync or write-back. Keep the LAN port private.

## First start

Use Docker Compose v2 and a Linux account with Docker access. The helper uses
the project name `offscript-pilot` and explicitly selects the base and pilot
Compose files. Development seeds and generated clips stay in the development
project. The database uses the named volume `offscript-pilot_pgdata`.

From the repository root, run the following once. Keep the configuration private
and reuse it across application upgrades.

```bash
(
  set -euC
  umask 077
  mkdir -p "$HOME/offscript-data"/{pilot/{assets,imports,reports},config}
  password=$(openssl rand -hex 32)
  printf 'PILOT_ROOT=%s/offscript-data/pilot\nPILOT_PORT=8788\nPOSTGRES_PASSWORD=%s\n' \
    "$HOME" "$password" > "$HOME/offscript-data/config/pilot.env"
)
tools/pilot build importer
tools/pilot up -d --build
tools/pilot ps
```

If the port is occupied, edit PILOT_PORT in that file and rerun the up command.
OFFSCRIPT_PILOT_ENV selects another private file. The shell environment takes
precedence over that file, so unset any unrelated POSTGRES_PASSWORD first.
Never publish the output of Compose config or container inspection.

## Copy a single episode

Set LEGACY to the absolute data directory containing library.sqlite, media and
thumbnails. Only the one-shot importer sees that directory, mounted read-only.
Inventory reports under the configured pilot root list the local script IDs,
unregistered files and missing files. Keep those reports private.

```bash
tools/pilot import-legacy --source "$LEGACY" --dry-run
# Choose SCRIPT_ID from the inventory. Add --series "Example" to both calls
# if the episode belongs to a series.
tools/pilot import-legacy --source "$LEGACY" --script "$SCRIPT_ID" --dry-run
tools/pilot import-legacy --source "$LEGACY" --script "$SCRIPT_ID"
tools/pilot verify-import
```

Only the selected script, its linked MP4s, shot ranges, revision sources and
historical observations are imported. Use zero-start constant-frame-rate files
with a reported frame count. Each cut starts its own chain. An unknown revision
stays unlinked. Observations keep their original seconds and optional frame
numbers. Untimed observations have neither. The queue reads new notes only.

The importer checks hashes, copies via a temporary file, and registers the
selection in a single PostgreSQL transaction. Replaying identical inputs checks
the assets and returns unchanged. Changed selections fail without overwriting
the previous import. If a run fails after copying files, a retry reuses matching
content. Preserve unregistered files for review. Verification checks registered
file sizes and SHA-256 digests. Compare counts with the private preview report.

## Acceptance

1. Open the pilot from the LAN. Check the episode list and all cuts. Read each
   revision, including any without media. Click a shot, play through a boundary,
   then toggle Follow video. Confirm historical feedback seeks to its original
   timestamp and untimed comments have no seek button.
2. With disposable data only, save a note. Confirm the queue stays idle until
   Submit notes. Submit again with a second note while the first request runs.
   Cancel the second request. The first simulated draft plays the same bytes as
   the original and has its own notes. Check that history never enters a job.
3. To test recovery in a fresh disposable pilot, set PILOT_FAIL_REQUEST=1 before
   startup. The first request fails once. Retry the chain and check the result.
   Remove the setting and recreate the worker with `tools/pilot up -d worker`.
4. Run `tools/pilot restart`, verify playback, notes and queue history, and run
   the same import again. Compare the legacy database and source checksums.
5. From a clean checkout on the same host, reuse the private configuration and
   run `tools/pilot up -d --build` and `tools/pilot verify-import`. Changing the
   asset root requires copying the complete assets directory first. Rebuild
   the importer when upgrading. Keep the same database volume and credentials.
   Stop with `tools/pilot down` without volume removal.

## Read API

- GET /api/v1/episodes lists the local episodes.
- GET /api/v1/episodes/{id} returns cuts, draft origins and script history.
- GET /api/v1/scripts/{id}/revisions/{rev} returns the original shot list and source.
- GET /api/v1/cuts/{id}/history returns imported feedback on that exact cut.

Run `bash tests/contracts.sh -q` for synthetic import, relocation and queue
checks. Run `python3 tools/check_content.py` before publishing the staged
changes. It checks paths, extensions, size and binary content. Also review text
by hand for creative material or secrets. Keep real data out of tests and Git.
