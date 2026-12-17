BEGIN;

-- Keep the marker independent of the cuts so even deleting both is persistent.
CREATE TABLE IF NOT EXISTS dev_seeds (name text PRIMARY KEY);
WITH first_run AS (
    INSERT INTO dev_seeds (name) VALUES ('sample_cuts')
    ON CONFLICT DO NOTHING
    RETURNING name
)
INSERT INTO cuts (title)
SELECT samples.title
FROM first_run CROSS JOIN (VALUES ('After the Rain'), ('Night Train')) AS samples(title)
WHERE NOT EXISTS (SELECT FROM cuts);

COMMIT;
