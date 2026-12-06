#!/usr/bin/env python3
"""Offline regression tests for Briar's Slack CLI entry points."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path


SKILL_ROOT = Path(__file__).parents[1] / "skills" / "briar"
WRAPPER = SKILL_ROOT / "scripts" / "briar-slack"


class SlackCliTests(unittest.TestCase):
    def run_wrapper(self, runtime: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(WRAPPER), "--help"],
            env={**os.environ, "BRIAR_SLACK_VENV": str(runtime)},
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_missing_runtime_has_valid_install_instructions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_wrapper(Path(directory) / "missing-runtime")
        self.assertEqual(result.returncode, 2)
        self.assertIn("runtime missing", result.stderr)
        self.assertIn("uv venv --python 3.12", result.stderr)
        self.assertIn("uv pip install --python", result.stderr)
        self.assertIn("requirements-slack.txt", result.stderr)
        self.assertNotIn("install-briar-slack.sh", result.stderr)

    def test_missing_dependencies_stop_before_transport_startup(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            executable = runtime / "bin" / "python"
            executable.parent.mkdir()
            executable.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            executable.chmod(0o700)
            result = self.run_wrapper(runtime)
        self.assertEqual(result.returncode, 2)
        self.assertIn("runtime dependencies missing or broken", result.stderr)
        self.assertIn("uv pip install --python", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_complete_runtime_dispatches_original_arguments(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            executable = runtime / "bin" / "python"
            executable.parent.mkdir()
            executable.write_text(
                '#!/bin/sh\nif [ "$1" = "-c" ]; then exit 0; fi\nprintf "%s\\n" "$@"\n',
                encoding="utf-8",
            )
            executable.chmod(0o700)
            result = self.run_wrapper(runtime)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(
            result.stdout.splitlines(),
            [str(SKILL_ROOT / "scripts" / "briar-slack.py"), "--help"],
        )

    # The original whole-Briar dispatcher regression remains with that pending
    # source family; this standalone Slack wrapper retains its three regressions.


if __name__ == "__main__":
    unittest.main()

