#!/usr/bin/env python3
"""Unit tests for Briar exclusive chat leases."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path


from whatsapp_fixture import configure


class LeaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.share = root / "share"
        self.share.mkdir()
        allow = root / "allow.json"
        allow.write_text(
            json.dumps(
                {
                    "admin": [{"jid": "15550000001@s.whatsapp.net", "name": "Principal"}],
                    "work": [
                        {
                            "jid": "120000000000000001@g.us",
                            "name": "Example DEV",
                        }
                    ],
                    "groups": [
                        {
                            "jid": "120000000000000001@g.us",
                            "name": "Example DEV",
                            "converse": True,
                        }
                    ],
                }
            )
        )
        os.environ["BRIAR_SHARE_DIR"] = str(self.share)
        os.environ["BRIAR_LEASES_PATH"] = str(self.share / "chat-leases.json")
        os.environ["BRIAR_ALLOWLIST_PATH"] = str(allow)
        configure(root)
        import importlib
        import briar_leases

        importlib.reload(briar_leases)
        self.leases = briar_leases

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_claim_and_refuse_second(self) -> None:
        # Use this process pid so the lease stays live (low pids like 111 are
        # often kernel threads and would look "alive" for the wrong reason).
        a = self.leases.claim(["Example DEV"], label="agent-a", pid=os.getpid())
        self.assertTrue(a["owner_token"])
        with self.assertRaises(SystemExit):
            self.leases.claim(["Example DEV"], label="agent-b", pid=os.getpid() + 1)

    def test_pid_spoof_does_not_authenticate_owner(self) -> None:
        a = self.leases.claim(["Example DEV"], label="agent-a", pid=os.getpid())
        with self.assertRaises(SystemExit):
            self.leases.claim(["Example DEV"], label="spoof", pid=os.getpid())
        self.assertEqual(
            self.leases.heartbeat(
                a["chat_jids"], owner_token="wrong", pid=os.getpid()
            ),
            0,
        )
        self.assertEqual(
            self.leases.release(
                owner_token="wrong", pid=os.getpid(), all_mine=True
            ),
            [],
        )
        self.assertTrue(self.leases.get_lease(a["chat_jids"][0])["live"])

    def test_stale_reclaim_when_pid_dead(self) -> None:
        a = self.leases.claim(["Example DEV"], label="agent-a", pid=999999)
        # force dead pid + stale heartbeat
        with self.leases.LeaseStore() as store:
            jid = a["chat_jids"][0]
            store.leases()[jid]["heartbeat_at"] = "2000-01-01T00:00:00Z"
            store.leases()[jid]["pid"] = 999999
        b = self.leases.claim(["Example DEV"], label="agent-b", pid=os.getpid())
        self.assertNotEqual(a["owner_token"], b["owner_token"])

    def test_dead_pid_reclaims_even_with_recent_heartbeat(self) -> None:
        a = self.leases.claim(["Example DEV"], label="dead-agent", pid=999999)
        self.assertFalse(self.leases.get_lease(a["chat_jids"][0])["live"])
        b = self.leases.claim(["Example DEV"], label="replacement", pid=os.getpid())
        self.assertNotEqual(a["owner_token"], b["owner_token"])
        self.assertEqual(b["label"], "replacement")

    def test_steal_requires_verified_authority_not_a_boolean(self) -> None:
        self.leases.claim(["Example DEV"], label="agent-a", pid=os.getpid())
        with self.assertRaises(SystemExit):
            self.leases.claim(
                ["Example DEV"],
                label="agent-b",
                pid=os.getpid() + 1,
                steal=True,
            )
        with self.assertRaises(TypeError):
            self.leases.claim(["Example DEV"], steal=True, alex_approved=True)
        self.assertEqual(self.leases.get_lease("120000000000000001@g.us")["label"], "agent-a")

    def test_alex_send_carveout(self) -> None:
        self.leases.claim(["Example DEV"], label="agent-a", pid=os.getpid())
        # foreign token may still send to Alex
        self.leases.assert_may_send("15550000001", owner_token="other")
        with self.assertRaises(SystemExit):
            self.leases.assert_may_send(
                "120000000000000001@g.us", owner_token="other"
            )

    def test_owner_may_send(self) -> None:
        a = self.leases.claim(["Example DEV"], label="agent-a", pid=os.getpid())
        self.leases.assert_may_send(
            "120000000000000001@g.us", owner_token=a["owner_token"]
        )

    def test_focus_filter_logic(self) -> None:
        # emulate watch filter decision
        wake_ok = {
            "chatJID": "120000000000000001@g.us",
            "lease_owner_token": "tok",
            "unowned": False,
        }
        wake_other = {
            "chatJID": "15550000002@s.whatsapp.net",
            "lease_owner_token": "tok",
            "unowned": False,
        }
        wake_unowned = {
            "chatJID": "120000000000000001@g.us",
            "lease_owner_token": None,
            "unowned": True,
        }
        focus = {"120000000000000001"}
        token = "tok"

        def accept(w):
            chat = str(w.get("chatJID") or "")
            if self.leases.jid_key(chat) not in focus:
                return False
            if w.get("unowned") is True and not w.get("lease_owner_token"):
                return False
            if w.get("lease_owner_token") and w.get("lease_owner_token") != token:
                return False
            return True

        self.assertTrue(accept(wake_ok))
        self.assertFalse(accept(wake_other))
        self.assertFalse(accept(wake_unowned))

    def test_corrupt_store_fails_closed_without_discarding_locks(self) -> None:
        path = Path(os.environ["BRIAR_LEASES_PATH"])
        corrupt = '{"version": 2, "leases": {'
        path.write_text(corrupt)
        with self.assertRaises(RuntimeError):
            self.leases.status_snapshot()
        self.assertEqual(path.read_text(), corrupt)


if __name__ == "__main__":
    unittest.main()
