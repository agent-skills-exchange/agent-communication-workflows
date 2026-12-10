"""Exact dependency alignment; package metadata grants no authority."""
import json
import hashlib
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class BriarDependencyPin(unittest.TestCase):
    def test_selected_ops_security_pin_preserves_scope_contract(self):
        manifest = json.loads((ROOT / 'skills/briar/dependencies.json').read_bytes())
        self.assertEqual(manifest['skills'], [{
            'id': 'ops-security',
            'source': 'https://github.com/agent-skills-exchange/agent-host-operations',
            'revision': 'e7db7696e62eff7b0de1e1cd095ea6d8cca4babd',
            'path': 'skills/ops-security',
            'package_sha256': 'ae3fe5a92ce7f95a7dde7bb983718d2ccf12ebc5ee87218c8bb1a8a4c0a04985',
            'required': True,
            'applies_to': ['telegram-window-source'],
            'features': ['scope-contract'],
        }])
        workflow = (ROOT / '.github/workflows/validate.yml').read_text()
        self.assertIn('repository: agent-skills-exchange/agent-host-operations\n'
                      '          ref: e7db7696e62eff7b0de1e1cd095ea6d8cca4babd', workflow)

    def test_auxiliary_lock_matches_the_selected_complete_package(self):
        ref = json.loads((ROOT/'skills/briar/dependencies.json').read_bytes())['skills'][0]
        lock = json.loads((ROOT/'skills/briar/host-operations.lock.json').read_bytes())
        self.assertEqual(lock['ref'], {key: ref[key] for key in ('id', 'source', 'revision', 'path', 'package_sha256')})
        self.assertEqual(len(lock['files']), 10)
        self.assertIn('scripts/approval_presentation.py', {row['path'] for row in lock['files']})
        canonical = json.dumps(sorted(lock['files'], key=lambda row: row['path']), sort_keys=True,
                               separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode()
        self.assertEqual(hashlib.sha256(b'agent-skills-exchange-package-v1\0'+canonical).hexdigest(), ref['package_sha256'])

    def fixture(self):
        path = ROOT/'tests/fixtures/briar_telegram_site.py'
        spec = importlib.util.spec_from_file_location('package_verification_fixture', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_all_locked_files_match_the_selected_test_checkout(self):
        fixture = self.fixture()
        self.assertEqual(fixture.CORE, Path(os.environ['BRIAR_TEST_HOST_OPERATIONS'])/'skills/ops-security/scripts/briar_comms_window.py')

    def test_each_non_helper_file_is_verified_before_loading_shared_code(self):
        fixture = self.fixture()
        lock = json.loads((ROOT/'skills/briar/host-operations.lock.json').read_bytes())
        original = Path(os.environ['BRIAR_TEST_HOST_OPERATIONS'])
        with tempfile.TemporaryDirectory() as work:
            package = Path(work)
            for row in lock['files']:
                path = package/row['source_path']
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes((original/row['source_path']).read_bytes())
            fixture.verify_host_package(package)
            for row in lock['files']:
                path = package/row['source_path']
                raw = path.read_bytes()
                with self.subTest(path=row['path']):
                    path.write_bytes(raw+b'changed')
                    with self.assertRaises(ValueError):
                        fixture.verify_host_package(package)
                    path.write_bytes(raw)

    def test_missing_or_symlinked_source_is_not_the_pinned_package(self):
        fixture = self.fixture()
        with tempfile.TemporaryDirectory() as work:
            package = Path(work)
            with self.assertRaises(FileNotFoundError):
                fixture.verify_host_package(package)
            (package/'skills').symlink_to(Path(os.environ['BRIAR_TEST_HOST_OPERATIONS'])/'skills', target_is_directory=True)
            with self.assertRaises(ValueError):
                fixture.verify_host_package(package)


if __name__ == '__main__':
    unittest.main()
