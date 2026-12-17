from pathlib import Path
from uuid import UUID

from app.catalog import connect
from app.contracts import Media, NewNote, Note, NoteStatus


class LocalMediaStore:
    """Resolve media versions to cut-<id>.mp4 under a trusted local directory."""

    def __init__(self, root: Path, *, share_source: bool = False) -> None:
        self.root = root
        self.share_source = share_source

    def resolve(self, version: UUID) -> Media | None:
        with connect() as db:
            cut = db.execute(
                "SELECT id, source_cut_id FROM cuts WHERE media_version = %s",
                (version,),
            ).fetchone()
        if cut is None:
            return None

        # Only the development fake worker publishes drafts without their own file.
        file_id = cut["id"]
        if self.share_source and cut["source_cut_id"] is not None:
            file_id = cut["source_cut_id"]
        path = self.root / f"cut-{file_id}.mp4"
        return Media(path, "video/mp4") if path.is_file() else None


class PostgresNotes:
    """Persist catalog-validated notes independently of revision assignments."""

    def create(self, cut_id: int, note: NewNote) -> Note:
        with connect() as db:
            row = db.execute(
                """
                INSERT INTO notes (cut_id, at_frame, body)
                VALUES (%s, %s, %s)
                RETURNING id, cut_id, at_frame, body, status
                """,
                (cut_id, note.at_frame, note.body),
            ).fetchone()
            assert row is not None
            return Note(**row)

    def list_for_cut(self, cut_id: int, status: NoteStatus | None) -> list[Note]:
        with connect() as db:
            rows = db.execute(
                """
                SELECT id, cut_id, at_frame, body, status
                FROM notes
                WHERE cut_id = %s AND (%s::text IS NULL OR status = %s)
                ORDER BY at_frame, id
                """,
                (cut_id, status, status),
            )
            return [Note(**row) for row in rows]
