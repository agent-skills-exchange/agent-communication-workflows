#!/usr/bin/env python3
"""Deterministic, passkey-gated Slack operator commands for Briar."""

from __future__ import annotations

import base64
import json
import re
import shlex
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from briar_passkey_receipt import ReceiptError, verify_receipt
from briar_slack_privilege import PrivilegeError, PrivilegePolicy, PrivilegeStore
from briar_slack_verifier import VerifierClient, VerifierError


# Required trusted private source; no environment/configuration fallback.
from briar_slack_site import OWNER_TEAM_ID, OWNER_USER_ID
CURATED_OWNER_SCOPES = (
    "admin.manage",
    "context.read",
    "health.read",
    "usage.read",
)
CURATED_ADMIN_SCOPES = ("context.read", "health.read", "usage.read")
USER_RE = re.compile(r"^U[A-Z0-9]+$")
GRANT_RE = re.compile(r"^[A-Za-z0-9_-]{20,128}$")


class OperatorError(RuntimeError):
    """A fixed, safe operator-path error."""


def operator_help_text() -> str:
    return (
        "Briar operator mode is DM-only. Everyone, including the principal, starts as a member.\n\n"
        "Owner path (exact identity pinned by the private host source):\n"
        "• `operator elevate owner` → scan and approve the QR with the principal's passkey → `operator complete`\n"
        "• `operator health`, `operator usage`, `operator context`, `operator grants`\n"
        "• `operator deescalate` → approve its new QR → `operator complete`\n\n"
        "Delegated-admin path:\n"
        "• Elevated owner: `operator grant U0123456789 3600 health.read,context.read` → approve → `operator complete`\n"
        "• Nominated user: `operator enrol admin` → approve with their own passkey → `operator complete`\n"
        "• Then: `operator elevate admin` → approve → `operator complete`\n"
        "• Owner revocation: `operator grants`, then `operator revoke <grant_id>` → approve → `operator complete`\n\n"
        "Available delegated scopes: `health.read`, `usage.read`, `context.read`. "
        "Admins cannot grant roles, widen or renew themselves, become owner, access secrets, "
        "send arbitrarily, restart services, change configuration or hosts, or bypass separate "
        "action-bound hardware approval. QR possession or Slack identity alone never elevates."
    )


@dataclass(frozen=True)
class OperatorConfiguration:
    policy: PrivilegePolicy
    verifier_base_url: str
    verifier_public_key: bytes


def _b64url(value: str) -> bytes:
    if not isinstance(value, str) or not value or "=" in value:
        raise OperatorError("operator verifier key is malformed")
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (ValueError, TypeError) as exc:
        raise OperatorError("operator verifier key is malformed") from exc


def load_configuration(path: Path) -> OperatorConfiguration:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
            raise OperatorError("operator policy must be a mode-0600 regular file")
        body = json.loads(path.read_text(encoding="utf-8"))
    except OperatorError:
        raise
    except (OSError, json.JSONDecodeError) as exc:
        raise OperatorError("operator policy is unavailable") from exc
    if not isinstance(body, dict) or body.get("version") != 1:
        raise OperatorError("operator policy version is invalid")
    if body.get("team_id") != OWNER_TEAM_ID or body.get("owner_user_id") != OWNER_USER_ID:
        raise OperatorError("operator root identity is invalid")
    owner_scopes = tuple(sorted(body.get("owner_scopes", [])))
    admin_scopes = tuple(sorted(body.get("delegable_admin_scopes", [])))
    if owner_scopes != CURATED_OWNER_SCOPES:
        raise OperatorError("owner capability set is invalid")
    if not admin_scopes or not set(admin_scopes).issubset(CURATED_ADMIN_SCOPES):
        raise OperatorError("delegated capability set is invalid")
    public_key = _b64url(body.get("verifier_public_key_b64url"))
    if len(public_key) != 32:
        raise OperatorError("operator verifier key is invalid")
    policy = PrivilegePolicy(
        team_id=OWNER_TEAM_ID,
        owner_user_id=OWNER_USER_ID,
        verifier_id=str(body.get("verifier_id", "")),
        owner_scopes=owner_scopes,
        delegable_admin_scopes=admin_scopes,
        challenge_ttl_seconds=int(body.get("challenge_ttl_seconds", 90)),
        session_ttl_seconds=int(body.get("session_ttl_seconds", 900)),
    )
    return OperatorConfiguration(
        policy=policy,
        verifier_base_url=str(body.get("verifier_base_url", "")),
        verifier_public_key=public_key,
    )


def _qr_text(url: str) -> str:
    try:
        import qrcode
    except ImportError as exc:
        raise OperatorError("QR runtime is unavailable") from exc
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    if len(matrix) > 69:
        raise OperatorError("passkey ceremony URL is too large")
    rows: list[str] = []
    for offset in range(0, len(matrix), 2):
        upper = matrix[offset]
        lower = matrix[offset + 1] if offset + 1 < len(matrix) else [False] * len(upper)
        rows.append(
            "".join(
                "█" if top and bottom else "▀" if top else "▄" if bottom else " "
                for top, bottom in zip(upper, lower)
            )
        )
    return "```\n" + "\n".join(rows) + "\n```"


