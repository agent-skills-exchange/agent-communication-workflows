"""Shared runtime checks with an explicitly selected synthetic private bootstrap."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/briar/scripts"


class SlackLauncherTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="slack-launcher-fixture-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.runtime = self.root / "runtime with spaces"
        executable = self.runtime / "bin/python"
        executable.parent.mkdir(parents=True)
        executable.write_text(
            "#!/usr/bin/python3\nimport json,os,sys\n"
            "with open(os.environ['FIXTURE_LOG'],'a') as log:\n"
            " log.write(json.dumps(sys.argv[1:])+'\\n')\n"
            "sys.exit(int(os.environ.get('FIXTURE_DEPS_EXIT','0')) if sys.argv[1]=='-c' "
            "else int(os.environ.get('FIXTURE_MAIN_EXIT','0')))\n")
        executable.chmod(0o700)
        self.log = self.root / "calls.jsonl"
        self.bootstrap = self.root / "private bootstrap.py"
        self.bootstrap.write_text("raise AssertionError('The fake interpreter must not execute source')\n")
        self.env = {"PATH": "/usr/bin:/bin", "BRIAR_SLACK_VENV": str(self.runtime),
                    "FIXTURE_LOG": str(self.log)}

    def launch(self, extra=None, source=None):
        return subprocess.run(["/bin/bash", str(source or SCRIPTS / "briar-slack"), "--help", "a b"],
            env={**self.env, **(extra or {})}, capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=10)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_default_stays_the_public_sibling(self):
        result = self.launch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls(), [
            ["-c", "import slack_bolt, slack_sdk, cryptography, qrcode"],
            [str(SCRIPTS / "briar-slack.py"), "--help", "a b"]])

    def test_explicit_private_bootstrap_preserves_arguments_and_exit_status(self):
        result = self.launch({"BRIAR_SLACK_ENTRYPOINT": str(self.bootstrap), "FIXTURE_MAIN_EXIT": "17"})
        self.assertEqual(result.returncode, 17)
        self.assertEqual(self.calls()[-1], [str(self.bootstrap), "--help", "a b"])

    def test_missing_private_bootstrap_never_falls_back_to_public(self):
        result = self.launch({"BRIAR_SLACK_ENTRYPOINT": str(self.root / "absent.py")})
        self.assertEqual(result.returncode, 2)
        self.assertIn("bootstrap missing", result.stderr)
        self.assertEqual(len(self.calls()), 1)

    def test_broken_dependencies_deny_even_when_bootstrap_is_valid(self):
        result = self.launch({"BRIAR_SLACK_ENTRYPOINT": str(self.bootstrap), "FIXTURE_DEPS_EXIT": "1"})
        self.assertEqual(result.returncode, 2)
        self.assertIn("runtime dependencies missing or broken", result.stderr)
        self.assertEqual(len(self.calls()), 1)

    def test_missing_runtime_exits_before_dependency_probe(self):
        result = self.launch({"BRIAR_SLACK_VENV": str(self.root / "absent")})
        self.assertEqual(result.returncode, 2)
        self.assertIn("runtime missing", result.stderr)
        self.assertFalse(self.log.exists())

    def test_relative_launcher_symlink_keeps_explicit_private_bootstrap(self):
        first = self.root / "first"
        first.symlink_to(SCRIPTS / "briar-slack")
        second = self.root / "second"
        second.symlink_to("first")
        result = self.launch({"BRIAR_SLACK_ENTRYPOINT": str(self.bootstrap)}, source=second)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls()[-1], [str(self.bootstrap), "--help", "a b"])


if __name__ == "__main__":
    unittest.main()
