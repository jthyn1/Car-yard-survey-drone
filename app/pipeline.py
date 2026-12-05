"""Runs the cloud pipeline for one committed upload, synchronously (CH-08): A4 -> A5 -> A6 -> A7."""
from app import frameprep


def run(conn, upload_id):
    frameprep.prepare(conn, upload_id)
