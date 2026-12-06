#!/usr/bin/env python3
"""Minimal fail-closed Telegram Bot API transport for Briar."""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import hashlib
import json
import os
import pwd
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from telegram import Bot, LinkPreviewOptions
from telegram.error import TelegramError

TRUSTED_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
IDENTITY_PATH = TRUSTED_HOME / ".config/cursorpa/telegram-identity.json"
ALLOWED_GROUPS_PATH = TRUSTED_HOME / ".config/cursorpa/telegram-allowed-groups.json"
DEFAULT_SECRET_KEY = "BRIAR_TELEGRAM_BOT_TOKEN"
RESOLVER = TRUSTED_HOME / ".cursor-secrets/bin/resolve-secret.sh"
SSH_KEYGEN = Path("/usr/bin/ssh-keygen")
ALLOWED_GROUP_TYPES = {"group", "supergroup", "channel"}
SEND_CAP_NAMESPACE = "briar-send-cap"
TELEGRAM_SEND_CAP_VERSION = 2
SEND_CAP_KEYS_PATH = TRUSTED_HOME / ".config/cursorpa/send-cap-keys.json"
SEND_CAP_SIGNERS_PATH = TRUSTED_HOME / ".config/cursorpa/send-cap-allowed_signers"
SEND_CAP_NONCES_PATH = TRUSTED_HOME / ".local/share/briar/send-cap-nonces.json"
SEND_CAP_MAX_LIFETIME = timedelta(seconds=90)
SEND_CAP_CLOCK_SKEW = timedelta(seconds=5)


class BriarTelegramError(RuntimeError):
    """Safe error whose text never contains the bot token."""


