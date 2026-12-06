#!/usr/bin/env python3
"""Regression tests for pending-wake delivery de-duplication."""
from __future__ import annotations

import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from whatsapp_fixture import configure, SCRIPTS
configure()

HERE = SCRIPTS
SPEC = importlib.util.spec_from_file_location(
    "cursorpa_pending_test_target", HERE / "cursorpa-pending.py"
)
assert SPEC and SPEC.loader
cursorpa_pending = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cursorpa_pending)


class PendingDeliveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.pending = root / "pending-wakes.json"
        self.pending.write_text("{}\n", encoding="utf-8")
        self.old_share = cursorpa_pending.SHARE
        self.old_pending = cursorpa_pending.PENDING
        cursorpa_pending.SHARE = root
        cursorpa_pending.PENDING = self.pending

    def tearDown(self) -> None:
        cursorpa_pending.SHARE = self.old_share
        cursorpa_pending.PENDING = self.old_pending
        self.tmp.cleanup()

    @staticmethod
    def wake(token: str = "owner-a") -> dict[str, object]:
        return {
            "messageId": "MID-1",
            "chatJID": "120000000000000005@g.us",
            "excerpt": "hello",
            "trust": "groups",
            "group_converse": True,
            "lease_owner_token": token,
        }

    @staticmethod
    def fake_leases(owner: str) -> types.SimpleNamespace:
        return types.SimpleNamespace(
            jid_key=lambda jid: jid.split("@", 1)[0],
            caller_is_owner=lambda _chat, owner_token=None: (
                owner_token == owner,
                {"live": True},
            ),
        )

    def test_direct_webhook_is_not_periodically_reemitted_to_same_owner(self) -> None:
        cursorpa_pending.enqueue(self.wake("owner-a"))
        with mock.patch.dict(
            sys.modules, {"briar_leases": self.fake_leases("owner-a")}
        ), mock.patch.object(cursorpa_pending, "emit_line") as emit:
            count = cursorpa_pending.catchup_emit(
                min_age_s=0,
                min_reemit_s=0,
                focus_jids=["120000000000000005@g.us"],
                owner_token="owner-a",
            )
        self.assertEqual(count, 0)
        emit.assert_not_called()

    def test_same_message_id_is_enqueued_exactly_once(self) -> None:
        first = cursorpa_pending.enqueue_with_status(self.wake("owner-a"))
        second = cursorpa_pending.enqueue_with_status(self.wake("owner-a"))
        self.assertEqual(first, ("MID-1", True))
        self.assertEqual(second, ("MID-1", False))
        rows = cursorpa_pending.list_pending()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["emit_count"], 1)

    def test_rearmed_owner_gets_one_recovery_delivery(self) -> None:
        cursorpa_pending.enqueue(self.wake("owner-a"))
        fake = self.fake_leases("owner-b")
        with mock.patch.dict(sys.modules, {"briar_leases": fake}), mock.patch.object(
            cursorpa_pending, "emit_line"
        ) as emit:
            first = cursorpa_pending.catchup_emit(
                min_age_s=0,
                min_reemit_s=0,
                focus_jids=["120000000000000005@g.us"],
                owner_token="owner-b",
            )
            second = cursorpa_pending.catchup_emit(
                min_age_s=0,
                min_reemit_s=0,
                focus_jids=["120000000000000005@g.us"],
                owner_token="owner-b",
            )
        self.assertEqual((first, second), (1, 0))
        self.assertEqual(emit.call_count, 1)

    def test_explicit_force_allows_redelivery(self) -> None:
        cursorpa_pending.enqueue(self.wake("owner-a"))
        with mock.patch.dict(
            sys.modules, {"briar_leases": self.fake_leases("owner-a")}
        ), mock.patch.object(cursorpa_pending, "emit_line") as emit:
            count = cursorpa_pending.catchup_emit(
                min_age_s=0,
                min_reemit_s=0,
                focus_jids=["120000000000000005@g.us"],
                owner_token="owner-a",
                force_reemit=True,
            )
        self.assertEqual(count, 1)
        emit.assert_called_once()


if __name__ == "__main__":
    raise SystemExit(unittest.main())
