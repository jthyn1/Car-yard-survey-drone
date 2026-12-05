"""E-01 publication gate (A9 side) and E-08 whitelist."""
import sqlite3

import pytest

from app import audit, publication as pub
from app.db import connect
from app.status import Basis


@pytest.fixture
def conn():
    return connect(":memory:")


CIVIC = {"make": "Honda", "model": "Civic", "year_from": 2006, "year_to": 2011,
         "color": "silver", "condition": "PARTIALLY_STRIPPED"}
F150 = {"make": "Ford", "model": "F-150", "year_from": 2004, "year_to": 2004,
        "color": "blue", "condition": "MOSTLY_INTACT"}


def _publish(conn, stall, vehicle=CIVIC, basis=Basis.HUMAN_APPROVED):
    with conn:
        return pub.publish_new(conn, stall_id=stall, vehicle=vehicle, basis=basis, source_candidate_id="c-" + stall,
                               approved_by="reviewer:r1", last_verified_at="2026-10-12T11:31:07+00:00")


def test_only_active_reviewed_entries_are_public(conn):
    _publish(conn, "B-14")
    _publish(conn, "B-15", F150, Basis.HUMAN_CORRECTED)
    hidden = _publish(conn, "B-16")
    removed = _publish(conn, "B-17")
    with conn:
        pub.hide(conn, hidden, "service:reconciliation")
        pub.hide(conn, removed, "service:reconciliation")
        pub.confirm_removal(conn, removed, "reviewer:r1")

    results = pub.public_search(conn)
    assert [r["location"] for r in results] == ["Row B, Stall 14", "Row B, Stall 15"]


def test_public_fields_are_whitelisted_and_plain_language(conn):
    _publish(conn, "B-14")
    (r,) = pub.public_search(conn)
    assert r.pop("vehicle_id") and r.pop("photos") == []     # no candidate behind this test entry, so no photo
    assert r == {"make": "Honda", "model": "Civic", "year": "2006–2011", "color": "Silver",
                 "condition": "Partially stripped", "location": "Row B, Stall 14", "last_verified": "2026-10-12"}


def test_search_filters(conn):
    _publish(conn, "B-14")
    _publish(conn, "B-15", F150)
    assert [r["model"] for r in pub.public_search(conn, make="honda")] == ["Civic"]
    assert [r["model"] for r in pub.public_search(conn, year=2004)] == ["F-150"]
    assert pub.public_search(conn, year=2015) == []


def test_stall_id_without_a_row_does_not_break_the_listing(conn):
    """Found in the debug review: one such stall used to make every public search fail."""
    _publish(conn, "B12")
    _publish(conn, "B-14")
    assert [r["location"] for r in pub.public_search(conn)] == ["Row B, Stall 14", "Stall B12"]


def test_auto_publish_is_refused(conn):
    with pytest.raises(ValueError):
        _publish(conn, "B-14", basis=Basis.AUTO_PUBLISHED)
    assert pub.public_search(conn) == []


def test_one_active_entry_per_stall(conn):
    _publish(conn, "B-14")
    with pytest.raises(sqlite3.IntegrityError):
        _publish(conn, "B-14", F150)


def test_missing_provenance_is_refused(conn):
    with pytest.raises(sqlite3.IntegrityError), conn:
        pub.publish_new(conn, stall_id="B-14", vehicle=CIVIC, basis=Basis.HUMAN_APPROVED,
                        source_candidate_id="c-1", approved_by=None, last_verified_at="2026-10-12T00:00:00+00:00")


def test_hide_then_revert_needs_reason_and_restores(conn):
    eid = _publish(conn, "B-14")
    with conn:
        pub.hide(conn, eid, "service:reconciliation")
    assert pub.public_search(conn) == []
    with pytest.raises(ValueError):
        pub.revert_hide(conn, eid, "reviewer:r1", reason="")
    with conn:
        pub.revert_hide(conn, eid, "reviewer:r1", reason="Vehicle still in stall")
    assert len(pub.public_search(conn)) == 1


def test_removed_is_final(conn):
    eid = _publish(conn, "B-14")
    with conn:
        pub.hide(conn, eid, "service:reconciliation")
        pub.confirm_removal(conn, eid, "reviewer:r1")
    with pytest.raises(ValueError):
        pub.revert_hide(conn, eid, "reviewer:r1", reason="oops")


def test_every_change_is_audited_and_chain_holds(conn):
    eid = _publish(conn, "B-14")
    with conn:
        pub.refresh(conn, eid, vehicle={**CIVIC, "model": "Civic Si"}, basis=Basis.HUMAN_CORRECTED,
                    source_candidate_id="c-2", approved_by="reviewer:r2", last_verified_at="2026-10-19T10:00:00+00:00")
        pub.hide(conn, eid, "service:reconciliation")
    actions = [r["action"] for r in conn.execute("SELECT action FROM audit_log ORDER BY seq")]
    assert actions == ["PUBLISH", "REFRESH", "HIDE"]
    assert audit.verify(conn) is None
