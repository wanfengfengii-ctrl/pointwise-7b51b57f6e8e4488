from dataclasses import asdict, dataclass

from record.freeze import FrozenTake
from record.silence import sample_amplitude
from record.takes import BeatEntry
from session.microphones import Microphone


@dataclass(frozen=True)
class MonitorMaterial:
    microphones: tuple[Microphone, ...]
    frames: dict[str, dict[str, int]]
    previous: dict[str, int]

    def to_body(self) -> dict:
        return {
            'microphones': [asdict(microphone) for microphone in self.microphones],
            'frames': self.frames,
            'previous': self.previous,
        }


def prepare_monitor_material(take: FrozenTake, context: tuple[BeatEntry, ...]) -> MonitorMaterial:
    frames = {str(beat): {} for beat in take.window.beats()}
    for entry in take.entries:
        frames[str(entry.beat)][entry.microphone_id] = sample_amplitude(entry)
    previous = {entry.microphone_id: sample_amplitude(entry) for entry in context}
    return MonitorMaterial(take.binding.configuration.microphones, frames, previous)
