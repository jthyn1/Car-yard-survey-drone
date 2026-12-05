"""E-04 Frame Preparation: quality gate (PR-04), redaction before persistence (CTL-01), raw deletion (PR-03)."""
import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import audit, frameprep
from app.db import connect
from app.main import app, get_conn
from simulator.degrade import blur, overexpose
from simulator.sim import upload_mission

IMAGES = Path("dataset/images")


@pytest.fixture
def env(tmp_path, monkeypatch):
    staging, redacted = tmp_path / "staging", tmp_path / "redacted"
    monkeypatch.setenv("STAGING_DIR", str(staging))
    monkeypatch.setenv("REDACTED_DIR", str(redacted))
    monkeypatch.setenv("DEVICE_KEYS", "GS-01:key-one")
    conn = connect(":memory:")
    app.dependency_overrides[get_conn] = lambda: conn
    yield conn, staging, redacted
    app.dependency_overrides.clear()


def image(name):
    return (IMAGES / f"{name}.jpg").read_bytes()


def frame(frame_id, stall_id, data, view="overhead", second=0):
    return {"frame_id": frame_id, "stall_id": stall_id, "view_type": view,
            "capture_ts": f"2026-10-12T11:31:{second:02d}Z", "data": data}


def survey(env, frames, mission="m-1"):
    conn, _, _ = env
    upload_id, _ = upload_mission(TestClient(app), "key-one", mission, "SEC-A", "GS-01", frames)
    return {r["stall_id"]: dict(r) for r in conn.execute("SELECT * FROM candidate WHERE upload_id = ?", (upload_id,))}


def staged_files(staging):
    return [p for p in staging.rglob("*") if p.is_file()]


def test_usable_frame_is_redacted_kept_and_raw_deleted(env):
    conn, staging, redacted = env
    cands = survey(env, [frame("f-1", "A-01", image("V01"))])
    c = cands["A-01"]
    assert c["status"] != "not-surveyed" and c["not_surveyed_reason"] is None  # prepared, then sent to recognition
    image_id = json.loads(c["crop_refs"])["overhead"]
    assert (redacted / f"{image_id}.jpg").exists()
    assert staged_files(staging) == []  # PR-03: nothing raw remains


def test_blurred_frame_makes_stall_not_surveyed(env):
    _, staging, redacted = env
    cands = survey(env, [frame("f-1", "A-01", blur(image("V02"), sigma=4))])
    assert cands["A-01"]["status"] == "not-surveyed"
    assert cands["A-01"]["not_surveyed_reason"] == "BLUR"
    assert staged_files(staging) == [] and not redacted.exists()  # unusable frames are never kept


def test_overexposed_frame_makes_stall_not_surveyed(env):
    cands = survey(env, [frame("f-1", "A-01", overexpose(image("V02"), gain=3.0))])
    assert cands["A-01"]["not_surveyed_reason"] == "EXPOSURE"


def test_one_bad_frame_does_not_lose_the_stall(env):
    cands = survey(env, [frame("f-1", "A-01", blur(image("V03"), sigma=4), second=1),
                         frame("f-2", "A-01", image("V03"), second=2)])
    c = cands["A-01"]
    assert c["status"] != "not-surveyed"
    assert len(json.loads(c["frame_refs"])) == 1
    assert c["capture_ts"] == "2026-10-12T11:31:02Z"  # time of the frame actually used


def test_sharpest_frame_is_chosen_per_view(env):
    conn, _, _ = env
    cands = survey(env, [frame("f-1", "A-01", blur(image("V04"), sigma=1), view="oblique"),  # soft but usable
                         frame("f-2", "A-01", image("V04"), view="oblique"),
                         frame("f-3", "A-01", image("V05"), view="overhead")])
    c = cands["A-01"]
    sharp = conn.execute("SELECT image_id FROM prepared_frame WHERE frame_id = 'f-2'").fetchone()[0]
    refs = json.loads(c["crop_refs"])
    assert refs["oblique"] == sharp and set(refs) == {"oblique", "overhead"}
    assert len(json.loads(c["frame_refs"])) == 3


def test_detected_regions_are_blacked_out(env):
    """Tests the obscuring mechanism, not detection quality: on J03 the face cascade fires twice (both are false
    positives on gravel). Every detected box must come out black. Detection recall is reported in E-04."""
    conn, _, redacted = env
    cands = survey(env, [frame("f-1", "A-01", image("J03"))])
    faces, _ = frameprep.detect(cv2.imread(str(IMAGES / "J03.jpg"), cv2.IMREAD_GRAYSCALE))
    assert len(faces) == 2
    assert conn.execute("SELECT faces FROM prepared_frame").fetchone()[0] == 2
    out = cv2.imread(str(redacted / f"{json.loads(cands['A-01']['crop_refs'])['overhead']}.jpg"))
    for x, y, w, h in faces:
        assert out[y + 2:y + h - 2, x + 2:x + w - 2].mean() < 3  # inner area; JPEG softens the edges


def test_obscure_is_irreversible():
    img = np.full((50, 50, 3), 200, np.uint8)
    frameprep.obscure(img, [(10, 10, 20, 20)])
    assert img[10:30, 10:30].max() == 0 and img[0, 0, 0] == 200


def test_unreadable_frame_is_quarantined_then_purged(env):
    conn, staging, redacted = env
    cands = survey(env, [frame("f-1", "A-01", b"not an image " * 50)])
    assert cands["A-01"]["not_surveyed_reason"] == "REDACTION_FAILED"
    assert len(staged_files(staging)) == 1  # EX-06: kept in staging only, never persisted
    assert frameprep.purge_staging(conn, limit_hours=24) == []  # not expired yet
    assert len(frameprep.purge_staging(conn, limit_hours=0)) == 1
    assert staged_files(staging) == []
    assert conn.execute("SELECT action FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()[0] == "PURGE"


def test_preparing_twice_changes_nothing(env):
    conn, _, _ = env
    survey(env, [frame("f-1", "A-01", image("V06")), frame("f-2", "A-02", image("E01"))])
    upload_id = conn.execute("SELECT upload_id FROM upload").fetchone()[0]
    frameprep.prepare(conn, upload_id)
    assert conn.execute("SELECT COUNT(*) FROM candidate").fetchone()[0] == 2


def test_every_candidate_is_audited(env):
    conn, _, _ = env
    survey(env, [frame("f-1", "A-01", image("V07")), frame("f-2", "A-02", blur(image("V08"), sigma=4))])
    actions = [r[0] for r in conn.execute("SELECT action FROM audit_log WHERE entity_type = 'candidate'")]
    assert actions.count("PREPARE") == 2
    assert audit.verify(conn) is None


def test_uncommitted_upload_is_not_prepared(env):
    conn, _, _ = env
    conn.execute("INSERT INTO upload VALUES ('u-1', 'm-9', 'SEC-A', 'GS-01', 'open', '2026-10-12', NULL)")
    with pytest.raises(ValueError):
        frameprep.prepare(conn, "u-1")
