from dataclasses import dataclass

from monitor.receipts import Receipt
from session.roster import require_name


@dataclass(frozen=True)
class ListenerSelection:
    listener: str
    excluded_owner: str


def resolve_listener(receipts: tuple[Receipt, ...], listener: str) -> ListenerSelection | None:
    require_name(listener, 'listener')
    if not receipts:
        return None
    if listener not in receipts[0].envelope.listeners:
        raise ValueError('listener is outside the frozen roster')
    return ListenerSelection(listener, listener)
