"""Personal foldback for a microphone-relay trial recording.

The chosen ``first_new_beat`` is the last beat on which the interruption
microphone still belongs to the old owner: from the following beat on it belongs
to the new owner.  This boundary reproduces the two-beat worked example in
``MIC_RELAY.md`` (choice ``2`` on beat 2 still lets A hear the unducked lecture
and B hear the ducked one).  The listener excludes *all* of their own
microphones at each beat, so the self-exclusion follows that beat's owner; the
previous beat only feeds the ducking rule and is never returned as an audible
sample.
"""
from dataclasses import dataclass

from monitor.coverage import CoveredBeat, resolve_coverage
from monitor.playback import PlaybackSegment, PlaybackSource
from monitor.receipts import ReceiptStore
from production.program import mix_sample
from record.timeline import BeatRange
from relay.monitor_store import MonitorRelayBook
from session.microphones import MicrophoneUse
from session.roster import require_name


def owner_at_beat(relay_order, microphone_id: str, beat: int) -> str:
    if microphone_id != relay_order.microphone_id:
        return None
    first_new_beat = relay_order.decision['first_new_beat']
    return relay_order.new_owner if beat > first_new_beat else relay_order.old_owner


def _relay_personal_sample(covered: CoveredBeat, relay_order, listener: str) -> int:
    explanation = []
    interruptions = []
    previous = []
    for microphone in covered.microphones:
        owner = owner_at_beat(relay_order, microphone.microphone_id, covered.beat)
        if owner is None:
            owner = microphone.owner
        if owner == listener:
            continue
        sample = covered.samples[microphone.microphone_id]
        if microphone.use == MicrophoneUse.EXPLANATION:
            explanation.append(sample)
        else:
            interruptions.append(sample)
            if microphone.microphone_id in covered.previous_interruptions:
                previous.append(covered.previous_interruptions[microphone.microphone_id])
    return mix_sample(explanation, tuple(interruptions), tuple(previous))


@dataclass(frozen=True)
class RelayPlayback:
    segment: PlaybackSegment
    waiting: bool


def listen_relay_window(db, *, session_id: str, take_id: str, listener: str,
                        start_beat: int, end_beat: int) -> RelayPlayback:
    require_name(session_id, 'session_id')
    require_name(take_id, 'take_id')
    window = BeatRange(start_beat, end_beat)
    receipts = ReceiptStore(db).read_for_take(session_id, take_id)
    relay_order = MonitorRelayBook(db).get_for_take(take_id)
    if relay_order is None or relay_order.decision is None:
        return RelayPlayback(PlaybackSegment('waiting'), True)
    if not receipts:
        return RelayPlayback(PlaybackSegment('waiting'), True)
    if window.start_beat < receipts[0].envelope.first_beat:
        raise ValueError('window precedes the recording')
    if listener not in receipts[0].envelope.listeners:
        raise ValueError('listener is outside the frozen roster')
    coverage = resolve_coverage(receipts, window)
    if coverage.missing:
        return RelayPlayback(PlaybackSegment('waiting'), True)
    sources = tuple(PlaybackSource(beat.beat, beat.receipt.envelope.package_id,
                                   beat.receipt.envelope.segment_id, beat.receipt.receipt_id)
                    for beat in coverage.beats)
    samples = tuple(_relay_personal_sample(beat, relay_order, listener) for beat in coverage.beats)
    segment = PlaybackSegment('ok', take_id, listener, tuple(window.beats()), samples, sources,
                              relay_order.decision)
    return RelayPlayback(segment, False)
