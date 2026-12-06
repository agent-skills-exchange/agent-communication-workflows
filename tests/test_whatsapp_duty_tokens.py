from __future__ import annotations

import argparse
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from whatsapp_fixture import configure
configure()

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/briar/scripts"
sys.path.insert(0, str(SCRIPTS))
SPEC = importlib.util.spec_from_file_location("briar_duty_tokens", SCRIPTS / "briar-duty.py")
DUTY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(DUTY)


class DutyTokenTests(unittest.TestCase):
    def test_new_token_is_private(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "token"
            DUTY.write_owner_token(path, "isolated-token")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.read_text(), "isolated-token")

    def test_existing_private_token_is_replaced_without_trailing_data(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "token"
            DUTY.write_owner_token(path, "longer-isolated-token")
            DUTY.write_owner_token(path, "short")
            self.assertEqual(path.read_text(), "short")

    def test_shared_file_is_not_changed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "token"
            path.write_text("unchanged")
            path.chmod(0o644)
            with self.assertRaises(SystemExit):
                DUTY.write_owner_token(path, "isolated-token")
            self.assertEqual(path.read_text(), "unchanged")

    def test_symlink_and_hardlink_targets_are_not_changed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target"
            DUTY.write_owner_token(target, "unchanged")
            linked = Path(directory) / "linked"
            linked.symlink_to(target)
            with self.assertRaises(SystemExit):
                DUTY.write_owner_token(linked, "isolated-token")
            linked.unlink()
            os.link(target, linked)
            with self.assertRaises(SystemExit):
                DUTY.write_owner_token(linked, "isolated-token")
            self.assertEqual(target.read_text(), "unchanged")

    def test_fifo_is_rejected_without_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "token"
            os.mkfifo(path, 0o600)
            with self.assertRaises(SystemExit):
                DUTY.write_owner_token(path, "isolated-token")

    def test_invalid_token_does_not_create_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "token"
            for token in ("", "x" * 4097, "token\ninvalid", None):
                with self.subTest(token_type=type(token).__name__), self.assertRaises(SystemExit):
                    DUTY.write_owner_token(path, token)
                self.assertFalse(path.exists())

    def test_token_reader_rejects_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target"
            DUTY.write_owner_token(target, "isolated-token")
            linked = Path(directory) / "linked"
            linked.symlink_to(target)
            args = argparse.Namespace(owner_token="", token_file=str(linked))
            with mock.patch.dict(os.environ, {"BRIAR_OWNER_TOKEN": ""}):
                with self.assertRaises(SystemExit):
                    DUTY.token_from(args)


if __name__ == "__main__":
    unittest.main()
