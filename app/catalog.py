import psycopg
from psycopg.rows import DictRow, dict_row

from app.contracts import Cut, Media, MediaStore, NewNote, Note, Notes, NoteStatus

type DB = psycopg.Connection[DictRow]


def connect() -> DB:
    return psycopg.connect(row_factory=dict_row)


class Problem(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status


def find_cut(db: DB, cut_id: int) -> DictRow:
    row = db.execute("SELECT * FROM cuts WHERE id = %s", (cut_id,)).fetchone()
    if row is None:
        raise Problem(404, "Cut not found")
    return row


class Catalog:
    def __init__(self, notes: Notes | None, media: MediaStore | None) -> None:
        self.notes = notes
        self.media = media

    def cuts(self) -> list[Cut]:
        with connect() as db:
            return [Cut(**row) for row in db.execute("SELECT * FROM cuts ORDER BY id")]

    def cut(self, cut_id: int) -> Cut:
        with connect() as db:
            return Cut(**find_cut(db, cut_id))

    def asset(self, cut_id: int) -> Media:
        with connect() as db:
            version = find_cut(db, cut_id)["media_version"]
        asset = self.media.resolve(version) if self.media else None
        if asset is None or not asset.path.is_file():
            raise Problem(404, "Media not found")
        return asset

    def create_note(self, cut_id: int, note: NewNote) -> Note:
        if note.at_frame >= self.cut(cut_id).total_frames:
            raise Problem(422, "Frame outside the cut")
        if self.notes is None:
            raise Problem(501, "Notes adapter not configured")
        return self.notes.create(cut_id, note)

    def list_notes(self, cut_id: int, status: NoteStatus | None) -> list[Note]:
        self.cut(cut_id)
        if self.notes is None:
            raise Problem(501, "Notes adapter not configured")
        return self.notes.list_for_cut(cut_id, status)
