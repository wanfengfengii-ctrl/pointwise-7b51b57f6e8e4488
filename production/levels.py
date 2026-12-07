from dataclasses import dataclass
from typing import Iterable


PEAK_LIMIT = 10


@dataclass(frozen=True)
class PeakReading:
    microphone_id: str
    peak: int | None
    clips: bool


def measure_peaks(microphone_ids: Iterable[str], samples: dict) -> tuple[PeakReading, ...]:
    microphone_ids = tuple(microphone_ids)
    if not isinstance(samples, dict) or samples.keys() - set(microphone_ids):
        raise ValueError('trial samples must be keyed by registered microphones')
    readings = []
    for microphone_id in microphone_ids:
        values = samples.get(microphone_id, [])
        if not isinstance(values, list) or any(type(sample) is not int for sample in values):
            raise ValueError(f'trial samples for {microphone_id} must be integers')
        peak = max(map(abs, values), default=None)
        readings.append(PeakReading(microphone_id, peak, peak is not None and peak > PEAK_LIMIT))
    return tuple(readings)


def clip_sample(sample: int) -> int:
    return min(PEAK_LIMIT, max(-PEAK_LIMIT, sample))
