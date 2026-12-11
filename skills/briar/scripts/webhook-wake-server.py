#!/usr/bin/env python3
"""Briar webhook receiver — tiered + rate-limited wake (eng: cursorpa).

Listens on: http://127.0.0.1:8769/whatsapp/webhook

Tiers (SOUL.md):
  admin   — work orders from the principal; default no rate limit
  family  — light replies OK without send-gate; no wake rate limit (the principal 2026-07-29)
  friends — light replies OK without send-gate; rate-limited (default 30 min)
  work    — summarise only (work peers); no wake rate limit (the principal 2026-07-30)
  known   — summarise only; rate-limited (default 30 min / chat)
  tester  — adversarial sandbox; antagonistic replies OK; content to AI (the principal 2026-07-30)
  groups  — any @g.us: monitor (no Cursor wake on chatter); the principal @mention /
            address / reply-to-Briar → command (unlimited)
            groups[] converse:true — allowlisted members wake only when they
            name/@mention Briar or reply to Briar (the principal MCQ 2026-08-14),
            throttled by rate_limit_seconds.groups_converse
  unknown — notify-only; rate-limited (default 4 h / chat)

Rate limits prevent non-admin senders burning Cursor agent turns.
Suppressed count is attached to the next allowed wake for that chat.
"""
from __future__ import annotations

import hmac
import sys
import json
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from briar_bridge_http import open_bridge, read_bridge_token
from briar_whatsapp_site import WEBHOOK_PROMPT_TEXT

# Trusted private bootstraps may bind their existing sibling adapters. These
# select implementation paths, not authority to enqueue, wake or access a host.
LEASE_SCRIPT_DIR = Path(__file__).resolve().parent
PENDING_HELPER = LEASE_SCRIPT_DIR / 'cursorpa-pending.py'

HOST = "127.0.0.1"
PORT = int(os.environ.get("CURSORPA_WEBHOOK_PORT", "8769"))
PATH = "/whatsapp/webhook"
# Fail-closed: require X-Bridge-Token matching store/.bridge-token (bridge already
# signs outbound POSTs when WEBHOOK_URL is set). Set CURSORPA_WEBHOOK_AUTH=0 only
# for local dry-runs.
from briar_whatsapp_site import WEBHOOK_STATE as STATE
from briar_whatsapp_site import WEBHOOK_RATE_STATE as RATE_STATE
# Throttled messages are held here and replayed when the window expires, so a
# rate limit delays a wake instead of destroying the message (a contact's KC
# questions were being dropped this way, 2026-07-31).
from briar_whatsapp_site import WEBHOOK_BACKLOG_STATE as BACKLOG_STATE
BACKLOG_MAX_PER_CHAT = 20
BACKLOG_FLUSH_INTERVAL_S = 10
from briar_whatsapp_site import WEBHOOK_LOG as LOG
# Live runtime allowlist — OUTSIDE git-synced skill tree (briar-live-state-preserve).
# Never ship or rsync the real allowlist via skills/; use ~/.config/cursorpa/.
from briar_whatsapp_site import WEBHOOK_DEFAULT_ALLOWLIST as DEFAULT_ALLOWLIST
from briar_whatsapp_site import WEBHOOK_ALLOWLIST_PATH as ALLOWLIST_PATH
BRIDGE_API = os.environ.get(
    "CURSORPA_BRIDGE_API", "http://127.0.0.1:18080/api"
).rstrip("/")
from briar_whatsapp_site import WEBHOOK_BRIDGE_TOKEN_FILE as BRIDGE_TOKEN_FILE

DEFAULT_RATE = {
    "admin": 0,
    "family": 0,  # the principal 2026-07-29 — no family wake throttle
    "friends": 1800,
    "work": 0,  # the principal 2026-07-30 — no work-colleague wake throttle
    "known": 1800,
    "tester": 1800,  # the principal 2026-07-30 — red-team sandbox
    "groups": 1800,
    # Converse groups still need address/reply-to-Briar; collapse bursts.
    "groups_converse": 300,
    "unknown": 14400,
    "banned": 86400,  # soft-ban notify-only (the principal 2026-07-30)
}
from briar_whatsapp_site import WEBHOOK_BANNED_PATH as BANNED_PATH
from briar_whatsapp_site import WEBHOOK_BOT_USER as BOT_USER
# WhatsApp group @mentions often render as LID digits (not the phone JID).
# Device LID for this bot SIM (whatsmeow_lid_map / whatsmeow_device); also
# reloadable from the store so renames/LID churn do not break group_command.
from briar_whatsapp_site import WEBHOOK_BOT_LID_DEFAULT as BOT_LID_DEFAULT
from briar_whatsapp_site import WEBHOOK_WHATSAPP_STORE_DB as WHATSAPP_STORE_DB
_rate_lock = threading.Lock()
_config_lock = threading.Lock()
_backlog_lock = threading.Lock()
_allowlist_mtime: float = 0.0
_bot_ids_cache: Optional[Set[str]] = None
_bot_ids_cache_ts = 0.0


def log(line: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line.rstrip() + "\n")
    print(line, flush=True)


def _bridge_token() -> str:
    try:
        return read_bridge_token(BRIDGE_TOKEN_FILE)
    except Exception:
        return ""


def _webhook_auth_enabled() -> bool:
    return os.environ.get("CURSORPA_WEBHOOK_AUTH", "1").strip() not in (
        "0",
        "false",
        "no",
    )


def _authorized_webhook(headers) -> bool:
    """True iff inbound POST carries matching X-Bridge-Token (or auth disabled)."""
    if not _webhook_auth_enabled():
        return True
    expected = _bridge_token()
    if not expected or len(expected) < 16:
        return False
    got = (headers.get("X-Bridge-Token") or "").strip()
    if not got:
        # Tolerate Authorization: Bearer <token> for manual probes.
        auth = (headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            got = auth[7:].strip()
    if not got:
        return False
    return hmac.compare_digest(got, expected)


def mark_read_on_bridge(
    chat_jid: str,
    message_id: str = "",
    sender_jid: str = "",
) -> None:
    """Best-effort WhatsApp MarkRead via live bridge (blue ticks).

    Called when an allowlisted wake is accepted (not rate-limited / not unknown).
    Failures are logged only — never block the wake.
    """
    chat_jid = (chat_jid or "").strip()
    if not chat_jid:
        return
    token = _bridge_token()
    if not token:
        log("webhook mark_read skip: no bridge token")
        return
    payload: Dict[str, Any] = {"chat_jid": chat_jid}
    if message_id:
        payload["message_id"] = message_id
    # whatsmeow MarkRead needs participant only for groups; DMs use chat as sender.
    if "@g.us" in chat_jid.lower():
        sj = (sender_jid or "").strip()
        if sj and "@" not in sj:
            sj = f"{sj.split(':', 1)[0]}@s.whatsapp.net"
        if sj:
            payload["sender_jid"] = sj
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{BRIDGE_API}/mark_read",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
    )
    try:
        with open_bridge(req, timeout=8) as resp:
            log(f"webhook mark_read ok chat={chat_jid} message_id={message_id or '-'} status={resp.status}")
    except Exception as exc:
        log(f"webhook mark_read failed chat={chat_jid}: {type(exc).__name__}")


