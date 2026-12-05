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

-- Written only by app/frameprep.py (A4). One row per manifest frame once it has been checked.
CREATE TABLE IF NOT EXISTS prepared_frame (
    upload_id    TEXT NOT NULL,
    frame_id     TEXT NOT NULL,
    result       TEXT NOT NULL CHECK (result IN ('usable', 'BLUR', 'EXPOSURE', 'REDACTION_FAILED')),
    blur         REAL,
    clipped      REAL,
    faces        INTEGER,
    plates       INTEGER,
    image_id     TEXT,
    prep_version TEXT NOT NULL,
    PRIMARY KEY (upload_id, frame_id),
    FOREIGN KEY (upload_id, frame_id) REFERENCES frame (upload_id, frame_id),
    CHECK ((result = 'usable') = (image_id IS NOT NULL))
);

-- Candidate record (A2 Section 7.4). Created by A4; later stages add their fields.
CREATE TABLE IF NOT EXISTS candidate (
    candidate_id        TEXT PRIMARY KEY,
    mission_id          TEXT NOT NULL,
    stall_id            TEXT NOT NULL,
    upload_id           TEXT NOT NULL REFERENCES upload (upload_id),
    status              TEXT NOT NULL CHECK (status IN ('prepared', 'not-surveyed', 'recognized', 'recognition-error',
                                                        'pending-review', 'human-approved', 'human-corrected',
                                                        'rejected', 'auto-published')),
    not_surveyed_reason TEXT CHECK (not_surveyed_reason IN ('BLUR', 'EXPOSURE', 'REDACTION_FAILED', 'NO_COVERAGE',
                                                            'MISSION_ABORTED')),
    frame_refs          TEXT NOT NULL,
    crop_refs           TEXT NOT NULL,
    capture_ts          TEXT NOT NULL,
    prep_version        TEXT NOT NULL,
    ai_fields           TEXT,  -- A5: IF-04 field values after abstention (JSON)
    model_version       TEXT,
    recognition_error   TEXT,
    inference_ms        INTEGER,
    flags               TEXT,  -- A6: JSON list
    ruleset_version     TEXT,
    review_priority     INTEGER,  -- A6, set once reconciliation has classified the stall (PR-10); 1 = first
    UNIQUE (mission_id, stall_id),
    CHECK (status != 'pending-review' OR (flags IS NOT NULL AND ruleset_version IS NOT NULL)),
    CHECK (status != 'recognized' OR (ai_fields IS NOT NULL AND model_version IS NOT NULL)),
    CHECK (status != 'recognition-error' OR (ai_fields IS NULL AND recognition_error IS NOT NULL)),
    CHECK ((status = 'not-surveyed') = (not_surveyed_reason IS NOT NULL))
);

-- Reconciliation proposal (A2 Section 7.4). Created by app/reconciliation.py (A7); decided by the review workflow (A8).
CREATE TABLE IF NOT EXISTS proposal (
    proposal_id         TEXT PRIMARY KEY,
    candidate_id        TEXT NOT NULL UNIQUE REFERENCES candidate (candidate_id),
    stall_id            TEXT NOT NULL,
    classification      TEXT NOT NULL CHECK (classification IN ('UNCHANGED', 'NEW', 'CHANGED', 'REMOVED', 'CONFLICT')),
    prior_entry_id      TEXT REFERENCES inventory_entry (entry_id),
    prior_entry_version INTEGER,
    hide_applied        INTEGER NOT NULL CHECK (hide_applied IN (0, 1)),
    priority            INTEGER NOT NULL,
    status              TEXT NOT NULL CHECK (status IN ('open', 'decided')),
    version             INTEGER NOT NULL,
    created_at          TEXT NOT NULL,
    CHECK (hide_applied = 0 OR classification IN ('CHANGED', 'REMOVED')),
    CHECK ((prior_entry_id IS NULL) = (classification = 'NEW'))
);

-- Written only by app/review.py (A8). One row per review action; action_id makes a retry harmless (IF-06).
CREATE TABLE IF NOT EXISTS review_action (
    action_id   TEXT PRIMARY KEY,
    proposal_id TEXT NOT NULL REFERENCES proposal (proposal_id),
    action      TEXT NOT NULL CHECK (action IN ('APPROVE', 'CORRECT', 'REJECT', 'CONFIRM_REMOVAL', 'REVERT_HIDE')),
    changes     TEXT NOT NULL,
    reason_code TEXT,
    comment     TEXT,
    reviewer_id TEXT NOT NULL,
    blind       INTEGER NOT NULL CHECK (blind IN (0, 1)),
    ts          TEXT NOT NULL,
    CHECK (action NOT IN ('REJECT', 'REVERT_HIDE') OR (reason_code IS NOT NULL AND reason_code != ''))
);

-- Written only by app/checker.py (A1 configuration, prototype subset). Changes are audited.
CREATE TABLE IF NOT EXISTS config (
    key   TEXT PRIMARY KEY,
    value TEXT
);
INSERT OR IGNORE INTO config (key, value) VALUES ('publication_mode', 'REVIEW_ALL');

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
-- CH-16: the redacted photos of the reviewed observation are public too (author's decision). Recreated on start so
-- an older database picks up the new columns.
DROP VIEW IF EXISTS public_listing;
CREATE VIEW public_listing AS
SELECT e.entry_id AS vehicle_id, e.make, e.model, e.year_from, e.year_to, e.color, e.condition, e.stall_id,
       e.last_verified_at, COALESCE(c.crop_refs, '{}') AS photo_refs
FROM inventory_entry e LEFT JOIN candidate c ON c.candidate_id = e.source_candidate_id
WHERE e.visibility = 'active' AND e.basis IN ('human-approved', 'human-corrected');
"""


def get_conn():
    """FastAPI dependency: one connection per request."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def connect(path=None):
    conn = sqlite3.connect(path or os.environ.get("DB_PATH", "data/app.db"), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn

# verified 2026-12-04