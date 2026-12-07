from tests.support import RadioCase, scenario


class HandoverTests(RadioCase):
    def test_v7_signed_program_survives_reopen_and_retry(self):
        binding = self.start()
        self.populate(binding, [8], [8], [None])
        package = self.issue(binding, 1, 1, 'program')['package']
        self.assertEqual(package['body']['samples'], [10])
        signed = self.finish(package)['release']
        self.source.reopen()
        again = self.invoke(self.source, '/finish', query={'release_id': signed['release_id']})['release']
        self.assertEqual(again, signed)
        self.assertEqual(self.finish(package)['release'], signed)
        self.assertEqual(again['program']['take_id'], binding['take_id'])
        self.assertEqual(again['program']['segment_id'], package['segment_id'])
        self.assertEqual(again['program']['samples'], [10])
        scenario('v7', {'explanation': 8, 'interruption': 8}, [10], package['body']['samples'],
                 [10], again['program']['samples'],
                 ['production/program.py', 'production/packages.py', 'handover/release.py', 'handover/archive.py'],
                 'Half of 8 plus 8 is 12, which clips to 10. The archived value is fixed.')

    def test_v7_negative_half(self):
        binding = self.start()
        self.populate(binding, [-9], [6], [None])
        program = self.issue(binding, 1, 1, 'program')['package']
        self.assertEqual(program['body']['samples'], [2])
        signed = self.finish(program)['release']
        self.source.reopen()
        restored = self.invoke(self.source, '/finish', query={'release_id': signed['release_id']})['release']
        self.assertEqual(restored, signed)
        self.assertEqual(restored['program']['samples'], [2])
        self.assertEqual(restored['program']['segment_id'], program['segment_id'])

    def test_v7_previous_beat(self):
        binding = self.start()
        self.populate(binding, [8, 8, 8], [6, 0, 0], [None, None, None])
        full = self.issue(binding, 1, 3, 'program')['package']
        middle = self.issue(binding, 2, 3, 'program')['package']
        self.assertEqual(full['body']['samples'], [10, 4, 8])
        self.assertEqual(middle['body']['samples'], [4, 8])
        self.assertEqual(self.finish(full)['release']['program']['samples'], [10, 4, 8])

    def test_v8_real_source_window_includes_silent_tail_and_gap(self):
        binding = self.start()
        self.populate(binding, [8, 8], [6, 0], [None, None])
        self.record(binding, 3, 'ib', None)
        partial = self.issue(binding, 1, 2, 'program')['package']
        waiting = self.finish(partial)
        expected_wait = {'status': 'pending_finish', 'missing': [3]}
        self.assertEqual(waiting, expected_wait)
        self.assertEqual(self.issue(binding, 1, 3, 'program'), {'status': 'waiting'})
        self.record(binding, 3, 'lc', None)
        self.record(binding, 3, 'ia', None)
        self.assertEqual(self.finish(partial), expected_wait)
        full = self.issue(binding, 1, 3, 'program')['package']
        signed = self.finish(full)['release']
        self.assertEqual(signed['required'], {'start_beat': 1, 'end_beat': 3})
        self.assertEqual(signed['program']['beats'], [1, 2, 3])
        self.assertEqual(signed['program']['samples'], [10, 4, 0])
        self.record(binding, 5, 'lc', None)
        self.assertEqual(self.finish(full)['release'], signed)
        wider = self.issue(binding, 1, 5, 'program')
        self.assertEqual(wider, {'status': 'waiting'})
        scenario('v8', {'candidate_beats': [1, 2], 'last_registered': 3}, expected_wait, waiting,
                 [1, 2, 3], signed['program']['beats'],
                 ['record/timeline.py', 'handover/completeness.py', 'handover/release.py', 'handover/archive.py'],
                 'A real third beat was registered as silence and remains part of the required program.')
