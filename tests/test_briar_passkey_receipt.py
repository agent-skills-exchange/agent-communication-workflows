import base64
import importlib.util
import sys
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


sys.path.insert(0, str(Path(__file__).parent / "fixtures"))

SCRIPTS = Path(__file__).parents[1] / "skills" / "briar" / "scripts"
sys.path.insert(0, str(SCRIPTS))
SCRIPT = SCRIPTS / "briar_passkey_receipt.py"
SPEC = importlib.util.spec_from_file_location("briar_passkey_receipt", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


NOW = 1_800_000_000


def b64url(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.private = Ed25519PrivateKey.generate()
        self.public = self.private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        self.payload = {
            "v": 1,
            "kind": "briar_slack_privilege_assertion",
            "challenge": "a" * 43,
            "statement_sha256": "b" * 64,
            "team_id": "TWORKSPACE",
            "subject_user_id": "UOWNER",
            "dm_channel_id": "D0OWNER123",
            "purpose": "elevate",
            "requested_role": "owner",
            "scopes": ["admin.manage", "health.read"],
            "verifier_id": "briar-passkey-v1",
            "revocation_epoch": 0,
            "credential_id_sha256": "c" * 64,
            "user_verified": True,
            "issued_at": NOW,
            "expires_at": NOW + 30,
            "receipt_nonce": "d" * 43,
        }

    def envelope(self, payload=None, private=None):
        body = payload or self.payload
        key = private or self.private
        return {
            "payload": body,
            "signature": b64url(key.sign(MODULE.canonical_payload(body))),
        }

    def verify(self, envelope=None):
        return MODULE.verify_receipt(
            envelope or self.envelope(),
            self.public,
            expected_verifier_id="briar-passkey-v1",
            clock=lambda: NOW,
        )

    def test_valid_receipt_yields_fully_bound_assertion(self):
        result = self.verify()
        self.assertEqual(result.subject_user_id, "UOWNER")
        self.assertEqual(result.purpose, "elevate")
        self.assertEqual(result.scopes, ("admin.manage", "health.read"))

    def test_modified_payload_and_wrong_key_are_rejected(self):
        envelope = self.envelope()
        envelope["payload"]["requested_role"] = "admin"
        with self.assertRaisesRegex(MODULE.ReceiptError, "signature is invalid"):
            self.verify(envelope)
        other = Ed25519PrivateKey.generate()
        with self.assertRaisesRegex(MODULE.ReceiptError, "signature is invalid"):
            self.verify(self.envelope(private=other))

    def test_expired_future_or_overlong_receipt_is_rejected(self):
        for issued, expires in ((NOW - 31, NOW), (NOW + 6, NOW + 20), (NOW, NOW + 31)):
            with self.subTest(issued=issued, expires=expires):
                payload = {**self.payload, "issued_at": issued, "expires_at": expires}
                with self.assertRaisesRegex(MODULE.ReceiptError, "time window"):
                    self.verify(self.envelope(payload))

    def test_unknown_fields_and_no_user_verification_are_rejected(self):
        payload = {**self.payload, "extra": "not allowed"}
        with self.assertRaisesRegex(MODULE.ReceiptError, "fields are invalid"):
            self.verify(self.envelope(payload))
        payload = {**self.payload, "user_verified": False}
        with self.assertRaisesRegex(MODULE.ReceiptError, "user verification"):
            self.verify(self.envelope(payload))


if __name__ == "__main__":
    unittest.main()

