import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).parent / "fixtures"))

SCRIPT = Path(__file__).parents[1] / "skills" / "briar" / "scripts" / "briar_slack_privilege.py"
SPEC = importlib.util.spec_from_file_location("briar_slack_privilege", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


OWNER = "UOWNER"
ADMIN = "U0ADMIN123"
TEAM = "TWORKSPACE"
OWNER_DM = "D0OWNER123"
ADMIN_DM = "D0ADMIN123"


class Clock:
    def __init__(self, value=1_800_000_000):
        self.value = value

    def __call__(self):
        return self.value


def policy():
    return MODULE.PrivilegePolicy(
        team_id=TEAM,
        owner_user_id=OWNER,
        verifier_id="briar-passkey-v1",
        owner_scopes=("health.read", "usage.read", "admin.manage"),
        delegable_admin_scopes=("health.read", "usage.read"),
        challenge_ttl_seconds=90,
        session_ttl_seconds=900,
    )


def assertion(challenge, user, clock):
    return MODULE.VerifiedAssertion(
        challenge=challenge["nonce"],
        statement_sha256=challenge["statement_sha256"],
        team_id=challenge["team_id"],
        subject_user_id=user,
        dm_channel_id=challenge["dm_channel_id"],
        purpose=challenge["purpose"],
        requested_role=challenge["requested_role"],
        scopes=tuple(challenge["scopes"]),
        verifier_id="briar-passkey-v1",
        revocation_epoch=challenge["revocation_epoch"],
        credential_id_sha256="a" * 64,
        verified_at=int(clock()),
        user_verified=True,
    )


class PrivilegeStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.clock = Clock()
        self.path = Path(self.temporary.name) / "privilege.json"
        self.store = MODULE.PrivilegeStore(self.path, policy(), clock=self.clock)

    def elevate_owner(self):
        challenge = self.store.start_elevation(OWNER, OWNER_DM, "owner")
        return self.store.complete_ceremony(assertion(challenge, OWNER, self.clock))

    def grant_admin(self, expires_in=3600):
        self.elevate_owner()
        challenge = self.store.start_admin_grant(
            OWNER,
            OWNER_DM,
            ADMIN,
            ("health.read",),
            int(self.clock()) + expires_in,
        )
        return self.store.complete_ceremony(assertion(challenge, OWNER, self.clock))

    def enroll_admin(self):
        challenge = self.store.start_admin_enrollment(ADMIN, ADMIN_DM)
        return self.store.complete_ceremony(assertion(challenge, ADMIN, self.clock))

    def test_everyone_is_member_by_default_and_owner_is_exact(self):
        self.assertEqual(self.store.status(OWNER, OWNER_DM)["role"], "member")
        self.assertEqual(self.store.status(ADMIN, ADMIN_DM)["role"], "member")
        with self.assertRaisesRegex(MODULE.PrivilegeError, "owner role is unavailable"):
            self.store.start_elevation(ADMIN, ADMIN_DM, "owner")

    def test_owner_elevation_is_dm_only_single_use_and_expires(self):
        with self.assertRaisesRegex(MODULE.PrivilegeError, "DM-only"):
            self.store.start_elevation(OWNER, "C0PUBLIC", "owner")
        challenge = self.store.start_elevation(OWNER, OWNER_DM, "owner")
        elevated = self.store.complete_ceremony(assertion(challenge, OWNER, self.clock))
        self.assertEqual(elevated["role"], "owner")
        self.assertEqual(self.store.status(OWNER, OWNER_DM)["role"], "owner")
        with self.assertRaisesRegex(MODULE.PrivilegeError, "already consumed"):
            self.store.complete_ceremony(assertion(challenge, OWNER, self.clock))
        self.clock.value += 901
        self.assertEqual(self.store.status(OWNER, OWNER_DM)["role"], "member")

    def test_wrong_subject_consumes_challenge_and_denies(self):
        challenge = self.store.start_elevation(OWNER, OWNER_DM, "owner")
        with self.assertRaisesRegex(MODULE.PrivilegeError, "binding is invalid"):
            self.store.complete_ceremony(assertion(challenge, ADMIN, self.clock))
        with self.assertRaisesRegex(MODULE.PrivilegeError, "already consumed"):
            self.store.complete_ceremony(assertion(challenge, OWNER, self.clock))

    def test_altered_action_binding_consumes_challenge_and_denies(self):
        challenge = self.store.start_elevation(OWNER, OWNER_DM, "owner")
        proof = assertion(challenge, OWNER, self.clock)
        altered = MODULE.VerifiedAssertion(
            **{**proof.__dict__, "purpose": "deescalate"}
        )
        with self.assertRaisesRegex(MODULE.PrivilegeError, "binding is invalid"):
            self.store.complete_ceremony(altered)
        with self.assertRaisesRegex(MODULE.PrivilegeError, "already consumed"):
            self.store.complete_ceremony(proof)

    def test_expired_challenge_is_denied_and_consumed(self):
        challenge = self.store.start_elevation(OWNER, OWNER_DM, "owner")
        self.clock.value += 91
        with self.assertRaisesRegex(MODULE.PrivilegeError, "unknown or already consumed"):
            self.store.complete_ceremony(assertion(challenge, OWNER, self.clock))

    def test_deescalation_requires_a_second_verified_ceremony(self):
        self.elevate_owner()
        challenge = self.store.start_deescalation(OWNER, OWNER_DM)
        self.assertEqual(self.store.status(OWNER, OWNER_DM)["role"], "owner")
        result = self.store.complete_ceremony(assertion(challenge, OWNER, self.clock))
        self.assertEqual(result["role"], "member")
        self.assertEqual(self.store.status(OWNER, OWNER_DM)["role"], "member")

    def test_only_active_owner_can_create_scoped_non_delegable_admin_grant(self):
        with self.assertRaisesRegex(MODULE.PrivilegeError, "active owner"):
            self.store.start_admin_grant(
                OWNER, OWNER_DM, ADMIN, ("health.read",), int(self.clock()) + 3600
            )
        result = self.grant_admin()
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        grant = raw["grants"][result["grant_id"]]
        self.assertFalse(grant["may_delegate"])
        self.assertTrue(grant["consequential_gates_still_apply"])
        with self.assertRaisesRegex(MODULE.PrivilegeError, "admin scope is invalid"):
            self.store.start_admin_grant(
                OWNER, OWNER_DM, "U0OTHER123", ("admin.manage",), int(self.clock()) + 3600
            )

    def test_admin_uses_own_assertion_and_cannot_delegate(self):
        self.grant_admin()
        self.enroll_admin()
        challenge = self.store.start_elevation(ADMIN, ADMIN_DM, "admin")
        with self.assertRaisesRegex(MODULE.PrivilegeError, "binding is invalid"):
            self.store.complete_ceremony(assertion(challenge, OWNER, self.clock))
        challenge = self.store.start_elevation(ADMIN, ADMIN_DM, "admin")
        result = self.store.complete_ceremony(assertion(challenge, ADMIN, self.clock))
        self.assertEqual(result["scopes"], ["health.read"])
        with self.assertRaisesRegex(MODULE.PrivilegeError, "only the owner"):
            self.store.start_admin_grant(
                ADMIN, ADMIN_DM, "U0OTHER123", ("health.read",), int(self.clock()) + 600
            )

    def test_owner_revocation_immediately_invalidates_admin_session(self):
        granted = self.grant_admin()
        self.enroll_admin()
        admin_challenge = self.store.start_elevation(ADMIN, ADMIN_DM, "admin")
        self.store.complete_ceremony(assertion(admin_challenge, ADMIN, self.clock))
        revoke = self.store.start_admin_revoke(OWNER, OWNER_DM, granted["grant_id"])
        result = self.store.complete_ceremony(assertion(revoke, OWNER, self.clock))
        self.assertEqual(result["status"], "revoked")
        self.assertEqual(self.store.status(ADMIN, ADMIN_DM)["role"], "member")

    def test_restart_recovers_valid_session_and_private_metadata_only_audit(self):
        self.elevate_owner()
        restarted = MODULE.PrivilegeStore(self.path, policy(), clock=self.clock)
        self.assertEqual(restarted.status(OWNER, OWNER_DM)["role"], "owner")
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        raw_text = self.path.read_text(encoding="utf-8")
        self.assertNotIn("message", raw_text.lower())
        self.assertNotIn("PRIVATE BODY", raw_text)
        raw = json.loads(raw_text)
        self.assertIn("credential_id_sha256", raw["audit"][-1])

    def test_admin_must_enrol_own_passkey_before_elevation(self):
        self.grant_admin()
        with self.assertRaisesRegex(MODULE.PrivilegeError, "not enrolled"):
            self.store.start_elevation(ADMIN, ADMIN_DM, "admin")
        enrolled = self.enroll_admin()
        self.assertEqual(enrolled["status"], "enrolled")
        challenge = self.store.start_elevation(ADMIN, ADMIN_DM, "admin")
        self.assertEqual(
            self.store.complete_ceremony(assertion(challenge, ADMIN, self.clock))["role"],
            "admin",
        )

    def test_expiry_is_audited_once(self):
        self.elevate_owner()
        self.clock.value += 901
        self.assertEqual(self.store.status(OWNER, OWNER_DM)["role"], "member")
        self.assertEqual(self.store.status(OWNER, OWNER_DM)["role"], "member")
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(
            [row["event"] for row in raw["audit"]].count("session_expired"), 1
        )

    def test_admin_elevation_rejects_a_different_passkey(self):
        self.grant_admin()
        self.enroll_admin()
        challenge = self.store.start_elevation(ADMIN, ADMIN_DM, "admin")
        proof = assertion(challenge, ADMIN, self.clock)
        wrong_passkey = MODULE.VerifiedAssertion(
            **{**proof.__dict__, "credential_id_sha256": "b" * 64}
        )
        with self.assertRaisesRegex(MODULE.PrivilegeError, "does not match"):
            self.store.complete_ceremony(wrong_passkey)


if __name__ == "__main__":
    unittest.main()

