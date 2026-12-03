# Session Handoff

Read this first when picking the project back up. Last updated 2026-12-02 (end of session 1).

## 1. What this project is

CEN 4010 Final Project: a software-only prototype of the Car Yard Survey Drone designed in Assignments 1 and 2.
A Capture Simulator stands in for the drone, uploads frames through the Edge API, and the cloud pipeline turns them into
candidate vehicle records that a human reviewer must approve before anything appears in the customer view.

| Source document (parent folder `../`) | Use it for |
| --- | --- |
| `CEN4010 - Final Project.md` | Deliverables: report PDF, GitHub repo, running prototype |
| `CEN4010 - Grading Criteria.md` | Problem reality 20, originality 20, documentation 30, technical 30 |
| `Assignment 2 - Car Yard Survey Drone.md` | The design baseline. Section 7 = components and contracts, Section 8 = build order, evidence E-01 to E-15, scenarios S-01 to S-10, AI-use rules (8.7) |

## 2. Rules for every session

**Working mode**
- Work in `/dev` mode: one small step at a time, each step approved by the user. After each step, give a checkpoint with
  what changed, one concept, questions, options for next, and a parked list. Don't chain steps after one approval.
- **Commit after every major completed step.** Draft the commit message and put it under the checkpoint's Questions; commit
  only after the user confirms it. Commit identity is the repo's configured one (fau.edu email); never override it.
- **Ask a lot of questions**, especially ones that check alignment with the Final Project requirements, the grading
  criteria, and what the final report will need.

**Required by the assignment and A2 Section 8.7**
- Code for the publication gate, the audit chain, redaction, access rules, the safety interlock, and anything that deletes
  data needs the **user's line-by-line review** before it is committed. The user marks reviewed files with a
  `# verified <date>` comment. Record the review in the development log.
- AI must **not** set thresholds (blur, exposure, abstention, accuracy floor, publication mode) or label the held-out test
  set. Measure, show the numbers, and let the user decide or label.
