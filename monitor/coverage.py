from dataclasses import dataclass

from monitor.receipts import Receipt
from record.timeline import BeatRange
from session.microphones import Microphone, MicrophoneUse


@dataclass(frozen=True)
class CoveredBeat:
    beat: int
    microphones: tuple[Microphone, ...]
    samples: dict[str, int]
    previous_interruptions: dict[str, int]
    receipt: Receipt


@dataclass(frozen=True)
class CoverageResult:
    beats: tuple[CoveredBeat, ...]
    missing: tuple[int, ...]


@dataclass(frozen=True)
class _Piece:
    receipt: Receipt
    microphones: tuple[Microphone, ...]
    frames: dict
    previous: object

    @classmethod
    def from_receipt(cls, receipt: Receipt) -> '_Piece | None':
        body = receipt.envelope.body
        channels = body.get('microphones')
        frames = body.get('frames')
        if not isinstance(channels, list) or not channels or not isinstance(frames, dict):
            return None
        microphones = []
        seen = set()
        for channel in channels:
            if not isinstance(channel, dict) or channel.keys() != {'microphone_id', 'owner', 'use'}:
                return None
            microphone_id, owner, use = (channel[field] for field in ('microphone_id', 'owner', 'use'))
            if not all(isinstance(value, str) and value for value in (microphone_id, owner)):
                return None
            if microphone_id in seen or use not in (MicrophoneUse.EXPLANATION, MicrophoneUse.INTERRUPTION):
                return None
            seen.add(microphone_id)
            microphones.append(Microphone(microphone_id, owner, MicrophoneUse(use)))
        return cls(receipt, tuple(microphones), frames, body.get('previous'))

    def read_beat(self, beat: int) -> CoveredBeat | None:
        envelope = self.receipt.envelope
        if not envelope.start_beat <= beat <= envelope.end_beat:
            return None
        samples = _select_samples(self.frames.get(str(beat)), (mic.microphone_id for mic in self.microphones))
        if samples is None:
            return None
        if beat == envelope.first_beat:
            return CoveredBeat(beat, self.microphones, samples, {}, self.receipt)
        earlier = self.previous if beat == envelope.start_beat else self.frames.get(str(beat - 1))
        interruption_ids = (mic.microphone_id for mic in self.microphones if mic.use == MicrophoneUse.INTERRUPTION)
        previous = _select_samples(earlier, interruption_ids)
        if previous is None:
            return None
        return CoveredBeat(beat, self.microphones, samples, previous, self.receipt)


def _select_samples(frame: object, microphone_ids) -> dict[str, int] | None:
    result = {}
    for microphone_id in microphone_ids:
        if not isinstance(frame, dict) or type(frame.get(microphone_id)) is not int:
            return None
        result[microphone_id] = frame[microphone_id]
    return result


def resolve_coverage(receipts: tuple[Receipt, ...], window: BeatRange) -> CoverageResult:
    pieces = tuple(piece for receipt in receipts if (piece := _Piece.from_receipt(receipt)) is not None)
    chosen = []
    missing = []
    for beat in window.beats():
        for piece in pieces:
            covered = piece.read_beat(beat)
            if covered is not None:
                chosen.append(covered)
                break
        else:
            missing.append(beat)
    return CoverageResult(tuple(chosen), tuple(missing))
