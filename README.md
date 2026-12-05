# Car Yard Survey Drone — prototype

A software-only prototype of a drone survey system that keeps a self-service salvage yard's vehicle list current.
A simulated drone photographs each stall; the cloud side redacts the photos, has a vision model propose what is in
each stall, compares that with the published list, and puts every change in front of a person. **Nothing reaches the
customer view until a reviewer approves it.**

CEN 4010 Final Project, continuing Assignments 1 and 2. Author: Jeremy Thyn.
Repository: <https://github.com/jthyn1/Car-yard-survey-drone>

## Why

At the partner yard, the record of which vehicles are on the lot is written once at intake and never updated as
customers pull parts or cars are crushed. Customers drive out for a car that is gone. The owner's goal is customer
self-service: let people see what is in the yard, and how recently it was checked, before they travel.

## How it works

```mermaid
%%{init: {"themeVariables": {"fontSize": "18px"}, "flowchart": {"nodeSpacing": 45, "rankSpacing": 55}}}%%
flowchart TB
    subgraph EDGE["Edge tier (simulated)"]
        SIM["Capture Simulator<br/>stands in for drone and dock"]
    end
    subgraph APP["Cloud server: application layer"]
        IN["A3 Ingest<br/>exactly-once upload"]
        FP["A4 Frame Prep<br/>quality gate, black out faces and plates,<br/>delete raw frames"]
        RS["A5 Recognition<br/>IF-04 contract"]
        CK["A6 Checker<br/>flags, catalog, blind sample, priority"]
        RE["A7 Reconciliation<br/>NEW / UNCHANGED / CHANGED / REMOVED / CONFLICT"]
        RW["A8 Review<br/>version check, reasons, blind items"]
        PB["A9 Publication<br/>only writer of the inventory"]
    end
    subgraph DATA["Data layer"]
        DB[("SQLite<br/>inventory, candidates, proposals,<br/>A11 hash-chained audit log")]
    end
    subgraph PRES["Presentation layer"]
        P3["P3 Review console"]
        P1["P1 Customer portal<br/>and vehicle pages"]
    end
    M[("Vision model<br/>Ollama qwen3.5,<br/>or recorded replay")]
    RV(("Reviewer"))
    CU(("Customer"))

    SIM -->|"IF-03 manifest, frames, commit"| IN
    IN --> FP --> RS --> CK --> RE
    RS <-->|"JSON Schema request"| M
    RE -->|"proposal"| RW
    RE -->|"hide at once if REMOVED or CHANGED"| PB
    RV --> P3 -->|"approve / correct / reject"| RW
    RW --> PB
    PB --> DB
    DB -->|"reviewed vehicles and their photos only"| P1
    CU --> P1
```

One survey goes through these steps:

1. **Upload (A3).** The simulator sends a manifest and the photos, including link drops, duplicates, and corrupted
   bytes. Each photo is stored exactly once and the batch is committed only when complete.
2. **Prepare (A4).** Blurry or washed-out photos are rejected. Detected faces and plates are blacked out, the photo
   is re-encoded (which also drops GPS metadata), and the raw photo is deleted. A stall with no usable photo becomes
   NOT_SURVEYED.
3. **Recognize (A5).** The model gets the redacted photos and must answer in the IF-04 shape: occupancy, make, model,
   year range, color, condition, each with a confidence. A malformed or cut-off answer becomes `recognition-error`;
   nothing partial is written.
4. **Check (A6).** Deterministic rules add flags: unknown fields, a make/model the catalog does not know, impossible
   years, antiques (before 1980), a 15% blind sample.
5. **Reconcile (A7).** The stall is compared with what is published. If the car looks gone or replaced, the published
   car is **hidden** from customers at once (reversible). This is the only automatic change in the system.
6. **Review (A8).** A reviewer works the queue by priority, sees the photo and the AI values (except on blind
   items), and approves, corrects, or rejects. Version checks stop two reviewers overwriting each other.
