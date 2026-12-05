# Project Handoff and Development Record

Last updated 2026-12-05 (end of session 2). Read this first when picking the project back up. It also records how the
prototype was built: the working rules, the stages, and every decision with who made it.

## 1. What this project is

CEN 4010 Final Project: a software-only prototype of the Car Yard Survey Drone designed in Assignments 1 and 2.
A Capture Simulator stands in for the drone and uploads frames through the Edge API. The cloud pipeline turns them into
candidate vehicle records that a human reviewer must approve before anything appears in the customer view.
The README explains how to run it; `docs/development-log.md` holds the design changes (CH-07 to CH-16), the GenAI
assistance record, the known limitations, and the author's reflection.

| Source document (parent folder `../`, not in the repo) | Use it for |
| --- | --- |
| `CEN4010 - Final Project.md` | Deliverables: report PDF, GitHub repo, running prototype |
| `CEN4010 - Grading Criteria.md` | Problem reality 20, originality 20, documentation 30, technical 30 |
| `Assignment 2 - Car Yard Survey Drone.md` | The design baseline. Section 7 = components and contracts, Section 8 = build order, evidence E-01 to E-15, scenarios S-01 to S-10, AI-use rules (8.7) |

## 2. Status

**Built and committed:** the core slice. Ingest, frame preparation, recognition, checker, reconciliation, review,
publication, and audit (A3–A9, A11); the customer portal with vehicle pages and the review console; the two-survey demo;
the E-05 evaluation report. 178 tests pass:
`docker compose build -q && docker compose run --rm app python -m pytest -q`.

**Still to do**
- [ ] Author's final read of the README
- [ ] Push to GitHub (only after the author confirms):
      `git -c credential.helper= -c 'credential.helper=!gh auth git-credential' push`
- [ ] Solution Design Report PDF, written by the author: title, repo link, demo or run path, problem scenario, solution
      architecture, requirement analysis, solution design, implementation process, validation evidence, how the system
      works. It must separate planned from implemented and trace requirements → implementation → evidence

**Not built (optional build-outs, skipped under D1):** safety interlock and mission state machine (E-02, S-05, S-08,
S-10, PR-01); batch confirm, training-pair export, staff console P2, mismatch reports (E-12, S-03); scheduling,
escalation, operations dashboard (E-10). Also parked: an audit anchor outside the database, encryption of staging at
rest, performance test E-09, THRESHOLD mode enablement, part-level identification (FR-21).

## 3. How the work was run

**Working mode**
- `/dev` mode: one small step at a time, each approved by the author. After each step a checkpoint: what changed, one
  concept, questions, options for next. No chaining of steps after one approval.
- A commit after every major step, only after the author confirmed the drafted message. Commit identity is the repo's
  configured one.
- Design calls were the author's, asked as explicit questions with options (Section 5). The AI recorded its own
  smaller calls and reported them.

**Required by the assignment and A2 Section 8.7**
- Code for the publication gate, the audit chain, redaction, access rules, and anything that deletes data was reviewed
  line by line by the author before commit and marked `# verified <date>`.
- The AI did not set thresholds (blur, exposure, abstention, blind share, publication mode) or label data. It measured
  and showed the numbers; the author decided and labeled.
- `docs/development-log.md` was kept current at every commit, in the author's first-person voice.

**Practical notes**
- The live model runs on the author's home server. Reach it with an SSH tunnel; for the container, bind the tunnel to
  the Docker bridge (see README, "Use a live model"). The 16k-context variant was created with Ollama's `/api/create`.
- Wikimedia Commons rate-limits quickly (HTTP 429): batch metadata requests and pause between downloads.

## 4. Development stages

