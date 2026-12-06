"""Run the real dispatcher against inert temporary sibling helpers only."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from whatsapp_fixture import SCRIPTS

STUB = '''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
with Path(os.environ['BRIAR_TEST_DISPATCH_LOG']).open('a') as log:
    log.write(json.dumps({'script': Path(sys.argv[0]).name, 'args': sys.argv[1:]}) + '\\n')
'''


class WhatsappDispatcherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.scripts = self.root / 'source with spaces'
        self.scripts.mkdir()
        self.log = self.root / 'dispatch.jsonl'
        self.env = dict(os.environ, BRIAR_TEST_DISPATCH_LOG=str(self.log))
        for name in ('briar', 'cursorpa'):
            shutil.copy2(SCRIPTS / name, self.scripts / name)
        for name in ('cursorpa-who.py', 'cursorpa-last-sent.py', 'cursorpa-working.sh',
                     'cursorpa-pending.py', 'inbox-agent-watch.sh', 'briar-duty.py',
                     'briar-group-policy.py', 'briar-status.py', 'briar-preflight.py',
                     'briar-link-qr.py', 'briar-problem-timeout.py', 'briar-ban.py',
                     'briar-kill.sh', 'briar-list.py', 'briar-search.py', 'briar-slack',
                     'briar-send-cap-unlock.sh', 'briar-ssh-askpass-gui.sh'):
            path = self.scripts / name
            path.write_text(STUB)
            path.chmod(0o700)

    def run_dispatch(self, entry, *args):
        self.log.unlink(missing_ok=True)
        result = subprocess.run([str(self.scripts / entry), *args], env=self.env,
                                capture_output=True, text=True, timeout=10)
        records = [json.loads(row) for row in self.log.read_text().splitlines()] if self.log.exists() else []
        return result, records

    def test_existing_command_routes_and_argument_quoting(self):
        cases = {
            'who': ('cursorpa-who.py', []), 'inbox': ('cursorpa-who.py', []),
            'synopsis': ('cursorpa-who.py', ['--synopsis']),
            'last-sent': ('cursorpa-last-sent.py', []), 'lastsent': ('cursorpa-last-sent.py', []),
            'replay': ('cursorpa-last-sent.py', []), 'working': ('cursorpa-working.sh', []),
            'on-it': ('cursorpa-working.sh', []), 'pending': ('cursorpa-pending.py', []),
            'ack': ('cursorpa-pending.py', ['ack']), 'watch': ('inbox-agent-watch.sh', []),
            'duty': ('briar-duty.py', []), 'group': ('briar-group-policy.py', []),
            'status': ('briar-status.py', []), 'health': ('briar-status.py', []),
            'preflight': ('briar-preflight.py', []), 'link': ('briar-link-qr.py', []),
            'qr': ('briar-link-qr.py', []), 'timeout': ('briar-problem-timeout.py', []),
            'penalty': ('briar-problem-timeout.py', []),
            'timeout-clear': ('briar-problem-timeout.py', ['--clear']),
            'penalty-clear': ('briar-problem-timeout.py', ['--clear']),
            'ban': ('briar-ban.py', []), 'kill': ('briar-kill.sh', []), 'panic': ('briar-kill.sh', []),
            'list': ('briar-list.py', []), 'search': ('briar-search.py', []),
            'find': ('briar-search.py', []), 'slack': ('briar-slack', []),
        }
        for entry in ('briar', 'cursorpa'):
            for command, (script, prefix) in cases.items():
                with self.subTest(entry=entry, command=command):
                    result, records = self.run_dispatch(entry, command, 'one argument with spaces', '*.not-a-glob')
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(records, [{'script': script,
                        'args': prefix + ['one argument with spaces', '*.not-a-glob']}])

    def test_catchup_through_either_name_never_reemits_wakes(self):
        for entry in ('briar', 'cursorpa'):
            result, records = self.run_dispatch(entry, 'catchup', '180')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(records, [{'script': 'cursorpa-pending.py', 'args': ['seed', '--minutes', '180']}])
            self.assertIn('no wake re-emit', result.stderr)

    def test_legacy_unlock_never_invokes_even_present_credential_helpers(self):
        for entry in ('briar', 'cursorpa'):
            for command in ('send-cap', 'sendcap'):
                result, records = self.run_dispatch(entry, command, 'unlock')
                self.assertEqual(result.returncode, 2)
                self.assertIn('unsupported', result.stderr)
                self.assertEqual(records, [])

    def test_diagnose_preserves_status_and_duty_sequence(self):
        result, records = self.run_dispatch('briar', 'diagnose')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(records, [{'script': 'briar-status.py', 'args': []},
                                   {'script': 'briar-duty.py', 'args': ['status']}])

    def test_help_and_unknown_command_never_invoke_helpers(self):
        for entry in ('briar', 'cursorpa'):
            result, records = self.run_dispatch(entry, '--help')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn('--alex-approved', result.stdout)
            self.assertNotIn('--replace-supervisor', result.stdout)
            self.assertEqual(records, [])
            result, records = self.run_dispatch(entry, 'not-a-command')
            self.assertEqual(result.returncode, 2)
            self.assertEqual(records, [])

    def test_symlink_entrypoint_still_uses_only_its_packaged_siblings(self):
        (self.scripts / 'linked-alias').symlink_to(self.scripts / 'cursorpa')
        result, records = self.run_dispatch('linked-alias', 'who', 'Example')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(records, [{'script': 'cursorpa-who.py', 'args': ['Example']}])


if __name__ == '__main__':
    unittest.main()
