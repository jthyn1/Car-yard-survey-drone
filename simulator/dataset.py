"""Simulator-side access to the registered dataset. Ground truth stays here and is never sent to the cloud (A2 8.5)."""
import csv
from pathlib import Path

IMAGES = Path("dataset/images")
VIEW = {"J01": "engine_bay"}  # J01 shows an open hood (FR-08); every other image is an overhead view


def image_ids():
    return sorted(p.stem for p in IMAGES.glob("*.jpg"))


def frame(image_id, stall_id, frame_id, capture_ts, data=None):
    return {"frame_id": frame_id, "stall_id": stall_id, "view_type": VIEW.get(image_id, "overhead"),
            "capture_ts": capture_ts, "data": data if data is not None else (IMAGES / f"{image_id}.jpg").read_bytes()}


def ground_truth():
    with open("dataset/ground_truth.csv", newline="") as f:
        return {row["image_id"]: row for row in csv.DictReader(f)}
