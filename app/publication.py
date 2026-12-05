"""A9 Publication Service: the single writer of inventory entries (DD-03, PR-13).

Functions here do not commit. The caller wraps them in `with conn:` so the review
action, the inventory change, and the audit entry land in one transaction (DD-06).
"""
import uuid
from datetime import datetime, timezone

from app import audit
from app.status import VISIBILITY_TRANSITIONS, Basis, Visibility, check_transition

VEHICLE_FIELDS = ("make", "model", "year_from", "year_to", "color", "condition")
REVIEW_BASES = {Basis.HUMAN_APPROVED, Basis.HUMAN_CORRECTED}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _get(conn, entry_id):
    row = conn.execute("SELECT * FROM inventory_entry WHERE entry_id = ?", (entry_id,)).fetchone()
    if row is None:
        raise KeyError(entry_id)
    return dict(row)


def publish_new(conn, *, stall_id, vehicle, basis, source_candidate_id, approved_by, last_verified_at):
    if basis not in REVIEW_BASES:
        raise ValueError("REVIEW_ALL mode: only a review decision can publish")
    entry = {
        "entry_id": str(uuid.uuid4()),
        "stall_id": stall_id,
        **{f: vehicle[f] for f in VEHICLE_FIELDS},
        "visibility": Visibility.ACTIVE,
        "basis": basis,
        "last_verified_at": last_verified_at,
        "source_candidate_id": source_candidate_id,
        "approved_by": approved_by,
        "approved_at": _now(),
        "version": 1,
    }
    cols = ", ".join(entry)
    conn.execute(f"INSERT INTO inventory_entry ({cols}) VALUES ({', '.join(':' + c for c in entry)})", entry)
    audit.append(conn, "inventory_entry", entry["entry_id"], "PUBLISH", approved_by, after=entry)
    return entry["entry_id"]


def refresh(conn, entry_id, *, vehicle, basis, source_candidate_id, approved_by, last_verified_at):
    """An approved UNCHANGED or a correction: the entry stays active with new evidence."""
    if basis not in REVIEW_BASES:
        raise ValueError("REVIEW_ALL mode: only a review decision can publish")
    before = _get(conn, entry_id)
    if before["visibility"] != Visibility.ACTIVE:
        raise ValueError("only an active entry can be refreshed")
    after = {
        **before,
        **{f: vehicle[f] for f in VEHICLE_FIELDS},
        "basis": basis,
        "source_candidate_id": source_candidate_id,
        "approved_by": approved_by,
        "approved_at": _now(),
        "last_verified_at": last_verified_at,
        "version": before["version"] + 1,
    }
    _write(conn, after)
    audit.append(conn, "inventory_entry", entry_id, "REFRESH", approved_by, before=before, after=after)


def _set_visibility(conn, entry_id, new, actor, action, reason=None):
    before = _get(conn, entry_id)
    check_transition(VISIBILITY_TRANSITIONS, before["visibility"], new)
    after = {**before, "visibility": new, "version": before["version"] + 1}
    _write(conn, after)
    audit.append(conn, "inventory_entry", entry_id, action, actor, before=before,
                 after={**after, "reason": reason} if reason else after)


def hide(conn, entry_id, actor):
    """CH-06: the one automatic, reversible write. Not a crush-out."""
    _set_visibility(conn, entry_id, Visibility.PENDING_REMOVAL, actor, "HIDE")


def confirm_removal(conn, entry_id, reviewer):
    _set_visibility(conn, entry_id, Visibility.REMOVED, reviewer, "CONFIRM_REMOVAL")


def revert_hide(conn, entry_id, reviewer, reason):
    if not reason:
        raise ValueError("REASON_REQUIRED")
    _set_visibility(conn, entry_id, Visibility.ACTIVE, reviewer, "REVERT_HIDE", reason)


def _write(conn, entry):
    sets = ", ".join(f"{c} = :{c}" for c in entry if c != "entry_id")
    conn.execute(f"UPDATE inventory_entry SET {sets} WHERE entry_id = :entry_id", entry)


# --- IF-07 read side ---

CONDITION_TEXT = {
    "MOSTLY_INTACT": "Mostly intact",
    "PARTIALLY_STRIPPED": "Partially stripped",
    "HEAVILY_STRIPPED": "Heavily stripped",
}


def public_search(conn, make=None, model=None, year=None):
    sql, args = "SELECT * FROM public_listing WHERE 1=1", []
    if make:
        sql += " AND make = ? COLLATE NOCASE"
        args.append(make)
    if model:
        sql += " AND model = ? COLLATE NOCASE"
        args.append(model)
    if year:
        sql += " AND ? BETWEEN year_from AND year_to"
        args.append(year)
    results = []
    for r in conn.execute(sql + " ORDER BY stall_id", args):
        row, _, stall = r["stall_id"].partition("-")
        results.append({
            "make": r["make"],
            "model": r["model"],
            "year": str(r["year_from"]) if r["year_from"] == r["year_to"] else f"{r['year_from']}–{r['year_to']}",
            "color": r["color"].capitalize(),
            "condition": CONDITION_TEXT[r["condition"]],
            "location": f"Row {row}, Stall {stall}" if stall else f"Stall {row}",
            "last_verified": r["last_verified_at"][:10],
        })
    return results

# verified 2026-12-2