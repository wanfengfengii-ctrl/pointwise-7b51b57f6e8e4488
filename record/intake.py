from dataclasses import dataclass
import sqlite3

from record.silence import build_silent_entry
from record.takes import BeatEntry, TakeBook
from record.timeline import continuous_watermark
from session.opening import RecordingBinding, read_recording_binding, require_beat
from session.roster import require_name


_MISSING = object()


@dataclass(frozen=True)
class RecordResult:
    status: str
    entry: BeatEntry | None = None
    watermark: int | None = None


def _check_cell(binding: RecordingBinding, beat: int, microphone_id: str) -> None:
    require_beat(beat)
    require_name(microphone_id, 'microphone_id')
    if beat < binding.first_beat:
        raise ValueError('beat precedes the recording')
    if all(mic.microphone_id != microphone_id for mic in binding.configuration.microphones):
        raise ValueError('microphone is outside the frozen recording configuration')


def submit_record(db: sqlite3.Connection, *, recording_id: str, beat: int, microphone_id: str,
                  sample: object = _MISSING, silence: object = _MISSING) -> RecordResult:
    if silence is True and sample is _MISSING:
        entry = build_silent_entry(recording_id, beat, microphone_id)
    elif silence is _MISSING and type(sample) is int:
        entry = BeatEntry(recording_id, beat, microphone_id, 'sample', sample)
    else:
        raise ValueError('provide an integer sample or silence:true')
    with db:
        db.execute('BEGIN IMMEDIATE')
        binding = read_recording_binding(db, recording_id)
        _check_cell(binding, beat, microphone_id)
        book = TakeBook(db)
        status, original = book.insert_entry(entry)
        return RecordResult(status, original, continuous_watermark(book, binding))


def read_record(db: sqlite3.Connection, *, recording_id: str, beat: int, microphone_id: str) -> RecordResult:
    binding = read_recording_binding(db, recording_id)
    _check_cell(binding, beat, microphone_id)
    entry = TakeBook(db).get_entry(recording_id, beat, microphone_id)
    return RecordResult('ok' if entry is not None else 'missing', entry)
