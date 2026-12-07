from dataclasses import dataclass
from typing import Iterable

from record.takes import BeatEntry, TakeBook
from session.opening import RecordingBinding, require_beat


@dataclass(frozen=True)
class BeatRange:
    start_beat: int
    end_beat: int

    def __post_init__(self) -> None:
        require_beat(self.start_beat)
        require_beat(self.end_beat)
        if self.end_beat < self.start_beat:
            raise ValueError('end_beat must be at or after start_beat')

    def beats(self) -> range:
        return range(self.start_beat, self.end_beat + 1)

    def contains(self, beat: int) -> bool:
        return self.start_beat <= beat <= self.end_beat


def missing_cells(window: BeatRange, microphone_ids: Iterable[str],
                  entries: Iterable[BeatEntry]) -> tuple[tuple[int, str], ...]:
    registered = {(entry.beat, entry.microphone_id) for entry in entries}
    microphone_ids = tuple(sorted(microphone_ids))
    return tuple((beat, mic) for beat in window.beats() for mic in microphone_ids
                 if (beat, mic) not in registered)


def continuous_watermark(book: TakeBook, binding: RecordingBinding) -> int:
    next_beat = binding.first_beat
    microphone_count = len(binding.configuration.microphones)
    for beat, count in book.beat_counts(binding.recording_id):
        if beat != next_beat or count != microphone_count:
            break
        next_beat += 1
    return next_beat - 1


def required_program_range(book: TakeBook, binding: RecordingBinding) -> BeatRange | None:
    last = book.last_beat(binding.recording_id)
    return BeatRange(binding.first_beat, last) if last is not None else None
