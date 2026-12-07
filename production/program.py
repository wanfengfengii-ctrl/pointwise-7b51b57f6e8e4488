from dataclasses import dataclass
from typing import Iterable

from production.levels import clip_sample
from record.freeze import FrozenTake
from record.silence import sample_amplitude
from record.takes import BeatEntry
from session.microphones import MicrophoneUse


INTERRUPTION_THRESHOLD = 6


@dataclass(frozen=True)
class ProgramAudio:
    samples: tuple[int, ...]


def halve_toward_zero(sample: int) -> int:
    half = abs(sample) // 2
    return -half if sample < 0 else half


def mix_sample(explanation: Iterable[int], interruptions: tuple[int, ...],
               previous_interruptions: tuple[int, ...]) -> int:
    lecture = sum(explanation)
    if any(abs(value) >= INTERRUPTION_THRESHOLD for value in interruptions + previous_interruptions):
        lecture = halve_toward_zero(lecture)
    return clip_sample(lecture + sum(interruptions))


def mix_program(take: FrozenTake, context: tuple[BeatEntry, ...]) -> ProgramAudio:
    explanation_ids = []
    interruption_ids = []
    for microphone in take.binding.configuration.microphones:
        if microphone.use == MicrophoneUse.EXPLANATION:
            explanation_ids.append(microphone.microphone_id)
        else:
            interruption_ids.append(microphone.microphone_id)
    samples_by_cell = {(entry.beat, entry.microphone_id): sample_amplitude(entry) for entry in take.entries}
    previous = tuple(sample_amplitude(entry) for entry in context)
    samples = []
    for beat in take.window.beats():
        current = tuple(samples_by_cell[beat, mic] for mic in interruption_ids)
        explanation = (samples_by_cell[beat, mic] for mic in explanation_ids)
        samples.append(mix_sample(explanation, current, previous))
        previous = current
    return ProgramAudio(tuple(samples))
