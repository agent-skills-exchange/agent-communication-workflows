"""Single-use, hardware-signed outbound Slack posts for the principal."""

from __future__ import annotations

import fcntl
import base64
import hashlib
import json
import os
import re
import shlex
import stat
import subprocess
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator


# Exact enrolled root bindings remain mandatory private trusted source.
# No environment override or fallback signer is introduced by this migration.
from briar_slack_site import (
    POST_SIGNER_ID as SIGNER_ID,
    POST_SIGNER_KEY as SIGNER_KEY,
    POST_SIGNER_FINGERPRINT as SIGNER_FINGERPRINT,
    POST_AUTHORITY_REGISTRY as AUTHORITY_REGISTRY,
)
VERIFIER_ID = "briar-slack-post-v1"
TTL_SECONDS = 90
MAX_BYTES = 262_144
STATEMENT_FIELDS = {
    "version", "purpose", "scope", "principal", "signer_fingerprint",
    "verifier_id", "team_id", "bot_user_id", "channel_id", "thread_ts",
    "text", "nonce", "issued_at", "expires_at", "revocation_epoch",
}


class PostError(RuntimeError):
    """A non-secret outbound approval failure."""


def canonical(body: dict[str, Any]) -> bytes:
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _read_private(path: Path) -> bytes:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as handle:
            details = os.fstat(handle.fileno())
            if not stat.S_ISREG(details.st_mode) or details.st_uid != os.getuid() or details.st_mode & 0o077:
                raise PostError("approval files must be owned regular files with mode 0600")
            raw = handle.read(MAX_BYTES + 1)
        if not raw or len(raw) > MAX_BYTES:
            raise PostError("approval file size is invalid")
        return raw
    except OSError as error:
        raise PostError("approval file is unavailable") from error


def _registered_signer() -> tuple[str, str]:
    try:
        if SIGNER_KEY.is_symlink() or AUTHORITY_REGISTRY.is_symlink():
            raise PostError("registered authority paths must not be symlinks")
        registry = AUTHORITY_REGISTRY.read_bytes()
        key_fields = SIGNER_KEY.read_text(encoding="utf-8").split()
        if len(key_fields) < 2 or key_fields[0] != "sk-ssh-ed25519@openssh.com":
            raise PostError("registered signer is not the hardware-backed root key")
        fingerprint = subprocess.run(
            ["ssh-keygen", "-lf", str(SIGNER_KEY), "-E", "sha256"],
            capture_output=True, text=True, timeout=5, check=True,
        ).stdout.split()
        if len(fingerprint) < 2 or fingerprint[1] != SIGNER_FINGERPRINT:
            raise PostError("registered root signer fingerprint mismatch")
        registered = False
        for line in registry.decode("utf-8").splitlines():
            fields = shlex.split(line, comments=True)
            if fields and fields[0] == SIGNER_ID:
                registered = registered or any(
                    fields[index:index + 2] == key_fields[:2]
                    for index in range(1, len(fields) - 1)
                )
        if not registered:
            raise PostError("hardware-backed root key is no longer registered")
        return " ".join(key_fields[:2]), hashlib.sha256(registry).hexdigest()
    except (OSError, UnicodeError, ValueError, subprocess.SubprocessError) as error:
        raise PostError("registered hardware authority is unavailable") from error


