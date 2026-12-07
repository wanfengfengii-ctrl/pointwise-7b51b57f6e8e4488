"""Foldback-station persistence for microphone-relay trial orders."""
from dataclasses import dataclass
import json
import sqlite3
from uuid import uuid4

from relay.protocol import (
    AckMessage,
    DecisionMessage,
    DispatchMessage,
    PrepareMessage,
)
from session.roster import require_name


@dataclass(frozen=True)
class MonitorRelayOrder:
    relay_id: str
    recording_id: str
    take_id: str
    microphone_id: str
    old_owner: str
    new_owner: str
    candidate_beats: tuple[int, int]
    prepare_id: str | None
    prepare_payload: dict | None
    ack_id: str | None
    dispatch_id: str | None
    dispatch_payload: dict | None
    decision_id: str | None
    decision: dict | None
    decided_by: str | None


class MonitorRelayBook:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def setup(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS monitor_relays (
                relay_id TEXT PRIMARY KEY,
                recording_id TEXT NOT NULL,
                take_id TEXT NOT NULL,
                microphone_id TEXT NOT NULL,
                old_owner TEXT NOT NULL,
                new_owner TEXT NOT NULL,
                candidate_beats TEXT NOT NULL,
                prepare_id TEXT,
                prepare_payload TEXT,
                ack_id TEXT,
                dispatch_id TEXT,
                dispatch_payload TEXT,
                decision_id TEXT,
                decision TEXT,
                decided_by TEXT
            )
        ''')

    @staticmethod
    def _row(row: tuple) -> MonitorRelayOrder:
        (relay_id, recording_id, take_id, microphone_id, old_owner, new_owner, beats,
         prepare_id, prepare_payload, ack_id, dispatch_id, dispatch_payload,
         decision_id, decision, decided_by) = row
        return MonitorRelayOrder(
            relay_id, recording_id, take_id, microphone_id, old_owner, new_owner,
            tuple(json.loads(beats)), prepare_id,
            json.loads(prepare_payload) if prepare_payload is not None else None, ack_id,
            dispatch_id, json.loads(dispatch_payload) if dispatch_payload is not None else None,
            decision_id, json.loads(decision) if decision is not None else None, decided_by)

    def get(self, relay_id: str) -> MonitorRelayOrder | None:
        require_name(relay_id, 'relay_id')
        row = self.db.execute('SELECT * FROM monitor_relays WHERE relay_id = ?', (relay_id,)).fetchone()
        return self._row(row) if row is not None else None

    def get_for_take(self, take_id: str) -> MonitorRelayOrder | None:
        row = self.db.execute('SELECT * FROM monitor_relays WHERE take_id = ?', (take_id,)).fetchone()
        return self._row(row) if row is not None else None

    def _create_from(self, relay_id: str, *, recording_id: str, take_id: str, microphone_id: str,
                     old_owner: str, new_owner: str, candidate_beats: tuple[int, int]) -> None:
        self.db.execute('''
            INSERT INTO monitor_relays (relay_id, recording_id, take_id, microphone_id, old_owner,
                                        new_owner, candidate_beats)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (relay_id, recording_id, take_id, microphone_id, old_owner, new_owner,
              json.dumps(list(candidate_beats))))

    def _check_order(self, order: MonitorRelayOrder, *, recording_id: str, take_id: str,
                     microphone_id: str, old_owner: str, new_owner: str,
                     candidate_beats: tuple[int, int]) -> None:
        expected = (order.recording_id, order.take_id, order.microphone_id,
                    order.old_owner, order.new_owner, order.candidate_beats)
        actual = (recording_id, take_id, microphone_id, old_owner, new_owner, candidate_beats)
        if actual != expected:
            raise ValueError('relay message does not match the registered order')

    def accept_prepare(self, message: PrepareMessage) -> tuple[MonitorRelayOrder, AckMessage]:
        order = self.get(message.relay_id)
        if order is None:
            self._create_from(
                message.relay_id, recording_id=message.recording_id, take_id=message.take_id,
                microphone_id=message.microphone_id, old_owner=message.old_owner,
                new_owner=message.new_owner, candidate_beats=message.candidate_beats)
            order = self.get(message.relay_id)
        else:
            self._check_order(order, recording_id=message.recording_id, take_id=message.take_id,
                             microphone_id=message.microphone_id, old_owner=message.old_owner,
                             new_owner=message.new_owner, candidate_beats=message.candidate_beats)
            if order.prepare_id is not None and order.prepare_id != message.message_id:
                raise ValueError('a different prepare note already exists for this relay')
        if order.prepare_id is None:
            self.db.execute('''
                UPDATE monitor_relays SET prepare_id = ?, prepare_payload = ? WHERE relay_id = ?
            ''', (message.message_id, json.dumps(message.to_dict(), ensure_ascii=False), message.relay_id))
            order = self.get(message.relay_id)
        ack_id = order.ack_id or f'ack:{message.relay_id}:{uuid4().hex}'
        if order.ack_id is None:
            self.db.execute('UPDATE monitor_relays SET ack_id = ? WHERE relay_id = ?',
                            (ack_id, message.relay_id))
        return self.get(message.relay_id), AckMessage(ack_id, message.relay_id, message.message_id)

    def accept_dispatch(self, message: DispatchMessage) -> MonitorRelayOrder:
        order = self.get(message.relay_id)
        if order is None:
            self._create_from(
                message.relay_id, recording_id=message.recording_id, take_id=message.take_id,
                microphone_id=message.microphone_id, old_owner=message.old_owner,
                new_owner=message.new_owner, candidate_beats=message.candidate_beats)
            order = self.get(message.relay_id)
        else:
            self._check_order(order, recording_id=message.recording_id, take_id=message.take_id,
                             microphone_id=message.microphone_id, old_owner=message.old_owner,
                             new_owner=message.new_owner, candidate_beats=message.candidate_beats)
            if order.dispatch_id is not None and order.dispatch_id != message.message_id:
                raise ValueError('a different dispatch note already exists for this relay')
        if order.dispatch_id is None:
            self.db.execute('''
                UPDATE monitor_relays SET dispatch_id = ?, dispatch_payload = ? WHERE relay_id = ?
            ''', (message.message_id, json.dumps(message.to_dict(), ensure_ascii=False), message.relay_id))
        return self.get(message.relay_id)

    def own_decision(self, order: MonitorRelayOrder, first_new_beat: int) -> DecisionMessage:
        return DecisionMessage(
            decision_id=order.decision_id or f'decision:{order.relay_id}:{uuid4().hex}',
            relay_id=order.relay_id, take_id=order.take_id, microphone_id=order.microphone_id,
            old_owner=order.old_owner, new_owner=order.new_owner,
            first_new_beat=first_new_beat, decided_by='monitor',
        )

    def save_decision(self, decision: DecisionMessage) -> None:
        self.db.execute('''
            UPDATE monitor_relays SET decision_id = ?, decision = ?, decided_by = ? WHERE relay_id = ?
        ''', (decision.decision_id, json.dumps(decision.as_decision(), ensure_ascii=False),
              decision.decided_by, decision.relay_id))
