"""A6 Validation and Policy Checker: deterministic, versioned rules (PR-08 to PR-11) and the publication mode (PR-16).

Nothing here publishes. In REVIEW_ALL every candidate goes to a reviewer; the flags and priority only decide what the
reviewer sees first and what is highlighted.
"""
import csv
import hashlib
import json
from pathlib import Path

from app import audit
from app.errors import ApiError
from app.status import CANDIDATE_TRANSITIONS, CandidateStatus, check_transition

RULESET_VERSION = "rules-1.0"
ACTOR = f"service:checker/{RULESET_VERSION}"

FLAGS = {"LOW_CONFIDENCE", "UNKNOWN_FIELD", "NOT_DETERMINABLE", "PLAUSIBILITY_FAIL", "NOT_IN_CATALOG", "ANTIQUE",
         "SCHEMA_INCOMPLETE", "COLOR_DIFF", "BLIND_SAMPLE", "OPEN_PROPOSAL"}
VEHICLE_FIELDS = ("make", "model", "year_range", "color", "condition")

# PR-11 blind review share, chosen by the author (development log, 2026-12-04).
BLIND_SHARE = 0.15
# CH-14, chosen by the author: a vehicle whose whole year range ends before this is flagged ANTIQUE and is not checked
# against the catalog. Such cars rarely reach a salvage yard, so a reviewer confirms them by hand.
ANTIQUE_BEFORE = 1980
# LOW_CONFIDENCE needs per-field publish thresholds, which the yard owner has not set (A2 OQ-02), so it is never raised.

CATALOG_PATH = Path(__file__).with_name("reference_catalog.csv")


def load_catalog(path=CATALOG_PATH):
    """(make, model) in lower case -> list of (first, last) production years. A model can have gaps."""
    catalog = {}
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            key = (row["make"].strip().lower(), row["model"].strip().lower())
            catalog.setdefault(key, []).append((int(row["year_from"]), int(row["year_to"])))
    return catalog


def is_blind(mission_id, stall_id, share=BLIND_SHARE):
    """Deterministic: the same stall in the same mission is always in or out of the sample."""
    bucket = int(hashlib.sha256(f"{mission_id}/{stall_id}".encode()).hexdigest()[:8], 16) % 10_000
    return bucket < share * 10_000


def flags_for(fields, catalog):
    """fields: IF-04 values after abstention, or None when recognition failed."""
    if fields is None:
        return {"SCHEMA_INCOMPLETE"}  # PR-08: nothing to check; a person labels it
    occupancy = fields["occupancy"]["value"]
    if occupancy == "NOT_DETERMINABLE":
        return {"NOT_DETERMINABLE"}
    if occupancy != "OCCUPIED":
        return set()
    flags = set()
    if any(name not in fields for name in VEHICLE_FIELDS):
        return {"SCHEMA_INCOMPLETE"}
    if any(fields[name]["value"] == "UNKNOWN" for name in VEHICLE_FIELDS):
        flags.add("UNKNOWN_FIELD")
    make, model, years = (fields[n]["value"] for n in ("make", "model", "year_range"))
    if years != "UNKNOWN" and years["to"] < ANTIQUE_BEFORE:
        flags.add("ANTIQUE")
    elif "UNKNOWN" not in (make, model):  # PR-09 needs a make and model to look up
        ranges = catalog.get((make.strip().lower(), model.strip().lower()))
        if ranges is None:
            flags.add("NOT_IN_CATALOG")
        elif years != "UNKNOWN" and not any(years["from"] <= last and first <= years["to"] for first, last in ranges):
            flags.add("PLAUSIBILITY_FAIL")
    return flags


def check(conn, candidate_id, catalog):
    """Flag one recognized (or failed) candidate and send it to review."""
    cand = conn.execute("SELECT * FROM candidate WHERE candidate_id = ?", (candidate_id,)).fetchone()
    if cand["status"] not in (CandidateStatus.RECOGNIZED, CandidateStatus.RECOGNITION_ERROR):
        return
    fields = json.loads(cand["ai_fields"]) if cand["ai_fields"] else None
    flags = flags_for(fields, catalog)
    if is_blind(cand["mission_id"], cand["stall_id"]):
        flags.add("BLIND_SAMPLE")
    check_transition(CANDIDATE_TRANSITIONS, cand["status"], CandidateStatus.PENDING_REVIEW)
    with conn:
        conn.execute("UPDATE candidate SET status = ?, flags = ?, ruleset_version = ? WHERE candidate_id = ?",
                     (CandidateStatus.PENDING_REVIEW, json.dumps(sorted(flags)), RULESET_VERSION, candidate_id))
        audit.append(conn, "candidate", candidate_id, "CHECK", ACTOR,
                     after={"flags": sorted(flags), "ruleset_version": RULESET_VERSION})


def priority(flags, classification):
    """PR-10, 1 = reviewed first. BLIND_SAMPLE is a sampling marker, not a problem, so it does not count as a flag."""
    problems = set(flags) - {"BLIND_SAMPLE"}
    if classification == "CONFLICT" or problems & {"SCHEMA_INCOMPLETE", "OPEN_PROPOSAL"}:
        return 1
    if classification in ("REMOVED", "CHANGED"):
        return 2
    if classification == "NEW":
        return 3 if problems else 4
    return 5  # UNCHANGED


# --- publication mode (PR-16, CTL-10) ---

MODES = {"REVIEW_ALL", "THRESHOLD"}


def publication_mode(conn):
    return conn.execute("SELECT value FROM config WHERE key = 'publication_mode'").fetchone()[0]


def threshold_preconditions(conn):
    """Reasons THRESHOLD mode cannot be enabled. The prototype has no model registry, so the list is never empty."""
    reasons = []
    floor = conn.execute("SELECT value FROM config WHERE key = 'accuracy_floor'").fetchone()
    if floor is None or floor[0] is None:
        reasons.append("NO_ACCURACY_FLOOR: the yard owner has not agreed an accuracy floor (OQ-02)")
    reasons.append("NO_ACCEPTED_MODEL: no model version is registered with a held-out validation report (PR-15)")
    return reasons


def set_publication_mode(conn, mode, actor, role):
    if role != "administrator":
        raise ApiError(403, "FORBIDDEN", "only an administrator can change the publication mode")
    if mode not in MODES:
        raise ApiError(422, "SCHEMA_INVALID", f"unknown publication mode {mode!r}")
    before = publication_mode(conn)
    if mode == "THRESHOLD":
        reasons = threshold_preconditions(conn)
        if reasons:
            with conn:  # the refused attempt is itself audited
                audit.append(conn, "config", "publication_mode", "MODE_CHANGE_REFUSED", actor,
                             before={"mode": before}, after={"requested": mode, "reasons": reasons})
            raise ApiError(409, "MODE_PRECONDITION_FAILED", "THRESHOLD mode preconditions not met", reasons=reasons)
    with conn:
        conn.execute("UPDATE config SET value = ? WHERE key = 'publication_mode'", (mode,))
        audit.append(conn, "config", "publication_mode", "MODE_CHANGE", actor, before={"mode": before},
                     after={"mode": mode})

# verified 2026-12-04 