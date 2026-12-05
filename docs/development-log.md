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
| **CH-12** | Recognition sends IF-04 to the model as a JSON Schema (structured output), and the model runs as `qwen3.5-4b-16k`: `qwen3.5:4b` with a 16,384-token context, thinking on. | Recording showed that with only a prompt, about half the responses used flat values (`"color": "green"`), which IF-04 rejects; and with Ollama's default 4,096-token context, the model's reasoning filled the window on 5 of 19 images and no answer was written. | The shape of the response is guaranteed by the runtime; the IF-04 validator still checks meaning (for example, no vehicle fields on an EMPTY stall). Some OpenAI-compatible providers do not support JSON Schema output. Anyone reproducing the recordings must create the 16k variant (README). | Implemented |
| **CH-13** | New candidate flag `NOT_IN_CATALOG`, separate from `PLAUSIBILITY_FAIL`. | The recorded model named cars that do not exist ("AMC Trans Am", "Packard 120 Super Eight"). PR-09 only covers a known make and model with impossible years, so a made-up car would pass silently. | The reviewer and E-05 can tell "wrong years" from "unknown to the catalog". A real car missing from the small prototype catalog is also flagged; the reviewer sees every item in REVIEW_ALL anyway. | Implemented |
| **CH-14** | New candidate flag `ANTIQUE`: when the whole recognized year range ends before 1980, the catalog check is skipped and the item is flagged for the reviewer to confirm by hand. | Cars that old rarely end up in a salvage yard, and a catalog of every pre-1980 model is not worth building for the prototype. In the recordings the model's pre-1980 answers (Packard, Cadillac Cimarron 1970–72) were wrong or unverifiable. | Pre-1980 answers are never auto-checked; the reviewer corrects them. The Packard row was removed from the catalog. | Implemented |
| **CH-15** | A stall surveyed again while an earlier proposal for it is still open is not run through the decision table. It becomes CONFLICT against the stall's car (even a hidden one), or NEW if the stall has none, with the new flag `OPEN_PROPOSAL` at priority 1. No second hide. REJECT is allowed on a proposal whose entry has since changed, so a superseded proposal can always be closed. | The debug review found that the decision table only looked at active entries: a re-survey of a hidden car made a NEW proposal for a car already in inventory, and a re-survey of an empty stall reached nobody. | Two observations of one stall are reconciled by a person, never automatically. The reviewer decides the older proposal first; the console refuses to change a hidden car until then. | Implemented |
| **CH-16** | The customer portal links each vehicle to a read-only page with its fields and the redacted photos of the observation a reviewer approved; the list shows a thumbnail. A photo is served only while its vehicle is public; photos of unreviewed, rejected, hidden, or removed vehicles stay private. Reviewer comments, confidences, and flags stay internal. The year is labeled "(estimated)" on both pages: it is a model-year range judged from the photo, not the title or VIN. This reverses A2's rule that customers see text fields only (P1, DD-11). | Customers judge a donor car's condition better from a photo than from "Mostly intact". The drone only flies after staff have cleared the yard, so the photos should contain no people; the operating contract will state that faces and plates are blurred on a best-effort basis and that the operator carries the liability for any that are missed. | The measured redaction recall (0 of 2 faces, US plates missed) now reaches the public: the Civic's front plate is visible on its page. Plates are not covered by the cleared-yard argument. A better detector, or a reviewer "photo is safe" check, would close this. | Implemented |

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
| 2026-12-04 | Recognition (A5) | `app/recognition.py` (IF-04 validator, JSON Schema, live / recording / replay adapters, retries, abstention hook), `tools/record.py`, `simulator/dataset.py`, recognition tests | I chose: thinking on (40 s vs 2 s per image), one call per stall with the validator enforcing PR-06, JSON Schema output after the first recording, and a 16k-context model variant after the second. Live data exposed two AI-written defects: the validator crashed on dict values (its own unit tests had not been run before recording), and the adapter dropped non-JSON answers instead of recording them. Both fixed with regression tests | Contract-breach tests are hand-written; one test replays all 19 real recordings through the full pipeline |
| 2026-12-04 | Checker (A6) | `app/checker.py` (flags, blind sample, PR-10 priority, publication mode with the THRESHOLD refusal), `app/reference_catalog.csv`, `config` table, 37 tests | I set the blind share to 15% and chose the new `NOT_IN_CATALOG` flag (CH-13). The AI drafted the catalog's production years from memory; I checked them, corrected the Grand Caravan's first year (1987), and added the `ANTIQUE` rule (CH-14). Accepted after my line-by-line review (publication gate, A2 Section 8.7) | 96 tests pass; on the recorded survey P01 and P02 get `ANTIQUE`, J01 `NOT_IN_CATALOG`, V08 `SCHEMA_INCOMPLETE` |
| 2026-12-04 | Reconciliation (A7) | `app/reconciliation.py` (the A2 Section 7.7 decision table, the CH-06 hide, `COLOR_DIFF`), `proposal` table, 31 E-06 tests | I chose lenient model-name matching ("Explorer" = "Explorer Sport") so name variants do not hide real cars. The AI decided, and I accepted: a failed recognition becomes NEW or CONFLICT; NOT_DETERMINABLE and an empty stall with no entry create no proposal. Accepted after my line-by-line review (automatic hide, A2 Section 8.7) | 129 tests pass; one test crashes the step between hide and proposal and checks that the hide rolls back |
| 2026-12-04 | Review (A8) and API | `app/review.py` (IF-06 actions, version check, required reasons, blind items, idempotent `action_id`), `review_action` table, role tokens and review / admin / public routes in `app/main.py`, 15 API tests including a two-survey story with the real recordings | I chose that approving an UNCHANGED stall replaces the published values with the AI's, and that correcting a CONFLICT always updates the published entry in place. Because of the first choice the AI added a rule: a blind item can never be approved, since that would publish values nobody saw. Accepted after my line-by-line review (publication gate and access rules, A2 Section 8.7) | 144 tests pass |
| 2026-12-04 | Pages (P1, P3) | `app/views.py` and Jinja2 templates: customer search page, review console (sign-in with the role token, queue, item page with redacted photos and the action form), `app/auth.py`, 8 page tests | Accepted the server-rendered design I chose (D8). The console calls the same review functions as the API, so the version check, reasons, and blind rule apply to the pages too; each page load carries its own action ID so a double-click is applied once | Accepted after my line-by-line review (access rules: cookie sign-in and image access) | 152 tests pass |
| 2026-12-04 | Scenario, demo, history (E-07) | `scenarios/two_surveys.json` (two surveys of section A with transport and image faults and scripted review decisions), `simulator/scenario.py`, `simulator/demo.py`, `app/history.py` and a reviewer-only history route, demo-only secrets in `compose.yaml`, 9 scenario and E-07 tests | Accepted. The scripted decisions follow my ground truth and sign in as `reviewer:demo-script`, so the audit log never presents the script as a person. The first run showed the model calls the E01 empty lot `NOT_DETERMINABLE`, so the removal case uses E02 instead | 161 tests pass; the AI also ran the demo against the running container and checked screenshots of the portal and console |
| 2026-12-04 | E-05 evaluation | `tools/evaluate.py` replays the recordings through the pipeline and scores them against my labels; writes `docs/evidence/e05-recognition.md` | I asked for it. The scoring rules (exact make, lenient model, year overlap and containment, UNKNOWN labels used only for abstention) are stated in the report. The AI's first version reported replay time instead of the live inference time; fixed | Make and model right on 9 of 12 answered, color 10 of 14, condition 14 of 15; the model abstained on 0 of 4 cars I could not identify; mean confidence 0.97 when wrong |
| 2026-12-05 | Debug review | An AI code review of `app/`, `simulator/`, `tools/` plus break-it probes; fixes with a regression test each | I reviewed the fixes to the gate, audit, and review files line by line. Two findings mattered most: the model could answer NOT_DETERMINABLE for a vehicle field and crash the pipeline, and two reviewers acting at the same moment could both succeed | 11 defects found, 10 fixed, 169 tests pass |
| 2026-12-05 | Public vehicle page (CH-16) | `/vehicles/{id}` page, `/public/photos/{id}` route that serves only photos of public vehicles, thumbnails in the portal, `vehicle_id` and `photos` added to the IF-07 response, 5 tests | I asked for it and decided that every photo is public and comments stay internal. The AI pointed out the conflict with A2's whitelist and the measured redaction misses, and suggested limiting photos to vehicles that are currently public | 178 tests pass; checked in the browser |

