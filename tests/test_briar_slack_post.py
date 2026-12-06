#!/usr/bin/env python3
"""Offline denial, replay and signature tests for explicitly approved Slack posts."""

from __future__ import annotations

import hashlib
import base64
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


sys.path.insert(0, str(Path(__file__).parent / "fixtures"))

sys.path.insert(0, str(Path(__file__).parents[1] / "skills" / "briar" / "scripts"))
import briar_slack_post as post


class ApprovedPostTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.proposal = self.root / "post.json"
        self.signature = self.root / "post.json.sig"
        self.state = self.root / "challenges.json"
        self.now = 1_000
        self.epoch = "a" * 64
        self.registered = mock.patch.object(post, "_registered_signer", return_value=("test-only-key", self.epoch)).start()
        self.verifier = mock.patch.object(post, "_signature_valid").start()
        self.addCleanup(mock.patch.stopall)
        self.signature.write_bytes(b"test-only-signature")
        self.signature.chmod(0o600)
        self.send = mock.Mock(return_value={"ok": True, "channel": "C12345678", "ts": "1234.000001"})

    def prepare(self, **overrides: object) -> dict:
        arguments = {
            "team_id": "T12345678", "bot_user_id": "U12345678", "channel_id": "C12345678",
            "text": "Exact approved message", "thread_ts": None, "proposal_path": self.proposal,
            "state_path": self.state, "clock": lambda: self.now,
        }
        arguments.update(overrides)
        return post.prepare_post(**arguments)

    def publish(self, **overrides: object) -> dict:
        arguments = {
            "team_id": "T12345678", "bot_user_id": "U12345678", "proposal_path": self.proposal,
            "signature_path": self.signature, "state_path": self.state, "send": self.send,
            "clock": lambda: self.now,
        }
        arguments.update(overrides)
        return post.post_approved(**arguments)

    def rewrite(self, change: dict, *, rehash: bool = True) -> None:
        envelope = json.loads(self.proposal.read_bytes())
        envelope["statement"].update(change)
        if rehash:
            envelope["statement_sha256"] = hashlib.sha256(post.canonical(envelope["statement"])).hexdigest()
        self.proposal.write_bytes(post.canonical(envelope))

    def test_prepare_does_not_send_or_verify_a_signature(self) -> None:
        result = self.prepare()
        self.assertTrue(result["ok"])
        self.assertEqual(self.proposal.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)
        self.send.assert_not_called()
        self.verifier.assert_not_called()

    def test_exact_post_is_sent_once_with_disabled_unfurls(self) -> None:
        self.prepare(thread_ts="1200.000001")
        result = self.publish()
        self.assertEqual(result["ts"], "1234.000001")
        envelope = json.loads(self.proposal.read_bytes())
        self.send.assert_called_once_with(
            channel="C12345678", text="Exact approved message", thread_ts="1200.000001",
            client_msg_id=envelope["statement"]["nonce"], unfurl_links=False, unfurl_media=False,
        )
        with self.assertRaisesRegex(post.PostError, "already consumed"):
            self.publish()
        self.assertEqual(self.send.call_count, 1)

    def test_signature_is_required(self) -> None:
        self.prepare()
        self.signature.unlink()
        with self.assertRaises(post.PostError):
            self.publish()
        self.send.assert_not_called()

    def test_invalid_signature_does_not_send(self) -> None:
        self.prepare()
        self.verifier.side_effect = post.PostError("hardware approval signature is invalid")
        with self.assertRaisesRegex(post.PostError, "signature is invalid"):
            self.publish()
        self.send.assert_not_called()

    def test_tampering_fails_hash_check(self) -> None:
        self.prepare()
        self.rewrite({"text": "Changed"}, rehash=False)
        with self.assertRaisesRegex(post.PostError, "hash mismatch"):
            self.publish()
        self.send.assert_not_called()

    def test_rehashed_tampering_still_fails_local_challenge(self) -> None:
        self.prepare()
        self.rewrite({"channel_id": "C87654321"})
        with self.assertRaisesRegex(post.PostError, "mismatched"):
            self.publish()
        self.send.assert_not_called()

    def test_expired_approval_does_not_send(self) -> None:
        self.prepare()
        self.now += post.TTL_SECONDS
        with self.assertRaisesRegex(post.PostError, "expired"):
            self.publish()
        self.send.assert_not_called()

    def test_expiry_during_verification_does_not_send(self) -> None:
        self.prepare()
        self.verifier.side_effect = lambda *arguments: setattr(self, "now", self.now + post.TTL_SECONDS)
        with self.assertRaisesRegex(post.PostError, "expired"):
            self.publish()
        self.send.assert_not_called()

    def test_wrong_workspace_or_bot_does_not_send(self) -> None:
        self.prepare()
        for override in ({"team_id": "T87654321"}, {"bot_user_id": "U87654321"}):
            with self.subTest(override=override), self.assertRaises(post.PostError):
                self.publish(**override)
        self.send.assert_not_called()

    def test_revoked_root_registration_does_not_send(self) -> None:
        self.prepare()
        self.registered.return_value = ("test-only-key", "b" * 64)
        with self.assertRaisesRegex(post.PostError, "revocation epoch mismatch"):
            self.publish()
        self.send.assert_not_called()

    def test_revocation_during_verification_does_not_send(self) -> None:
        self.prepare()
        self.registered.side_effect = [("test-only-key", self.epoch), ("test-only-key", "b" * 64)]
        with self.assertRaisesRegex(post.PostError, "revocation epoch mismatch"):
            self.publish()
        self.send.assert_not_called()

    def test_wrong_scope_or_principal_does_not_send(self) -> None:
        self.prepare()
        for change in ({"scope": "all channels"}, {"principal": "someone-else"}, {"verifier_id": "other-verifier"}):
            original = self.proposal.read_bytes()
            self.rewrite(change)
            with self.subTest(change=change), self.assertRaises(post.PostError):
                self.publish()
            self.proposal.write_bytes(original)
        self.send.assert_not_called()

    def test_failed_send_consumes_approval(self) -> None:
        self.prepare()
        self.send.side_effect = RuntimeError("test transport failure")
        with self.assertRaisesRegex(post.PostError, "approval consumed"):
            self.publish()
        self.send.side_effect = None
        with self.assertRaisesRegex(post.PostError, "already consumed"):
            self.publish()
        self.assertEqual(self.send.call_count, 1)

    def test_bad_receipt_consumes_approval(self) -> None:
        self.prepare()
        self.send.return_value = {"ok": True, "channel": "C87654321", "ts": "1234.000001"}
        with self.assertRaisesRegex(post.PostError, "receipt is invalid"):
            self.publish()
        with self.assertRaisesRegex(post.PostError, "already consumed"):
            self.publish()

    def test_unregistered_nonce_cannot_send(self) -> None:
        self.prepare()
        self.state.write_text('{"challenges":{}}', encoding="utf-8")
        with self.assertRaisesRegex(post.PostError, "absent"):
            self.publish()
        self.send.assert_not_called()

    def test_symlink_and_world_readable_approval_cannot_send(self) -> None:
        self.prepare()
        self.proposal.chmod(0o644)
        with self.assertRaises(post.PostError):
            self.publish()
        self.proposal.chmod(0o600)
        linked = self.root / "linked.json"
        linked.symlink_to(self.proposal)
        with self.assertRaises(post.PostError):
            self.publish(proposal_path=linked)
        self.send.assert_not_called()

    def test_corrupt_state_cannot_send(self) -> None:
        self.prepare()
        self.state.write_text("not-json", encoding="utf-8")
        with self.assertRaises(post.PostError):
            self.publish()
        self.send.assert_not_called()

    def test_duplicate_fields_and_boolean_version_are_rejected(self) -> None:
        self.prepare()
        original = self.proposal.read_bytes()
        self.proposal.write_bytes(b'{"statement":{},' + original[1:])
        with self.assertRaisesRegex(post.PostError, "duplicate"):
            self.publish()
        self.proposal.write_bytes(original)
        self.rewrite({"version": True})
        with self.assertRaises(post.PostError):
            self.publish()
        self.send.assert_not_called()

    def test_prepare_rejects_names_dms_and_invalid_threads(self) -> None:
        for override in ({"channel_id": "gm-jv-planning"}, {"channel_id": "D12345678"}, {"thread_ts": "invalid"}):
            with self.subTest(override=override), self.assertRaises(post.PostError):
                self.prepare(**override)
        self.assertFalse(self.proposal.exists())

    def test_prepare_never_overwrites_existing_proposal(self) -> None:
        self.prepare()
        original = self.proposal.read_bytes()
        with self.assertRaises(post.PostError):
            self.prepare()
        self.assertEqual(self.proposal.read_bytes(), original)

    def test_expired_challenges_are_pruned_on_prepare(self) -> None:
        self.prepare()
        self.now += post.TTL_SECONDS
        self.prepare(proposal_path=self.root / "next.json")
        self.assertEqual(len(json.loads(self.state.read_bytes())["challenges"]), 1)


