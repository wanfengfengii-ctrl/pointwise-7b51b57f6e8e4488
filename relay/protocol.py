"""Shared vocabulary for the microphone-relay trial.

The studio (source) and the foldback station (monitor) keep separate SQLite
libraries.  Every handover artifact (prepared note, ack, dispatchable note and
decision receipt) is a plain JSON dict that is forwarded byte-for-byte between
the two services, so the canonical serializers live here.
"""
from dataclasses import asdict, dataclass
import json

from session.roster import require_name


RELAY_MONITOR_KIND = 'relay_monitor'
ORDINARY_MONITOR_KIND = 'monitor'
MONITOR_KINDS = (ORDINARY_MONITOR_KIND, RELAY_MONITOR_KIND)

DECIDED_BY_SOURCE = 'source'
DECIDED_BY_MONITOR = 'monitor'

PREPARE_TYPE = 'relay_prepare'
ACK_TYPE = 'relay_ack'
DISPATCH_TYPE = 'relay_dispatch'
DECISION_TYPE = 'relay_decision'


class RelayConflict(Exception):
    """A relay request is well formed but loses the business-state conflict."""


class RelayPending(Exception):
    """HTTP 202: the request needs remote material before it can finish."""

    def __init__(self, payload: dict):
        super().__init__(payload.get('status', 'waiting'))
        self.payload = payload


def canonical_bytes(data: dict) -> bytes:
    return json.dumps(data, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode('utf-8')


def require_identifier(value: object, field: str) -> str:
    return require_name(value, field)


def require_bool(value: object, field: str) -> bool:
    if type(value) is not bool:
        raise ValueError(f'{field} must be a boolean')
    return value


def require_candidate_beats(value: object, first_beat: int) -> tuple[int, int]:
    if not isinstance(value, list) or len(value) != 2 or any(type(beat) is not int for beat in value):
        raise ValueError('candidate_beats must be two positive integer beats')
    left, right = value
    if not (first_beat <= left < 2**63 and first_beat <= right < 2**63):
        raise ValueError('candidate beats must belong to the recording')
    if right - left != 1:
        raise ValueError('candidate beats must be adjacent')
    return left, right


def require_beat_choice(value: object, candidates: tuple[int, int], field: str = 'first_new_beat') -> int:
    if type(value) is not int or value not in candidates:
        raise RelayConflict(f'{field} must be one of the registered candidate beats')
    return value


def _as_message(data: object, message_type: str) -> dict:
    if not isinstance(data, dict) or data.get('type') != message_type:
        raise ValueError(f'expected a {message_type} message')
    return data


@dataclass(frozen=True)
class PrepareMessage:
    message_id: str
    relay_id: str
    recording_id: str
    take_id: str
    microphone_id: str
    old_owner: str
    new_owner: str
    candidate_beats: tuple[int, int]
    message_type: str = PREPARE_TYPE

    @classmethod
    def from_dict(cls, data: object) -> 'PrepareMessage':
        data = _as_message(data, PREPARE_TYPE)
        beats = data.get('candidate_beats')
        if not isinstance(beats, list) or len(beats) != 2 or any(type(beat) is not int for beat in beats):
            raise ValueError('prepare message needs two candidate beats')
        fields = ('message_id', 'relay_id', 'recording_id', 'take_id', 'microphone_id', 'old_owner', 'new_owner')
        values = {field: require_identifier(data.get(field), field) for field in fields}
        if data.keys() != set(fields) | {'candidate_beats', 'type'}:
            raise ValueError('prepare message has unexpected fields')
        return cls(candidate_beats=tuple(beats), **values)

    def to_dict(self) -> dict:
        data = asdict(self)
        data['type'] = data.pop('message_type')
        return data


@dataclass(frozen=True)
class AckMessage:
    message_id: str
    relay_id: str
    prepare_id: str
    message_type: str = ACK_TYPE

    @classmethod
    def from_dict(cls, data: object) -> 'AckMessage':
        data = _as_message(data, ACK_TYPE)
        fields = ('message_id', 'relay_id', 'prepare_id')
        if data.keys() != set(fields) | {'type'}:
            raise ValueError('ack message has unexpected fields')
        return cls(**{field: require_identifier(data.get(field), field) for field in fields})

    def to_dict(self) -> dict:
        data = asdict(self)
        data['type'] = data.pop('message_type')
        return data


@dataclass(frozen=True)
class DispatchMessage:
    message_id: str
    relay_id: str
    recording_id: str
    take_id: str
    microphone_id: str
    old_owner: str
    new_owner: str
    candidate_beats: tuple[int, int]
    prepare_id: str | None
    message_type: str = DISPATCH_TYPE

    @classmethod
    def from_dict(cls, data: object) -> 'DispatchMessage':
        data = _as_message(data, DISPATCH_TYPE)
        beats = data.get('candidate_beats')
        if not isinstance(beats, list) or len(beats) != 2 or any(type(beat) is not int for beat in beats):
            raise ValueError('dispatch message needs two candidate beats')
        fields = ('message_id', 'relay_id', 'recording_id', 'take_id', 'microphone_id', 'old_owner', 'new_owner')
        if data.keys() != set(fields) | {'candidate_beats', 'prepare_id', 'type'}:
            raise ValueError('dispatch message has unexpected fields')
        values = {field: require_identifier(data.get(field), field) for field in fields}
        prepare_id = data.get('prepare_id')
        if prepare_id is not None:
            prepare_id = require_identifier(prepare_id, 'prepare_id')
        return cls(candidate_beats=tuple(beats), prepare_id=prepare_id, **values)

    def to_dict(self) -> dict:
        data = asdict(self)
        data['type'] = data.pop('message_type')
        return data


@dataclass(frozen=True)
class DecisionMessage:
    decision_id: str
    relay_id: str
    take_id: str
    microphone_id: str
    old_owner: str
    new_owner: str
    first_new_beat: int
    decided_by: str
    message_type: str = DECISION_TYPE

    @classmethod
    def from_dict(cls, data: object) -> 'DecisionMessage':
        data = _as_message(data, DECISION_TYPE)
        fields = ('decision_id', 'relay_id', 'take_id', 'microphone_id', 'old_owner', 'new_owner', 'decided_by')
        if data.keys() != set(fields) | {'first_new_beat', 'type'}:
            raise ValueError('decision message has unexpected fields')
        values = {field: require_identifier(data.get(field), field) for field in fields}
        if values['decided_by'] not in (DECIDED_BY_SOURCE, DECIDED_BY_MONITOR):
            raise ValueError('decided_by must be source or monitor')
        beat = data.get('first_new_beat')
        if type(beat) is not int or beat < 1:
            raise ValueError('first_new_beat must be a positive integer')
        return cls(first_new_beat=beat, **values)

    def to_dict(self) -> dict:
        data = asdict(self)
        data['type'] = data.pop('message_type')
        return data

    def as_decision(self) -> dict:
        data = {key: value for key, value in asdict(self).items() if key != 'message_type'}
        data['type'] = DECISION_TYPE
        return data
