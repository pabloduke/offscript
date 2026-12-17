from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.catalog import connect
from app.contracts import Dispatch, Draft
from app.dispatch import PostgresDispatch
from app.main import create_app
from dev.fixtures import FixtureNotes

QUEUE = "/api/v1/cuts/1/revision-requests"


def note(client, body, cut=1, frame=2190):
    response = client.post(
        f"/api/v1/cuts/{cut}/notes", json={"at_frame": frame, "body": body}
    )
    assert response.status_code == 201
    return response.json()["id"]


def send(client, key, cut=1):
    return client.post(
        f"/api/v1/cuts/{cut}/revision-requests", headers={"Idempotency-Key": key}
    )


def submit(client, key, cut=1):
    response = send(client, key, cut)
    assert response.status_code == 202, response.text
    return response.json()


def enqueue(client, key, cut=1):
    note(client, key, cut, frame=120)
    return submit(client, key, cut)


def poll(client, receipt):
    response = client.get(receipt["status_url"])
    assert response.status_code == 200
    return response.json()


def cancel(client, receipt, expected=200):
    response = client.post(receipt["status_url"] + "/cancel")
    assert response.status_code == expected
    return response.json()


def draft():
    return Draft(
        title="New draft",
        media_version=uuid4(),
        fps_num=24,
        fps_den=1,
        total_frames=2100,
    )


def drain(queue: Dispatch):
    """Fake worker: keep polling until nothing is runnable."""
    started = []
    while work := queue.claim():
        started.append(work)
        assert queue.publish(work, draft())
    return started


def race(*actions):
    ready = Barrier(len(actions), timeout=10)

    def run(action):
        ready.wait()
        return action()

    with ThreadPoolExecutor(len(actions)) as pool:
        return list(pool.map(run, actions))


def counts():
    with connect() as db:
        return db.execute("""
            SELECT (SELECT count(*) FROM revision_requests) AS requests,
                   (SELECT count(*) FROM revision_snapshots) AS snapshots,
                   (SELECT count(*) FROM revision_jobs) AS jobs
        """).fetchone()


def test_submit_and_follow_draft(client):
    queue = PostgresDispatch()
    a = note(client, "A")
    b = note(client, "B")
    resolved = note(client, "resolved")
    note(client, "other", cut=2)
    with connect() as db:
        db.execute("UPDATE notes SET status = 'resolved' WHERE id = %s", (resolved,))
        source = db.execute("SELECT * FROM cuts WHERE id = 1").fetchone()
    first = submit(client, "first")
    assert first["note_ids"] == [a, b]
    assert first["status"] == "queued" and first["predecessor_id"] is None
    work = queue.claim()
    assert work.input_cut_id == 1
    assert work.request_id == first["id"]
    assert poll(client, first)["status"] == "running"
    with connect() as db:
        db.execute("UPDATE notes SET body = 'changed' WHERE id = %s", (a,))
        assert (
            db.execute(
                "SELECT body FROM revision_snapshots WHERE note_id = %s", (a,)
            ).fetchone()["body"]
            == "A"
        )
    with (
        pytest.raises(psycopg.errors.RaiseException, match="immutable"),
        connect() as db,
    ):
        db.execute("UPDATE revision_snapshots SET body = 'tampered'")
    c = note(client, "C")
    second = submit(client, "second")
    assert second["predecessor_id"] == first["id"]
    assert second["note_ids"] == [c] and second["status"] == "queued"
    assert queue.claim() is None
    assert send(client, "empty").status_code == 409
    assert counts() == {"requests": 2, "snapshots": 3, "jobs": 2}
    assert [n["id"] for n in client.get("/api/v1/cuts/1/notes?status=open").json()] == [
        a,
        b,
        c,
    ]
    assert queue.publish(work, draft())
    assert not queue.publish(work, draft())
    draft_id = poll(client, first)["result_draft_id"]
    [successor] = drain(queue)
    assert successor.request_id == second["id"]
    assert successor.input_cut_id == draft_id
    [snapshot] = successor.snapshots
    assert snapshot.model_dump() == {
        "note_id": c,
        "cut_id": 1,
        "body": "C",
        "at_frame": 2190,
        "media_version": source["media_version"],
        "fps_num": 30,
        "fps_den": 1,
    }
    assert len({1, draft_id, poll(client, second)["result_draft_id"]}) == 3
    with connect() as db:
        assert db.execute("SELECT * FROM cuts WHERE id = 1").fetchone() == source
    assert (
        client.get(f"/api/v1/cuts/{draft_id}/revision-requests").json()
        == client.get(QUEUE).json()
    )
    cancel(client, first, 409)


