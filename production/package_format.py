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

    @property
    def recording_signature(self) -> tuple:
        return self.session_id, self.recording_id, self.take_id, self.configuration_id, self.first_beat, self.listeners


def canonical_package_bytes(package: PackageEnvelope | dict) -> bytes:
    data = asdict(package) if isinstance(package, PackageEnvelope) else package
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def encode_envelope(envelope: PackageEnvelope) -> dict:
    return json.loads(canonical_package_bytes(envelope))


def _identifier(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def decode_envelope(data: object) -> PackageEnvelope:
    if not isinstance(data, dict) or data.keys() != PackageEnvelope.__dataclass_fields__.keys():
        raise ValueError('invalid package fields')
    if type(data['version']) is not int or data['version'] != 1 or data['kind'] not in ('monitor', 'program'):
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
    canonical_package_bytes(data)
    return PackageEnvelope(**(data | {'listeners': tuple(listeners)}))
