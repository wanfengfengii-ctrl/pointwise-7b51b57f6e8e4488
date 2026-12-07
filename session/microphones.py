from dataclasses import dataclass
from enum import StrEnum

from session.roster import Roster, require_name


class MicrophoneUse(StrEnum):
    EXPLANATION = 'explanation'
    INTERRUPTION = 'interruption'


@dataclass(frozen=True)
class Microphone:
    microphone_id: str
    owner: str
    use: MicrophoneUse


def validate_microphones(roster: Roster, entries: list) -> tuple[Microphone, ...]:
    if not isinstance(entries, list) or not entries:
        raise ValueError('microphones must be a nonempty array')
    people = roster.people
    microphones = {}
    for entry in entries:
        if not isinstance(entry, dict) or entry.keys() != {'microphone_id', 'owner', 'use'}:
            raise ValueError('each microphone needs microphone_id, owner and use')
        microphone_id = require_name(entry['microphone_id'], 'microphone_id')
        owner = require_name(entry['owner'], 'owner')
        if owner not in people:
            raise ValueError(f'microphone {microphone_id} has an unregistered owner')
        if microphone_id in microphones:
            raise ValueError(f'microphone {microphone_id} was assigned more than once')
        microphones[microphone_id] = Microphone(microphone_id, owner, MicrophoneUse(entry['use']))
    return tuple(microphones[key] for key in sorted(microphones))
