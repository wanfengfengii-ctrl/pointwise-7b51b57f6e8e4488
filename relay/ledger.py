"""Per-end idempotency ledger for ``POST /mic-relay``.

A ``request_id`` belongs to one end and one relay order.  Replaying a finished
successful request with the same parameters returns the stored result; a request
that is still waiting keeps returning 202; changing any parameter is a 409.
"""
from dataclasses import dataclass
import json
import sqlite3

from relay.protocol import canonical_bytes
from session.roster import require_name


@dataclass(frozen=True)
class LedgerEntry:
    action: str
    relay_id: str
    request_id: str
    params: dict
    status: str
    response: dict


class RelayRequestBook:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def setup(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS relay_requests (
                id INTEGER PRIMARY KEY,
                relay_id TEXT NOT NULL,
                request_id TEXT NOT NULL,
                action TEXT NOT NULL,
                params BLOB NOT NULL,
                status TEXT NOT NULL,
                response TEXT NOT NULL,
                UNIQUE (relay_id, request_id)
            )
        ''')

    @staticmethod
    def _row(row: tuple) -> LedgerEntry:
        action, relay_id, request_id, params, status, response = row
        return LedgerEntry(action, relay_id, request_id, json.loads(params), status, json.loads(response))

    def find(self, relay_id: str, request_id: str) -> LedgerEntry | None:
        require_name(relay_id, 'relay_id')
        require_name(request_id, 'request_id')
        row = self.db.execute('''
            SELECT action, relay_id, request_id, params, status, response
            FROM relay_requests WHERE relay_id = ? AND request_id = ?
        ''', (relay_id, request_id)).fetchone()
        return self._row(row) if row is not None else None

    def save(self, *, relay_id: str, request_id: str, action: str, params: dict,
             status: str, response: dict) -> LedgerEntry:
        cursor = self.db.execute('''
            INSERT INTO relay_requests (relay_id, request_id, action, params, status, response)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (relay_id, request_id, action, canonical_bytes(params), status,
              json.dumps(response, ensure_ascii=False, sort_keys=True)))
        row = self.db.execute('''
            SELECT action, relay_id, request_id, params, status, response
            FROM relay_requests WHERE id = ?
        ''', (cursor.lastrowid,)).fetchone()
        return self._row(row)
