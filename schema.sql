-- Tables for the ED crowding data. Safe to run again: nothing is replaced.
-- Every time is a timestamptz, which PostgreSQL stores as UTC.

-- One row per hospital we have ever seen.
CREATE TABLE IF NOT EXISTS hospital (
    hospital_id integer PRIMARY KEY,  -- NSW Health's own ID, e.g. 209 = Westmead
    name        text NOT NULL,
    district    text                  -- Local Health District
);

-- One row per download time. Its readings come from Westmead's report and,
-- for New Maitland, a second file saved with the same time.
CREATE TABLE IF NOT EXISTS snapshot (
    fetched_at         timestamptz PRIMARY KEY,  -- from the file name
    file_name          text NOT NULL UNIQUE,     -- the first file loaded for this time, under data/raw/
    hospitals_expected integer,                  -- how many hospitals the source says report
    hospitals_found    integer NOT NULL          -- how many hospitals have a reading at this time
);

-- One row per raw file loaded, so that no file is loaded twice.
CREATE TABLE IF NOT EXISTS raw_file (
    file_name  text PRIMARY KEY,                        -- path under data/raw/
    fetched_at timestamptz NOT NULL REFERENCES snapshot
);
-- A database loaded before raw_file existed has its files only in snapshot.
INSERT INTO raw_file (file_name, fetched_at)
SELECT file_name, fetched_at FROM snapshot ON CONFLICT DO NOTHING;

-- One row per hospital per snapshot. The primary key is what makes a second
-- load of the same file add nothing.
CREATE TABLE IF NOT EXISTS reading (
    fetched_at           timestamptz NOT NULL REFERENCES snapshot,
    hospital_id          integer     NOT NULL REFERENCES hospital,
    raw_wait_count       integer,                         -- exactly as published, even if invalid
    wait_count           integer CHECK (wait_count >= 0), -- NULL when missing or invalid, never 0
    minutes_since_update integer,                         -- as published
    source_updated_at    timestamptz,                     -- when NSW Health last updated the figure;
                                                          -- to within a minute, except for the requested hospital
    PRIMARY KEY (fetched_at, hospital_id)
);
