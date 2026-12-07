from dataclasses import dataclass
import sqlite3

from handover.archive import ArchivedRelease, ReleaseArchive
from handover.completeness import check_program_coverage
from handover.selection import select_program
from session.roster import require_name


@dataclass(frozen=True)
class FinishResult:
    status: str
    release: ArchivedRelease | None = None
    missing: tuple[int, ...] | None = None


def sign_release(db: sqlite3.Connection, *, package_id: str) -> FinishResult:
    require_name(package_id, 'package_id')
    with db:
        db.execute('BEGIN IMMEDIATE')
        archive = ReleaseArchive(db)
        prior = archive.find_by_program(package_id)
        if prior is not None:
            return FinishResult('ok', prior)
        candidate = select_program(db, package_id)
        completion = check_program_coverage(db, candidate)
        if not completion.ready:
            return FinishResult('pending_finish', missing=completion.missing)
        return FinishResult('ok', archive.save(candidate, completion.required))
