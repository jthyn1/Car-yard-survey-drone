import os
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_log (
    seq         INTEGER PRIMARY KEY,
    entity_type TEXT NOT NULL,
    entity_id   TEXT NOT NULL,
    action      TEXT NOT NULL,
    actor       TEXT NOT NULL,
    before      TEXT,
    after       TEXT,
    ts          TEXT NOT NULL,
    prev_hash   TEXT NOT NULL,
    hash        TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;

-- Written only by app/ingest.py (A3). One upload per mission.
CREATE TABLE IF NOT EXISTS upload (
    upload_id    TEXT PRIMARY KEY,
    mission_id   TEXT NOT NULL UNIQUE,
    section_id   TEXT NOT NULL,
    device_id    TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('open', 'committed')),
    created_at   TEXT NOT NULL,
    committed_at TEXT
);
CREATE TABLE IF NOT EXISTS frame (
    upload_id   TEXT NOT NULL REFERENCES upload (upload_id),
    frame_id    TEXT NOT NULL,
    stall_id    TEXT NOT NULL,
    view_type   TEXT NOT NULL CHECK (view_type IN ('overhead', 'oblique', 'engine_bay')),
    capture_ts  TEXT NOT NULL,
    sha256      TEXT NOT NULL,
    size        INTEGER NOT NULL,
    stored      INTEGER NOT NULL DEFAULT 0,
    received_at TEXT,
    PRIMARY KEY (upload_id, frame_id)
);

-- Written only by app/publication.py (A9, DD-03). History lives in the audit log.
CREATE TABLE IF NOT EXISTS inventory_entry (
    entry_id            TEXT PRIMARY KEY,
    stall_id            TEXT NOT NULL,
    make                TEXT NOT NULL,
    model               TEXT NOT NULL,
    year_from           INTEGER NOT NULL,
    year_to             INTEGER NOT NULL CHECK (year_from <= year_to),
    color               TEXT NOT NULL,
    condition           TEXT NOT NULL CHECK (condition IN ('MOSTLY_INTACT', 'PARTIALLY_STRIPPED', 'HEAVILY_STRIPPED')),
    visibility          TEXT NOT NULL CHECK (visibility IN ('active', 'verification-pending-removal', 'removed')),
    basis               TEXT NOT NULL CHECK (basis IN ('human-approved', 'human-corrected', 'auto-published')),
    last_verified_at    TEXT NOT NULL,
    source_candidate_id TEXT NOT NULL,
    approved_by         TEXT NOT NULL,
    approved_at         TEXT NOT NULL,
    version             INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_per_stall ON inventory_entry (stall_id) WHERE visibility = 'active';

-- DD-11: the only thing the public API reads. Column list is the whitelist.
CREATE VIEW IF NOT EXISTS public_listing AS
SELECT make, model, year_from, year_to, color, condition, stall_id, last_verified_at
FROM inventory_entry
WHERE visibility = 'active' AND basis IN ('human-approved', 'human-corrected');
"""


def connect(path=None):
    conn = sqlite3.connect(path or os.environ.get("DB_PATH", "data/app.db"), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn
