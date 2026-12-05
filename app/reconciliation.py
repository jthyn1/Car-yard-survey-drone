"""A7 Reconciliation Engine: compare each surveyed stall with its published entry (PR-12, A2 Section 7.7).

The only automatic change to inventory in the whole system is made here: when a published vehicle looks REMOVED or
CHANGED, it is hidden (CH-06). Hiding is reversible; only a reviewer can confirm a removal or publish a new vehicle.
"""
import json
import uuid
from datetime import datetime, timezone

from app import audit, checker, publication
from app.status import CandidateStatus, Visibility

ACTOR = "service:reconciliation"


def same_model(a, b):
    """D24 lenient match: case-insensitive, and one name may extend the other by whole words
    ("Explorer" = "Explorer Sport", "Silverado" = "Silverado 2500HD"; "Ram" != "Ramcharger")."""
    a, b = a.strip().lower(), b.strip().lower()
    return a == b or a.startswith(b + " ") or b.startswith(a + " ")


def classify(fields, entry):
    """The decision table. fields: AI values after abstention, or None if recognition failed.
    entry: the stall's active inventory entry, or None. Returns a classification, or None for no proposal."""
    if fields is None:  # nothing recognized: a person labels it
        return "NEW" if entry is None else "CONFLICT"
    occupancy = fields["occupancy"]["value"]
    if occupancy == "NOT_DETERMINABLE":
        return None  # treated as NOT_SURVEYED: last-verified date stays unchanged
    if occupancy == "EMPTY":
        return None if entry is None else "REMOVED"
    if entry is None:
        return "NEW"
    make, model = fields["make"]["value"], fields["model"]["value"]
    if "UNKNOWN" in (make, model):
        return "CONFLICT"  # cannot compare
    years = fields["year_range"]["value"]
    years_disjoint = years != "UNKNOWN" and (years["to"] < entry["year_from"] or entry["year_to"] < years["from"])
    if make.strip().lower() == entry["make"].strip().lower() and same_model(model, entry["model"]) \
            and not years_disjoint:
        return "UNCHANGED"
    return "CHANGED"


def reconcile(conn, candidate_id):
    """Create the proposal for one checked candidate, hiding the published entry if needed, in one transaction."""
    cand = conn.execute("SELECT * FROM candidate WHERE candidate_id = ?", (candidate_id,)).fetchone()
    if cand["status"] != CandidateStatus.PENDING_REVIEW:
        return None
    if conn.execute("SELECT 1 FROM proposal WHERE candidate_id = ?", (candidate_id,)).fetchone():
        return None
    fields = json.loads(cand["ai_fields"]) if cand["ai_fields"] else None
    open_before = conn.execute("SELECT 1 FROM proposal WHERE stall_id = ? AND status = 'open'",
                               (cand["stall_id"],)).fetchone()
    if open_before:
        # D28 (author's choice): an earlier survey of this stall is still undecided, so the two observations are not
        # compared automatically. A person sorts them out: CONFLICT against the stall's car (even if hidden), or NEW
        # if the stall has none. Priority 1 via OPEN_PROPOSAL. No hide: the earlier proposal already decided that.
        entry = conn.execute("SELECT * FROM inventory_entry WHERE stall_id = ? AND visibility != ?",
                             (cand["stall_id"], Visibility.REMOVED)).fetchone()
        classification = "CONFLICT" if entry else "NEW"
    else:
        entry = conn.execute("SELECT * FROM inventory_entry WHERE stall_id = ? AND visibility = 'active'",
                             (cand["stall_id"],)).fetchone()
        classification = classify(fields, entry)
    with conn:
        if classification is None:  # no proposal; the observation is still recorded
            audit.append(conn, "candidate", candidate_id, "OBSERVE", ACTOR,
                         after={"stall_id": cand["stall_id"], "occupancy": fields["occupancy"]["value"]})
            return None
        flags = set(json.loads(cand["flags"]))
        if open_before:
            flags.add("OPEN_PROPOSAL")
        if classification == "UNCHANGED" and fields["color"]["value"] != entry["color"]:
            flags.add("COLOR_DIFF")  # DD-14: color alone never makes a vehicle CHANGED
        hide = classification in ("REMOVED", "CHANGED")
        if hide:
            publication.hide(conn, entry["entry_id"], ACTOR)  # CH-06
        prio = checker.priority(flags, classification)
        proposal = {
            "proposal_id": str(uuid.uuid4()), "candidate_id": candidate_id, "stall_id": cand["stall_id"],
            "classification": classification,
            "prior_entry_id": entry["entry_id"] if entry else None,
            "prior_entry_version": entry["version"] + (1 if hide else 0) if entry else None,
            "hide_applied": int(hide), "priority": prio, "status": "open", "version": 1,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        conn.execute(f"INSERT INTO proposal ({', '.join(proposal)}) VALUES ({', '.join('?' * len(proposal))})",
                     tuple(proposal.values()))
        conn.execute("UPDATE candidate SET flags = ?, review_priority = ? WHERE candidate_id = ?",
                     (json.dumps(sorted(flags)), prio, candidate_id))
        audit.append(conn, "proposal", proposal["proposal_id"], "PROPOSE", ACTOR, after=proposal)
    return proposal["proposal_id"]

# verified 2026-12-04