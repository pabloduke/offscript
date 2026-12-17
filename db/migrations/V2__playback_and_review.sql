-- A source cut is the stable video identity and the lock for its revision chain.
-- Drafts point directly to that source, never to another draft.
ALTER TABLE cuts
    ADD COLUMN source_cut_id bigint REFERENCES cuts,
    ADD COLUMN media_version uuid NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    ADD COLUMN fps_num integer NOT NULL DEFAULT 30 CHECK (fps_num > 0),
    ADD COLUMN fps_den integer NOT NULL DEFAULT 1 CHECK (fps_den > 0),
    ADD COLUMN total_frames bigint NOT NULL DEFAULT 2700 CHECK (total_frames > 0);

-- The defaults above backfill V1 rows only. New cuts declare their own timing.
ALTER TABLE cuts ALTER COLUMN fps_num DROP DEFAULT,
    ALTER COLUMN fps_den DROP DEFAULT, ALTER COLUMN total_frames DROP DEFAULT;

CREATE TABLE notes (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cut_id bigint NOT NULL REFERENCES cuts,
    at_frame bigint NOT NULL CHECK (at_frame >= 0),
    body text NOT NULL CHECK (body ~ '[^[:space:]]'),
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved'))
);
CREATE INDEX notes_by_frame ON notes (cut_id, at_frame, id);

CREATE TABLE revision_requests (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    chain_id bigint NOT NULL REFERENCES cuts,
    cut_id bigint NOT NULL REFERENCES cuts,
    submission_key text NOT NULL CHECK (btrim(submission_key) <> ''),
    UNIQUE (cut_id, submission_key),
    UNIQUE (chain_id, id),
    -- Replays return the original link even after cancellation rewires the queue.
    submitted_after bigint REFERENCES revision_requests,
    predecessor_id bigint,
    FOREIGN KEY (chain_id, predecessor_id) REFERENCES revision_requests (chain_id, id),
    CHECK (predecessor_id < id),
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','running','canceling','canceled','succeeded','failed')),
    result_draft_id bigint UNIQUE REFERENCES cuts,
    CHECK ((status = 'succeeded') = (result_draft_id IS NOT NULL)),
    failed_request_id bigint REFERENCES revision_requests,
    CHECK (failed_request_id IS NULL OR status = 'failed')
);
CREATE UNIQUE INDEX one_active_attempt ON revision_requests (chain_id)
    WHERE status IN ('running', 'canceling');

-- The assignment is the snapshot. Neither edits nor retries update this table.
CREATE TABLE revision_snapshots (
    request_id bigint NOT NULL,
    chain_id bigint NOT NULL,
    FOREIGN KEY (chain_id, request_id) REFERENCES revision_requests (chain_id, id),
    note_id bigint NOT NULL REFERENCES notes,
    PRIMARY KEY (chain_id, note_id),
    body text NOT NULL,
    cut_id bigint NOT NULL REFERENCES cuts,
    media_version uuid NOT NULL,
    at_frame bigint NOT NULL CHECK (at_frame >= 0),
    fps_num integer NOT NULL CHECK (fps_num > 0),
    fps_den integer NOT NULL CHECK (fps_den > 0)
);
CREATE INDEX snapshots_by_request ON revision_snapshots (request_id, at_frame, note_id);

CREATE FUNCTION reject_snapshot_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Revision snapshots are immutable';
END;
$$;
CREATE TRIGGER immutable_snapshots BEFORE UPDATE OR DELETE ON revision_snapshots
    FOR EACH ROW EXECUTE FUNCTION reject_snapshot_change();

-- A retry increments the attempt, fencing out late results from the old worker.
CREATE TABLE revision_jobs (
    request_id bigint PRIMARY KEY REFERENCES revision_requests,
    attempt integer NOT NULL DEFAULT 1 CHECK (attempt > 0)
);

CREATE VIEW revision_status AS
SELECT r.*, ARRAY(
    SELECT note_id FROM revision_snapshots s WHERE s.request_id = r.id
    ORDER BY at_frame, note_id
) AS note_ids
FROM revision_requests r;
