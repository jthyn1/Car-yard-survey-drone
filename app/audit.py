"""A11 Audit Logger: append-only, hash-chained (DD-06, FR-20)."""
import hashlib
import json
from datetime import datetime, timezone

GENESIS = "0" * 64
HASHED_FIELDS = ("seq", "entity_type", "entity_id", "action", "actor", "before", "after", "ts", "prev_hash")


def _hash(entry):
    payload = json.dumps({k: entry[k] for k in HASHED_FIELDS}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def _json(value):
    return None if value is None else json.dumps(value, sort_keys=True)


def append(conn, entity_type, entity_id, action, actor, before=None, after=None):
    """Write one entry. The caller owns the transaction, so the entry commits or rolls back with the change it records."""
    if not conn.in_transaction:  # take the write lock before reading the last seq, so two writers cannot share one
        conn.execute("BEGIN IMMEDIATE")
    last = conn.execute("SELECT seq, hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
    entry = {
        "seq": last["seq"] + 1 if last else 1,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "action": action,
        "actor": actor,
        "before": _json(before),
        "after": _json(after),
        "ts": datetime.now(timezone.utc).isoformat(),
        "prev_hash": last["hash"] if last else GENESIS,
    }
    entry["hash"] = _hash(entry)
    conn.execute(
        "INSERT INTO audit_log VALUES (:seq, :entity_type, :entity_id, :action, :actor,"
        " :before, :after, :ts, :prev_hash, :hash)",
        entry,
    )
    return entry["seq"]


def verify(conn):
    """Return the seq of the first entry that breaks the chain, or None if the chain is intact."""
    prev = GENESIS
    for row in conn.execute("SELECT * FROM audit_log ORDER BY seq"):
        if row["prev_hash"] != prev or _hash(row) != row["hash"]:
            return row["seq"]
        prev = row["hash"]
    return None

# verified 2026-12-2