| Stage | Commits | What it added | Tests after |
| --- | --- | --- | --- |
| Session 1 (2026-12-02): foundations | `7aa1196` → `3e1a234` | Walking skeleton; status models and hash-chained audit log; publication service; edge ingest and Capture Simulator with fault injection (E-03); 19 CC-licensed images and data register | 31 |
| 1. Frame preparation (A4) | `cb55c05`, `fd9f6d3` | Quality metrics, degrade faults, author's labels; blur/exposure gate, black-box redaction, raw-frame deletion, quarantine and purge (E-04) | 42 |
| 2. Recognition (A5) | `c7dcfa3`, `cc39e51` | IF-04 contract validator, live/record/replay adapters, real recordings from the author's model; color and condition labels | 67 |
| 3. Checker (A6) | `0cea602` | Flags, catalog check, ANTIQUE, 15% blind sample, priority, THRESHOLD refusal (E-01) | 96 |
| 4. Reconciliation (A7) | `ca37837` | Decision table with the reversible hide (E-06) | 129 |
| 5. Review (A8) | `df86cac` | Version checks, required reasons, blind items, role tokens (E-01) | 144 |
| 6. Views | `51d02a8` | Customer portal (P1) and review console (P3) | 152 |
| 7. Scenario and history | `61133d6` | Two-survey scenario, demo driver, audit history reconstruction (E-07) | 161 |
| 8. Evidence and docs | `c2b2fd5`, `aaf4f5a` | E-05 evaluation report; README, LICENSE, CONTRIBUTING | 162 |
| 9. Debug review | `89ffa4a`, `48dc743` | 11 defects found, 10 fixed with tests; re-survey handling (CH-15, D28) | 173 |
| 10. Author testing | `71a0a55`, `6cff9de` | Public vehicle page with photos (CH-16, D29); year labeled as estimated; reflection | 178 |

**Debug review (2026-12-05).** An AI code review of `app/`, `simulator/`, and `tools/` gave 10 findings, and break-it
probes found 1 more. Each fix has a regression test; the author reviewed the fixes to verified files line by line.

| # | Defect | Fix |
| --- | --- | --- |
| 1 | The model could answer NOT_DETERMINABLE for a vehicle field; it passed validation, then crashed the checker or could be approved as a make | One allowed "no value" token per field (`recognition.py`) |
| 2 | Two reviewers acting at the same moment could both succeed: the version check was not repeated under the write lock | The proposal is claimed with a conditional UPDATE inside the transaction (`review.py`) |
| 3 | A re-survey of a stall whose car was hidden made a NEW proposal for a car already in inventory | Author's decision D28 / CH-15: manual review |
| 4 | One stall ID without a "-" broke the whole public listing | Location falls back to "Stall B12" (`publication.py`) |
| 5 | The simulator hid server errors behind a KeyError | Non-409 commit failures raise with the server's answer |
| 6 | Two connections writing audit entries could share a sequence number | `BEGIN IMMEDIATE` before reading the last entry (`audit.py`) |
| 7, 10 | E-05 report: stalls called empty counted as errors; error text cut short; crash with no recordings | Separate "missed" column; fixed split; guard |
| 8 | Scripted review acted on the wrong proposal when two surveys were open | Match on the survey's date |
| 9 | Simulator timestamps broke at 60 or more stalls | Built from a datetime |
| probe | A manifest listing one frame ID twice caused a 500 | Refused with 422 (`ingest.py`) |

Probes that held: HTML in a model answer is escaped in the console and the portal; an empty survey commits cleanly; a
bad stall ID returns 404. Earlier, in step 1, the redaction report showed real faces detected 0 of 2 (P01) and P02's
plate missed (the detection was the roof rack). The AI had claimed the cascade found P02's plate; that was wrong and was
corrected in the development log.

## 5. Decision log

Every decision of the prototype, numbered in the order it was made. "Chosen" is the author's choice unless an entry
says it was the AI's call.

### D0 — Carried over from session 1  (2026-12-02)
- Python 3.12, FastAPI, SQLite, one Docker Compose service, pytest in the container (CH-08); the author's local Ollama
  model behind IF-04 through an OpenAI-compatible adapter, no paid API (CH-09); record/replay tests (CH-10); one combined
  development log; scenario tables as evidence; PR-01 (upload only for a FLOWN mission) on hold (CH-11).

### D1 — Scope  (2026-12-04)
- Question: how far to build before submission
- Options: A) core slice only B) core slice plus some build-outs C) every build-out
- Chosen: A — rapid prototyping for a working product, instead of endlessly building; time kept for the README and
  report. Build-outs 2–5 skipped.

### D2 — J02/J03 ground truth  (2026-12-04)
- Options: A) UNKNOWN B) author labels them
- Chosen: A — they are the S-02 ambiguous cases; model should abstain. Author fills color/condition.

### D3 — Thin face evidence  (2026-12-04)
- Options: A) record as limitation B) one more Commons search
- Chosen: A — already in development log §3.

### D4 — Dataset review  (2026-12-04)
- Chosen: author has reviewed the 19 images and data register; they're fine.

