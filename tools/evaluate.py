"""E-05 recognition evaluation: replay the recorded model answers through the real pipeline and score them against the
author's ground truth (dataset/ground_truth.csv). Writes a markdown report.

  python -m tools.evaluate [output.md]     (default: docs/evidence/e05-recognition.md)

Scoring rules (stated in the report too):
  make, color, condition: exact match (make ignores case); model: the lenient match used by reconciliation (D24);
  year: reported as "overlaps" and as "contains" (the AI range includes the whole true range).
  A field whose ground truth is UNKNOWN is not scored for accuracy; it is used to check abstention instead.
  A failed recognition counts as no answer.
"""
import json
import os
import sys
import tempfile
from collections import defaultdict
from datetime import date

from fastapi.testclient import TestClient

tmp = tempfile.mkdtemp()
os.environ.update(STAGING_DIR=f"{tmp}/staging", REDACTED_DIR=f"{tmp}/redacted", DEVICE_KEYS="SIM:sim-key",
                  MODEL_MODE="replay", RECOGNITION_BACKOFF_S="0")

from app import recognition  # noqa: E402  (after the environment is set)
from app.db import connect  # noqa: E402
from app.main import app, get_conn  # noqa: E402
from app.reconciliation import same_model  # noqa: E402
from simulator import dataset  # noqa: E402
from simulator.sim import upload_mission  # noqa: E402

FIELDS = ("occupancy", "make", "model", "year_range", "color", "condition")


def run():
    conn = connect(":memory:")
    app.dependency_overrides[get_conn] = lambda: conn
    ids = dataset.image_ids()
    frames = [dataset.frame(i, i, f"f-{n:02d}", f"2026-12-04T12:00:{n:02d}Z") for n, i in enumerate(ids, 1)]
    upload_mission(TestClient(app), "sim-key", "e05-run", "SEC-E", "SIM", frames)
    rows = {r["stall_id"]: r for r in conn.execute("SELECT * FROM candidate")}
    model_version = next(r["model_version"] for r in rows.values() if r["model_version"])
    return rows, model_version


def truth_value(t, field):
    if field == "occupancy":
        return t["occupancy"]
    if field == "year_range":
        return "UNKNOWN" if t["year_from"] in ("", "UNKNOWN") else (int(t["year_from"]), int(t["year_to"]))
    return t[field] or "UNKNOWN"


def judge(field, ai, truth):
    """True / False for a scored answer."""
    if field == "make":
        return ai.lower() == truth.lower()
    if field == "model":
        return same_model(ai, truth)
    if field == "year_range":
        return ai["from"] <= truth[1] and truth[0] <= ai["to"]  # overlaps
    return ai == truth


def main(out_path):
    rows, model_version = run()
    truth = dataset.ground_truth()
    stats = defaultdict(lambda: {"scored": 0, "answered": 0, "correct": 0, "contains": 0, "abstained": 0,
                                 "should_abstain": 0, "did_abstain": 0, "missed": 0, "conf_right": [], "conf_wrong": []})
    per_image = []
    for image_id in sorted(rows):
        c, t = rows[image_id], truth[image_id]
        ai = json.loads(c["ai_fields"]) if c["ai_fields"] else None
        line = {"image": image_id, "status": "error" if ai is None else "ok", "fields": {}}
        for field in FIELDS:
            tv = truth_value(t, field)
            if field != "occupancy" and t["occupancy"] != "OCCUPIED":
                continue  # empty stalls have no vehicle fields
            fv = (ai or {}).get(field)
            av = fv["value"] if fv else None
            if ai is not None and field != "occupancy" and ai["occupancy"]["value"] != "OCCUPIED":
                av, fv = "MISSED", None  # the model said the stall was not occupied
            s = stats[field]
            if tv == "UNKNOWN":
                s["should_abstain"] += 1
                s["did_abstain"] += av == "UNKNOWN"
                line["fields"][field] = ("?", av if av is not None else "no answer")
                continue
            s["scored"] += 1
            if av is None:
                line["fields"][field] = ("no answer", None)
                continue
            if av == "MISSED":
                s["missed"] += 1
                line["fields"][field] = ("missed: not occupied", None)
                continue
            if av in ("UNKNOWN", "NOT_DETERMINABLE"):
                s["abstained"] += 1
                line["fields"][field] = ("abstained", av)
                continue
            s["answered"] += 1
            ok = judge(field, av, tv)
            s["correct"] += ok
            if field == "year_range":
                s["contains"] += av["from"] <= tv[0] and tv[1] <= av["to"]
            (s["conf_right"] if ok else s["conf_wrong"]).append(fv["confidence"])
            line["fields"][field] = ("right" if ok else "wrong", av)
        per_image.append(line)

    errors = [r for r in rows.values() if r["status"] == "recognition-error" or r["recognition_error"]]
    folder = recognition.recordings_dir(model_version)  # live timings were saved with each recording
    times = sorted(json.loads(p.read_text())["inference_ms"] for p in folder.glob("*.json")) or [0]
    write_report(out_path, model_version, stats, per_image, len(rows), errors, times)


