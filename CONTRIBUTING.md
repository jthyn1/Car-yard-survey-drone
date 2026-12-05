# Contributing

This is a course prototype, but it is kept in a state where someone else can pick it up.

## Set up and test

```bash
docker compose build
docker compose run --rm app python -m pytest -q
```

Tests never call a model: they replay the responses in `fixtures/recordings/`. All of them must pass before a commit.

## Rules that are not negotiable

These come from the design (Assignment 2, Section 8.7) and protect the people the system affects.

| Area | Rule |
| --- | --- |
| Publication gate, audit chain, redaction, access rules, anything that deletes data (`publication.py`, `audit.py`, `frameprep.py`, `checker.py`, `reconciliation.py`, `review.py`, `main.py`, `views.py`, `auth.py`) | A person reviews every line before it is committed, and there is a test for the change. |
| Thresholds (blur, exposure, abstention, blind share, antique year, publication mode) | Set by a person from measurements, never by an AI tool. Each one has a comment saying who chose it. |
| Ground truth (`dataset/ground_truth.csv`) | Labeled by a person. Labels stay on the simulator side and are never sent to the app. |
| Data | Only images with a free license, recorded in `dataset/data-register.md` before use. No yard data, personal photos, credentials, or keys. |
| Inventory writes | Only `app/publication.py` writes `inventory_entry`. Every state change writes an audit entry in the same transaction. |

## Changing the model or the prompt

A change to the model name or `PROMPT_VERSION` changes the recording keys, so the replay tests will fail until you
re-record (see "Use a live model" in the README). Commit the new recordings with the change and record it in
`docs/development-log.md`.

## Commits and the development log

Use conventional commit messages (`feat:`, `fix:`, `test:`, `docs:`, `data:`). Every design change gets a CH entry and
every material AI contribution gets a row in `docs/development-log.md`.