def test_failure_and_explicit_retry(client):
    queue = PostgresDispatch()
    first, second = [enqueue(client, k) for k in ("A", "B")]
    work = queue.claim()
    assert queue.fail(work)
    assert queue.claim() is None
    assert poll(client, first)["error"] == {"code": "worker_failure"}
    assert poll(client, second) == {
        **second,
        "status": "failed",
        "error": {"code": "failed_dependency", "failed_request_id": first["id"]},
        "result_draft_id": None,
    }
    cancel(client, first, 409)
    assert submit(client, "A") == first
    assert queue.claim() is None
    with connect() as db:
        db.execute("UPDATE notes SET body = 'later edit'")
    response = client.post(first["status_url"] + "/retry")
    assert response.status_code == 202
    assert response.json()["request_ids"] == [first["id"], second["id"]]
    retry = queue.claim()
    assert retry.attempt == work.attempt + 1
    assert retry.snapshots == work.snapshots
    assert not queue.publish(work, draft())
    assert not queue.fail(work)
    assert queue.publish(retry, draft())
    [next_work] = drain(queue)
    assert next_work.snapshots[0].body == "B"
    assert next_work.input_cut_id == poll(client, first)["result_draft_id"]
    assert counts() == {"requests": 2, "snapshots": 2, "jobs": 2}


def test_submission_validation(client):
    note(client, "A")
    assert client.post(QUEUE).status_code == 422
    assert send(client, "   ").status_code == 422
    assert (
        client.post(
            QUEUE, headers={"Idempotency-Key": "x"}, json={"note_ids": [1]}
        ).status_code
        == 422
    )
    assert send(client, "x", 99).status_code == 404
    assert counts() == {"requests": 0, "snapshots": 0, "jobs": 0}


def test_concurrent_distinct_keys(client):
    note(client, "once")
    replies = race(lambda: send(client, "a"), lambda: send(client, "b"))
    assert sorted(r.status_code for r in replies) == [202, 409]
    assert counts() == {"requests": 1, "snapshots": 1, "jobs": 1}


def test_concurrent_replay_and_restart(client):
    note(client, "once")
    first, replay = race(lambda: submit(client, "x"), lambda: submit(client, "x"))
    assert first == replay
    drain(PostgresDispatch())
    later = note(client, "later")
    with TestClient(create_app(notes=FixtureNotes())) as restarted:
        assert submit(restarted, "x") == first
        assert counts() == {"requests": 1, "snapshots": 1, "jobs": 1}
        assert PostgresDispatch().claim() is None
        assert submit(restarted, "y")["note_ids"] == [later]


def test_enqueue_rollback(client):
    note(client, "once")
    with connect() as db:
        db.execute("ALTER TABLE revision_jobs ADD CONSTRAINT reject_job CHECK (false)")
    failed = send(client, "x")
    assert failed.status_code == 503 and failed.json()["detail"]
    assert counts() == {"requests": 0, "snapshots": 0, "jobs": 0}
    with connect() as db:
        db.execute("ALTER TABLE revision_jobs DROP CONSTRAINT reject_job")
    assert submit(client, "x")["note_ids"] == [1]


@pytest.mark.parametrize("head", [True, False])
def test_queued_cancel_and_replay(client, head):
    a, b, c = [enqueue(client, k) for k in "ABC"]
    target, following = (a, b) if head else (b, c)
    result = cancel(client, target)
    assert result["status"] == "canceled" and cancel(client, target) == result
    current = poll(client, following)
    assert current["predecessor_id"] == (None if head else a["id"])
    assert submit(client, "B" if head else "C") == following
    assert send(client, "fresh").status_code == 409
    assert len(client.get("/api/v1/cuts/1/notes?status=open").json()) == 3
    first, last = drain(PostgresDispatch())
    assert first.input_cut_id == 1
    assert last.input_cut_id == poll(client, b if head else a)["result_draft_id"]
    assert [first.request_id, last.request_id] == [(b if head else a)["id"], c["id"]]
    assert last.snapshots[0].body == "C"
    assert counts()["snapshots"] == 3


