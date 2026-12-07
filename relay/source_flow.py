"""Studio-side ``POST /mic-relay`` workflow and relay progress queries."""
import sqlite3

from relay.ledger import RelayRequestBook
from relay.protocol import (
    DECIDED_BY_MONITOR,
    AckMessage,
    DecisionMessage,
    RelayConflict,
    RelayPending,
    require_beat_choice,
    require_candidate_beats,
)
from relay.source_store import SourceRelayBook
from session.microphones import MicrophoneUse
from session.opening import read_recording_binding
from session.roster import require_name

POLICY_DISPATCH = 'dispatch'
POLICY_PREPARED = 'prepared'
POLICIES = (POLICY_DISPATCH, POLICY_PREPARED)


def _params(action: str, relay_id: str, arguments: dict) -> dict:
    skip = {'action', 'relay_id', 'request_id'}
    params = {key: value for key, value in sorted(arguments.items()) if key not in skip}
    if action == 'dispatch':
        params.setdefault('ack', None)
    return {'action': action, 'relay_id': relay_id, **params}


def _replay_or_conflict(ledger: RelayRequestBook, *, relay_id: str, request_id: str,
                        action: str, params: dict):
    prior = ledger.find(relay_id, request_id)
    if prior is None:
        return None
    if prior.action == action and prior.params == params:
        if prior.status == 'waiting':
            raise RelayPending(prior.response)
        return prior.response
    raise RelayConflict('request_id is already used with different parameters')


def _require_order(book: SourceRelayBook, relay_id: str):
    order = book.get(relay_id)
    if order is None:
        raise KeyError('unknown relay_id')
    return order


def _validate_registration(db: sqlite3.Connection, *, recording_id: str, microphone_id: str,
                           old_owner: str, new_owner: str, candidate_beats: list):
    require_name(recording_id, 'recording_id')
    require_name(microphone_id, 'microphone_id')
    require_name(old_owner, 'old_owner')
    require_name(new_owner, 'new_owner')
    binding = read_recording_binding(db, recording_id)
    if not getattr(binding, 'mic_relay', False):
        raise RelayConflict('recording is not flagged for a microphone relay trial')
    roster = binding.configuration.roster
    if old_owner == new_owner or old_owner not in roster.listeners or new_owner not in roster.listeners:
        raise RelayConflict('both owners must be distinct frozen listeners')
    microphone = next((mic for mic in binding.configuration.microphones
                       if mic.microphone_id == microphone_id), None)
    if microphone is None or microphone.use != MicrophoneUse.INTERRUPTION:
        raise RelayConflict('microphone_id must be a registered interruption microphone')
    if microphone.owner != old_owner:
        raise RelayConflict('old_owner must own the interruption microphone in the frozen configuration')
    beats = require_candidate_beats(candidate_beats, binding.first_beat)
    return binding, beats


def _register(db: sqlite3.Connection, *, relay_id: str,
              recording_id: str, microphone_id: str, old_owner: str, new_owner: str,
              candidate_beats: list) -> dict:
    binding, beats = _validate_registration(
        db, recording_id=recording_id, microphone_id=microphone_id,
        old_owner=old_owner, new_owner=new_owner, candidate_beats=candidate_beats)
    book = SourceRelayBook(db)
    existing = book.get(relay_id)
    if existing is not None:
        same = (existing.recording_id == recording_id and existing.microphone_id == microphone_id
                and existing.old_owner == old_owner and existing.new_owner == new_owner
                and existing.candidate_beats == beats)
        if not same:
            raise RelayConflict('relay_id is already registered with different parameters')
        return {'status': 'ok', 'relay_id': relay_id}
    if book.list_for_recording(recording_id):
        raise RelayConflict('the recording already has a relay order')
    book.create(relay_id=relay_id, recording_id=recording_id, take_id=binding.take_id,
                microphone_id=microphone_id, old_owner=old_owner, new_owner=new_owner,
                candidate_beats=beats)
    return {'status': 'ok', 'relay_id': relay_id}


def _prepare(book: SourceRelayBook, order) -> dict:
    if order.dispatch_id is not None:
        raise RelayConflict('the dispatchable handover note was already signed out')
    if order.decision_id is not None:
        raise RelayConflict('the relay beat was already decided')
    _, message = book.build_prepare(order)
    return {'status': 'ok', 'message': message.to_dict()}


