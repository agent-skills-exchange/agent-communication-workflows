"""Offline source contracts only; never invoke a service or read real accounts."""
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
NAMES = {'google-drive-confidential-sharing', 'specialist-chat-channels', 'voice-turns', 'briar'}
LINK = re.compile(r'\[[^\]]*\]\(([^\s)]+)\)')


class PackageTests(unittest.TestCase):
    def test_ci_checker_dependency_is_bundled_and_immutable(self):
        workflow = (ROOT/'.github/workflows/validate.yml').read_text()
        self.assertIn('scripts/validate-marketplace.py', workflow)
        self.assertTrue((ROOT/'scripts/validate-marketplace.py').is_file())
        self.assertIn('39565f41e7743f64b3216106eabf9f7894aaf215', workflow)
        self.assertIn('persist-credentials: false', workflow)
        self.assertNotIn('actions/checkout@v4', workflow)

    def test_collection_and_complete_manifests(self):
        index = json.loads((ROOT/'dependencies.json').read_text())
        self.assertEqual(set(index['skills']), NAMES)
        self.assertEqual({p.name for p in (ROOT/'skills').iterdir()}, NAMES)
        for name in NAMES:
            path = ROOT/'skills'/name
            manifest = json.loads((path/'dependencies.json').read_text())
            self.assertEqual(manifest['schema_version'], 1)
            self.assertIn('guidance', manifest['features'])
            entry = (path/'SKILL.md').read_text()
            self.assertTrue(entry.startswith('---\nname: '+name+'\ndescription: '))
            self.assertIn('agent-skills-exchange-dependencies: dependencies.json', entry)
            self.assertEqual(index['skills'][name]['manifest'], 'skills/'+name+'/dependencies.json')

    def test_references_confined_and_complete(self):
        for path in ROOT.rglob('*.md'):
            for target in LINK.findall(path.read_text()):
                if '://' in target or target.startswith('#'):
                    continue
                actual = (path.parent/target.split('#')[0]).resolve()
                self.assertTrue(actual.is_relative_to(ROOT))
                self.assertTrue(actual.is_file())

    def test_no_private_bindings_or_executable_adapters(self):
        private = re.compile(r'/(?:home|Users)/[^/\s]+/|/data[_]drive/|192[.]168[.]|gdrive-aesl|active-esl[.]com|dynamicdevices[.]co[.]uk')
        for path in (ROOT/'skills').rglob('*'):
            self.assertFalse(path.is_symlink())
            if path.is_file():
                self.assertIn(path.suffix, {'.md', '.json', '.py', '.txt', '.sh', '.service', '.yaml', ''})
                if path.suffix == '.sh':
                    self.assertIn(path.name, {'install-briar-slack-lxc.sh', 'install-briar-slack-credential.sh', 'install-briar-telegram.sh', 'inbox-agent-watch.sh', 'stt-transcribe.sh'})
                if path.suffix == '.service':
                    self.assertIn(path.name, {'briar-slack.service', 'cursorpa-telegram-poll.service'})
                if path.suffix == '.yaml':
                    self.assertEqual(path.name, 'slack-app-manifest.example.yaml')
                if path.suffix == '.txt':
                    self.assertIn(path.name, {'requirements-slack.txt', 'requirements-telegram.txt'})
                if path.suffix == '':
                    self.assertIn(path.relative_to(ROOT).as_posix(), {
                        'skills/briar/scripts/briar-slack', 'skills/briar/scripts/briar-telegram',
                        'skills/briar/scripts/briar', 'skills/briar/scripts/cursorpa'})
                if path.suffix == '.py':
                    self.assertIn(path.relative_to(ROOT).as_posix(), {
                        'skills/voice-turns/scripts/turn_contracts.py',
                        'skills/briar/scripts/briar_bridge_http.py',
                        'skills/briar/scripts/home_event.py',
                        'skills/briar/scripts/briar-slack.py',
                        'skills/briar/scripts/briar-telegram.py',
                        'skills/briar/scripts/briar-telegram-window.py',
                        'skills/briar/scripts/briar_leases.py',
                        'skills/briar/scripts/briar-duty.py',
                        'skills/briar/scripts/briar-group-policy.py',
                        'skills/briar/scripts/briar-list.py',
                        'skills/briar/scripts/briar-ban.py',
                        'skills/briar/scripts/briar-problem-timeout.py',
                        'skills/briar/scripts/briar-preflight.py',
                        'skills/briar/scripts/briar-status.py',
                        'skills/briar/scripts/cursorpa-pending.py',
                        'skills/briar/scripts/briar-link-qr.py',
                        'skills/briar/scripts/inbox_watch_filter.py',
                        'skills/briar/scripts/briar-search.py',
                        'skills/briar/scripts/cursorpa-who.py',
                        'skills/briar/scripts/cursorpa-last-sent.py',
                        'skills/briar/scripts/webhook-wake-server.py',
                        'skills/briar/scripts/briar_slack_home.py',
                        'skills/briar/scripts/briar_slack_operator.py',
                        'skills/briar/scripts/briar_slack_post.py',
                        'skills/briar/scripts/briar_slack_privilege.py',
                        'skills/briar/scripts/briar_slack_verifier.py',
                        'skills/briar/scripts/briar_passkey_receipt.py'})
                self.assertIsNone(private.search(path.read_text()), str(path))

    def test_drive_dependencies_explicit_but_not_provisioned(self):
        root = ROOT/'skills/google-drive-confidential-sharing'
        manifest = json.loads((root/'dependencies.json').read_text())
        self.assertEqual({s['id'] for s in manifest['software']}, {'rclone', 'pandoc'})
        self.assertEqual(len(manifest['credentials']), 1)
        self.assertEqual(len(manifest['network']), 2)
        for software in manifest['software']:
            self.assertEqual(software['installation']['method'], 'preinstalled')
            self.assertTrue((root/software['installation']['instructions']).is_file())

    def test_all_drive_references_retained(self):
        root = ROOT/'skills/google-drive-confidential-sharing'
        for name in ('reference.md', 'setup-and-tooling.md', 'sync-pattern.md', 'comments-and-review.md'):
            self.assertTrue((root/name).is_file())

    def test_no_public_sharing_or_automatic_remote_fallback(self):
        root = ROOT/'skills/google-drive-confidential-sharing'
        entry = (root/'SKILL.md').read_text()
        self.assertIn('confidential packs must not use public/link sharing', entry)
        self.assertIn('Every exported line becomes visible', entry)
        self.assertIn('separate', entry)
        self.assertIn('do not fall back', (root/'setup-and-tooling.md').read_text())

    def test_single_review_inbox_and_no_implied_comment_approval(self):
        text = (ROOT/'skills/google-drive-confidential-sharing/comments-and-review.md').read_text()
        self.assertIn('one project inbox', text)
        self.assertIn('not permission to apply every suggested edit', text)

    def test_specialist_assignment_does_not_authorise_fanout(self):
        text = (ROOT/'skills/specialist-chat-channels/SKILL.md').read_text()
        self.assertIn('channel-specific bans on worker fan-out', text)
        self.assertIn('Remote tool execution and inference are different', text)
        self.assertIn('paused reviewer', text)
        self.assertIn('No live', text)