7. **Publish (A9).** The customer portal shows make, model, years, color, condition, location, and the date of the
   photo the reviewer looked at. Each vehicle has a read-only page with the redacted photo the reviewer approved
   (CH-16). Confidences, flags, and reviewer comments never reach customers.

Design details are in Assignment 2 (Sections 7 and 8); changes made while building are CH-07 to CH-16 in
[docs/development-log.md](docs/development-log.md). How the prototype was built, stage by stage, with every design
decision and who made it, is in [HANDOFF_LOG.md](HANDOFF_LOG.md).

## What is built and what is not

| Part of the design | In this prototype |
| --- | --- |
| Drone, dock, safety interlock, mission scheduling (E1–E3, A1, A2) | **Simulated.** The Capture Simulator plays the ground station's side of the upload contract with fault injection. No interlock or mission state machine. |
| Ingest, frame prep, recognition, checker, reconciliation, review, publication, audit (A3–A9, A11) | **Built** and tested |
| Customer portal (P1) with a read-only vehicle page and photo, review console (P3) | **Built** as server-rendered pages |
| Staff inventory console for manual database review (P2), operations dashboard (P4), notifications (A10), export and training pairs (A12) | Not built |
| Publication mode | REVIEW_ALL only. Switching to THRESHOLD is refused by design (no accuracy floor or accepted model). |

## Run it

**Prerequisites:** Docker with Compose. Nothing else: the model's answers are replayed from recordings, so no GPU or
model server is needed.

```bash
git clone https://github.com/jthyn1/Car-yard-survey-drone.git
cd Car-yard-survey-drone
docker compose up -d --build
```

Open <http://localhost:8000/> (customer portal, empty at first) and <http://localhost:8000/console> (review console,
sign in with `demo-reviewer`).

### Demo: two surveys of one yard section

The scenario in [scenarios/two_surveys.json](scenarios/two_surveys.json) surveys section A twice, two weeks apart.

```bash
docker compose exec app python -m simulator.demo survey 1   # upload survey 1 (link drop + corrupted frame + a blurry stall)
```

Review the 8 items in the console yourself, or apply the scripted decisions with
`docker compose exec app python -m simulator.demo review 1`. Then:

```bash
docker compose exec app python -m simulator.demo survey 2   # a car removed, a car replaced, a misread car, a blind item
docker compose exec app python -m simulator.demo status     # queue and public listing
```

What to look for after survey 2:

| Stall | What happened in the yard | What the system does |
| --- | --- | --- |
| A-02 | F-150 crushed (stall empty) | REMOVED: hidden from customers at once, reviewer confirms |
| A-03 | Jeep replaced by a Taurus | CHANGED: Jeep hidden; approving publishes the Taurus and marks the Jeep removed |
| A-06 | Same Oldsmobile, model misreads it | CHANGED and hidden; reviewer reverts the hide (a reason is required) |
| A-07 | Same Impala | UNCHANGED with COLOR_DIFF (the model keeps saying gray) |
| A-04 | Photo over-exposed | NOT_SURVEYED: listing stays, last-verified date does not move |
| A-08 | Recognition ran out of tokens | Priority 1, reviewer labels it by hand |
| A-11 | New car, blind sample | AI values hidden; Approve is refused, the reviewer enters the values |

Start over with `docker compose down -v && docker compose up -d`.

### Configuration

Set in [compose.yaml](compose.yaml). The tokens there are **demo-only**; change them before running anywhere else.

| Variable | Meaning |
| --- | --- |
| `DEVICE_KEYS` | `device:key` pairs for ground stations (Edge API) |
| `ROLE_TOKENS` | `role:user:token` entries; roles are `reviewer` and `administrator` |
| `MODEL_MODE` | `replay` (default, recorded answers), `live` (call the model), `record` (call it and save answers) |
| `MODEL_BASE_URL`, `MODEL_NAME`, `MODEL_API_KEY` | Any OpenAI-compatible endpoint with JSON Schema output |

### Use a live model

The recordings come from `qwen3.5:4b` on Ollama with a 16k context (its reasoning overflows the default 4k):

