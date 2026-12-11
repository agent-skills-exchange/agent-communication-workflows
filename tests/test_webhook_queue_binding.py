"""Canonical wake function with fake leases, queue process and bridge actions."""
import ast
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from typing import Any, Dict
import unittest
from unittest.mock import Mock, patch

SOURCE = Path(__file__).parents[1] / 'skills/briar/scripts/webhook-wake-server.py'


class WebhookQueueBindingTests(unittest.TestCase):
    def setUp(self):
        tree = ast.parse(SOURCE.read_text())
        function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'emit_wake')
        self.events = []
        self.read = Mock(side_effect=lambda *a, **k: self.events.append('read'))
        self.log = Mock(side_effect=lambda text: self.events.append(text))
        self.namespace = {'sys': SimpleNamespace(path=[]), 'json': json, 'Dict': Dict, 'Any': Any,
            'LEASE_SCRIPT_DIR': Path('/synthetic/private/scripts'),
            'PENDING_HELPER': Path('/synthetic/private/scripts/pending.py'),
            'log': self.log, 'mark_read_on_bridge': self.read}
        exec(compile(ast.Module(body=[function], type_ignores=[]), str(SOURCE), 'exec'), self.namespace)
        self.emit = self.namespace['emit_wake']
        self.leases = SimpleNamespace(get_lease=Mock(return_value={'live': True,
            'owner_token': 'synthetic-owner', 'label': 'synthetic-label', 'pid': 123}))
        modules = patch.dict(sys.modules, {'briar_leases': self.leases})
        modules.start()
        self.addCleanup(modules.stop)
        self.wake = {'messageId': 'synthetic-message'}

    def test_queue_precedes_wake_and_read_with_exact_private_argv(self):
        def queued(*args, **kwargs):
            self.events.append('queue')
            return SimpleNamespace(stdout='{"new":true}')
        with patch.object(subprocess, 'run', side_effect=queued) as child:
            self.assertTrue(self.emit(self.wake, trust='known', chat='synthetic-chat', sender='synthetic-sender'))
        self.assertEqual(self.events[0], 'queue')
        self.assertTrue(self.events[1].startswith('AGENT_LOOP_WAKE_cursorpa_inbox '))
        self.assertEqual(self.events[2], 'read')
        command = child.call_args.args[0]
        self.assertEqual(command[:4], ['/usr/bin/python3', '/synthetic/private/scripts/pending.py', 'enqueue-json', '--status'])
        self.assertEqual(json.loads(command[4]), self.wake)
        self.assertEqual(child.call_args.kwargs, {'check': True, 'timeout': 5, 'capture_output': True, 'text': True})
        self.assertEqual(self.wake['lease_owner_token'], 'synthetic-owner')
        self.assertEqual(self.namespace['sys'].path, ['/synthetic/private/scripts'])

    def test_duplicate_suppresses_wake_and_read(self):
        with patch.object(subprocess, 'run', return_value=SimpleNamespace(stdout='{"new":false}')):
            self.assertFalse(self.emit(self.wake, trust='known', chat='chat', sender='sender'))
        self.assertTrue(self.events[0].startswith('webhook duplicate suppressed '))
        self.read.assert_not_called()

    def test_failed_or_malformed_queue_never_emits_wake_or_read(self):
        for error, output in ((RuntimeError('synthetic failure'), None), (None, 'not json')):
            with self.subTest(error=error, output=output):
                self.events.clear()
                with patch.object(subprocess, 'run', side_effect=error,
                                  return_value=SimpleNamespace(stdout=output)):
                    self.assertFalse(self.emit(self.wake, trust='known', chat='chat', sender='sender'))
                self.assertTrue(self.events[0].startswith('webhook pending enqueue failed; wake not emitted: '))
                self.read.assert_not_called()

    def test_unknown_and_banned_senders_are_never_marked_read(self):
        for trust in ('unknown', 'banned'):
            with patch.object(subprocess, 'run', return_value=SimpleNamespace(stdout='{"new":true}')):
                self.assertTrue(self.emit(self.wake, trust=trust, chat='chat', sender='sender'))
        self.read.assert_not_called()

    def test_missing_lease_retains_unowned_wake_fields(self):
        self.leases.get_lease.return_value = None
        with patch.object(subprocess, 'run', return_value=SimpleNamespace(stdout='{"new":true}')):
            self.assertTrue(self.emit(self.wake, trust='unknown', chat='chat', sender='sender'))
        self.assertTrue(self.wake['unowned'])
        for key in ('lease_owner_token', 'lease_label', 'lease_pid'):
            self.assertIsNone(self.wake[key])


if __name__ == '__main__':
    unittest.main()
