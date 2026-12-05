"""A5 Recognition: IF-04 contract breaches (EX-07, S-09), abstention (PR-07), and replay of real recordings (CH-10).

Contract-breach responses are hand-written on purpose: a real model rarely produces them on demand.
Everything else replays responses recorded from the live model (fixtures/recordings/).
"""
import json

import pytest

from app import recognition
from app.recognition import ContractBreach, ModelUnavailable, abstain, normalize, validate

GOOD = {
    "occupancy": {"value": "OCCUPIED", "confidence": 0.97},
    "make": {"value": "Honda", "confidence": 0.91},
    "model": {"value": "UNKNOWN", "confidence": None},
    "year_range": {"value": {"from": 2006, "to": 2011}, "confidence": 0.62},
    "color": {"value": "silver", "confidence": 0.88},
    "condition": {"value": "PARTIALLY_STRIPPED", "confidence": 0.74},
}


def with_(**changes):
    resp = {k: dict(v) for k, v in GOOD.items()}
    for name, fv in changes.items():
        if fv is None:
            resp.pop(name)
        else:
            resp[name] = fv
    return resp


def test_valid_response_passes_and_components_default_to_not_determinable():
    fields = validate(GOOD, components_requested=False)
    assert fields["make"] == {"value": "Honda", "confidence": 0.91}
    assert fields["engine_bay"] == {"value": "NOT_DETERMINABLE", "confidence": None}


@pytest.mark.parametrize("resp, why", [
    (with_(color=None), "required field missing"),
    (with_(make={"value": "Honda", "confidence": 1.4}), "confidence above 1"),
    (with_(make={"value": "Honda"}), "confidence missing on a value"),
    (with_(model={"value": "UNKNOWN", "confidence": 0.5}), "UNKNOWN with a confidence"),
    (with_(condition={"value": "BRAND_NEW", "confidence": 0.9}), "condition outside the scale"),
    (with_(color={"value": "maroon", "confidence": 0.9}), "color outside the vocabulary"),
    (with_(year_range={"value": {"from": 2011, "to": 2006}, "confidence": 0.6}), "year range reversed"),
    (with_(occupancy={"value": "EMPTY", "confidence": 0.9}), "vehicle fields on an EMPTY stall"),
    (["not", "an", "object"], "not a JSON object"),
    (with_(color="silver"), "flat value instead of {value, confidence} (seen from the live model)"),
    (with_(year_range={"value": [2006, 2011], "confidence": 0.6}), "year range as a list"),
    (with_(make={"value": {"name": "Honda"}, "confidence": 0.9}), "make as an object"),
    (with_(year_range={"value": "NOT_DETERMINABLE", "confidence": None}), "wrong no-value token for a vehicle field"),
    (with_(make={"value": "NOT_DETERMINABLE", "confidence": None}), "NOT_DETERMINABLE make would be published"),
    (with_(occupancy={"value": "UNKNOWN", "confidence": None}), "occupancy uses NOT_DETERMINABLE, not UNKNOWN"),
])
def test_contract_breaches_are_rejected(resp, why):
    with pytest.raises(ContractBreach):
        validate(resp, components_requested=False)


def test_component_fields_required_when_engine_bay_view_exists():
    with pytest.raises(ContractBreach):
        validate(GOOD, components_requested=True)


def test_normalize_fixes_case_only():
    raw = with_(color={"value": "Silver", "confidence": 0.9}, model={"value": "unknown", "confidence": 0.3})
    fields = validate(normalize(raw), components_requested=False)
    assert fields["color"]["value"] == "silver"
    assert fields["model"] == {"value": "UNKNOWN", "confidence": None}


def test_abstention_turns_low_confidence_into_unknown():
    fields = abstain(validate(GOOD, False), level=0.7)
    assert fields["year_range"] == {"value": "UNKNOWN", "confidence": None}  # 0.62 < 0.7
    assert fields["condition"]["value"] == "PARTIALLY_STRIPPED"            # 0.74 >= 0.7


def test_low_confidence_occupancy_drops_vehicle_fields():
    fields = abstain(validate(GOOD, False), level=0.99)
    assert fields == {"occupancy": {"value": "NOT_DETERMINABLE", "confidence": None}}


# --- through the service, with a scripted adapter standing in for the runtime ---

