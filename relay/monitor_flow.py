"""Foldback-station ``POST /mic-relay`` workflow and relay progress queries."""
from relay.ledger import RelayRequestBook
from relay.monitor_store import MonitorRelayBook
from relay.protocol import (
    DECIDED_BY_SOURCE,
    DecisionMessage,
    DispatchMessage,
    PrepareMessage,
    RelayConflict,
    RelayPending,
    canonical_bytes,
    require_beat_choice,
)
from session.roster import require_name


def _params(action: str, relay_id: str, arguments: dict) -> dict:
    skip = {'action', 'relay_id', 'request_id'}
    return {'action': action, 'relay_id': relay_id,
            **{key: value for key, value in sorted(arguments.items()) if key not in skip}}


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


def _require_order(book: MonitorRelayBook, relay_id: str):
    order = book.get(relay_id)
    if order is None:
        raise KeyError('unknown relay_id')
    return order


def _accept(book: MonitorRelayBook, message_data: dict) -> dict:
    try:
        prepare = PrepareMessage.from_dict(message_data)
    except ValueError:
        prepare = None
    if prepare is not None:
        _, ack = book.accept_prepare(prepare)
        return {'status': 'ok', 'ack': ack.to_dict()}
    dispatch = DispatchMessage.from_dict(message_data)
    book.accept_dispatch(dispatch)
    return {'status': 'ok', 'message': dispatch.to_dict()}


def _monitor_decide(book: MonitorRelayBook, order, first_new_beat: int) -> dict:
    if order.dispatch_id is None:
        raise RelayConflict('the foldback station needs the dispatchable note before deciding')
    require_beat_choice(first_new_beat, order.candidate_beats)
    if order.decision_id is not None:
        raise RelayConflict('the relay beat was already decided')
    decision = book.own_decision(order, first_new_beat)
    book.save_decision(decision)
    return {'status': 'ok', 'decision': decision.as_decision()}


def _monitor_reconcile(book: MonitorRelayBook, order, decision: dict) -> dict:
    message = DecisionMessage.from_dict(decision)
    if message.decided_by != DECIDED_BY_SOURCE:
        raise RelayConflict('the foldback station only reconciles decisions made by the studio')
    if (message.relay_id, message.take_id, message.microphone_id,
            message.old_owner, message.new_owner) != (
            order.relay_id, order.take_id, order.microphone_id, order.old_owner, order.new_owner):
        raise RelayConflict('decision does not match the relay order')
    require_beat_choice(message.first_new_beat, order.candidate_beats)
    if order.decision_id is not None:
        if not _same_decision(message.as_decision(), order.decision):
            raise RelayConflict('a different relay beat was already decided')
        return {'status': 'ok', 'decision': order.decision}
    book.save_decision(message)
    return {'status': 'ok', 'decision': message.as_decision()}


def _same_decision(left: dict, right: dict) -> bool:
    return canonical_bytes(left) == canonical_bytes(right)


def handle_monitor_relay(db, *, action: str, relay_id: str,
                         request_id: str, **arguments) -> dict:
    require_name(relay_id, 'relay_id')
    require_name(request_id, 'request_id')
    allowed = {'accept': {'message'}, 'decide': {'first_new_beat'}, 'reconcile': {'decision'}}
    fields = allowed.get(action)
    if fields is None:
        raise ValueError('unsupported relay action on the foldback service')
    if set(arguments) != fields:
        raise ValueError('unexpected fields for the relay action')
    params = _params(action, relay_id, arguments)
    with db:
        db.execute('BEGIN IMMEDIATE')
        ledger = RelayRequestBook(db)
        replayed = _replay_or_conflict(ledger, relay_id=relay_id, request_id=request_id,
                                        action=action, params=params)
        if replayed is not None:
            return replayed
        book = MonitorRelayBook(db)
        if action == 'accept':
            response = _accept(book, arguments['message'])
        else:
            order = _require_order(book, relay_id)
            if action == 'decide':
                response = _monitor_decide(book, order, arguments['first_new_beat'])
            else:
                response = _monitor_reconcile(book, order, arguments['decision'])
        ledger.save(relay_id=relay_id, request_id=request_id, action=action, params=params,
                    status=response['status'], response=response)
        return response


def monitor_progress(db, *, relay_id: str) -> dict:
    order = _require_order(MonitorRelayBook(db), relay_id)
    can_decide = (order.dispatch_id is not None and order.decision_id is None)
    result = {'relay_id': relay_id, 'can_decide': can_decide}
    if order.decision is not None:
        result['decision'] = order.decision
    return result