## 3. Known limitations (running list)

- The audit hash chain detects edited or deleted entries, but not removal of the newest entries (truncation). Fixing this needs an anchor stored outside the database.
- Only one test image (P01) contains faces, and they are small, so the face-redaction evidence is thin.
- **Redaction recall is poor.** The Haar face detector misses both faces in P01 (one in profile, one behind a windshield), and the plate cascade (trained on Russian plates) misses the US plates in the dataset, including the clearly visible one in P02. Its detections in J03 and P02 are false positives. A production build needs a trained face and plate detector; the prototype demonstrates the mechanism (detect, black out, re-encode, delete raw), not adequate detection. The original mitigation (customers never see images) was given up in CH-16, so missed faces and plates in an approved photo are now public.
- `LOW_CONFIDENCE` is never raised: it needs per-field publish thresholds that the yard owner has not set (OQ-02).
- The reference catalog covers only the makes and models in the dataset and the model's recorded answers (24 rows, U.S. model years).
- THRESHOLD mode can never be enabled in the prototype: there is no model registry, so the "accepted model" precondition (PR-15) always fails. This is intended.
- CONFLICT for "two vehicles in one stall" is never produced: the model reports no vehicle count.
- The consecutive-NOT_SURVEYED counter and its FR-19 notification (EX-12) are not built (escalation is a later build-out).
- Not built from A8: batch confirm of UNCHANGED, training pairs on corrections (PR-14), and staff mismatch reports (all in a later build-out).
- Role tokens are static secrets in an environment variable (CH-08); there are no user sessions, expiry, or rate limits. The console keeps the token in an HttpOnly, SameSite=Strict cookie; there is no separate CSRF token, and the prototype runs on localhost over plain HTTP (no TLS, CTL-04).
- An item approved as UNCHANGED takes the AI's values (my choice), so a quick approval can widen a year range or change a color; the reviewer must read the values before approving.
- No stall map (CH-11): a stall with no frames in an upload is not detected, so `NOT_SURVEYED(NO_COVERAGE)` is never produced.
- A candidate uses whole redacted frames as its "crops"; there is no cropping to the stall footprint.
- Raw frames in staging are not encrypted at rest (CTL-04 is a deployment setting, not implemented in the prototype).
- LLM confidence scores are not calibrated probabilities (CH-09). In the recordings the model reported 0.95–1.00 for wrong makes (V02, P02, J01) and right ones alike, and never abstained on the ambiguous cars (J02, J03, P01, P03). I therefore set no abstention level (PR-07); every value goes to a reviewer under REVIEW_ALL.
- J02 and V08 still run out of tokens after about 270 seconds, even with a 16k context: the 4B model reasons in circles. They become `recognition-error` and go to manual review. I treat the error rate as a metric for improvement: the fix is better model infrastructure (a larger local model or GPU) or a frontier cloud model subscription.
- Public dataset images are ground-level photos of intact cars, not low-altitude photos of salvage vehicles, so prototype accuracy does not predict field accuracy (A2 RK-02, RK-10).

