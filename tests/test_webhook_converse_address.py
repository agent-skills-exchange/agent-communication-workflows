#!/usr/bin/env python3
"""Unit tests for converse wake address/reply-to-Briar gate."""
from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

from whatsapp_fixture import configure, SCRIPTS
configure()
HERE = SCRIPTS
SPEC = importlib.util.spec_from_file_location(
    "webhook_wake_server", HERE / "webhook-wake-server.py"
)
assert SPEC and SPEC.loader
wake = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(wake)


class ConverseAddressGateTests(unittest.TestCase):
    def test_name_addresses(self) -> None:
        self.assertTrue(wake.addresses_cursorpa("hey Briar, status?", {}))

    def test_plain_chatter_not_addressed(self) -> None:
        self.assertFalse(wake.addresses_cursorpa("can you put the laptop on", {}))

    def test_reply_to_briar_quoted_from_me(self) -> None:
        self.assertTrue(wake.replies_to_briar({"quotedIsFromMe": True}))

    def test_reply_to_other_not_briar(self) -> None:
        self.assertFalse(
            wake.replies_to_briar(
                {"quotedIsFromMe": False, "quotedSender": "15550000001"}
            )
        )

    def test_gate_requires_address_or_reply(self) -> None:
        self.assertFalse(
            wake.addressed_or_reply_to_briar("ordinary chatter", {})
        )
        self.assertTrue(
            wake.addressed_or_reply_to_briar(
                "ordinary chatter", {"quotedIsFromMe": True}
            )
        )
        self.assertTrue(
            wake.addressed_or_reply_to_briar("@Briar ping", {})
        )


if __name__ == "__main__":
    raise SystemExit(unittest.main())
