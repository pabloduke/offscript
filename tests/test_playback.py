from fractions import Fraction

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.catalog import connect
from app.contracts import Media, Timing
from app.main import create_app

CUT = "/api/v1/cuts/1"
NOTES = CUT + "/notes"


def test_home_metadata_and_examples(client):
    with connect() as db:
        assert db.execute("SELECT id FROM cuts ORDER BY id").fetchall() == [
            {"id": 1},
            {"id": 2},
        ]
        db.execute("UPDATE cuts SET title = 'Edited' WHERE id = 1")
    for i, title in enumerate(["Edited", "Night Train"], start=1):
        data = client.get(f"/api/v1/cuts/{i}").json()
        assert data == {
            "id": i,
            "title": title,
            "fps_num": 30,
            "fps_den": 1,
            "total_frames": 2700,
            "media_url": f"/api/v1/cuts/{i}/media",
        }
        for headers in ({}, {"HX-Request": "true"}):
            assert (
                f"#{i}</span>{data['title']}" in client.get("/", headers=headers).text
            )
    spec = client.get("/openapi.json").json()
    schemas = spec["components"]["schemas"]
    for model in ["Cut", "NewNote", "Note", "Submission", "Revision"]:
        assert schemas[model]["examples"]
    assert "206" in spec["paths"]["/api/v1/cuts/{id}/media"]["get"]["responses"]


def test_media(tmp_path):
    path = tmp_path / "fixture"
    data = bytes(range(256)) * 512
    path.write_bytes(data)
    with connect() as db:
        version = db.execute("SELECT media_version FROM cuts WHERE id = 1").fetchone()[
            "media_version"
        ]

    class Store:
        def resolve(self, requested):
            return Media(path, "video/mp4") if version == requested else None

    with TestClient(create_app(media=Store())) as api:
        url = api.get(CUT).json()["media_url"]
        full = api.get(url)
        assert full.status_code == 200 and full.content == data
        assert full.headers["content-type"] == "video/mp4"
        assert full.headers["accept-ranges"] == "bytes"
        assert int(full.headers["content-length"]) == len(data)
        for span, start, end in [
            ("3-15", 3, 16),
            ("65536-", 65536, len(data)),
            ("-10", len(data) - 10, len(data)),
        ]:
            part = api.get(url, headers={"Range": "bytes=" + span})
            assert part.status_code == 206 and part.content == data[start:end]
            assert (
                part.headers["content-range"] == f"bytes {start}-{end - 1}/{len(data)}"
            )
            assert int(part.headers["content-length"]) == end - start
            assert part.headers["accept-ranges"] == "bytes"
        invalid = api.get(url, headers={"Range": f"bytes={len(data)}-"})
        assert invalid.status_code == 416
        assert invalid.headers["content-range"] == f"bytes */{len(data)}"
        assert api.get("/api/v1/cuts/2/media").status_code == 404
        path.unlink()
        assert api.get(url).status_code == 404


def test_timing(client):
    timing = Timing(**client.get(CUT).json())
    position = 73
    saved = timing.frame_at(position)
    position += 6
    response = client.post(NOTES, json={"at_frame": saved, "body": "Pause"})
    assert response.status_code == 201
    assert response.json()["at_frame"] == 2190 != timing.frame_at(position)
    fractional = Timing(fps_num=30000, fps_den=1001, total_frames=2700)
    assert fractional.frame_at(73) == 2187
    assert fractional.frame_at(Fraction(1001, 30000)) == 1
    for field in ("fps_num", "fps_den"):
        with pytest.raises(ValidationError):
            Timing(**{**timing.model_dump(), field: 0})
        with pytest.raises(psycopg.errors.CheckViolation), connect() as db:
            db.execute(f"UPDATE cuts SET {field} = 0 WHERE id = 1")


def test_validation(client):
    for frame in [-1, 2700, 1.1, 5.0, True, "30", None]:
        assert (
            client.post(NOTES, json={"at_frame": frame, "body": "Hi"}).status_code
            == 422
        )
    for payload in [
        {},
        {"at_frame": 0},
        {"body": "Hi"},
        {"body": " \t\n", "at_frame": 0},
    ]:
        assert client.post(NOTES, json=payload).status_code == 422
    for query in ["?status=bad", "?ordering=desc"]:
        assert client.get(NOTES + query).status_code == 422
    for path in [
        "cuts/99",
        "cuts/99/media",
        "cuts/99/notes",
        "cuts/99/revision-requests",
        "revision-requests/99",
    ]:
        assert client.get("/api/v1/" + path).status_code == 404
    for path in ["cuts/no", "cuts/1.0", "cuts/1.5/notes", "revision-requests/no"]:
        assert client.get("/api/v1/" + path).status_code == 422
    assert client.get(NOTES).json() == []


def test_order_and_isolation(client):
    def add(frame, text, url=NOTES):
        res = client.post(url, json={"at_frame": frame, "body": text})
        assert res.status_code == 201
        return res.json()

    end = add(2699, "end")
    first = add(0, "first")
    second = add(0, "second")
    add(0, "other", "/api/v1/cuts/2/notes")
    with connect() as db:
        db.execute("UPDATE notes SET status='resolved' WHERE id=%s", (second["id"],))
    second["status"] = "resolved"
    assert client.get(NOTES).json() == [first, second, end]
    assert client.get(NOTES + "?status=open").json() == [first, end]
    assert client.get(NOTES + "?status=resolved").json() == [second]
