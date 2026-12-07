from dataclasses import dataclass
import sqlite3


@dataclass(frozen=True)
class BeatEntry:
    recording_id: str
    beat: int
    microphone_id: str
    kind: str
    sample: int | None


class TakeBook:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def setup(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS beat_entries (
                recording_id TEXT NOT NULL REFERENCES recordings(recording_id),
                beat INTEGER NOT NULL CHECK (beat > 0),
                microphone_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                sample TEXT,
                CHECK ((kind = 'sample' AND sample IS NOT NULL) OR (kind = 'silence' AND sample IS NULL)),
                PRIMARY KEY (recording_id, beat, microphone_id)
            )
        ''')

    @staticmethod
    def _entry(row: tuple) -> BeatEntry:
        recording_id, beat, microphone_id, kind, sample = row
        return BeatEntry(recording_id, beat, microphone_id, kind, int(sample) if sample is not None else None)

    def insert_entry(self, entry: BeatEntry) -> tuple[str, BeatEntry]:
        inserted = self.db.execute('''
            INSERT INTO beat_entries (recording_id, beat, microphone_id, kind, sample)
            VALUES (?, ?, ?, ?, ?) ON CONFLICT (recording_id, beat, microphone_id) DO NOTHING
        ''', (entry.recording_id, entry.beat, entry.microphone_id, entry.kind,
              str(entry.sample) if entry.sample is not None else None))
        if inserted.rowcount == 1:
            return 'recorded', entry
        original = self.get_entry(entry.recording_id, entry.beat, entry.microphone_id)
        return ('replayed' if original == entry else 'conflict'), original

    def get_entry(self, recording_id: str, beat: int, microphone_id: str) -> BeatEntry | None:
        row = self.db.execute('''
            SELECT recording_id, beat, microphone_id, kind, sample FROM beat_entries
            WHERE recording_id = ? AND beat = ? AND microphone_id = ?
        ''', (recording_id, beat, microphone_id)).fetchone()
        return self._entry(row) if row is not None else None

    def read_entries(self, recording_id: str, start_beat: int, end_beat: int) -> tuple[BeatEntry, ...]:
        rows = self.db.execute('''
            SELECT recording_id, beat, microphone_id, kind, sample FROM beat_entries
            WHERE recording_id = ? AND beat BETWEEN ? AND ? ORDER BY beat, microphone_id
        ''', (recording_id, start_beat, end_beat))
        return tuple(self._entry(row) for row in rows)

    def beat_counts(self, recording_id: str):
        return self.db.execute('''
            SELECT beat, COUNT(*) FROM beat_entries WHERE recording_id = ? GROUP BY beat ORDER BY beat
        ''', (recording_id,))

    def last_beat(self, recording_id: str) -> int | None:
        return self.db.execute('SELECT MAX(beat) FROM beat_entries WHERE recording_id = ?', (recording_id,)).fetchone()[0]
