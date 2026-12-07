from dataclasses import dataclass
import sqlite3

from monitor.coverage import CoveredBeat, resolve_coverage
from monitor.listeners import ListenerSelection, resolve_listener
from monitor.receipts import ReceiptStore
from production.program import mix_sample
from record.timeline import BeatRange
from relay.monitor_store import MonitorRelayBook
from session.microphones import MicrophoneUse
from session.roster import require_name


@dataclass(frozen=True)
class PlaybackSource:
    beat: int
    package_id: str
    segment_id: str
    receipt_id: str


@dataclass(frozen=True)
class PlaybackSegment:
    status: str
    take_id: str | None = None
    listener: str | None = None
    beats: tuple[int, ...] | None = None
    samples: tuple[int, ...] | None = None
    sources: tuple[PlaybackSource, ...] | None = None
    decision: dict | None = None


def _personal_sample(covered: CoveredBeat, selection: ListenerSelection) -> int:
    explanation = []
    interruptions = []
    previous = []
    for microphone in covered.microphones:
        if microphone.owner == selection.excluded_owner:
            continue
        microphone_id = microphone.microphone_id
        sample = covered.samples[microphone_id]
        if microphone.use == MicrophoneUse.EXPLANATION:
            explanation.append(sample)
        else:
            interruptions.append(sample)
            if microphone_id in covered.previous_interruptions:
                previous.append(covered.previous_interruptions[microphone_id])
    return mix_sample(explanation, tuple(interruptions), tuple(previous))


def listen_window(db: sqlite3.Connection, *, session_id: str, take_id: str, listener: str,
                  start_beat: int, end_beat: int) -> PlaybackSegment:
    require_name(session_id, 'session_id')
    require_name(take_id, 'take_id')
    window = BeatRange(start_beat, end_beat)
    receipts = ReceiptStore(db).read_for_take(session_id, take_id)
    relay_order = MonitorRelayBook(db).get_for_take(take_id)
    if relay_order is not None or (receipts and receipts[0].envelope.relay_family):
        from relay.playback import listen_relay_window
        from relay.protocol import RelayPending
        result = listen_relay_window(db, session_id=session_id, take_id=take_id, listener=listener,
                                     start_beat=start_beat, end_beat=end_beat)
        if result.waiting:
            raise RelayPending({'status': 'waiting'})
        return result.segment
    selection = resolve_listener(receipts, listener)
    if selection is None:
        return PlaybackSegment('waiting')
    if window.start_beat < receipts[0].envelope.first_beat:
        raise ValueError('window precedes the recording')
    coverage = resolve_coverage(receipts, window)
    if coverage.missing:
        return PlaybackSegment('waiting')
    sources = tuple(PlaybackSource(beat.beat, beat.receipt.envelope.package_id,
                                   beat.receipt.envelope.segment_id, beat.receipt.receipt_id)
                    for beat in coverage.beats)
    return PlaybackSegment('ok', take_id, selection.listener, tuple(window.beats()),
                           tuple(_personal_sample(beat, selection) for beat in coverage.beats), sources)
