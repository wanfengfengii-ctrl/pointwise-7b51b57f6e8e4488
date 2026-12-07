from contextlib import closing
import json
import sqlite3

from session.sample_run import DEFAULT_SAMPLE, run_sample
from tests.support import RadioCase


class SampleRunTests(RadioCase):
    def _sample(self):
        return json.loads(DEFAULT_SAMPLE.read_text(encoding='utf-8'))

    def _counts(self):
        source_tables = ('configurations', 'recordings', 'beat_entries', 'frozen_takes', 'packages', 'releases')
        with closing(sqlite3.connect(self.source.path)) as db:
            counts = tuple(db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] for table in source_tables)
        with closing(sqlite3.connect(self.monitor.path)) as db:
            receipts = db.execute('SELECT COUNT(*) FROM receipts').fetchone()[0]
        return counts + (receipts,)

    def test_sample_first_and_repeated_run(self):
        self.source.close()
        self.monitor.close()
        first = run_sample(self.source.path, self.monitor.path)
        self.assertEqual(first.status, 'ok')
        self.assertEqual(first.detail['initial_listen'], {'status': 'waiting'})
        self.assertEqual(first.detail['partial_finish'], {'status': 'pending_finish', 'missing': [3]})
        self.assertEqual(first.detail['personal']['A']['samples'], [8, 8, 8])
        self.assertEqual(first.detail['personal']['C']['samples'], [6, 0, 8])
        self.assertEqual(first.detail['archive']['program']['samples'], [10, 4, 10])
        counts = self._counts()
        self.assertEqual(counts, (1, 1, 9, 3, 4, 1, 2))
        second = run_sample(self.source.path, self.monitor.path)
        self.assertEqual(second.status, 'ok')
        self.assertEqual(second.ids, first.ids)
        self.assertEqual(second.detail['personal'], first.detail['personal'])
        self.assertEqual(second.detail['archive'], first.detail['archive'])
        self.assertEqual(self._counts(), counts)

    def test_sample_resumes_after_first_piece_received(self):
        sample = self._sample()
        config = self.invoke(self.source, '/soundcheck', body=sample['soundcheck'])
        binding = self.start(sample['recording_key'], configuration_id=config['configuration_id'])
        self.populate(binding, [8, 8], [6, 0], [None, None])
        head = self.issue(binding, 1, 2)['package']
        receipt = self.receive(head)
        self.source.close()
        self.monitor.close()
        result = run_sample(self.source.path, self.monitor.path)
        self.assertEqual(result.status, 'ok')
        self.assertEqual(result.ids['configuration_id'], config['configuration_id'])
        self.assertEqual(result.ids['recording_id'], binding['recording_id'])
        self.assertEqual(result.ids['monitor_packages'][0], head['package_id'])
        self.assertEqual(result.ids['monitor_segments'][0], head['segment_id'])
        self.assertEqual(result.ids['receipts'][0], receipt['receipt_id'])
        self.assertEqual(self._counts(), (1, 1, 9, 3, 4, 1, 2))

    def test_sample_preserves_manual_capture(self):
        sample = self._sample()
        config = self.invoke(self.source, '/soundcheck', body=sample['soundcheck'])
        binding = self.start(sample['recording_key'], configuration_id=config['configuration_id'])
        original = self.record(binding, 2, 'lc', 7)['entry']
        self.source.close()
        self.monitor.close()
        result = run_sample(self.source.path, self.monitor.path)
        self.assertEqual(result.status, 'skipped')
        self.assertEqual(result.detail['step'], 'record')
        self.assertEqual(result.detail['original'], original)
        self.assertEqual(self._counts(), (1, 1, 1, 0, 0, 0, 0))
        self.source.open()
        read = self.invoke(self.source, '/record', query={'recording_id': binding['recording_id'],
                                                         'beat': 2, 'microphone_id': 'lc'})
        self.assertEqual(read['entry']['sample'], 7)
