import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


sys.path.insert(0, str(Path(__file__).parent / "fixtures"))

SCRIPTS = Path(__file__).parents[1] / "skills" / "briar" / "scripts"
EXAMPLE_POLICY = Path(__file__).parent / "fixtures" / "slack-privilege-policy.example.json"
sys.path.insert(0, str(SCRIPTS))
import briar_passkey_receipt as receipt_module
import briar_slack_operator as module


class Clock:
    def __init__(self, value=1_800_000_000):
        self.value = value

    def __call__(self):
        return self.value


def b64url(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


class FakeVerifier:
    def __init__(self, private, clock):
        self.private = private
        self.clock = clock
        self.challenges = {}

    def register(self, challenge):
        self.challenges[challenge["nonce"]] = challenge
        return "https://passkey.example.test/c/opaque"

    def receipt(self, nonce):
        challenge = self.challenges[nonce]
        payload = {
            "v": 1,
            "kind": "briar_slack_privilege_assertion",
            "challenge": nonce,
            "statement_sha256": challenge["statement_sha256"],
            "team_id": challenge["team_id"],
            "subject_user_id": challenge["actor_user_id"],
            "dm_channel_id": challenge["dm_channel_id"],
            "purpose": challenge["purpose"],
            "requested_role": challenge["requested_role"],
            "scopes": challenge["scopes"],
            "verifier_id": challenge["verifier_id"],
            "revocation_epoch": challenge["revocation_epoch"],
            "credential_id_sha256": "a" * 64,
            "user_verified": True,
            "issued_at": int(self.clock()),
            "expires_at": int(self.clock()) + 30,
            "receipt_nonce": "r" * 43,
        }
        return {
            "payload": payload,
            "signature": b64url(
                self.private.sign(receipt_module.canonical_payload(payload))
            ),
        }


def event(user, text, channel="D0PRIVATE", conversation_type="dm"):
    return {
        "team_id": module.OWNER_TEAM_ID,
        "sender_id": user,
        "channel_id": channel,
        "conversation_type": conversation_type,
        "text": text,
    }


class OperatorTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.clock = Clock()
        self.private = Ed25519PrivateKey.generate()
        public = self.private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        policy = module.PrivilegePolicy(
            team_id=module.OWNER_TEAM_ID,
            owner_user_id=module.OWNER_USER_ID,
            verifier_id="briar-passkey-v1",
            owner_scopes=module.CURATED_OWNER_SCOPES,
            delegable_admin_scopes=module.CURATED_ADMIN_SCOPES,
            challenge_ttl_seconds=90,
            session_ttl_seconds=900,
        )
        configuration = module.OperatorConfiguration(
            policy=policy,
            verifier_base_url="https://passkey.example.test",
            verifier_public_key=public,
        )
        self.verifier = FakeVerifier(self.private, self.clock)
        self.operator = module.SlackOperator(
            configuration,
            Path(self.temporary.name) / "state.json",
            health=lambda: {"ok": True},
            usage=lambda key: {"key": key},
            clock=self.clock,
            verifier=self.verifier,
        )
        self.qr = mock.patch.object(module, "_qr_text", return_value="[QR]")
        self.qr.start()
        self.addCleanup(self.qr.stop)

    def complete(self, user, channel="D0PRIVATE"):
        return self.operator.handle(event(user, "operator complete", channel))

    def test_example_policy_is_inert_until_public_key_is_replaced(self):
        path = Path(self.temporary.name) / "privilege-policy.json"
        path.write_bytes(EXAMPLE_POLICY.read_bytes())
        path.chmod(0o600)
        with self.assertRaisesRegex(module.OperatorError, "verifier key is invalid"):
            module.load_configuration(path)

    def elevate_owner(self):
        self.operator.handle(event(module.OWNER_USER_ID, "operator elevate owner"))
        return self.complete(module.OWNER_USER_ID)

    def test_ordinary_member_path_is_unchanged_and_channels_do_not_expose_qr(self):
        self.assertIsNone(self.operator.handle(event("U0MEMBER", "hello")))
        status = json.loads(self.operator.handle(event("U0MEMBER", "operator status")))
        self.assertEqual(status["role"], "member")
        denied = self.operator.handle(
            event("U0MEMBER", "operator elevate admin", "C0PUBLIC", "channel")
        )
        self.assertNotIn("QR", denied)

    def test_help_explains_both_ceremonies_only_in_dm(self):
        help_text = self.operator.handle(event("U0MEMBER", "operator help"))
        self.assertIn("operator elevate owner", help_text)
        self.assertIn("operator enrol admin", help_text)
        self.assertIn("QR possession", help_text)
        channel_text = self.operator.handle(
            event("U0MEMBER", "operator help", "C0PUBLIC", "channel")
        )
        self.assertEqual(channel_text, "That request is unavailable in channels.")
        self.assertNotIn("elevate", channel_text)
        self.assertEqual(help_text, module.operator_help_text())

    def test_only_exact_owner_can_elevate_and_read_curated_context(self):
        self.assertIn(
            "denied",
            self.operator.handle(event("U0OTHER", "operator elevate owner")),
        )
        self.assertEqual(json.loads(self.elevate_owner())["role"], "owner")
        context = json.loads(
            self.operator.handle(event(module.OWNER_USER_ID, "operator context"))
        )
        self.assertEqual(context["secrets"], "unavailable")
        self.assertEqual(context["arbitrary_outbound"], "unavailable")

    def test_owner_grants_exact_admin_then_admin_enrols_own_passkey(self):
        admin = "U0ADMIN123"
        self.elevate_owner()
        started = self.operator.handle(
            event(
                module.OWNER_USER_ID,
                f"operator grant {admin} 3600 health.read,context.read",
            )
        )
        self.assertIn("[QR]", started)
        self.complete(module.OWNER_USER_ID)
        self.assertIn("denied", self.operator.handle(event(admin, "operator elevate admin")))
        self.assertIn("[QR]", self.operator.handle(event(admin, "operator enrol admin")))
        self.complete(admin)
        self.assertIn("[QR]", self.operator.handle(event(admin, "operator elevate admin")))
        self.assertEqual(json.loads(self.complete(admin))["role"], "admin")
        self.assertEqual(json.loads(self.operator.handle(event(admin, "operator health"))), {"ok": True})
        self.assertIn("denied", self.operator.handle(event(admin, "operator grants")))

    def test_deescalation_is_a_second_passkey_ceremony(self):
        self.elevate_owner()
        self.assertIn(
            "[QR]",
            self.operator.handle(event(module.OWNER_USER_ID, "operator deescalate")),
        )
        self.assertEqual(json.loads(self.complete(module.OWNER_USER_ID))["role"], "member")


if __name__ == "__main__":
    unittest.main()

