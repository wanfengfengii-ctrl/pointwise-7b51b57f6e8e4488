from tests.support import RadioCase, scenario


class RecordTests(RadioCase):
    def test_v3_first_value_survives_conflicting_retry(self):
        binding = self.start()
        self.record(binding, 1, 'ia', None)
        self.record(binding, 1, 'ib', None)
        self.assertEqual(self.record(binding, 1, 'lc', 8)['entry']['sample'], 8)
        conflict = self.record(binding, 1, 'lc', 7, code=409)
        self.assertEqual(conflict['status'], 'conflict')
        self.assertEqual(conflict['entry']['sample'], 8)
        package = self.issue(binding, 1, 1)['package']
        taken = self.invoke(self.source, '/take', query={'segment_id': package['segment_id']})['take']
        original = next(entry for entry in taken['entries'] if entry['microphone_id'] == 'lc')
        self.assertEqual(taken['binding']['take_id'], binding['take_id'])
        self.assertEqual(original['sample'], 8)
        self.assertEqual(self.issue(binding, 1, 1)['package'], package)
        scenario('v3', {'beat': 1, 'first': 8, 'retry': 7}, 'conflict', conflict['status'], 8, original['sample'],
                 ['record/intake.py', 'record/takes.py', 'record/freeze.py', 'production/packages.py'],
                 'The first committed cell remains 8 in the frozen take.')

    def test_v3_identical_retry_and_explicit_silence(self):
        binding = self.start()
        first = self.record(binding, 1, 'ia', 0)
        retry = self.record(binding, 1, 'ia', 0)
        self.assertEqual(retry['status'], 'replayed')
        self.assertEqual(first['entry'], retry['entry'])
        conflict = self.record(binding, 1, 'ia', None, code=409)
        self.assertEqual(conflict['entry']['kind'], 'sample')
        silence = self.record(binding, 1, 'ib', None)
        self.assertEqual(silence['entry']['kind'], 'silence')
        self.assertIsNone(silence['entry']['sample'])
        self.assertEqual(self.record(binding, 1, 'ib', None)['entry'], silence['entry'])
        key = {'recording_id': binding['recording_id'], 'beat': 1, 'microphone_id': 'lc'}
        for sample in (None, True, 2.0):
            with self.subTest(sample=sample):
                self.invoke(self.source, '/record', body=key | {'sample': sample}, code=400)
        self.assertEqual(self.invoke(self.source, '/record', query=key), {'status': 'missing'})

    def test_v6_source_gap_and_watermark(self):
        binding = self.start()
        self.populate(binding, [8, 8], [6, 0], [None, None])
        self.record(binding, 3, 'lc', 8)
        self.assertEqual(self.record(binding, 3, 'ia', 8)['watermark'], 2)
        self.record(binding, 4, 'lc', 8)
        self.record(binding, 4, 'ia', 0)
        self.assertEqual(self.record(binding, 4, 'ib', None)['watermark'], 2)
        waiting = self.issue(binding, 1, 3)
        self.assertEqual(waiting, {'status': 'waiting'})
        self.assertEqual(self.issue(binding, 4, 4), {'status': 'waiting'})
        self.assertEqual(self.record(binding, 3, 'ib', None)['watermark'], 4)
        for start, end in ((1, 3), (4, 4)):
            self.assertEqual(self.issue(binding, start, end)['status'], 'ok')
        take_id = self.issue(binding, 1, 3)['package']['segment_id']
        take = self.invoke(self.source, '/take', query={'segment_id': take_id})['take']
        self.assertIn({'recording_id': binding['recording_id'], 'beat': 3, 'microphone_id': 'ib',
                       'kind': 'silence', 'sample': None}, take['entries'])
