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
        # Sourcing defines functions only; it must never invoke host installation.
        return subprocess.run(['bash', '-c', 'source "$1"; require_private_profile "$2"',
                               'profile-test', str(SKILL / 'scripts/install-briar-slack-lxc.sh'), str(directory)],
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

    def test_payload_preserves_private_and_public_tree_and_compatibility_paths(self):
        with tempfile.TemporaryDirectory() as raw:
            directory = Path(raw)
            private = directory / 'private'
            scripts = private / 'scripts'
            scripts.mkdir(parents=True)
            canonical = SKILL / 'scripts'
            names = ['briar-slack.py', 'briar_slack_home.py', 'briar_slack_privilege.py',
                     'briar_passkey_receipt.py', 'briar_slack_verifier.py',
                     'briar_slack_operator.py', 'briar_slack_post.py',
                     'briar-slack', 'install-briar-slack-credential.sh']
            for name in names:
                (scripts / name).write_text('# synthetic private adapter\n')
            (scripts / 'briar-slack.py').write_text(
                'from pathlib import Path\n'
                'public = Path(__file__).resolve().parents[3] / '
                '"packages/agent-communication-workflows/skills/briar/scripts/briar-slack.py"\n'
                'assert public.is_file(), "canonical source missing"\n'
                'print(public)\n')
            profile = scripts / 'briar_slack_site.py'
            profile.write_text('# synthetic private profile\n')
            profile.chmod(0o600)
            target = directory / 'runtime'
            result = subprocess.run(['bash', '-c',
                'source "$1"; install_slack_payload "$2" "$3" "$4"',
                'payload-test', str(canonical / 'install-briar-slack-lxc.sh'),
                str(private), str(canonical), str(target)],
                capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            private_root = target / 'skills/communication/briar/scripts'
            public_root = target / 'skills/packages/agent-communication-workflows/skills/briar/scripts'
            for name in names:
                self.assertEqual((private_root / name).read_bytes(), (scripts / name).read_bytes())
                self.assertEqual((public_root / name).read_bytes(), (canonical / name).read_bytes())
                self.assertEqual((target / name).resolve(), private_root / name)
            self.assertEqual((private_root / profile.name).stat().st_mode & 0o777, 0o640)
            self.assertEqual((public_root / 'home_event.py').read_bytes(),
                             (canonical / 'home_event.py').read_bytes())
            self.assertEqual((target / profile.name).resolve(), private_root / profile.name)
            launch = subprocess.run(['python3', '-I', '-B', str(target / 'briar-slack.py')],
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(launch.returncode, 0, launch.stderr)
            self.assertEqual(Path(launch.stdout.strip()), public_root / 'briar-slack.py')

    def test_incomplete_payload_denies_before_target_creation(self):
        with tempfile.TemporaryDirectory() as raw:
            directory = Path(raw)
            scripts = directory / 'private/scripts'
            scripts.mkdir(parents=True)
            profile = scripts / 'briar_slack_site.py'
            profile.write_text('# synthetic\n')
            profile.chmod(0o600)
            target = directory / 'runtime'
            result = subprocess.run(['bash', '-c',
                'source "$1"; install_slack_payload "$2" "$3" "$4"',
                'payload-test', str(SKILL / 'scripts/install-briar-slack-lxc.sh'),
                str(scripts.parent), str(SKILL / 'scripts'), str(target)],
                capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 2)
            self.assertIn('payload source missing or symlink', result.stderr)
            self.assertFalse(target.exists())

    def test_payload_refuses_destination_symlinks_without_touching_referent(self):
        with tempfile.TemporaryDirectory() as raw:
            directory = Path(raw)
            scripts = directory / 'private/scripts'
            scripts.mkdir(parents=True)
            for name in ['briar-slack.py', 'briar_slack_home.py', 'briar_slack_privilege.py',
                         'briar_passkey_receipt.py', 'briar_slack_verifier.py',
                         'briar_slack_operator.py', 'briar_slack_post.py',
                         'briar-slack', 'install-briar-slack-credential.sh']:
                (scripts / name).write_text('# synthetic adapter\n')
            profile = scripts / 'briar_slack_site.py'
            profile.write_text('# synthetic profile\n')
            profile.chmod(0o600)
            sentinel = directory / 'sentinel.py'
            sentinel.write_bytes(b'unchanged')
            for kind in ('directory', 'file'):
                with self.subTest(kind=kind):
                    target = directory / kind
                    private_root = target / 'skills/communication/briar/scripts'
                    private_root.parent.mkdir(parents=True)
                    if kind == 'directory':
                        external = directory / 'external'
                        external.mkdir()
                        private_root.symlink_to(external, target_is_directory=True)
                    else:
                        private_root.mkdir()
                        (private_root / 'briar-slack.py').symlink_to(sentinel)
                    result = subprocess.run(['bash', '-c',
                        'source "$1"; install_slack_payload "$2" "$3" "$4"',
                        'payload-test', str(SKILL / 'scripts/install-briar-slack-lxc.sh'),
                        str(scripts.parent), str(SKILL / 'scripts'), str(target)],
                        capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn('must not be a symlink', result.stderr)
                    self.assertEqual(sentinel.read_bytes(), b'unchanged')
                    self.assertFalse((target / 'skills/packages').exists())
                    if kind == 'directory':
                        self.assertEqual(list(external.iterdir()), [])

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
