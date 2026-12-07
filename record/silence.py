from record.takes import BeatEntry


EXPLICIT_SILENCE = 'silence'


def build_silent_entry(recording_id: str, beat: int, microphone_id: str) -> BeatEntry:
    return BeatEntry(recording_id, beat, microphone_id, EXPLICIT_SILENCE, None)


def sample_amplitude(entry: BeatEntry) -> int:
    if entry.kind == EXPLICIT_SILENCE and entry.sample is None:
        return 0
    if entry.kind == 'sample' and type(entry.sample) is int:
        return entry.sample
    raise ValueError('entry must contain a recorded sample or explicit silence')
