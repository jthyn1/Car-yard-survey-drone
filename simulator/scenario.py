"""Run a scenario file (A2 Section 8.5) against the system, in-process (tests) or over HTTP (demo).

`client` is anything with .get/.post/.put like httpx.Client or FastAPI's TestClient.
"""
import json
import uuid
from datetime import datetime, timedelta

from simulator import dataset
from simulator.degrade import blur, overexpose
from simulator.sim import upload_mission

IMAGE_FAULTS = {"blur": lambda data: blur(data, sigma=4), "overexpose": lambda data: overexpose(data, gain=3.0)}


def load(path):
    with open(path) as f:
        return json.load(f)


def run_survey(client, scenario, n, device_key):
    """Upload survey n (1-based) with its faults. Returns the ingest log as evidence."""
    s = scenario["surveys"][n - 1]
    frames = []
    for i, (stall, image_id) in enumerate(sorted(s["stalls"].items())):
        ts = (datetime.fromisoformat(f"{s['date']}T11:00:00") + timedelta(minutes=i)).strftime("%Y-%m-%dT%H:%M:%SZ")
        f = dataset.frame(image_id, stall, f"{s['mission_id']}-{stall}", ts)
        if stall in s.get("image_faults", {}):
            f["data"] = IMAGE_FAULTS[s["image_faults"][stall]](f["data"])
        frames.append(f)
    _, log = upload_mission(client, device_key, s["mission_id"], scenario["section_id"], scenario["device_id"],
                            frames, **s.get("transport_faults", {}))
    return log


def apply_reviews(client, scenario, n, reviewer_token):
    """Apply survey n's scripted review decisions through the public review API. Returns (stall, action, status)."""
    headers = {"X-Role-Token": reviewer_token}
    day = scenario["surveys"][n - 1]["date"]  # only this survey's proposals, even if an older one is still open
    queue = {i["stall_id"]: i for i in client.get("/review/queue", headers=headers).json()["items"]
             if i["capture_ts"].startswith(day)}
    results = []
    for stall, decision in scenario["surveys"][n - 1]["review"].items():
        item = queue.get(stall)
        if item is None:
            results.append((stall, decision["action"], "not in queue"))
            continue
        body = {"schema_version": "1.0", "action_id": str(uuid.uuid4()), "expected_version": item["version"],
                "action": decision["action"], "reason_code": decision.get("reason_code"),
                "comment": decision.get("comment"),
                "changes": [{"field": k, "new_value": v} for k, v in decision.get("changes", {}).items()]}
        r = client.post(f"/review/proposals/{item['proposal_id']}/actions", json=body, headers=headers)
        results.append((stall, decision["action"], r.status_code))
    return results
