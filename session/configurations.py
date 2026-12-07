from dataclasses import asdict, dataclass
import json
import sqlite3

from production.levels import PeakReading
from session.microphones import Microphone, validate_microphones
from session.roster import Roster, build_roster


class ConfigurationConflict(ValueError):
    pass


@dataclass(frozen=True)
class Configuration:
    configuration_id: str
    configuration_key: str
    roster: Roster
    microphones: tuple[Microphone, ...]
    reports: tuple[PeakReading, ...]
    frozen: bool


class ConfigurationBook:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def setup(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS configurations (
                id INTEGER PRIMARY KEY,
                session_id TEXT NOT NULL,
                configuration_key TEXT NOT NULL,
                snapshot TEXT NOT NULL,
                frozen INTEGER NOT NULL DEFAULT 0 CHECK (frozen IN (0, 1)),
                UNIQUE (session_id, configuration_key)
            )
        ''')

    def save_soundcheck(self, configuration_key: str, roster: Roster,
                        microphones: tuple[Microphone, ...], reports: tuple[PeakReading, ...],
                        samples: dict) -> Configuration:
        if len(reports) != len(microphones) or any(report.peak is None for report in reports):
            raise ValueError('cannot save an incomplete soundcheck')
        snapshot = json.dumps({
            'roster': asdict(roster), 'microphones': [asdict(mic) for mic in microphones],
            'reports': [asdict(report) for report in reports], 'samples': samples,
        }, ensure_ascii=False, sort_keys=True)
        row = self.db.execute('''
            SELECT id, snapshot FROM configurations WHERE session_id = ? AND configuration_key = ?
        ''', (roster.session_id, configuration_key)).fetchone()
        if row is not None:
            row_id, original = row
            if original != snapshot:
                raise ConfigurationConflict('configuration_key already has a different soundcheck')
        else:
            row_id = self.db.execute('''
                INSERT INTO configurations (session_id, configuration_key, snapshot) VALUES (?, ?, ?)
            ''', (roster.session_id, configuration_key, snapshot)).lastrowid
        return self.get(f'C{row_id}')

    @staticmethod
    def _row_id(configuration_id: str) -> int | None:
        if isinstance(configuration_id, str) and configuration_id.startswith('C'):
            digits = configuration_id[1:]
            if digits and len(digits) <= 19 and digits.isascii() and digits.isdecimal():
                number = int(digits)
                if 1 <= number < 2**63 and configuration_id == f'C{number}':
                    return number
        return None

    def get(self, configuration_id: str) -> Configuration | None:
        row = self.db.execute('''
            SELECT configuration_key, snapshot, frozen FROM configurations WHERE id = ?
        ''', (self._row_id(configuration_id),)).fetchone()
        if row is None:
            return None
        key, text, frozen = row
        snapshot = json.loads(text)
        roster = build_roster(**snapshot['roster'])
        return Configuration(configuration_id, key, roster,
                             validate_microphones(roster, snapshot['microphones']),
                             tuple(PeakReading(**report) for report in snapshot['reports']), bool(frozen))

    def freeze_confirmed(self, configuration_id: str) -> Configuration | None:
        updated = self.db.execute('UPDATE configurations SET frozen = 1 WHERE id = ?',
                                  (self._row_id(configuration_id),))
        return self.get(configuration_id) if updated.rowcount else None