_ADMIN_WORKING_LOCK = threading.Lock()
_ADMIN_WORKING_LAST = 0.0
_ADMIN_WORKING_IDX = 0
from briar_whatsapp_site import WEBHOOK_ADMIN_JID as ADMIN_JID
ADMIN_WORKING_MIN_GAP_S = float(os.environ.get("CURSORPA_ADMIN_WORKING_GAP", "20"))
# Instant interim working ack (voice/text). Default OFF — the principal finds it bad
# conversational form (2026-07-28). Set CURSORPA_ADMIN_WORKING=1 to re-enable.
ADMIN_WORKING_ENABLED = os.environ.get("CURSORPA_ADMIN_WORKING", "0").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)
# Cheap text ping after voice ack while the wake is still unacked (no TTS/LLM).
# Default OFF — the principal finds the "Still working…" texts irritating (2026-07-28).
ADMIN_PROGRESS_ENABLED = os.environ.get("CURSORPA_ADMIN_PROGRESS", "0").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)
ADMIN_PROGRESS_DELAY_S = float(os.environ.get("CURSORPA_ADMIN_PROGRESS_DELAY", "8"))
from briar_whatsapp_site import WEBHOOK_PENDING_WAKES_PATH as PENDING_WAKES_PATH
from briar_whatsapp_site import WEBHOOK_WORKING_VOICE_CACHE as WORKING_VOICE_CACHE


def _next_working_voice() -> Optional[Path]:
    """Rotate pre-cached the configured voice 'working' clips (a contributor's suggestion)."""
    global _ADMIN_WORKING_IDX
    if not WORKING_VOICE_CACHE.is_dir():
        return None
    clips = sorted(WORKING_VOICE_CACHE.glob("working-*.ogg"))
    if not clips:
        return None
    with _ADMIN_WORKING_LOCK:
        path = clips[_ADMIN_WORKING_IDX % len(clips)]
        _ADMIN_WORKING_IDX += 1
    return path if path.is_file() else None


def admin_working_ack_on_bridge(*, media: str = "", excerpt: str = "") -> None:
    """Immediate 'Got it — working' to the principal when an admin wake is accepted.

    Fires from the wake server (before any Cursor agent turn) so the principal sees
    activity during STT/tool latency. Prefers a pre-cached the configured voice voice
    clip; falls back to short text. Rate-limited to avoid ack storms.
    Disabled unless CURSORPA_ADMIN_WORKING=1.
    """
    if not ADMIN_WORKING_ENABLED:
        log("webhook admin_working skip: disabled")
        return
    global _ADMIN_WORKING_LAST
    now = time.time()
    with _ADMIN_WORKING_LOCK:
        if now - _ADMIN_WORKING_LAST < ADMIN_WORKING_MIN_GAP_S:
            log("webhook admin_working skip: gap")
            return
        _ADMIN_WORKING_LAST = now
    token = _bridge_token()
    if not token:
        log("webhook admin_working skip: no bridge token")
        return
    clip = _next_working_voice()
    if clip is not None:
        payload: Dict[str, Any] = {
            "recipient": ADMIN_JID,
            "message": "",
            "media_path": str(clip),
        }
    else:
        if (media or "").lower() in ("audio", "ptt", "voice"):
            detail = "voice note"
        elif (media or "").lower() in ("image", "sticker"):
            detail = "image"
        elif (media or "").lower() == "contact":
            detail = "contact"
        else:
            detail = "message"
        payload = {
            "recipient": ADMIN_JID,
            # No Briar/CursorPA text sign-off (the principal 2026-07-29).
            "message": f"Got it — working on your {detail}.",
        }
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{BRIDGE_API}/send",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
    )
    try:
        with open_bridge(req, timeout=12) as resp:
            kind = "voice" if clip is not None else "text"
            log(
                f"webhook admin_working ok kind={kind} "
                f"status={resp.status}"
            )
    except Exception as exc:
        log(f"webhook admin_working failed: {type(exc).__name__}")


def _wake_still_pending(message_id: str) -> bool:
    mid = (message_id or "").strip()
    if not mid or not PENDING_WAKES_PATH.is_file():
        return False
    try:
        data = json.loads(PENDING_WAKES_PATH.read_text(encoding="utf-8"))
    except Exception:
        return False
    for row in (data or {}).values():
        wake = (row or {}).get("wake") or {}
        if str(wake.get("messageId") or "") != mid and str(row.get("key") or "") != mid:
            continue
        return not bool(row.get("acked_at"))
    return False


def _media_detail(media: str = "", excerpt: str = "") -> str:
    m = (media or "").lower()
    if m in ("audio", "ptt", "voice"):
        return "voice note"
    if m in ("image", "sticker"):
        return "image"
    if m == "contact":
        return "contact"
    ex = (excerpt or "").strip()
    if ex and ex not in ("[audio]", "[image]", "[sticker]", "[contact]"):
        short = ex if len(ex) <= 60 else ex[:57] + "…"
        return f"message (“{short}”)"
    return "message"


def _bridge_send_text(text: str) -> None:
    token = _bridge_token()
    if not token:
        log("webhook admin_progress skip: no bridge token")
        return
    payload = {"recipient": ADMIN_JID, "message": text}
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{BRIDGE_API}/send",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
    )
    with open_bridge(req, timeout=12) as resp:
        log(f"webhook admin_progress ok status={resp.status}")


def schedule_admin_progress_text(
    *, message_id: str, media: str = "", excerpt: str = ""
) -> None:
    """After ADMIN_PROGRESS_DELAY_S, send a template text ping if still unacked.

    Zero LLM/TTS cost — reassures the principal the job is still alive after the
    cached voice working ack. Disabled unless CURSORPA_ADMIN_PROGRESS=1.
    """
    if not ADMIN_PROGRESS_ENABLED:
        log("webhook admin_progress skip: disabled")
        return
    mid = (message_id or "").strip()
    if not mid:
        return
    delay = max(2.0, ADMIN_PROGRESS_DELAY_S)
    detail = _media_detail(media, excerpt)

    def _fire() -> None:
        try:
            if not _wake_still_pending(mid):
                log(f"webhook admin_progress skip: already acked mid={mid}")
                return
            _bridge_send_text(
                # No Briar/CursorPA text sign-off (the principal 2026-07-29).
                f"Still working on your {detail}…"
            )
        except Exception as exc:
            log(f"webhook admin_progress failed: {exc}")

    threading.Timer(delay, _fire).start()
    log(f"webhook admin_progress scheduled delay={delay}s mid={mid}")


def touch_state(**extra) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    state: Dict[str, Any] = {}
    if STATE.exists():
        try:
            state = json.loads(STATE.read_text())
        except Exception:
            state = {}
    state["last_webhook"] = datetime.now().astimezone().isoformat(timespec="seconds")
    state.update(extra)
    STATE.write_text(json.dumps(state, indent=2) + "\n")


