"""Import one immutable, script-linked selection from a local library."""

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
from contextlib import closing
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any

from psycopg.types.json import Jsonb

from app.catalog import DB, connect
from app.storage import contained, digest, store

type Record = dict[str, Any]


def probe(path: Path) -> tuple[Fraction, int]:
    raw = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "V:0",
            "-show_entries",
            "stream=avg_frame_rate,r_frame_rate,nb_frames,start_time",
            "-of",
            "json",
            str(path),
        ]
    )
    stream = json.loads(raw)["streams"][0]
    fps = Fraction(stream["avg_frame_rate"])
    count = int(stream["nb_frames"])
    if (
        fps <= 0
        or fps != Fraction(stream["r_frame_rate"])
        or count <= 0
        or float(stream.get("start_time", 0)) != 0
    ):
        raise ValueError("Pilot requires constant frame rate and zero start time")
    return fps, count


def inventory(db: sqlite3.Connection, source: Path) -> Record:
    names = {r["filename"] for r in db.execute("SELECT filename FROM videos")}
    thumbs = {r["thumbnail"] for r in db.execute("SELECT thumbnail FROM videos")}
    report: Record = {
        "scripts": [
            dict(r) for r in db.execute("SELECT id,title FROM scripts ORDER BY id")
        ]
    }
    for folder, registered in [("media", names), ("thumbnails", thumbs)]:
        actual = {p.name for p in (source / folder).iterdir() if p.is_file()}
        report[folder] = {
            "registered": len(registered),
            "missing": sorted(registered - actual),
            "extra": sorted(actual - registered),
        }
    return report


def read_script(
    db: sqlite3.Connection, source: Path, key: str, series: str | None
) -> Record:
    script = db.execute("SELECT title FROM scripts WHERE id=?", (key,)).fetchone()
    if not script:
        raise ValueError("Unknown script")
    versions = [
        dict(r)
        for r in db.execute(
            "SELECT * FROM script_versions WHERE script=? ORDER BY rev", (key,)
        )
    ]
    shot_ids = {}
    for v in versions:
        v["shots"] = json.loads(v["shots"])
        v["source"] = json.loads(v["source"])
        shot_ids[v["rev"]] = {s["id"] for s in v["shots"]}
        if len(shot_ids[v["rev"]]) != len(v["shots"]):
            raise ValueError("Duplicate shot ID")
    cuts = []
    for row in db.execute(
        """SELECT v.*,s.rev,s.timings FROM videos v JOIN script_cuts s ON v.id=s.video_id
            WHERE s.script=? ORDER BY v.created,v.id""",
        (key,),
    ):
        video = dict(row)
        rev = video.pop("rev")
        timings = json.loads(video.pop("timings"))
        path = contained(source / "media", video["filename"])
        if path.suffix.lower() != ".mp4" or path.stat().st_size != video["size"]:
            raise ValueError("Expected an intact MP4")
        fps, count = probe(path)
        last = 0.0
        for start, end, shot in timings:
            if not (last <= start < end <= video["duration"]) or (
                rev is not None and shot not in shot_ids[rev]
            ):
                raise ValueError("Invalid timing or missing shot")
            last = end
        comments = []
        for c in db.execute(
            "SELECT * FROM comments WHERE video_id=? ORDER BY id", (video["id"],)
        ):
            comment = dict(c)
            job = db.execute(
                "SELECT * FROM script_jobs WHERE comment_id=?", (c["id"],)
            ).fetchone()
            comment["processing"] = dict(job) if job else None
            t = c["timestamp"]
            if t is not None and not 0 <= t <= video["duration"]:
                raise ValueError("Comment outside video")
            comment["frame"] = (
                None if t is None else min(count - 1, int(Fraction(str(t)) * fps))
            )
            comments.append(comment)
        cuts.append(
            {
                "video": video,
                "rev": rev,
                "timings": timings,
                "comments": comments,
                "sha": digest(path),
                "num": fps.numerator,
                "den": fps.denominator,
                "frames": count,
            }
        )
    if not versions or not cuts:
        raise ValueError("Expected a script with revisions and linked cuts")
    return {
        "title": script["title"],
        "key": key,
        "series": series,
        "versions": versions,
        "cuts": cuts,
    }