class BlockedError(BriarTelegramError):
    """Outbound recipient policy denied the send."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _require_private_regular_file(path: Path, label: str) -> os.stat_result:
    descriptor, metadata = _open_private_regular_file(path, label)
    os.close(descriptor)
    return metadata


def _open_private_regular_file(
    path: Path, label: str
) -> tuple[int, os.stat_result]:
    descriptor = -1
    try:
        descriptor = os.open(
            path,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
        )
        metadata = os.fstat(descriptor)
    except OSError as exc:
        raise BlockedError(f"{label} is unavailable") from exc
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid():
        os.close(descriptor)
        raise BlockedError(f"{label} must be an owned regular file")
    if metadata.st_mode & 0o077:
        os.close(descriptor)
        raise BlockedError(f"{label} must be mode 0600")
    return descriptor, metadata


def _read_private_text(path: Path, label: str) -> str:
    descriptor, _ = _open_private_regular_file(path, label)
    try:
        with os.fdopen(descriptor, "r", encoding="utf-8") as source:
            return source.read()
    except (OSError, UnicodeError) as exc:
        raise BlockedError(f"{label} is unreadable") from exc


MAX_DOCUMENT_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True)
class DocumentSnapshot:
    filename: str
    data: bytes

    def binding(self) -> dict[str, Any]:
        return {"filename": self.filename, "size": len(self.data),
                "sha256": hashlib.sha256(self.data).hexdigest()}


def read_document(path: Path) -> DocumentSnapshot:
    """Pin private local bytes before approval; never reopen a file for upload."""
    filename = path.name
    if (not filename or len(filename.encode("utf-8")) > 255
            or any(ord(c) < 32 or ord(c) == 127 or c in "/\\" for c in filename)):
        raise BlockedError("invalid document filename")
    # NONBLOCK prevents a named pipe from hanging before regular-file validation.
    descriptor = -1
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
        metadata = os.fstat(descriptor)
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid()
                or metadata.st_mode & 0o077):
            raise BlockedError("document must be an owned mode-0600 regular file")
        if not 0 < metadata.st_size <= MAX_DOCUMENT_BYTES:
            raise BlockedError("document must contain 1 byte to 20 MiB")
        with os.fdopen(descriptor, "rb") as source:
            descriptor = -1
            data = source.read(MAX_DOCUMENT_BYTES + 1)
        if not 0 < len(data) <= MAX_DOCUMENT_BYTES:
            raise BlockedError("document must contain 1 byte to 20 MiB")
        return DocumentSnapshot(filename, data)
    except OSError as exc:
        raise BlockedError("document is unavailable") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def telegram_document_request(destination: Destination, caption: str,
                              document: DocumentSnapshot) -> dict[str, Any]:
    request = telegram_send_request(destination, caption)
    request.update(op="send_document", document=document.binding())
    return request


def _expand_trusted_home(value: str) -> Path:
    if value == "~":
        return TRUSTED_HOME
    if value.startswith("~/"):
        return TRUSTED_HOME / value[2:]
    return Path(value)


@dataclass(frozen=True)
class Destination:
    alias: str
    chat_id: int
    chat_type: str
    post_allowed: bool
    receive_allowed: bool
    allowed_user_ids: frozenset[int]
    default_topic_name: str | None
    default_message_thread_id: int | None
    topic_allowed_user_ids: dict[int, frozenset[int]] = field(default_factory=dict)


@dataclass(frozen=True)
class Allowlist:
    alex_user_id: int
    destinations: dict[str, Destination]
    destinations_by_id: dict[int, Destination]


def _require_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BriarTelegramError(f"{field} must be an integer")
    return value


def _load_json(
    path: Path,
    label: str,
    missing_default: dict[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        if missing_default is not None:
            return missing_default
        raise BriarTelegramError(f"{label} not found: {path}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise BriarTelegramError(f"invalid {label}: {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise BriarTelegramError(f"{label} must be a JSON object")
    return raw


def _load_topic_allowed_senders(
    value: Any,
    field_name: str,
) -> dict[int, frozenset[int]]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise BriarTelegramError(f"{field_name} must be an object")
    ids_by_topic: dict[int, frozenset[int]] = {}
    for raw_thread_id, senders in value.items():
        try:
            thread_id = int(raw_thread_id)
        except (TypeError, ValueError) as exc:
            raise BriarTelegramError(
                f"{field_name} keys must be positive message thread IDs"
            ) from exc
        if thread_id <= 0 or str(thread_id) != str(raw_thread_id):
            raise BriarTelegramError(
                f"{field_name} keys must be positive message thread IDs"
            )
        if not isinstance(senders, dict):
            raise BriarTelegramError(f"{field_name}.{raw_thread_id} must be an object")
        raw_ids = senders.get("user_ids", [])
        if "usernames" in senders:
            raise BriarTelegramError(
                f"{field_name}.{raw_thread_id} must use stable numeric user_ids"
            )
        if not isinstance(raw_ids, list):
            raise BriarTelegramError(
                f"{field_name}.{raw_thread_id}.user_ids must be a list"
            )
        user_ids = frozenset(
            _require_int(user_id, f"{field_name}.{raw_thread_id}.user_ids")
            for user_id in raw_ids
        )
        if any(user_id <= 0 for user_id in user_ids):
            raise BriarTelegramError(
                f"{field_name}.{raw_thread_id}.user_ids must contain positive IDs"
            )
        ids_by_topic[thread_id] = user_ids
    return ids_by_topic


def load_allowlist(identity_path: Path, groups_path: Path) -> Allowlist:
    identity = _load_json(identity_path, "Telegram identity")
    groups = _load_json(
        groups_path,
        "Telegram group allowlist",
        missing_default={"version": 1, "groups": []},
    )
    if identity.get("version") != 1 or groups.get("version") != 1:
        raise BriarTelegramError("Telegram identity and group allowlist versions must be 1")

    alex_user_id = _require_int(identity.get("alex_user_id"), "alex_user_id")
    alex_chat_id = _require_int(identity.get("alex_chat_id"), "alex_chat_id")
    if alex_user_id <= 0 or alex_chat_id != alex_user_id:
        raise BriarTelegramError("Alex's positive chat ID must exactly equal alex_user_id")

    alex = Destination(
        alias="alex",
        chat_id=alex_chat_id,
        chat_type="private",
        post_allowed=True,
        receive_allowed=True,
        allowed_user_ids=frozenset({alex_user_id}),
        default_topic_name=None,
        default_message_thread_id=None,
    )
    by_alias: dict[str, Destination] = {"alex": alex}
    by_id: dict[int, Destination] = {alex_chat_id: alex}

    items = groups.get("groups")
    if not isinstance(items, list):
        raise BriarTelegramError("Telegram group allowlist 'groups' must be a list")
    for index, item in enumerate(items):
        field = f"groups[{index}]"
        if not isinstance(item, dict):
            raise BriarTelegramError(f"{field} must be an object")
        alias = item.get("alias")
        if not isinstance(alias, str) or not alias.strip() or alias != alias.lower():
            raise BriarTelegramError(f"{field}.alias must be a non-empty lowercase string")
        chat_id = _require_int(item.get("chat_id"), f"{field}.chat_id")
        chat_type = item.get("type")
        if chat_type not in ALLOWED_GROUP_TYPES:
            raise BriarTelegramError(f"{field}.type must be one of {sorted(ALLOWED_GROUP_TYPES)}")
        if chat_id >= 0:
            raise BriarTelegramError(f"{field}.chat_id must be negative; private DMs are forbidden")
        allowed_raw = item.get("allowed_user_ids", [])
        if not isinstance(allowed_raw, list):
            raise BriarTelegramError(f"{field}.allowed_user_ids must be a list")
        allowed_user_ids = frozenset(
            _require_int(user_id, f"{field}.allowed_user_ids") for user_id in allowed_raw
        )
        topic_allowed_user_ids = _load_topic_allowed_senders(
            item.get("topic_allowed_senders"),
            f"{field}.topic_allowed_senders",
        )
        default_topic_name = item.get("default_topic_name")
        default_message_thread_id = item.get("default_message_thread_id")
        if (default_topic_name is None) != (default_message_thread_id is None):
            raise BriarTelegramError(
                f"{field}.default_topic_name and default_message_thread_id must be set together"
            )
        if default_topic_name is not None:
            if not isinstance(default_topic_name, str) or not default_topic_name.strip():
                raise BriarTelegramError(f"{field}.default_topic_name must be a non-empty string")
            default_message_thread_id = _require_int(
                default_message_thread_id,
                f"{field}.default_message_thread_id",
            )
            if default_message_thread_id <= 0:
                raise BriarTelegramError(
                    f"{field}.default_message_thread_id must be a positive integer"
                )
        destination = Destination(
            alias=alias,
            chat_id=chat_id,
            chat_type=chat_type,
            post_allowed=item.get("post_allowed") is True,
            receive_allowed=item.get("receive_allowed") is True,
            allowed_user_ids=allowed_user_ids,
            default_topic_name=default_topic_name,
            default_message_thread_id=default_message_thread_id,
            topic_allowed_user_ids=topic_allowed_user_ids,
        )
        if alias in by_alias or chat_id in by_id:
            raise BriarTelegramError(f"duplicate alias or chat_id at {field}")
        by_alias[alias] = destination
        by_id[chat_id] = destination

    return Allowlist(
        alex_user_id=alex_user_id,
        destinations=by_alias,
        destinations_by_id=by_id,
    )


def resolve_send_destination(alias: str, allowlist: Allowlist) -> Destination:
    destination = allowlist.destinations.get(alias)
    if destination is None:
        raise BlockedError(
            f"destination '{alias}' is neither Alex nor an explicitly allowlisted group"
        )
    if not destination.post_allowed:
        raise BlockedError(f"group posting is not allowed for destination: {alias}")
    return destination


def require_send_capability(
    destination: Destination,
    capability_path: Path | None,
) -> None:
    if destination.chat_type != "private" and capability_path is None:
        raise BlockedError("a hardware-bound send capability is required for groups")


def require_group_message_file(
    destination: Destination,
    message_path: Path | None,
) -> None:
    if destination.chat_type != "private" and message_path is None:
        raise BlockedError("group sends require --text-file; --text is private-DM only")


def resolve_token(secret_key: str) -> str:
    if not RESOLVER.is_file():
        raise BriarTelegramError(f"secret resolver not found: {RESOLVER}")
    try:
        result = subprocess.run(
            [str(RESOLVER), "get", secret_key],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        raise BriarTelegramError(f"could not resolve Bitwarden secret {secret_key}") from exc
    token = result.stdout.strip()
    if not token or any(char.isspace() for char in token):
        raise BriarTelegramError(f"Bitwarden secret {secret_key} is empty or malformed")
    return token


def telegram_send_request(
    destination: Destination,
    message: str,
) -> dict[str, Any]:
    return {
        "chat_id": destination.chat_id,
        "message": message,
        "message_thread_id": destination.default_message_thread_id,
        "op": "send",
        "recipient": destination.alias,
        "transport": "telegram",
    }


def _canonical_json(value: dict[str, Any]) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def telegram_request_hash(destination: Destination, message: str) -> str:
    return hashlib.sha256(
        _canonical_json(telegram_send_request(destination, message))
    ).hexdigest()


def _parse_cap_time(value: Any, field: str) -> datetime:
    if not isinstance(value, str):
        raise BlockedError(f"send capability {field} is missing")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise BlockedError(f"send capability {field} is malformed") from exc
    return parsed.replace(tzinfo=timezone.utc)


def _read_send_capability(path: Path) -> tuple[dict[str, Any], str]:
    try:
        body = json.loads(_read_private_text(path, "send capability file"))
    except BlockedError:
        raise
    except (OSError, json.JSONDecodeError) as exc:
        raise BlockedError("send capability file is unreadable or malformed") from exc
    if not isinstance(body, dict) or body.get("namespace") != SEND_CAP_NAMESPACE:
        raise BlockedError("send capability namespace mismatch")
    capability = body.get("capability")
    signature = body.get("signature")
    if not isinstance(capability, dict) or not isinstance(signature, str) or not signature.strip():
        raise BlockedError("send capability file is incomplete")
    return capability, signature


def _load_send_cap_keys(
    path: Path,
) -> tuple[dict[str, str], Path, Path]:
    try:
        body = json.loads(_read_private_text(path, "send capability key map"))
    except (BlockedError, json.JSONDecodeError) as exc:
        raise BlockedError("send capability key map is unavailable") from exc
    if not isinstance(body, dict):
        raise BlockedError("send capability key map is malformed")
    rows = body.get("keys")
    if body.get("namespace") != SEND_CAP_NAMESPACE or not isinstance(rows, list):
        raise BlockedError("send capability key map is malformed")
    enrolled: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise BlockedError("send capability key map is malformed")
        serial = row.get("serial")
        key_id = row.get("key_id")
        if not isinstance(serial, str) or not serial or not isinstance(key_id, str) or not key_id:
            raise BlockedError("send capability key map is malformed")
        if serial in enrolled:
            raise BlockedError("send capability key map has duplicate serials")
        enrolled[serial] = key_id
    signers = body.get("allowed_signers_path")
    nonces = body.get("nonce_store_path")
    return (
        enrolled,
        (
            _expand_trusted_home(signers)
            if isinstance(signers, str) and signers
            else SEND_CAP_SIGNERS_PATH
        ),
        _expand_trusted_home(nonces)
        if isinstance(nonces, str) and nonces
        else SEND_CAP_NONCES_PATH,
    )


def _verify_ssh_signature(
    message: bytes,
    signature: str,
    principal: str,
    signers_path: Path,
) -> None:
    signers_descriptor = -1
    try:
        signers_descriptor, metadata = _open_private_regular_file(
            signers_path, "send capability allowed signers"
        )
        if metadata.st_size == 0:
            raise BlockedError("send capability allowed signers are unavailable")
        with tempfile.TemporaryDirectory(prefix="briar-telegram-cap-") as directory:
            signature_path = Path(directory) / "payload.sig"
            signature_path.write_text(signature, encoding="utf-8")
            result = subprocess.run(
                [
                    str(SSH_KEYGEN),
                    "-Y",
                    "verify",
                    "-f",
                    f"/proc/self/fd/{signers_descriptor}",
                    "-I",
                    principal,
                    "-n",
                    SEND_CAP_NAMESPACE,
                    "-s",
                    str(signature_path),
                ],
                input=message,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                pass_fds=(signers_descriptor,),
                timeout=10,
            )
    except BlockedError:
        raise
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BlockedError("send capability signature verification failed") from exc
    finally:
        if signers_descriptor >= 0:
            os.close(signers_descriptor)
    if result.returncode != 0:
        raise BlockedError("send capability signature verification failed")


def _consume_nonce(path: Path, nonce: str, now: datetime) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.parent.chmod(0o700)
        descriptor = os.open(
            path,
            os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        with os.fdopen(descriptor, "r+", encoding="utf-8") as store:
            metadata = os.fstat(store.fileno())
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid():
                raise BlockedError("send capability nonce store must be an owned regular file")
            if metadata.st_mode & 0o077:
                raise BlockedError("send capability nonce store must be mode 0600")
            fcntl.flock(store.fileno(), fcntl.LOCK_EX)
            raw = store.read().strip()
            body = json.loads(raw) if raw else {"consumed": {}}
            consumed = body.get("consumed") if isinstance(body, dict) else None
            if not isinstance(consumed, dict):
                raise BlockedError("send capability nonce store is malformed")
            if nonce in consumed:
                raise BlockedError("send capability nonce has already been used")
            consumed[nonce] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
            store.seek(0)
            store.truncate()
            json.dump({"consumed": consumed}, store, indent=2, sort_keys=True)
            store.write("\n")
            store.flush()
            os.fsync(store.fileno())
        directory_descriptor = os.open(
            path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        )
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
    except BlockedError:
        raise
    except (OSError, json.JSONDecodeError) as exc:
        raise BlockedError("send capability nonce store is unavailable") from exc


def verify_send_capability(
    capability_path: Path,
    destination: Destination,
    message: str,
    *,
    now: datetime | None = None,
    keys_path: Path = SEND_CAP_KEYS_PATH,
    verify_signature: Callable[[bytes, str, str, Path], None] = _verify_ssh_signature,
    clock: Callable[[], datetime] = _utc_now,
    consume: bool = True,
) -> datetime:
    current = now or clock()
    capability, signature = _read_send_capability(capability_path)
    if capability.get("v") != TELEGRAM_SEND_CAP_VERSION:
        raise BlockedError("send capability version mismatch")
    expected = telegram_send_request(destination, message)
    for field in ("transport", "op", "recipient", "chat_id", "message_thread_id"):
        if capability.get(field) != expected[field]:
            raise BlockedError(f"send capability {field} mismatch")
    if capability.get("request_hash") != telegram_request_hash(destination, message):
        raise BlockedError("send capability request mismatch")

    issued = _parse_cap_time(capability.get("iat"), "iat")
    expires = _parse_cap_time(capability.get("exp"), "exp")
    if issued > current + SEND_CAP_CLOCK_SKEW:
        raise BlockedError("send capability is not yet valid")
    if expires <= current:
        raise BlockedError("send capability has expired")
    if expires <= issued or expires - issued > SEND_CAP_MAX_LIFETIME:
        raise BlockedError("send capability lifetime is invalid")

    nonce = capability.get("nonce")
    serial = capability.get("yk_serial")
    key_id = capability.get("key_id")
    if not all(isinstance(value, str) and value for value in (nonce, serial, key_id)):
        raise BlockedError("send capability identity is incomplete")
    enrolled, signers_path, nonce_path = _load_send_cap_keys(keys_path)
    if enrolled.get(serial) != key_id:
        raise BlockedError("send capability signing key is not enrolled")
    verify_signature(_canonical_json(capability), signature, key_id, signers_path)
    if expires <= (now or clock()):
        raise BlockedError("send capability expired during signature verification")
    if consume:
        _consume_nonce(nonce_path, nonce, current)
    return expires


def classify_update(update: dict[str, Any], allowlist: Allowlist) -> dict[str, Any]:
    message = (
        update.get("message")
        or update.get("channel_post")
        or update.get("edited_message")
        or update.get("edited_channel_post")
    )
    if not isinstance(message, dict):
        return {"event": "ignored", "reason": "unsupported_update", "update_id": update.get("update_id")}

    chat = message.get("chat")
    sender = message.get("from")
    chat_id = chat.get("id") if isinstance(chat, dict) else None
    sender_id = sender.get("id") if isinstance(sender, dict) else None
    message_thread_id = message.get("message_thread_id")
    destination = allowlist.destinations_by_id.get(chat_id)
    base = {
        "update_id": update.get("update_id"),
        "chat_id": chat_id,
        "chat_type": chat.get("type") if isinstance(chat, dict) else None,
        "sender_id": sender_id,
    }
    if destination is None:
        return {**base, "event": "ignored", "reason": "chat_not_allowlisted"}
    if not destination.receive_allowed:
        return {**base, "event": "ignored", "reason": "receive_not_allowed", "alias": destination.alias}
    topic_sender_allowed = isinstance(message_thread_id, int) and (
        sender_id in destination.topic_allowed_user_ids.get(message_thread_id, frozenset())
    )
    if sender_id not in destination.allowed_user_ids and not topic_sender_allowed:
        return {**base, "event": "ignored", "reason": "sender_not_allowlisted", "alias": destination.alias}

    content: dict[str, Any] = {
        **base,
        "event": "message",
        "alias": destination.alias,
        "message_id": message.get("message_id"),
        "date": message.get("date"),
    }
    if isinstance(message_thread_id, int):
        content["message_thread_id"] = message_thread_id
        if message_thread_id == destination.default_message_thread_id:
            content["topic_name"] = destination.default_topic_name
            content["route_alias"] = (
                f"{destination.alias}:{destination.default_topic_name.lower()}"
                if destination.default_topic_name
                else destination.alias
            )
    forum_topic_created = message.get("forum_topic_created")
    if isinstance(forum_topic_created, dict) and isinstance(
        forum_topic_created.get("name"), str
    ):
        content["forum_topic_created"] = forum_topic_created["name"]
    if isinstance(message.get("text"), str):
        content["text"] = message["text"]
    elif isinstance(message.get("caption"), str):
        content["caption"] = message["caption"]
        content["media"] = True
    else:
        content["media"] = True
    return content


async def poll(bot: Bot, allowlist: Allowlist, once: bool) -> None:
    offset: int | None = None
    while True:
        updates = await bot.get_updates(
            offset=offset,
            timeout=30,
            allowed_updates=[
                "message",
                "edited_message",
                "channel_post",
                "edited_channel_post",
            ],
        )
        for update in updates:
            offset = update.update_id + 1
            print(
                json.dumps(classify_update(update.to_dict(), allowlist), ensure_ascii=False),
                flush=True,
            )
        if once:
            return
        if not updates:
            await asyncio.sleep(0.2)


def write_alex_identity(candidates: set[tuple[int, int]], path: Path) -> str:
    """Create Alex's local identity from one unambiguous private self-chat."""
    valid = {
        (chat_id, sender_id)
        for chat_id, sender_id in candidates
        if chat_id > 0 and chat_id == sender_id
    }
    if len(valid) != 1:
        raise BriarTelegramError(
            "identity write needs exactly one positive private self-chat; "
            f"found {len(valid)}"
        )
    chat_id, sender_id = valid.pop()
    identity = {
        "version": 1,
        "alex_user_id": sender_id,
        "alex_chat_id": chat_id,
    }
    if path.exists():
        existing = _load_json(path, "Telegram identity")
        if existing != identity:
            raise BriarTelegramError(
                f"refusing to overwrite different Telegram identity: {path}"
            )
        return "unchanged"

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as output:
        json.dump(identity, output, indent=2)
        output.write("\n")
    return "created"