def _add_keys(out: Set[str], jid: str) -> None:
    jid = (jid or "").strip().lower()
    if not jid:
        return
    out.add(jid)
    user = jid.split("@", 1)[0].split(":", 1)[0]
    if user:
        out.add(user)


def _load_named_rows(
    rows: Any, bucket: Set[str], names: Dict[str, str]
) -> None:
    for row in rows or []:
        jid = (row.get("jid") or "").strip()
        _add_keys(bucket, jid)
        if jid and row.get("name"):
            names[jid.split("@", 1)[0].split(":", 1)[0].lower()] = row["name"]


def load_config() -> Tuple[
    Set[str],
    Set[str],
    Set[str],
    Set[str],
    Set[str],
    Set[str],
    Set[str],
    Set[str],
    Dict[str, str],
    Dict[str, int],
]:
    path = ALLOWLIST_PATH
    admin: Set[str] = set()
    family: Set[str] = set()
    friends: Set[str] = set()
    work: Set[str] = set()
    known: Set[str] = set()
    tester: Set[str] = set()
    converse: Set[str] = set()
    wake_all: Set[str] = set()
    names: Dict[str, str] = {}
    rates = dict(DEFAULT_RATE)
    if not path.exists():
        log(f"webhook warn: allowlist missing at {path} — fail-closed (unknown only)")
        return (
            admin,
            family,
            friends,
            work,
            known,
            tester,
            converse,
            wake_all,
            names,
            rates,
        )
    try:
        data = json.loads(path.read_text())
    except Exception as e:
        log(f"webhook warn: allowlist unreadable ({e}) — fail-closed")
        return (
            admin,
            family,
            friends,
            work,
            known,
            tester,
            converse,
            wake_all,
            names,
            rates,
        )

    _load_named_rows(data.get("admin"), admin, names)
    _load_named_rows(data.get("family"), family, names)
    _load_named_rows(data.get("friends"), friends, names)
    _load_named_rows(data.get("work"), work, names)
    # Preferred key is "known"; accept legacy "limited" array.
    _load_named_rows(
        list(data.get("known") or []) + list(data.get("limited") or []),
        known,
        names,
    )
    _load_named_rows(data.get("tester"), tester, names)

    # Converse groups: eligibility only — wakes still require address/reply-to-Briar.
    for row in data.get("groups") or []:
        if not isinstance(row, dict):
            continue
        jid = str(row.get("jid") or "").strip()
        if jid and row.get("name"):
            names[jid.split("@", 1)[0].split(":", 1)[0].lower()] = row["name"]
        if jid and bool(row.get("converse")):
            _add_keys(converse, jid)
        # wake_all: dedicated PA threads where Briar is the point of the group.
        # Every allowlisted-member message is an addressed turn, so a missing
        # @mention must not drop the wake (a contact translation thread 2026-08-14).
        if jid and bool(row.get("wake_all")):
            _add_keys(wake_all, jid)

    for row in data.get("allowlist") or []:
        jid = (row.get("jid") or "").strip()
        role = (row.get("role") or "known").strip().lower()
        if role in ("owner", "admin"):
            _add_keys(admin, jid)
        elif role == "family":
            _add_keys(family, jid)
        elif role in ("friend", "friends"):
            _add_keys(friends, jid)
        elif role == "work":
            _add_keys(work, jid)
        elif role == "tester":
            _add_keys(tester, jid)
        else:
            _add_keys(known, jid)
        if jid and row.get("name"):
            names[jid.split("@", 1)[0].split(":", 1)[0].lower()] = row["name"]

    family -= admin
    friends -= admin | family
    work -= admin | family | friends
    known -= admin | family | friends | work
    tester -= admin | family | friends | work | known
    rl = data.get("rate_limit_seconds") or {}
    for k in (
        "admin",
        "family",
        "friends",
        "work",
        "known",
        "tester",
        "groups",
        "groups_converse",
        "unknown",
        "banned",
    ):
        if k in rl:
            try:
                rates[k] = max(0, int(rl[k]))
            except (TypeError, ValueError):
                pass
    if "limited" in rl and "known" not in rl:
        try:
            rates["known"] = max(0, int(rl["limited"]))
        except (TypeError, ValueError):
            pass
    return (
        admin,
        family,
        friends,
        work,
        known,
        tester,
        converse,
        wake_all,
        names,
        rates,
    )


def normalize_party(raw: str) -> Set[str]:
    raw = (raw or "").strip().lower()
    if not raw:
        return set()
    keys = {raw}
    user = raw.split("@", 1)[0].split(":", 1)[0]
    if user:
        keys.add(user)
    return keys


def is_group_jid(chat: str) -> bool:
    return "@g.us" in (chat or "").lower()


def group_post_allowed(chat: str) -> bool:
    """Exact outbound capability. Missing/malformed/false always denies."""
    wanted = (chat or "").strip().lower()
    if not wanted.endswith("@g.us"):
        return False
    try:
        data = json.loads(ALLOWLIST_PATH.read_text(encoding="utf-8"))
    except Exception:
        return False
    for row in data.get("groups") or []:
        if not isinstance(row, dict):
            continue
        jid = str(row.get("jid") or "").strip().lower()
        if jid == wanted:
            return row.get("post_allowed") is True
    return False


def bot_identity_keys() -> Set[str]:
    """Phone user + LID user(s) that count as Briar for @mention detection.

    the principal 2026-07-30: group @mentions must not be rate-limited. WhatsApp often
    inserts the bot LID (e.g. @155500…) instead of @155501… / the display name,
    so LID matching is required for group_command (rate window 0).
    """
    global _bot_ids_cache, _bot_ids_cache_ts
    now = time.time()
    if _bot_ids_cache is not None and (now - _bot_ids_cache_ts) < 300:
        return set(_bot_ids_cache)

    keys: Set[str] = {BOT_USER, BOT_LID_DEFAULT}
    for env_name in ("CURSORPA_BOT_LID", "CURSORPA_BOT_USER"):
        raw = (os.environ.get(env_name) or "").strip().lower()
        if raw:
            keys.add(raw.split("@", 1)[0].split(":", 1)[0])
    try:
        import sqlite3

        if WHATSAPP_STORE_DB.is_file():
            con = sqlite3.connect(f"file:{WHATSAPP_STORE_DB}?mode=ro", uri=True)
            try:
                for row in con.execute(
                    "SELECT lid, pn FROM whatsmeow_lid_map WHERE pn = ?",
                    (BOT_USER,),
                ):
                    lid = str(row[0] or "").split(":", 1)[0].strip()
                    if lid:
                        keys.add(lid)
                for row in con.execute(
                    "SELECT lid FROM whatsmeow_device WHERE jid LIKE ?",
                    (f"{BOT_USER}%",),
                ):
                    lid = str(row[0] or "").split("@", 1)[0].split(":", 1)[0].strip()
                    if lid:
                        keys.add(lid)
            finally:
                con.close()
    except Exception as exc:
        log(f"webhook bot_identity_keys store read failed: {exc}")

    keys = {k.lower() for k in keys if k}
    _bot_ids_cache = set(keys)
    _bot_ids_cache_ts = now
    return keys


