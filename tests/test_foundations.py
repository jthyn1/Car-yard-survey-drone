import sqlite3

import pytest

from app import audit
from app.db import connect
from app.status import (
    CANDIDATE_TRANSITIONS,
    VISIBILITY_TRANSITIONS,
    CandidateStatus as C,
    Visibility as V,
    check_transition,
)


@pytest.fixture
def conn():
    return connect(":memory:")


def _three_entries(conn):
    with conn:
        for i in range(3):
            audit.append(conn, "inventory_entry", f"e{i}", "PUBLISH", "reviewer:r1", after={"make": "Honda"})


# --- status models (NFR-06) ---

def test_candidate_happy_path_is_allowed():
    for old, new in [(C.PREPARED, C.RECOGNIZED), (C.RECOGNIZED, C.PENDING_REVIEW), (C.PENDING_REVIEW, C.HUMAN_APPROVED)]:
        check_transition(CANDIDATE_TRANSITIONS, old, new)


@pytest.mark.parametrize("old,new", [
    (C.RECOGNIZED, C.HUMAN_APPROVED),   # skipping review
    (C.RECOGNIZED, C.AUTO_PUBLISHED),   # reserved mode, unreachable
    (C.REJECTED, C.HUMAN_APPROVED),     # terminal state
    (C.NOT_SURVEYED, C.RECOGNIZED),
])
def test_candidate_illegal_transitions_raise(old, new):
    with pytest.raises(ValueError):
        check_transition(CANDIDATE_TRANSITIONS, old, new)


def test_removed_vehicle_cannot_come_back():
    with pytest.raises(ValueError):
        check_transition(VISIBILITY_TRANSITIONS, V.REMOVED, V.ACTIVE)


# --- audit log (FR-20, E-07) ---

def test_chain_verifies(conn):
    _three_entries(conn)
    assert audit.verify(conn) is None


def test_update_and_delete_are_blocked(conn):
    _three_entries(conn)
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE audit_log SET actor = 'x' WHERE seq = 2")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM audit_log WHERE seq = 2")


def test_edited_entry_is_detected(conn):
    _three_entries(conn)
    conn.execute("DROP TRIGGER audit_no_update")  # simulate someone with raw database access
    conn.execute("""UPDATE audit_log SET after = '{"make": "Toyota"}' WHERE seq = 2""")
    assert audit.verify(conn) == 2


def test_deleted_entry_is_detected(conn):
    _three_entries(conn)
    conn.execute("DROP TRIGGER audit_no_delete")
    conn.execute("DELETE FROM audit_log WHERE seq = 2")
    assert audit.verify(conn) == 3


def test_entry_rolls_back_with_its_change(conn):
    with pytest.raises(RuntimeError):
        with conn:
            audit.append(conn, "inventory_entry", "e1", "PUBLISH", "reviewer:r1")
            raise RuntimeError("the change itself failed")
    assert conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 0


def test_concurrent_writers_never_share_a_sequence_number(tmp_path):
    """Found in the debug review: two connections could read the same last seq and collide."""
    import threading

    path = tmp_path / "audit.db"
    connect(str(path)).close()
    errors = []

    def writer(name):
        c = connect(str(path))
        try:
            for i in range(40):
                with c:
                    audit.append(c, "test", f"{name}-{i}", "WRITE", name)
        except Exception as e:  # noqa: BLE001
            errors.append(e)
        finally:
            c.close()

    threads = [threading.Thread(target=writer, args=(n,)) for n in ("a", "b", "c")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    c = connect(str(path))
    assert errors == [] and c.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 120
    assert audit.verify(c) is None