class SlackOperator:
    def __init__(
        self,
        configuration: OperatorConfiguration,
        state_path: Path,
        *,
        health: Callable[[], dict[str, Any]],
        usage: Callable[[str], dict[str, Any]],
        clock: Callable[[], float] = time.time,
        verifier: VerifierClient | None = None,
    ) -> None:
        self.configuration = configuration
        self.store = PrivilegeStore(state_path, configuration.policy, clock=clock)
        self.verifier = verifier or VerifierClient(configuration.verifier_base_url)
        self.health = health
        self.usage = usage
        self.clock = clock

    @staticmethod
    def is_command(event: dict[str, Any]) -> bool:
        text = event.get("text")
        return isinstance(text, str) and text.strip().lower().startswith("operator ")

    def _register(self, challenge: dict[str, Any]) -> str:
        try:
            url = self.verifier.register(challenge)
        except VerifierError:
            self.store.cancel_challenge(str(challenge["nonce"]))
            raise
        return (
            "Scan this single-use QR on your passkey device, verify the exact action "
            f"shown there, then send `operator complete` here. Expires at {challenge['expires_at']} UTC.\n"
            + _qr_text(url)
        )

    def _status(self, user_id: str, dm_channel_id: str) -> dict[str, Any]:
        return self.store.status(user_id, dm_channel_id)

    def _require_scope(self, user_id: str, dm_channel_id: str, scope: str) -> dict[str, Any]:
        status = self._status(user_id, dm_channel_id)
        if scope not in status["scopes"]:
            raise OperatorError("the current elevated session lacks that capability")
        return status

    def handle(self, event: dict[str, Any]) -> str | None:
        if not self.is_command(event):
            return None
        if event.get("team_id") != OWNER_TEAM_ID:
            return "That request is unavailable."
        if event.get("conversation_type") != "dm" or not str(event.get("channel_id", "")).startswith("D"):
            return "That request is unavailable in channels."
        user_id = str(event.get("sender_id", ""))
        dm_channel_id = str(event.get("channel_id", ""))
        try:
            words = shlex.split(str(event.get("text", "")))
        except ValueError:
            return "That operator request is malformed."
        try:
            return self._dispatch(words, user_id, dm_channel_id)
        except (OperatorError, PrivilegeError, ReceiptError, VerifierError, ValueError):
            return "The operator request was denied. No privilege changed."

    def _dispatch(self, words: list[str], user_id: str, dm_channel_id: str) -> str:
        if words == ["operator", "help"]:
            return operator_help_text()
        if words == ["operator", "status"]:
            status = self._status(user_id, dm_channel_id)
            return json.dumps(status, sort_keys=True)
        if len(words) == 3 and words[:2] == ["operator", "elevate"]:
            challenge = self.store.start_elevation(user_id, dm_channel_id, words[2])
            return self._register(challenge)
        if words == ["operator", "enrol", "admin"]:
            return self._register(self.store.start_admin_enrollment(user_id, dm_channel_id))
        if words == ["operator", "deescalate"]:
            return self._register(self.store.start_deescalation(user_id, dm_channel_id))
        if words == ["operator", "complete"]:
            challenge = self.store.pending_challenge(user_id, dm_channel_id)
            envelope = self.verifier.receipt(str(challenge["nonce"]))
            assertion = verify_receipt(
                envelope,
                self.configuration.verifier_public_key,
                expected_verifier_id=self.configuration.policy.verifier_id,
                clock=self.clock,
            )
            result = self.store.complete_ceremony(assertion)
            return json.dumps(result, sort_keys=True)
        if words == ["operator", "health"]:
            self._require_scope(user_id, dm_channel_id, "health.read")
            return json.dumps(self.health(), sort_keys=True)
        if words == ["operator", "usage"]:
            self._require_scope(user_id, dm_channel_id, "usage.read")
            return json.dumps(self.usage(f"{OWNER_TEAM_ID}:user:{user_id}"), sort_keys=True)
        if words == ["operator", "context"]:
            status = self._require_scope(user_id, dm_channel_id, "context.read")
            return json.dumps(
                {
                    "role": status["role"],
                    "workspace": OWNER_TEAM_ID,
                    "surface": "briar-slack",
                    "capabilities": status["scopes"],
                    "consequential_actions": "separate_action_bound_hardware_approval_required",
                    "secrets": "unavailable",
                    "arbitrary_outbound": "unavailable",
                },
                sort_keys=True,
            )
        if words == ["operator", "grants"]:
            self._require_scope(user_id, dm_channel_id, "admin.manage")
            return json.dumps(self.store.active_grants(user_id, dm_channel_id), sort_keys=True)
        if len(words) == 5 and words[:2] == ["operator", "grant"]:
            self._require_scope(user_id, dm_channel_id, "admin.manage")
            subject = words[2]
            if USER_RE.fullmatch(subject) is None:
                raise OperatorError("admin subject is invalid")
            duration = int(words[3])
            if not 60 <= duration <= 31 * 24 * 3600:
                raise OperatorError("admin duration is invalid")
            scopes = tuple(sorted(set(words[4].split(","))))
            challenge = self.store.start_admin_grant(
                user_id,
                dm_channel_id,
                subject,
                scopes,
                int(self.clock()) + duration,
            )
            return self._register(challenge)
        if len(words) == 3 and words[:2] == ["operator", "revoke"]:
            self._require_scope(user_id, dm_channel_id, "admin.manage")
            if GRANT_RE.fullmatch(words[2]) is None:
                raise OperatorError("grant identity is invalid")
            return self._register(
                self.store.start_admin_revoke(user_id, dm_channel_id, words[2])
            )
        raise OperatorError("operator command is unavailable")

