"""Polling dispatch for a worker. No rendering or filesystem access here."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager

from app.catalog import DB, connect
from app.contracts import Draft, Snapshot, Work
from app.revisions import lock_request, skip


def owns(db: DB, work: Work, *states: str) -> bool:
    row = db.execute(
        """
        SELECT r.status FROM revision_requests r JOIN revision_jobs j ON j.request_id = r.id
        WHERE r.id = %s AND j.attempt = %s
    """,
        (work.request_id, work.attempt),
    ).fetchone()
    return row is not None and row["status"] in states


class PostgresDispatch:
    def __init__(self, session: DB | None = None) -> None:
        self.session = session

    @contextmanager
    def transaction(self) -> Iterator[DB]:
        # A worker with a session lock must never reconnect behind its back.
        if self.session is None:
            with connect() as db:
                yield db
        else:
            with self.session.transaction():
                yield self.session

    def claim(self) -> Work | None:
        with self.transaction() as db:
            # Skip a busy video rather than blocking dispatch for unrelated videos.
            row = db.execute("""
                SELECT r.id FROM revision_requests r
                JOIN cuts source ON source.id = r.chain_id
                LEFT JOIN revision_requests p ON p.id = r.predecessor_id
                WHERE r.status = 'queued' AND (p.id IS NULL OR p.status = 'succeeded')
                ORDER BY r.id LIMIT 1 FOR UPDATE OF source SKIP LOCKED
            """).fetchone()
            if not row:
                return None
            # Recheck in a fresh READ COMMITTED snapshot after taking the lock.
            job = db.execute(
                """
                UPDATE revision_requests r SET status = 'running'
                FROM revision_jobs j WHERE j.request_id = r.id
                  AND r.id = %s AND r.status = 'queued'
                  AND (r.predecessor_id IS NULL OR EXISTS (
                    SELECT FROM revision_requests p
                    WHERE p.id = r.predecessor_id AND p.status = 'succeeded'))
                RETURNING j.attempt, COALESCE((
                    SELECT result_draft_id FROM revision_requests WHERE id = r.predecessor_id
                ), r.chain_id) AS input_cut_id
            """,
                (row["id"],),
            ).fetchone()
            if not job:
                return None
            notes = db.execute(
                """
                SELECT * FROM revision_snapshots WHERE request_id = %s
                ORDER BY at_frame, note_id
            """,
                (row["id"],),
            )
            return Work(
                row["id"],
                job["attempt"],
                job["input_cut_id"],
                tuple(Snapshot(**note) for note in notes),
            )

    def stopping(self, work: Work) -> bool:
        # The durable canceling state is the stop signal. Stale attempts also stop.
        with self.transaction() as db:
            return not owns(db, work, "running")

    def stopped(self, work: Work, discard: Callable[[int, int], None]) -> bool:
        """After stopping, discard only this attempt's private scratch output."""
        with self.transaction() as db:
            lock_request(db, work.request_id)
            if not owns(db, work, "canceling"):
                return False
            discard(work.request_id, work.attempt)
            skip(db, work.request_id)
            return True

    def publish(self, work: Work, draft: Draft) -> bool:
        with self.transaction() as db:
            chain = lock_request(db, work.request_id)
            if not owns(db, work, "running"):
                return False
            result = db.execute(
                """
                INSERT INTO cuts (source_cut_id, title, media_version, fps_num, fps_den, total_frames)
                VALUES (%s, %s, %s, %s, %s, %s) RETURNING id
            """,
                (
                    chain,
                    draft.title,
                    draft.media_version,
                    draft.fps_num,
                    draft.fps_den,
                    draft.total_frames,
                ),
            ).fetchone()
            assert result
            db.execute(
                """
                UPDATE revision_requests SET status = 'succeeded', result_draft_id = %s
                WHERE id = %s
            """,
                (result["id"], work.request_id),
            )
            return True

    def fail(self, work: Work) -> bool:
        with self.transaction() as db:
            chain = lock_request(db, work.request_id)
            if not owns(db, work, "running", "canceling"):
                return False
            db.execute(
                "UPDATE revision_requests SET status = 'failed' WHERE id = %s",
                (work.request_id,),
            )
            db.execute(
                """
                UPDATE revision_requests SET status = 'failed', failed_request_id = %s
                WHERE chain_id = %s AND status = 'queued' AND id > %s
            """,
                (work.request_id, chain, work.request_id),
            )
            return True
