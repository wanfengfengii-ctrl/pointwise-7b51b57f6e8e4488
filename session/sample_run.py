import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from monitor.console import build_monitor_server
from production.console import build_source_server, request_json, running_server


DEFAULT_SAMPLE = Path(__file__).resolve().parents[1] / 'samples' / 'liuqiao.json'


@dataclass(frozen=True)
class SampleRunResult:
    status: str
    ids: dict
    detail: dict


def _expect(url: str, path: str, *, body: dict | None = None,
            query: dict | None = None, statuses: tuple = ('ok',)) -> dict:
    code, result = request_json(url, path, body=body, query=query)
    if result.get('status') not in statuses or code not in (200, 409):
        raise RuntimeError(f'{path} returned {code}: {result}')
    return result


def _planned_cells(sample: dict, recording_id: str):
    for beat, values in enumerate(sample['beats'], start=1):
        for microphone_id, value in values.items():
            cell = {'recording_id': recording_id, 'beat': beat, 'microphone_id': microphone_id}
            if value == 'silence':
                yield cell, {'silence': True}, ('silence', None)
            else:
                yield cell, {'sample': value}, ('sample', value)


def _issue(source: str, recording_id: str, kind: str, first: int, last: int) -> dict:
    return _expect(source, '/issue', body={'recording_id': recording_id, 'kind': kind,
                                          'start_beat': first, 'end_beat': last})['package']


def run_sample(source_path: Path, monitor_path: Path, sample_path: Path = DEFAULT_SAMPLE) -> SampleRunResult:
    if Path(source_path).resolve() == Path(monitor_path).resolve():
        raise ValueError('source and monitor require different databases')
    sample = json.loads(Path(sample_path).read_text(encoding='utf-8'))
    last = len(sample['beats'])
    ids = {}
    soundcheck = sample['soundcheck']
    with running_server(build_source_server(source_path)) as source:
        tested = _expect(source, '/soundcheck', body=soundcheck, statuses=('ok', 'conflict'))
        if tested['status'] == 'conflict':
            return SampleRunResult('skipped', ids, {'step': 'soundcheck', 'original': tested})
        ids['configuration_id'] = tested['configuration_id']
        opened = _expect(source, '/start', body={'configuration_id': ids['configuration_id'],
                                                 'recording_key': sample['recording_key']}, statuses=('ok', 'conflict'))
        if opened['status'] == 'conflict':
            return SampleRunResult('skipped', ids, {'step': 'start', 'original': opened})
        recording_id = ids['recording_id'] = opened['recording_id']
        ids['take_id'] = opened['take_id']
        cells = tuple(_planned_cells(sample, recording_id))
        for cell, _, expected in cells:
            prior = _expect(source, '/record', query=cell, statuses=('ok', 'missing'))
            original = prior.get('entry')
            if original is not None and (original['kind'], original['sample']) != expected:
                return SampleRunResult('skipped', ids, {'step': 'record', 'cell': cell, 'original': original})
        for cell, value, _ in cells:
            recorded = _expect(source, '/record', body=cell | value, statuses=('recorded', 'replayed', 'conflict'))
            if recorded['status'] == 'conflict':
                return SampleRunResult('skipped', ids, {'step': 'record', 'cell': cell, 'original': recorded['entry']})

        head = _issue(source, recording_id, 'monitor', 1, last - 1)
        tail = _issue(source, recording_id, 'monitor', last, last)
        ids['monitor_packages'] = [head['package_id'], tail['package_id']]
        ids['monitor_segments'] = [head['segment_id'], tail['segment_id']]
        listen = {'session_id': soundcheck['session_id'], 'take_id': ids['take_id'],
                  'listener': 'A', 'start_beat': 1, 'end_beat': last}
        with running_server(build_monitor_server(monitor_path)) as monitor:
            first_receipt = _expect(monitor, '/receive', body={'package': head})
            initial = _expect(monitor, '/listen', body=listen, statuses=('waiting', 'ok'))
            tail_receipt = _expect(monitor, '/receive', body={'package': tail})
        ids['receipts'] = [first_receipt['receipt_id'], tail_receipt['receipt_id']]

    with running_server(build_monitor_server(monitor_path)) as monitor:
        personal = {listener: _expect(monitor, '/listen', body=listen | {'listener': listener})
                    for listener in ('A', 'C')}

    with running_server(build_source_server(source_path)) as source:
        partial = _issue(source, recording_id, 'program', 1, last - 1)
        pending = _expect(source, '/finish', body={'package_id': partial['package_id']}, statuses=('pending_finish',))
        program = _issue(source, recording_id, 'program', 1, last)
        ids['program_package'] = program['package_id']
        ids['program_segment'] = program['segment_id']
        signed = _expect(source, '/finish', body={'package_id': program['package_id']})['release']
        ids['release_id'] = signed['release_id']
    with running_server(build_source_server(source_path)) as source:
        archived = _expect(source, '/finish', query={'release_id': ids['release_id']})['release']
    if archived != signed:
        raise RuntimeError('signed and archived releases differ')
    return SampleRunResult('ok', ids, {'initial_listen': initial, 'personal': personal,
                                      'partial_finish': pending, 'archive': archived})


def main() -> int:
    parser = argparse.ArgumentParser(description='运行柳桥社区简报合录样例')
    parser.add_argument('--source-db', type=Path)
    parser.add_argument('--monitor-db', type=Path)
    args = parser.parse_args()
    if (args.source_db is None) != (args.monitor_db is None):
        parser.error('--source-db and --monitor-db must be supplied together')
    if args.source_db is None:
        with TemporaryDirectory(prefix='liuqiao-demo-') as root:
            result = run_sample(Path(root) / 'source.sqlite', Path(root) / 'monitor.sqlite')
    else:
        result = run_sample(args.source_db, args.monitor_db)
    print(json.dumps(asdict(result), ensure_ascii=False, sort_keys=True))
    return 0 if result.status == 'ok' else 2


if __name__ == '__main__':
    raise SystemExit(main())
