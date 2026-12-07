"""Acceptance tests for the microphone-relay trial workflow."""
from copy import deepcopy
from pathlib import Path

from tests.relay_fixture import record_example
from tests.support import LocalService, RadioCase
from production.console import build_source_server


class RelayCase(RadioCase):
    def start_relay(self, key='relay-take', *, first_beat=1, policy=None):
        configuration_id = self.soundcheck()['configuration_id']
        result = self.invoke(self.source, '/start', body={'configuration_id': configuration_id,
                                                          'recording_key': key, 'first_beat': first_beat,
                                                          'mic_relay': True})
        self.assertEqual(result['status'], 'ok', result)
        self.assertTrue(result['mic_relay'])
        return result

    def relay(self, service, *, action, relay_id, request_id, code=200, **fields):
        body = {'action': action, 'relay_id': relay_id, 'request_id': request_id, **fields}
        return self.invoke(service, '/mic-relay', body=body, code=code)

    def relay_progress(self, service, relay_id, *, code=200):
        return self.invoke(service, '/mic-relay', query={'relay_id': relay_id}, code=code)

    def register(self, relay_id='RELAY-1', *, request_id='req-register', beats=(1, 2)):
        binding = self.start_relay()
        result = self.relay(self.source, action='register', relay_id=relay_id, request_id=request_id,
                            recording_id=binding['recording_id'], microphone_id='ia',
                            old_owner='A', new_owner='B', candidate_beats=list(beats))
        self.assertEqual(result, {'status': 'ok', 'relay_id': relay_id})
        return binding

    def issue_relay(self, binding, start, end):
        return self.invoke(self.source, '/issue', body={'recording_id': binding['recording_id'],
                                                        'kind': 'relay_monitor',
                                                        'start_beat': start, 'end_beat': end})


