#!/usr/bin/env python3
"""Unit tests for the groups[].wake_all capability.

Regression: ExampleContact's translation thread (2026-08-14). Converse groups only woke
Cursor on an @mention or a reply to Briar, so two PDFs and a follow-up message
in a dedicated PA thread went monitor-only and were never worked.
"""
from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

from whatsapp_fixture import configure, SCRIPTS
configure()
HERE = SCRIPTS


def load_wake_module(allowlist: Path):
    site = configure(allowlist.parent)
    site.WEBHOOK_ALLOWLIST_PATH = allowlist
    spec = importlib.util.spec_from_file_location(
        "webhook_wake_server_wake_all", HERE / "webhook-wake-server.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class WakeAllLoadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.allowlist = Path(self.tmp.name) / "wake-allowlist.json"
        self.allowlist.write_text(
            json.dumps(
                {
                    "version": 1,
                    "admin": [{"jid": "15550000001@s.whatsapp.net", "name": "Principal"}],
                    "friends": [{"jid": "15550000008@s.whatsapp.net", "name": "ExampleContact"}],
                    "groups": [
                        {
                            "jid": "120000000000000001@g.us",
                            "name": "ExampleContact",
                            "converse": True,
                            "post_allowed": True,
                            "wake_all": True,
                        },
                        {
                            "jid": "120000000000000002@g.us",
                            "name": "ExampleGroup",
                            "converse": True,
                            "post_allowed": False,
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.wake = load_wake_module(self.allowlist)

    def tearDown(self) -> None:
        self.tmp.cleanup()
        os.environ.pop("WAKE_ALLOWLIST_PATH", None)

    def test_wake_all_group_loaded(self) -> None:
        *_, converse, wake_all, _names, _rates = self.wake.load_config()
        self.assertTrue(
            self.wake.normalize_party("120000000000000001@g.us") & wake_all
        )
        self.assertTrue(
            self.wake.normalize_party("120000000000000001@g.us") & converse
        )

    def test_group_without_flag_is_not_wake_all(self) -> None:
        *_, wake_all, _names, _rates = self.wake.load_config()
        self.assertFalse(
            self.wake.normalize_party("120000000000000002@g.us") & wake_all
        )

    def test_plain_message_still_needs_address_outside_wake_all(self) -> None:
        self.assertFalse(
            self.wake.addressed_or_reply_to_briar("here are the documents", {})
        )


if __name__ == "__main__":
    raise SystemExit(unittest.main())
