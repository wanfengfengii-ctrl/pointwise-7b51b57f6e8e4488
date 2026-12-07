from dataclasses import asdict, dataclass
import json
import sqlite3

from record.takes import BeatEntry, TakeBook
from record.timeline import BeatRange, missing_cells
from session.microphones import MicrophoneUse
from session.opening import RecordingBinding, read_recording_binding
from session.roster import require_name


@dataclass(frozen=True)
class FrozenTake:
    segment_id: str
    binding: RecordingBinding
    window: BeatRange
    entries: tuple[BeatEntry, ...]


def setup_frozen_takes(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS frozen_takes (
            segment_id TEXT PRIMARY KEY,
            recording_id TEXT NOT NULL REFERENCES recordings(recording_id),
            start_beat INTEGER NOT NULL,
            end_beat INTEGER NOT NULL,
            entries TEXT NOT NULL,
            UNIQUE (recording_id, start_beat, end_beat)
        )
    ''')


def read_frozen_take(db: sqlite3.Connection, segment_id: str) -> FrozenTake:
    require_name(segment_id, 'segment_id')
    row = db.execute('''
        SELECT recording_id, start_beat, end_beat, entries FROM frozen_takes WHERE segment_id = ?
    ''', (segment_id,)).fetchone()
    if row is None:
        raise KeyError('unknown segment_id')
    recording_id, start, end, entries = row
    return FrozenTake(segment_id, read_recording_binding(db, recording_id), BeatRange(start, end),
                      tuple(BeatEntry(**entry) for entry in json.loads(entries)))


def freeze_take(db: sqlite3.Connection, binding: RecordingBinding, window: BeatRange) -> FrozenTake | None:
    if window.start_beat < binding.first_beat:
        raise ValueError('window precedes the recording')
    segment_id = f'{binding.take_id}:{window.start_beat}-{window.end_beat}'
    if db.execute('SELECT 1 FROM frozen_takes WHERE segment_id = ?', (segment_id,)).fetchone():
        return read_frozen_take(db, segment_id)
    entries = TakeBook(db).read_entries(binding.recording_id, window.start_beat, window.end_beat)
    if missing_cells(window, (mic.microphone_id for mic in binding.configuration.microphones), entries):
        return None
    db.execute('''
        INSERT INTO frozen_takes (segment_id, recording_id, start_beat, end_beat, entries)
        VALUES (?, ?, ?, ?, ?)
    ''', (segment_id, binding.recording_id, window.start_beat, window.end_beat,
          json.dumps([asdict(entry) for entry in entries], ensure_ascii=False)))
    return FrozenTake(segment_id, binding, window, entries)


def read_source_context(db: sqlite3.Connection, binding: RecordingBinding,
                        window: BeatRange) -> tuple[BeatEntry, ...] | None:
    if window.start_beat < binding.first_beat:
        raise ValueError('window precedes the recording')
    if window.start_beat == binding.first_beat:
        return ()
    previous = window.start_beat - 1
    interruptions = {mic.microphone_id for mic in binding.configuration.microphones
                     if mic.use == MicrophoneUse.INTERRUPTION}
    entries = TakeBook(db).read_entries(binding.recording_id, previous, previous)
    if missing_cells(BeatRange(previous, previous), interruptions, entries):
        return None
    return tuple(entry for entry in entries if entry.microphone_id in interruptions)