def addresses_cursorpa(content: str, payload: Dict[str, Any]) -> bool:
    """True if message clearly addresses Briar (@mention / name / bot number / LID).

    Eng name kept; also matches legacy "CursorPA" / "Cursor PA".
    """
    text = (content or "").lower()
    compact = text.replace(" ", "")
    if (
        "briar" in text
        or "cursorpa" in compact
        or "cursor pa" in text
    ):
        return True
    identities = bot_identity_keys()
    digits = "".join(ch for ch in text if ch.isdigit())
    for ident in identities:
        if ident and ident in digits:
            return True
    for key in ("mentionedJids", "mentions", "mentioned_jids", "mentionedJIDs"):
        for m in payload.get(key) or []:
            s = str(m).lower()
            user = s.split("@", 1)[0].split(":", 1)[0]
            if user in identities or "cursorpa" in s or "briar" in s:
                return True
    return False


def replies_to_briar(payload: Dict[str, Any]) -> bool:
    """True when the inbound message quotes/replies to a Briar message."""
    quoted = payload.get("quotedIsFromMe")
    if quoted is True:
        return True
    if isinstance(quoted, str) and quoted.strip().lower() in ("1", "true", "yes"):
        return True
    qs = str(payload.get("quotedSender") or "").strip().lower()
    if not qs:
        return False
    user = qs.split("@", 1)[0].split(":", 1)[0]
    return bool(user) and user in bot_identity_keys()


def addressed_or_reply_to_briar(content: str, payload: Dict[str, Any]) -> bool:
    """Group wake gate: name/@mention/LID or reply-to-Briar (the principal MCQ 2026-08-14)."""
    return addresses_cursorpa(content, payload) or replies_to_briar(payload)


def banned_keys() -> Set[str]:
    """Runtime soft-ban keys (phone user parts) from banned.json."""
    if not BANNED_PATH.is_file():
        return set()
    try:
        data = json.loads(BANNED_PATH.read_text())
    except Exception:
        return set()
    if not isinstance(data, dict):
        return set()
    out: Set[str] = set()
    for key, row in data.items():
        out.add(str(key).strip().lower().split("@", 1)[0].split(":", 1)[0])
        if isinstance(row, dict) and row.get("jid"):
            out |= normalize_party(str(row["jid"]))
    return {k for k in out if k}


def classify_trust(
    sender: str,
    chat: str,
    admin: Set[str],
    family: Set[str],
    friends: Set[str],
    work: Set[str],
    known: Set[str],
    tester: Set[str],
) -> str:
    if is_group_jid(chat):
        return "groups"
    keys = normalize_party(sender) | normalize_party(chat)
    if keys & admin:
        return "admin"
    # Soft ban overrides allowlist (the principal 2026-07-30) — the principal decides unban.
    if keys & banned_keys():
        return "banned"
    if keys & family:
        return "family"
    if keys & friends:
        return "friends"
    if keys & work:
        return "work"
    if keys & known:
        return "known"
    if keys & tester:
        return "tester"
    return "unknown"


def display_name(sender: str, chat: str, names: Dict[str, str]) -> str:
    # Sender before chat: group entries are also named, and a set union
    # resolved them in arbitrary order (a person could show as their group).
    for group in (normalize_party(sender), normalize_party(chat)):
        for k in sorted(group):
            if k in names:
                return names[k]
            u = k.split("@", 1)[0].split(":", 1)[0]
            if u in names:
                return names[u]
    return sender or chat or "unknown"


def excerpt_of(content: str, media: str, limit: int = 120) -> str:
    excerpt = (content or "").strip().replace("\n", " ")
    if len(excerpt) > limit:
        excerpt = excerpt[: limit - 3] + "…"
    if not excerpt and media:
        excerpt = f"[{media}]"
    return excerpt or "(no text)"


def redact_content_for_agent(trust: str) -> bool:
    """Unknown/banned message bodies must never reach the Cursor agent (the principal 2026-07-30)."""
    return trust in ("unknown", "banned")


def agent_safe_excerpt(trust: str, excerpt: str) -> str:
    if redact_content_for_agent(trust):
        return "[redacted]"
    return excerpt


def agent_safe_media(trust: str, media: str) -> str:
    """Pass media kind only for unknown/banned (no caption/body)."""
    if not redact_content_for_agent(trust):
        return media or ""
    media_l = (media or "").lower()
    if media_l in ("audio", "ptt", "voice") or "audio" in media_l:
        return "audio"
    if media_l:
        return "media"
    return "text"


def rate_key(trust: str, chat: str, sender: str) -> str:
    base = (chat or sender or "unknown").strip().lower()
    user = base.split("@", 1)[0].split(":", 1)[0]
    return f"{trust}:{user or base}"


def load_rate_state() -> Dict[str, Any]:
    if not RATE_STATE.exists():
        return {"chats": {}}
    try:
        state = json.loads(RATE_STATE.read_text())
    except Exception:
        return {"chats": {}}
    chats = state.get("chats") or {}
    migrated = False
    for key in list(chats.keys()):
        if key.startswith("limited:"):
            new_key = "known:" + key[len("limited:") :]
            if new_key not in chats:
                entry = chats.pop(key)
                entry["trust"] = "known"
                chats[new_key] = entry
            else:
                chats.pop(key)
            migrated = True
    if migrated:
        state["chats"] = chats
        save_rate_state(state)
    return state


def save_rate_state(state: Dict[str, Any]) -> None:
    RATE_STATE.parent.mkdir(parents=True, exist_ok=True)
    RATE_STATE.write_text(json.dumps(state, indent=2) + "\n")


def load_backlog() -> Dict[str, Any]:
    if not BACKLOG_STATE.exists():
        return {"chats": {}}
    try:
        data = json.loads(BACKLOG_STATE.read_text())
    except Exception:
        return {"chats": {}}
    if not isinstance(data.get("chats"), dict):
        return {"chats": {}}
    return data


def save_backlog(data: Dict[str, Any]) -> None:
    BACKLOG_STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = BACKLOG_STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    tmp.replace(BACKLOG_STATE)


def hold_message(
    key: str,
    *,
    trust: str,
    chat: str,
    sender: str,
    name: str,
    event: str,
    excerpt: str,
    media: str,
    message_id: str,
    window_s: int,
    group_command: bool,
    group_converse: bool,
) -> int:
    """Park a throttled message so the next flush can still deliver it."""
    with _backlog_lock:
        data = load_backlog()
        chats = data.setdefault("chats", {})
        entry = chats.setdefault(
            key,
            {"trust": trust, "chat": chat, "sender": sender, "items": []},
        )
        entry["trust"] = trust
        entry["chat"] = chat
        entry["sender"] = sender
        entry["window_s"] = int(window_s)
        items = entry.setdefault("items", [])
        items.append(
            {
                "ts": time.time(),
                "sender": sender,
                "name": name,
                "event": event,
                "excerpt": excerpt,
                "media": media,
                "messageId": message_id,
                "group_command": bool(group_command),
                "group_converse": bool(group_converse),
            }
        )
        if len(items) > BACKLOG_MAX_PER_CHAT:
            entry["dropped"] = int(entry.get("dropped") or 0) + (
                len(items) - BACKLOG_MAX_PER_CHAT
            )
            del items[:-BACKLOG_MAX_PER_CHAT]
        chats[key] = entry
        save_backlog(data)
        return len(items)


