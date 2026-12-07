from dataclasses import dataclass
import json
import sqlite3

from production.monitor_mix import prepare_monitor_material
from production.package_format import PackageEnvelope, canonical_package_bytes, decode_envelope, encode_envelope
from production.program import mix_program
from record.freeze import freeze_take, read_source_context
from record.timeline import BeatRange
from relay.protocol import RELAY_MONITOR_KIND
from relay.source_store import SourceRelayBook
from session.opening import read_recording_binding
from session.roster import require_name


@dataclass(frozen=True)
class IssuedPackage:
    status: str
    package: dict | None = None


class PackageBook:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def setup(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS packages (
                package_id TEXT PRIMARY KEY,
                segment_id TEXT NOT NULL REFERENCES frozen_takes(segment_id),
                kind TEXT NOT NULL CHECK (kind IN ('program', 'monitor', 'relay_monitor')),
                payload BLOB NOT NULL,
                UNIQUE (segment_id, kind)
            )
        ''')

    def get(self, package_id: str) -> PackageEnvelope | None:
        row = self.db.execute('SELECT payload FROM packages WHERE package_id = ?', (package_id,)).fetchone()
        return decode_envelope(json.loads(row[0])) if row is not None else None

    def save(self, envelope: PackageEnvelope) -> None:
        self.db.execute('INSERT INTO packages (package_id, segment_id, kind, payload) VALUES (?, ?, ?, ?)',
                        (envelope.package_id, envelope.segment_id, envelope.kind, canonical_package_bytes(envelope)))


def issue_package(db: sqlite3.Connection, *, recording_id: str, start_beat: int,
                  end_beat: int, kind: str) -> IssuedPackage:
    if kind not in ('monitor', 'program', RELAY_MONITOR_KIND):
        raise ValueError('issue kind must be monitor, relay_monitor or program')
    window = BeatRange(start_beat, end_beat)
    with db:
        db.execute('BEGIN IMMEDIATE')
        binding = read_recording_binding(db, recording_id)
        if kind == RELAY_MONITOR_KIND:
            if not binding.mic_relay or not SourceRelayBook(db).list_for_recording(recording_id):
                from relay.protocol import RelayConflict
                raise RelayConflict('relay monitor packages require a registered relay order')
        elif kind == 'monitor' and binding.mic_relay:
            from relay.protocol import RelayConflict
            raise RelayConflict('trial recordings only issue relay monitor packages for foldback')
        context = read_source_context(db, binding, window)
        if context is None:
            return IssuedPackage('waiting')
        take = freeze_take(db, binding, window)
        if take is None:
            return IssuedPackage('waiting')
        packages = PackageBook(db)
        package_id = f'{kind}:{take.segment_id}'
        prior = packages.get(package_id)
        if prior is not None:
            return IssuedPackage('ok', encode_envelope(prior))
        if kind == 'program':
            body = {'samples': list(mix_program(take, context).samples)}
        else:
            body = prepare_monitor_material(take, context).to_body()
        configuration = binding.configuration
        relay_kwargs = {'relay_id': None, 'microphone_id': None, 'old_owner': None,
                        'new_owner': None, 'candidate_beats': None}
        if kind == RELAY_MONITOR_KIND:
            order = SourceRelayBook(db).list_for_recording(recording_id)[0]
            relay_kwargs = {'relay_id': order.relay_id, 'microphone_id': order.microphone_id,
                            'old_owner': order.old_owner, 'new_owner': order.new_owner,
                            'candidate_beats': order.candidate_beats}
        envelope = PackageEnvelope(
            version=1, package_id=package_id, kind=kind, session_id=configuration.roster.session_id,
            recording_id=recording_id, take_id=binding.take_id, configuration_id=configuration.configuration_id,
            segment_id=take.segment_id, first_beat=binding.first_beat, start_beat=start_beat,
            end_beat=end_beat, listeners=configuration.roster.listeners, body=body, **relay_kwargs,
        )
        packages.save(envelope)
        return IssuedPackage('ok', encode_envelope(envelope))


def read_program_package(db: sqlite3.Connection, package_id: str) -> PackageEnvelope:
    require_name(package_id, 'package_id')
    package = PackageBook(db).get(package_id)
    if package is None:
        raise KeyError('unknown package_id')
    if package.kind != 'program':
        raise ValueError('finish requires a program package')
    return package