async def discover(bot: Bot, write_identity: bool = False) -> None:
    """Print IDs and chat types only; never print message bodies."""
    updates = await bot.get_updates(
        timeout=5,
        allowed_updates=["message", "channel_post"],
    )
    private_candidates: set[tuple[int, int]] = set()
    for update in updates:
        message = update.effective_message
        if message is None:
            continue
        chat = update.effective_chat
        sender = update.effective_user
        if chat and sender and chat.type == "private":
            private_candidates.add((chat.id, sender.id))
        row: dict[str, Any] = {
            "update_id": update.update_id,
            "chat_id": chat.id if chat else None,
            "chat_type": chat.type if chat else None,
            "chat_title": getattr(chat, "title", None) if chat else None,
            "sender_user_id": sender.id if sender else None,
            "message_id": message.message_id,
        }
        thread_id = getattr(message, "message_thread_id", None)
        if isinstance(thread_id, int) and not isinstance(thread_id, bool):
            row["message_thread_id"] = thread_id
        if getattr(message, "is_topic_message", None) is True:
            row["is_topic_message"] = True
        topic_created = getattr(message, "forum_topic_created", None)
        if topic_created is not None:
            row["forum_topic_created"] = {"name": getattr(topic_created, "name", None)}
        print(json.dumps(row))
    if write_identity:
        action = write_alex_identity(private_candidates, IDENTITY_PATH)
        print(json.dumps({"ok": True, "identity": str(IDENTITY_PATH), "action": action}))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("get-me", help="verify the bot token and print non-secret identity")
    discover_parser = subparsers.add_parser(
        "discover", help="print pending chat/user IDs without message bodies"
    )
    discover_parser.add_argument(
        "--write-alex-identity",
        action="store_true",
        help="create the fixed local identity from one unambiguous private self-chat",
    )
    send_parser = subparsers.add_parser("send", help="send to an exact allowlisted alias")
    send_parser.add_argument("--to", required=True, help="allowlist alias, for example alex")
    message_group = send_parser.add_mutually_exclusive_group(required=True)
    message_group.add_argument(
        "--text",
        help="exact message for Alex's private DM only; groups require --text-file",
    )
    message_group.add_argument(
        "--text-file",
        type=Path,
        help="owned mode-0600 UTF-8 file containing the exact final message",
    )
    send_parser.add_argument(
        "--send-capability-file",
        type=Path,
        help="mode-0600 YubiKey-signed capability sidecar (required for groups)",
    )
    poll_parser = subparsers.add_parser("poll", help="long-poll and emit allowlisted JSON lines")
    poll_parser.add_argument("--once", action="store_true")
    return parser.parse_args()