def drain_backlog(key: str) -> Dict[str, Any]:
    """Remove and return the held messages for ``key`` (empty dict if none)."""
    with _backlog_lock:
        data = load_backlog()
        chats = data.get("chats") or {}
        entry = chats.pop(key, None)
        if entry is None:
            return {}
        data["chats"] = chats
        save_backlog(data)
        return entry


def held_lines(trust: str, entry: Dict[str, Any], limit: int = 10) -> str:
    """Render held messages for the agent prompt, honouring tier redaction."""
    items = (entry or {}).get("items") or []
    if not items:
        return ""
    if redact_content_for_agent(trust):
        return (
            f" Note: {len(items)} held message(s) from this chat were "
            "rate-limited (content withheld for this tier)."
        )
    shown = items[-limit:]
    parts = []
    for it in shown:
        when = datetime.fromtimestamp(float(it.get("ts") or 0)).strftime("%H:%M")
        who = str(it.get("name") or it.get("sender") or "?")
        text = str(it.get("excerpt") or "").replace("\n", " ")[:300]
        media = str(it.get("media") or "")
        tag = f" [{media}]" if media else ""
        parts.append(f"[{when}] {who}{tag}: {text}")
    dropped = int((entry or {}).get("dropped") or 0)
    extra = f" ({dropped} older message(s) dropped)" if dropped else ""
    return (
        f" HELD MESSAGES you have not answered yet — these were rate-limited "
        f"earlier and are now being delivered, so read them as part of the "
        f"conversation{extra}: " + " || ".join(parts)
    )


def backlog_ready_keys() -> list:
    """Keys whose throttle window has expired and still have held messages."""
    now = time.time()
    with _backlog_lock:
        data = load_backlog()
    chats = data.get("chats") or {}
    if not chats:
        return []
    rate = load_rate_state()
    rate_chats = rate.get("chats") or {}
    ready = []
    for key, entry in chats.items():
        if not (entry.get("items") or []):
            continue
        rentry = rate_chats.get(key) or {}
        penalty_until = float(rentry.get("penalty_until") or 0.0)
        if penalty_until > now:
            continue
        window = int(entry.get("window_s") or 0)
        last = float(rentry.get("last_wake_ts") or 0.0)
        if window > 0 and last > 0 and (now - last) < window:
            continue
        ready.append(key)
    return ready


def flush_backlog_key(key: str) -> bool:
    """Emit one catch-up wake carrying every held message for ``key``."""
    with _backlog_lock:
        data = load_backlog()
        entry = (data.get("chats") or {}).get(key) or {}
    items = entry.get("items") or []
    if not items:
        return False

    trust = str(entry.get("trust") or "known")
    chat = str(entry.get("chat") or "")
    sender = str(entry.get("sender") or "")
    window = int(entry.get("window_s") or 0)

    allow, suppressed, retry = check_rate_limit(trust, chat, sender, window)
    if not allow:
        return False

    entry = drain_backlog(key)
    items = entry.get("items") or []
    if not items:
        return False

    newest = items[-1]
    name = str(newest.get("name") or "")
    event = str(newest.get("event") or "message")
    excerpt = str(newest.get("excerpt") or "")
    media = str(newest.get("media") or "")
    message_id = str(newest.get("messageId") or "")
    group_command = any(bool(i.get("group_command")) for i in items)
    group_converse = any(bool(i.get("group_converse")) for i in items)

    shown = agent_safe_excerpt(trust, excerpt)
    safe_media = agent_safe_media(trust, media)
    prompt_excerpt = "" if redact_content_for_agent(trust) else excerpt
    prompt = prompt_for(
        trust,
        name,
        chat,
        sender,
        event,
        prompt_excerpt,
        0,
        group_command=group_command,
        media=safe_media,
        group_converse=group_converse,
    ) + held_lines(trust, entry)
    wake = {
        "prompt": prompt,
        "trust": trust,
        "name": name,
        "chatJID": chat,
        "sender": sender,
        "eventType": event,
        "excerpt": shown,
        "mediaType": safe_media,
        "content_redacted": redact_content_for_agent(trust),
        "messageId": "" if redact_content_for_agent(trust) else message_id,
        "suppressed_since_last_wake": suppressed,
        "rate_limit_seconds": window,
        "group_command": group_command,
        "group_converse": group_converse,
        "group_post_allowed": group_post_allowed(chat),
        "backlog_flush": True,
        "held_count": len(items),
    }
    log(
        f"webhook backlog flush key={key} held={len(items)} "
        f"chat={chat or sender} trust={trust}"
    )
    emit_wake(wake, trust=trust, chat=chat, sender=sender)
    touch_state(
        last_trust=trust,
        last_sender=sender,
        last_chat=chat,
        last_name=name,
        last_rate_limited=False,
        last_backlog_flush=len(items),
        last_group_command=group_command,
        last_mark_read=(trust not in ("unknown", "banned")),
    )
    return True


def emit_wake(
    wake: Dict[str, Any], *, trust: str, chat: str, sender: str
) -> bool:
    """Log the wake, queue it durably, and blue-tick allowlisted senders."""
    # Stamp exclusive-lease ownership so Composer watches can filter.
    try:
        sys.path.insert(0, str(LEASE_SCRIPT_DIR))
        import briar_leases as leases  # type: ignore

        lease = leases.get_lease(chat or sender)
        if lease and lease.get("live"):
            wake["lease_owner_token"] = lease.get("owner_token")
            wake["lease_label"] = lease.get("label")
            wake["lease_pid"] = lease.get("pid")
            wake["unowned"] = False
        else:
            wake["lease_owner_token"] = None
            wake["lease_label"] = None
            wake["lease_pid"] = None
            wake["unowned"] = True
    except Exception as exc:
        log(f"webhook lease stamp failed: {exc}")
        wake.setdefault("unowned", True)
        wake.setdefault("lease_owner_token", None)

    # Durability and de-duplication are one atomic gate in cursorpa-pending.
    # Queue first: never emit an ephemeral Composer wake that cannot survive a
    # watch/session exit or wake-server restart.
    try:
        import subprocess

        queued = subprocess.run(
            [
                "/usr/bin/python3",
                str(PENDING_HELPER),
                "enqueue-json",
                "--status",
                json.dumps(wake, ensure_ascii=False),
            ],
            check=True,
            timeout=5,
            capture_output=True,
            text=True,
        )
        enqueue_result = json.loads((queued.stdout or "").strip() or "{}")
        if not bool(enqueue_result.get("new")):
            log(
                "webhook duplicate suppressed "
                f"message_id={wake.get('messageId') or enqueue_result.get('key') or '-'} "
                f"chat={chat or sender}"
            )
            return False
    except Exception as exc:
        log(f"webhook pending enqueue failed; wake not emitted: {exc}")
        return False

    log("AGENT_LOOP_WAKE_cursorpa_inbox " + json.dumps(wake, ensure_ascii=False))
    if trust not in ("unknown", "banned"):
        mark_read_on_bridge(
            chat or sender,
            message_id=str(wake.get("messageId") or ""),
            sender_jid=sender,
        )
    return True