### D5 — Blur cut-off (PR-04)  (2026-12-04)
- Measured: originals 537–9,999; σ=1 34–265; σ=2 4–20; σ=4 1.4–3.5 (tools/measure_quality.py)
- Options: A) 300 B) 100 C) 25
- Chosen: B (100) — author's call; middle ground.

### D6 — Exposure clipping cut-off (PR-04)  (2026-12-04)
- Measured: originals ≤0.169; ×2 0.027–0.551; ×3 0.055–0.766
- Options: A) 0.20 B) 0.30 C) 0.40
- Chosen: C (0.40) — author's call; lenient, only heavily washed-out frames fail.

### D7 — Redaction style  (2026-12-04)
- Options: A) solid black box B) pixelation C) Gaussian blur
- Chosen: A — simplest, plainly irreversible.

### D8 — Views tech  (2026-12-04)
- Options: A) Jinja2 server-rendered B) JSON + Swagger only C) static HTML + fetch
- Chosen: A.

### D9 — PR-09 plausibility  (2026-12-04)
- Options: A) small hand-checked catalog CSV B) skip
- Chosen: A — dataset/reference_catalog.csv for the makes/models in the dataset.

### D10 — PR-11 blind sample  (2026-12-04)
- Options: A) skip B) include, share set by author
- Chosen: B — share is the author's to set (A2 provisional 10%); ask at checker step.

### D11 — Ollama access  (2026-12-04)
- Chosen: author opens the SSH tunnel now; record once recognition is ready.

### D12 — Face detector  (2026-12-04)
- Measured: Haar default misses both P01 faces; Haar minN2 catches woman only (+many FPs); YuNet ≥0.5 catches man only,
  4 grille false positives. No option gets both without over-redacting cars.
- Options: A) union Haar3+YuNet0.5 B) YuNet only C) Haar default (minNeighbors 5)
- Chosen: C — fewest false positives, no new model file; E-04 reports recall 0/2 on P01 as a finding/limitation.

### D13 — Plate detector  (2026-12-04)
- Options: A) keep Russian-plate cascade (minN 3), report poor US recall B) drop plates
- Chosen: A.

### D14 — Model thinking  (2026-12-04)
- Measured on V01: thinking on 39.8 s / 1,639 tokens; off 2.0 s / 99 tokens; same answer.
- Options: A) off B) on C) configurable
- Chosen: B (on) — author's call. Adapter timeout set to 300 s.

### D15 — Call shape for PR-06  (2026-12-04)
- Options: A) one call, IF-04 validator enforces "no vehicle fields unless OCCUPIED" B) two calls
- Chosen: A.

### D16 — Condition rubric + color vocabulary  (2026-12-04)
- Absolute scale (not relative per group); condition = parts availability. Rubric and 12-color list proposed by AI,
  author said "finished everything" after labeling → treated as adopted. Added to data register as labeling guide.

### D17 — Model output shape  (2026-12-04)
- Found: ~50% of live p1 responses flat ("color": "green") → IF-04 breach. Also found + fixed a validator crash
  (TypeError on dict values) that the unrun unit tests would have caught.
- Options: A) JSON Schema (response_format json_schema) + full prompt B) JSON example in prompt C) keep as is
- Chosen: A — prompt version p2; validator still checks meaning (probe showed EMPTY + vehicle fields).

### D18 — Context window  (2026-12-04)
- Found: 5/19 p2 responses empty, finish_reason=length, total_tokens=4096 (Ollama default num_ctx); thinking filled it.
- Options: A) 16k-context variant B) keep 4k, report truncation C) thinking off
- Chosen: A — created `qwen3.5-4b-16k` via Ollama /api/create through the tunnel (no ollama CLI for author on r720).
  Adapter now records raw {content, finish_reason}; truncation reported as CONTRACT_BREACH: TRUNCATED.

### D19 — Abstention level (PR-07)  (2026-12-04)
- Data: wrong makes conf 1.00/0.95/0.95; right makes 1.00×6, 0.95×3; never abstained on ambiguous cars.
- Options: A) none B) 0.96 C) 0.90 (presented neutrally, A2 8.7)
- Chosen: A — none; REVIEW_ALL reviews everything; E-05 states confidence unusable.

### D20 — J02/V08 truncation at 16k  (2026-12-04)
- Options: A) keep as recognition-error B) 32k variant
- Chosen: A — kept as EX-07 evidence AND tracked as an improvement metric (better model infra or frontier cloud
  subscription as the permanent fix). Goes in limitations + next steps.

