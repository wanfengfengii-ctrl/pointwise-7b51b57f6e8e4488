from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from monitor.console import build_monitor_server
from production.console import build_source_server, request_json, running_server


@contextmanager
def running_process(module: str, db_path: Path):
    process = subprocess.Popen([sys.executable, '-B', '-m', module, '--db', str(db_path)],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    with ThreadPoolExecutor(max_workers=1) as executor:
        startup = executor.submit(process.stdout.readline)
        try:
            address = startup.result(timeout=10).strip()
            if not address.startswith('http://127.0.0.1:'):
                raise RuntimeError(f'{module} did not announce its endpoint: {address}')
            yield address
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            finally:
                process.stdout.close()


class LocalService:
    def __init__(self, builder, module, path, use_process=False):
        self.builder = builder
        self.module = module
        self.path = path
        self.use_process = use_process
        self.context = None
        self.url = None

    def open(self):
        if self.context is not None:
            raise RuntimeError('service is already running')
        if self.use_process:
            context = running_process(self.module, self.path)
        else:
            context = running_server(self.builder(self.path))
        self.url = context.__enter__()
        self.context = context

    def close(self):
        if self.context is not None:
            context, self.context = self.context, None
            self.url = None
            context.__exit__(None, None, None)

    def reopen(self):
        self.close()
        self.open()


def scenario(case_id, input_data, expected, actual, downstream_expected, downstream_actual, code_paths, oracle):
    print('POINTWISE_SCENARIO ' + json.dumps({
        'case_id': case_id, 'input': input_data, 'expected': expected, 'actual': actual,
        'downstream_expected': downstream_expected, 'downstream_actual': downstream_actual,
        'code_paths': code_paths, 'oracle': oracle,
    }, ensure_ascii=False, sort_keys=True))


def configuration_payload(**changes):
    return {
        'session_id': 'radio-shift', 'configuration_key': 'trial',
        'seats': [{'seat_id': 'desk', 'people': ['A', 'B']}, {'seat_id': 'reader', 'people': ['C']}],
        'listeners': ['A', 'B', 'C'],
        'microphones': [
            {'microphone_id': 'ia', 'owner': 'A', 'use': 'interruption'},
            {'microphone_id': 'ib', 'owner': 'B', 'use': 'interruption'},
            {'microphone_id': 'lc', 'owner': 'C', 'use': 'explanation'},
        ],
        'samples': {'ia': [0, -6], 'ib': [0], 'lc': [8, 12]},
    } | changes


class RadioCase(unittest.TestCase):
    use_process = False

    def setUp(self):
        root = TemporaryDirectory(prefix='liuqiao-test-')
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.source = LocalService(build_source_server, 'production.console', self.root / 'source.sqlite', self.use_process)
        self.monitor = self.new_monitor('monitor.sqlite')
        self.addCleanup(self.source.close)
        self.source.open()
        self.monitor.open()

    def new_monitor(self, filename):
        service = LocalService(build_monitor_server, 'monitor.console', self.root / filename, self.use_process)
        self.addCleanup(service.close)
        return service

    def invoke(self, service, path, *, body=None, query=None, code=200):
        actual, result = request_json(service.url, path, body=body, query=query)
        self.assertEqual(actual, code, result)
        return result

    def soundcheck(self, **changes):
        return self.invoke(self.source, '/soundcheck', body=configuration_payload(**changes))

    def start(self, key='take', *, configuration_id=None, first_beat=1):
        if configuration_id is None:
            configuration_id = self.soundcheck()['configuration_id']
        result = self.invoke(self.source, '/start', body={'configuration_id': configuration_id,
                                                          'recording_key': key, 'first_beat': first_beat})
        self.assertEqual(result['status'], 'ok', result)
        return result

    def record(self, binding, beat, microphone_id, sample, *, code=200):
        value = {'silence': True} if sample is None else {'sample': sample}
        return self.invoke(self.source, '/record', body={'recording_id': binding['recording_id'], 'beat': beat,
                                                         'microphone_id': microphone_id, **value}, code=code)

    def populate(self, binding, lecture, director, assistant):
        for beat, values in enumerate(zip(lecture, director, assistant, strict=True), start=binding['first_beat']):
            for microphone_id, value in zip(('lc', 'ia', 'ib'), values, strict=True):
                self.assertEqual(self.record(binding, beat, microphone_id, value)['status'], 'recorded')

    def issue(self, binding, start, end, kind='monitor'):
        return self.invoke(self.source, '/issue', body={'recording_id': binding['recording_id'], 'kind': kind,
                                                        'start_beat': start, 'end_beat': end})

    def receive(self, package, *, service=None, code=200):
        return self.invoke(service or self.monitor, '/receive', body={'package': package}, code=code)

    def listen(self, binding, listener, start, end, *, service=None, code=200):
        return self.invoke(service or self.monitor, '/listen', code=code,
                           body={'take_id': binding['take_id'], 'session_id': binding['configuration']['roster']['session_id'],
                                 'listener': listener, 'start_beat': start, 'end_beat': end})

    def finish(self, package):
        return self.invoke(self.source, '/finish', body={'package_id': package['package_id']})