## 4. Reflection

### How I checked the AI's work

Compared to my previous work, checking the AI's work was much more rigorous. At each stage of development I went into
the codebase and reviewed and verified the function of the code myself, to make sure everything looked correct
according to my own coding knowledge. Some steps were left explicitly for me to complete, such as the ground truth for
the condition of the cars, so that the AI had a human reference for what looked right and what didn't. Once the whole
system was built and the web server was running, I went into the UI, tested as many features as I could, and made
corrections based on what I know makes a good user experience.

### What I rejected or changed

I rejected a detailed catalog of very old cars (before 1980). Those cars show up in scrapyards so rarely that building
extra infrastructure to identify them accurately would be a waste of effort, so a generic ANTIQUE flag is attached to
them for a reviewer to identify by hand (CH-14).

I also changed the customer side of the website. At first, photos were not shown to customers because of worries about
faces. Because the deployment philosophy puts the responsibility for not capturing faces on the client, I reversed
that so customers can see the vehicle in the lot (CH-16). The photos on the site now are placeholders of regular,
non-scrapyard cars for demonstration purposes.

### The model

I expected the model to do fairly poorly at identification compared to a frontier model. It performed accurately
enough, but it needed the context raised from 4k to 16k tokens with thinking on. That also made identification slow:
around 30 minutes to run everything, counting both the 4k and the 16k runs. The upside is that the whole cost of running it is up front instead of paying per
token for a frontier cloud model. That may be an advantage for scrapyard owners with high usage or long-term plans: it
reduces cost over time, keeps their database proprietary, and sidesteps the risk of a major leak at a large company.

### What was hardest