- Keep `docs/development-log.md` current at every commit: design changes (CH-07 onward), the GenAI assistance table, and
  known limitations. It is written in the **first person** (the user's voice); the user edits it before submission.

**Other**
- Nothing has been pushed yet. To push: `git -c credential.helper= -c 'credential.helper=!gh auth git-credential' push`.
  The PAT already has access to `jthyn1/Car-yard-survey-drone`.
- Docker: until the user logs out and back in, run Docker commands through `sg docker -c '...'`.
- Wikimedia Commons rate-limits quickly (HTTP 429): batch metadata requests and pause between downloads.

## 3. Decisions already made

| Topic | Decision |
| --- | --- |
| Scope | Core slice first, then optional build-outs (CH-07). See Section 5 |
| Stack | Python 3.12, FastAPI, SQLite, one Docker Compose service, pytest inside the container (CH-08) |
| Recognition | The user's local Ollama model `qwen3.5:4b` (vision confirmed) behind IF-04. Reach it with an SSH tunnel to the home server so Ollama stays on localhost there. No Claude API (no paid tokens) (CH-09) |
| Bring your own model | One OpenAI-compatible adapter configured by `MODEL_BASE_URL`, `MODEL_NAME`, `MODEL_API_KEY`, so others can plug in their own endpoint or key |
| Testing the AI seam | Record and replay: run the real model once, save IF-04 responses per model version under `fixtures/recordings/`, replay them in tests. Only contract-breach cases are hand-written (CH-10) |
| Logs | AI-assistance log and design-change log combined in `docs/development-log.md`; the report summarizes it and links to it |
| Report evidence | Scenario tables (scenario, fault, expected, observed, result) with links to test files, not raw test output |
| Demo | A test run with clearly explained results; no public deployment |
| Stakeholder demo | Skipped; the user accepts the Problem Reality points |
| THRESHOLD-mode refusal (rest of E-01) | Built together with the checker (A6) |
| PR-01 (upload only for a known mission in state FLOWN) | On hold; currently an upload creates its mission implicitly (logged in CH-11) |

## 4. Done so far

| Commit | What |
| --- | --- |
| `7aa1196` | Walking skeleton: FastAPI `/health`, Dockerfile, compose file |
| `768c631` | Status models (`app/status.py`) and hash-chained, append-only audit log (`app/audit.py`) |
| `2955ea1` | Publication service A9 (`app/publication.py`): single writer, hide/revert/confirm, public view whitelist; development log |
| `52d141e` | Edge ingest IF-03 (`app/ingest.py`, routes in `app/main.py`) and Capture Simulator with fault injection (`simulator/sim.py`), E-03 |
| (this commit range) | 19 CC-licensed test images in `dataset/images/` with `dataset/data-register.md`; this handoff |

31 tests pass: `sg docker -c 'docker compose build -q && docker compose run --rm app python -m pytest -q'`.
The user has line-by-line reviewed `audit.py`, `publication.py`, `ingest.py`, and `main.py`.

## 5. What still needs to be done

**Waiting on the user (asked at the end of session 1, not answered yet)**
1. Create `dataset/ground_truth.csv` with make, model, and year pre-filled from the Commons titles and empty color and
   condition columns for the user to fill in; the user decides J02 and J03 (label or `UNKNOWN`).
2. Frame Prep thresholds: measure blur and exposure scores on all 19 images, show them, and let the user pick cut-offs.
3. Thin face evidence (only P01 has faces): record as a limitation, or search Commons once more for a clear modern face
   photo. Do not use the user's own photos (personal data).
4. The dataset images and data register have not been reviewed by the user yet.

**Iteration 1, the core slice (in order)**
- [ ] Frame Preparation A4: blur and exposure checks, face and plate blurring with OpenCV, write redacted images (D3),
      delete raw frames, candidate shell per stall or NOT_SURVEYED with a reason. Evidence E-04
- [ ] Recognition A5: IF-04 contract validator, OpenAI-compatible adapter, Replay adapter, recording script, breach
      fixtures. Evidence EX-07, S-09
- [ ] Checker A6: completeness and flags, review priority, publication-mode config with the THRESHOLD refusal (finishes E-01)
- [ ] Reconciliation A7: the decision table in A2 Section 7.7. Evidence E-06, S-06
- [ ] Review A8: approve, correct, reject, confirm or revert hide, version check (409), reason required (422). Connect to A9
- [ ] Views: customer portal P1 and review console P3 (simple server-rendered pages)
- [ ] Scenario files and a demo script that runs a two-survey story end to end
- [ ] E-07 history reconstruction test from the audit log

**Build-out iterations (each approved separately)**
2. Safety interlock and mission state machine, simulated (E-02, S-05, S-08, S-10); revisit PR-01 here
3. Batch confirm UNCHANGED, training pairs, CSV/JSON export, staff console P2, mismatch reports (E-12, S-03)
4. Ollama evaluation report on the labeled set: per-field accuracy, abstention; blind sampling (E-05)
5. Scheduling, escalation, operations dashboard (E-10)

**Repository and report**
- [ ] README: purpose, architecture summary with a diagram, prerequisites, setup, configuration, run, test, sample data
      guidance, known limitations, repo link. Plus LICENSE (code only; images keep their own licenses) and CONTRIBUTING
- [ ] Push to GitHub
- [ ] Solution Design Report PDF with these sections: title, repo link, demo link or run path, problem scenario, solution
      architecture, requirement analysis, solution design, implementation process, validation evidence, how the system
      works. It must separate planned from implemented and trace requirements → implementation → evidence. Diagrams early,
      clean tables, no slides, nothing that reads as AI-generated filler; the user writes or edits it in their own voice

## 6. Parked (not doing unless the user asks)

- Audit anchor: store the latest audit hash outside the database so truncation of the newest entries is detected
- Install buildx to silence the Compose "Bake" warning; upgrade starlette to silence the TestClient deprecation warning
- Encrypting staging at rest, performance test E-09, role-access tests E-15, real hardware, THRESHOLD mode enablement,
  part-level identification (FR-21), Claude adapter
