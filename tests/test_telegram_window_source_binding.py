"""Private bootstrap source binding, using only synthetic dependency files."""
import importlib.util
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

FIXTURE = Path(__file__).parent / 'fixtures/briar_telegram_site.py'
SOURCE = Path(__file__).parents[1] / 'skills/briar/scripts/briar-telegram-window.py'


class SourceBindingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='telegram-source-binding-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        old = {name: sys.modules.get(name) for name in ('briar_telegram_site', 'briar_comms_window')}
        def restore():
            for name, value in old.items():
                if value is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = value
        self.addCleanup(restore)
        site_spec = importlib.util.spec_from_file_location('briar_telegram_site', FIXTURE)
        site = importlib.util.module_from_spec(site_spec)
        site_spec.loader.exec_module(site)
        sys.modules['briar_telegram_site'] = site
        core_spec = importlib.util.spec_from_file_location('briar_comms_window', site.CORE)
        core = importlib.util.module_from_spec(core_spec)
        core_spec.loader.exec_module(core)
        sys.modules['briar_comms_window'] = core
        spec = importlib.util.spec_from_file_location('source_binding_window', SOURCE)
        self.m = importlib.util.module_from_spec(spec)
        paths = sys.path[:]
        try:
            spec.loader.exec_module(self.m)
        finally:
            sys.path[:] = paths
        for name in ('TRANSPORT', 'GUI', 'CORE', 'EXECUTOR_SOURCE'):
            path = self.root / name
            path.write_text('synthetic ' + name)
            setattr(self.m, name, path)
        self.profile = self.root / 'profile.py'
        self.profile.write_text('# synthetic profile')
        self.m._private_site = SimpleNamespace(__file__=str(self.profile))

    def test_delegation_always_binds_profile_and_canonical_implementation(self):
        hashes = self.m.dependency_hashes()
        self.assertIn(str(SOURCE), hashes)
        self.assertIn(str(self.profile), hashes)
        self.assertEqual(len(hashes), 5)

    def test_extra_dependency_is_required_and_fresh(self):
        extra = self.root / 'extra.py'
        extra.write_text('# first')
        self.m.DEPENDENCY_SOURCES = (extra,)
        before = self.m.dependency_hashes()
        extra.write_text('# second')
        self.assertNotEqual(before[str(extra)], self.m.dependency_hashes()[str(extra)])
        extra.unlink()
        with self.assertRaises(self.m.Denied):
            self.m.dependency_hashes()

    def test_missing_private_profile_refuses(self):
        self.profile.unlink()
        with self.assertRaises(self.m.Denied):
            self.m.dependency_hashes()

    def test_original_nondelegated_contract_still_binds_original_three_dependencies(self):
        self.m.EXECUTOR_SOURCE = SOURCE
        hashes = self.m.dependency_hashes()
        self.assertEqual(set(hashes), {str(self.m.TRANSPORT), str(self.m.GUI), str(self.m.CORE)})


if __name__ == '__main__':
    unittest.main()
