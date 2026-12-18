CREATE TABLE assets (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    sha256 text UNIQUE NOT NULL CHECK (sha256 ~ '^[a-f0-9]{64}$'),
    path text UNIQUE NOT NULL,
    size bigint NOT NULL CHECK (size > 0),
    mime text NOT NULL
);
CREATE TABLE series (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    title text UNIQUE NOT NULL
);
CREATE TABLE episodes (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    series_id bigint REFERENCES series,
    title text NOT NULL
);
CREATE TABLE scripts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    legacy_id text UNIQUE NOT NULL,
    episode_id bigint NOT NULL REFERENCES episodes,
    title text NOT NULL,
    import_digest text NOT NULL
);
CREATE TABLE script_versions (
    script_id bigint REFERENCES scripts,
    rev integer CHECK (rev > 0),
    created timestamptz NOT NULL,
    summary text NOT NULL,
    shots jsonb NOT NULL CHECK (jsonb_typeof(shots) = 'array'),
    source jsonb NOT NULL,
    PRIMARY KEY (script_id, rev)
);
-- A simulated draft inherits the binding of its source, never another episode cut.
CREATE TABLE bindings (
    cut_id bigint PRIMARY KEY REFERENCES cuts,
    legacy_id text UNIQUE NOT NULL,
    asset_id uuid NOT NULL REFERENCES assets,
    script_id bigint NOT NULL REFERENCES scripts,
    rev integer,
    timings jsonb NOT NULL CHECK (jsonb_typeof(timings) = 'array'),
    metadata jsonb NOT NULL,
    FOREIGN KEY (script_id, rev) REFERENCES script_versions
);
-- History is deliberately separate from notes eligible for submission.
CREATE TABLE observations (
    legacy_id text PRIMARY KEY,
    cut_id bigint NOT NULL REFERENCES bindings,
    body text NOT NULL,
    seconds numeric,
    at_frame bigint CHECK (at_frame >= 0),
    created timestamptz NOT NULL,
    updated timestamptz NOT NULL,
    processing jsonb,
    CHECK ((seconds IS NULL) = (at_frame IS NULL))
);
