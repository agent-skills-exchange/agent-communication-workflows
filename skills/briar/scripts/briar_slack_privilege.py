#!/usr/bin/env python3
"""Fail-closed privilege state for Briar's Slack operator surface.

This module does not verify WebAuthn cryptography.  It accepts only a compact
verification result from the WebAuthn boundary and atomically consumes the
matching challenge before changing privilege state.  Slack messages never call
``complete_ceremony`` directly.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import secrets
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator


class PrivilegeError(RuntimeError):
    """A non-secret privilege-state failure."""


@dataclass(frozen=True)
class PrivilegePolicy:
    team_id: str
    owner_user_id: str
    verifier_id: str
    owner_scopes: tuple[str, ...]
    delegable_admin_scopes: tuple[str, ...]
    challenge_ttl_seconds: int = 90
    session_ttl_seconds: int = 900

    def __post_init__(self) -> None:
        if not self.team_id.startswith("T") or not self.owner_user_id.startswith("U"):
            raise PrivilegeError("privilege policy has invalid Slack identity")
        if not self.verifier_id or not self.owner_scopes:
            raise PrivilegeError("privilege policy is incomplete")
        if not 1 <= self.challenge_ttl_seconds <= 90:
            raise PrivilegeError("challenge TTL must be between 1 and 90 seconds")
        if not 1 <= self.session_ttl_seconds <= 3600:
            raise PrivilegeError("session TTL must be between 1 and 3600 seconds")
        if not set(self.delegable_admin_scopes).issubset(self.owner_scopes):
            raise PrivilegeError("admin scopes must be a subset of owner scopes")


@dataclass(frozen=True)
class VerifiedAssertion:
    """Minimal result emitted only after WebAuthn verification succeeds."""

    challenge: str
    statement_sha256: str
    team_id: str
    subject_user_id: str
    dm_channel_id: str
    purpose: str
    requested_role: str
    scopes: tuple[str, ...]
    verifier_id: str
    revocation_epoch: int
    credential_id_sha256: str
    verified_at: int
    user_verified: bool


def _canonical_sha256(value: dict[str, Any]) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class PrivilegeStore:
    """Private, restart-safe role grants, sessions, challenges and audit."""

    def __init__(
        self,
        path: Path,
        policy: PrivilegePolicy,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.path = path
        self.lock_path = path.with_suffix(path.suffix + ".lock")
        self.policy = policy
        self.clock = clock

    def _empty(self) -> dict[str, Any]:
        return {
            "version": 1,
            "revocation_epoch": 0,
            "grants": {},
            "sessions": {},
            "challenges": {},
            "audit": [],
        }

    @contextmanager
    def _transaction(self) -> Iterator[dict[str, Any]]:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.path.parent, 0o700)
        descriptor = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            os.fchmod(descriptor, 0o600)
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            if self.path.exists():
                if self.path.is_symlink() or not self.path.is_file():
                    raise PrivilegeError("privilege state must be a regular file")
                if self.path.stat().st_mode & 0o077:
                    raise PrivilegeError("privilege state must be mode 0600")
                try:
                    body = json.loads(self.path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    raise PrivilegeError("privilege state is unreadable") from exc
            else:
                body = self._empty()
            self._validate(body)
            yield body
            self._write(body)
        finally:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)

    def _validate(self, body: dict[str, Any]) -> None:
        if not isinstance(body, dict) or body.get("version") != 1:
            raise PrivilegeError("privilege state version is invalid")
        if not isinstance(body.get("revocation_epoch"), int):
            raise PrivilegeError("privilege revocation epoch is invalid")
        for field in ("grants", "sessions", "challenges"):
            if not isinstance(body.get(field), dict):
                raise PrivilegeError(f"privilege {field} are invalid")
        if not isinstance(body.get("audit"), list):
            raise PrivilegeError("privilege audit is invalid")

    def _write(self, body: dict[str, Any]) -> None:
        descriptor, raw_path = tempfile.mkstemp(prefix=".slack-privilege-", dir=self.path.parent)
        temporary = Path(raw_path)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                json.dump(body, output, indent=2, sort_keys=True)
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, self.path)
        finally:
            try:
                temporary.unlink()
            except OSError:
                pass

    def _now(self) -> int:
        return int(self.clock())

    def _expire(self, body: dict[str, Any], now: int) -> None:
        """Retire expired state once and leave a metadata-only audit trail."""
        for user_id, session in list(body["sessions"].items()):
            if isinstance(session, dict) and session.get("expires_at", 0) <= now:
                body["sessions"].pop(user_id, None)
                self._audit(body, "session_expired", session, now)
        for grant_id, grant in body["grants"].items():
            if (
                isinstance(grant, dict)
                and grant.get("status") == "active"
                and grant.get("expires_at", 0) <= now
            ):
                grant["status"] = "expired"
                grant["expired_at"] = now
                self._audit(body, "grant_expired", grant, now)
                body["sessions"].pop(str(grant.get("subject_user_id", "")), None)
        for nonce, challenge in list(body["challenges"].items()):
            if isinstance(challenge, dict) and challenge.get("expires_at", 0) <= now:
                body["challenges"].pop(nonce, None)
                self._audit(body, "challenge_expired", challenge, now)

    @staticmethod
    def _require_dm(dm_channel_id: str) -> None:
        if not isinstance(dm_channel_id, str) or not dm_channel_id.startswith("D"):
            raise PrivilegeError("privilege ceremonies are DM-only")

    def _active_session(
        self, body: dict[str, Any], user_id: str, dm_channel_id: str, now: int
    ) -> dict[str, Any] | None:
        session = body["sessions"].get(user_id)
        if not isinstance(session, dict):
            return None
        if (
            session.get("team_id") != self.policy.team_id
            or session.get("user_id") != user_id
            or session.get("dm_channel_id") != dm_channel_id
            or session.get("revocation_epoch") != body["revocation_epoch"]
            or not isinstance(session.get("expires_at"), int)
            or session["expires_at"] <= now
        ):
            return None
        if session.get("role") == "owner" and user_id != self.policy.owner_user_id:
            return None
        if session.get("role") == "admin":
            grant = body["grants"].get(session.get("grant_id"))
            if not self._grant_is_active(body, grant, user_id, now):
                return None
        return session

    @staticmethod
    def _grant_is_active(
        body: dict[str, Any], grant: Any, user_id: str, now: int
    ) -> bool:
        return bool(
            isinstance(grant, dict)
            and grant.get("subject_user_id") == user_id
            and grant.get("status") == "active"
            and grant.get("may_delegate") is False
            and grant.get("revocation_epoch") == body["revocation_epoch"]
            and isinstance(grant.get("not_before"), int)
            and grant["not_before"] <= now
            and isinstance(grant.get("expires_at"), int)
            and grant["expires_at"] > now
        )

    def status(self, user_id: str, dm_channel_id: str) -> dict[str, Any]:
        self._require_dm(dm_channel_id)
        now = self._now()
        with self._transaction() as body:
            self._expire(body, now)
            session = self._active_session(body, user_id, dm_channel_id, now)
            if session is None:
                return {"role": "member", "scopes": [], "expires_at": None}
            return {
                "role": session["role"],
                "scopes": list(session["scopes"]),
                "expires_at": session["expires_at"],
            }

    def _new_challenge(
        self,
        body: dict[str, Any],
        *,
        purpose: str,
        actor_user_id: str,
        subject_user_id: str,
        dm_channel_id: str,
        requested_role: str,
        scopes: tuple[str, ...],
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = self._now()
        nonce = secrets.token_urlsafe(32)
        row: dict[str, Any] = {
            "version": 1,
            "purpose": purpose,
            "team_id": self.policy.team_id,
            "actor_user_id": actor_user_id,
            "subject_user_id": subject_user_id,
            "dm_channel_id": dm_channel_id,
            "requested_role": requested_role,
            "scopes": sorted(set(scopes)),
            "nonce": nonce,
            "issued_at": now,
            "expires_at": now + self.policy.challenge_ttl_seconds,
            "verifier_id": self.policy.verifier_id,
            "revocation_epoch": body["revocation_epoch"],
        }
        if extra:
            row.update(extra)
        row["statement_sha256"] = _canonical_sha256(row)
        body["challenges"][nonce] = row
        self._audit(body, "challenge_issued", row, now)
        return dict(row)

    def start_elevation(
        self, user_id: str, dm_channel_id: str, requested_role: str
    ) -> dict[str, Any]:
        self._require_dm(dm_channel_id)
        if requested_role not in {"owner", "admin"}:
            raise PrivilegeError("requested role is invalid")
        now = self._now()
        with self._transaction() as body:
            self._expire(body, now)
            if self._active_session(body, user_id, dm_channel_id, now) is not None:
                raise PrivilegeError("an elevated session is already active")
            if requested_role == "owner":
                if user_id != self.policy.owner_user_id:
                    raise PrivilegeError("owner role is unavailable")
                scopes = self.policy.owner_scopes
                extra = None
            else:
                matching = [
                    (grant_id, grant)
                    for grant_id, grant in body["grants"].items()
                    if self._grant_is_active(body, grant, user_id, now)
                ]
                if len(matching) != 1:
                    raise PrivilegeError("one active admin grant is required")
                grant_id, grant = matching[0]
                if not grant.get("credential_id_sha256"):
                    raise PrivilegeError("admin passkey is not enrolled")
                scopes = tuple(grant["scopes"])
                extra = {"grant_id": grant_id, "grant_expires_at": grant["expires_at"]}
            return self._new_challenge(
                body,
                purpose="elevate",
                actor_user_id=user_id,
                subject_user_id=user_id,
                dm_channel_id=dm_channel_id,
                requested_role=requested_role,
                scopes=scopes,
                extra=extra,
            )

    def start_deescalation(self, user_id: str, dm_channel_id: str) -> dict[str, Any]:
        self._require_dm(dm_channel_id)
        with self._transaction() as body:
            now = self._now()
            self._expire(body, now)
            session = self._active_session(body, user_id, dm_channel_id, now)
            if session is None:
                raise PrivilegeError("no elevated session is active")
            return self._new_challenge(
                body,
                purpose="deescalate",
                actor_user_id=user_id,
                subject_user_id=user_id,
                dm_channel_id=dm_channel_id,
                requested_role=session["role"],
                scopes=tuple(session["scopes"]),
            )

    def start_admin_grant(
        self,
        owner_user_id: str,
        dm_channel_id: str,
        subject_user_id: str,
        scopes: tuple[str, ...],
        grant_expires_at: int,
    ) -> dict[str, Any]:
        self._require_dm(dm_channel_id)
        now = self._now()
        requested = tuple(sorted(set(scopes)))
        if owner_user_id != self.policy.owner_user_id:
            raise PrivilegeError("only the owner may grant admin eligibility")
        if subject_user_id == self.policy.owner_user_id or not subject_user_id.startswith("U"):
            raise PrivilegeError("admin subject is invalid")
        if not requested or not set(requested).issubset(self.policy.delegable_admin_scopes):
            raise PrivilegeError("admin scope is invalid")
        if grant_expires_at <= now or grant_expires_at > now + 31 * 24 * 3600:
            raise PrivilegeError("admin grant expiry is invalid")
        with self._transaction() as body:
            self._expire(body, now)
            session = self._active_session(body, owner_user_id, dm_channel_id, now)
            if session is None or session.get("role") != "owner":
                raise PrivilegeError("an active owner session is required")
            return self._new_challenge(
                body,
                purpose="grant_admin",
                actor_user_id=owner_user_id,
                subject_user_id=subject_user_id,
                dm_channel_id=dm_channel_id,
                requested_role="admin",
                scopes=requested,
                extra={
                    "grant_id": secrets.token_urlsafe(24),
                    "grant_not_before": now,
                    "grant_expires_at": grant_expires_at,
                },
            )

    def start_admin_revoke(
        self, owner_user_id: str, dm_channel_id: str, grant_id: str
    ) -> dict[str, Any]:
        self._require_dm(dm_channel_id)
        now = self._now()
        with self._transaction() as body:
            self._expire(body, now)
            session = self._active_session(body, owner_user_id, dm_channel_id, now)
            grant = body["grants"].get(grant_id)
            if owner_user_id != self.policy.owner_user_id or session is None or session.get("role") != "owner":
                raise PrivilegeError("an active owner session is required")
            if not isinstance(grant, dict) or grant.get("status") != "active":
                raise PrivilegeError("active admin grant not found")
            return self._new_challenge(
                body,
                purpose="revoke_admin",
                actor_user_id=owner_user_id,
                subject_user_id=grant["subject_user_id"],
                dm_channel_id=dm_channel_id,
                requested_role="admin",
                scopes=tuple(grant["scopes"]),
                extra={"grant_id": grant_id},
            )

    def start_admin_enrollment(
        self, user_id: str, dm_channel_id: str
    ) -> dict[str, Any]:
        """Start registration of the nominated admin's own passkey."""
        self._require_dm(dm_channel_id)
        now = self._now()
        with self._transaction() as body:
            self._expire(body, now)
            matching = [
                (grant_id, grant)
                for grant_id, grant in body["grants"].items()
                if self._grant_is_active(body, grant, user_id, now)
            ]
            if len(matching) != 1:
                raise PrivilegeError("one active admin grant is required")
            grant_id, grant = matching[0]
            if grant.get("credential_id_sha256"):
                raise PrivilegeError("admin passkey is already enrolled")
            return self._new_challenge(
                body,
                purpose="enroll_admin",
                actor_user_id=user_id,
                subject_user_id=user_id,
                dm_channel_id=dm_channel_id,
                requested_role="admin",
                scopes=tuple(grant["scopes"]),
                extra={"grant_id": grant_id, "grant_expires_at": grant["expires_at"]},
            )

    def cancel_challenge(self, nonce: str) -> None:
        """Consume a challenge which could not be registered with the verifier."""
        with self._transaction() as body:
            row = body["challenges"].pop(nonce, None)
            if isinstance(row, dict):
                self._audit(body, "challenge_cancelled", row, self._now())

    def pending_challenge(self, user_id: str, dm_channel_id: str) -> dict[str, Any]:
        """Return the one current challenge for this exact subject and DM route."""
        self._require_dm(dm_channel_id)
        now = self._now()
        with self._transaction() as body:
            self._expire(body, now)
            matches = [
                row
                for row in body["challenges"].values()
                if isinstance(row, dict)
                and row.get("actor_user_id") == user_id
                and row.get("dm_channel_id") == dm_channel_id
            ]
            if len(matches) != 1:
                raise PrivilegeError("one current passkey challenge is required")
            return dict(matches[0])

    def active_grants(self, owner_user_id: str, dm_channel_id: str) -> list[dict[str, Any]]:
        """Return metadata-only admin grants to an actively elevated owner."""
        self._require_dm(dm_channel_id)
        now = self._now()
        with self._transaction() as body:
            self._expire(body, now)
            session = self._active_session(body, owner_user_id, dm_channel_id, now)
            if (
                owner_user_id != self.policy.owner_user_id
                or session is None
                or session.get("role") != "owner"
            ):
                raise PrivilegeError("an active owner session is required")
            return [
                {
                    "grant_id": grant_id,
                    "subject_user_id": grant.get("subject_user_id"),
                    "scopes": list(grant.get("scopes", [])),
                    "expires_at": grant.get("expires_at"),
                    "status": grant.get("status"),
                    "enrolled": bool(grant.get("credential_id_sha256")),
                }
                for grant_id, grant in body["grants"].items()
                if isinstance(grant, dict) and grant.get("status") == "active"
            ]

    def complete_ceremony(self, assertion: VerifiedAssertion) -> dict[str, Any]:
        now = self._now()
        if not assertion.user_verified:
            raise PrivilegeError("WebAuthn user verification is required")
        if assertion.verifier_id != self.policy.verifier_id:
            raise PrivilegeError("WebAuthn verifier does not match policy")
        if abs(now - assertion.verified_at) > 30:
            raise PrivilegeError("WebAuthn verification result is stale")
        if len(assertion.credential_id_sha256) != 64:
            raise PrivilegeError("WebAuthn credential reference is invalid")
        result: dict[str, Any] | None = None
        denied: PrivilegeError | None = None
        with self._transaction() as body:
            self._expire(body, now)
            row = body["challenges"].pop(assertion.challenge, None)
            if not isinstance(row, dict):
                raise PrivilegeError("challenge is unknown or already consumed")
            # The challenge is consumed before every success or failure below.
            if (
                row.get("expires_at", 0) <= now
                or row.get("verifier_id") != assertion.verifier_id
                or row.get("revocation_epoch") != body["revocation_epoch"]
                or row.get("actor_user_id") != assertion.subject_user_id
                or row.get("statement_sha256") != assertion.statement_sha256
                or row.get("team_id") != assertion.team_id
                or row.get("dm_channel_id") != assertion.dm_channel_id
                or row.get("purpose") != assertion.purpose
                or row.get("requested_role") != assertion.requested_role
                or tuple(row.get("scopes", ())) != tuple(assertion.scopes)
                or row.get("revocation_epoch") != assertion.revocation_epoch
            ):
                self._audit(body, "challenge_denied", row, now)
                denied = PrivilegeError("challenge binding is invalid")
            else:
                purpose = row["purpose"]
                try:
                    if purpose == "elevate":
                        result = self._complete_elevation(
                            body, row, assertion.credential_id_sha256, now
                        )
                    elif purpose == "deescalate":
                        result = self._complete_deescalation(
                            body, row, assertion.credential_id_sha256
                        )
                    elif purpose == "grant_admin":
                        result = self._complete_admin_grant(body, row)
                    elif purpose == "revoke_admin":
                        result = self._complete_admin_revoke(body, row, now)
                    elif purpose == "enroll_admin":
                        result = self._complete_admin_enrollment(
                            body, row, assertion.credential_id_sha256, now
                        )
                    else:
                        raise PrivilegeError("challenge purpose is invalid")
                except PrivilegeError as exc:
                    self._audit(body, "challenge_denied", row, now)
                    denied = exc
                else:
                    self._audit(
                        body,
                        f"{purpose}_completed",
                        row,
                        now,
                        credential_id_sha256=assertion.credential_id_sha256,
                    )
        if denied is not None:
            raise denied
        if result is None:
            raise PrivilegeError("ceremony produced no result")
        return result

    def _complete_elevation(
        self,
        body: dict[str, Any],
        row: dict[str, Any],
        credential_id_sha256: str,
        now: int,
    ) -> dict[str, Any]:
        user_id = row["subject_user_id"]
        role = row["requested_role"]
        expiry = now + self.policy.session_ttl_seconds
        if role == "owner":
            if user_id != self.policy.owner_user_id:
                raise PrivilegeError("owner challenge subject is invalid")
        elif role == "admin":
            grant = body["grants"].get(row.get("grant_id"))
            if not self._grant_is_active(body, grant, user_id, now):
                raise PrivilegeError("admin grant is no longer active")
            if not grant.get("credential_id_sha256"):
                raise PrivilegeError("admin passkey is not enrolled")
            if grant.get("credential_id_sha256") != credential_id_sha256:
                raise PrivilegeError("admin passkey does not match enrollment")
            expiry = min(expiry, grant["expires_at"])
        else:
            raise PrivilegeError("elevation role is invalid")
        session = {
            "team_id": self.policy.team_id,
            "user_id": user_id,
            "dm_channel_id": row["dm_channel_id"],
            "role": role,
            "scopes": list(row["scopes"]),
            "issued_at": now,
            "expires_at": expiry,
            "revocation_epoch": body["revocation_epoch"],
            "credential_id_sha256": credential_id_sha256,
        }
        if role == "admin":
            session["grant_id"] = row["grant_id"]
        body["sessions"][user_id] = session
        return {"role": role, "scopes": list(row["scopes"]), "expires_at": expiry}

    @staticmethod
    def _complete_deescalation(
        body: dict[str, Any], row: dict[str, Any], credential_id_sha256: str
    ) -> dict[str, Any]:
        session = body["sessions"].get(row["actor_user_id"])
        if not isinstance(session, dict):
            raise PrivilegeError("elevated session is no longer active")
        if session.get("credential_id_sha256") != credential_id_sha256:
            raise PrivilegeError("deescalation passkey does not match elevation")
        body["sessions"].pop(row["actor_user_id"], None)
        return {"role": "member", "expires_at": None}

    @staticmethod
    def _complete_admin_grant(body: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
        grant = {
            "grant_id": row["grant_id"],
            "team_id": row["team_id"],
            "issuer_user_id": row["actor_user_id"],
            "subject_user_id": row["subject_user_id"],
            "role": "admin",
            "scopes": list(row["scopes"]),
            "may_delegate": False,
            "consequential_gates_still_apply": True,
            "not_before": row["grant_not_before"],
            "expires_at": row["grant_expires_at"],
            "revocation_epoch": row["revocation_epoch"],
            "status": "active",
        }
        body["grants"][row["grant_id"]] = grant
        return {"grant_id": row["grant_id"], "status": "active"}

    @staticmethod
    def _complete_admin_revoke(
        body: dict[str, Any], row: dict[str, Any], now: int
    ) -> dict[str, Any]:
        grant = body["grants"].get(row["grant_id"])
        if not isinstance(grant, dict) or grant.get("status") != "active":
            raise PrivilegeError("admin grant is no longer active")
        grant["status"] = "revoked"
        grant["revoked_at"] = now
        body["sessions"].pop(grant["subject_user_id"], None)
        return {"grant_id": row["grant_id"], "status": "revoked"}

    @staticmethod
    def _complete_admin_enrollment(
        body: dict[str, Any],
        row: dict[str, Any],
        credential_id_sha256: str,
        now: int,
    ) -> dict[str, Any]:
        grant = body["grants"].get(row["grant_id"])
        if not PrivilegeStore._grant_is_active(
            body, grant, row["subject_user_id"], now
        ):
            raise PrivilegeError("admin grant is no longer active")
        if grant.get("credential_id_sha256"):
            raise PrivilegeError("admin passkey is already enrolled")
        grant["credential_id_sha256"] = credential_id_sha256
        grant["enrolled_at"] = now
        return {"grant_id": row["grant_id"], "status": "enrolled"}

    @staticmethod
    def _audit(
        body: dict[str, Any],
        event: str,
        row: dict[str, Any],
        now: int,
        *,
        credential_id_sha256: str | None = None,
    ) -> None:
        entry = {
            "event": event,
            "at": now,
            "team_id": row.get("team_id"),
            "actor_user_id": row.get("actor_user_id", row.get("user_id", row.get("issuer_user_id"))),
            "subject_user_id": row.get("subject_user_id"),
            "requested_role": row.get("requested_role", row.get("role")),
            "purpose": row.get("purpose"),
            "statement_sha256": row.get("statement_sha256"),
            "revocation_epoch": row.get("revocation_epoch"),
        }
        if row.get("grant_id") is not None:
            entry["grant_id"] = row.get("grant_id")
        if credential_id_sha256 is not None:
            entry["credential_id_sha256"] = credential_id_sha256
        body["audit"].append(entry)
        del body["audit"][:-1000]

