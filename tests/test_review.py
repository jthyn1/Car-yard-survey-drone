"""A8 Review through the API (IF-06, IF-08) with the real recordings: E-01 publication gate, DD-09 version check,
reasons, blind items, roles, and a two-survey story (S-06). In mission "survey-2", stalls A-04 and A-11 are blind."""
import itertools

import pytest
from fastapi.testclient import TestClient

from app import audit
from app.db import connect
from app.main import app, get_conn
from simulator import dataset
from simulator.sim import upload_mission

REVIEWER = {"X-Role-Token": "rev-token"}
ADMIN = {"X-Role-Token": "admin-token"}
_ids = itertools.count()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("STAGING_DIR", str(tmp_path / "staging"))
    monkeypatch.setenv("REDACTED_DIR", str(tmp_path / "redacted"))
    monkeypatch.setenv("DEVICE_KEYS", "GS-01:dev-key")
    monkeypatch.setenv("ROLE_TOKENS", "reviewer:r1:rev-token,administrator:admin1:admin-token")
    conn = connect(":memory:")
    app.dependency_overrides[get_conn] = lambda: conn
    yield TestClient(app), conn
    app.dependency_overrides.clear()


def survey(client, mission, stalls, day):
    """stalls: {stall_id: dataset image ID}"""
    frames = [dataset.frame(img, stall, f"{mission}-{stall}", f"2026-{day}T11:00:{n:02d}Z")
              for n, (stall, img) in enumerate(sorted(stalls.items()))]
    upload_mission(client, "dev-key", mission, "SEC-A", "GS-01", frames)


def queue(client):
    return {item["stall_id"]: item for item in client.get("/review/queue", headers=REVIEWER).json()["items"]}


def act(client, item, action, headers=REVIEWER, **extra):
    body = {"schema_version": "1.0", "action_id": f"a-{next(_ids)}", "expected_version": item["version"],
            "action": action, **extra}
    return client.post(f"/review/proposals/{item['proposal_id']}/actions", json=body, headers=headers)


def public(client):
    return {r["location"]: r for r in client.get("/public/vehicles").json()["results"]}


CORRECTION = [{"field": "make", "new_value": "Chevrolet"}, {"field": "model", "new_value": "Cavalier"},
              {"field": "year_from", "new_value": 1995}, {"field": "year_to", "new_value": 2002},
              {"field": "color", "new_value": "blue"}, {"field": "condition", "new_value": "PARTIALLY_STRIPPED"}]


@pytest.fixture
def first_survey(env):
    client, conn = env
    survey(client, "survey-1", {"A-01": "V01", "A-02": "V03", "A-03": "V09", "A-04": "J02", "A-05": "E02",
                                "A-06": "P02"}, "11-01")
    return client, conn


def test_queue_order_and_nothing_public_before_review(first_survey):
    client, _ = first_survey
    q = queue(client)
    assert set(q) == {"A-01", "A-02", "A-03", "A-04", "A-06"}   # A-05 is empty with no entry: no proposal
    order = [item["stall_id"] for item in client.get("/review/queue", headers=REVIEWER).json()["items"]]
    assert order[0] == "A-04"                                     # recognition failed: priority 1
    assert q["A-06"]["priority"] == 3 and "ANTIQUE" in q["A-06"]["flags"]
    assert public(client) == {}                                   # E-01: AI output alone publishes nothing


def test_first_survey_review_publishes_only_what_a_person_decided(first_survey):
    client, conn = first_survey
    q = queue(client)
    for stall in ("A-01", "A-02", "A-03"):
        assert act(client, q[stall], "APPROVE").status_code == 200
    assert act(client, q["A-04"], "CORRECT", changes=CORRECTION).status_code == 200
    assert act(client, q["A-06"], "REJECT", reason_code="NOT_A_SALVAGE_VEHICLE").status_code == 200
    pub = public(client)
    assert set(pub) == {"Row A, Stall 01", "Row A, Stall 02", "Row A, Stall 03", "Row A, Stall 04"}
    assert pub["Row A, Stall 01"]["model"] == "Civic" and pub["Row A, Stall 04"]["model"] == "Cavalier"
    assert pub["Row A, Stall 01"]["last_verified"] == "2026-11-01"           # capture time, not review time (DD-13)
    basis = dict(conn.execute("SELECT stall_id, basis FROM inventory_entry"))
    assert basis["A-04"] == "human-corrected" and basis["A-01"] == "human-approved"
    approver = conn.execute("SELECT approved_by FROM inventory_entry WHERE stall_id = 'A-01'").fetchone()[0]
    assert approver == "reviewer:r1"                                          # from the token (DD-10)
    assert queue(client) == {} and audit.verify(conn) is None