class RelayTrialTests(RelayCase):
    def test_start_flag_is_fixed_on_replay_and_conflicts(self):
        configuration_id = self.soundcheck()['configuration_id']
        body = {'configuration_id': configuration_id, 'recording_key': 'flagged', 'mic_relay': True}
        opened = self.invoke(self.source, '/start', body=body)
        self.assertTrue(opened['mic_relay'])
        replay = self.invoke(self.source, '/start', body=body)
        self.assertEqual(replay, opened)
        conflict = self.invoke(self.source, '/start', code=409,
                               body=body | {'mic_relay': False})
        self.assertEqual(conflict['status'], 'conflict')
        self.invoke(self.source, '/start', code=400, body=body | {'mic_relay': 'yes'})

    def test_ordinary_recording_rejects_relay_issue_and_vice_versa(self):
        ordinary = self.start('ordinary')
        self.populate(ordinary, [8], [6], [None])
        self.assertEqual(self.invoke(self.source, '/issue', code=409, body={
            'recording_id': ordinary['recording_id'], 'kind': 'relay_monitor',
            'start_beat': 1, 'end_beat': 1})['status'], 'conflict')
        trial = self.start_relay('trial')
        self.populate(trial, [8], [6], [None])
        self.assertEqual(self.invoke(self.source, '/issue', code=409, body={
            'recording_id': trial['recording_id'], 'kind': 'monitor',
            'start_beat': 1, 'end_beat': 1})['status'], 'conflict')
        # No relay order registered yet: relay issue is still refused.
        self.assertEqual(self.invoke(self.source, '/issue', code=409, body={
            'recording_id': trial['recording_id'], 'kind': 'relay_monitor',
            'start_beat': 1, 'end_beat': 1})['status'], 'conflict')

    def test_register_validation_and_idempotency(self):
        binding = self.start_relay()
        base = {'recording_id': binding['recording_id'], 'microphone_id': 'ia',
                'old_owner': 'A', 'new_owner': 'B', 'candidate_beats': [1, 2]}
        ok = self.relay(self.source, action='register', relay_id='R1', request_id='q1', **base)
        self.assertEqual(ok, {'status': 'ok', 'relay_id': 'R1'})
        # Same order, same request id and params: original result is reclaimed.
        self.assertEqual(self.relay(self.source, action='register', relay_id='R1',
                                    request_id='q1', **base), ok)
        # Same order with different params under a new request id still replays the registration.
        again = self.relay(self.source, action='register', relay_id='R1', request_id='q2', **base)
        self.assertEqual(again, ok)
        # Reusing the request id with different params is a conflict.
        self.relay(self.source, action='register', relay_id='R1', request_id='q1', code=409,
                   **(base | {'new_owner': 'C'}))
        # A different relay id with different params is rejected after first use.
        self.relay(self.source, action='register', relay_id='R2', request_id='q3', code=409,
                   **(base | {'new_owner': 'C'}))
        # Field-level problems are 400.
        self.relay(self.source, action='register', relay_id='R3', request_id='q4', code=400,
                   **(base | {'candidate_beats': [1, 3]}))
        self.relay(self.source, action='register', relay_id='R3', request_id='q5', code=409,
                   **(base | {'old_owner': 'B', 'new_owner': 'A'}))
        # Unknown recording reference is 404.
        self.relay(self.source, action='register', relay_id='R4', request_id='q6', code=404,
                   **(base | {'recording_id': 'R-nope'}))

    def test_dispatch_policy_hands_over_on_first_note(self):
        binding = self.register()
        policy = self.invoke(self.source, '/mic-relay/policy')
        self.assertEqual(policy, {'policy': 'dispatch'})
        progress = self.relay_progress(self.source, 'RELAY-1')
        self.assertTrue(progress['can_decide'])
        # Under the dispatch policy, signing out directly hands over without an ack.
        dispatched = self.relay(self.source, action='dispatch', relay_id='RELAY-1',
                                request_id='req-dispatch')
        self.assertEqual(dispatched['status'], 'ok')
        message = dispatched['message']
        self.assertEqual(message['type'], 'relay_dispatch')
        self.assertIsNone(message['prepare_id'])
        # An ack field must not be supplied on the dispatch policy.
        self.relay(self.source, action='dispatch', relay_id='RELAY-1', request_id='req-dispatch-ack',
                   code=409, ack={'type': 'relay_ack'})
        # The same request id reclaims the identical note.
        reclaimed = self.relay(self.source, action='dispatch', relay_id='RELAY-1',
                               request_id='req-dispatch')
        self.assertEqual(reclaimed, dispatched)
        # Studio can no longer decide first.
        self.relay(self.source, action='decide', relay_id='RELAY-1', request_id='req-late',
                   first_new_beat=1, code=409)
        accepted = self.relay(self.monitor, action='accept', relay_id='RELAY-1',
                              request_id='m-accept', message=message)
        self.assertEqual(accepted['status'], 'ok')
        self.assertEqual(accepted['message'], message)
        monitor_view = self.relay_progress(self.monitor, 'RELAY-1')
        self.assertTrue(monitor_view['can_decide'])
        decided = self.relay(self.monitor, action='decide', relay_id='RELAY-1',
                             request_id='m-decide', first_new_beat=2)
        decision = decided['decision']
        self.assertEqual(decision['decided_by'], 'monitor')
        self.assertEqual(decision['first_new_beat'], 2)
        self.assertEqual(decision['take_id'], binding['take_id'])
        # A second first-decision under another request id is a conflict.
        self.relay(self.monitor, action='decide', relay_id='RELAY-1', request_id='m-decide-other',
                   first_new_beat=1, code=409)
        # Out-of-candidate beats are rejected.
        self.relay(self.monitor, action='decide', relay_id='RELAY-1', request_id='m-decide-bad',
                   first_new_beat=3, code=409)
        # Studio reconciles the monitor decision and can never decide the opposite beat.
        reconciled = self.relay(self.source, action='reconcile', relay_id='RELAY-1',
                                request_id='s-reconcile', decision=decision)
        self.assertEqual(reconciled['decision'], decision)
        self.relay(self.source, action='decide', relay_id='RELAY-1', request_id='s-decide',
                   first_new_beat=1, code=409)
        source_view = self.relay_progress(self.source, 'RELAY-1')
        self.assertFalse(source_view['can_decide'])
        self.assertEqual(source_view['decision'], decision)

    def test_studio_can_decide_while_prepare_note_is_in_flight(self):
        binding = self.register(relay_id='PREP-1')
        prepared_server = LocalService(
            lambda path, port=0: build_source_server(path, port, 'prepared'),
            'production.console', self.root / 'prepared-source.sqlite')
        # The main source uses the default dispatch policy; drive a separate prepared-policy DB
        # through its API by registering a fresh trial there.
        prepared_server.open()
        self.addCleanup(prepared_server.close)
        configuration_id = self.invoke(prepared_server, '/soundcheck',
                                       body=self._soundcheck_body())['configuration_id']
        opened = self.invoke(prepared_server, '/start', body={
            'configuration_id': configuration_id, 'recording_key': 'prepared-take',
            'mic_relay': True})
        register_body = {'recording_id': opened['recording_id'], 'microphone_id': 'ia',
                         'old_owner': 'A', 'new_owner': 'B', 'candidate_beats': [1, 2]}
        self.assertEqual(self.invoke(prepared_server, '/mic-relay/policy'), {'policy': 'prepared'})
        self.invoke(prepared_server, '/mic-relay', body={'action': 'register', 'relay_id': 'P1',
                                                         'request_id': 'p-register', **register_body})
        # Dispatch without a prepare note first is refused.
        self.invoke(prepared_server, '/mic-relay', code=409,
                    body={'action': 'dispatch', 'relay_id': 'P1', 'request_id': 'p-dispatch-early'})
        prepare = self.invoke(prepared_server, '/mic-relay',
                              body={'action': 'prepare', 'relay_id': 'P1', 'request_id': 'p-prepare'})
        prepare_message = prepare['message']
        self.assertEqual(prepare_message['type'], 'relay_prepare')
        # Dispatch without the station ack waits (202), and replay keeps waiting.
        waiting = self.invoke(prepared_server, '/mic-relay', code=202,
                              body={'action': 'dispatch', 'relay_id': 'P1', 'request_id': 'p-dispatch'})
        self.assertEqual(waiting, {'status': 'waiting', 'relay_id': 'P1'})
        replay_waiting = self.invoke(prepared_server, '/mic-relay', code=202,
                                     body={'action': 'dispatch', 'relay_id': 'P1',
                                           'request_id': 'p-dispatch'})
        self.assertEqual(replay_waiting, waiting)
        # While the prepared note is in flight, the studio still decides first.
        decided = self.invoke(prepared_server, '/mic-relay',
                              body={'action': 'decide', 'relay_id': 'P1',
                                    'request_id': 'p-decide', 'first_new_beat': 1})
        decision = decided['decision']
        self.assertEqual(decision['first_new_beat'], 1)
        # Old prepare/ack path can no longer transfer authority.
        ack = self.relay(self.monitor, action='accept', relay_id='P1', request_id='m-prepare',
                         message=prepare_message)['ack']
        self.invoke(prepared_server, '/mic-relay', code=409,
                    body={'action': 'dispatch', 'relay_id': 'P1', 'request_id': 'p-dispatch-late',
                          'ack': ack})
        # The station reconciles the source decision.
        reconciled = self.relay(self.monitor, action='reconcile', relay_id='P1',
                                request_id='m-reconcile', decision=decision)
        self.assertEqual(reconciled['decision'], decision)
        self.assertFalse(self.relay_progress(self.monitor, 'P1')['can_decide'])

    def test_prepared_policy_full_happy_path(self):
        prepared_server = LocalService(
            lambda path, port=0: build_source_server(path, port, 'prepared'),
            'production.console', self.root / 'prepared-happy.sqlite')
        prepared_server.open()
        self.addCleanup(prepared_server.close)
        configuration_id = self.invoke(prepared_server, '/soundcheck',
                                       body=self._soundcheck_body())['configuration_id']
        opened = self.invoke(prepared_server, '/start', body={
            'configuration_id': configuration_id, 'recording_key': 'prepared-happy',
            'mic_relay': True})
        body = {'recording_id': opened['recording_id'], 'microphone_id': 'ia',
                'old_owner': 'A', 'new_owner': 'B', 'candidate_beats': [1, 2]}
        self.invoke(prepared_server, '/mic-relay', body={'action': 'register', 'relay_id': 'H1',
                                                         'request_id': 'h-register', **body})
        prepare = self.invoke(prepared_server, '/mic-relay',
                              body={'action': 'prepare', 'relay_id': 'H1', 'request_id': 'h-prepare'})
        prepare_message = prepare['message']
        accepted = self.relay(self.monitor, action='accept', relay_id='H1',
                              request_id='h-accept-prepare', message=prepare_message)
        ack = accepted['ack']
        self.assertEqual(ack['prepare_id'], prepare_message['message_id'])
        # Replaying the same accept returns the same ack.
        again = self.relay(self.monitor, action='accept', relay_id='H1',
                           request_id='h-accept-prepare', message=prepare_message)
        self.assertEqual(again, accepted)
        dispatched = self.invoke(prepared_server, '/mic-relay', body={
            'action': 'dispatch', 'relay_id': 'H1', 'request_id': 'h-dispatch', 'ack': ack})
        dispatch_message = dispatched['message']
        self.assertEqual(dispatch_message['prepare_id'], prepare_message['message_id'])
        self.relay(self.monitor, action='accept', relay_id='H1',
                   request_id='h-accept-dispatch', message=dispatch_message)
        decided = self.relay(self.monitor, action='decide', relay_id='H1',
                             request_id='h-decide', first_new_beat=1)
        reconciled = self.invoke(prepared_server, '/mic-relay', body={
            'action': 'reconcile', 'relay_id': 'H1', 'request_id': 'h-reconcile',
            'decision': decided['decision']})
        self.assertEqual(reconciled['decision'], decided['decision'])

    def test_lost_dispatch_reply_is_reclaimed_and_offline_decide_holds(self):
        self.register(relay_id='OFF-1')
        dispatched = self.relay(self.source, action='dispatch', relay_id='OFF-1',
                                request_id='off-dispatch')
        message = dispatched['message']
        # Simulate losing the reply by reopening the source service, then reclaim by request id.
        self.source.reopen()
        reclaimed = self.relay(self.source, action='dispatch', relay_id='OFF-1',
                               request_id='off-dispatch')
        self.assertEqual(reclaimed, dispatched)
        self.relay(self.monitor, action='accept', relay_id='OFF-1',
                   request_id='off-accept', message=message)
        self.source.close()
        decided = self.relay(self.monitor, action='decide', relay_id='OFF-1',
                             request_id='off-decide', first_new_beat=2)
        # Reopening the monitor (own DB) still shows the decision and forbids another.
        self.monitor.reopen()
        self.assertEqual(self.relay_progress(self.monitor, 'OFF-1')['decision'],
                         decided['decision'])
        self.relay(self.monitor, action='decide', relay_id='OFF-1', request_id='off-decide-again',
                   first_new_beat=1, code=409)
        self.source.open()
        self.relay(self.source, action='reconcile', relay_id='OFF-1', request_id='off-reconcile',
                   decision=decided['decision'])
        self.relay(self.source, action='decide', relay_id='OFF-1', request_id='off-source-decide',
                   first_new_beat=1, code=409)

    def test_relay_monitor_reception_rejects_mixed_families(self):
        binding = self.register(relay_id='MIX-1')
        record_example(self, binding)
        relay_package = self.issue_relay(binding, 2, 2)['package']
        self.receive(relay_package)
        # An ordinary monitor package for the same take cannot join the relay coverage.
        ordinary = self.invoke(self.source, '/issue', code=409, body={
            'recording_id': binding['recording_id'], 'kind': 'monitor',
            'start_beat': 2, 'end_beat': 2})
        self.assertEqual(ordinary['status'], 'conflict')
        # The relay package itself replays identically.
        self.assertEqual(self.receive(relay_package)['package_id'], relay_package['package_id'])

    def test_two_beat_example_listen_values_and_sources(self):
        binding = self.register(relay_id='TWO-1')
        record_example(self, binding)
        # Only the second beat's dedicated package arrives first.
        second = self.issue_relay(binding, 2, 2)['package']
        receipt = self.receive(second)
        listen_body = {
            'take_id': binding['take_id'],
            'session_id': binding['configuration']['roster']['session_id'],
            'start_beat': 1, 'end_beat': 2,
        }
        # Without a decision, every listen waits with no partial audio.
        for listener in ('A', 'B'):
            waiting = self.invoke(self.monitor, '/listen', code=202,
                                  body=listen_body | {'listener': listener})
            self.assertEqual(waiting, {'status': 'waiting'})
        # Run the dispatch handover and pick first new beat = 1.
        dispatched = self.relay(self.source, action='dispatch', relay_id='TWO-1',
                                request_id='two-dispatch')['message']
        self.relay(self.monitor, action='accept', relay_id='TWO-1',
                   request_id='two-accept', message=dispatched)
        decision_one = self.relay(self.monitor, action='decide', relay_id='TWO-1',
                                  request_id='two-decide-1', first_new_beat=1)['decision']
        self.relay(self.source, action='reconcile', relay_id='TWO-1',
                   request_id='two-reconcile-1', decision=decision_one)
        # Beat 1 has no dedicated receipt yet: the whole window still waits.
        waiting = self.invoke(self.monitor, '/listen', code=202,
                              body=listen_body | {'listener': 'A'})
        self.assertEqual(waiting, {'status': 'waiting'})
        # Beat 2 alone is audible: A hears [4], B hears [8] with the actual relay receipt as source.
        for listener, expected in (('A', [4]), ('B', [8])):
            result = self.invoke(self.monitor, '/listen',
                                 body=listen_body | {'listener': listener, 'start_beat': 2, 'end_beat': 2})
            self.assertEqual(result['samples'], expected)
            self.assertEqual(result['sources'], [{
                'beat': 2, 'package_id': second['package_id'],
                'segment_id': second['segment_id'], 'receipt_id': receipt['receipt_id'],
            }])
            self.assertEqual(result['decision'], decision_one)
        first = self.issue_relay(binding, 1, 1)['package']
        self.receive(first)
        full_a = self.invoke(self.monitor, '/listen', body=listen_body | {'listener': 'A'})
        full_b = self.invoke(self.monitor, '/listen', body=listen_body | {'listener': 'B'})
        # first_new_beat=1: beat 1 ia still belongs to A (old owner), new owner B from beat 2 on.
        self.assertEqual(full_a['samples'], [8, 4])
        self.assertEqual(full_b['samples'], [10, 8])
        self.assertEqual([source['package_id'] for source in full_a['sources']],
                         [first['package_id'], second['package_id']])
        # The program package still uses the original recording: [10, 4].
        program = self.issue(binding, 1, 2, 'program')['package']
        self.assertEqual(program['body']['samples'], [10, 4])

    def test_choice_two_switches_the_ducking_orientation(self):
        binding = self.register(relay_id='TWO-2')
        record_example(self, binding)
        second = self.issue_relay(binding, 2, 2)['package']
        self.receive(second)
        dispatched = self.relay(self.source, action='dispatch', relay_id='TWO-2',
                                request_id='d2')['message']
        self.relay(self.monitor, action='accept', relay_id='TWO-2', request_id='a2',
                   message=dispatched)
        decision = self.relay(self.monitor, action='decide', relay_id='TWO-2',
                              request_id='decide-2', first_new_beat=2)['decision']
        self.relay(self.source, action='reconcile', relay_id='TWO-2',
                   request_id='rec-2', decision=decision)
        result_a = self.invoke(self.monitor, '/listen', body={
            'take_id': binding['take_id'],
            'session_id': binding['configuration']['roster']['session_id'],
            'listener': 'A', 'start_beat': 2, 'end_beat': 2})
        result_b = self.invoke(self.monitor, '/listen', body={
            'take_id': binding['take_id'],
            'session_id': binding['configuration']['roster']['session_id'],
            'listener': 'B', 'start_beat': 2, 'end_beat': 2})
        # Spec worked example: first_new_beat=2 on beat 2 -> A hears [8], B hears [4].
        self.assertEqual(result_a['samples'], [8])
        self.assertEqual(result_b['samples'], [4])
        self.assertEqual(result_a['decision']['first_new_beat'], 2)

    def test_unknown_relay_and_cross_order_requests(self):
        self.relay_progress(self.source, 'GHOST', code=404)
        self.relay_progress(self.monitor, 'GHOST', code=404)
        self.relay(self.monitor, action='decide', relay_id='GHOST', request_id='x',
                   first_new_beat=1, code=404)
        binding = self.register(relay_id='CROSS-1')
        # A station-side accept carrying mismatched identity against a known order is a 400.
        prepare = self.relay(self.source, action='prepare', relay_id='CROSS-1',
                             request_id='cross-prepare')
        self.relay(self.monitor, action='accept', relay_id='CROSS-1', request_id='cross-accept',
                   message=prepare['message'])
        bad_message = {
            'type': 'relay_dispatch', 'message_id': 'dispatch:CROSS-1:bad', 'relay_id': 'CROSS-1',
            'recording_id': binding['recording_id'], 'take_id': binding['take_id'],
            'microphone_id': 'ia', 'old_owner': 'A', 'new_owner': 'C',
            'candidate_beats': [1, 2], 'prepare_id': None,
        }
        self.relay(self.monitor, action='accept', relay_id='CROSS-1', request_id='bad-accept',
                   message=bad_message, code=400)

    def test_relay_package_envelope_carries_order_identity(self):
        binding = self.register(relay_id='ENV-1')
        record_example(self, binding)
        package = self.issue_relay(binding, 2, 2)['package']
        self.assertEqual(package['kind'], 'relay_monitor')
        self.assertEqual(package['relay_id'], 'ENV-1')
        self.assertEqual(package['microphone_id'], 'ia')
        self.assertEqual(package['old_owner'], 'A')
        self.assertEqual(package['new_owner'], 'B')
        self.assertEqual(package['candidate_beats'], [1, 2])
        self.assertTrue(package['package_id'].startswith('relay_monitor:'))
        # Reissuing the same window returns the identical envelope and id.
        self.assertEqual(self.issue_relay(binding, 2, 2)['package'], package)
        # Ordinary packages never carry relay fields on the wire.
        program = self.issue(binding, 2, 2, 'program')['package']
        self.assertNotIn('relay_id', program)
        self.assertNotIn('candidate_beats', program)

    def test_candidate_beats_are_measured_from_the_first_recorded_beat(self):
        configuration_id = self.soundcheck()['configuration_id']
        opened = self.invoke(self.source, '/start', body={'configuration_id': configuration_id,
                                                          'recording_key': 'offset', 'first_beat': 5,
                                                          'mic_relay': True})
        binding = opened
        body = {'recording_id': binding['recording_id'], 'microphone_id': 'ia',
                'old_owner': 'A', 'new_owner': 'B', 'candidate_beats': [5, 6]}
        ok = self.relay(self.source, action='register', relay_id='OFF-1', request_id='off', **body)
        self.assertEqual(ok['relay_id'], 'OFF-1')
        # Beats before the first recorded beat are field errors.
        self.relay(self.source, action='register', relay_id='OFF-2', request_id='off-bad',
                   code=400, **(body | {'candidate_beats': [4, 5]}))

    def test_unknown_actions_and_bad_fields_are_rejected(self):
        self.register(relay_id='ACT-1')
        # Monitor-only action on the studio and vice versa.
        self.relay(self.source, action='accept', relay_id='ACT-1', request_id='a1',
                   message={}, code=400)
        self.relay(self.monitor, action='register', relay_id='ACT-1', request_id='a2',
                   recording_id='x', code=400)
        # Unknown action is a field error.
        self.relay(self.source, action='frobnicate', relay_id='ACT-1', request_id='a3',
                   code=400)
        # decide on an unknown order is 404.
        self.relay(self.source, action='decide', relay_id='NOPE', request_id='a4',
                   first_new_beat=1, code=404)

    def test_registration_requires_trial_flag_listeners_and_owner(self):
        configuration_id = self.soundcheck()['configuration_id']
        ordinary = self.invoke(self.source, '/start',
                               body={'configuration_id': configuration_id, 'recording_key': 'plain'})
        base = {'recording_id': ordinary['recording_id'], 'microphone_id': 'ia',
                'old_owner': 'A', 'new_owner': 'B', 'candidate_beats': [1, 2]}
        # Ordinary recording cannot carry a relay order.
        self.relay(self.source, action='register', relay_id='X1', request_id='x1',
                   code=409, **base)
        trial = self.start_relay('flagged-again')
        # New owner outside the frozen listener roster.
        self.relay(self.source, action='register', relay_id='X2', request_id='x2', code=409,
                   **(base | {'recording_id': trial['recording_id'], 'new_owner': 'Z'}))
        # Same person as old and new owner.
        self.relay(self.source, action='register', relay_id='X3', request_id='x3', code=409,
                   **(base | {'recording_id': trial['recording_id'], 'new_owner': 'A'}))
        # Microphone not owned by the declared old owner in the frozen configuration.
        self.relay(self.source, action='register', relay_id='X4', request_id='x4', code=409,
                   **(base | {'recording_id': trial['recording_id'], 'old_owner': 'B',
                              'new_owner': 'A'}))
        # An explanation microphone cannot be handed over.
        self.relay(self.source, action='register', relay_id='X5', request_id='x5', code=409,
                   **(base | {'recording_id': trial['recording_id'], 'microphone_id': 'lc',
                              'old_owner': 'C', 'new_owner': 'A'}))
        # Non-adjacent or non-positive candidate beats.
        self.relay(self.source, action='register', relay_id='X6', request_id='x6', code=400,
                   **(base | {'recording_id': trial['recording_id'], 'candidate_beats': [1, 3]}))
        self.relay(self.source, action='register', relay_id='X7', request_id='x7', code=400,
                   **(base | {'recording_id': trial['recording_id'], 'candidate_beats': [1]}))

    def _soundcheck_body(self):
        from tests.support import configuration_payload
        return configuration_payload()


