"""Mount just the cuts router against isolated PostgreSQL and local files."""

from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.catalog import Catalog, connect
from app.contracts import Media, NewNote
from app.cuts import LocalMediaStore, PostgresNotes, create_router
from app.main import app
from app.revisions import Revisions

CUTS = "/api/v1/cuts"
NOTES = f"{CUTS}/1/notes"


@pytest.fixture
def catalog(tmp_path: Path) -> Catalog:
    return Catalog(PostgresNotes(), LocalMediaStore(tmp_path))


@pytest.fixture
def api(catalog: Catalog) -> Iterator[TestClient]:
    standalone = FastAPI()
    standalone.exception_handlers.update(app.exception_handlers)
    standalone.include_router(create_router(catalog))
    with TestClient(standalone) as client:
        yield client


def test_playback(api: TestClient, catalog: Catalog, tmp_path: Path) -> None:
    data = bytes(range(256)) * 512
    path = tmp_path / "cut-1.mp4"
    path.write_bytes(data)
    (tmp_path / "cut-2.mp4").write_bytes(b"independent")

    for cut in catalog.cuts():
        response = api.get(f"{CUTS}/{cut.id}")
        assert response.status_code == 200
        assert (
            response.json()
            == cut.model_dump()
            == {
                "id": cut.id,
                "title": {1: "After the Rain", 2: "Night Train"}[cut.id],
                "fps_num": 30,
                "fps_den": 1,
                "total_frames": 2700,
                "media_url": f"{CUTS}/{cut.id}/media",
            }
        )

    url = api.get(f"{CUTS}/1").json()["media_url"]
    full = api.get(url)
    assert full.status_code == 200 and full.content == data
    assert full.headers["content-type"] == "video/mp4"
    assert full.headers["accept-ranges"] == "bytes"
    assert int(full.headers["content-length"]) == len(data)

    for span, start, end in [
        ("3-14", 3, 15),
        ("50000-", 50000, len(data)),
        ("-50", len(data) - 50, len(data)),
    ]:
        part = api.get(url, headers={"Range": f"bytes={span}"})
        assert part.status_code == 206 and part.content == data[start:end]
        assert part.headers["content-range"] == f"bytes {start}-{end - 1}/{len(data)}"
        assert int(part.headers["content-length"]) == end - start
        assert part.headers["content-type"] == "video/mp4"
        assert part.headers["accept-ranges"] == "bytes"

    invalid = api.get(url, headers={"Range": f"bytes={len(data)}-"})
    assert invalid.status_code == 416
    assert invalid.headers["content-range"] == f"bytes */{len(data)}"
    path.unlink()
    assert api.get(url).status_code == 404
    assert api.get(f"{CUTS}/2/media").content == b"independent"


def test_sharing_source_media_is_opt_in(tmp_path: Path) -> None:
    source = tmp_path / "cut-1.mp4"
    source.write_bytes(b"original")
    with connect() as db:
        draft = db.execute(
            """
            INSERT INTO cuts (source_cut_id, title, fps_num, fps_den, total_frames)
            SELECT id, 'Draft', fps_num, fps_den, total_frames FROM cuts WHERE id = 1
            RETURNING id, media_version
            """
        ).fetchone()
    assert draft is not None
    version = draft["media_version"]
    store = LocalMediaStore(tmp_path)
    assert store.resolve(uuid4()) is None
    assert store.resolve(version) is None
    shared = LocalMediaStore(tmp_path, share_source=True)
    assert shared.resolve(version) == Media(source, "video/mp4")
    draft_path = tmp_path / f"cut-{draft['id']}.mp4"
    draft_path.write_bytes(b"rendered")
    assert store.resolve(version) == Media(draft_path, "video/mp4")


def test_notes_stay_open_after_submission(api: TestClient, catalog: Catalog) -> None:
    created = []
    for frame, text in [(2699, "end"), (0, "first"), (0, "second")]:
        payload = {"at_frame": frame, "body": text}
        response = api.post(NOTES, json=payload)
        assert response.status_code == 201
        note = response.json()
        assert isinstance(note["id"], int)
        assert note == {**payload, "id": note["id"], "cut_id": 1, "status": "open"}
        created.append(note)
    end, first, second = created
    assert first["id"] < second["id"]
    other = catalog.create_note(2, NewNote(at_frame=0, body="other cut"))
    with connect() as db:
        db.execute("UPDATE notes SET status='resolved' WHERE id=%s", (end["id"],))
    end["status"] = "resolved"

    receipt = Revisions().submit(1, "initial")
    assert receipt.note_ids == [first["id"], second["id"]]
    assert api.get(NOTES).json() == [first, second, end]
    assert api.get(NOTES + "?status=open").json() == [first, second]
    assert api.get(NOTES + "?status=resolved").json() == [end]
    assert api.get(f"{CUTS}/2/notes").json() == [other.model_dump()]
    assert [note.model_dump() for note in catalog.list_notes(1, "open")] == [
        first,
        second,
    ]


def test_validation_and_missing_resources(api: TestClient) -> None:
    for payload in [
        {},
        {"body": "missing frame"},
        {"at_frame": 0},
        {"at_frame": 1, "body": " \n\t"},
        *(
            {"at_frame": frame, "body": "invalid frame"}
            for frame in [-1, 2700, 2.5, True, "3"]
        ),
    ]:
        assert api.post(NOTES, json=payload).status_code == 422
    for query in ["?status=missing", "?sort=id"]:
        assert api.get(NOTES + query).status_code == 422
    for suffix in ["", "/media", "/notes"]:
        assert api.get(f"{CUTS}/999{suffix}").status_code == 404
        for invalid in ("0", "1.0", "one", "-1", 2**63):
            assert api.get(f"{CUTS}/{invalid}{suffix}").status_code == 422
    valid = {"at_frame": 0, "body": "valid"}
    assert api.post(f"{CUTS}/999/notes", json=valid).status_code == 404
    assert api.get(NOTES).json() == []