def test_second_survey_story(first_survey):
    """S-06: one car unchanged, one stall emptied, one car replaced, one blind replacement."""
    client, conn = first_survey
    q = queue(client)
    for stall in ("A-01", "A-02", "A-03"):
        act(client, q[stall], "APPROVE")
    act(client, q["A-04"], "CORRECT", changes=CORRECTION)
    act(client, q["A-06"], "REJECT", reason_code="NOT_A_SALVAGE_VEHICLE")

    survey(client, "survey-2", {"A-01": "V01", "A-02": "E02", "A-03": "V07", "A-04": "V03"}, "11-15")
    q = queue(client)
    assert {s: q[s]["classification"] for s in q} == {"A-01": "UNCHANGED", "A-02": "REMOVED", "A-03": "CHANGED",
                                                      "A-04": "CHANGED"}
    assert set(public(client)) == {"Row A, Stall 01"}             # REMOVED and CHANGED are hidden at once (CH-06)

    assert act(client, q["A-01"], "APPROVE").status_code == 200    # D25: AI values replace the published ones
    assert act(client, q["A-02"], "CONFIRM_REMOVAL").status_code == 200
    assert act(client, q["A-03"], "APPROVE").status_code == 200    # Jeep removed, Taurus published
    assert q["A-04"]["blind"] and q["A-04"]["ai_fields"] is None   # PR-11: the reviewer sees no AI values
    assert act(client, q["A-04"], "APPROVE").status_code == 422    # cannot approve values nobody saw
    f150 = [{"field": f, "new_value": v} for f, v in [("make", "Ford"), ("model", "F-150"), ("year_from", 2004),
            ("year_to", 2007), ("color", "white"), ("condition", "MOSTLY_INTACT")]]
    assert act(client, q["A-04"], "CORRECT", changes=f150).status_code == 200

    pub = public(client)
    assert {loc: r["model"] for loc, r in pub.items()} == {"Row A, Stall 01": "Civic", "Row A, Stall 03": "Taurus",
                                                          "Row A, Stall 04": "F-150"}
    assert pub["Row A, Stall 01"]["last_verified"] == "2026-11-15"
    visibility = [r[0] for r in conn.execute("SELECT visibility FROM inventory_entry ORDER BY approved_at")]
    assert visibility.count("removed") == 3 and visibility.count("active") == 3  # nothing deleted, history kept
    blind_flag = conn.execute("SELECT blind FROM review_action WHERE action = 'CORRECT'"
                              " ORDER BY ts DESC LIMIT 1").fetchone()[0]
    assert blind_flag == 1 and audit.verify(conn) is None


def test_revert_hide_needs_a_reason_and_restores_the_car(first_survey):
    client, _ = first_survey
    act(client, queue(client)["A-02"], "APPROVE")
    survey(client, "survey-2", {"A-02": "E02"}, "11-15")
    item = queue(client)["A-02"]
    assert public(client) == {}
    r = act(client, item, "REVERT_HIDE")
    assert r.status_code == 422 and r.json()["error_code"] == "REASON_REQUIRED"
    assert act(client, item, "REVERT_HIDE", reason_code="CAR_STILL_THERE").status_code == 200
    assert set(public(client)) == {"Row A, Stall 02"}


def test_reject_needs_a_reason(first_survey):
    client, _ = first_survey
    r = act(client, queue(client)["A-01"], "REJECT", reason_code="  ")
    assert r.status_code == 422 and r.json()["error_code"] == "REASON_REQUIRED"


def test_stale_version_is_refused(first_survey):
    client, _ = first_survey
    item = queue(client)["A-01"]
    assert act(client, item, "APPROVE").status_code == 200
    r = act(client, item, "REJECT", reason_code="X")            # a second reviewer working from the old version
    assert r.status_code == 409 and r.json()["error_code"] == "VERSION_CONFLICT"


def test_a_decision_made_between_check_and_write_is_caught(first_survey, monkeypatch):
    """E-13: reviewer B decides while reviewer A's request is between its version check and its write."""
    from app import review
    client, conn = first_survey
    item = queue(client)["A-01"]
    real = review.ai_vehicle

    def other_reviewer_wins(fields):
        conn.execute("UPDATE proposal SET status = 'decided', version = version + 1 WHERE proposal_id = ?",
                     (item["proposal_id"],))
        conn.commit()
        return real(fields)
    monkeypatch.setattr(review, "ai_vehicle", other_reviewer_wins)
    r = act(client, item, "APPROVE")
    assert r.status_code == 409 and r.json()["error_code"] == "VERSION_CONFLICT"
    assert conn.execute("SELECT COUNT(*) FROM inventory_entry").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM review_action").fetchone()[0] == 0


