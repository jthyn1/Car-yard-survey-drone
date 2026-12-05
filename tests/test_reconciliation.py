"""E-06 / S-06 Reconciliation: the A2 Section 7.7 decision table, the CH-06 hide, and COLOR_DIFF (DD-14)."""
import json

import pytest

from app import audit, publication, reconciliation
from app.db import connect
from app.reconciliation import classify, same_model
from app.status import Basis

CIVIC = {"make": "Honda", "model": "Civic", "year_from": 2006, "year_to": 2011, "color": "silver",
         "condition": "MOSTLY_INTACT"}


def fv(value):
    return {"value": value, "confidence": None if value in ("UNKNOWN", "NOT_DETERMINABLE") else 0.9}


def seen(make="Honda", model="Civic", years=(2008, 2010), color="silver"):
    return {"occupancy": fv("OCCUPIED"), "make": fv(make), "model": fv(model),
            "year_range": fv({"from": years[0], "to": years[1]} if years else "UNKNOWN"),
            "color": fv(color), "condition": fv("MOSTLY_INTACT")}


EMPTY = {"occupancy": fv("EMPTY")}
NOT_DET = {"occupancy": fv("NOT_DETERMINABLE")}


@pytest.mark.parametrize("fields, has_entry, expected", [
    (EMPTY, False, None),                                    # no proposal; observation logged
    (seen(), False, "NEW"),
    (seen(), True, "UNCHANGED"),                             # same make/model, years overlap
    (seen(color="blue"), True, "UNCHANGED"),                 # color alone does not change it (DD-14)
    (seen(years=None), True, "UNCHANGED"),                   # unknown years are not disjoint years
    (seen(make="Ford", model="Taurus"), True, "CHANGED"),
    (seen(years=(1990, 1995)), True, "CHANGED"),             # same model, disjoint years
    (EMPTY, True, "REMOVED"),
    (NOT_DET, True, None),                                   # treated as NOT_SURVEYED
    (NOT_DET, False, None),
    (seen(make="UNKNOWN"), True, "CONFLICT"),                # cannot compare
    (seen(model="UNKNOWN"), True, "CONFLICT"),
    (seen(make="UNKNOWN"), False, "NEW"),                    # nothing to compare with
    (None, False, "NEW"),                                    # recognition failed: a person labels it
    (None, True, "CONFLICT"),
])
def test_decision_table(fields, has_entry, expected):
    assert classify(fields, CIVIC if has_entry else None) == expected


@pytest.mark.parametrize("a, b, same", [
    ("Explorer", "Explorer Sport", True), ("Silverado 2500HD", "silverado", True), ("Civic", "CIVIC", True),
    ("Ram", "Ramcharger", False), ("F-150", "F-250", False), ("Camry", "Corolla", False),
])
def test_lenient_model_match(a, b, same):
    assert same_model(a, b) is same


# --- through the database ---

@pytest.fixture
def conn():
    c = connect(":memory:")
    c.execute("INSERT INTO upload VALUES ('u-1', 'm-2', 'SEC-B', 'GS-01', 'committed', 't', 't')")
    c.commit()
    return c


def publish(conn, stall="B-14"):
    with conn:
        return publication.publish_new(conn, stall_id=stall, vehicle=CIVIC, basis=Basis.HUMAN_APPROVED,
                                       source_candidate_id="c-old", approved_by="reviewer:r1",
                                       last_verified_at="2026-10-12T11:31:07+00:00")


def candidate(conn, fields, flags=(), stall="B-14", cid="c-1", mission="m-2"):
    conn.execute(
        "INSERT INTO candidate (candidate_id, mission_id, stall_id, upload_id, status, frame_refs, crop_refs,"
        " capture_ts, prep_version, ai_fields, model_version, flags, ruleset_version)"
        " VALUES (?, ?, ?, 'u-1', 'pending-review', '[]', '{}', '2026-11-12T11:00:00Z', 'prep-1.0', ?, 'm', ?, 'r')",
        (cid, mission, stall, json.dumps(fields) if fields else None, json.dumps(list(flags))))
    conn.commit()
    return cid


def proposal(conn, pid):
    return dict(conn.execute("SELECT * FROM proposal WHERE proposal_id = ?", (pid,)).fetchone())


def entry(conn, eid):
    return dict(conn.execute("SELECT * FROM inventory_entry WHERE entry_id = ?", (eid,)).fetchone())


def test_removed_hides_the_entry_and_queues_at_priority_2(conn):
    eid = publish(conn)
    p = proposal(conn, reconciliation.reconcile(conn, candidate(conn, EMPTY)))
    assert p["classification"] == "REMOVED" and p["hide_applied"] == 1 and p["priority"] == 2
    assert entry(conn, eid)["visibility"] == "verification-pending-removal"
    assert publication.public_search(conn) == []                       # gone from the customer view at once
    assert p["prior_entry_version"] == entry(conn, eid)["version"]     # the reviewer acts on the hidden version


