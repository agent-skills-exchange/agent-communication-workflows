"""Offline temporary policy/moderation checks; no actual authority or transport."""
import argparse
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from whatsapp_fixture import configure, run_cli, SCRIPTS

JID = '120000000000000003@g.us'
PERSON = '15550000003@s.whatsapp.net'


class WhatsappPolicyBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.policy = self.root / 'allow.json'
        self.policy.write_text(json.dumps({'version': 1,
            'groups': [{'jid': JID, 'name': 'Example Group', 'post_allowed': False, 'converse': True}],
            'known': [{'jid': PERSON, 'name': 'Example Person', 'notes': 'keep note'}]}))

    def cli(self, name, *args):
        return run_cli(SCRIPTS / name, self.root, *args)

    def test_group_ambiguous_revocation_is_refused_without_policy_change(self):
        data = json.loads(self.policy.read_text())
        data['groups'].append(dict(data['groups'][0]))
        self.policy.write_text(json.dumps(data))
        before = self.policy.read_bytes()
        result = self.cli('briar-group-policy.py', 'deny-post', '--focus', 'Example Group')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('ambiguous group', result.stderr)
        self.assertEqual(self.policy.read_bytes(), before)

    def test_group_non_list_is_refused_without_policy_change(self):
        self.policy.write_text('{"groups": {}}')
        before = self.policy.read_bytes()
        result = self.cli('briar-group-policy.py', 'status')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('groups must be a list', result.stderr)
        self.assertEqual(self.policy.read_bytes(), before)

    def test_group_revocation_write_is_private_and_retains_converse(self):
        data = json.loads(self.policy.read_text())
        data['groups'][0]['post_allowed'] = True
        self.policy.write_text(json.dumps(data))
        result = self.cli('briar-group-policy.py', 'deny-post', '--focus', JID)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.policy.stat().st_mode & 0o777, 0o600)
        data = json.loads(self.policy.read_text())
        self.assertTrue(data['groups'][0]['converse'])
        self.assertFalse(data['groups'][0]['post_allowed'])
        self.assertEqual(data['version'], 2)

    def test_list_move_requires_verified_authority_without_policy_change(self):
        before = self.policy.read_bytes()
        result = self.cli('briar-list.py', 'move', '--jid', PERSON, '--to', 'work')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.policy.read_bytes(), before)

    def test_removed_list_approval_switch_is_rejected_without_policy_change(self):
        before = self.policy.read_bytes()
        result = self.cli('briar-list.py', 'move', '--jid', PERSON, '--to', 'work', '--alex-approved')
        self.assertEqual(result.returncode, 2)
        self.assertIn('unrecognized arguments', result.stderr)
        self.assertEqual(self.policy.read_bytes(), before)

    def test_list_status_does_not_change_policy(self):
        before = self.policy.read_bytes()
        result = self.cli('briar-list.py', 'status', '--jid', PERSON)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['tier'], 'known')
        self.assertEqual(self.policy.read_bytes(), before)

    def test_timeout_minimum_and_clear_preserve_unrelated_state(self):
        site = configure(self.root)
        site.RATE_STATE.parent.mkdir(parents=True)
        site.RATE_STATE.write_text(json.dumps({'extra': 'keep', 'chats': {'other': {'keep': True}}}))
        result = self.cli('briar-problem-timeout.py', '--jid', PERSON, '--trust', 'known', '--seconds', '-1')
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(site.RATE_STATE.read_text())
        entry = state['chats']['known:15550000003']
        self.assertGreaterEqual(entry['penalty_until'] - entry['penalty_set_ts'], 60)
        self.assertEqual(state['extra'], 'keep')
        self.assertEqual(state['chats']['other'], {'keep': True})
        result = self.cli('briar-problem-timeout.py', '--clear', '--jid', PERSON, '--trust', 'known')
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(site.RATE_STATE.read_text())
        self.assertNotIn('penalty_until', state['chats']['known:15550000003'])
        self.assertEqual(state['chats']['other'], {'keep': True})

    def test_ban_strike_and_unban_with_original_timeout_dependency(self):
        site = configure(self.root)
        spec = importlib.util.spec_from_file_location('offline_whatsapp_ban', SCRIPTS / 'briar-ban.py')
        ban = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ban)
        args = argparse.Namespace(jid=PERSON, name='Example Person', trust='known', reason='test',
                                  penalty_seconds=120, clear_strikes=True)

        def timeout_child(command):
            self.assertEqual(Path(command[1]), SCRIPTS / 'briar-problem-timeout.py')
            result = run_cli(command[1], self.root, *command[2:])
            self.assertEqual(result.returncode, 0, result.stderr)
            return 0

        with contextlib.redirect_stdout(io.StringIO()), mock.patch('subprocess.check_call', side_effect=timeout_child) as child:
            self.assertEqual(ban.cmd_strike(args), 0)
            self.assertEqual(ban.strike_count(PERSON), 1)
            self.assertEqual(ban.cmd_ban(args), 0)
            child.assert_called_once()
            self.assertTrue(ban.is_banned(PERSON))
            self.assertTrue(json.loads(site.BANNED.read_text())['15550000003']['awaiting_alex'])
            self.assertIn('penalty_until', json.loads(site.RATE_STATE.read_text())['chats']['known:15550000003'])
            self.assertEqual(ban.cmd_unban(args), 0)
            self.assertFalse(ban.is_banned(PERSON))
            self.assertEqual(ban.strike_count(PERSON), 0)


if __name__ == '__main__':
    unittest.main()
