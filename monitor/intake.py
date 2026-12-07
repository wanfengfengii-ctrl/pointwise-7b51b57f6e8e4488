from dataclasses import dataclass
import sqlite3

from monitor.receipts import ReceiptStore
from production.package_format import PackageEnvelope, decode_envelope
from relay.protocol import MONITOR_KINDS


@dataclass(frozen=True)
class ReceiveResult:
    status: str
    receipt_id: str | None = None
    package_id: str | None = None
    start_beat: int | None = None
    end_beat: int | None = None


def validate_envelope(package: dict) -> PackageEnvelope:
    envelope = decode_envelope(package)
    if envelope.kind not in MONITOR_KINDS:
        raise ValueError('receive requires a monitor package')
    return envelope


def receive_package(db: sqlite3.Connection, *, package: dict) -> ReceiveResult:
    envelope = validate_envelope(package)
    status, receipt = ReceiptStore(db).commit(envelope)
    if status == 'conflict':
        return ReceiveResult(status, package_id=envelope.package_id)
    return ReceiveResult(status, receipt.receipt_id, envelope.package_id, envelope.start_beat, envelope.end_beat)
