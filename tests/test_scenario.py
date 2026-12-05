"""The two-survey scenario end to end (S-04, S-06, E-06 with real recordings) and history reconstruction (E-07)."""
import pytest
from fastapi.testclient import TestClient

from app import audit, history
from app.db import connect
from app.main import app, get_conn
from simulator import scenario as sc

SCENARIO = sc.load("scenarios/two_surveys.json")


@pytest.fixture(scope="module")
def story(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("story")
    mp = pytest.MonkeyPatch()
    mp.setenv("MODEL_MODE", "replay")
    mp.setenv("RECOGNITION_BACKOFF_S", "0")
    mp.setenv("STAGING_DIR", str(tmp / "staging"))
    mp.setenv("REDACTED_DIR", str(tmp / "redacted"))
    mp.setenv("DEVICE_KEYS", "GS-01:dev-key")
    mp.setenv("ROLE_TOKENS", "reviewer:demo-script:script-token")
    conn = connect(":memory:")
    app.dependency_overrides[get_conn] = lambda: conn
    client = TestClient(app)
    log = {}
    for n in (1, 2):
        log[f"upload-{n}"] = sc.run_survey(client, SCENARIO, n, "dev-key")
        log[f"queue-{n}"] = {i["stall_id"]: i for i in client.get(
            "/review/queue", headers={"X-Role-Token": "script-token"}).json()["items"]}
        log[f"public-before-review-{n}"] = client.get("/public/vehicles").json()["results"]
        log[f"review-{n}"] = sc.apply_reviews(client, SCENARIO, n, "script-token")
        log[f"public-{n}"] = {r["location"]: r for r in client.get("/public/vehicles").json()["results"]}
    yield conn, log
    app.dependency_overrides.clear()
    mp.undo()


def test_transport_faults_were_answered_and_recovered(story):
    _, log = story
    assert ("frame survey-1-A-02", 422) in log["upload-1"] and ("commit", 409) in log["upload-1"]
    assert log["upload-1"][-1] == ("commit", 200) and log["upload-2"][-1] == ("commit", 200)


def test_every_scripted_decision_was_accepted(story):
    _, log = story
    assert [r for r in log["review-1"] + log["review-2"] if r[2] != 200] == []


def test_survey_1_queue(story):
    conn, log = story
    q = log["queue-1"]
    assert set(q) == {"A-01", "A-02", "A-03", "A-04", "A-05", "A-06", "A-07", "A-10"}  # A-08 empty, A-09 blurred
    assert q["A-05"]["priority"] == 1 and "ANTIQUE" in q["A-06"]["flags"]
    reason = conn.execute("SELECT not_surveyed_reason FROM candidate WHERE mission_id = 'survey-1'"
                          " AND stall_id = 'A-09'").fetchone()[0]
    assert reason == "BLUR" and log["public-before-review-1"] == []


def test_survey_2_classifications_and_hides(story):
    _, log = story
    q = log["queue-2"]
    assert {s: i["classification"] for s, i in q.items()} == {
        "A-01": "UNCHANGED", "A-02": "REMOVED", "A-03": "CHANGED", "A-05": "NEW", "A-06": "CHANGED",
        "A-07": "UNCHANGED", "A-08": "NEW", "A-10": "UNCHANGED", "A-11": "NEW"}
    assert "COLOR_DIFF" in q["A-07"]["flags"] and q["A-11"]["blind"]
    hidden_now = {r["location"] for r in log["public-before-review-2"]}
    assert "Row A, Stall 02" not in hidden_now and "Row A, Stall 03" not in hidden_now  # CH-06, before review
    assert "Row A, Stall 06" not in hidden_now                                          # misread Oldsmobile


def test_final_public_listing(story):
    _, log = story
    final = {loc: (r["make"], r["model"], r["color"], r["last_verified"]) for loc, r in log["public-2"].items()}
    assert final == {
        "Row A, Stall 01": ("Honda", "Civic", "White", "2026-11-15"),
        "Row A, Stall 03": ("Ford", "Taurus", "Red", "2026-11-15"),
        "Row A, Stall 04": ("Nissan", "Altima", "White", "2026-11-01"),        # over-exposed: date unchanged
        "Row A, Stall 06": ("Oldsmobile", "Cutlass wagon", "Beige", "2026-11-01"),  # hide reverted
        "Row A, Stall 07": ("Chevrolet", "Impala", "Black", "2026-11-15"),
        "Row A, Stall 08": ("Dodge", "Grand Caravan", "White", "2026-11-15"),
        "Row A, Stall 10": ("Toyota", "Corolla", "White", "2026-11-15"),
        "Row A, Stall 11": ("Ford", "Explorer Sport", "White", "2026-11-15"),
    }


def test_history_of_a_replaced_vehicle_is_complete(story):
    """E-07: stall A-03 held a Jeep, then a Taurus. The audit log alone tells the whole story."""
    conn, _ = story
    actions = [(e["entity_type"], e["action"]) for e in history.stall_history(conn, "A-03")]
    assert actions == [
        ("candidate", "PREPARE"), ("candidate", "RECOGNIZE"), ("candidate", "CHECK"), ("proposal", "PROPOSE"),
        ("inventory_entry", "PUBLISH"), ("proposal", "REVIEW_APPROVE"),
        ("candidate", "PREPARE"), ("candidate", "RECOGNIZE"), ("candidate", "CHECK"),
        ("inventory_entry", "HIDE"), ("proposal", "PROPOSE"),
        ("inventory_entry", "CONFIRM_REMOVAL"), ("inventory_entry", "PUBLISH"), ("proposal", "REVIEW_APPROVE"),
    ]


def test_inventory_can_be_rebuilt_from_the_audit_log(story):
    conn, _ = story
    for stall in [f"A-{i:02d}" for i in range(1, 12)]:
        rebuilt = history.rebuild_entries(history.stall_history(conn, stall))
        current = {r["entry_id"]: dict(r) for r in conn.execute(
            "SELECT * FROM inventory_entry WHERE stall_id = ?", (stall,))}
        assert rebuilt == current


def test_every_published_value_traces_to_evidence_and_a_person(story):
    """Each entry -> its candidate (frames, model version) -> the proposal -> the review action and reviewer."""
    conn, _ = story
    rows = conn.execute(
        "SELECT e.stall_id, e.approved_by, c.model_version, c.frame_refs, c.prep_version, r.reviewer_id, r.action"
        " FROM inventory_entry e JOIN candidate c ON c.candidate_id = e.source_candidate_id"
        " JOIN proposal p ON p.candidate_id = c.candidate_id JOIN review_action r ON r.proposal_id = p.proposal_id"
        " WHERE e.visibility = 'active'").fetchall()
    assert len(rows) == 8
    for r in rows:
        assert r["approved_by"] == r["reviewer_id"] == "reviewer:demo-script"
        assert r["frame_refs"] != "[]" and r["prep_version"] and r["model_version"]


def test_tampering_with_the_story_is_detected(story):
    conn, _ = story
    assert audit.verify(conn) is None
    conn.execute("DROP TRIGGER audit_no_update")               # an attacker with database access
    conn.execute("UPDATE audit_log SET actor = 'reviewer:someone-else' WHERE action = 'REVIEW_CORRECT'"
                 " AND seq = (SELECT MIN(seq) FROM audit_log WHERE action = 'REVIEW_CORRECT')")
    bad = audit.verify(conn)
    assert bad is not None and conn.execute("SELECT action FROM audit_log WHERE seq = ?", (bad,)).fetchone()[0] \
        == "REVIEW_CORRECT"
