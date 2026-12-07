from tests.support import RadioCase, configuration_payload, scenario


class SessionTests(RadioCase):
    def test_v1_same_seat_and_peak(self):
        tested = self.soundcheck()
        peak = next(report for report in tested['reports'] if report['microphone_id'] == 'lc')
        expected_peak = {'microphone_id': 'lc', 'peak': 12, 'clips': True}
        self.assertEqual(peak, expected_peak)
        opened = self.start(configuration_id=tested['configuration_id'])
        configuration = opened['configuration']
        actual = {mic['microphone_id']: mic['owner'] for mic in configuration['microphones']}
        expected = {'ia': 'A', 'ib': 'B', 'lc': 'C'}
        self.assertEqual(actual, expected)
        self.assertEqual(configuration['configuration_id'], tested['configuration_id'])
        self.assertTrue(configuration['frozen'])
        self.assertEqual(configuration['roster']['seats'][0]['people'], ['A', 'B'])
        scenario('v1', configuration_payload(), expected_peak, peak, expected, actual,
                 ['session/roster.py', 'session/soundcheck.py', 'production/levels.py', 'session/opening.py'],
                 'The reader microphone has trials 8 and 12, and the two desk microphones have distinct owners.')

    def test_v2_conflicting_owner_leaves_existing_configuration(self):
        valid = self.soundcheck()
        entries = configuration_payload()['microphones']
        conflicted = configuration_payload(configuration_key='bad', microphones=entries + [entries[0] | {'owner': 'B'}])
        refused = self.invoke(self.source, '/soundcheck', body=conflicted, code=400)
        self.assertNotIn('configuration_id', refused)
        opened = self.start(configuration_id=valid['configuration_id'])
        self.assertEqual(opened['configuration']['microphones'][0]['owner'], 'A')

    def test_v1_confirmed_revision(self):
        first = self.soundcheck()
        microphones = configuration_payload()['microphones']
        microphones[0] = microphones[0] | {'owner': 'B'}
        later = self.soundcheck(configuration_key='later', microphones=microphones)
        self.assertNotEqual(later['configuration_id'], first['configuration_id'])
        opened = self.start(configuration_id=first['configuration_id'])
        self.assertEqual(opened['configuration']['configuration_id'], first['configuration_id'])
        self.assertEqual(opened['configuration']['microphones'][0]['owner'], 'A')
        self.assertEqual(self.start(configuration_id=first['configuration_id']), opened)
        conflict = self.invoke(self.source, '/start', body={'configuration_id': later['configuration_id'],
                                                            'recording_key': 'take'}, code=409)
        self.assertNotIn('recording_id', conflict)

    def test_v1_unready(self):
        tested = self.soundcheck(samples={'ia': [0], 'ib': []})
        self.assertEqual(tested['status'], 'not_ready')
        self.assertEqual(tested['missing'], ['ib', 'lc'])
        self.assertNotIn('configuration_id', tested)
        result = self.invoke(self.source, '/start', body={'configuration_id': 'C1', 'recording_key': 'early'})
        self.assertEqual(result, {'status': 'not_ready'})
