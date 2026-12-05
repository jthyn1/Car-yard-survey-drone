# Development Log

This log continues my Assignment 2 change log (CH-01 to CH-06) and records how I used GenAI while building the prototype. The Solution Design Report summarizes it and links here.

## 1. Design changes since Assignment 2

| Change | What changed | Rationale | Effect | Status |
| --- | --- | --- | --- | --- |
| **CH-07** | Prototype built in iterations: a core slice first (simulator → ingest → frame prep → recognition → checker → reconciliation → review → publication → customer view), then optional build-outs: safety interlock and mission states; batch confirm, training pairs, export, staff console; Ollama evaluation; scheduling and escalation. | The Final Project advises a small capability with clear evidence over an unfinished platform; I have a few days left. | A2 Phase 7 (scheduling, interlock) is no longer on the critical path. Validation gates E-01, E-03, E-04, E-06, E-07 come first. | Decided 2026-12-02 |
| **CH-08** | Stack simplified: SQLite instead of PostgreSQL, one Docker Compose service, pipeline runs synchronously after upload commit (no job table, DD-01 deferred), simple role tokens instead of sessions. | One-command setup for anyone cloning the repo; single-yard volume does not need a database server or a job queue. | Database CHECK constraints, NOT NULL provenance, and triggers still enforce CTL-07, CTL-08, CTL-09. Restart recovery (part of E-13) is not covered. | Decided 2026-12-02 |
| **CH-09** | Recognition uses a local vision LLM (`qwen3.5:4b` on Ollama, my home server) behind IF-04, instead of a trained PyTorch classifier. A cloud vision adapter (Claude) was considered and rejected. The adapter is chosen by configuration so others can supply their own model endpoint or API key. | I am not paying for API tokens, and I already run a local model; IF-04 makes the model replaceable (AP-7). | An LLM's confidence values are self-reported, not calibrated probabilities. E-05 must state this. | Decided 2026-12-02 |
| **CH-10** | Tests replay recorded responses from the real model instead of a hand-scripted fake model. Only contract-breach cases are hand-written. | Tests must be deterministic and runnable without the developer's GPU, but should exercise real AI output. | Recordings are stored per model version; a new model version means re-recording. | Decided 2026-12-02 |
| **CH-11** | Data-model simplifications: frames are mapped to stalls by the `stall_id` in the manifest rather than by pose geometry (PR-05); inventory history is kept in the audit log, with no separate INVENTORY_VERSION table; the public projection (DD-11) is a SQL view whose column list is the whitelist; until the Mission Coordinator exists (iteration 2), an upload creates its mission implicitly, so the PR-01 mission-state check is not enforced. | Fewer moving parts with the same guarantees for the prototype. | Stall-map mismatch (EX-08) is not exercised. History reconstruction (E-07) reads the audit log. A registered device can upload for any mission ID. | Implemented (publication and ingest steps) |

## 2. GenAI assistance record

Tool: Claude Code (Claude Opus 5.5), used as a pair programmer in a step-by-step mode where I approved every file change and command.

