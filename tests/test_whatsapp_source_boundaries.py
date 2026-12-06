"""No host services or transport calls: temporary files and isolated imports only."""
import importlib
import importlib.util
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from whatsapp_fixture import configure, SCRIPTS


class WhatsappSourceBoundaryTests(unittest.TestCase):
    def test_missing_profile_cannot_be_bypassed_by_old_environment_selectors(self):
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ, BRIAR_SHARE_DIR=directory,
                       BRIAR_LEASES_PATH=directory + '/leases.json',
                       BRIAR_ALLOWLIST_PATH=directory + '/allow.json')
            for name in ('briar_leases.py', 'briar-duty.py', 'briar-group-policy.py',
                         'briar-list.py', 'briar-ban.py', 'briar-problem-timeout.py',
                         'briar-preflight.py', 'briar-status.py', 'cursorpa-pending.py',
                         'briar-link-qr.py', 'briar-search.py', 'cursorpa-who.py',
                         'cursorpa-last-sent.py', 'webhook-wake-server.py'):
                result = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS / name), '--help'],
                    env=env, capture_output=True, text=True, timeout=10)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('briar_whatsapp_site', result.stderr)
                self.assertEqual(list(Path(directory).iterdir()), [])

    def test_wrong_owner_cannot_release_or_heartbeat_a_live_lease(self):
        with tempfile.TemporaryDirectory() as directory:
            configure(Path(directory))
            import briar_leases
            leases = importlib.reload(briar_leases)
            lease = leases.claim(['120000000000000001@g.us'], pid=os.getpid())
            self.assertEqual(leases.heartbeat(lease['chat_jids'], owner_token='wrong', pid=os.getpid()), 0)
            self.assertEqual(leases.release(owner_token='wrong', pid=os.getpid()), [])
            self.assertFalse(leases.caller_is_owner(lease['chat_jids'][0], owner_token='wrong', pid=os.getpid())[0])
            self.assertTrue(leases.caller_is_owner(lease['chat_jids'][0], owner_token=lease['owner_token'])[0])
            self.assertEqual(leases.release(owner_token=lease['owner_token']), lease['chat_jids'])

    def test_expired_lease_can_be_reclaimed(self):
        with tempfile.TemporaryDirectory() as directory:
            configure(Path(directory))
            import briar_leases
            leases = importlib.reload(briar_leases)
            first = leases.claim(['120000000000000001@g.us'], pid=os.getpid())
            with leases.LeaseStore() as store:
                store.leases()[first['chat_jids'][0]]['expires_at'] = '2000-01-01T00:00:00Z'
            second = leases.claim(first['chat_jids'], pid=os.getpid())
            self.assertNotEqual(first['owner_token'], second['owner_token'])

    def test_wrong_owner_does_not_change_lease_contents(self):
        with tempfile.TemporaryDirectory() as directory:
            site = configure(Path(directory))
            import briar_leases
            leases = importlib.reload(briar_leases)
            owner = leases.claim(['120000000000000001@g.us'], pid=os.getpid())
            before = json.loads(site.LEASES.read_text())
            leases.heartbeat(owner['chat_jids'], owner_token='wrong')
            leases.release(owner_token='wrong')
            self.assertEqual(json.loads(site.LEASES.read_text()), before)

    def test_status_uses_only_mocked_process_observation(self):
        with tempfile.TemporaryDirectory() as directory:
            configure(Path(directory))
            import briar_leases
            leases = importlib.reload(briar_leases)
            with mock.patch.object(leases, 'list_watch_pids', return_value=[]) as observed:
                self.assertEqual(leases.status_snapshot()['watch_pids'], [])
                observed.assert_called_once_with()

    def test_lease_takeover_has_no_cli_approval_or_supervisor_override_flags(self):
        from whatsapp_fixture import run_cli
        with tempfile.TemporaryDirectory() as directory:
            for flag in ('--alex-approved', '--replace-supervisor'):
                result = run_cli(SCRIPTS / 'briar-duty.py', directory,
                                 'steal', '--focus', '120000000000000001@g.us', flag)
                self.assertEqual(result.returncode, 2)
                self.assertIn('unrecognized arguments', result.stderr)
            result = run_cli(SCRIPTS / 'briar-duty.py', directory,
                             'steal', '--focus', '120000000000000001@g.us')
            self.assertEqual(result.returncode, 2)
            self.assertIn('verified authority', result.stderr)
            self.assertFalse((Path(directory) / 'share').exists())

    def test_supervisor_session_hint_cannot_bypass_enabled_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            configure(Path(directory))
            import briar_leases
            importlib.reload(briar_leases)
            spec = importlib.util.spec_from_file_location('offline_whatsapp_duty', SCRIPTS / 'briar-duty.py')
            duty = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(duty)
            args = argparse.Namespace(focus=['120000000000000001@g.us'],
                session_hint='systemd-inbound-only', label='briar-systemd-spoof',
                pid=os.getpid(), owner_token='', token_file='')
            with mock.patch.object(duty, 'supervised_unit_for_jid', return_value='synthetic.service'), \
                 mock.patch.object(duty.leases, 'claim') as claim:
                self.assertEqual(duty.cmd_claim(args), 2)
                claim.assert_not_called()


if __name__ == '__main__':
    unittest.main()
