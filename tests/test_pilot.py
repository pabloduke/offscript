"""A synthetic legacy episode, independent of user files and external media."""

import argparse
import sqlite3
from contextlib import closing
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient

from app import legacy
from app.catalog import connect
from app.main import create_app
from app.storage import contained, digest
from dev.worker import scheduler


@pytest.fixture
def sample(tmp_path, monkeypatch):
    source = tmp_path / "source"
    (source / "media").mkdir(parents=True)
    (source / "thumbnails").mkdir()
    for filename in ["x", "y", "unlisted"]:
        (source / "media" / (filename + ".mp4")).write_bytes(b"identical")
    with closing(sqlite3.connect(source / "library.sqlite")) as db:
        db.executescript("""
        CREATE TABLE scripts(id,title);
        INSERT INTO scripts VALUES ('s','Synthetic episode');
        CREATE TABLE script_versions(script,rev,shots,summary,source,created);
        INSERT INTO script_versions VALUES ('s',1,'[{"id":"a","scene":"Ext"}]','First','{}','2020-01-01'),
            ('s',2,'[{"id":"a","scene":"Int"}]','Unfilmed','{}','2020-02-01');
        CREATE TABLE script_cuts(script,video_id,rev,timings);
        INSERT INTO script_cuts VALUES ('s','x',1,'[[0,2,"a"]]'),('s','y',1,'[[0,1,"a"]]');
        CREATE TABLE videos(id,title,filename,thumbnail,size,duration,created);
        INSERT INTO videos VALUES ('x','One','x.mp4','x.jpg',9,2,'2020-01-01'),('y','Two','y.mp4','y.jpg',9,2,'2020-01-02');
        CREATE TABLE comments(id,video_id,body,timestamp,created,updated);
        INSERT INTO comments VALUES ('c1','x','<script>old</script>',1.28,'2020-01-01','2020-01-02'),
            ('c2','x','Untimed',NULL,'2020-01-01','2020-01-02');
        CREATE TABLE script_jobs(comment_id,status);
        INSERT INTO script_jobs VALUES ('c1','review');
        """)
    monkeypatch.setenv("OFFSCRIPT_PILOT", "1")
    monkeypatch.setenv("OFFSCRIPT_ASSETS", str(tmp_path / "assets"))
    monkeypatch.setattr(legacy, "probe", lambda path: (Fraction(24), 48))
    return argparse.Namespace(
        source=source, series=None, script="s", dry_run=False, command="import-legacy"
    )


def test_pilot_copy_replay_history_and_queue(sample, tmp_path, monkeypatch):
    before = digest(sample.source / "library.sqlite")
    sample.dry_run = True
    preview = legacy.run(sample)
    assert preview["media"]["extra"] == ["unlisted.mp4"]
    assert preview["selection"]["status"] == "preview"
    assert not (tmp_path / "assets").exists()
    sample.dry_run = False
    first = legacy.run(sample)["selection"]
    assert first["status"] == "imported"
    assert legacy.run(sample)["selection"]["status"] == "unchanged"
    assert digest(sample.source / "library.sqlite") == before
    root = tmp_path / "moved"
    (tmp_path / "assets").rename(root)
    monkeypatch.setenv("OFFSCRIPT_ASSETS", str(root))
    with connect() as db:
        assert legacy.verify(db, root)["assets"] == 1
    with TestClient(create_app()) as client:
        episode = client.get(f"/api/v1/episodes/{first['episode']}").json()
        assert len(episode["cuts"]) == 2
        assert len(episode["versions"]) == 2
        assert client.get("/episodes/1").is_success
        assert (
            client.get("/api/v1/scripts/1/revisions/2").json()["summary"] == "Unfilmed"
        )
        assert client.get("/scripts/1/revisions/2").is_success
        cut = episode["cuts"][-1]["id"]
        base = f"/api/v1/cuts/{cut}"
        assert "&lt;script&gt;" in client.get(f"/cuts/{cut}").text
        assert (
            client.get(base + "/media", headers={"Range": "bytes=1-3"}).content
            == b"den"
        )
        history = client.get(base + "/history").json()
        assert [x["at_frame"] for x in history] == [30, None]
        assert history[0]["processing"]["status"] == "review"
        headers = {"Idempotency-Key": "submit"}
        assert (
            client.post(base + "/revision-requests", headers=headers).status_code == 409
        )
        note = client.post(base + "/notes", json={"at_frame": 3, "body": "New"}).json()
        assert client.get(base + "/revision-requests").json() == []
        receipt = client.post(base + "/revision-requests", headers=headers).json()
        assert receipt["note_ids"] == [note["id"]]
        with scheduler(delay=1) as worker:
            worker.tick(0)
            worker.tick(1)
        draft = client.get(receipt["status_url"]).json()["result_draft_id"]
        assert draft != cut
        assert client.get(f"/api/v1/cuts/{draft}/media").content == b"identical"
        assert "simulated draft plays" in client.get(f"/cuts/{draft}").text
        assert client.get(f"/api/v1/cuts/{draft}/history").json() == []
    sample.series = "Other"
    with pytest.raises(ValueError, match="changed"):
        legacy.run(sample)
    next(root.glob("*/*")).write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="failed verification"), connect() as db:
        legacy.verify(db, root)


def test_missing_and_escape(sample, tmp_path):
    (sample.source / "media" / "x.mp4").unlink()
    with pytest.raises(FileNotFoundError):
        legacy.run(sample)
    (sample.source / "media" / "link").symlink_to(tmp_path)
    for name in ["../outside", "/absolute", "link/other"]:
        with pytest.raises(ValueError, match="outside"):
            contained(sample.source / "media", name)
