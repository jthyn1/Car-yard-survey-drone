"""E-03 exactly-once ingest under faults (FR-12, NFR-15), plus device credentials (NFR-12)."""
import pytest
from fastapi.testclient import TestClient

from app.db import connect
from app.main import app, get_conn
from simulator.sim import upload_mission


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("STAGING_DIR", str(tmp_path))
    monkeypatch.setenv("DEVICE_KEYS", "GS-01:key-one,GS-02:key-two")
    c = connect(":memory:")
    app.dependency_overrides[get_conn] = lambda: c
    yield c
    app.dependency_overrides.clear()


@pytest.fixture
def client(conn):
    return TestClient(app)


def frames(n=5):
    return [{"frame_id": f"f-{i:03d}", "stall_id": f"B-{10 + i}", "view_type": "overhead",
             "capture_ts": f"2026-10-12T11:31:{i:02d}Z", "data": f"frame {i} ".encode() * 200} for i in range(n)]


def upload(client, **faults):
    return upload_mission(client, "key-one", "m-1", "SEC-B", "GS-01", frames(), **faults)


def assert_stored_exactly_once(conn, tmp_path, upload_id):
    files = sorted(p.name for p in (tmp_path / upload_id).iterdir())
    assert files == [f["frame_id"] for f in frames()]  # no duplicates, no leftover .part files
    for f in frames():
        assert (tmp_path / upload_id / f["frame_id"]).read_bytes() == f["data"]
    status = conn.execute("SELECT status FROM upload WHERE upload_id = ?", (upload_id,)).fetchone()[0]
    assert status == "committed"


def test_nominal_upload(client, conn, tmp_path):
    upload_id, log = upload(client)
    assert log[-1] == ("commit", 200)
    assert_stored_exactly_once(conn, tmp_path, upload_id)


def test_reposting_manifest_returns_same_upload(client):
    first, _ = upload(client)
    second, _ = upload(client)
    assert first == second


def test_duplicate_frames_stored_once(client, conn, tmp_path):
    upload_id, log = upload(client, duplicate=True)
    assert sum(1 for req, _ in log if req.startswith("frame")) == 10
    assert_stored_exactly_once(conn, tmp_path, upload_id)


def test_corrupted_frame_rejected_then_resent(client, conn, tmp_path):
    upload_id, log = upload(client, corrupt={"f-002"})
    assert ("frame f-002", 422) in log
    assert ("commit", 409) in log
    assert_stored_exactly_once(conn, tmp_path, upload_id)


def test_link_drop_resumes_with_missing_frames_only(client, conn, tmp_path):
    upload_id, log = upload(client, drop_after=2)
    assert [s for req, s in log if req == "commit"] == [409, 200]
    assert sum(1 for req, _ in log if req.startswith("frame")) == 5  # nothing re-sent twice
    assert_stored_exactly_once(conn, tmp_path, upload_id)


def test_out_of_order_keeps_capture_times(client, conn, tmp_path):
    upload_id, _ = upload(client, reverse=True)
    stored = dict(conn.execute("SELECT frame_id, capture_ts FROM frame WHERE upload_id = ?", (upload_id,)).fetchall())
    assert stored == {f["frame_id"]: f["capture_ts"] for f in frames()}


def test_all_faults_at_once(client, conn, tmp_path):
    upload_id, _ = upload(client, drop_after=3, duplicate=True, corrupt={"f-001", "f-004"}, reverse=True)
    assert_stored_exactly_once(conn, tmp_path, upload_id)


def manifest(frame_ids=()):
    return {"schema_version": "1.0", "mission_id": "m-1", "section_id": "SEC-B", "device_id": "GS-01",
            "frame_count": len(frame_ids),
            "frames": [{"frame_id": fid, "stall_id": "B-10", "view_type": "overhead",
                        "capture_ts": "2026-10-12T11:31:00Z", "sha256": "0" * 64, "bytes": 1} for fid in frame_ids]}


def test_unknown_device_key_is_rejected(client):
    r = client.post("/edge/missions/m-1/uploads", headers={"X-Device-Key": "wrong-key"}, json=manifest())
    assert r.status_code == 401 and r.json()["error_code"] == "UNAUTHENTICATED"


def test_device_cannot_upload_as_another_device(client):
    r = client.post("/edge/missions/m-1/uploads", headers={"X-Device-Key": "key-two"}, json=manifest())
    assert r.status_code == 403 and r.json()["error_code"] == "FORBIDDEN"


def test_device_cannot_touch_another_devices_upload(client):
    upload_id, _ = upload(client)
    r = client.post(f"/edge/uploads/{upload_id}/commit", headers={"X-Device-Key": "key-two"})
    assert r.status_code == 403


def test_path_characters_in_ids_are_refused(client):
    r = client.post("/edge/missions/m-1/uploads", headers={"X-Device-Key": "key-one"},
                    json=manifest(["../../etc/x"]))
    assert r.status_code == 422 and r.json()["error_code"] == "SCHEMA_INVALID"


def test_duplicate_frame_ids_in_a_manifest_are_refused(client):
    """Found in the debug review: this used to crash with a database error (500)."""
    r = client.post("/edge/missions/m-1/uploads", headers={"X-Device-Key": "key-one"}, json=manifest(["f-1", "f-1"]))
    assert r.status_code == 422 and r.json()["error_code"] == "SCHEMA_INVALID"
