from dataclasses import dataclass
import json
import sqlite3

from production.package_format import PackageEnvelope, canonical_package_bytes, decode_envelope


@dataclass(frozen=True)
class Receipt:
    receipt_id: str
    envelope: PackageEnvelope


class ReceiptStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def setup(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS receipts (
                id INTEGER PRIMARY KEY,
                package_id TEXT NOT NULL UNIQUE,
                session_id TEXT NOT NULL,
                take_id TEXT NOT NULL,
                start_beat INTEGER NOT NULL,
                end_beat INTEGER NOT NULL,
                payload BLOB NOT NULL
            )
        ''')
        self.db.execute('CREATE INDEX IF NOT EXISTS receipts_take ON receipts (take_id, session_id, id)')

    @staticmethod
    def _receipt(receipt_number: int, payload: bytes) -> Receipt:
        return Receipt(f'I{receipt_number}', decode_envelope(json.loads(payload)))

    def commit(self, envelope: PackageEnvelope) -> tuple[str, Receipt | None]:
        payload = canonical_package_bytes(envelope)
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            prior = self.db.execute('SELECT id, payload FROM receipts WHERE package_id = ?',
                                    (envelope.package_id,)).fetchone()
            if prior is not None:
                if payload != prior[1]:
                    return 'conflict', self._receipt(*prior)
                return 'ok', self._receipt(*prior)
            first = self.db.execute('SELECT payload FROM receipts WHERE take_id = ? ORDER BY id LIMIT 1',
                                    (envelope.take_id,)).fetchone()
            if first is not None:
                original = decode_envelope(json.loads(first[0]))
                if original.recording_signature != envelope.recording_signature:
                    return 'conflict', None
                if original.relay_family != envelope.relay_family:
                    return 'conflict', None
                if original.relay_family and original.relay_id != envelope.relay_id:
                    return 'conflict', None
            cursor = self.db.execute('''
                INSERT INTO receipts (package_id, session_id, take_id, start_beat, end_beat, payload)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (envelope.package_id, envelope.session_id, envelope.take_id, envelope.start_beat,
                  envelope.end_beat, payload))
            return 'ok', Receipt(f'I{cursor.lastrowid}', envelope)

    def read_for_take(self, session_id: str, take_id: str) -> tuple[Receipt, ...]:
        rows = self.db.execute('''
            SELECT id, payload FROM receipts WHERE take_id = ? AND session_id = ? ORDER BY id
        ''', (take_id, session_id))
        return tuple(self._receipt(*row) for row in rows)
