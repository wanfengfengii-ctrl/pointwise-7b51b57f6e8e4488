from dataclasses import asdict, dataclass
import json
import sqlite3
from uuid import uuid4

from handover.selection import ProgramCandidate
from record.timeline import BeatRange
from session.roster import require_name


@dataclass(frozen=True)
class ArchivedRelease:
    release_id: str
    required: BeatRange
    program: ProgramCandidate


class ReleaseArchive:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def setup(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS releases (
                release_id TEXT PRIMARY KEY,
                package_id TEXT NOT NULL UNIQUE REFERENCES packages(package_id),
                snapshot TEXT NOT NULL
            )
        ''')

    @staticmethod
    def _load(snapshot: str) -> ArchivedRelease:
        data = json.loads(snapshot)
        program = data['program']
        program['beats'] = tuple(program['beats'])
        program['samples'] = tuple(program['samples'])
        return ArchivedRelease(data['release_id'], BeatRange(**data['required']), ProgramCandidate(**program))

    def save(self, candidate: ProgramCandidate, required: BeatRange) -> ArchivedRelease:
        release = ArchivedRelease(f'F-{uuid4().hex}', required, candidate)
        self.db.execute('INSERT INTO releases (release_id, package_id, snapshot) VALUES (?, ?, ?)',
                        (release.release_id, candidate.package_id, json.dumps(asdict(release), ensure_ascii=False)))
        return release

    def find_by_program(self, package_id: str) -> ArchivedRelease | None:
        row = self.db.execute('SELECT snapshot FROM releases WHERE package_id = ?', (package_id,)).fetchone()
        return self._load(row[0]) if row is not None else None

    def read(self, release_id: str) -> ArchivedRelease:
        row = self.db.execute('SELECT snapshot FROM releases WHERE release_id = ?', (release_id,)).fetchone()
        if row is None:
            raise KeyError('unknown release_id')
        return self._load(row[0])


def get_release(db: sqlite3.Connection, *, release_id: str) -> ArchivedRelease:
    require_name(release_id, 'release_id')
    return ReleaseArchive(db).read(release_id)