def test_changed_hides_the_old_entry(conn):
    eid = publish(conn)
    p = proposal(conn, reconciliation.reconcile(conn, candidate(conn, seen(make="Ford", model="Taurus"))))
    assert p["classification"] == "CHANGED" and p["prior_entry_id"] == eid
    assert entry(conn, eid)["visibility"] == "verification-pending-removal"


def test_unchanged_with_other_color_stays_public_and_gets_color_diff(conn):
    eid = publish(conn)
    cid = candidate(conn, seen(color="blue"))
    p = proposal(conn, reconciliation.reconcile(conn, cid))
    assert p["classification"] == "UNCHANGED" and p["hide_applied"] == 0 and p["priority"] == 5
    assert entry(conn, eid)["visibility"] == "active"
    flags = json.loads(conn.execute("SELECT flags FROM candidate WHERE candidate_id = ?", (cid,)).fetchone()[0])
    assert "COLOR_DIFF" in flags


def test_new_with_a_problem_flag_outranks_new_without(conn):
    flagged = proposal(conn, reconciliation.reconcile(conn, candidate(conn, seen(), ["NOT_IN_CATALOG"], "B-1", "c-a")))
    clean = proposal(conn, reconciliation.reconcile(conn, candidate(conn, seen(), [], "B-2", "c-b")))
    assert (flagged["priority"], clean["priority"]) == (3, 4)


def test_conflict_is_top_priority_and_does_not_hide(conn):
    eid = publish(conn)
    p = proposal(conn, reconciliation.reconcile(conn, candidate(conn, seen(make="UNKNOWN"))))
    assert p["classification"] == "CONFLICT" and p["priority"] == 1 and p["hide_applied"] == 0
    assert entry(conn, eid)["visibility"] == "active"


def test_empty_stall_without_entry_makes_no_proposal_but_is_audited(conn):
    cid = candidate(conn, EMPTY)
    assert reconciliation.reconcile(conn, cid) is None
    assert conn.execute("SELECT COUNT(*) FROM proposal").fetchone()[0] == 0
    assert conn.execute("SELECT action FROM audit_log WHERE entity_id = ?", (cid,)).fetchone()[0] == "OBSERVE"


def test_reconciling_twice_makes_one_proposal(conn):
    publish(conn)
    cid = candidate(conn, EMPTY)
    reconciliation.reconcile(conn, cid)
    assert reconciliation.reconcile(conn, cid) is None
    assert conn.execute("SELECT COUNT(*) FROM proposal").fetchone()[0] == 1


def test_hide_and_proposal_are_audited_in_order(conn):
    publish(conn)
    reconciliation.reconcile(conn, candidate(conn, EMPTY))
    actions = [r[0] for r in conn.execute("SELECT action FROM audit_log ORDER BY seq")]
    assert actions == ["PUBLISH", "HIDE", "PROPOSE"]
    assert audit.verify(conn) is None


def test_failure_after_the_hide_rolls_the_hide_back(conn, monkeypatch):
    """DD-06: a vehicle must never be left hidden without a proposal a reviewer can act on."""
    eid = publish(conn)
    cid = candidate(conn, EMPTY)

    def boom(*args):
        raise RuntimeError("crash between hide and proposal")
    monkeypatch.setattr(reconciliation.checker, "priority", boom)
    with pytest.raises(RuntimeError):
        reconciliation.reconcile(conn, cid)
    assert entry(conn, eid)["visibility"] == "active"
    assert conn.execute("SELECT COUNT(*) FROM proposal").fetchone()[0] == 0
    assert [r[0] for r in conn.execute("SELECT action FROM audit_log")] == ["PUBLISH"]


# D28: a stall surveyed again while an earlier proposal for it is still open goes to a person, not the decision table.

def test_resurvey_of_a_hidden_car_is_a_top_priority_conflict(conn):
    eid = publish(conn)
    reconciliation.reconcile(conn, candidate(conn, EMPTY))                      # REMOVED: hidden, still open
    hidden_version = entry(conn, eid)["version"]
    p = proposal(conn, reconciliation.reconcile(conn, candidate(conn, seen(), cid="c-2", mission="m-3")))
    assert p["classification"] == "CONFLICT" and p["priority"] == 1 and p["hide_applied"] == 0
    assert p["prior_entry_id"] == eid and entry(conn, eid)["version"] == hidden_version   # not hidden twice
    flags = json.loads(conn.execute("SELECT flags FROM candidate WHERE candidate_id = 'c-2'").fetchone()[0])
    assert "OPEN_PROPOSAL" in flags


def test_resurvey_of_an_empty_stall_still_reaches_review(conn):
    eid = publish(conn)
    reconciliation.reconcile(conn, candidate(conn, EMPTY))
    p = proposal(conn, reconciliation.reconcile(conn, candidate(conn, EMPTY, cid="c-2", mission="m-3")))
    assert p["classification"] == "CONFLICT" and p["prior_entry_id"] == eid    # used to make no proposal at all


def test_two_open_new_proposals_for_one_stall(conn):
    reconciliation.reconcile(conn, candidate(conn, seen()))
    p = proposal(conn, reconciliation.reconcile(conn, candidate(conn, seen(), cid="c-2", mission="m-3")))
    assert p["classification"] == "NEW" and p["priority"] == 1