def register(db: DB, data: Record, source: Path, root: Path, dry: bool) -> Record:
    checksum = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    db.execute("SELECT pg_advisory_xact_lock(hashtext('offscript.legacy'))")
    previous = db.execute(
        "SELECT import_digest,episode_id FROM scripts WHERE legacy_id=%s",
        (data["key"],),
    ).fetchone()
    report: Record = {
        "cuts": len(data["cuts"]),
        "revisions": len(data["versions"]),
        "comments": sum(len(c["comments"]) for c in data["cuts"]),
        "digest": checksum,
    }
    if previous:
        if previous["import_digest"] != checksum:
            raise ValueError(
                "Legacy selection changed. Import into a fresh pilot instead of overwriting history."
            )
        verify(db, root)
        return dict(report, status="unchanged", episode=previous["episode_id"])
    if dry:
        return dict(report, status="preview")
    series_id = None
    if data["series"]:
        series_id = db.execute(
            """INSERT INTO series(title) VALUES (%s)
            ON CONFLICT(title) DO UPDATE SET title=EXCLUDED.title RETURNING id""",
            (data["series"],),
        ).fetchone()
    episode = db.execute(
        "INSERT INTO episodes(series_id,title) VALUES (%s,%s) RETURNING id",
        (series_id["id"] if series_id else None, data["title"]),
    ).fetchone()
    assert episode
    script = db.execute(
        """INSERT INTO scripts(legacy_id,episode_id,title,import_digest) VALUES (%s,%s,%s,%s) RETURNING id""",
        (data["key"], episode["id"], data["title"], checksum),
    ).fetchone()
    assert script
    for v in data["versions"]:
        db.execute(
            "INSERT INTO script_versions VALUES (%s,%s,%s,%s,%s,%s)",
            (
                script["id"],
                v["rev"],
                v["created"],
                v["summary"],
                Jsonb(v["shots"]),
                Jsonb(v["source"]),
            ),
        )
    for c in data["cuts"]:
        v = c["video"]
        relative = store(root, contained(source / "media", v["filename"]), c["sha"])
        asset = db.execute(
            """INSERT INTO assets(sha256,path,size,mime) VALUES (%s,%s,%s,'video/mp4')
            ON CONFLICT(sha256) DO UPDATE SET sha256=EXCLUDED.sha256 RETURNING id""",
            (c["sha"], relative, v["size"]),
        ).fetchone()
        assert asset
        cut = db.execute(
            "INSERT INTO cuts(title,fps_num,fps_den,total_frames) VALUES (%s,%s,%s,%s) RETURNING id",
            (v["title"], c["num"], c["den"], c["frames"]),
        ).fetchone()
        assert cut
        db.execute(
            "INSERT INTO bindings VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (
                cut["id"],
                v["id"],
                asset["id"],
                script["id"],
                c["rev"],
                Jsonb(c["timings"]),
                Jsonb(v),
            ),
        )
        for note in c["comments"]:
            db.execute(
                "INSERT INTO observations VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    note["id"],
                    cut["id"],
                    note["body"],
                    note["timestamp"],
                    note["frame"],
                    note["created"],
                    note["updated"],
                    Jsonb(note["processing"]) if note["processing"] else None,
                ),
            )
    return dict(report, status="imported", episode=episode["id"])


def verify(db: DB, root: Path) -> Record:
    for row in db.execute("SELECT * FROM assets"):
        path = contained(root, row["path"])
        if path.stat().st_size != row["size"] or digest(path) != row["sha256"]:
            raise ValueError(f"Asset failed verification {row['id']}")
    stats = db.execute("""SELECT (SELECT count(*) FROM bindings) cuts,
        (SELECT count(*) FROM assets) assets,(SELECT count(*) FROM observations) comments,
        (SELECT count(*) FROM script_versions) revisions""").fetchone()
    assert stats
    return dict(stats, status="verified")


def run(args: argparse.Namespace) -> Record:
    root = Path(os.environ["OFFSCRIPT_ASSETS"])
    if args.command == "verify-import":
        with connect() as db:
            return verify(db, root)
    source = args.source.resolve()
    with closing(
        sqlite3.connect((source / "library.sqlite").as_uri() + "?mode=ro", uri=True)
    ) as legacy:
        legacy.row_factory = sqlite3.Row
        legacy.execute("BEGIN")
        report = inventory(legacy, source)
        if args.script:
            data = read_script(legacy, source, args.script, args.series)
            with connect() as db:
                report["selection"] = register(db, data, source, root, args.dry_run)
        elif not args.dry_run:
            raise ValueError("Select --script or use --dry-run for inventory")
        return report


def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("verify-import")
    legacy = commands.add_parser("import-legacy")
    legacy.add_argument("--source", type=Path, required=True)
    legacy.add_argument("--script")
    legacy.add_argument("--series")
    legacy.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        result = run(args)
    except (
        ValueError,
        OSError,
        sqlite3.Error,
        subprocess.SubprocessError,
        KeyError,
        IndexError,
    ) as exc:
        result = {"error": str(exc)}
    report = Path("/reports") / datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f.json")
    report.write_text(json.dumps(result, indent=2))
    print(
        report.name,
        result.get(
            "selection", result if "media" not in result else "Inventory complete"
        ),
    )
    if "error" in result:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