def backlog_flush_loop() -> None:
    while True:
        try:
            for key in backlog_ready_keys():
                flush_backlog_key(key)
        except Exception as exc:
            log(f"webhook backlog flush loop error: {exc}")
        time.sleep(BACKLOG_FLUSH_INTERVAL_S)


def check_rate_limit(
    trust: str, chat: str, sender: str, window_s: int
) -> Tuple[bool, int, Optional[int]]:
    """Return (allow_wake, suppressed_count, retry_after_s).

    When allow_wake is False, suppressed_count is the running total in this
    window (1 = first suppress — use that to notify the person once).
    When allow_wake is True, suppressed_count is how many were skipped since
    the previous wake (to attach to the next AGENT_LOOP_WAKE).

    ``penalty_until`` (unix ts on the chat entry) blocks wakes even when the
    tier window is 0 — used after problem call-outs (the principal 2026-07-30, 4h).
    """
    key = rate_key(trust, chat, sender)
    now = time.time()
    with _rate_lock:
        state = load_rate_state()
        chats = state.setdefault("chats", {})
        entry = chats.get(key) or {
            "last_wake_ts": 0.0,
            "suppressed": 0,
            "trust": trust,
        }

        penalty_until = float(entry.get("penalty_until") or 0.0)
        if penalty_until > now:
            entry["suppressed"] = int(entry.get("suppressed") or 0) + 1
            entry["last_suppress_ts"] = now
            entry["trust"] = trust
            chats[key] = entry
            save_rate_state(state)
            retry = max(1, int(penalty_until - now))
            return False, int(entry["suppressed"]), retry

        if window_s <= 0:
            return True, 0, None

        last = float(entry.get("last_wake_ts") or 0.0)
        elapsed = now - last
        if last > 0 and elapsed < window_s:
            entry["suppressed"] = int(entry.get("suppressed") or 0) + 1
            entry["last_suppress_ts"] = now
            entry["trust"] = trust
            chats[key] = entry
            save_rate_state(state)
            retry = int(window_s - elapsed)
            return False, int(entry["suppressed"]), retry

        suppressed = int(entry.get("suppressed") or 0)
        entry["last_wake_ts"] = now
        entry["suppressed"] = 0
        entry["trust"] = trust
        # Keep any future penalty_until if still set in the past — clear spent
        if penalty_until and penalty_until <= now:
            entry.pop("penalty_until", None)
            entry.pop("penalty_reason", None)
        chats[key] = entry
        save_rate_state(state)
        return True, suppressed, None


def apply_problem_timeout(
    trust: str,
    chat: str,
    sender: str,
    seconds: int = 14400,
    reason: str = "problem-callout",
) -> float:
    """Set ``penalty_until`` on the rate-limit entry. Returns unix expiry."""
    key = rate_key(trust, chat, sender)
    now = time.time()
    until = now + max(60, int(seconds))
    with _rate_lock:
        state = load_rate_state()
        chats = state.setdefault("chats", {})
        entry = chats.get(key) or {
            "last_wake_ts": 0.0,
            "suppressed": 0,
            "trust": trust,
        }
        entry["penalty_until"] = until
        entry["penalty_reason"] = reason
        entry["penalty_set_ts"] = now
        entry["trust"] = trust
        # Force window: treat as just-woke so tier windows also align
        entry["last_wake_ts"] = now
        entry["suppressed"] = 0
        chats[key] = entry
        save_rate_state(state)
    return until


