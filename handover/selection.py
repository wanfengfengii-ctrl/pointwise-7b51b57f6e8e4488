from dataclasses import dataclass
import sqlite3

from production.packages import read_program_package


@dataclass(frozen=True)
class ProgramCandidate:
    package_id: str
    segment_id: str
    session_id: str
    recording_id: str
    take_id: str
    configuration_id: str
    package_version: int
    beats: tuple[int, ...]
    samples: tuple[int, ...]


def select_program(db: sqlite3.Connection, package_id: str) -> ProgramCandidate:
    package = read_program_package(db, package_id)
    samples = package.body.get('samples')
    if not isinstance(samples, list) or any(type(sample) is not int for sample in samples):
        raise ValueError('program has invalid samples')
    if len(samples) > package.end_beat - package.start_beat + 1:
        raise ValueError('program has samples outside its window')
    actual_beats = tuple(package.start_beat + index for index in range(len(samples)))
    return ProgramCandidate(package.package_id, package.segment_id, package.session_id, package.recording_id,
                            package.take_id, package.configuration_id, package.version, actual_beats, tuple(samples))
