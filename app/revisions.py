"""Transactional queue. All changes for one video lock its source row first."""

from psycopg.rows import DictRow

from app.catalog import DB, Problem, connect, find_cut
from app.contracts import Batch, DependencyFailure, Revision, Submission, WorkerFailure


def chain_for(db: DB, cut_id: int) -> int:
    return find_cut(db, cut_id)["source_cut_id"] or cut_id


def lock_chain(db: DB, chain: int) -> None:
    db.execute("SELECT id FROM cuts WHERE id = %s FOR UPDATE", (chain,))


def lock_request(db: DB, request_id: int) -> int:
    row = db.execute(
        "SELECT chain_id FROM revision_requests WHERE id = %s", (request_id,)
    ).fetchone()
    if not row:
        raise Problem(404, "Request not found")
    chain = int(row["chain_id"])
    lock_chain(db, chain)
    return chain


def status(row: DictRow) -> Revision:
    error: DependencyFailure | WorkerFailure | None = None
    if row["failed_request_id"]:
        error = DependencyFailure(failed_request_id=row["failed_request_id"])
    elif row["status"] == "failed":
        error = WorkerFailure()
    return Revision(**row, error=error)


def get_status(db: DB, request_id: int) -> Revision:
    row = db.execute(
        "SELECT * FROM revision_status WHERE id = %s", (request_id,)
    ).fetchone()
    if not row:
        raise Problem(404, "Request not found")
    return status(row)


def skip(db: DB, request_id: int) -> None:
    """Unlink a queued or confirmed-stopped request without erasing history."""
    db.execute(
        "UPDATE revision_requests SET status = 'canceled' WHERE id = %s", (request_id,)
    )
    db.execute(
        """
        UPDATE revision_requests AS successor SET predecessor_id = skipped.predecessor_id
        FROM revision_requests AS skipped
        WHERE skipped.id = %s AND successor.predecessor_id = skipped.id
          AND successor.status = 'queued'
    """,
        (request_id,),
    )


class Revisions:
    def get(self, request_id: int) -> Revision:
        with connect() as db:
            return get_status(db, request_id)

    def history(self, cut_id: int) -> list[Revision]:
        with connect() as db:
            chain = chain_for(db, cut_id)
            return [
                status(row)
                for row in db.execute(
                    "SELECT * FROM revision_status WHERE chain_id = %s ORDER BY id",
                    (chain,),
                )
            ]

    def submit(self, cut_id: int, key: str) -> Submission:
        with connect() as db:
            chain = chain_for(db, cut_id)
            lock_chain(db, chain)
            replay = db.execute(
                """
                SELECT id, chain_id, submitted_after AS predecessor_id, note_ids
                FROM revision_status WHERE cut_id = %s AND submission_key = %s
            """,
                (cut_id, key),
            ).fetchone()
            if replay:
                return Submission(**replay)

            tail = db.execute(
                """
                SELECT id, status, failed_request_id FROM revision_requests
                WHERE chain_id = %s AND status <> 'canceled' ORDER BY id DESC LIMIT 1
            """,
                (chain,),
            ).fetchone()
            predecessor = tail["id"] if tail else None
            created = db.execute(
                """
                INSERT INTO revision_requests
                    (chain_id, cut_id, submission_key, predecessor_id, submitted_after)
                VALUES (%s, %s, %s, %s, %s) RETURNING id
            """,
                (chain, cut_id, key, predecessor, predecessor),
            ).fetchone()
            assert created
            request_id = created["id"]
            snapshots = db.execute(
                """
                INSERT INTO revision_snapshots
                    (request_id, chain_id, note_id, body, cut_id, media_version,
                     at_frame, fps_num, fps_den)
                SELECT %s, %s, n.id, n.body, c.id, c.media_version,
                       n.at_frame, c.fps_num, c.fps_den
                FROM notes n JOIN cuts c ON n.cut_id = c.id
                WHERE n.cut_id = %s AND n.status = 'open'
                ON CONFLICT (chain_id, note_id) DO NOTHING
            """,
                (request_id, chain, cut_id),
            )
            if not snapshots.rowcount:
                raise Problem(409, "No unsubmitted open notes in this chain")

            db.execute(
                "INSERT INTO revision_jobs (request_id) VALUES (%s)", (request_id,)
            )
            if tail and tail["status"] == "failed":
                # A new submission cannot implicitly retry an already failed chain.
                db.execute(
                    """
                    UPDATE revision_requests SET status = 'failed', failed_request_id = %s
                    WHERE id = %s
                """,
                    (tail["failed_request_id"] or predecessor, request_id),
                )
            return Submission(
                id=request_id,
                chain_id=chain,
                predecessor_id=predecessor,
                note_ids=get_status(db, request_id).note_ids,
            )

    def retry(self, request_id: int) -> Batch:
        with connect() as db:
            chain = lock_request(db, request_id)
            failed = get_status(db, request_id)
            if failed.status != "failed" or isinstance(failed.error, DependencyFailure):
                raise Problem(409, "Retry the request that failed")
            rows = db.execute(
                """
                UPDATE revision_requests SET status = 'queued', failed_request_id = NULL
                WHERE chain_id = %s AND status = 'failed'
                  AND (id = %s OR failed_request_id = %s) RETURNING id
            """,
                (chain, request_id, request_id),
            )
            ids = sorted(row["id"] for row in rows)
            db.execute(
                "UPDATE revision_jobs SET attempt = attempt + 1 WHERE request_id = ANY(%s)",
                (ids,),
            )
            return Batch(request_ids=ids)

    def cancel(self, request_id: int) -> Revision:
        with connect() as db:
            lock_request(db, request_id)
            current = get_status(db, request_id)
            match current.status:
                case "queued":
                    skip(db, request_id)
                case "running":
                    db.execute(
                        "UPDATE revision_requests SET status = 'canceling' WHERE id = %s",
                        (request_id,),
                    )
                case "succeeded" | "failed":
                    raise Problem(409, "Request already completed")
                case _:
                    return current
            return get_status(db, request_id)

    def cancel_all(self, cut_id: int) -> Batch:
        with connect() as db:
            chain = chain_for(db, cut_id)
            lock_chain(db, chain)
            rows = db.execute(
                """
                UPDATE revision_requests
                SET status = CASE WHEN status = 'queued' THEN 'canceled' ELSE 'canceling' END
                WHERE chain_id = %s AND status IN ('queued', 'running', 'canceling')
                RETURNING id
            """,
                (chain,),
            )
            return Batch(request_ids=sorted(row["id"] for row in rows))
