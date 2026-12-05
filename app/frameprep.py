"""A4 Frame Preparation: quality gate (PR-04), redaction (CTL-01), raw-frame deletion (PR-03), candidate shells.

Raw frames never leave staging. A usable frame is redacted, re-encoded (which also drops EXIF/GPS metadata), written
to the redacted store (D3), and only then deleted from staging. An unusable frame is deleted without being kept.
A frame that cannot be redacted stays quarantined in staging until purge_staging() removes it (EX-06).
"""
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

from app import audit
from app.ingest import staging_dir
from app.status import CandidateStatus

PREP_VERSION = "prep-1.0"
ACTOR = f"service:frameprep/{PREP_VERSION}"

# PR-04 cut-offs, chosen by the author from tools/measure_quality.py (development log, 2026-12-04).
BLUR_MIN = 100.0     # Laplacian variance below this: too blurry
CLIPPED_MAX = 0.40   # share of near-black or near-white pixels above this: badly exposed

# Detector settings chosen by the author (development log, 2026-12-04). Known to miss faces in profile and most
# US plates; the misses are reported in E-04.
FACES = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
PLATES = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_russian_plate_number.xml")
FACE_MIN_NEIGHBORS = 5
PLATE_MIN_NEIGHBORS = 3

# When no frame of a stall is usable, the stall's reason is the first of these that occurred.
REASON_ORDER = ("REDACTION_FAILED", "BLUR", "EXPOSURE")


def redacted_dir():
    """D3: the only place images are kept after preparation."""
    return Path(os.environ.get("REDACTED_DIR", "data/redacted"))


def _scores(gray):
    blur = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    clipped = float(np.mean((gray <= 5) | (gray >= 250)))
    return blur, clipped


def quality(image_bytes):
    """Blur and exposure scores for one encoded image, or None if the bytes are not an image."""
    img = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return None
    blur, clipped = _scores(img)
    return {"blur": round(blur, 1), "clipped": round(clipped, 4), "mean": round(float(img.mean()), 1)}


def detect(gray):
    """Boxes (x, y, w, h) of faces and plates."""
    faces = FACES.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=FACE_MIN_NEIGHBORS, minSize=(12, 12))
    plates = PLATES.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=PLATE_MIN_NEIGHBORS, minSize=(20, 8))
    return [tuple(map(int, b)) for b in faces], [tuple(map(int, b)) for b in plates]


def obscure(img, boxes):
    """Irreversible: the pixels inside each box are replaced with black, not blurred."""
    for x, y, w, h in boxes:
        img[y:y + h, x:x + w] = 0
    return img


def _check_and_redact(raw_path):
    """Return one prepared_frame result for a raw frame. Writes the redacted image only if the frame is usable."""
    img = cv2.imread(str(raw_path), cv2.IMREAD_COLOR)
    if img is None:
        return {"result": "REDACTION_FAILED"}
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    blur, clipped = _scores(gray)
    scores = {"blur": round(blur, 1), "clipped": round(clipped, 4)}
    if blur < BLUR_MIN:
        return {"result": "BLUR", **scores}
    if clipped > CLIPPED_MAX:
        return {"result": "EXPOSURE", **scores}
    try:
        faces, plates = detect(gray)
        ok, encoded = cv2.imencode(".jpg", obscure(img, faces + plates))
        if not ok:
            return {"result": "REDACTION_FAILED", **scores}
        image_id = str(uuid.uuid4())
        folder = redacted_dir()
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / f".{image_id}.part"
        tmp.write_bytes(encoded.tobytes())
        os.replace(tmp, folder / f"{image_id}.jpg")
    except (cv2.error, OSError):
        return {"result": "REDACTION_FAILED", **scores}
    return {"result": "usable", "image_id": image_id, "faces": len(faces), "plates": len(plates), **scores}


