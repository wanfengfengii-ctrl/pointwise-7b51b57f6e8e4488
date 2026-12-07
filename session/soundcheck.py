from dataclasses import dataclass
import sqlite3

from production.levels import PeakReading, measure_peaks
from session.configurations import ConfigurationBook
from session.microphones import validate_microphones
from session.roster import build_roster, require_name


@dataclass(frozen=True)
class SoundcheckResult:
    status: str
    reports: tuple[PeakReading, ...]
    configuration_id: str | None = None
    missing: tuple[str, ...] | None = None


def submit_soundcheck(db: sqlite3.Connection, *, session_id: str, configuration_key: str,
                      seats: list, listeners: list, microphones: list, samples: dict) -> SoundcheckResult:
    require_name(configuration_key, 'configuration_key')
    roster = build_roster(session_id, seats, listeners)
    registered = validate_microphones(roster, microphones)
    reports = measure_peaks((mic.microphone_id for mic in registered), samples)
    missing = tuple(report.microphone_id for report in reports if report.peak is None)
    if missing:
        return SoundcheckResult('not_ready', reports, missing=missing)
    with db:
        db.execute('BEGIN IMMEDIATE')
        configuration = ConfigurationBook(db).save_soundcheck(configuration_key, roster, registered, reports, samples)
    return SoundcheckResult('ok', reports, configuration.configuration_id)