async def run(
    args: argparse.Namespace,
    token: str,
    allowlist: Allowlist | None,
    destination: Destination | None,
    send_capability_expires_at: datetime | None = None,
) -> None:
    async with Bot(token) as bot:
        if args.command == "get-me":
            me = await bot.get_me()
            safe = me.to_dict()
            safe = {key: safe[key] for key in ("id", "is_bot", "first_name", "username") if key in safe}
            print(json.dumps(safe, ensure_ascii=False))
        elif args.command == "discover":
            await discover(bot, args.write_alex_identity)
        elif args.command == "send":
            assert destination is not None
            if (
                send_capability_expires_at is not None
                and send_capability_expires_at <= _utc_now()
            ):
                raise BlockedError("send capability expired before Telegram transport")
            result = await bot.send_message(
                chat_id=destination.chat_id,
                text=args.text,
                message_thread_id=destination.default_message_thread_id,
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
            print(
                json.dumps(
                    {
                        "ok": True,
                        "alias": destination.alias,
                        "chat_id": destination.chat_id,
                        "message_id": result.message_id,
                        "message_thread_id": result.message_thread_id,
                        "topic_name": destination.default_topic_name,
                    }
                )
            )
        elif args.command == "poll":
            assert allowlist is not None
            await poll(bot, allowlist, args.once)


def main() -> int:
    args = parse_args()
    token = ""
    try:
        allowlist = None
        destination = None
        send_capability_expires_at = None
        if args.command in {"send", "poll"}:
            allowlist = load_allowlist(IDENTITY_PATH, ALLOWED_GROUPS_PATH)
        if args.command == "send":
            assert allowlist is not None
            if args.text_file is not None:
                args.text = _read_private_text(
                    args.text_file, "Telegram message file"
                )
            assert isinstance(args.text, str)
            destination = resolve_send_destination(args.to, allowlist)
            require_group_message_file(destination, args.text_file)
            require_send_capability(destination, args.send_capability_file)
            if args.send_capability_file is not None:
                send_capability_expires_at = verify_send_capability(
                    args.send_capability_file,
                    destination,
                    args.text,
                )
        token = resolve_token(DEFAULT_SECRET_KEY)
        asyncio.run(
            run(
                args,
                token,
                allowlist,
                destination,
                send_capability_expires_at,
            )
        )
        return 0
    except BlockedError as exc:
        print(f"briar-telegram: BLOCKED: {exc}", file=sys.stderr)
        return 3
    except (BriarTelegramError, TelegramError) as exc:
        safe = str(exc).replace(token, "[REDACTED]") if token else str(exc)
        print(f"briar-telegram: {safe}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
