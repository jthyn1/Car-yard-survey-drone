"""A8 Review Workflow: the reviewer's decisions on proposals (IF-06), forwarded to the Publication Service (A9).

Every action is checked against the proposal's version (DD-09), needs a reason where A2 requires one, and lands in one
transaction with its inventory change and audit entries (DD-06). The reviewer's identity comes from the caller's
credential, never from the request body (DD-10).
"""
import json
import sqlite3
from datetime import datetime, timezone

from app import audit, publication
from app.errors import ApiError
from app.recognition import COLORS, CONDITIONS
from app.status import CANDIDATE_TRANSITIONS, Basis, CandidateStatus, check_transition

VEHICLE_FIELDS = publication.VEHICLE_FIELDS  # make, model, year_from, year_to, color, condition

ALLOWED = {
    "NEW": {"APPROVE", "CORRECT", "REJECT"},
    "UNCHANGED": {"APPROVE", "CORRECT", "REJECT"},
    "CHANGED": {"APPROVE", "CORRECT", "REVERT_HIDE"},
    "REMOVED": {"CONFIRM_REMOVAL", "REVERT_HIDE"},
    "CONFLICT": {"CORRECT", "REJECT"},
}
REASON_REQUIRED = {"REJECT", "REVERT_HIDE"}

CANDIDATE_RESULT = {
    "APPROVE": CandidateStatus.HUMAN_APPROVED,
    "CONFIRM_REMOVAL": CandidateStatus.HUMAN_APPROVED,  # the reviewer agrees the stall is empty
    "CORRECT": CandidateStatus.HUMAN_CORRECTED,
    "REJECT": CandidateStatus.REJECTED,
    "REVERT_HIDE": CandidateStatus.REJECTED,            # the AI was wrong: the car is still there
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def ai_vehicle(fields):
    """The AI's values in inventory form, or None if any is missing or UNKNOWN (then only CORRECT can publish)."""
    if not fields or fields["occupancy"]["value"] != "OCCUPIED":
        return None
    values = {n: fields[n]["value"] for n in ("make", "model", "year_range", "color", "condition")}
    if "UNKNOWN" in values.values():
        return None
    years = values.pop("year_range")
    return {**values, "year_from": years["from"], "year_to": years["to"]}


def _corrected(base, changes):
    """Apply the reviewer's changes on top of the AI values (or nothing, for a blind item) and check the result."""
    vehicle = dict(base or {})
    for change in changes:
        if change.get("field") not in VEHICLE_FIELDS:
            raise ApiError(422, "SCHEMA_INVALID", f"cannot change field {change.get('field')!r}")
        vehicle[change["field"]] = change.get("new_value")
    missing = [f for f in VEHICLE_FIELDS if vehicle.get(f) in (None, "", "UNKNOWN")]
    if missing:
        raise ApiError(422, "SCHEMA_INVALID", f"a published vehicle needs every field; missing: {missing}")
    try:
        vehicle["year_from"], vehicle["year_to"] = int(vehicle["year_from"]), int(vehicle["year_to"])
    except (TypeError, ValueError):
        raise ApiError(422, "SCHEMA_INVALID", "years must be whole numbers")
    vehicle["color"] = str(vehicle["color"]).lower()
    if vehicle["year_from"] > vehicle["year_to"] or vehicle["color"] not in COLORS \
            or vehicle["condition"] not in CONDITIONS:
        raise ApiError(422, "SCHEMA_INVALID", "year range, color, or condition is not valid")
    return {f: vehicle[f] for f in VEHICLE_FIELDS}


def act(conn, proposal_id, request, reviewer_id):
    """Apply one IF-06 action. request: action_id, expected_version, action, changes, reason_code, comment."""
    done = conn.execute("SELECT proposal_id FROM review_action WHERE action_id = ?", (request["action_id"],)).fetchone()
    if done:  # a retried request: no second effect
        if done["proposal_id"] != proposal_id:
            raise ApiError(409, "VERSION_CONFLICT", "action_id already used for another proposal")
        return {"result": "ALREADY_APPLIED"}

    prop = conn.execute("SELECT * FROM proposal WHERE proposal_id = ?", (proposal_id,)).fetchone()
    if prop is None:
        raise ApiError(404, "NOT_FOUND", "no such proposal")
    if prop["status"] != "open" or prop["version"] != request["expected_version"]:
        raise ApiError(409, "VERSION_CONFLICT", "the proposal changed; reload it", current_version=prop["version"])
    action, cls = request["action"], prop["classification"]
    if action not in ALLOWED[cls]:
        raise ApiError(422, "SCHEMA_INVALID", f"{action} is not allowed on a {cls} proposal")
    reason = (request.get("reason_code") or "").strip()
    if action in REASON_REQUIRED and not reason:
        raise ApiError(422, "REASON_REQUIRED", f"{action} needs a reason")

    cand = conn.execute("SELECT * FROM candidate WHERE candidate_id = ?", (prop["candidate_id"],)).fetchone()
    blind = "BLIND_SAMPLE" in json.loads(cand["flags"])
    prior = None
    if prop["prior_entry_id"]:
        prior = conn.execute("SELECT * FROM inventory_entry WHERE entry_id = ?", (prop["prior_entry_id"],)).fetchone()
        # REJECT changes no inventory, so it stays possible on a stale proposal; otherwise one could never close it.
        if prior["version"] != prop["prior_entry_version"] and action != "REJECT":
            raise ApiError(409, "VERSION_CONFLICT", "the published entry changed since this proposal was made;"
                                                    " REJECT this proposal if it is superseded")
        if prior["visibility"] != "active" and action in ("APPROVE", "CORRECT") and cls in ("UNCHANGED", "CONFLICT"):
            raise ApiError(409, "VERSION_CONFLICT", "this car is hidden by another open proposal for the stall;"
                                                    " decide that one first")

    ai = None if blind else ai_vehicle(json.loads(cand["ai_fields"]) if cand["ai_fields"] else None)
    if action == "APPROVE" and ai is None:
        raise ApiError(422, "SCHEMA_INVALID",
                       "blind item or missing/UNKNOWN AI values: enter the values with CORRECT" if blind
                       else "missing or UNKNOWN AI values: enter them with CORRECT")
    vehicle = _corrected(ai, request.get("changes") or []) if action == "CORRECT" else ai
    basis = Basis.HUMAN_CORRECTED if action == "CORRECT" else Basis.HUMAN_APPROVED
    publish = {"vehicle": vehicle, "basis": basis, "source_candidate_id": cand["candidate_id"],
               "approved_by": reviewer_id, "last_verified_at": cand["capture_ts"]}  # DD-13

    try:
        with conn:
            # DD-09 again, under the write lock: another reviewer may have decided since the check above.
            claimed = conn.execute("UPDATE proposal SET status = 'decided', version = version + 1"
                                   " WHERE proposal_id = ? AND version = ? AND status = 'open'",
                                   (proposal_id, request["expected_version"])).rowcount
            if claimed != 1:
                raise ApiError(409, "VERSION_CONFLICT", "the proposal changed; reload it")
            if action in ("APPROVE", "CORRECT"):
                if cls == "NEW" or (cls == "CONFLICT" and prior is None):
                    publication.publish_new(conn, stall_id=prop["stall_id"], **publish)
                elif cls in ("UNCHANGED", "CONFLICT"):  # D25, D26: the entry takes the reviewed values
                    publication.refresh(conn, prior["entry_id"], **publish)
                else:  # CHANGED: the hidden old car is gone, the new one is published
                    publication.confirm_removal(conn, prior["entry_id"], reviewer_id)
                    publication.publish_new(conn, stall_id=prop["stall_id"], **publish)
            elif action == "CONFIRM_REMOVAL":
                publication.confirm_removal(conn, prior["entry_id"], reviewer_id)
            elif action == "REVERT_HIDE":
                publication.revert_hide(conn, prior["entry_id"], reviewer_id, reason)
            # REJECT: no inventory change

            new_status = CANDIDATE_RESULT[action]
            check_transition(CANDIDATE_TRANSITIONS, cand["status"], new_status)
            conn.execute("UPDATE candidate SET status = ? WHERE candidate_id = ?", (new_status, cand["candidate_id"]))
            row = {"action_id": request["action_id"], "proposal_id": proposal_id, "action": action,
                   "changes": json.dumps(request.get("changes") or []), "reason_code": reason or None,
                   "comment": request.get("comment"), "reviewer_id": reviewer_id, "blind": int(blind), "ts": _now()}
            conn.execute(f"INSERT INTO review_action ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                         tuple(row.values()))
            audit.append(conn, "proposal", proposal_id, f"REVIEW_{action}", reviewer_id,
                         before={"status": "open", "version": prop["version"]},
                         after={**row, "candidate_status": new_status})
    except sqlite3.IntegrityError:  # e.g. another car was published in this stall meanwhile
        raise ApiError(409, "VERSION_CONFLICT", "the stall changed since this proposal was made")
    return {"result": action, "candidate_status": new_status}


# --- IF-08 read side for the review console ---

def queue(conn):
    """Open proposals, highest priority first, then oldest first."""
    rows = conn.execute(
        "SELECT p.*, c.flags, c.ai_fields, c.capture_ts, c.crop_refs FROM proposal p"
        " JOIN candidate c USING (candidate_id) WHERE p.status = 'open' ORDER BY p.priority, p.created_at").fetchall()
    return [_view(r) for r in rows]


def detail(conn, proposal_id):
    r = conn.execute("SELECT p.*, c.flags, c.ai_fields, c.capture_ts, c.crop_refs, c.recognition_error"
                     " FROM proposal p JOIN candidate c USING (candidate_id) WHERE p.proposal_id = ?",
                     (proposal_id,)).fetchone()
    if r is None:
        raise ApiError(404, "NOT_FOUND", "no such proposal")
    view = _view(r)
    view["recognition_error"] = r["recognition_error"]
    if r["prior_entry_id"]:
        view["published"] = dict(conn.execute("SELECT * FROM inventory_entry WHERE entry_id = ?",
                                              (r["prior_entry_id"],)).fetchone())
    return view


def _view(r):
    flags = json.loads(r["flags"])
    blind = "BLIND_SAMPLE" in flags
    return {"proposal_id": r["proposal_id"], "stall_id": r["stall_id"], "classification": r["classification"],
            "priority": r["priority"], "version": r["version"], "hide_applied": bool(r["hide_applied"]),
            "flags": flags, "blind": blind, "capture_ts": r["capture_ts"], "images": json.loads(r["crop_refs"]),
            "ai_fields": None if blind else json.loads(r["ai_fields"] or "null")}  # PR-11: blind shows no AI values

# verified 2026-12-04