### D21 — Blind share (PR-11)  (2026-12-04)
- Options: 10% / 20% / other. Chosen: 15% (author). Hash of mission_id/stall_id (candidate_id is random → not repeatable).

### D22 — Not-in-catalog handling (PR-09)  (2026-12-04)
- Options: A) PLAUSIBILITY_FAIL B) new flag NOT_IN_CATALOG (CH-13) C) no flag
- Chosen: B.
- Conventional calls (AI's, reported to the author): catalog lives at app/reference_catalog.csv (cloud-side D6, not under dataset/ which is
  simulator-side); BLIND_SAMPLE does not count as "a flag" for PR-10 priority; LOW_CONFIDENCE never set (per-field
  publish thresholds unset, OQ-02); refused mode changes are audited.

### D23 — Catalog review + ANTIQUE rule  (2026-12-04)
- Author checked catalog: Grand Caravan starts 1987 (author wrote "Dodge Grand Cherokee"; read as Grand Caravan).
- Author rule: pre-1980 cars get a generic ANTIQUE flag; catalog disregarded for them; reviewer changes by hand (CH-14).
- AI's reading: ANTIQUE when year_range.to < 1980 (whole range pre-1980); straddling ranges checked normally. Told author.

### D24 — Model-name matching for UNCHANGED vs CHANGED (DD-14)  (2026-12-04)
- Options: A) lenient (case-insensitive, prefix either way) B) exact case-insensitive
- Chosen: A — fewer false CH-06 hides.
- Conventional calls (AI's, reported to the author): recognition-error candidate → NEW (no entry) or CONFLICT (active entry), since it can't be
  compared; EMPTY with no entry and NOT_SURVEYED → no proposal (observation only, per table); "two vehicles in one stall"
  CONFLICT can't be detected (model reports no count) → limitation; consecutive-miss counter computed from history,
  FR-19 notification not built (build-out 5).

### D25 — APPROVE on UNCHANGED  (2026-12-04)
- Options: A) keep published values, refresh date (recommended) B) replace with AI values
- Chosen: B — author's call. Consequence I enforce: BLIND items cannot APPROVE anything that publishes AI values.

### D26 — CORRECT on CONFLICT with a published car  (2026-12-04)
- Options: A) match decides refresh vs replace (recommended) B) always update the entry in place
- Chosen: B — author's call.
- Conventional calls (AI's, reported to the author): allowed actions per classification (NEW: APPROVE/CORRECT/REJECT; UNCHANGED: same;
  CHANGED: APPROVE/CORRECT/REVERT_HIDE; REMOVED: CONFIRM_REMOVAL/REVERT_HIDE; CONFLICT: CORRECT/REJECT); action_id
  idempotency; stale prior-entry version → 409; roles via ROLE_TOKENS env (CH-08); training pairs + batch confirm
  not built (build-out 3).

### D27 — E-05 evaluation tool  (2026-12-04)
- Author approved tools/evaluate.py: per-field accuracy from recordings vs ground truth, abstention rate,
  confidence vs correctness. Writes docs/evidence/e05-recognition.md (AI's call: committed evidence file).

### D28 — Re-survey while a proposal is still open  (2026-12-05)
- Question: finding 3 of the debug review — A (compare against hidden car), B (CONFLICT, manual), C (limitation)
- Author chose: B ("leave it as a manual review step")
- Implemented: OPEN_PROPOSAL flag → priority 1; CONFLICT vs. the stall's non-removed entry, else NEW; no second hide;
  REJECT allowed on a stale proposal; CORRECT/APPROVE refused while the car is hidden ("decide that one first").
  AI's calls inside B: the REJECT-on-stale rule (otherwise superseded proposals could never be closed) and the
  hidden-car refusal (refresh() would have raised a 500). Dev log CH-15. 173 tests pass.

### D29 — Photos and a read-only vehicle page for customers  (2026-12-05)
- Question: who sees stall photos (staff-only / public with reviewer opt-in / public, every photo); which comments
- Author chose: public, every photo — drone flies only after staff clear the yard, so no faces by design; the contract
  states blurring is best-effort and liability for missed faces lies with the operator. Comments: staff only.
- AI's calls: serve a photo only while its vehicle is public (unreviewed/rejected/hidden stay private); label
  "Survey photo"; told the author that plates are not covered by the cleared-yard argument (Civic's plate visible).
- Dev log CH-16. 178 tests pass.
