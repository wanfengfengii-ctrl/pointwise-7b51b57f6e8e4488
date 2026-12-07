"""Studio-side persistence for microphone-relay trial orders."""
from dataclasses import dataclass
import json
import sqlite3
from uuid import uuid4

from relay.protocol import (
    AckMessage,
    DecisionMessage,
    DispatchMessage,
    PrepareMessage,
    canonical_bytes,
)
from session.roster import require_name


@dataclass(frozen=True)
class RelayOrder:
    relay_id: str
    recording_id: str
    take_id: str
    microphone_id: str
    old_owner: str
    new_owner: str
    candidate_beats: tuple[int, int]
    prepare_id: str | None
    dispatch_id: str | None
    decision_id: str | None
    decision: dict | None
    decided_by: str | None


class SourceRelayBook:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def setup(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS relay_orders (
                relay_id TEXT PRIMARY KEY,
                recording_id TEXT NOT NULL REFERENCES recordings(recording_id),
                take_id TEXT NOT NULL,
                microphone_id TEXT NOT NULL,
                old_owner TEXT NOT NULL,
                new_owner TEXT NOT NULL,
                candidate_beats TEXT NOT NULL,
                prepare_id TEXT,
                dispatch_id TEXT,
                decision_id TEXT,
                decision TEXT,
                decided_by TEXT
            )
        ''')

    @staticmethod
    def _row(row: tuple) -> RelayOrder:
        (relay_id, recording_id, take_id, microphone_id, old_owner, new_owner,
         beats, prepare_id, dispatch_id, decision_id, decision, decided_by) = row
        return RelayOrder(relay_id, recording_id, take_id, microphone_id, old_owner, new_owner,
                          tuple(json.loads(beats)), prepare_id, dispatch_id, decision_id,
                          json.loads(decision) if decision is not None else None, decided_by)

    def get(self, relay_id: str) -> RelayOrder | None:
        require_name(relay_id, 'relay_id')
        row = self.db.execute('SELECT * FROM relay_orders WHERE relay_id = ?', (relay_id,)).fetchone()
        return self._row(row) if row is not None else None

    def list_for_recording(self, recording_id: str) -> tuple[RelayOrder, ...]:
        rows = self.db.execute('SELECT * FROM relay_orders WHERE recording_id = ?', (recording_id,))
        return tuple(self._row(row) for row in rows)

    def create(self, *, relay_id: str, recording_id: str, take_id: str, microphone_id: str,
               old_owner: str, new_owner: str, candidate_beats: tuple[int, int]) -> RelayOrder:
        self.db.execute('''
            INSERT INTO relay_orders (relay_id, recording_id, take_id, microphone_id, old_owner,
                                      new_owner, candidate_beats)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (relay_id, recording_id, take_id, microphone_id, old_owner, new_owner,
              json.dumps(list(candidate_beats))))
        return self.get(relay_id)

    def save_prepare(self, relay_id: str, prepare_id: str) -> None:
        self.db.execute('UPDATE relay_orders SET prepare_id = ? WHERE relay_id = ?',
                        (prepare_id, relay_id))

    def save_dispatch(self, relay_id: str, dispatch_id: str) -> None:
        self.db.execute('UPDATE relay_orders SET dispatch_id = ? WHERE relay_id = ?',
                        (dispatch_id, relay_id))

    def save_decision(self, relay_id: str, decision: DecisionMessage) -> None:
        self.db.execute('''
            UPDATE relay_orders SET decision_id = ?, decision = ?, decided_by = ? WHERE relay_id = ?
        ''', (decision.decision_id, json.dumps(decision.as_decision(), ensure_ascii=False),
              decision.decided_by, relay_id))

    def next_message_id(self, relay_id: str, label: str) -> str:
        return f'{label}:{relay_id}:{uuid4().hex}'

    def build_prepare(self, order: RelayOrder) -> tuple[str, PrepareMessage]:
        message_id = order.prepare_id or self.next_message_id(order.relay_id, 'prepare')
        message = PrepareMessage(
            message_id=message_id, relay_id=order.relay_id, recording_id=order.recording_id,
            take_id=order.take_id, microphone_id=order.microphone_id, old_owner=order.old_owner,
            new_owner=order.new_owner, candidate_beats=order.candidate_beats,
        )
        if order.prepare_id is None:
            self.save_prepare(order.relay_id, message_id)
        return message_id, message

    def build_dispatch(self, order: RelayOrder) -> tuple[str, DispatchMessage]:
        message_id = order.dispatch_id or self.next_message_id(order.relay_id, 'dispatch')
        message = DispatchMessage(
            message_id=message_id, relay_id=order.relay_id, recording_id=order.recording_id,
            take_id=order.take_id, microphone_id=order.microphone_id, old_owner=order.old_owner,
            new_owner=order.new_owner, candidate_beats=order.candidate_beats,
            prepare_id=order.prepare_id,
        )
        if order.dispatch_id is None:
            self.save_dispatch(order.relay_id, message_id)
        return message_id, message

    def own_decision(self, order: RelayOrder, first_new_beat: int) -> DecisionMessage:
        return DecisionMessage(
            decision_id=order.decision_id or self.next_message_id(order.relay_id, 'decision'),
            relay_id=order.relay_id, take_id=order.take_id, microphone_id=order.microphone_id,
            old_owner=order.old_owner, new_owner=order.new_owner,
            first_new_beat=first_new_beat, decided_by='source',
        )

    def validate_ack(self, order: RelayOrder, ack: AckMessage) -> None:
        if ack.relay_id != order.relay_id or ack.prepare_id != order.prepare_id:
            raise ValueError('ack does not match the prepared handover note')

    @staticmethod
    def same_decision(left: dict, right: dict) -> bool:
        return canonical_bytes(left) == canonical_bytes(right)
