"""A6 Checker: flags (PR-08, PR-09, PR-11), review priority (PR-10), and the THRESHOLD-mode refusal (PR-16, E-01)."""
import json

import pytest
from fastapi.testclient import TestClient

from app import audit, checker
from app.db import connect
from app.errors import ApiError

CATALOG = checker.load_catalog()


def fv(value, confidence=0.9):
    return {"value": value, "confidence": None if value in ("UNKNOWN", "NOT_DETERMINABLE") else confidence}


def occupied(make="Honda", model="Civic", years=(2006, 2011), color="white", condition="MOSTLY_INTACT"):
    return {"occupancy": fv("OCCUPIED"), "make": fv(make), "model": fv(model),
            "year_range": fv({"from": years[0], "to": years[1]} if years else "UNKNOWN"),
            "color": fv(color), "condition": fv(condition)}


@pytest.mark.parametrize("fields, expected", [
    (occupied(), set()),
    (occupied(make="honda", model="CIVIC"), set()),                                     # case does not matter
    (occupied(make="Cadillac", model="Cimarron", years=(1990, 1992)), {"PLAUSIBILITY_FAIL"}),  # built 1982-1988
    (occupied(make="Cadillac", model="Cimarron", years=(1970, 1972)), {"ANTIQUE"}),     # live P02 answer
    (occupied(make="Packard", model="120 Super Eight", years=(1937, 1938)), {"ANTIQUE"}),  # live P01: no catalog check
    (occupied(make="Dodge", model="Grand Caravan", years=(1984, 1986)), {"PLAUSIBILITY_FAIL"}),  # starts 1987
    (occupied(make="Chevrolet", model="Impala", years=(1987, 1993)), {"PLAUSIBILITY_FAIL"}),   # in a production gap
    (occupied(make="Chevrolet", model="Impala", years=(1990, 1995)), set()),            # overlaps 1994-1996
    (occupied(make="AMC", model="Trans Am", years=(1978, 1983)), {"NOT_IN_CATALOG"}),   # live J01 answer
    (occupied(years=None), {"UNKNOWN_FIELD"}),                                          # catalog still finds Civic
    (occupied(make="UNKNOWN", model="UNKNOWN"), {"UNKNOWN_FIELD"}),                     # nothing to look up
    ({"occupancy": fv("EMPTY")}, set()),
    ({"occupancy": fv("NOT_DETERMINABLE")}, {"NOT_DETERMINABLE"}),
    (None, {"SCHEMA_INCOMPLETE"}),                                                      # recognition failed
])
def test_flags(fields, expected):
    assert checker.flags_for(fields, CATALOG) == expected


def test_blind_sample_is_repeatable_and_close_to_the_share():
    stalls = [f"S-{i:04d}" for i in range(2000)]
    first = [checker.is_blind("m-1", s) for s in stalls]
    assert first == [checker.is_blind("m-1", s) for s in stalls]
    assert 0.12 < sum(first) / len(first) < 0.18  # 15% share


@pytest.mark.parametrize("flags, classification, expected", [
    ([], "CONFLICT", 1),
    (["SCHEMA_INCOMPLETE"], "NEW", 1),
    ([], "REMOVED", 2),
    ([], "CHANGED", 2),
    (["NOT_IN_CATALOG"], "NEW", 3),
    ([], "NEW", 4),
    (["BLIND_SAMPLE"], "NEW", 4),  # a sampling marker is not a problem
    (["COLOR_DIFF"], "UNCHANGED", 5),
])
def test_priority_order(flags, classification, expected):
    assert checker.priority(flags, classification) == expected


# --- publication mode ---

@pytest.fixture
def conn():
    return connect(":memory:")


def test_default_mode_is_review_all(conn):
    assert checker.publication_mode(conn) == "REVIEW_ALL"


def test_threshold_mode_is_refused_with_reasons_and_the_refusal_is_audited(conn):
    with pytest.raises(ApiError) as e:
        checker.set_publication_mode(conn, "THRESHOLD", "admin-1", "administrator")
    assert e.value.status == 409 and e.value.body["error_code"] == "MODE_PRECONDITION_FAILED"
    assert any(r.startswith("NO_ACCURACY_FLOOR") for r in e.value.body["reasons"])
    assert checker.publication_mode(conn) == "REVIEW_ALL"
    last = conn.execute("SELECT action, actor FROM audit_log ORDER BY seq DESC").fetchone()
    assert tuple(last) == ("MODE_CHANGE_REFUSED", "admin-1")
    assert audit.verify(conn) is None


def test_threshold_still_refused_with_an_accuracy_floor_but_no_accepted_model(conn):
    conn.execute("INSERT INTO config VALUES ('accuracy_floor', '0.95')")
    with pytest.raises(ApiError) as e:
        checker.set_publication_mode(conn, "THRESHOLD", "admin-1", "administrator")
    assert [r.split(":")[0] for r in e.value.body["reasons"]] == ["NO_ACCEPTED_MODEL"]


@pytest.mark.parametrize("role", ["reviewer", "operator", "public", None])
def test_only_an_administrator_can_change_the_mode(conn, role):
    with pytest.raises(ApiError) as e:
        checker.set_publication_mode(conn, "REVIEW_ALL", "someone", role)
    assert e.value.status == 403


def test_setting_review_all_is_audited(conn):
    checker.set_publication_mode(conn, "REVIEW_ALL", "admin-1", "administrator")
    assert conn.execute("SELECT action FROM audit_log").fetchone()[0] == "MODE_CHANGE"


# --- through the pipeline, with the real recordings ---

def test_recorded_survey_reaches_review_with_expected_flags(tmp_path, monkeypatch):
    from app.main import app, get_conn
    from simulator import dataset
    from simulator.sim import upload_mission

    monkeypatch.setenv("STAGING_DIR", str(tmp_path / "staging"))
    monkeypatch.setenv("REDACTED_DIR", str(tmp_path / "redacted"))
    monkeypatch.setenv("DEVICE_KEYS", "SIM:sim-key")
    db = connect(":memory:")
    app.dependency_overrides[get_conn] = lambda: db
    try:
        ids = dataset.image_ids()
        frames = [dataset.frame(i, i, f"f-{n:02d}", f"2026-12-04T12:00:{n:02d}Z") for n, i in enumerate(ids, 1)]
        upload_mission(TestClient(app), "sim-key", "check-run", "SEC-R", "SIM", frames)
    finally:
        app.dependency_overrides.clear()
    rows = {r["stall_id"]: r for r in db.execute("SELECT stall_id, status, flags FROM candidate")}
    assert {r["status"] for r in rows.values()} == {"pending-review"}
    flags = {stall: set(json.loads(r["flags"])) - {"BLIND_SAMPLE"} for stall, r in rows.items()}
    assert flags["P02"] == {"ANTIQUE"}             # "Cadillac Cimarron 1970-1972"
    assert flags["P01"] == {"ANTIQUE"}             # "Packard 120 Super Eight 1937-1938"
    assert flags["J01"] == {"NOT_IN_CATALOG"}      # "AMC Trans Am"
    assert flags["V08"] == {"SCHEMA_INCOMPLETE"}   # truncated answer
    assert flags["V01"] == set()
