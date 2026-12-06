#!/usr/bin/env python3
"""Verify signed, action-bound WebAuthn receipts from Briar's off-host verifier."""

from __future__ import annotations

import base64
import json
import re
import time
from typing import Any, Callable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from briar_slack_privilege import VerifiedAssertion


class ReceiptError(RuntimeError):
    """A fixed, non-secret receipt verification failure."""


_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
_EXPECTED_FIELDS = {
    "v",
    "kind",
    "challenge",
    "statement_sha256",
    "team_id",
    "subject_user_id",
    "dm_channel_id",
    "purpose",
    "requested_role",
    "scopes",
    "verifier_id",
    "revocation_epoch",
    "credential_id_sha256",
    "user_verified",
    "issued_at",
    "expires_at",
    "receipt_nonce",
}


def _b64url_decode(value: str, label: str) -> bytes:
    if not isinstance(value, str) or not value or "=" in value:
        raise ReceiptError(f"{label} is malformed")
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (ValueError, TypeError) as exc:
        raise ReceiptError(f"{label} is malformed") from exc


def canonical_payload(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def verify_receipt(
    envelope: dict[str, Any],
    pinned_public_key: bytes,
    *,
    expected_verifier_id: str,
    clock: Callable[[], float] = time.time,
) -> VerifiedAssertion:
    """Return a privilege assertion only for a current, exactly signed receipt."""

    if not isinstance(envelope, dict) or set(envelope) != {"payload", "signature"}:
        raise ReceiptError("receipt envelope is malformed")
    payload = envelope.get("payload")
    if not isinstance(payload, dict) or set(payload) != _EXPECTED_FIELDS:
        raise ReceiptError("receipt payload fields are invalid")
    signature = _b64url_decode(envelope.get("signature"), "receipt signature")
    try:
        Ed25519PublicKey.from_public_bytes(pinned_public_key).verify(
            signature, canonical_payload(payload)
        )
    except (ValueError, InvalidSignature) as exc:
        raise ReceiptError("receipt signature is invalid") from exc

    now = int(clock())
    if payload.get("v") != 1 or payload.get("kind") != "briar_slack_privilege_assertion":
        raise ReceiptError("receipt type is invalid")
    issued_at = payload.get("issued_at")
    expires_at = payload.get("expires_at")
    if (
        isinstance(issued_at, bool)
        or not isinstance(issued_at, int)
        or isinstance(expires_at, bool)
        or not isinstance(expires_at, int)
        or issued_at > now + 5
        or expires_at <= now
        or expires_at - issued_at > 30
    ):
        raise ReceiptError("receipt time window is invalid")
    if payload.get("verifier_id") != expected_verifier_id:
        raise ReceiptError("receipt verifier is invalid")
    if payload.get("user_verified") is not True:
        raise ReceiptError("receipt lacks WebAuthn user verification")
    if payload.get("purpose") not in {
        "elevate",
        "deescalate",
        "grant_admin",
        "revoke_admin",
        "enroll_admin",
    }:
        raise ReceiptError("receipt purpose is invalid")
    if payload.get("requested_role") not in {"owner", "admin"}:
        raise ReceiptError("receipt role is invalid")
    scopes = payload.get("scopes")
    if (
        not isinstance(scopes, list)
        or not scopes
        or scopes != sorted(set(scopes))
        or any(not isinstance(scope, str) or not scope for scope in scopes)
    ):
        raise ReceiptError("receipt scopes are invalid")
    if not isinstance(payload.get("revocation_epoch"), int) or payload["revocation_epoch"] < 0:
        raise ReceiptError("receipt revocation epoch is invalid")
    if not _HEX64.fullmatch(str(payload.get("statement_sha256", ""))):
        raise ReceiptError("receipt statement hash is invalid")
    if not _HEX64.fullmatch(str(payload.get("credential_id_sha256", ""))):
        raise ReceiptError("receipt credential reference is invalid")
    if not _TOKEN.fullmatch(str(payload.get("challenge", ""))):
        raise ReceiptError("receipt challenge is invalid")
    if not _TOKEN.fullmatch(str(payload.get("receipt_nonce", ""))):
        raise ReceiptError("receipt nonce is invalid")
    for field, prefix in (
        ("team_id", "T"),
        ("subject_user_id", "U"),
        ("dm_channel_id", "D"),
    ):
        value = payload.get(field)
        if not isinstance(value, str) or not value.startswith(prefix):
            raise ReceiptError(f"receipt {field} is invalid")

    return VerifiedAssertion(
        challenge=payload["challenge"],
        statement_sha256=payload["statement_sha256"],
        team_id=payload["team_id"],
        subject_user_id=payload["subject_user_id"],
        dm_channel_id=payload["dm_channel_id"],
        purpose=payload["purpose"],
        requested_role=payload["requested_role"],
        scopes=tuple(payload["scopes"]),
        verifier_id=payload["verifier_id"],
        revocation_epoch=payload["revocation_epoch"],
        credential_id_sha256=payload["credential_id_sha256"],
        verified_at=issued_at,
        user_verified=True,
    )

