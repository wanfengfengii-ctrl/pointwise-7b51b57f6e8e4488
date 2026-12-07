from dataclasses import dataclass


@dataclass(frozen=True)
class Seat:
    seat_id: str
    people: tuple[str, ...]


@dataclass(frozen=True)
class Roster:
    session_id: str
    seats: tuple[Seat, ...]
    listeners: tuple[str, ...]

    @property
    def people(self) -> frozenset[str]:
        return frozenset(person for seat in self.seats for person in seat.people)


def require_name(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f'{field} must be a nonempty identifier')
    return value


def unique_names(values: object, field: str) -> tuple[str, ...]:
    if not isinstance(values, list) or not values:
        raise ValueError(f'{field} must be a nonempty array')
    names = tuple(require_name(value, field) for value in values)
    if len(names) != len(set(names)):
        raise ValueError(f'duplicate identity in {field}')
    return tuple(sorted(names))


def build_roster(session_id: str, seats: list, listeners: list) -> Roster:
    require_name(session_id, 'session_id')
    if not isinstance(seats, list) or not seats:
        raise ValueError('seats must be a nonempty array')
    seat_ids = set()
    people = set()
    registered = []
    for entry in seats:
        if not isinstance(entry, dict) or entry.keys() != {'seat_id', 'people'}:
            raise ValueError('each seat needs seat_id and people')
        seat_id = require_name(entry['seat_id'], 'seat_id')
        occupants = unique_names(entry['people'], 'people')
        if seat_id in seat_ids or people.intersection(occupants):
            raise ValueError('seat or person registered twice')
        seat_ids.add(seat_id)
        people.update(occupants)
        registered.append(Seat(seat_id, occupants))
    selected = unique_names(listeners, 'listeners')
    if not people.issuperset(selected):
        raise ValueError('listener is outside the roster')
    return Roster(session_id, tuple(sorted(registered, key=lambda seat: seat.seat_id)), selected)