@pytest.mark.parametrize("failure", [False, True])
def test_running_cancel_or_genuine_failure(client, failure, tmp_path):
    a, b, c = [enqueue(client, k) for k in "ABC"]
    queue = PostgresDispatch()
    assert queue.publish(queue.claim(), draft())
    good = poll(client, a)["result_draft_id"]
    work = queue.claim()
    assert not queue.stopping(work)
    assert cancel(client, b, 202)["status"] == "canceling"
    assert cancel(client, b, 202)["status"] == "canceling"
    assert queue.stopping(work)
    assert queue.claim() is None and not queue.publish(work, draft())
    if failure:
        assert queue.fail(work)
        assert poll(client, c)["error"]["failed_request_id"] == b["id"]
        assert queue.claim() is None
        assert client.post(b["status_url"] + "/retry").status_code == 202
        assert [job.request_id for job in drain(queue)] == [b["id"], c["id"]]
        assert poll(client, a)["result_draft_id"] == good
        return
    shared = tmp_path / "shared"
    shared.write_text("keep")
    partial = tmp_path / f"{b['id']}-{work.attempt}"
    partial.touch()

    def discard(request_id, attempt):
        (tmp_path / f"{request_id}-{attempt}").unlink()

    assert queue.stopped(work, discard)
    assert not queue.stopped(work, discard)
    assert shared.read_text() == "keep" and not partial.exists()
    assert poll(client, b)["status"] == "canceled"
    assert not queue.publish(work, draft())
    assert poll(client, c)["predecessor_id"] == a["id"]
    claims = race(queue.claim, queue.claim)
    [next_work] = [job for job in claims if job]
    assert next_work.request_id == c["id"] and next_work.input_cut_id == good
    assert queue.publish(next_work, draft()) and queue.claim() is None


def test_cancel_all_across_drafts(client):
    queue = PostgresDispatch()
    first = enqueue(client, "A")
    assert queue.publish(queue.claim(), draft())
    good = poll(client, first)["result_draft_id"]
    b = enqueue(client, "B", good)
    c = enqueue(client, "C")
    d = enqueue(client, "D", good)
    other = enqueue(client, "C", 2)
    active, independent = queue.claim(), queue.claim()
    assert active.request_id == b["id"] and independent.request_id == other["id"]
    url = f"/api/v1/cuts/{good}/revision-requests/cancel-all"
    result, claim = race(lambda: client.post(url), queue.claim)
    assert result.status_code == 202 and claim is None
    assert result.json()["request_ids"] == [b["id"], c["id"], d["id"]]
    assert queue.stopping(active) and not queue.stopping(independent)
    assert not queue.publish(active, draft())
    stopped, claim, late = race(
        lambda: queue.stopped(active, lambda *_: None),
        queue.claim,
        lambda: queue.publish(active, draft()),
    )
    assert stopped and claim is None and not late
    assert queue.claim() is None
    assert [r["status"] for r in client.get(QUEUE).json()] == [
        "succeeded",
        "canceled",
        "canceled",
        "canceled",
    ]
    assert client.post(url).json() == {"request_ids": []}
    assert queue.publish(independent, draft())
    assert poll(client, other)["status"] == "succeeded"
    with connect() as db:
        assert (
            db.execute("SELECT count(*) FROM cuts WHERE source_cut_id=1").fetchone()[
                "count"
            ]
            == 1
        )


def test_cancel_races_a_runnable_head(client):
    queue = PostgresDispatch()
    head = enqueue(client, "head")
    response, work = race(
        lambda: client.post(head["status_url"] + "/cancel"), queue.claim
    )
    if work is None:
        assert response.status_code == 200 and response.json()["status"] == "canceled"
    else:
        assert response.status_code == 202 and queue.stopping(work)
        assert not queue.publish(work, draft())
        assert queue.stopped(work, lambda *_: None)
    assert poll(client, head)["status"] == "canceled"
    assert queue.claim() is None


def test_cancel_races_publication(client):
    queue = PostgresDispatch()
    head = enqueue(client, "head")
    work = queue.claim()
    response, published = race(
        lambda: client.post(head["status_url"] + "/cancel"),
        lambda: queue.publish(work, draft()),
    )
    state = poll(client, head)
    if published:
        assert response.status_code == 409 and state["status"] == "succeeded"
        assert state["result_draft_id"] is not None
    else:
        assert response.status_code == 202 and state["status"] == "canceling"
        assert state["result_draft_id"] is None


def test_retry_skips_canceled_edits_and_keeps_new_submissions_blocked(client):
    queue = PostgresDispatch()
    a, b, c = [enqueue(client, k) for k in "ABC"]
    cancel(client, b)
    assert queue.fail(queue.claim())
    d = enqueue(client, "D")
    for receipt in [c, d]:
        assert poll(client, receipt)["error"]["failed_request_id"] == a["id"]
    assert queue.claim() is None
    assert client.post(c["status_url"] + "/retry").status_code == 409
    assert client.post(a["status_url"] + "/retry").status_code == 202
    assert [job.snapshots[0].body for job in drain(queue)] == ["A", "C", "D"]
    assert poll(client, b)["status"] == "canceled"
    assert send(client, "fresh").status_code == 409
