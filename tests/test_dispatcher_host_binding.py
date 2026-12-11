"""Explicit host dispatcher binding, without live private helpers or services."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

DISPATCHER = Path(__file__).resolve().parents[1] / "skills/briar/scripts/briar"


class DispatcherHostBindingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.log = self.root / "calls.jsonl"
        self.env = {"PATH": "/usr/bin:/bin", "SYNTHETIC_LOG": str(self.log),
                    "PYTHONDONTWRITEBYTECODE": "1"}
        helper = self.root / "cursorpa-who.py"
        helper.write_text('''#!/usr/bin/python3
import json,os,sys
with open(os.environ['SYNTHETIC_LOG'],'a') as log:
    log.write(json.dumps(sys.argv[1:])+'\\n')
''')
        helper.chmod(0o700)

    def invoke(self, *args):
        return subprocess.run([str(DISPATCHER), *args], env=self.env,
                              capture_output=True, text=True, timeout=10)

    def test_explicit_root_dispatches_exact_arguments_to_selected_helper(self):
        args = ["name with spaces", "--literal=$HOME", "--value=semi;colon"]
        result = self.invoke("--host-scripts", str(self.root), "private-briar", "--", "who", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(self.log.read_text()), args)

    def test_display_name_changes_only_selected_help_name(self):
        result = self.invoke("--host-scripts", str(self.root), "cursorpa", "--", "--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("cursorpa —"))
        self.assertIn("seed pending only; no wake re-emit", result.stdout)
        self.assertFalse(self.log.exists())

    def test_malformed_binding_refuses_before_helper_use(self):
        cases = [("--host-scripts",),
                 ("--host-scripts", str(self.root), "briar"),
                 ("--host-scripts", "relative", "briar", "--", "who"),
                 ("--host-scripts", str(self.root / "missing"), "briar", "--", "who"),
                 ("--host-scripts", str(self.root), "bad name", "--", "who"),
                 ("--host-scripts", str(self.root), "../briar", "--", "who"),
                 ("--host-scripts", str(self.root), "briar", "wrong-separator", "who")]
        for args in cases:
            with self.subTest(args=args):
                result = self.invoke(*args)
                self.assertEqual(result.returncode, 2)
                self.assertIn("refused:", result.stderr)
                self.assertFalse(self.log.exists())

    def test_host_root_does_not_enable_legacy_credential_unlock(self):
        result = self.invoke("--host-scripts", str(self.root), "briar", "--", "send-cap", "unlock")
        self.assertEqual(result.returncode, 2)
        self.assertIn("legacy credential unlock is unsupported", result.stderr)
        self.assertFalse(self.log.exists())

    def test_selected_missing_helper_has_no_public_or_laptop_fallback(self):
        (self.root / "cursorpa-who.py").unlink()
        result = self.invoke("--host-scripts", str(self.root), "briar", "--", "who")
        self.assertEqual(result.returncode, 127)
        self.assertIn(str(self.root / "cursorpa-who.py"), result.stderr)
        self.assertFalse(self.log.exists())

    def test_default_public_help_remains_available(self):
        result = self.invoke("--help")
        self.assertEqual(result.returncode, 0)
        self.assertTrue(result.stdout.startswith("briar —"))
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()
