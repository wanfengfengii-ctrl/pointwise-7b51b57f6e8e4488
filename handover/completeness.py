from dataclasses import dataclass
import sqlite3

from handover.selection import ProgramCandidate
from record.takes import TakeBook
from record.timeline import BeatRange, required_program_range
from session.opening import read_recording_binding


@dataclass(frozen=True)
class CompletionResult:
    required: BeatRange | None
    missing: tuple[int, ...]

    @property
    def ready(self) -> bool:
        return self.required is not None and not self.missing


def check_program_coverage(db: sqlite3.Connection, candidate: ProgramCandidate) -> CompletionResult:
    binding = read_recording_binding(db, candidate.recording_id)
    if binding.take_id != candidate.take_id or binding.configuration.configuration_id != candidate.configuration_id:
        raise ValueError('program has a different frozen recording identity')
    required = required_program_range(TakeBook(db), binding)
    if required is None:
        return CompletionResult(None, ())
    actual = frozenset(candidate.beats)
    missing = tuple(beat for beat in required.beats() if beat not in actual)
    return CompletionResult(required, missing)