def _prepare_frames(conn, upload_id):
    """Check every frame of the upload once. A row is written before the raw frame is deleted, so a re-run after a
    crash skips finished frames and only finishes the deletion."""
    for fr in conn.execute("SELECT frame_id FROM frame WHERE upload_id = ? ORDER BY frame_id", (upload_id,)).fetchall():
        raw_path = staging_dir() / upload_id / fr["frame_id"]
        done = conn.execute("SELECT result FROM prepared_frame WHERE upload_id = ? AND frame_id = ?",
                            (upload_id, fr["frame_id"])).fetchone()
        if done is None:
            res = _check_and_redact(raw_path)
            with conn:
                conn.execute(
                    "INSERT INTO prepared_frame (upload_id, frame_id, result, blur, clipped, faces, plates, image_id,"
                    " prep_version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (upload_id, fr["frame_id"], res["result"], res.get("blur"), res.get("clipped"), res.get("faces"),
                     res.get("plates"), res.get("image_id"), PREP_VERSION))
            result = res["result"]
        else:
            result = done["result"]
        if result != "REDACTION_FAILED":
            raw_path.unlink(missing_ok=True)  # PR-03


def _candidate_for_stall(rows):
    """rows: this stall's frames joined with their prepared_frame results."""
    usable = [r for r in rows if r["result"] == "usable"]
    if usable:
        best = {}
        for r in usable:  # sharpest frame per view
            if r["view_type"] not in best or r["blur"] > best[r["view_type"]]["blur"]:
                best[r["view_type"]] = r
        return {
            "status": CandidateStatus.PREPARED,
            "not_surveyed_reason": None,
            "frame_refs": [r["image_id"] for r in usable],
            "crop_refs": {view: r["image_id"] for view, r in sorted(best.items())},
            "capture_ts": min(r["capture_ts"] for r in best.values()),
        }
    reasons = {r["result"] for r in rows}
    return {
        "status": CandidateStatus.NOT_SURVEYED,
        "not_surveyed_reason": next(reason for reason in REASON_ORDER if reason in reasons),
        "frame_refs": [],
        "crop_refs": {},
        "capture_ts": min(r["capture_ts"] for r in rows),
    }


def prepare(conn, upload_id):
    """Turn a committed upload into one candidate per stall. Running it again changes nothing."""
    up = conn.execute("SELECT * FROM upload WHERE upload_id = ?", (upload_id,)).fetchone()
    if up is None or up["status"] != "committed":
        raise ValueError("PR-02: only a committed upload is prepared")
    if conn.execute("SELECT 1 FROM candidate WHERE upload_id = ?", (upload_id,)).fetchone():
        return
    _prepare_frames(conn, upload_id)
    rows = conn.execute(
        "SELECT f.stall_id, f.view_type, f.capture_ts, p.result, p.blur, p.image_id"
        " FROM frame f JOIN prepared_frame p USING (upload_id, frame_id)"
        " WHERE f.upload_id = ? ORDER BY f.stall_id, f.frame_id", (upload_id,)).fetchall()
    by_stall = {}
    for r in rows:
        by_stall.setdefault(r["stall_id"], []).append(r)
    with conn:
        for stall_id, stall_rows in by_stall.items():
            cand = {"candidate_id": str(uuid.uuid4()), "mission_id": up["mission_id"], "stall_id": stall_id,
                    "upload_id": upload_id, **_candidate_for_stall(stall_rows),
                    "prep_version": PREP_VERSION}
            conn.execute(
                "INSERT INTO candidate (candidate_id, mission_id, stall_id, upload_id, status, not_surveyed_reason,"
                " frame_refs, crop_refs, capture_ts, prep_version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (cand["candidate_id"], cand["mission_id"], stall_id, upload_id, cand["status"],
                 cand["not_surveyed_reason"], json.dumps(cand["frame_refs"]), json.dumps(cand["crop_refs"]),
                 cand["capture_ts"], PREP_VERSION))
            audit.append(conn, "candidate", cand["candidate_id"], "PREPARE", ACTOR, after=cand)


def purge_staging(conn, limit_hours=None, now=None):
    """PR-03: delete every raw frame older than the staging limit (A2 Section 7.11: 24 hours, provisional),
    whether or not it was processed. Returns the deleted paths."""
    limit_hours = float(os.environ.get("STAGING_LIMIT_HOURS", 24)) if limit_hours is None else limit_hours
    cutoff = (time.time() if now is None else now) - limit_hours * 3600
    deleted = []
    for path in sorted(staging_dir().glob("*/*")):
        if path.is_file() and path.stat().st_mtime <= cutoff:
            path.unlink()
            deleted.append(str(path))
    if deleted:
        with conn:
            audit.append(conn, "staging", "raw-frames", "PURGE", ACTOR,
                         after={"deleted": deleted, "at": datetime.now(timezone.utc).isoformat()})
    return deleted

# verified 2026-12-04