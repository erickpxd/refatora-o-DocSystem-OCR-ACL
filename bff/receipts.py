"""Persist upload claims before sending a non-retryable request."""

import sqlite3
from contextlib import closing

from bff.security import ApiError


class Receipts:
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS receipts (
                    subject TEXT NOT NULL, key TEXT NOT NULL,
                    digest TEXT NOT NULL, task_id TEXT,
                    PRIMARY KEY (subject, key)
                )
            """)

    def connect(self):
        return sqlite3.connect(self.path, timeout=1)

    def ready(self):
        try:
            with closing(self.connect()) as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("SELECT 1 FROM receipts LIMIT 1")
        except sqlite3.Error:
            return False
        return True

    def claim(self, subject, key, digest):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT digest, task_id FROM receipts WHERE subject=? AND key=?",
                (subject, key),
            ).fetchone()
            if row is None:
                db.execute(
                    "INSERT INTO receipts VALUES (?, ?, ?, NULL)",
                    (subject, key, digest),
                )
                return None
            if row[0] != digest:
                raise ApiError(409, "idempotency_conflict")
            if row[1] is None:
                raise ApiError(409, "upload_pending")
            return row[1]

    def complete(self, subject, key, task_id):
        with closing(self.connect()) as db, db:
            db.execute(
                "UPDATE receipts SET task_id=? WHERE subject=? AND key=?",
                (task_id, subject, key),
            )

    def reject(self, subject, key):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM receipts WHERE subject=? AND key=?", (subject, key))
