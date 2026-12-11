"""Only refusal/help branches and the isolated stdin filter; never arms a watch."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from whatsapp_fixture import SCRIPTS

PREFIX = 'AGENT_LOOP_WAKE_cursorpa_inbox '
FOCUS = '120000000000000007@g.us'


class WhatsappWatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.script = self.root / 'inbox-agent-watch.sh'
        shutil.copy2(SCRIPTS / self.script.name, self.script)
        self.filter = SCRIPTS / 'inbox_watch_filter.py'

    def run_watch_refusal(self, *args, disabled=False):
        env = dict(os.environ, CURSORPA_INBOX_WATCH='0' if disabled else '1',
                   XDG_RUNTIME_DIR=str(self.root), BRIAR_LEASE_TOKEN_FILE_PATH=str(self.root / 'must-not-create'))
        result = subprocess.run([str(self.script), *args], env=env,
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(list(self.root.iterdir()), [self.script])
        return result

    def filter_lines(self, wakes, *, focus=FOCUS, token='owner-test', allow_all=''):
        env = dict(os.environ, BRIAR_WATCH_FOCUS_JIDS=focus, BRIAR_OWNER_TOKEN=token,
                   BRIAR_WATCH_ALLOW_ALL=allow_all)
        lines = ['not a wake', PREFIX + '{malformed']
        lines.extend(PREFIX + json.dumps(wake) for wake in wakes)
        result = subprocess.run([sys.executable, '-I', '-B', str(self.filter)],
            input='\n'.join(lines) + '\n', env=env, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        return [json.loads(line[len(PREFIX):]) for line in result.stdout.splitlines()]

    def test_shell_invokes_the_separate_filter_not_dynamic_python_source(self):
        text = self.script.read_text()
        self.assertIn('FILTER_PY="$ROOT/inbox_watch_filter.py"', text)
        self.assertIn('/usr/bin/python3 "$FILTER_PY"', text)
        self.assertNotIn('filter_python=', text)

    def test_claim_options_keep_spaces_and_shell_punctuation_as_single_arguments(self):
        # Execute argument parsing only;stop before any token file,lease or watch.
        prefix = self.script.read_text().split('if [[ -n "${BRIAR_LEASE_TOKEN_FILE_PATH:-}" ]]; then')[0]
        probe = self.root / 'parse-only.sh'
        probe.write_text(prefix + '\nprintf "%s\\0" "${CLAIM_ARGS[@]}"\n')
        env = dict(os.environ, CURSORPA_INBOX_WATCH='1')
        label = 'Synthetic label ; $(must-not-execute)'
        hint = 'Synthetic hint with spaces'
        result = subprocess.run(['bash', str(probe), '--focus', FOCUS,
            '--label', label, '--session-hint', hint], env=env, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.decode().split('\0')[:-1],
            ['--focus', FOCUS, '--label', label, '--session-hint', hint])
        self.assertEqual(sorted(path.name for path in self.root.iterdir()),
                         ['inbox-agent-watch.sh', 'parse-only.sh'])

    def test_bare_and_removed_all_scope_options_refuse_before_claim_or_file_creation(self):
        for args in ((), ('--all',), ('--alex-asked-all',), ('--all', '--alex-asked-all'),
                     ('--focus', FOCUS, '--alex-asked-all')):
            with self.subTest(args=args):
                result = self.run_watch_refusal(*args)
                self.assertEqual(result.returncode, 2)

    def test_disable_and_help_paths_do_not_start_any_runtime_work(self):
        self.assertEqual(self.run_watch_refusal(disabled=True).returncode, 0)
        result = self.run_watch_refusal('--help')
        self.assertEqual(result.returncode, 0)
        self.assertNotIn('--alex-', result.stdout)
        self.assertNotIn('--all', result.stdout)

    def test_unknown_options_are_not_converted_to_focus_targets(self):
        result = self.run_watch_refusal('--not-a-supported-option')
        self.assertEqual(result.returncode, 2)
        self.assertIn('unsupported option', result.stderr)

    def test_filter_requires_exact_focus_and_owner_token(self):
        wakes = [{'chatJID': FOCUS, 'lease_owner_token': 'owner-test', 'messageId': 'owned'},
                 {'chatJID': FOCUS, 'lease_owner_token': 'wrong', 'messageId': 'wrong'},
                 {'chatJID': FOCUS, 'messageId': 'unstamped'},
                 {'chatJID': '120000000000000008@g.us', 'lease_owner_token': 'owner-test', 'messageId': 'other'}]
        self.assertEqual([wake['messageId'] for wake in self.filter_lines(wakes)], ['owned'])

    def test_environment_all_chat_hint_cannot_bypass_focus(self):
        wakes = [{'chatJID': '120000000000000008@g.us', 'lease_owner_token': 'owner-test'}]
        self.assertEqual(self.filter_lines(wakes, allow_all='1'), [])

    def test_non_object_json_is_ignored_without_crashing_filter(self):
        self.assertEqual(self.filter_lines([None, [], 'not-a-wake', 17, True]), [])

    def test_missing_focus_or_owner_token_denies_all(self):
        wakes = [{'chatJID': FOCUS, 'lease_owner_token': 'owner-test'}]
        for focus, token in (('', 'owner-test'), (FOCUS, ''), ('', '')):
            with self.subTest(focus=focus, token=token):
                self.assertEqual(self.filter_lines(wakes, focus=focus, token=token, allow_all='1'), [])


if __name__ == '__main__':
    unittest.main()