def pct(a, b):
    return f"{a}/{b} ({100 * a / b:.0f}%)" if b else "—"


def mean(xs):
    xs = [x for x in xs if x is not None]
    return f"{sum(xs) / len(xs):.2f}" if xs else "—"


def fmt(v):
    if isinstance(v, dict):
        return f"{v['from']}–{v['to']}"
    return "—" if v is None else str(v)


def write_report(path, model_version, stats, per_image, n, errors, times):
    L = [f"# E-05 Recognition evaluation", "",
         f"Generated by `python -m tools.evaluate` on {date.today().isoformat()} from the recorded responses in "
         f"`fixtures/recordings/`. Model version: `{model_version}` (prompt `{recognition.PROMPT_VERSION}`, "
         f"thinking on, JSON Schema output). Abstention level: "
         f"{recognition.ABSTAIN_LEVEL if recognition.ABSTAIN_LEVEL is not None else 'none (author decision)'}.", "",
         f"**Dataset:** {n} images from `dataset/` (data register), labeled by the author. This is not a held-out "
         "split, the images are ground-level photos of mostly intact cars, and n is very small: the numbers describe "
         "this prototype run only and do not predict field accuracy (A2 RK-02, RK-10).", "",
         "**Scoring:** make, color, condition exact (make ignores case); model uses the lenient match from "
         "reconciliation (\"Explorer\" = \"Explorer Sport\"); year counts as correct when the ranges overlap, and "
         "\"contains\" shows how often the AI range includes the whole true range. Fields labeled `UNKNOWN` are not "
         "scored; they show whether the model abstained when it should have.", "",
         "## Per-field results", "",
         "| Field | Scored | Correct of answered | Correct of scored | Abstained | Missed (said not occupied) | No answer (error) | Mean confidence when right | Mean confidence when wrong |",
         "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for f in FIELDS:
        s = stats[f]
        no_answer = s["scored"] - s["answered"] - s["abstained"] - s["missed"]
        L.append(f"| {f} | {s['scored']} | {pct(s['correct'], s['answered'])} | {pct(s['correct'], s['scored'])} | "
                 f"{s['abstained']} | {s['missed']} | {no_answer} | {mean(s['conf_right'])} | {mean(s['conf_wrong'])} |")
    y = stats["year_range"]
    L += ["", f"Year range contains the whole true range: {pct(y['contains'], y['answered'])} of answered.", "",
          "## Abstention on fields the author could not label", "",
          "| Field | Truth UNKNOWN | Model said UNKNOWN |", "| --- | --- | --- |"]
    for f in FIELDS:
        s = stats[f]
        if s["should_abstain"]:
            L.append(f"| {f} | {s['should_abstain']} | {s['did_abstain']} |")
    L += ["", "## Errors and timing", "",
          f"Recognition errors: {len(errors)} of {n} ("
          + (", ".join(sorted(f"{r['stall_id']}: {r['recognition_error'].split(':', 1)[1].strip()}" for r in errors))
             or "none") + ").",
          f"Inference time per stall: median {times[len(times) // 2] / 1000:.0f} s, max {times[-1] / 1000:.0f} s "
          f"(live run on the author's home server, recorded).", "",
          "## Per image", "", "| Image | " + " | ".join(FIELDS) + " |", "| --- |" + " --- |" * len(FIELDS)]
    for line in per_image:
        cells = []
        for f in FIELDS:
            if f not in line["fields"]:
                cells.append("")
                continue
            verdict, v = line["fields"][f]
            cells.append(f"{fmt(v)} ({verdict})" if verdict not in ("no answer",) else "no answer")
        L.append(f"| {line['image']} | " + " | ".join(cells) + " |")
    L += ["", "`?` = ground truth UNKNOWN (not scored)."]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "docs/evidence/e05-recognition.md")
