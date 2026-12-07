from dataclasses import dataclass
import sqlite3
from uuid import uuid4

from session.configurations import Configuration, ConfigurationBook, ConfigurationConflict
from session.roster import require_name


@dataclass(frozen=True)
class RecordingBinding:
    recording_id: str
    recording_key: str
    take_id: str
    first_beat: int
    configuration: Configuration


def setup_recordings(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS recordings (
            recording_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            recording_key TEXT NOT NULL,
            configuration_id TEXT NOT NULL,
            take_id TEXT NOT NULL UNIQUE,
            first_beat INTEGER NOT NULL CHECK (first_beat > 0),
            UNIQUE (session_id, recording_key)
        )
    ''')


def require_beat(value: object) -> int:
    if type(value) is not int or not 1 <= value < 2**63:
        raise ValueError('beat must be a positive SQLite integer')
    return value


def start_recording(db: sqlite3.Connection, *, configuration_id: str, recording_key: str,
                    first_beat: int = 1) -> RecordingBinding | None:
    require_name(configuration_id, 'configuration_id')
    require_name(recording_key, 'recording_key')
    require_beat(first_beat)
    configurations = ConfigurationBook(db)
    with db:
        db.execute('BEGIN IMMEDIATE')
        configuration = configurations.get(configuration_id)
        if configuration is None:
            return None
        session_id = configuration.roster.session_id
        prior = db.execute('''
            SELECT recording_id, configuration_id, first_beat FROM recordings
            WHERE session_id = ? AND recording_key = ?
        ''', (session_id, recording_key)).fetchone()
        if prior is not None:
            if prior[1:] != (configuration_id, first_beat):
                raise ConfigurationConflict('recording_key is already bound to different start parameters')
            return read_recording_binding(db, prior[0])
        configuration = configurations.freeze_confirmed(configuration_id)
        recording_id, take_id = f'R-{uuid4().hex}', f'T-{uuid4().hex}'
        db.execute('''
            INSERT INTO recordings (recording_id, session_id, recording_key, configuration_id, take_id, first_beat)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (recording_id, session_id, recording_key, configuration_id, take_id, first_beat))
        return RecordingBinding(recording_id, recording_key, take_id, first_beat, configuration)


def read_recording_binding(db: sqlite3.Connection, recording_id: str) -> RecordingBinding:
    require_name(recording_id, 'recording_id')
    row = db.execute('''
        SELECT recording_key, take_id, first_beat, configuration_id FROM recordings WHERE recording_id = ?
    ''', (recording_id,)).fetchone()
    if row is None:
        raise KeyError('unknown recording_id')
    recording_key, take_id, first_beat, configuration_id = row
    configuration = ConfigurationBook(db).get(configuration_id)
    if configuration is None or not configuration.frozen:
        raise RuntimeError('recording lost its frozen configuration')
    return RecordingBinding(recording_id, recording_key, take_id, first_beat, configuration)
