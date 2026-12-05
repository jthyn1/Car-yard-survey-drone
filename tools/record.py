"""Run every dataset image through the real pipeline once and print what the model said next to the ground truth.

  MODEL_MODE=record python -m tools.record   call the live model and save responses to fixtures/recordings/
  MODEL_MODE=replay python -m tools.record   same table from the saved recordings, no network
The table is the raw material for E-05 and for choosing the abstention level.
"""
import json
import os
import tempfile

from fastapi.testclient import TestClient

tmp = tempfile.mkdtemp()
os.environ.update(STAGING_DIR=f"{tmp}/staging", REDACTED_DIR=f"{tmp}/redacted", DEVICE_KEYS="SIM:sim-key")

from app.db import connect  # noqa: E402  (after the environment is set)
from app.main import app, get_conn  # noqa: E402
from simulator import dataset  # noqa: E402
from simulator.sim import upload_mission  # noqa: E402

conn = connect(":memory:")
app.dependency_overrides[get_conn] = lambda: conn
ids = dataset.image_ids()
frames = [dataset.frame(i, f"R-{n:02d}", f"f-{n:02d}", f"2026-12-04T12:00:{n:02d}Z") for n, i in enumerate(ids, 1)]
upload_mission(TestClient(app), "sim-key", "recording-run", "SEC-R", "SIM", frames)

truth = dataset.ground_truth()
results = []
for n, image_id in enumerate(ids, 1):
    c = conn.execute("SELECT * FROM candidate WHERE stall_id = ?", (f"R-{n:02d}",)).fetchone()
    results.append({"image_id": image_id, "status": c["status"], "inference_ms": c["inference_ms"],
                    "error": c["recognition_error"], "ai": json.loads(c["ai_fields"] or "null"),
                    "truth": truth.get(image_id)})
print(json.dumps(results, indent=1))
