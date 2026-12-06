"""Offline receiver boundaries: synthetic state; no server, transport or worker."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from whatsapp_fixture import configure, SCRIPTS

GROUP = '120000000000000001@g.us'
PERSON = '15550000008@s.whatsapp.net'


class WebhookBoundaries(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.site = configure(self.root)
        spec = importlib.util.spec_from_file_location('offline_webhook', SCRIPTS / 'webhook-wake-server.py')
        self.wake = importlib.util.module_from_spec(spec)
        with mock.patch.dict(os.environ, CURSORPA_ADMIN_WORKING='0', CURSORPA_ADMIN_PROGRESS='0'), \
                mock.patch('threading.Thread.start', side_effect=AssertionError('thread started')), \
                mock.patch('threading.Timer.start', side_effect=AssertionError('timer started')), \
                mock.patch('http.server.ThreadingHTTPServer', side_effect=AssertionError('server started')), \
                mock.patch('urllib.request.urlopen', side_effect=AssertionError('network opened')), \
                mock.patch('subprocess.run', side_effect=AssertionError('child started')):
            spec.loader.exec_module(self.wake)

    def test_import_only_declares_receiver(self):
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertFalse(self.wake.ADMIN_WORKING_ENABLED)
        self.assertFalse(self.wake.ADMIN_PROGRESS_ENABLED)

    def test_group_post_requires_exact_true_and_exact_group(self):
        self.assertFalse(self.wake.group_post_allowed(GROUP))
        for value in (False, None, 'true', 1):
            self.site.ALLOWLIST.write_text(json.dumps({'groups': [{'jid': GROUP, 'post_allowed': value}]}))
            self.assertFalse(self.wake.group_post_allowed(GROUP))
        self.site.ALLOWLIST.write_text(json.dumps({'groups': [{'jid': GROUP, 'post_allowed': True}]}))
        self.assertTrue(self.wake.group_post_allowed(GROUP))
        self.assertFalse(self.wake.group_post_allowed(PERSON))
        self.assertFalse(self.wake.group_post_allowed('120000000000000002@g.us'))
        self.site.ALLOWLIST.write_text('broken JSON')
        self.assertFalse(self.wake.group_post_allowed(GROUP))

    def test_unknown_banned_redact_body_and_media_caption(self):
        for trust in ('unknown', 'banned'):
            self.assertEqual(self.wake.agent_safe_excerpt(trust, 'private body'), '[redacted]')
            self.assertEqual(self.wake.agent_safe_media(trust, 'audio private caption'), 'audio')
            self.assertEqual(self.wake.agent_safe_media(trust, 'image private caption'), 'media')
            self.assertEqual(self.wake.agent_safe_media(trust, ''), 'text')
        self.assertEqual(self.wake.agent_safe_excerpt('known', 'synthetic body'), 'synthetic body')

    def test_enabled_auth_checks_token_not_role_or_presence(self):
        token = 'synthetic-test-token-only'
        with mock.patch.dict(os.environ, CURSORPA_WEBHOOK_AUTH='1'), \
                mock.patch.object(self.wake, '_bridge_token', return_value=token):
            self.assertFalse(self.wake._authorized_webhook({}))
            self.assertFalse(self.wake._authorized_webhook({'X-Bridge-Token': 'wrong'}))
            self.assertTrue(self.wake._authorized_webhook({'X-Bridge-Token': token}))
            self.assertTrue(self.wake._authorized_webhook({'Authorization': 'Bearer ' + token}))
        with mock.patch.dict(os.environ, CURSORPA_WEBHOOK_AUTH='1'), \
                mock.patch.object(self.wake, '_bridge_token', return_value='short'):
            self.assertFalse(self.wake._authorized_webhook({'X-Bridge-Token': 'short'}))

    def test_original_auth_disable_remains_an_explicit_unresolved_gap(self):
        # Source-preservation evidence, not approval of this deployment posture.
        with mock.patch.dict(os.environ, CURSORPA_WEBHOOK_AUTH='0'):
            self.assertTrue(self.wake._authorized_webhook({}))

    def emit(self, result, trust='known'):
        leases = SimpleNamespace(get_lease=mock.Mock(return_value=None))
        with mock.patch.dict(sys.modules, briar_leases=leases), \
                mock.patch('subprocess.run', **result) as enqueue, \
                mock.patch.object(self.wake, 'log') as log, \
                mock.patch.object(self.wake, 'mark_read_on_bridge') as mark:
            emitted = self.wake.emit_wake({'messageId': 'synthetic-mid'}, trust=trust, chat=PERSON, sender=PERSON)
        return emitted, enqueue, log, mark

    def test_enqueue_failure_never_emits_or_marks_read(self):
        emitted, _, log, mark = self.emit({'side_effect': subprocess.TimeoutExpired('synthetic', 5)})
        self.assertFalse(emitted)
        mark.assert_not_called()
        self.assertFalse(any('AGENT_LOOP_WAKE' in str(call) for call in log.call_args_list))

    def test_duplicate_never_emits_or_marks_read(self):
        emitted, _, log, mark = self.emit({'return_value': SimpleNamespace(stdout='{"new":false}')})
        self.assertFalse(emitted)
        mark.assert_not_called()
        self.assertFalse(any('AGENT_LOOP_WAKE' in str(call) for call in log.call_args_list))

    def test_new_wake_queues_through_packaged_sibling_before_mark_read(self):
        emitted, enqueue, log, mark = self.emit({'return_value': SimpleNamespace(stdout='{"new":true}')})
        self.assertTrue(emitted)
        self.assertEqual(Path(enqueue.call_args.args[0][1]), SCRIPTS / 'cursorpa-pending.py')
        self.assertTrue(any('AGENT_LOOP_WAKE' in str(call) for call in log.call_args_list))
        mark.assert_called_once()

    def test_unknown_new_wake_never_marks_read(self):
        emitted, _, _, mark = self.emit({'return_value': SimpleNamespace(stdout='{"new":true}')}, trust='unknown')
        self.assertTrue(emitted)
        mark.assert_not_called()

    def test_rate_limit_counts_suppression_then_releases(self):
        with mock.patch.object(self.wake.time, 'time', return_value=1000):
            self.assertEqual(self.wake.check_rate_limit('known', PERSON, PERSON, 10), (True, 0, None))
        with mock.patch.object(self.wake.time, 'time', return_value=1001):
            allowed, suppressed, retry = self.wake.check_rate_limit('known', PERSON, PERSON, 10)
            self.assertFalse(allowed)
            self.assertEqual(suppressed, 1)
            self.assertGreater(retry, 0)
        with mock.patch.object(self.wake.time, 'time', return_value=1011):
            allowed, suppressed, _ = self.wake.check_rate_limit('known', PERSON, PERSON, 10)
            self.assertTrue(allowed)
            self.assertEqual(suppressed, 1)


if __name__ == '__main__':
    unittest.main()