| Date | Step | What the AI produced | My decision (accepted / revised / rejected) | How it was verified |
| --- | --- | --- | --- | --- |
| 2026-12-02 | Scoping | Read A2 and proposed a five-iteration split | Accepted | Checked against A2 Section 8.3 validation gates |
| 2026-12-02 | Recognition choice | Proposed a Claude vision adapter for the demo | Rejected (token cost); I chose my local Ollama model and had the AI confirm it supports images | `ollama` capability check on the server |
| 2026-12-02 | Test strategy | Proposed a scripted fake model | Revised: I asked whether the fake could be dropped; the AI proposed record/replay instead; adopted | Design discussion; to be proven by the pipeline tests |
| 2026-12-02 | Scaffold | Dockerfile, compose file, FastAPI skeleton | Accepted | `docker compose up --build`, `GET /health` |
| 2026-12-02 | Status models + audit log | `app/status.py`, `app/audit.py`, 11 tests | Accepted after my line-by-line review (A2 Section 8.7). I identified that deleting the *last* audit entry is not detected (recorded as a limitation) | 11 tests pass in Docker |
| 2026-12-02 | Publication (A9) | `app/publication.py`, inventory table, public view, E-01 tests | Accepted after my line-by-line review (A2 Section 8.7 requires it for the publication gate) | 20 tests pass in Docker |
| 2026-12-02 | Ingest (A3) + Capture Simulator | `app/ingest.py`, Edge API routes in `app/main.py`, `simulator/sim.py`, 11 E-03 tests | Accepted after my line-by-line review (device-key check counts as an access rule under A2 Section 8.7). The AI's first run failed (8 tests) because it forgot the `upload` and `frame` tables; fixed and re-run | 31 tests pass in Docker |
| 2026-12-02 | Test images | Searched Wikimedia Commons by API, kept only CC0 / CC BY / CC BY-SA / public-domain files, downloaded 19 images, wrote `dataset/data-register.md` from the Commons license metadata | Accepted after my review (2026-12-04) | AI checked a contact sheet against the file titles; I reviewed the images and register |
| 2026-12-04 | Ground truth + frame quality | `dataset/ground_truth.csv` with make, model, year copied from the Commons titles (color and condition left for me); `quality()` in `app/frameprep.py`, blur/exposure fault injection in `simulator/degrade.py`, `tools/measure_quality.py` | Accepted. I labeled J02 and J03 `UNKNOWN` (ambiguous case S-02). The AI measured blur and exposure on all 19 images and on blurred and brightened copies; **I chose the cut-offs**: blur score below 100 and clipped-pixel share above 0.40 make a frame unusable (PR-04) | Originals score 537 or more for blur and at most 0.169 clipped; σ=2 blur scores 4–20 |
| 2026-12-04 | Frame Preparation (A4) | `app/frameprep.py` (quality gate, Haar face and plate detection, black-box redaction, raw deletion, quarantine and purge, candidate shells), `candidate` and `prepared_frame` tables, `app/pipeline.py`, commit route runs the pipeline, 11 E-04 tests, `tools/redaction_report.py` | Detector comparison by the AI (Haar at several settings, YuNet DNN); **I chose Haar defaults** (fewest false positives, no extra model file) and kept the Russian-plate cascade. The AI first told me the plate cascade found P02's plate; the redaction report showed it was a false positive on the roof rack, and the AI corrected it. Accepted after my line-by-line review (redaction and deletion, A2 Section 8.7) | 42 tests pass in Docker; I inspected the redacted copies |

## 3. Known limitations (running list)

- The audit hash chain detects edited or deleted entries, but not removal of the newest entries (truncation). Fixing this needs an anchor stored outside the database.
- Only one test image (P01) contains faces, and they are small, so the face-redaction evidence is thin.
- **Redaction recall is poor.** The Haar face detector misses both faces in P01 (one in profile, one behind a windshield), and the plate cascade (trained on Russian plates) misses the US plates in the dataset, including the clearly visible one in P02. Its detections in J03 and P02 are false positives. A production build needs a trained face and plate detector; the prototype demonstrates the mechanism (detect, black out, re-encode, delete raw), not adequate detection. Mitigation in the design: customers never see images (IF-07 returns fields only); only reviewers see redacted frames.
- No stall map (CH-11): a stall with no frames in an upload is not detected, so `NOT_SURVEYED(NO_COVERAGE)` is never produced.
- A candidate uses whole redacted frames as its "crops"; there is no cropping to the stall footprint.
- Raw frames in staging are not encrypted at rest (CTL-04 is a deployment setting, not implemented in the prototype).
- LLM confidence scores are not calibrated probabilities (CH-09).
- Public dataset images are ground-level photos of intact cars, not low-altitude photos of salvage vehicles, so prototype accuracy does not predict field accuracy (A2 RK-02, RK-10).
