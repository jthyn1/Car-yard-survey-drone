"""A3 Ingest Service (IF-03): accept each manifest frame exactly once, then commit the batch (PR-02)."""
import hashlib
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.errors import ApiError


def _now():
    return datetime.now(timezone.utc).isoformat()


def staging_dir():
    """D2: raw frames live here only until Frame Preparation redacts them."""
    return Path(os.environ.get("STAGING_DIR", "data/staging"))


def _upload_for_device(conn, upload_id, device_id):
    up = conn.execute("SELECT * FROM upload WHERE upload_id = ?", (upload_id,)).fetchone()
    if up is None:
        raise ApiError(404, "UNKNOWN_MISSION", "no such upload")
    if up["device_id"] != device_id:
        raise ApiError(403, "FORBIDDEN", "upload belongs to another device")
    return up


def create_upload(conn, device_id, manifest):
    """Re-posting the manifest for the same mission returns the same upload_id."""
    if manifest["device_id"] != device_id:
        raise ApiError(403, "FORBIDDEN", "manifest device_id does not match the device credential")
    if manifest["frame_count"] != len(manifest["frames"]):
        raise ApiError(422, "SCHEMA_INVALID", "frame_count does not match frames")
    if len({f["frame_id"] for f in manifest["frames"]}) != len(manifest["frames"]):
        raise ApiError(422, "SCHEMA_INVALID", "frame_id appears more than once in the manifest")
    existing = conn.execute("SELECT upload_id FROM upload WHERE mission_id = ?", (manifest["mission_id"],)).fetchone()
    if existing:
        return existing["upload_id"]
    upload_id = str(uuid.uuid4())
    with conn:
        conn.execute(
            "INSERT INTO upload (upload_id, mission_id, section_id, device_id, status, created_at)"
            " VALUES (?, ?, ?, ?, 'open', ?)",
            (upload_id, manifest["mission_id"], manifest["section_id"], device_id, _now()),
        )
        for f in manifest["frames"]:
            conn.execute(
                "INSERT INTO frame (upload_id, frame_id, stall_id, view_type, capture_ts, sha256, size)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (upload_id, f["frame_id"], f["stall_id"], f["view_type"], f["capture_ts"], f["sha256"], f["bytes"]),
            )
    return upload_id


def put_frame(conn, device_id, upload_id, frame_id, data, claimed_sha256):
    _upload_for_device(conn, upload_id, device_id)
    fr = conn.execute("SELECT * FROM frame WHERE upload_id = ? AND frame_id = ?", (upload_id, frame_id)).fetchone()
    if fr is None:
        raise ApiError(422, "SCHEMA_INVALID", "frame is not in the manifest")
    actual = hashlib.sha256(data).hexdigest()
    if actual != claimed_sha256 or actual != fr["sha256"]:
        raise ApiError(422, "HASH_MISMATCH", "frame bytes do not match their hash", retryable=True)
    if fr["stored"]:
        return "ALREADY_STORED"
    folder = staging_dir() / upload_id
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f".{frame_id}.part"
    tmp.write_bytes(data)
    os.replace(tmp, folder / frame_id)  # atomic: a crash never leaves a half-written frame
    with conn:
        conn.execute("UPDATE frame SET stored = 1, received_at = ? WHERE upload_id = ? AND frame_id = ?",
                     (_now(), upload_id, frame_id))
    return "STORED"


def commit(conn, device_id, upload_id):
    _upload_for_device(conn, upload_id, device_id)
    missing = [r["frame_id"] for r in conn.execute(
        "SELECT frame_id FROM frame WHERE upload_id = ? AND stored = 0 ORDER BY frame_id", (upload_id,))]
    if missing:
        raise ApiError(409, "INCOMPLETE", "frames missing", retryable=True, missing=missing)
    with conn:
        conn.execute("UPDATE upload SET status = 'committed', committed_at = ? WHERE upload_id = ? AND status = 'open'",
                     (_now(), upload_id))
    return "COMMITTED"

# verified 2026-12-2