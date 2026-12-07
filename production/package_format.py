from dataclasses import asdict, dataclass
import json


@dataclass(frozen=True)
class PackageEnvelope:
    version: int
    package_id: str
    kind: str
    session_id: str
    recording_id: str
    take_id: str
    configuration_id: str
    segment_id: str
    first_beat: int
    start_beat: int
    end_beat: int
    listeners: tuple[str, ...]
    body: dict
    relay_id: str | None = None
    microphone_id: str | None = None
    old_owner: str | None = None
    new_owner: str | None = None
    candidate_beats: tuple[int, ...] | None = None

    @property
    def recording_signature(self) -> tuple:
        return self.session_id, self.recording_id, self.take_id, self.configuration_id, self.first_beat, self.listeners

    @property
    def relay_family(self) -> bool:
        return self.kind == 'relay_monitor'


def canonical_package_bytes(package: PackageEnvelope | dict) -> bytes:
    data = asdict(package) if isinstance(package, PackageEnvelope) else package
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def encode_envelope(envelope: PackageEnvelope) -> dict:
    data = json.loads(canonical_package_bytes(envelope))
    if envelope.kind != 'relay_monitor':
        for field in ('relay_id', 'microphone_id', 'old_owner', 'new_owner', 'candidate_beats'):
            data.pop(field, None)
    return data


def _identifier(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def decode_envelope(data: object) -> PackageEnvelope:
    all_fields = set(PackageEnvelope.__dataclass_fields__)
    optional = {field for field in all_fields
                if PackageEnvelope.__dataclass_fields__[field].default is None}
    base_fields = all_fields - optional
    if not isinstance(data, dict) or not base_fields.issubset(data.keys()) \
            or not set(data.keys()).issubset(all_fields):
        raise ValueError('invalid package fields')
    data = {field: data.get(field) for field in all_fields}
    if type(data['version']) is not int or data['version'] != 1 or data['kind'] not in ('monitor', 'program', 'relay_monitor'):
        raise ValueError('unsupported package version or kind')
    identifiers = ('package_id', 'session_id', 'recording_id', 'take_id', 'configuration_id', 'segment_id')
    if not all(_identifier(data[field]) for field in identifiers):
        raise ValueError('invalid package identity')
    first, start, end = (data[field] for field in ('first_beat', 'start_beat', 'end_beat'))
    if any(type(beat) is not int for beat in (first, start, end)) or not 1 <= first <= start <= end < 2**63:
        raise ValueError('invalid package beat range')
    listeners = data['listeners']
    if not isinstance(listeners, list) or not listeners or not all(map(_identifier, listeners)):
        raise ValueError('invalid package listener roster')
    if len(listeners) != len(set(listeners)) or not isinstance(data['body'], dict):
        raise ValueError('invalid package roster or body')
    relay_fields = ('relay_id', 'microphone_id', 'old_owner', 'new_owner')
    relay_values = tuple(data[field] for field in relay_fields)
    candidate_beats = data['candidate_beats']
    if data['kind'] == 'relay_monitor':
        if not all(_identifier(value) for value in relay_values):
            raise ValueError('relay monitor package needs its relay order identity')
        if (not isinstance(candidate_beats, list) or len(candidate_beats) != 2
                or any(type(beat) is not int or beat < 1 for beat in candidate_beats)):
            raise ValueError('relay monitor package needs two candidate beats')
        candidate_beats = tuple(candidate_beats)
    elif any(value is not None for value in relay_values) or candidate_beats is not None:
        raise ValueError('relay fields are reserved for relay monitor packages')
    canonical_package_bytes(data)
    return PackageEnvelope(**(data | {'listeners': tuple(listeners), 'candidate_beats': candidate_beats}))