The most difficult and time-consuming part was reading and verifying the codebase. I didn't make many changes to the
code myself, but for a product like this a verification engineer who makes sure there are no glaring issues the AI
missed is important. Some edge cases, like the antique vehicles, had to be addressed as described above, but the code
itself works well. AI still makes mistakes, but it also tends to catch them, especially when verification runs with
edge cases are done, which is why verification is so important in the development process: the debug review found 11
defects in the AI-written code, including a race that let two reviewers both succeed, and they were fixed with a test
each. AI also tends to over-engineer. That is why I designed a skill to keep Claude on a leash and verify each step, so there was
no overreach. I will keep using and refining that skill, but I don't think verifying every line of code by hand is
necessary. Broader verification of the features, the implementation, and how the code was written (for example, to a
specific proprietary format) matters more than reading the code line by line.

### What I would do differently

I would expand the image tests a lot. Roughly 20 photos of vehicles is not enough to judge the model, and performance
could be improved with many more images closer to what the drone would capture: front-facing pictures of scrapped cars.
Then I would rerun the tests and verification to see how much better the model performs. Beyond that, I think a custom
ML model should be developed for this project, trained on those kinds of images (see future work below).

### Future work: before a real yard could use it

A lot would have to happen first. This is a good demonstration of what the end product will look like, but many layers
are not built. On the engineering side: a custom ML model trained on images of scrapped cars like the ones the drone
would capture (the reviewers' corrections, which A2 FR-11 keeps as labeled training pairs, are a natural source), the
drone itself, how it captures images, how it returns and uploads them,
where the images live and for how long, the server hardware, and the final choice of model and the hardware it needs.
On the business side: cost estimates, legal contracts (in particular how to handle faces and license plates in
images), maintenance logistics, and billing. Still, it is a good demo to present to potential investors and to gauge
interest with scrapyard owners: how useful it is and what other features would help.

### Development process

The workflow management method we used closely matches Lean methodology: we tested and verified at each step of the
development process. Where that shows in the project record:

- **Small batches.** The prototype was built one step at a time (ingest, frame prep, recognition, checker,
  reconciliation, review, pages, scenario), each reviewed by me and committed on its own: 20 commits.
- **Build quality in.** Every step came with its tests before the next started (178 tests at the end), and I reviewed
  the code that guards publication, the audit log, redaction, and deletion before it was committed.
- **Eliminate waste.** Only the core slice was built; the antique-car catalog was replaced by a flag (CH-14).
- **Decide from measurements.** Thresholds (blur, exposure, abstention, blind share) were set by me after the
  prototype measured them, not up front.

### Solution architecture

The prototype follows the layered client-server architecture chosen in Assignment 2. A view (the UI) displays customer
information and takes reviewer input; that input is processed by the request handler, which updates the database
through the backend. The database is maintained separately and fed by drone data collection on a schedule set per yard,
which the backend model processes to identify the vehicles and display the updated information. In the code:

| Layer | What it does | Where |
| --- | --- | --- |
| Edge client (drone, dock) | Captures stall photos and uploads them; simulated in the prototype | `simulator/`, Edge API (IF-03) |
| Presentation | Customer portal and vehicle pages (P1); review console (P3) | `app/views.py`, `app/templates/` |
| API (request handler) | Routes, role tokens, request validation | `app/main.py`, `app/auth.py` |
| Application (backend) | Ingest, frame prep, recognition, checker, reconciliation, review, publication | `app/pipeline.py` and one module each |
| Data | Inventory, candidates, proposals, hash-chained audit log | `app/db.py` (SQLite) |

### How building it changed the design

A lot changed between the Assignment 1 and 2 designs and the prototype, especially through the fast development of
the prototype, which changed many of the features and requirements designed earlier. One example is the exclusion of
images on the customer side. We did that for complete security on our end, but actually seeing the UI made me
reconsider it for a better user experience, at the cost of a potentially more difficult legal write-up. Overall, the
earlier assignments were a good basis of requirements and ideas to build on. Writing a plan and executing it are two
very different things that both contradict and support each other, and both are equally important in engineering.

### Using AI in this project

AI is an extremely powerful tool that lets you build almost anything you can think of with very little effort. But it
can quickly take over and over-engineer things, leaving you with an overcomplicated mess that would be impossible to
pitch to investors. I've learned that the best way to use AI is to take the time to think through and review design
decisions, and to sit with the verification steps to make sure the result is what you think it is, instead of letting
it run loose and building something from one or two prompts, especially with a tool as powerful as Claude Code.
