"""Capture Simulator (SIM): plays the ground station's side of IF-03, with fault injection (A2 Section 8.5)."""
import hashlib


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def upload_mission(client, device_key, mission_id, section_id, device_id, frames, *,
                   drop_after=None, duplicate=False, corrupt=(), reverse=False, max_rounds=5):
    """Upload one mission's frames the way a ground station would, resending until the commit succeeds.

    frames: dicts with frame_id, stall_id, view_type, capture_ts, data (bytes).
    Faults: drop_after=k (link drops after k frames), duplicate (send every frame twice),
    corrupt (frame IDs whose first send has a flipped byte), reverse (out-of-order delivery).
    Returns (upload_id, log) where log lists (request, HTTP status) as evidence.
    """
    headers = {"X-Device-Key": device_key}
    log = []
    manifest = {
        "schema_version": "1.0", "mission_id": mission_id, "section_id": section_id, "device_id": device_id,
        "frame_count": len(frames),
        "frames": [{"frame_id": f["frame_id"], "stall_id": f["stall_id"], "view_type": f["view_type"],
                    "capture_ts": f["capture_ts"], "sha256": _sha(f["data"]), "bytes": len(f["data"])}
                   for f in frames],
    }
    r = client.post(f"/edge/missions/{mission_id}/uploads", json=manifest, headers=headers)
    log.append(("manifest", r.status_code))
    r.raise_for_status()
    upload_id = r.json()["upload_id"]

    data_by_id = {f["frame_id"]: f["data"] for f in frames}
    pending = [f["frame_id"] for f in frames]
    if reverse:
        pending.reverse()
    if drop_after is not None:
        pending = pending[:drop_after]
    corrupt = set(corrupt)

    for _ in range(max_rounds):
        for fid in pending:
            data = data_by_id[fid]
            body = data[:-1] + bytes([data[-1] ^ 0xFF]) if fid in corrupt else data
            corrupt.discard(fid)
            for _ in range(2 if duplicate else 1):
                r = client.put(f"/edge/uploads/{upload_id}/frames/{fid}", content=body,
                               headers={**headers, "X-Content-SHA256": _sha(data)})
                log.append((f"frame {fid}", r.status_code))
        r = client.post(f"/edge/uploads/{upload_id}/commit", headers=headers)
        log.append(("commit", r.status_code))
        if r.status_code == 200:
            return upload_id, log
        if r.status_code != 409:  # anything but INCOMPLETE is not ours to retry: show the server's answer
            raise RuntimeError(f"commit failed with {r.status_code}: {r.text}")
        pending = r.json()["missing"]  # 409 INCOMPLETE: resend only what is missing
    raise RuntimeError(f"upload {upload_id} did not commit after {max_rounds} rounds")