class SignatureBoundaryTests(unittest.TestCase):
    def test_hardware_touch_flag_is_required(self) -> None:
        def encode_string(value: bytes) -> bytes:
            return len(value).to_bytes(4, "big") + value

        for flags in (0, 1):
            signature_blob = encode_string(b"sk-ssh-ed25519@openssh.com") + encode_string(b"test-signature") + bytes([flags]) + b"\x00" * 4
            envelope = b"SSHSIG\x00\x00\x00\x01" + b"".join(encode_string(value) for value in (
                b"test-public-key", post.VERIFIER_ID.encode(), b"", b"sha512", signature_blob,
            ))
            armor = b"-----BEGIN SSH SIGNATURE-----\n" + base64.b64encode(envelope) + b"\n-----END SSH SIGNATURE-----\n"
            if flags:
                post._require_hardware_touch(armor)
            else:
                with self.assertRaisesRegex(post.PostError, "user presence"):
                    post._require_hardware_touch(armor)
        with self.assertRaises(post.PostError):
            post._require_hardware_touch(b"not a signature")

    def test_software_key_cannot_be_registered_as_hardware_root(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            key = Path(directory) / "software.pub"
            registry = Path(directory) / "registry"
            key.write_text("ssh-ed25519 TEST software-test-key", encoding="utf-8")
            registry.write_text("test", encoding="utf-8")
            with mock.patch.object(post, "SIGNER_KEY", key), mock.patch.object(post, "AUTHORITY_REGISTRY", registry):
                with self.assertRaisesRegex(post.PostError, "not the hardware-backed"):
                    post._registered_signer()

    def test_real_ssh_signature_is_bound_to_exact_bytes_and_namespace(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            key = root / "isolated-test-key"
            payload = root / "payload"
            payload.write_bytes(b"isolated signature verification test")
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True, capture_output=True)
            subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(key), "-n", post.VERIFIER_ID, str(payload)], check=True, capture_output=True)
            signature = payload.with_suffix(".sig").read_bytes()
            material = " ".join(key.with_suffix(".pub").read_text().split()[:2])
            post._signature_valid(payload.read_bytes(), signature, material)
            with self.assertRaisesRegex(post.PostError, "signature is invalid"):
                post._signature_valid(b"tampered", signature, material)
            with mock.patch.object(post, "VERIFIER_ID", "wrong-namespace"):
                with self.assertRaisesRegex(post.PostError, "signature is invalid"):
                    post._signature_valid(payload.read_bytes(), signature, material)


if __name__ == "__main__":
    unittest.main()