def test_retrying_the_same_action_has_no_second_effect(first_survey):
    client, conn = first_survey
    item = queue(client)["A-01"]
    body = {"schema_version": "1.0", "action_id": "same-id", "expected_version": item["version"], "action": "APPROVE"}
    url = f"/review/proposals/{item['proposal_id']}/actions"
    assert client.post(url, json=body, headers=REVIEWER).json()["result"] == "APPROVE"
    assert client.post(url, json=body, headers=REVIEWER).json()["result"] == "ALREADY_APPLIED"
    assert conn.execute("SELECT COUNT(*) FROM inventory_entry").fetchone()[0] == 1


@pytest.mark.parametrize("action, extra", [("CONFIRM_REMOVAL", {}), ("REVERT_HIDE", {"reason_code": "X"})])
def test_actions_that_do_not_fit_the_classification_are_refused(first_survey, action, extra):
    client, _ = first_survey
    assert act(client, queue(client)["A-01"], action, **extra).status_code == 422   # A-01 is NEW


def test_approve_needs_known_values(first_survey):
    client, _ = first_survey
    r = act(client, queue(client)["A-04"], "APPROVE")             # recognition failed: nothing to approve
    assert r.status_code == 422


@pytest.mark.parametrize("changes", [
    CORRECTION[:5],                                                               # condition missing
    CORRECTION[:4] + [{"field": "color", "new_value": "maroon"}] + CORRECTION[5:],
    [{"field": "approved_by", "new_value": "someone-else"}] + CORRECTION,          # not a vehicle field
])
def test_bad_corrections_are_refused(first_survey, changes):
    client, _ = first_survey
    assert act(client, queue(client)["A-04"], "CORRECT", changes=changes).status_code == 422


def test_roles(first_survey):
    client, _ = first_survey
    item = queue(client)["A-01"]
    assert client.get("/review/queue").status_code == 401
    assert client.get("/review/queue", headers={"X-Role-Token": "wrong"}).status_code == 401
    assert client.get("/review/queue", headers=ADMIN).status_code == 403
    assert act(client, item, "APPROVE", headers=ADMIN).status_code == 403
    assert client.post("/admin/publication-mode", json={"mode": "THRESHOLD"}, headers=REVIEWER).status_code == 403
    r = client.post("/admin/publication-mode", json={"mode": "THRESHOLD"}, headers=ADMIN)
    assert r.status_code == 409 and r.json()["error_code"] == "MODE_PRECONDITION_FAILED"


def test_reviewer_identity_cannot_be_set_in_the_body(first_survey):
    client, conn = first_survey
    act(client, queue(client)["A-01"], "APPROVE", reviewer_id="reviewer:mallory")
    assert conn.execute("SELECT reviewer_id FROM review_action").fetchone()[0] == "reviewer:r1"


def test_resurvey_before_review_is_sorted_out_by_a_person(first_survey):
    """D28: survey 2 hides A-02's F-150 (REMOVED), survey 3 sees it again before anyone reviewed survey 2."""
    client, conn = first_survey
    act(client, queue(client)["A-02"], "APPROVE")
    survey(client, "survey-2", {"A-02": "E02"}, "11-15")
    removed = queue(client)["A-02"]
    survey(client, "survey-3", {"A-02": "V03"}, "11-29")
    items = [i for i in client.get("/review/queue", headers=REVIEWER).json()["items"] if i["stall_id"] == "A-02"]
    conflict = items[0]
    assert conflict["classification"] == "CONFLICT" and "OPEN_PROPOSAL" in conflict["flags"]
    assert [i["classification"] for i in items] == ["CONFLICT", "REMOVED"]
    r = act(client, conflict, "CORRECT", changes=CORRECTION)              # the car is hidden: decide REMOVED first
    assert r.status_code == 409 and "decide that one first" in r.json()["message"]
    assert act(client, removed, "REVERT_HIDE", reason_code="CAR_STILL_THERE").status_code == 200
    assert act(client, conflict, "REJECT", reason_code="SUPERSEDED").status_code == 200   # stale, but closable
    assert set(public(client)) == {"Row A, Stall 02"} and queue(client).get("A-02") is None
    assert audit.verify(conn) is None