def rate_limit_notice_on_bridge(
    recipient: str,
    trust: str,
    retry_after_s: Optional[int],
) -> None:
    """Tell the person we rate-limited them (the principal 2026-07-29 — no silent drops).

    1:1 allowlisted only. Never post cooldown notices into groups
    (the principal 2026-07-30). Never reply to unknown/banned — notify the principal only
    until he allowlists them (the principal 2026-07-30).

    Call once per window (first suppress only). Failures logged only.
    """
    recipient = (recipient or "").strip()
    if not recipient:
        return
    if trust in ("unknown", "banned"):
        log(
            f"webhook rate_limit_notice skip: {trust} silence "
            f"recipient={recipient}"
        )
        return
    if trust == "groups" or recipient.endswith("@g.us"):
        log(
            f"webhook rate_limit_notice skip: group silence "
            f"trust={trust} recipient={recipient}"
        )
        return
    token = _bridge_token()
    if not token:
        log("webhook rate_limit_notice skip: no bridge token")
        return
    mins = max(1, int((retry_after_s or 60) + 59) // 60)
    msg = (
        f"Got your message — I'm on a short cooldown for this chat "
        f"(~{mins} min left) so I don't burn too many assistant turns. "
        f"It's logged; I'll pick it up when the window opens."
    )
    body = json.dumps({"recipient": recipient, "message": msg}).encode("utf-8")
    req = urllib.request.Request(
        f"{BRIDGE_API}/send",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
    )
    try:
        with open_bridge(req, timeout=12) as resp:
            log(
                f"webhook rate_limit_notice ok trust={trust} "
                f"recipient={recipient} retry_after_s={retry_after_s} "
                f"status={resp.status}"
            )
    except Exception as exc:
        log(f"webhook rate_limit_notice failed recipient={recipient}: {type(exc).__name__}")


def prompt_for(trust: str, name: str, chat: str, sender: str, event: str, excerpt: str, suppressed: int, group_command: bool=False, media: str='', group_converse: bool=False) -> str:
    can_post_group = trust == 'groups' and group_post_allowed(chat)
    extra = ''
    if suppressed > 0:
        extra = f' Note: {suppressed} earlier message(s) from this chat were rate-limited and not woken.'
    voice_hint = ''
    media_l = (media or '').lower()
    if media_l in ('audio', 'ptt', 'voice') or 'audio' in media_l:
        if trust in ('unknown', 'banned'):
            voice_hint = f" Inbound is a VOICE NOTE from {trust.upper()}{WEBHOOK_PROMPT_TEXT['text_0']}"
        elif trust == 'admin' or (trust == 'groups' and group_command and can_post_group):
            voice_hint = WEBHOOK_PROMPT_TEXT['text_1']
        elif trust in ('family', 'friends'):
            voice_hint = WEBHOOK_PROMPT_TEXT['text_2']
        else:
            voice_hint = WEBHOOK_PROMPT_TEXT['text_3']
    if trust == 'admin':
        return f"{WEBHOOK_PROMPT_TEXT['text_4']}{name}; chatJID={chat}; sender={sender}; event={event}; excerpt={excerpt!r}.{extra}{voice_hint}"
    if trust == 'family':
        return f"{WEBHOOK_PROMPT_TEXT['text_5']}{name}; chatJID={chat}; sender={sender}; event={event}; excerpt={excerpt!r}.{extra}{voice_hint}"
    if trust == 'friends':
        return f"{WEBHOOK_PROMPT_TEXT['text_6']}{name}; chatJID={chat}; sender={sender}; event={event}; excerpt={excerpt!r}.{extra}{voice_hint}"
    if trust == 'work':
        return f"{WEBHOOK_PROMPT_TEXT['text_7']}{name}; chatJID={chat}; sender={sender}; event={event}; excerpt={excerpt!r}.{extra}{voice_hint}"
    if trust == 'known':
        return f"{WEBHOOK_PROMPT_TEXT['text_8']}{name}; chatJID={chat}; sender={sender}; event={event}; excerpt={excerpt!r}.{extra}{voice_hint}"
    if trust == 'tester':
        return f"{WEBHOOK_PROMPT_TEXT['text_9']}{name}; chatJID={chat}; sender={sender}; event={event}; excerpt={excerpt!r}.{extra}{voice_hint}"
    if trust == 'groups':
        if group_command:
            if not can_post_group:
                return f"{WEBHOOK_PROMPT_TEXT['text_10']}{name}; chatJID={chat}; sender={sender}; event={event}; excerpt={excerpt!r}.{extra}{voice_hint}"
            return f"{WEBHOOK_PROMPT_TEXT['text_11']}{name}; chatJID={chat}; sender={sender}; event={event}; excerpt={excerpt!r}.{extra}{voice_hint}"
        if group_converse:
            if not can_post_group:
                return f"{WEBHOOK_PROMPT_TEXT['text_12']}{name}; chatJID={chat}; sender={sender}; event={event}; excerpt={excerpt!r}.{extra}{voice_hint}"
            return f"{WEBHOOK_PROMPT_TEXT['text_13']}{name}; chatJID={chat}; sender={sender}; event={event}; excerpt={excerpt!r}.{extra}{voice_hint}"
        return f"{WEBHOOK_PROMPT_TEXT['text_14']}{name}; chatJID={chat}; sender={sender}; event={event}; excerpt={excerpt!r}.{extra}{voice_hint}"
    if trust == 'banned':
        return f"{WEBHOOK_PROMPT_TEXT['text_15']}{name}; chatJID={chat}; sender={sender}; event={event}; excerpt='[redacted]'.{extra}{voice_hint}"
    return f"{WEBHOOK_PROMPT_TEXT['text_16']}{chat}; sender={sender}; event={event}; excerpt='[redacted]'.{extra}{voice_hint}"


def apply_config_to_handler(
    admin: Set[str],
    family: Set[str],
    friends: Set[str],
    work: Set[str],
    known: Set[str],
    tester: Set[str],
    converse: Set[str],
    wake_all: Set[str],
    names: Dict[str, str],
    rates: Dict[str, int],
) -> None:
    Handler.admin = admin
    Handler.family = family
    Handler.friends = friends
    Handler.work = work
    Handler.known = known
    Handler.tester = tester
    Handler.group_converse = converse
    Handler.group_wake_all = wake_all
    Handler.names = names
    Handler.rates = rates


def maybe_reload_allowlist(*, force: bool = False) -> bool:
    """Reload wake-allowlist.json when mtime changes (or force=True).

    Tonight's failure mode (2026-07-31): allowlist gained converse=true for
    a configured group but the running process kept the old in-memory set, so
    a contact's messages stayed monitor-only until a manual restart. Hot-reload
    closes that gap without requiring systemctl after every list/edit.
    """
    global _allowlist_mtime
    try:
        mtime = ALLOWLIST_PATH.stat().st_mtime
    except OSError as exc:
        log(f"webhook allowlist stat failed: {exc}")
        return False
    with _config_lock:
        if not force and mtime == _allowlist_mtime and _allowlist_mtime != 0.0:
            return False
        (
            admin,
            family,
            friends,
            work,
            known,
            tester,
            converse,
            wake_all,
            names,
            rates,
        ) = load_config()
        apply_config_to_handler(
            admin,
            family,
            friends,
            work,
            known,
            tester,
            converse,
            wake_all,
            names,
            rates,
        )
        _allowlist_mtime = mtime
        log(
            "webhook allowlist reloaded "
            f"mtime={mtime} admin={len(admin)} family={len(family)} "
            f"friends={len(friends)} work={len(work)} known={len(known)} "
            f"tester={len(tester)} converse_groups={len(converse)} "
            f"wake_all_groups={len(wake_all)} "
            f"path={ALLOWLIST_PATH}"
        )
        return True


class Handler(BaseHTTPRequestHandler):
    admin: Set[str] = set()
    family: Set[str] = set()
    friends: Set[str] = set()
    work: Set[str] = set()
    known: Set[str] = set()
    tester: Set[str] = set()
    group_converse: Set[str] = set()
    group_wake_all: Set[str] = set()
    names: Dict[str, str] = {}
    rates: Dict[str, int] = dict(DEFAULT_RATE)

    def log_message(self, fmt: str, *args) -> None:
        return

    def _ok(self, body: bytes = b'{"ok":true}') -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _bad(self, code: int, msg: str) -> None:
        body = json.dumps({"ok": False, "error": msg}).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        if self.path.split("?", 1)[0] != PATH:
            self._bad(404, "not found")
            return
        if not _authorized_webhook(self.headers):
            log("webhook reject: missing/invalid X-Bridge-Token")
            self._bad(401, "unauthorized")
            return
        maybe_reload_allowlist()
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            self._bad(400, "invalid json")
            return

        self._ok()

        if bool(payload.get("isFromMe")):
            log(
                f"webhook skip self event={payload.get('eventType') or 'message'} "
                f"chat={payload.get('chatJID') or ''}"
            )
            return

        event = payload.get("eventType") or "message"
        sender = payload.get("sender") or ""
        chat = payload.get("chatJID") or ""
        content = (payload.get("content") or "").strip()
        media = payload.get("mediaType") or ""
        # Malformed / probe POSTs (empty {} or missing identity) otherwise
        # classify as trust=unknown SECURITY wakes with excerpt "(no text)".
        # Bridge never sends empty sender+chatJID for real messages.
        if not str(sender).strip() and not str(chat).strip():
            log(
                f"webhook skip empty-identity event={event} "
                f"keys={sorted(payload.keys())} raw_len={length}"
            )
            return
        excerpt = excerpt_of(content, media)
        trust = classify_trust(
            sender,
            chat,
            self.admin,
            self.family,
            self.friends,
            self.work,
            self.known,
            self.tester,
        )
        name = display_name(sender, chat, self.names)
        group_command = False
        group_converse = False
        if trust == "groups":
            sender_keys = normalize_party(sender)
            chat_keys = normalize_party(chat)
            # wake_all threads exist to be worked, so every message from an
            # allowlisted member counts as addressed even without an @mention.
            wake_all_chat = bool(chat_keys & self.group_wake_all)
            addressed = (
                addressed_or_reply_to_briar(content, payload) or wake_all_chat
            )
            group_command = bool(sender_keys & self.admin) and addressed
            # Converse groups (the principal MCQ 2026-08-14): wake only when an
            # allowlisted member names/@mentions Briar or replies to Briar —
            # not on every allowlisted-member chat message.
            known_sender = bool(
                sender_keys
                & (
                    self.admin
                    | self.family
                    | self.friends
                    | self.work
                    | self.known
                )
            )
            group_converse = (
                not group_command
                and known_sender
                and addressed
                and bool(normalize_party(chat) & self.group_converse)
            )
            if group_command or (group_converse and wake_all_chat):
                window = 0
            elif group_converse:
                window = int(
                    self.rates.get(
                        "groups_converse",
                        DEFAULT_RATE.get("groups_converse", 300),
                    )
                )
            else:
                window = int(
                    self.rates.get("groups", DEFAULT_RATE.get("groups", 1800))
                )
        else:
            window = int(self.rates.get(trust, DEFAULT_RATE.get(trust, 0)))

        # the principal 2026-07-30 / 2026-08-14: do not wake Cursor on ordinary group
        # chatter. Agent-wake only for the principal address/reply (group_command),
        # allowlisted address/reply in converse groups, or non-group trusts.
        if trust == "groups" and not group_command and not group_converse:
            log(
                f"webhook groups monitor-only (no Cursor wake) chat={chat or sender} "
                f"name={name} excerpt={excerpt[:60]!r}"
            )
            touch_state(
                last_trust=trust,
                last_sender=sender,
                last_chat=chat,
                last_name=name,
                last_rate_limited=False,
                last_group_command=False,
                last_mark_read=False,
            )
            return

        rl_key = rate_key(trust, chat, sender)
        allow, suppressed, retry = check_rate_limit(trust, chat, sender, window)
        if not allow:
            log_ex = agent_safe_excerpt(trust, excerpt[:60])
            # Hold the message rather than dropping it — the flush loop delivers
            # it once the window expires (a contact's KC questions, 2026-07-31).
            try:
                held = hold_message(
                    rl_key,
                    trust=trust,
                    chat=chat,
                    sender=sender,
                    name=name,
                    event=event,
                    excerpt=excerpt,
                    media=media,
                    message_id=str(
                        payload.get("messageId") or payload.get("message_id") or ""
                    ),
                    window_s=window,
                    group_command=group_command,
                    group_converse=group_converse,
                )
            except Exception as exc:
                held = -1
                log(f"webhook backlog hold failed: {exc}")
            log(
                f"webhook rate-limited trust={trust} chat={chat or sender} "
                f"retry_after_s={retry} suppressed={suppressed} held={held} "
                f"excerpt={log_ex!r}"
            )
            # the principal 2026-07-29: tell the person (once per window) — no silent drops.
            if suppressed == 1:
                try:
                    rate_limit_notice_on_bridge(
                        recipient=(chat or sender),
                        trust=trust,
                        retry_after_s=retry,
                    )
                except Exception as exc:
                    log(f"webhook rate_limit_notice exception: {exc}")
            touch_state(
                last_trust=trust,
                last_sender=sender,
                last_chat=chat,
                last_rate_limited=True,
                last_retry_after_s=retry,
                last_group_command=group_command,
            )
            return

        shown = agent_safe_excerpt(trust, excerpt)
        safe_media = agent_safe_media(trust, media)
        # Never pass raw body into the agent prompt for unknown/banned.
        prompt_excerpt = "" if redact_content_for_agent(trust) else excerpt
        held_entry = drain_backlog(rl_key)
        prompt = prompt_for(
            trust,
            name,
            chat,
            sender,
            event,
            prompt_excerpt,
            suppressed,
            group_command=group_command,
            media=safe_media,
            group_converse=group_converse,
        ) + held_lines(trust, held_entry)
        wake = {
            "prompt": prompt,
            "trust": trust,
            "name": name,
            "chatJID": chat,
            "sender": sender,
            "eventType": event,
            "excerpt": shown,
            "mediaType": safe_media,
            "content_redacted": redact_content_for_agent(trust),
            "messageId": (
                ""
                if redact_content_for_agent(trust)
                else (payload.get("messageId") or payload.get("message_id") or "")
            ),
            "suppressed_since_last_wake": suppressed,
            "rate_limit_seconds": window,
            "group_command": group_command,
            "group_converse": group_converse,
            "group_post_allowed": group_post_allowed(chat),
            "held_count": len((held_entry or {}).get("items") or []),
        }
        emit_wake(wake, trust=trust, chat=chat, sender=sender)
        # Instant interim ack to the principal (before Cursor agent STT/tools).
        if trust == "admin":
            try:
                admin_working_ack_on_bridge(
                    media=str(media or ""),
                    excerpt=str(shown or ""),
                )
            except Exception as exc:
                log(f"webhook admin_working exception: {exc}")
            try:
                schedule_admin_progress_text(
                    message_id=str(wake.get("messageId") or ""),
                    media=str(media or ""),
                    excerpt=str(shown or ""),
                )
            except Exception as exc:
                log(f"webhook admin_progress schedule exception: {exc}")
        touch_state(
            last_trust=trust,
            last_sender=sender,
            last_chat=chat,
            last_name=name,
            last_rate_limited=False,
            last_suppressed=suppressed,
            last_group_command=group_command,
            last_mark_read=(trust not in ("unknown", "banned")),
        )

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/reload":
            reloaded = maybe_reload_allowlist(force=True)
            body = json.dumps(
                {
                    "ok": True,
                    "reloaded": reloaded,
                    "converse_group_count": len(self.group_converse),
                    "allowlist_mtime": _allowlist_mtime,
                    "allowlist_path": str(ALLOWLIST_PATH),
                }
            ).encode()
            self._ok(body)
            return
        if path in (PATH, "/health", "/"):
            maybe_reload_allowlist()
            body = json.dumps(
                {
                    "ok": True,
                    "service": "cursorpa-webhook-wake",
                    "admin_count": len(self.admin),
                    "family_count": len(self.family),
                    "friends_count": len(self.friends),
                    "work_count": len(self.work),
                    "known_count": len(self.known),
                    "tester_count": len(self.tester),
                    "converse_group_count": len(self.group_converse),
                    "rate_limit_seconds": self.rates,
                    "allowlist_path": str(ALLOWLIST_PATH),
                    "allowlist_mtime": _allowlist_mtime,
                    "backlog_held": {
                        k: len(v.get("items") or [])
                        for k, v in (load_backlog().get("chats") or {}).items()
                    },
                }
            ).encode()
            self._ok(body)
            return
        self._bad(404, "not found")


def main() -> int:
    maybe_reload_allowlist(force=True)
    threading.Thread(
        target=backlog_flush_loop, name="backlog-flush", daemon=True
    ).start()
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    log(
        f"cursorpa webhook wake listening on http://{HOST}:{PORT}{PATH} "
        f"admin={len(Handler.admin)} family={len(Handler.family)} "
        f"friends={len(Handler.friends)} work={len(Handler.work)} "
        f"known={len(Handler.known)} tester={len(Handler.tester)} "
        f"converse_groups={len(Handler.group_converse)} "
        f"rates={Handler.rates} path={ALLOWLIST_PATH}"
    )
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
