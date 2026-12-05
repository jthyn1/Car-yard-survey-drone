"""E-07: the full history of one stall, read back from the audit log (CH-11: history lives in the audit log)."""
import json


def stall_history(conn, stall_id):
    """Every audited event about the stall's candidates, proposals, and inventory entries, oldest first."""
    ids = [r[0] for r in conn.execute(
        "SELECT candidate_id FROM candidate WHERE stall_id = :s"
        " UNION SELECT proposal_id FROM proposal WHERE stall_id = :s"
        " UNION SELECT entry_id FROM inventory_entry WHERE stall_id = :s", {"s": stall_id})]
    if not ids:
        return []
    rows = conn.execute(f"SELECT * FROM audit_log WHERE entity_id IN ({', '.join('?' * len(ids))}) ORDER BY seq",
                        ids).fetchall()
    return [{"seq": r["seq"], "ts": r["ts"], "entity_type": r["entity_type"], "entity_id": r["entity_id"],
             "action": r["action"], "actor": r["actor"], "after": json.loads(r["after"]) if r["after"] else None}
            for r in rows]


def rebuild_entries(events):
    """Replay inventory events: the last recorded state of every entry, built from the audit log alone."""
    state = {}
    for e in events:
        if e["entity_type"] == "inventory_entry":
            state[e["entity_id"]] = {k: v for k, v in e["after"].items() if k != "reason"}
    return state
