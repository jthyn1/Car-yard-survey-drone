"""Runs the cloud pipeline for one committed upload, synchronously (CH-08): A4 -> A5 -> A6 -> A7."""
from app import checker, frameprep, recognition


def run(conn, upload_id, adapter=None):
    frameprep.prepare(conn, upload_id)
    adapter = adapter or recognition.adapter_from_env()
    for row in conn.execute("SELECT candidate_id FROM candidate WHERE upload_id = ? AND status = 'prepared'",
                            (upload_id,)).fetchall():
        recognition.recognize(conn, row["candidate_id"], adapter)
    catalog = checker.load_catalog()
    for row in conn.execute("SELECT candidate_id FROM candidate WHERE upload_id = ?"
                            " AND status IN ('recognized', 'recognition-error')", (upload_id,)).fetchall():
        checker.check(conn, row["candidate_id"], catalog)
