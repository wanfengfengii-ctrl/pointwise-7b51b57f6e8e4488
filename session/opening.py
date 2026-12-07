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
    mic_relay: bool = False


def setup_recordings(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS recordings (
            recording_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            recording_key TEXT NOT NULL,
            configuration_id TEXT NOT NULL,
            take_id TEXT NOT NULL UNIQUE,
            first_beat INTEGER NOT NULL CHECK (first_beat > 0),
            mic_relay INTEGER NOT NULL DEFAULT 0 CHECK (mic_relay IN (0, 1)),
            UNIQUE (session_id, recording_key)
        )
    ''')


def require_beat(value: object) -> int:
    if type(value) is not int or not 1 <= value < 2**63:
        raise ValueError('beat must be a positive SQLite integer')
    return value


def start_recording(db: sqlite3.Connection, *, configuration_id: str, recording_key: str,
                    first_beat: int = 1, mic_relay: bool = False) -> RecordingBinding | None:
    if type(mic_relay) is not bool:
        raise ValueError('mic_relay must be a boolean')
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
            SELECT recording_id, configuration_id, first_beat, mic_relay FROM recordings
            WHERE session_id = ? AND recording_key = ?
        ''', (session_id, recording_key)).fetchone()
        if prior is not None:
            if prior[1:] != (configuration_id, first_beat, int(mic_relay)):
                raise ConfigurationConflict('recording_key is already bound to different start parameters')
            return read_recording_binding(db, prior[0])
        configuration = configurations.freeze_confirmed(configuration_id)
        recording_id, take_id = f'R-{uuid4().hex}', f'T-{uuid4().hex}'
        db.execute('''
            INSERT INTO recordings (recording_id, session_id, recording_key, configuration_id, take_id,
                                    first_beat, mic_relay)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (recording_id, session_id, recording_key, configuration_id, take_id,
              first_beat, int(mic_relay)))
        return RecordingBinding(recording_id, recording_key, take_id, first_beat, configuration, mic_relay)


def read_recording_binding(db: sqlite3.Connection, recording_id: str) -> RecordingBinding:
    require_name(recording_id, 'recording_id')
    row = db.execute('''
        SELECT recording_key, take_id, first_beat, configuration_id, mic_relay
        FROM recordings WHERE recording_id = ?
    ''', (recording_id,)).fetchone()
    if row is None:
        raise KeyError('unknown recording_id')
    recording_key, take_id, first_beat, configuration_id, mic_relay = row
    configuration = ConfigurationBook(db).get(configuration_id)
    if configuration is None or not configuration.frozen:
        raise RuntimeError('recording lost its frozen configuration')
    return RecordingBinding(recording_id, recording_key, take_id, first_beat, configuration,
                            bool(mic_relay))
