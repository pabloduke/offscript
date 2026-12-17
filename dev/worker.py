"""Development-only scheduler. Simulate work without modifying media files."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from time import monotonic, sleep
from uuid import uuid4

from app.catalog import DB, connect, find_cut
from app.contracts import Draft, Work
from app.dispatch import PostgresDispatch
from app.revisions import get_status, lock_request, skip


def recover(db: DB) -> None:
    """Only the exclusive scheduler may take over interrupted attempts."""
    active = db.execute("""
        SELECT id FROM revision_requests WHERE status IN ('running', 'canceling')
        ORDER BY chain_id
    """).fetchall()
    for row in active:
        rid = row["id"]
        with db.transaction():
            lock_request(db, rid)
            state = get_status(db, rid).status
            if state == "canceling":
                # The prior process and its in-memory output have already gone.
                skip(db, rid)
            elif state == "running":
                db.execute(
                    "UPDATE revision_jobs SET attempt = attempt + 1 WHERE request_id = %s",
                    (rid,),
                )
                db.execute(
                    "UPDATE revision_requests SET status = 'queued' WHERE id = %s",
                    (rid,),
                )


class FakeWorker:
    """One scheduler runs videos concurrently, with a private timer per attempt."""

    def __init__(self, db: DB, delay: float, fail_request: int | None) -> None:
        self.db = db
        self.queue = PostgresDispatch(db)
        self.delay = delay
        self.fail_request = fail_request
        self.pending: dict[tuple[int, int], tuple[Work, float]] = {}

    def discard(self, request_id: int, attempt: int) -> None:
        self.pending.pop((request_id, attempt), None)

    def draft(self, work: Work) -> Draft:
        # The development media adapter resolves the new UUID to the source file.
        cut = find_cut(self.db, work.input_cut_id)
        source = (
            find_cut(self.db, cut["source_cut_id"]) if cut["source_cut_id"] else cut
        )
        return Draft(
            title=f"{source['title']} · Draft {work.request_id}",
            media_version=uuid4(),
            fps_num=cut["fps_num"],
            fps_den=cut["fps_den"],
            total_frames=cut["total_frames"],
        )

    def tick(self, now: float) -> None:
        for work, deadline in list(self.pending.values()):
            if self.queue.stopping(work):
                self.queue.stopped(work, self.discard)
            elif now >= deadline:
                if work.request_id == self.fail_request and work.attempt == 1:
                    finished = self.queue.fail(work)
                else:
                    finished = self.queue.publish(work, self.draft(work))
                # If cancellation won during publication, confirm on the next tick.
                if finished:
                    self.discard(work.request_id, work.attempt)

        while claimed := self.queue.claim():
            self.pending[claimed.request_id, claimed.attempt] = (
                claimed,
                now + self.delay,
            )


@contextmanager
def scheduler(
    delay: float = 8, fail_request: int | None = None
) -> Iterator[FakeWorker]:
    with connect() as db:
        db.autocommit = True
        lock = db.execute(
            "SELECT pg_try_advisory_lock(hashtext('offscript.dev.worker')) AS acquired"
        ).fetchone()
        if not lock or not lock["acquired"]:
            raise RuntimeError("A development worker already owns this database")
        recover(db)
        yield FakeWorker(db, delay, fail_request)


if __name__ == "__main__":
    with scheduler(
        float(os.getenv("OFFSCRIPT_JOB_SECONDS", "8")),
        int(os.getenv("OFFSCRIPT_FAIL_REQUEST", "0")),
    ) as worker:
        while True:
            worker.tick(monotonic())
            sleep(0.25)