def _dispatch(book: SourceRelayBook, order, policy: str, ack: object) -> dict:
    if order.decision_id is not None:
        raise RelayConflict('the relay beat was already decided')
    if order.dispatch_id is not None:
        if policy == POLICY_DISPATCH and ack is not None:
            raise RelayConflict('dispatch policy signs out the first handover note without an ack')
        _, message = book.build_dispatch(order)
        return {'status': 'ok', 'message': message.to_dict()}
    if policy == POLICY_DISPATCH and ack is not None:
        raise RelayConflict('dispatch policy signs out the first handover note without an ack')
    if policy == POLICY_PREPARED:
        if order.prepare_id is None:
            raise RelayConflict('prepare the handover note before dispatching it')
        if ack is None:
            raise RelayPending({'status': 'waiting', 'relay_id': order.relay_id})
        ack_message = AckMessage.from_dict(ack)
        book.validate_ack(order, ack_message)
    _, message = book.build_dispatch(order)
    return {'status': 'ok', 'message': message.to_dict()}


def _source_decide(db: sqlite3.Connection, book: SourceRelayBook, order, first_new_beat: int) -> dict:
    if order.dispatch_id is not None:
        raise RelayConflict('the dispatchable note is out; only the foldback station may decide first')
    require_beat_choice(first_new_beat, order.candidate_beats)
    if order.decision_id is not None:
        raise RelayConflict('the relay beat was already decided')
    decision = book.own_decision(order, first_new_beat)
    book.save_decision(order.relay_id, decision)
    return {'status': 'ok', 'decision': decision.as_decision()}


def _source_reconcile(book: SourceRelayBook, order, decision: dict) -> dict:
    message = DecisionMessage.from_dict(decision)
    if message.decided_by != DECIDED_BY_MONITOR:
        raise RelayConflict('the studio only reconciles decisions made by the foldback station')
    if (message.relay_id, message.take_id, message.microphone_id,
            message.old_owner, message.new_owner) != (
            order.relay_id, order.take_id, order.microphone_id, order.old_owner, order.new_owner):
        raise RelayConflict('decision does not match the relay order')
    require_beat_choice(message.first_new_beat, order.candidate_beats)
    if order.decision_id is not None:
        if not SourceRelayBook.same_decision(message.as_decision(), order.decision):
            raise RelayConflict('a different relay beat was already decided')
        return {'status': 'ok', 'decision': order.decision}
    book.save_decision(order.relay_id, message)
    return {'status': 'ok', 'decision': message.as_decision()}



def handle_source_relay(db: sqlite3.Connection, policy: str, *, action: str, relay_id: str,
                        request_id: str, **arguments) -> dict:
    if policy not in POLICIES:
        raise ValueError('unknown relay policy')
    require_name(relay_id, 'relay_id')
    require_name(request_id, 'request_id')
    allowed = {
        'register': ({'recording_id', 'microphone_id', 'old_owner', 'new_owner', 'candidate_beats'},
                     frozenset()),
        'prepare': (set(), frozenset()),
        'dispatch': ({'ack'}, frozenset()),
        'decide': ({'first_new_beat'}, frozenset()),
        'reconcile': ({'decision'}, frozenset()),
    }
    fields, optional = allowed.get(action, (None, None))
    if fields is None:
        raise ValueError('unsupported relay action on the studio service')
    if not fields.issuperset(arguments) or not set(arguments).issubset(fields | optional):
        raise ValueError('unexpected fields for the relay action')
    params = _params(action, relay_id, arguments)
    with db:
        db.execute('BEGIN IMMEDIATE')
        ledger = RelayRequestBook(db)
        book = SourceRelayBook(db)
        if action != 'register':
            order = _require_order(book, relay_id)
        replayed = _replay_or_conflict(ledger, relay_id=relay_id, request_id=request_id,
                                        action=action, params=params)
        if replayed is not None:
            return replayed
        if action == 'register':
            response = _register(db, relay_id=relay_id, **arguments)
        else:
            if action == 'prepare':
                response = _prepare(book, order)
            elif action == 'dispatch':
                try:
                    response = _dispatch(book, order, policy, arguments.get('ack'))
                except RelayPending as pending:
                    ledger.save(relay_id=relay_id, request_id=request_id, action=action,
                                params=params, status='waiting', response=pending.payload)
                    db.commit()
                    raise
            elif action == 'decide':
                response = _source_decide(db, book, order, arguments['first_new_beat'])
            else:
                response = _source_reconcile(book, order, arguments['decision'])
        ledger.save(relay_id=relay_id, request_id=request_id, action=action, params=params,
                    status=response['status'], response=response)
        return response


def source_progress(db: sqlite3.Connection, *, relay_id: str) -> dict:
    order = _require_order(SourceRelayBook(db), relay_id)
    can_decide = (order.dispatch_id is None and order.decision_id is None)
    result = {'relay_id': relay_id, 'can_decide': can_decide}
    if order.decision is not None:
        result['decision'] = order.decision
    return result


def relay_policy(policy: str) -> dict:
    if policy not in POLICIES:
        raise ValueError('unknown relay policy')
    return {'policy': policy}
