from copy import deepcopy

from tests.support import RadioCase, scenario


class MonitorTests(RadioCase):
    def test_v4_excludes_owner_before_mixing(self):
        binding = self.start()
        self.populate(binding, [8], [6], [None])
        package = self.issue(binding, 1, 1)['package']
        self.receive(package)
        results = {listener: self.listen(binding, listener, 1, 1) for listener in ('C', 'A', 'B')}
        expected = {'C': [6], 'A': [8], 'B': [10]}
        actual = {listener: result.get('samples') for listener, result in results.items()}
        self.assertEqual(actual, expected)
        self.assertEqual(results['A']['sources'], results['C']['sources'])
        self.assertEqual(results['A']['sources'][0]['segment_id'], package['segment_id'])
        scenario('v4', {'lecture': 8, 'A': 6, 'B': 'silence'}, expected, actual,
                 package['package_id'], results['A']['sources'][0]['package_id'],
                 ['production/monitor_mix.py', 'monitor/intake.py', 'monitor/coverage.py', 'monitor/playback.py'],
                 'C hears the interruption alone, A hears the unducked lecture, B hears 4 + 6.')

    def test_v4_invalid_request(self):
        binding = self.start(first_beat=2)
        self.populate(binding, [8], [None], [None])
        self.receive(self.issue(binding, 2, 2)['package'])
        self.listen(binding, 'outside', 2, 2, code=400)
        self.listen(binding, 'A', 3, 2, code=400)
        self.listen(binding, 'A', 1, 2, code=400)
        self.listen(binding, 'A', True, 2, code=400)

    def test_v6_only_delivers_complete_window(self):
        binding = self.start()
        self.populate(binding, [8, 8, 8], [6, 0, 8], [None, None, None])
        head = self.issue(binding, 1, 2)['package']
        tail = self.issue(binding, 3, 3)['package']
        complete = self.issue(binding, 1, 3)['package']
        self.receive(head)
        waiting = self.listen(binding, 'B', 1, 3)
        self.assertEqual(waiting, {'status': 'waiting'})
        self.receive(tail)
        result = self.listen(binding, 'B', 1, 3)
        other = self.new_monitor('one-piece.sqlite')
        other.open()
        self.receive(complete, service=other)
        one_piece = self.listen(binding, 'B', 1, 3, service=other)
        expected = [10, 4, 10]
        self.assertEqual(result['samples'], expected)
        self.assertEqual(result['samples'], one_piece['samples'])
        self.assertEqual(result['beats'], [1, 2, 3])
        self.assertEqual(result['beats'], one_piece['beats'])
        self.assertEqual([source['package_id'] for source in result['sources']],
                         [head['package_id'], head['package_id'], tail['package_id']])
        scenario('v6', {'received_first': [1, 2], 'received_later': [3]}, {'status': 'waiting'}, waiting,
                 expected, result['samples'], ['monitor/receipts.py', 'monitor/coverage.py', 'monitor/playback.py'],
                 'All three beats are required. B hears A, so each beat ducks and the last clips.')

    def test_v6_receipt_replay(self):
        binding = self.start()
        self.populate(binding, [8], [None], [None])
        package = self.issue(binding, 1, 1)['package']
        receipt = self.receive(package)
        self.monitor.reopen()
        self.assertEqual(self.receive(package), receipt)
        changed = deepcopy(package)
        changed['body']['extra'] = 1
        self.assertEqual(self.receive(changed, code=409)['status'], 'conflict')
        self.assertEqual(self.receive(package), receipt)
        self.assertEqual(self.listen(binding, 'A', 1, 1)['samples'], [8])
        program = self.issue(binding, 1, 1, 'program')['package']
        self.receive(program, code=400)

    def test_v6_foreign_take_cannot_fill_gap(self):
        first = self.start('first')
        second = self.start('second')
        self.populate(first, [8, 8, 8], [6, 0, 8], [None, None, None])
        self.populate(second, [2, 2, 2], [None, None, None], [None, None, None])
        head = self.issue(first, 1, 2)['package']
        foreign = self.issue(second, 3, 3)['package']
        tail = self.issue(first, 3, 3)['package']
        overlap = self.issue(first, 2, 3)['package']
        self.receive(head)
        self.receive(foreign)
        self.assertEqual(self.listen(first, 'B', 1, 3), {'status': 'waiting'})
        self.assertEqual(self.listen(second, 'B', 3, 3)['samples'], [2])
        self.receive(tail)
        self.receive(overlap)
        result = self.listen(first, 'B', 1, 3)
        self.assertEqual(result['samples'], [10, 4, 10])
        self.assertEqual([source['package_id'] for source in result['sources']],
                         [head['package_id'], head['package_id'], tail['package_id']])


class OfflineMonitorTests(RadioCase):
    use_process = True

    def test_v5_reopen_without_source(self):
        binding = self.start()
        self.populate(binding, [3, 5], [None, None], [None, None])
        package = self.issue(binding, 1, 2)['package']
        self.receive(package)
        before = self.listen(binding, 'A', 1, 2)
        self.assertEqual(before['samples'], [3, 5])
        self.source.close()
        self.monitor.reopen()
        after = self.listen(binding, 'A', 1, 2)
        self.assertEqual(after, before)
        self.assertEqual([source['segment_id'] for source in after['sources']], [package['segment_id']] * 2)

    def test_offline_middle_window_agrees_with_whole(self):
        binding = self.start()
        self.populate(binding, [8, 8, 12], [8, 0, 8], [0, 0, -8])
        middle = self.issue(binding, 2, 3)['package']
        whole = self.issue(binding, 1, 3)['package']
        program = self.issue(binding, 1, 3, 'program')['package']
        whole_service = self.new_monitor('whole.sqlite')
        whole_service.open()
        self.receive(middle)
        self.receive(whole, service=whole_service)
        self.source.close()
        self.monitor.reopen()
        whole_service.reopen()
        expected = {'A': [8, -2], 'B': [4, 10]}
        results = {listener: self.listen(binding, listener, 2, 3) for listener in expected}
        actual = {listener: reply.get('samples') for listener, reply in results.items()}
        self.assertEqual(actual, expected, 'RADIO_MONITOR_VALUE_MISMATCH')
        for listener, result in results.items():
            full = self.listen(binding, listener, 1, 3, service=whole_service)
            self.assertEqual(result['samples'], full['samples'][1:], 'RADIO_MONITOR_VALUE_MISMATCH')
            self.assertEqual(result['beats'], [2, 3])
        self.assertEqual(program['body']['samples'], [10, 4, 6])
        scenario('v5', {'first_listen': [2, 3], 'A': [8, 0, 8], 'B': [0, 0, -8], 'C': [8, 8, 12]},
                 expected, actual, [10, 4, 6], program['body']['samples'],
                 ['record/freeze.py', 'production/packages.py', 'monitor/receipts.py', 'monitor/playback.py'],
                 'Only A spoke on beat 1. On beat 3 the interruptions cancel in the program but each is active.')
