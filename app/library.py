"""Read-only episode and historical feedback views."""

from typing import Any

from app.catalog import Problem, connect, find_cut

type Row = dict[str, Any]


def episodes() -> list[Row]:
    with connect() as db:
        return list(
            db.execute("""SELECT e.id,e.title,s.title AS series FROM episodes e
            LEFT JOIN series s ON s.id=e.series_id ORDER BY e.id DESC""")
        )


def episode(id: int) -> Row:
    with connect() as db:
        row = db.execute(
            """SELECT e.id,e.title,s.title AS series FROM episodes e
            LEFT JOIN series s ON s.id=e.series_id WHERE e.id=%s""",
            (id,),
        ).fetchone()
        if not row:
            raise Problem(404, "Episode not found")
        row["cuts"] = list(
            db.execute(
                """SELECT c.id,c.title,c.fps_num,c.fps_den,c.total_frames,b.rev,b.script_id,
             c.source_cut_id FROM cuts c JOIN bindings b ON b.cut_id=coalesce(c.source_cut_id,c.id)
             JOIN scripts s ON b.script_id=s.id WHERE s.episode_id=%s
             ORDER BY c.source_cut_id IS NOT NULL,c.id DESC""",
                (id,),
            )
        )
        row["versions"] = list(
            db.execute(
                """SELECT v.script_id,s.title,v.rev,v.summary,v.created,
            jsonb_array_length(v.shots) AS count FROM script_versions v JOIN scripts s ON s.id=v.script_id
            WHERE s.episode_id=%s ORDER BY v.script_id,v.rev DESC""",
                (id,),
            )
        )
        return row


def version(id: int, rev: int) -> Row:
    with connect() as db:
        row = db.execute(
            """SELECT s.episode_id,s.title,v.* FROM scripts s JOIN script_versions v ON s.id=v.script_id
            WHERE s.id=%s AND v.rev=%s""",
            (id, rev),
        ).fetchone()
        if not row:
            raise Problem(404, "Revision not found")
        return row


def observations(id: int) -> list[Row]:
    with connect() as db:
        find_cut(db, id)
        return list(
            db.execute(
                """SELECT * FROM observations WHERE cut_id=%s
             ORDER BY seconds NULLS LAST,created,legacy_id""",
                (id,),
            )
        )


def screenplay(id: int) -> Row | None:
    with connect() as db:
        row = db.execute(
            """SELECT s.episode_id,b.script_id,b.rev,b.timings,v.shots,c.source_cut_id
            FROM cuts c JOIN bindings b ON b.cut_id=coalesce(c.source_cut_id,c.id)
            JOIN scripts s ON s.id=b.script_id
            LEFT JOIN script_versions v ON v.script_id=b.script_id AND b.rev=v.rev WHERE c.id=%s""",
            (id,),
        ).fetchone()
        if row:
            shots = {shot["id"]: shot for shot in row.pop("shots") or []}
            row["ranges"] = [
                {"start": start, "end": end, "shot": shots.get(key, {"scene": key})}
                for start, end, key in row.pop("timings")
            ]
        return row
