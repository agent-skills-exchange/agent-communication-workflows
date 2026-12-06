#!/usr/bin/env python3
"""Tests for explicit WhatsApp group post capability management."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


from whatsapp_fixture import run_cli, SCRIPTS


class GroupPolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.policy = Path(self.tmp.name) / "allow.json"
        self.policy.write_text(
            json.dumps(
                {
                    "version": 1,
                    "groups": [
                        {
                            "jid": "120000000000000003@g.us",
                            "name": "Example Group",
                            "converse": True,
                            "post_allowed": False,
                        }
                    ],
                }
            )
        )
        self.script = SCRIPTS / "briar-group-policy.py"
        self.env = {**os.environ, "BRIAR_ALLOWLIST_PATH": str(self.policy)}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return run_cli(self.script, Path(self.tmp.name), *args, env=self.env)

    def test_allow_requires_verified_authority_and_deny_is_immediate(self) -> None:
        denied = self.run_cli("allow-post", "--focus", "Example Group")
        self.assertEqual(denied.returncode, 2)
        self.assertFalse(json.loads(self.policy.read_text())["groups"][0]["post_allowed"])

        rejected_flag = self.run_cli(
            "allow-post",
            "--focus",
            "Example Group",
            "--alex-approved",
        )
        self.assertEqual(rejected_flag.returncode, 2)
        self.assertIn("unrecognized arguments", rejected_flag.stderr)
        self.assertFalse(json.loads(self.policy.read_text())["groups"][0]["post_allowed"])

        # A pre-existing permission in synthetic fixture data can still be revoked.
        data = json.loads(self.policy.read_text())
        data["groups"][0]["post_allowed"] = True
        self.policy.write_text(json.dumps(data))

        revoked = self.run_cli("deny-post", "--focus", "120000000000000003@g.us")
        self.assertEqual(revoked.returncode, 0, revoked.stderr)
        self.assertFalse(json.loads(self.policy.read_text())["groups"][0]["post_allowed"])

    def test_unknown_group_refuses(self) -> None:
        result = self.run_cli(
            "deny-post", "--focus", "Not a group"
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("group not observed", result.stderr)


if __name__ == "__main__":
    unittest.main()