class RelayPersistenceTests(RelayCase):
    use_process = True

    def test_full_handover_survives_service_restarts(self):
        binding = self.register(relay_id='PERSIST-1')
        record_example(self, binding)
        second = self.issue_relay(binding, 2, 2)['package']
        self.receive(second)
        dispatched = self.relay(self.source, action='dispatch', relay_id='PERSIST-1',
                                request_id='p-dispatch')['message']
        # Restart both real subprocess services before the station installs the note.
        self.source.reopen()
        self.monitor.reopen()
        reclaimed = self.relay(self.source, action='dispatch', relay_id='PERSIST-1',
                               request_id='p-dispatch')
        self.assertEqual(reclaimed['message'], dispatched)
        self.relay(self.monitor, action='accept', relay_id='PERSIST-1',
                   request_id='p-accept', message=dispatched)
        decision = self.relay(self.monitor, action='decide', relay_id='PERSIST-1',
                              request_id='p-decide', first_new_beat=1)['decision']
        self.monitor.reopen()
        view = self.relay_progress(self.monitor, 'PERSIST-1')
        self.assertEqual(view['decision'], decision)
        self.source.close()
        self.relay(self.monitor, action='decide', relay_id='PERSIST-1',
                   request_id='p-decide-other', first_new_beat=2, code=409)
        self.source.open()
        self.relay(self.source, action='reconcile', relay_id='PERSIST-1',
                   request_id='p-reconcile', decision=decision)
        self.relay(self.source, action='decide', relay_id='PERSIST-1',
                   request_id='p-source-decide', first_new_beat=2, code=409)
        # Replay of a finished reconcile with the same request returns the same result.
        again = self.relay(self.source, action='reconcile', relay_id='PERSIST-1',
                           request_id='p-reconcile', decision=decision)
        self.assertEqual(again['decision'], decision)

    def test_tampered_envelope_and_reconcile_conflicts(self):
        binding = self.register(relay_id='TAMPER-1')
        record_example(self, binding)
        package = self.issue_relay(binding, 2, 2)['package']
        self.receive(package)
        changed = deepcopy(package)
        changed['body']['extra'] = 1
        self.assertEqual(self.receive(changed, code=409)['status'], 'conflict')
        dispatched = self.relay(self.source, action='dispatch', relay_id='TAMPER-1',
                                request_id='t-dispatch')['message']
        self.relay(self.monitor, action='accept', relay_id='TAMPER-1',
                   request_id='t-accept', message=dispatched)
        decision = self.relay(self.monitor, action='decide', relay_id='TAMPER-1',
                              request_id='t-decide', first_new_beat=1)['decision']
        # A monitor decision cannot be reconciled back on the monitor side.
        self.relay(self.monitor, action='reconcile', relay_id='TAMPER-1',
                   request_id='t-self-reconcile', decision=decision, code=409)
        # The valid reconcile succeeds and returns the identical receipt.
        ok = self.relay(self.source, action='reconcile', relay_id='TAMPER-1',
                        request_id='t-reconcile', decision=decision)
        self.assertEqual(ok['decision'], decision)
        # A later conflicting reconcile under another request id is refused.
        tampered = deepcopy(decision)
        tampered['first_new_beat'] = 2
        self.relay(self.source, action='reconcile', relay_id='TAMPER-1',
                   request_id='t-reconcile-late', decision=tampered, code=409)

    def test_waiting_listen_has_no_partial_audio_and_needs_special_receipts(self):
        binding = self.register(relay_id='WAIT-1')
        record_example(self, binding)
        # Decide first, but no dedicated package has been received.
        dispatched = self.relay(self.source, action='dispatch', relay_id='WAIT-1',
                                request_id='w-dispatch')['message']
        self.relay(self.monitor, action='accept', relay_id='WAIT-1',
                   request_id='w-accept', message=dispatched)
        decision = self.relay(self.monitor, action='decide', relay_id='WAIT-1',
                              request_id='w-decide', first_new_beat=1)['decision']
        self.relay(self.source, action='reconcile', relay_id='WAIT-1',
                   request_id='w-reconcile', decision=decision)
        body = {'take_id': binding['take_id'],
                'session_id': binding['configuration']['roster']['session_id'],
                'listener': 'A', 'start_beat': 2, 'end_beat': 2}
        self.assertEqual(self.invoke(self.monitor, '/listen', code=202, body=body),
                         {'status': 'waiting'})
        package = self.issue_relay(binding, 2, 2)['package']
        self.receive(package)
        result = self.invoke(self.monitor, '/listen', body=body)
        self.assertEqual(result['samples'], [4])
        # An out-of-roster listener remains a 400 field error.
        self.invoke(self.monitor, '/listen', code=400, body=body | {'listener': 'Z'})

