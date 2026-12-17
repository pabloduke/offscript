"""Reference notes adapter mounted only by development and contract tests."""

from app.catalog import connect
from app.contracts import NewNote, Note, NoteStatus
from app.main import create_app


class FixtureNotes:
    def create(self, cut_id: int, note: NewNote) -> Note:
        with connect() as db:
            row = db.execute(
                """
                INSERT INTO notes (cut_id, at_frame, body) VALUES (%s, %s, %s)
                RETURNING *
            """,
                (cut_id, note.at_frame, note.body),
            ).fetchone()
            assert row
            return Note(**row)

    def list_for_cut(self, cut_id: int, status: NoteStatus | None) -> list[Note]:
        with connect() as db:
            rows = db.execute(
                """
                SELECT * FROM notes WHERE cut_id = %s AND (%s::text IS NULL OR status = %s)
                ORDER BY at_frame, id
            """,
                (cut_id, status, status),
            )
            return [Note(**row) for row in rows]


app = create_app(notes=FixtureNotes())
