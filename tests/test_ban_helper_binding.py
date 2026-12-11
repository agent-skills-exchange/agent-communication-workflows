"""Synthetic runtime state and mocked child invocation, never an installed ban."""
import argparse
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).parents[1] / 'skills/briar/scripts/briar-ban.py'


class BanHelperBindingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='synthetic-ban-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        profile = SimpleNamespace(BAN_ROOT=self.root, STRIKES=self.root / 'strikes.json',
                                  BANNED=self.root / 'banned.json')
        with patch.dict(sys.modules, {'briar_whatsapp_site': profile}):
            spec = importlib.util.spec_from_file_location('synthetic_ban', SOURCE)
            self.m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.m)
        self.args = argparse.Namespace(jid='  Example@synthetic.invalid ', name='', trust='',
                                       reason='', penalty_seconds=42)

    def test_default_helper_is_canonical_neighbour(self):
        self.assertEqual(self.m.TIMEOUT_HELPER, SOURCE.resolve().with_name('briar-problem-timeout.py'))

    def test_private_binding_changes_only_child_path_and_preserves_argv(self):
        helper = self.root / 'private helper.py'
        self.m.TIMEOUT_HELPER = helper
        with patch.object(subprocess, 'check_call') as child, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.m.cmd_ban(self.args), 0)
        child.assert_called_once_with([sys.executable, str(helper), '--jid', self.args.jid,
            '--trust', 'known', '--seconds', '42', '--reason', 'banned'])
        state = json.loads(self.m.BANNED.read_text())['example']
        self.assertTrue(state['awaiting_alex'])
        self.assertEqual(state['jid'], 'Example@synthetic.invalid')
        self.assertEqual(state['reason'], 'second problem call-out')

    def test_timeout_failure_retains_original_warning_and_state_semantics(self):
        error = io.StringIO()
        with patch.object(subprocess, 'check_call', side_effect=RuntimeError('synthetic failure')), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(error):
            self.assertEqual(self.m.cmd_ban(self.args), 0)
        self.assertIn('warn: penalty apply failed: synthetic failure', error.getvalue())
        self.assertTrue(json.loads(self.m.BANNED.read_text())['example']['awaiting_alex'])

    def test_original_strike_name_and_explicit_policy_fields_are_retained(self):
        self.m.STRIKES.write_text(json.dumps({'example': {'name': 'Synthetic name'}}))
        self.args.trust, self.args.reason = 'synthetic-tier', 'Synthetic reason'
        with patch.object(subprocess, 'check_call') as child, contextlib.redirect_stdout(io.StringIO()):
            self.m.cmd_ban(self.args)
        state = json.loads(self.m.BANNED.read_text())['example']
        self.assertEqual((state['name'], state['prior_trust'], state['reason']),
                         ('Synthetic name', 'synthetic-tier', 'Synthetic reason'))
        self.assertIn('synthetic-tier', child.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