def _signature_valid(raw: bytes, signature: bytes, key_material: str) -> None:
    with tempfile.TemporaryDirectory(prefix="briar-slack-verify-") as directory:
        allowed = Path(directory) / "allowed_signers"
        signed = Path(directory) / "approval.sig"
        allowed.write_text(f'{SIGNER_ID} namespaces="{VERIFIER_ID}" {key_material}\n', encoding="utf-8")
        signed.write_bytes(signature)
        allowed.chmod(0o600)
        signed.chmod(0o600)
        try:
            result = subprocess.run(
                ["ssh-keygen", "-Y", "verify", "-f", str(allowed), "-I", SIGNER_ID,
                 "-n", VERIFIER_ID, "-s", str(signed)],
                input=raw, capture_output=True, timeout=5,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise PostError("hardware signature verifier is unavailable") from error
        if result.returncode != 0:
            raise PostError("hardware approval signature is invalid")
        if key_material.startswith("sk-ssh-ed25519@openssh.com "):
            _require_hardware_touch(signature)


def _require_hardware_touch(signature: bytes) -> None:
    try:
        lines = signature.strip().splitlines()
        if lines[0] != b"-----BEGIN SSH SIGNATURE-----" or lines[-1] != b"-----END SSH SIGNATURE-----":
            raise ValueError("invalid armor")
        encoded = base64.b64decode(b"".join(lines[1:-1]), validate=True)
        if encoded[:10] != b"SSHSIG\x00\x00\x00\x01":
            raise ValueError("invalid header")

        def read_string(buffer: bytes, offset: int) -> tuple[bytes, int]:
            if offset + 4 > len(buffer):
                raise ValueError("truncated length")
            size = int.from_bytes(buffer[offset:offset + 4], "big")
            end = offset + 4 + size
            if end > len(buffer):
                raise ValueError("truncated field")
            return buffer[offset + 4:end], end

        offset = 10
        fields = []
        for _ in range(5):
            field, offset = read_string(encoded, offset)
            fields.append(field)
        if offset != len(encoded) or fields[1] != VERIFIER_ID.encode() or fields[2] != b"":
            raise ValueError("invalid signature envelope")
        algorithm, offset = read_string(fields[4], 0)
        _, offset = read_string(fields[4], offset)
        if algorithm != b"sk-ssh-ed25519@openssh.com" or len(fields[4]) - offset != 5 or not fields[4][offset] & 1:
            raise ValueError("hardware touch flag absent")
    except (ValueError, IndexError) as error:
        raise PostError("hardware signature does not prove authenticator user presence") from error


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    body: dict[str, Any] = {}
    for key, value in pairs:
        if key in body:
            raise PostError("approval contains duplicate fields")
        body[key] = value
    return body


@contextmanager
def _challenge_store(path: Path) -> Iterator[tuple[Any, dict[str, Any]]]:
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(descriptor, "r+", encoding="utf-8") as handle:
            details = os.fstat(handle.fileno())
            if not stat.S_ISREG(details.st_mode) or details.st_uid != os.getuid() or details.st_mode & 0o077:
                raise PostError("approval state must be an owned mode-0600 regular file")
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            raw = handle.read(MAX_BYTES + 1)
            body = json.loads(raw, object_pairs_hook=_reject_duplicate_keys) if raw else {"challenges": {}}
            if len(raw) > MAX_BYTES or not isinstance(body, dict) or set(body) != {"challenges"} or not isinstance(body["challenges"], dict):
                raise PostError("approval state is malformed")
            yield handle, body
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise PostError("approval state is unavailable or malformed") from error


def _save(handle: Any, body: dict[str, Any]) -> None:
    raw = canonical(body).decode("utf-8")
    if len(raw.encode("utf-8")) > MAX_BYTES:
        raise PostError("approval state is full")
    handle.seek(0)
    handle.truncate()
    handle.write(raw)
    handle.flush()
    os.fsync(handle.fileno())


def _validate_statement(statement: dict[str, Any], team_id: str, bot_user_id: str, now: int, epoch: str) -> None:
    if set(statement) != STATEMENT_FIELDS:
        raise PostError("approval statement fields are invalid")
    expected = {
        "version": 1, "purpose": "slack.post", "scope": "one exact Slack message",
        "principal": SIGNER_ID, "signer_fingerprint": SIGNER_FINGERPRINT,
        "verifier_id": VERIFIER_ID, "team_id": team_id, "bot_user_id": bot_user_id,
        "revocation_epoch": epoch,
    }
    if type(statement["version"]) is not int or any(statement.get(key) != value for key, value in expected.items()):
        raise PostError("approval authority, workspace, bot, scope or revocation epoch mismatch")
    if not isinstance(statement["channel_id"], str) or re.fullmatch(r"[CG][A-Z0-9]{8,}", statement["channel_id"]) is None:
        raise PostError("approval channel must be an exact Slack channel ID")
    if statement["thread_ts"] is not None and (not isinstance(statement["thread_ts"], str) or re.fullmatch(r"[0-9]+\.[0-9]{6}", statement["thread_ts"]) is None):
        raise PostError("approval thread is invalid")
    if not isinstance(statement["text"], str) or not statement["text"].strip() or len(statement["text"]) > 35_000:
        raise PostError("approval text is invalid")
    if not isinstance(statement["nonce"], str) or re.fullmatch(r"[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}", statement["nonce"]) is None:
        raise PostError("approval nonce is invalid")
    issued, expires = statement["issued_at"], statement["expires_at"]
    if type(issued) is not int or type(expires) is not int or not issued <= now < expires or not 0 < expires - issued <= TTL_SECONDS:
        raise PostError("approval is expired, premature or has an invalid lifetime")


def prepare_post(*, team_id: str, bot_user_id: str, channel_id: str, text: str,
                 thread_ts: str | None, proposal_path: Path, state_path: Path,
                 clock: Callable[[], float] = time.time) -> dict[str, Any]:
    _, epoch = _registered_signer()
    now = int(clock())
    statement = {
        "version": 1, "purpose": "slack.post", "scope": "one exact Slack message",
        "principal": SIGNER_ID, "signer_fingerprint": SIGNER_FINGERPRINT,
        "verifier_id": VERIFIER_ID, "team_id": team_id, "bot_user_id": bot_user_id,
        "channel_id": channel_id, "thread_ts": thread_ts, "text": text,
        "nonce": str(uuid.uuid4()), "issued_at": now, "expires_at": now + TTL_SECONDS,
        "revocation_epoch": epoch,
    }
    _validate_statement(statement, team_id, bot_user_id, now, epoch)
    digest = hashlib.sha256(canonical(statement)).hexdigest()
    envelope = {"statement": statement, "statement_sha256": digest}
    raw = canonical(envelope)
    if len(raw) > MAX_BYTES:
        raise PostError("approval proposal is too large")
    try:
        descriptor = os.open(proposal_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as error:
        raise PostError("could not create a new private approval proposal") from error
    with _challenge_store(state_path) as (handle, body):
        challenges = body["challenges"]
        for nonce, challenge in list(challenges.items()):
            if not isinstance(challenge, dict) or type(challenge.get("expires_at")) is not int:
                raise PostError("approval challenge state is malformed")
            if challenge["expires_at"] <= now:
                del challenges[nonce]
        if len(challenges) >= 1_000:
            raise PostError("approval challenge limit reached")
        challenges[statement["nonce"]] = {"statement_sha256": digest, "expires_at": statement["expires_at"], "consumed": False}
        _save(handle, body)
    return {"ok": True, "proposal_file": str(proposal_path), "statement_sha256": digest,
            "namespace": VERIFIER_ID, "expires_at": statement["expires_at"]}


def post_approved(*, team_id: str, bot_user_id: str, proposal_path: Path,
                  signature_path: Path, state_path: Path, send: Callable[..., Any],
                  clock: Callable[[], float] = time.time) -> dict[str, Any]:
    raw = _read_private(proposal_path)
    try:
        envelope = json.loads(raw, object_pairs_hook=_reject_duplicate_keys)
    except (json.JSONDecodeError, UnicodeError) as error:
        raise PostError("approval proposal is malformed") from error
    if not isinstance(envelope, dict) or set(envelope) != {"statement", "statement_sha256"} or not isinstance(envelope["statement"], dict):
        raise PostError("approval envelope is invalid")
    if raw != canonical(envelope):
        raise PostError("approval proposal is not canonical")
    statement = envelope["statement"]
    digest = hashlib.sha256(canonical(statement)).hexdigest()
    if envelope["statement_sha256"] != digest:
        raise PostError("approval statement hash mismatch")
    key, epoch = _registered_signer()
    _validate_statement(statement, team_id, bot_user_id, int(clock()), epoch)
    _signature_valid(raw, _read_private(signature_path), key)
    with _challenge_store(state_path) as (handle, body):
        _, current_epoch = _registered_signer()
        _validate_statement(statement, team_id, bot_user_id, int(clock()), current_epoch)
        challenge = body["challenges"].get(statement["nonce"])
        if challenge != {"statement_sha256": digest, "expires_at": statement["expires_at"], "consumed": False}:
            raise PostError("approval challenge is absent, mismatched or already consumed")
        challenge["consumed"] = True
        _save(handle, body)
    try:
        response = send(channel=statement["channel_id"], text=statement["text"],
                        thread_ts=statement["thread_ts"], client_msg_id=statement["nonce"],
                        unfurl_links=False, unfurl_media=False)
    except Exception as error:
        raise PostError("Slack post failed; approval consumed, check Slack before preparing another") from error
    if response.get("ok") is not True or response.get("channel") != statement["channel_id"] or not isinstance(response.get("ts"), str):
        raise PostError("Slack post receipt is invalid; approval consumed, check Slack before retrying")
    return {"ok": True, "channel_id": response["channel"], "ts": response["ts"], "statement_sha256": digest}


def inspect_proposal(proposal_path: Path, state_path: Path) -> dict[str, Any]:
    """Read-only exact-proposal check for the canonical GUI; never consumes."""
    import html
    raw = _read_private(proposal_path)
    envelope = json.loads(raw, object_pairs_hook=_reject_duplicate_keys)
    if not isinstance(envelope, dict) or set(envelope) != {"statement", "statement_sha256"} or not isinstance(envelope["statement"], dict):
        raise PostError("approval envelope is invalid")
    statement = envelope["statement"]
    digest = hashlib.sha256(canonical(statement)).hexdigest()
    if raw != canonical(envelope) or envelope["statement_sha256"] != digest:
        raise PostError("approval canonical bytes or statement hash mismatch")
    _, epoch = _registered_signer()
    _validate_statement(statement, statement["team_id"], statement["bot_user_id"], int(time.time()), epoch)
    # Signing must not create/prune/consume the durable challenge store.
    state = json.loads(_read_private(state_path), object_pairs_hook=_reject_duplicate_keys)
    expected = {"statement_sha256": digest, "expires_at": statement["expires_at"], "consumed": False}
    if set(state) != {"challenges"} or not isinstance(state["challenges"], dict) or state["challenges"].get(statement["nonce"]) != expected:
        raise PostError("approval challenge is absent, mismatched or already consumed")
    from datetime import datetime, timezone
    return {
        "action": "Sign Slack post", "approved": digest, "namespace": VERIFIER_ID,
        "scope": html.escape("Workspace: " + statement["team_id"] + "\nBot: " + statement["bot_user_id"] + "\nChannel: " + statement["channel_id"] + "\nThread: " + str(statement["thread_ts"]) + "\nNonce: " + statement["nonce"] + "\n\nExact message:\n" + statement["text"]),
        "issued": datetime.fromtimestamp(statement["issued_at"], timezone.utc).isoformat(),
        "expires": datetime.fromtimestamp(statement["expires_at"], timezone.utc).isoformat(),
        "risks": "• Sends exactly this message to the listed channel and notifies its mentions.\n• Approval is single-use and expires in 90 seconds; ambiguous egress must not be retried.",
        "excluded": "• No other messages, credential export, OAuth expansion, service or firewall changes.",
    }


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--gui-check", type=Path, required=True)
    parser.add_argument("--state-file", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(inspect_proposal(args.gui_check, args.state_file), ensure_ascii=False))
    except (PostError, OSError, ValueError, KeyError, TypeError):
        parser.exit(2, "Slack proposal rejected before signing\n")

