#!/usr/bin/env python3
"""Policy tests for Briar's Telegram transport."""

from __future__ import annotations

import importlib.util
import json
import pwd
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "skills/briar/scripts/briar-telegram.py"
SPEC = importlib.util.spec_from_file_location("briar_telegram", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


def identity() -> dict:
    return {
        "version": 1,
        "alex_user_id": 12345,
        "alex_chat_id": 12345,
    }


def groups() -> dict:
    return {
        "version": 1,
        "groups": [
            {
                "alias": "example-lab",
                "chat_id": -10099,
                "type": "supergroup",
                "post_allowed": False,
                "receive_allowed": True,
                "allowed_user_ids": [12345],
            },
        ],
    }


def write_capability(
    directory: str,
    destination,
    message: str,
    *,
    nonce: str = "test-nonce",
    now: datetime | None = None,
    lifetime_seconds: int = 90,
) -> tuple[Path, Path, Path]:
    issued = now or datetime(2026, 8, 15, 8, 0, 0, tzinfo=timezone.utc)
    request = MODULE.telegram_send_request(destination, message)
    capability = {
        "v": MODULE.TELEGRAM_SEND_CAP_VERSION,
        "transport": "telegram",
        "op": "send",
        "recipient": destination.alias,
        "chat_id": destination.chat_id,
        "message_thread_id": destination.default_message_thread_id,
        "request_hash": MODULE.telegram_request_hash(destination, message),
        "iat": issued.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "exp": (issued + timedelta(seconds=lifetime_seconds)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        "nonce": nonce,
        "yk_serial": "38907480",
        "key_id": "test-key",
    }
    assert request["recipient"] == capability["recipient"]
    root = Path(directory)
    sidecar = root / "cap.json"
    sidecar.write_text(
        json.dumps(
            {
                "namespace": MODULE.SEND_CAP_NAMESPACE,
                "capability": capability,
                "signature": "TEST SIGNATURE",
            }
        ),
        encoding="utf-8",
    )
    sidecar.chmod(0o600)
    signers = root / "allowed-signers"
    signers.write_text("test-key ssh-ed25519 AAAATEST\n", encoding="utf-8")
    signers.chmod(0o600)
    nonces = root / "nonces.json"
    keys = root / "keys.json"
    keys.write_text(
        json.dumps(
            {
                "namespace": MODULE.SEND_CAP_NAMESPACE,
                "allowed_signers_path": str(signers),
                "nonce_store_path": str(nonces),
                "keys": [{"serial": "38907480", "key_id": "test-key"}],
            }
        ),
        encoding="utf-8",
    )
    keys.chmod(0o600)
    return sidecar, keys, nonces


class AllowlistTests(unittest.TestCase):
    def load(self, identity_body: dict | None = None, groups_body: dict | None = None):
        with tempfile.TemporaryDirectory() as directory:
            identity_path = Path(directory) / "identity.json"
            groups_path = Path(directory) / "groups.json"
            identity_path.write_text(json.dumps(identity_body or identity()), encoding="utf-8")
            groups_path.write_text(json.dumps(groups_body or groups()), encoding="utf-8")
            return MODULE.load_allowlist(identity_path, groups_path)

    def test_valid_config_loads_exact_destinations(self):
        allowlist = self.load()
        self.assertEqual(allowlist.destinations["alex"].chat_id, 12345)
        self.assertFalse(allowlist.destinations["example-lab"].post_allowed)

    def test_rejects_topic_username_grants(self):
        body = groups()
        body["groups"][0]["topic_allowed_senders"] = {
            "9": {"usernames": ["níftyz_io"]}
        }
        with self.assertRaisesRegex(MODULE.BriarTelegramError, "stable numeric"):
            self.load(groups_body=body)

    def test_rejects_positive_group_id_that_could_be_third_party_dm(self):
        body = groups()
        body["groups"].append(
            {
                "alias": "michael",
                "chat_id": 67890,
                "type": "group",
                "post_allowed": True,
                "receive_allowed": True,
                "allowed_user_ids": [67890],
            }
        )
        with self.assertRaisesRegex(MODULE.BriarTelegramError, "private DMs are forbidden"):
            self.load(groups_body=body)

    def test_rejects_alex_identity_mismatch(self):
        body = identity()
        body["alex_chat_id"] = 999
        with self.assertRaisesRegex(MODULE.BriarTelegramError, "exactly equal"):
            self.load(identity_body=body)

    def test_rejects_duplicate_chat_id(self):
        body = groups()
        body["groups"].append({**body["groups"][0], "alias": "duplicate"})
        with self.assertRaisesRegex(MODULE.BriarTelegramError, "duplicate"):
            self.load(groups_body=body)

    def test_empty_group_allowlist_allows_only_alex(self):
        allowlist = self.load(groups_body={"version": 1, "groups": []})
        self.assertEqual(set(allowlist.destinations), {"alex"})

    def test_missing_group_allowlist_allows_only_alex(self):
        with tempfile.TemporaryDirectory() as directory:
            identity_path = Path(directory) / "identity.json"
            identity_path.write_text(json.dumps(identity()), encoding="utf-8")
            allowlist = MODULE.load_allowlist(
                identity_path,
                Path(directory) / "missing-groups.json",
            )
        self.assertEqual(set(allowlist.destinations), {"alex"})

    def test_send_gate_blocks_unknown_alias(self):
        allowlist = self.load()
        with self.assertRaisesRegex(MODULE.BlockedError, "neither Alex"):
            MODULE.resolve_send_destination("michael", allowlist)

    def test_send_gate_blocks_group_without_post_permission(self):
        allowlist = self.load()
        with self.assertRaisesRegex(MODULE.BlockedError, "posting is not allowed"):
            MODULE.resolve_send_destination("example-lab", allowlist)

    def test_send_gate_allows_only_canonical_alex_private_chat(self):
        allowlist = self.load(groups_body={"version": 1, "groups": []})
        destination = MODULE.resolve_send_destination("alex", allowlist)
        self.assertEqual(destination.chat_id, allowlist.alex_user_id)
        self.assertEqual(destination.chat_type, "private")

    def test_send_gate_allows_explicit_postable_group(self):
        body = groups()
        body["groups"][0]["post_allowed"] = True
        allowlist = self.load(groups_body=body)
        destination = MODULE.resolve_send_destination("example-lab", allowlist)
        self.assertLess(destination.chat_id, 0)

    def test_forum_topic_route_requires_name_and_positive_thread_id(self):
        body = groups()
        body["groups"][0]["default_topic_name"] = "CNC"
        with self.assertRaisesRegex(MODULE.BriarTelegramError, "must be set together"):
            self.load(groups_body=body)
        body["groups"][0]["default_message_thread_id"] = 0
        with self.assertRaisesRegex(MODULE.BriarTelegramError, "positive integer"):
            self.load(groups_body=body)

    def test_forum_topic_route_loads(self):
        body = groups()
        body["groups"][0].update(
            {"default_topic_name": "CNC", "default_message_thread_id": 3}
        )
        destination = self.load(groups_body=body).destinations["example-lab"]
        self.assertEqual(destination.default_topic_name, "CNC")
        self.assertEqual(destination.default_message_thread_id, 3)

    def test_topic_sender_allowlist_loads_stable_ids(self):
        body = groups()
        body["groups"][0]["topic_allowed_senders"] = {
            "9": {"user_ids": [67890]}
        }
        destination = self.load(groups_body=body).destinations["example-lab"]
        self.assertEqual(destination.topic_allowed_user_ids[9], frozenset({67890}))

    def test_topic_sender_allowlist_rejects_invalid_thread_id(self):
        body = groups()
        body["groups"][0]["topic_allowed_senders"] = {
            "general": {"user_ids": [67890]}
        }
        with self.assertRaisesRegex(MODULE.BriarTelegramError, "thread IDs"):
            self.load(groups_body=body)


class IdentityDiscoveryTests(unittest.TestCase):
    def test_writes_unambiguous_private_self_chat_mode_0600(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cursorpa" / "telegram-identity.json"
            action = MODULE.write_alex_identity({(12345, 12345)}, path)
            body = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(action, "created")
            self.assertEqual(body, identity())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_refuses_ambiguous_private_self_chats(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "telegram-identity.json"
            with self.assertRaisesRegex(MODULE.BriarTelegramError, "exactly one"):
                MODULE.write_alex_identity({(12345, 12345), (67890, 67890)}, path)

    def test_refuses_to_overwrite_different_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "telegram-identity.json"
            path.write_text(json.dumps(identity()), encoding="utf-8")
            with self.assertRaisesRegex(
                MODULE.BriarTelegramError, "refusing to overwrite"
            ):
                MODULE.write_alex_identity({(67890, 67890)}, path)


class SendCapabilityTests(unittest.TestCase):
    def test_production_paths_do_not_follow_the_home_environment(self):
        expected_home = Path(pwd.getpwuid(MODULE.os.getuid()).pw_dir)
        self.assertEqual(MODULE.TRUSTED_HOME, expected_home)
        self.assertEqual(MODULE.SSH_KEYGEN, Path("/usr/bin/ssh-keygen"))

    def test_private_verifier_file_rejects_group_read_access(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "allowed-signers"
            path.write_text("test-key ssh-ed25519 AAAATEST\n", encoding="utf-8")
            path.chmod(0o640)
            with self.assertRaisesRegex(MODULE.BlockedError, "mode 0600"):
                MODULE._require_private_regular_file(path, "allowed signers")

    def test_private_file_read_rejects_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target"
            target.write_text("private", encoding="utf-8")
            target.chmod(0o600)
            link = Path(directory) / "link"
            link.symlink_to(target)
            with self.assertRaisesRegex(MODULE.BlockedError, "unavailable"):
                MODULE._read_private_text(link, "private input")

    @staticmethod
    def destination():
        return MODULE.Destination(
            alias="aesl-dev",
            chat_id=-10099,
            chat_type="supergroup",
            post_allowed=True,
            receive_allowed=True,
            allowed_user_ids=frozenset({12345}),
            default_topic_name="CI",
            default_message_thread_id=7,
        )

    @staticmethod
    def accept_signature(message, signature, principal, signers_path):
        assert message
        assert signature == "TEST SIGNATURE"
        assert principal == "test-key"
        assert signers_path.is_file()

    def test_valid_capability_is_consumed_once(self):
        now = datetime(2026, 8, 15, 8, 0, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as directory:
            sidecar, keys, nonces = write_capability(
                directory,
                self.destination(),
                "CI context",
                now=now,
            )
            MODULE.verify_send_capability(
                sidecar,
                self.destination(),
                "CI context",
                now=now,
                keys_path=keys,
                verify_signature=self.accept_signature,
            )
            self.assertEqual(nonces.stat().st_mode & 0o777, 0o600)
            with self.assertRaisesRegex(MODULE.BlockedError, "already been used"):
                MODULE.verify_send_capability(
                    sidecar,
                    self.destination(),
                    "CI context",
                    now=now,
                    keys_path=keys,
                    verify_signature=self.accept_signature,
                )

    def test_nonce_store_rejects_symlink(self):
        now = datetime(2026, 8, 15, 8, 0, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "target.json"
            target.write_text('{"consumed": {}}\n', encoding="utf-8")
            target.chmod(0o600)
            nonce_store = root / "nonces.json"
            nonce_store.symlink_to(target)

            with self.assertRaisesRegex(MODULE.BlockedError, "unavailable"):
                MODULE._consume_nonce(nonce_store, "test-nonce", now)

    def test_capability_is_bound_to_exact_message(self):
        now = datetime(2026, 8, 15, 8, 0, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as directory:
            sidecar, keys, _ = write_capability(
                directory,
                self.destination(),
                "CI context",
                now=now,
            )
            with self.assertRaisesRegex(MODULE.BlockedError, "request mismatch"):
                MODULE.verify_send_capability(
                    sidecar,
                    self.destination(),
                    "changed after approval",
                    now=now,
                    keys_path=keys,
                    verify_signature=self.accept_signature,
                )

    def test_expired_capability_is_rejected(self):
        issued = datetime(2026, 8, 15, 8, 0, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as directory:
            sidecar, keys, _ = write_capability(
                directory,
                self.destination(),
                "CI context",
                now=issued,
            )
            with self.assertRaisesRegex(MODULE.BlockedError, "expired"):
                MODULE.verify_send_capability(
                    sidecar,
                    self.destination(),
                    "CI context",
                    now=issued + timedelta(minutes=2),
                    keys_path=keys,
                    verify_signature=self.accept_signature,
                )

    def test_capability_expiring_during_signature_verification_is_rejected(self):
        issued = datetime(2026, 8, 15, 8, 0, 0, tzinfo=timezone.utc)
        clock = iter((issued, issued + timedelta(seconds=91))).__next__
        with tempfile.TemporaryDirectory() as directory:
            sidecar, keys, _ = write_capability(
                directory,
                self.destination(),
                "CI context",
                now=issued,
            )
            with self.assertRaisesRegex(MODULE.BlockedError, "expired during"):
                MODULE.verify_send_capability(
                    sidecar,
                    self.destination(),
                    "CI context",
                    keys_path=keys,
                    verify_signature=self.accept_signature,
                    clock=clock,
                )

    def test_capability_longer_than_documented_limit_is_rejected(self):
        issued = datetime(2026, 8, 15, 8, 0, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as directory:
            sidecar, keys, _ = write_capability(
                directory,
                self.destination(),
                "CI context",
                now=issued,
                lifetime_seconds=91,
            )
            with self.assertRaisesRegex(MODULE.BlockedError, "lifetime is invalid"):
                MODULE.verify_send_capability(
                    sidecar,
                    self.destination(),
                    "CI context",
                    now=issued,
                    keys_path=keys,
                    verify_signature=self.accept_signature,
                )

    def test_group_send_requires_capability_argument(self):
        with self.assertRaisesRegex(MODULE.BlockedError, "hardware-bound"):
            MODULE.require_send_capability(self.destination(), None)

    def test_group_send_requires_message_file(self):
        with self.assertRaisesRegex(MODULE.BlockedError, "--text-file"):
            MODULE.require_group_message_file(self.destination(), None)

    def test_group_send_accepts_message_file(self):
        MODULE.require_group_message_file(self.destination(), Path("message.txt"))

    def test_alex_private_send_keeps_existing_capability_carveout(self):
        alex = MODULE.Destination(
            alias="alex",
            chat_id=12345,
            chat_type="private",
            post_allowed=True,
            receive_allowed=True,
            allowed_user_ids=frozenset({12345}),
            default_topic_name=None,
            default_message_thread_id=None,
        )
        MODULE.require_send_capability(alex, None)
        MODULE.require_group_message_file(alex, None)


class UpdatePolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as directory:
            identity_path = Path(directory) / "identity.json"
            groups_path = Path(directory) / "groups.json"
            identity_path.write_text(json.dumps(identity()), encoding="utf-8")
            groups_path.write_text(json.dumps(groups()), encoding="utf-8")
            cls.allowlist = MODULE.load_allowlist(identity_path, groups_path)

    @staticmethod
    def update(
        chat_id: int,
        sender_id: int,
        text: str = "hello",
        message_thread_id: int | None = None,
        username: str | None = None,
    ) -> dict:
        message = {
            "message_id": 8,
            "date": 1,
            "chat": {"id": chat_id, "type": "private" if chat_id > 0 else "supergroup"},
            "from": {"id": sender_id},
            "text": text,
        }
        if username is not None:
            message["from"]["username"] = username
        if message_thread_id is not None:
            message["message_thread_id"] = message_thread_id
        return {
            "update_id": 7,
            "message": message,
        }

    def test_alex_private_message_body_is_emitted(self):
        event = MODULE.classify_update(self.update(12345, 12345), self.allowlist)
        self.assertEqual(event["event"], "message")
        self.assertEqual(event["text"], "hello")

    def test_unknown_private_message_body_is_redacted(self):
        event = MODULE.classify_update(self.update(777, 777, "secret body"), self.allowlist)
        self.assertEqual(event["reason"], "chat_not_allowlisted")
        self.assertNotIn("text", event)

    def test_unapproved_group_sender_body_is_redacted(self):
        event = MODULE.classify_update(self.update(-10099, 67890, "third party"), self.allowlist)
        self.assertEqual(event["reason"], "sender_not_allowlisted")
        self.assertNotIn("text", event)

    def test_alex_in_allowlisted_group_is_emitted(self):
        event = MODULE.classify_update(self.update(-10099, 12345), self.allowlist)
        self.assertEqual(event["event"], "message")
        self.assertEqual(event["alias"], "example-lab")

    def test_configured_topic_is_attributed_to_route(self):
        body = groups()
        body["groups"][0].update(
            {"default_topic_name": "CNC", "default_message_thread_id": 3}
        )
        with tempfile.TemporaryDirectory() as directory:
            identity_path = Path(directory) / "identity.json"
            groups_path = Path(directory) / "groups.json"
            identity_path.write_text(json.dumps(identity()), encoding="utf-8")
            groups_path.write_text(json.dumps(body), encoding="utf-8")
            allowlist = MODULE.load_allowlist(identity_path, groups_path)
        event = MODULE.classify_update(
            self.update(-10099, 12345, message_thread_id=3),
            allowlist,
        )
        self.assertEqual(event["topic_name"], "CNC")
        self.assertEqual(event["route_alias"], "example-lab:cnc")

    def test_topic_allowed_id_is_emitted_only_in_that_topic(self):
        body = groups()
        body["groups"][0]["topic_allowed_senders"] = {
            "9": {"user_ids": [67890]}
        }
        with tempfile.TemporaryDirectory() as directory:
            identity_path = Path(directory) / "identity.json"
            groups_path = Path(directory) / "groups.json"
            identity_path.write_text(json.dumps(identity()), encoding="utf-8")
            groups_path.write_text(json.dumps(body), encoding="utf-8")
            allowlist = MODULE.load_allowlist(identity_path, groups_path)
        allowed = MODULE.classify_update(
            self.update(-10099, 67890, "topic update", message_thread_id=9),
            allowlist,
        )
        general = MODULE.classify_update(
            self.update(-10099, 67890, "general update"),
            allowlist,
        )
        self.assertEqual(allowed["event"], "message")
        self.assertEqual(allowed["text"], "topic update")
        self.assertEqual(general["reason"], "sender_not_allowlisted")
        self.assertNotIn("text", general)

    def test_topic_allowed_handle_is_rejected(self):
        body = groups()
        body["groups"][0]["topic_allowed_senders"] = {
            "9": {"usernames": ["niftyz_io"]}
        }
        with tempfile.TemporaryDirectory() as directory:
            identity_path = Path(directory) / "identity.json"
            groups_path = Path(directory) / "groups.json"
            identity_path.write_text(json.dumps(identity()), encoding="utf-8")
            groups_path.write_text(json.dumps(body), encoding="utf-8")
            with self.assertRaisesRegex(MODULE.BriarTelegramError, "stable numeric"):
                MODULE.load_allowlist(identity_path, groups_path)


if __name__ == "__main__":
    unittest.main()