class Scripted:
    model_version = "scripted+p1"

    def __init__(self, *outcomes):
        self.outcomes, self.calls = list(outcomes), 0

    def recognize(self, images, components_requested):
        self.calls += 1
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out if "finish_reason" in out else {"content": json.dumps(out), "finish_reason": "stop"}


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    """One prepared candidate with a redacted image on disk."""
    from app.db import connect
    monkeypatch.setenv("REDACTED_DIR", str(tmp_path))
    (tmp_path / "img-1.jpg").write_bytes(b"jpeg bytes")
    conn = connect(":memory:")
    conn.execute("INSERT INTO upload VALUES ('u-1', 'm-1', 'SEC-A', 'GS-01', 'committed', 't', 't')")
    conn.execute("INSERT INTO candidate (candidate_id, mission_id, stall_id, upload_id, status, frame_refs, crop_refs,"
                 " capture_ts, prep_version) VALUES ('c-1', 'm-1', 'A-01', 'u-1', 'prepared', '[\"img-1\"]',"
                 " '{\"overhead\": \"img-1\"}', '2026-10-12T11:31:00Z', 'prep-1.0')")
    conn.commit()
    return conn


def candidate(conn):
    return dict(conn.execute("SELECT * FROM candidate WHERE candidate_id = 'c-1'").fetchone())


def test_breach_marks_recognition_error_without_partial_fields(prepared):
    recognition.recognize(prepared, "c-1", Scripted(with_(color=None)))
    c = candidate(prepared)
    assert c["status"] == "recognition-error" and c["ai_fields"] is None
    assert c["recognition_error"].startswith("CONTRACT_BREACH")


def test_truncated_answer_is_a_breach_not_an_outage(prepared):
    """Seen live: the model's reasoning filled Ollama's 4,096-token window and the answer came back empty."""
    recognition.recognize(prepared, "c-1", Scripted({"content": "", "finish_reason": "length"}))
    assert candidate(prepared)["recognition_error"].startswith("CONTRACT_BREACH: TRUNCATED")


def test_non_json_answer_is_a_breach(prepared):
    recognition.recognize(prepared, "c-1", Scripted({"content": "It is a Honda.", "finish_reason": "stop"}))
    assert candidate(prepared)["recognition_error"] == "CONTRACT_BREACH: response is not JSON"


def test_model_outage_is_retried_then_succeeds(prepared):
    adapter = Scripted(ModelUnavailable("timeout"), GOOD)
    recognition.recognize(prepared, "c-1", adapter)
    c = candidate(prepared)
    assert adapter.calls == 2 and c["status"] == "recognized" and c["recognition_error"] is None


def test_model_outage_after_retry_limit_is_an_error(prepared):
    adapter = Scripted(*[ModelUnavailable("down")] * recognition.MAX_ATTEMPTS)
    recognition.recognize(prepared, "c-1", adapter)
    c = candidate(prepared)
    assert adapter.calls == recognition.MAX_ATTEMPTS
    assert c["status"] == "recognition-error" and "MODEL_UNAVAILABLE" in c["recognition_error"]


def test_recognized_candidate_records_model_version_and_is_audited(prepared):
    recognition.recognize(prepared, "c-1", Scripted(GOOD))
    c = candidate(prepared)
    assert c["model_version"] == "scripted+p1" and json.loads(c["ai_fields"])["make"]["value"] == "Honda"
    actor = prepared.execute("SELECT actor FROM audit_log WHERE action = 'RECOGNIZE'").fetchone()[0]
    assert actor.endswith("scripted+p1")


def test_replay_without_recording_is_model_unavailable(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDINGS_DIR", str(tmp_path))
    with pytest.raises(ModelUnavailable):
        recognition.ReplayAdapter("qwen3.5:4b+p1").recognize({"overhead": b"x"}, False)


# --- replay of the real recordings (CH-10) ---

def test_every_dataset_image_replays_from_a_real_recording(tmp_path, monkeypatch):
    """The whole dataset goes through ingest -> frame prep -> recognition with recorded responses. No request may
    miss its recording; that would mean redaction is not byte-for-byte repeatable or the prompt changed."""
    from fastapi.testclient import TestClient

    from app.db import connect
    from app.main import app, get_conn
    from simulator import dataset
    from simulator.sim import upload_mission

    monkeypatch.setenv("STAGING_DIR", str(tmp_path / "staging"))
    monkeypatch.setenv("REDACTED_DIR", str(tmp_path / "redacted"))
    monkeypatch.setenv("DEVICE_KEYS", "SIM:sim-key")
    conn = connect(":memory:")
    app.dependency_overrides[get_conn] = lambda: conn
    try:
        ids = dataset.image_ids()
        frames = [dataset.frame(i, f"R-{n:02d}", f"f-{n:02d}", f"2026-12-04T12:00:{n:02d}Z") for n, i in enumerate(ids, 1)]
        upload_mission(TestClient(app), "sim-key", "replay-run", "SEC-R", "SIM", frames)
    finally:
        app.dependency_overrides.clear()
    rows = conn.execute("SELECT status, recognition_error FROM candidate").fetchall()
    assert len(rows) == len(ids)
    assert not [r for r in rows if (r["recognition_error"] or "").startswith("MODEL_UNAVAILABLE")]
    assert {r["status"] for r in rows} == {"pending-review"}  # recognized or failed, then checked
