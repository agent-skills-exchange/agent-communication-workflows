"""Installer/service source tests; no root, real installation or credentials."""
from pathlib import Path
import json
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).parents[1]
SKILL = ROOT / 'skills/briar'


class SlackPackagingTests(unittest.TestCase):
    def test_shell_syntax(self):
        for name in ['briar-slack', 'install-briar-slack-lxc.sh', 'install-briar-slack-credential.sh']:
            result = subprocess.run(['bash', '-n', str(SKILL / 'scripts' / name)],
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)

    def profile_check(self, directory):
        installer = (SKILL / 'scripts/install-briar-slack-lxc.sh').read_text()
        body = installer.split('require_private_profile() {', 1)[1].split(
            '\n}\nrequire_private_profile ', 1)[0]
        function = 'require_private_profile() {' + body + '\n}'
        # Execute only the extracted pure file/mode check, never the installer.
        return subprocess.run(['bash', '-c', function + '\nrequire_private_profile "$1"',
                               'profile-test', str(directory)],
                              capture_output=True, text=True, timeout=10)

    def test_missing_symlink_or_writable_profile_denied(self):
        with tempfile.TemporaryDirectory() as raw:
            directory = Path(raw)
            scripts = directory / 'scripts'
            scripts.mkdir()
            self.assertEqual(self.profile_check(directory).returncode, 2)
            profile = scripts / 'briar_slack_site.py'
            profile.write_text('# synthetic source, never executed\n')
            profile.chmod(0o600)
            self.assertEqual(self.profile_check(directory).returncode, 0)
            profile.chmod(0o622)
            self.assertEqual(self.profile_check(directory).returncode, 2)
            target = scripts / 'target.py'
            profile.rename(target)
            profile.symlink_to(target)
            self.assertEqual(self.profile_check(directory).returncode, 2)

    def test_installer_preserves_profile_custody_and_never_activates(self):
        source = (SKILL / 'scripts/install-briar-slack-lxc.sh').read_text()
        self.assertLess(source.index('require_private_profile "${source_directory}"'),
                        source.index('getent group briar-slack'))
        self.assertIn('install -o root -g briar-slack -m 0640', source)
        self.assertGreater(source.index('install -o root -g briar-slack -m 0640'),
                           source.index('chown -R root:root'))
        self.assertIn('systemctl daemon-reload', source)
        self.assertNotIn('systemctl enable', source)
        self.assertNotIn('systemctl start', source)

    def test_service_retains_isolation_and_profile_start_condition(self):
        source = (SKILL / 'systemd/briar-slack.service').read_text()
        for line in ['User=briar-slack', 'Group=briar-slack', 'UMask=0077',
                     'NoNewPrivileges=yes', 'ProtectSystem=strict', 'ProtectHome=yes',
                     'CapabilityBoundingSet=', 'AmbientCapabilities=',
                     'ReadWritePaths=/var/lib/briar-slack',
                     'ConditionPathExists=/opt/briar-slack/briar_slack_site.py']:
            self.assertIn(line, source)
        self.assertEqual(source.count('LoadCredentialEncrypted='), 3)

    def test_templates_are_synthetic_and_not_authority(self):
        identity = json.loads((SKILL / 'slack-identity.example.json').read_text())
        policy = json.loads((SKILL / 'slack-privilege-policy.example.json').read_text())
        self.assertEqual(identity['team_id'], 'T1234567890')
        self.assertEqual(policy['team_id'], 'TWORKSPACE')
        self.assertEqual(policy['owner_user_id'], 'UOWNER')
        manifest = (SKILL / 'slack-app-manifest.example.yaml').read_text()
        self.assertIn('Separately authorised AI communication adapter', manifest)
        self.assertNotIn('background_color:', manifest)


if __name__ == '__main__':
    unittest.main()
