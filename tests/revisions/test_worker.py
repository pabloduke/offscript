from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.catalog import connect
from app.contracts import NewNote
from app.dispatch import PostgresDispatch
from app.revision_api import create_router
from app.revisions import Revisions
from dev.fixtures import FixtureNotes
from dev.worker import scheduler


def submit(cut, text):
    FixtureNotes().create(cut, NewNote(at_frame=9, body=text))
    return Revisions().submit(cut, text).id


def test_exported_router():
    app = FastAPI()
    app.include_router(create_router(Revisions()))
    FixtureNotes().create(1, NewNote(at_frame=1, body="A"))
    with TestClient(app) as api:
        url = "/api/v1/cuts/1/revision-requests"
        result = api.post(url, headers={"Idempotency-Key": "one"})
        assert result.status_code == 202
        status = result.json()["status_url"]
        assert api.get(url).json() == [api.get(status).json()]
        assert api.post(status + "/cancel").json()["status"] == "canceled"


def test_restart_resumes_running_without_duplicate_drafts():
    queue = Revisions()
    first = submit(1, "A")
    second = submit(1, "B")
    with scheduler(delay=1) as worker:
        worker.tick(0)
        with pytest.raises(RuntimeError, match="already owns"), scheduler():
            pytest.fail("Two schedulers acquired the same database")
        [(old, _)] = worker.pending.values()
        late = worker.draft(old)
    with scheduler(delay=1) as resumed:
        resumed.tick(2)
        [(new, _)] = resumed.pending.values()
        assert new.snapshots == old.snapshots and new.attempt > old.attempt
        assert not PostgresDispatch().publish(old, late)
        resumed.tick(3)
        [(successor, _)] = resumed.pending.values()
        assert successor.request_id == second
        assert successor.input_cut_id == queue.get(first).result_draft_id
        resumed.tick(4)
    with scheduler() as restarted:
        restarted.tick(5)
        assert not restarted.pending
    with connect() as db:
        drafts = db.execute(
            "SELECT * FROM cuts WHERE source_cut_id=1 ORDER BY id"
        ).fetchall()
    assert [d["id"] for d in drafts] == [
        queue.get(i).result_draft_id for i in (first, second)
    ]
    assert len({d["media_version"] for d in drafts}) == 2


def test_restart_during_stop_never_requeues_canceled_work():
    queue = Revisions()
    a = submit(1, "A")
    b = submit(1, "B")
    with scheduler() as worker:
        worker.tick(0)
        assert queue.cancel(a).status == "canceling"
    with scheduler() as worker:
        worker.tick(1)
        assert queue.get(a).status == "canceled"
        assert queue.get(b).status == "running"
        [(job, _)] = worker.pending.values()
        assert job.input_cut_id == 1


def test_worker_failure_retry_and_other_video():
    queue = Revisions()
    a, b, other = submit(1, "A"), submit(1, "B"), submit(2, "B")
    with scheduler(delay=1, fail_request=a) as worker:
        worker.tick(0)
        assert len(worker.pending) == 2
        worker.tick(1)
        assert queue.get(other).status == "succeeded"
        assert queue.get(a).status == "failed"
        assert queue.get(b).error.failed_request_id == a
        assert not worker.pending
        queue.retry(a)
        for t in (2, 3, 4):
            worker.tick(t)
        assert [r.status for r in queue.history(1)] == ["succeeded", "succeeded"]


def test_cancel_all_races_publication():
    queue = Revisions()
    a, b = submit(1, "A"), submit(1, "B")
    barrier = Barrier(2, timeout=5)

    def cancel():
        barrier.wait()
        return queue.cancel_all(1).request_ids

    with scheduler() as worker, ThreadPoolExecutor(1) as pool:
        worker.tick(0)
        [(work, _)] = worker.pending.values()
        draft = worker.draft(work)
        result = pool.submit(cancel)
        barrier.wait()
        published = worker.queue.publish(work, draft)
        affected = result.result()
        assert affected == ([b] if published else [a, b])
        if not published:
            worker.tick(1)
        assert queue.get(a).status == ("succeeded" if published else "canceled")
        assert queue.get(b).status == "canceled"
        assert not worker.queue.claim()