```bash
curl http://localhost:11434/api/create -d '{"model":"qwen3.5-4b-16k","from":"qwen3.5:4b","parameters":{"num_ctx":16384}}'
MODEL_MODE=live docker compose up -d
```

The container reaches the host as `host.docker.internal`, so Ollama must listen on the Docker bridge, not only on
127.0.0.1. If Ollama runs on another machine behind an SSH tunnel, bind the tunnel to the bridge address:
`ssh -fN -L 172.17.0.1:11434:localhost:11434 <server>`.

To use another model, set `MODEL_NAME` (and `MODEL_BASE_URL`, `MODEL_API_KEY`). Replay only works for the model
that was recorded. To re-record (about 18 minutes for 19 images with reasoning on, on the author's server):

```bash
docker compose run --rm -e MODEL_MODE=record -v "$PWD/fixtures:/srv/fixtures" app python -m tools.record
```

## Test it

```bash
docker compose run --rm app python -m pytest -q        # 178 tests, about 15 seconds
```

The evidence tools run the same way, e.g. `docker compose run --rm app python -m tools.evaluate` (E-05 report) or
`docker compose run --rm -v "$PWD/data:/srv/data" app python -m tools.redaction_report` (redacted copies of every
image in `data/redaction_report/`).

| Evidence (A2 Section 8.4) | What it shows | Where |
| --- | --- | --- |
| E-01 Publication gate | Nothing is public without review; THRESHOLD mode is refused; roles enforced | `tests/test_publication.py`, `tests/test_review.py`, `tests/test_checker.py` |
| E-03 Exactly-once ingest | Link drops, duplicates, corrupted and out-of-order frames | `tests/test_ingest.py` |
| E-04 Privacy | Quality gate, black-box redaction, raw deletion, quarantine and purge | `tests/test_frameprep.py`, `tools/redaction_report.py` |
| E-05 Recognition | Per-field accuracy, abstention, confidence vs. correctness | [docs/evidence/e05-recognition.md](docs/evidence/e05-recognition.md), `tools/evaluate.py` |
| E-06 Reconciliation | Every row of the decision table, the hide, its rollback | `tests/test_reconciliation.py`, `tests/test_scenario.py` |
| E-07 Traceability | A stall's history rebuilt from the audit log; tampering detected | `tests/test_scenario.py`, `tests/test_foundations.py` |
| EX-07 / S-09 Model failures | Contract breaches, cut-off answers, outages and retries | `tests/test_recognition.py` |

## Data

19 photos from Wikimedia Commons under CC0, CC BY, CC BY-SA, or public domain, listed with author and license in
[dataset/data-register.md](dataset/data-register.md). Labels in `dataset/ground_truth.csv` are mine; they are read
only by the simulator and the evaluation tool, never by the app. No yard data or personal photos are used. To add
images, register them first (source, license, permitted use) and label them by the guide in the register.

## Known limitations

The full list is in the [development log](docs/development-log.md#3-known-limitations-running-list). The ones that
matter most:

- **Redaction recall is poor, and customers see the photos.** OpenCV's Haar detectors miss both faces in the one test
  photo with people and the US plates (the Civic's front plate is visible on its public page). Photos are public by the
  author's decision (CH-16): the drone flies only after staff clear the yard, and the operating contract states that
  redaction is best-effort. A stronger detector is needed before real use.
- **The model's confidence is not useful.** It reported 0.95–1.00 for wrong answers as well as right ones and never
  answered UNKNOWN, so there is no abstention level; every value goes to a reviewer.
- **Small, unrepresentative data.** 19 ground-level photos of mostly intact cars, not drone photos of salvage
  vehicles. E-05 numbers do not predict field accuracy. The planned next step is a custom model trained on photos of
  scrapped cars like the ones the drone would capture (see the reflection in the development log).
- **Two of 19 stalls time out** (the 4B model reasons in circles). They go to manual review. A larger model or a
  hosted one is the fix.
- No real flight, interlock, scheduling, notifications, export, staff console, TLS, or user sessions.
