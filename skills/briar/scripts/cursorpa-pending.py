#!/usr/bin/env python3
"""CursorPA pending wake queue — durable inbox work orders.

Used by webhook-wake-server (enqueue) and cursorpa CLI / inbox-agent-watch
(list, catchup re-emit, ack).
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

# Mandatory trusted private source; no public host, identity or voice defaults.
from briar_whatsapp_site import PENDING_SHARE as SHARE, PENDING_STATE as PENDING, MESSAGE_DB as DB, PENDING_ALLOWLIST as ALLOWLIST, PENDING_BOT as BOT, PENDING_VOICE_GUIDANCE





# Lease helpers live alongside this script.
sys.path.insert(0, str(Path(__file__).resolve().parent))


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _owner_fingerprint(owner_token: str) -> str:
    """Stable non-secret identity for one watch ownership generation."""
    token = (owner_token or "").strip()
    if not token:
        return ""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _lock_load() -> Dict[str, Any]:
    SHARE.mkdir(parents=True, exist_ok=True)
    if not PENDING.is_file():
        PENDING.write_text("{}\n", encoding="utf-8")
    # open r+ for lock+read+write
    f = PENDING.open("r+", encoding="utf-8")
    fcntl.flock(f.fileno(), fcntl.LOCK_EX)
    try:
        raw = f.read().strip() or "{}"
        data = json.loads(raw)
        if not isinstance(data, dict):
            data = {}
    except json.JSONDecodeError:
        data = {}
    return {"_f": f, "data": data}


def _lock_save(handle: Dict[str, Any]) -> None:
    f = handle["_f"]
    data = handle["data"]
    f.seek(0)
    f.truncate()
    json.dump(data, f, indent=2, ensure_ascii=False)
    f.write("\n")
    f.flush()
    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    f.close()


def enqueue_with_status(wake: Dict[str, Any]) -> tuple[str, bool]:
    """Durably add a wake once. Return ``(message_key, was_new)``."""
    mid = str(wake.get("messageId") or "").strip()
    chat = str(wake.get("chatJID") or "").strip()
    key = mid or f"{chat}:{wake.get('excerpt', '')[:40]}:{int(time.time())}"
    h = _lock_load()
    try:
        cur = h["data"].get(key) or {}
        if cur:
            return key, False
        now = _now()
        # A webhook wake is emitted directly to the owning watch's journal
        # before enqueue(). Mark that ownership generation as delivered so the
        # periodic recovery sweep does not print the same message every 90s.
        # A newly armed watch gets a new capability and may receive it once.
        direct_owner = _owner_fingerprint(
            str(wake.get("lease_owner_token") or "")
        )
        h["data"][key] = {
            "key": key,
            "wake": wake,
            "enqueued_at": cur.get("enqueued_at") or now,
            "last_emitted_at": now,
            "emit_count": int(cur.get("emit_count") or 0) + 1,
            "last_delivered_owner": (
                direct_owner or cur.get("last_delivered_owner") or ""
            ),
            "acked_at": None,
        }
    finally:
        _lock_save(h)
    return key, True


def enqueue(wake: Dict[str, Any]) -> str:
    """Durably add a wake once. Returns its message key."""
    key, _ = enqueue_with_status(wake)
    return key


def ack(key_or_mid: str) -> bool:
    needle = key_or_mid.strip()
    h = _lock_load()
    try:
        found = False
        for k, row in list(h["data"].items()):
            wake = row.get("wake") or {}
            mid = str(wake.get("messageId") or "")
            if k == needle or mid == needle:
                row["acked_at"] = _now()
                h["data"][k] = row
                found = True
        return found
    finally:
        _lock_save(h)


def list_pending(*, include_acked: bool = False) -> List[Dict[str, Any]]:
    h = _lock_load()
    try:
        rows = list(h["data"].values())
    finally:
        _lock_save(h)
    if not include_acked:
        rows = [r for r in rows if not r.get("acked_at")]
    rows.sort(key=lambda r: r.get("enqueued_at") or "")
    return rows


def emit_line(wake: Dict[str, Any]) -> None:
    print(
        "AGENT_LOOP_WAKE_cursorpa_inbox " + json.dumps(wake, ensure_ascii=False),
        flush=True,
    )


def catchup_emit(
    *,
    min_age_s: int = 90,
    min_reemit_s: int = 120,
    max_emits: int = 12,
    focus_jids: Optional[List[str]] = None,
    owner_token: Optional[str] = None,
    force_reemit: bool = False,
) -> int:
    """Re-print pending wakes so Cursor notify can fire again. Returns count.

    Fail closed: requires focus JIDs + owner token. Authorization is resolved
    from the *live* lease at emit time (not the wake's stamped owner), so
    reclaim/steal can pick up queued work. Bare ``briar catchup`` must not
    broadcast another owner's wakes.
    """
    import briar_leases as leases

    focus_keys = None
    if focus_jids:
        focus_keys = {leases.jid_key(j) for j in focus_jids if j}
    elif os.environ.get("BRIAR_WATCH_FOCUS_JIDS"):
        focus_keys = {
            leases.jid_key(x.strip())
            for x in os.environ["BRIAR_WATCH_FOCUS_JIDS"].split(",")
            if x.strip()
        }
    owner_token = owner_token or os.environ.get("BRIAR_OWNER_TOKEN") or ""
    if not focus_keys or not owner_token:
        raise SystemExit(
            "refused: pending emit requires focus JIDs + owner token "
            "(--focus-jids/--owner-token or BRIAR_WATCH_FOCUS_JIDS + "
            "BRIAR_OWNER_TOKEN). Use 'briar pending list' for a non-waking view."
        )
    owner_fp = _owner_fingerprint(owner_token)

    now = time.time()
    h = _lock_load()
    emitted = 0
    try:
        for k, row in list(h["data"].items()):
            if row.get("acked_at"):
                continue
            wake = row.get("wake") or {}
            # Alex 2026-07-30: never re-emit group monitor-only (no @Briar).
            # Converse address/reply wakes carry group_converse=true.
            if wake.get("trust") == "groups" and not (
                wake.get("group_command") or wake.get("group_converse")
            ):
                row["acked_at"] = _now()
                h["data"][k] = row
                continue

            chat = str(wake.get("chatJID") or "")
            if leases.jid_key(chat) not in focus_keys:
                continue
            # Live lease ownership at delivery time (handoff-safe).
            try:
                ok, live = leases.caller_is_owner(chat, owner_token=owner_token)
            except Exception:
                continue
            if not ok or not live or not live.get("live"):
                continue
            # One delivery per ownership generation. The webhook's original
            # journal line counts as that delivery; a new watch token (re-arm)
            # can recover the pending item once. Explicit recovery can force
            # another emission without restoring the old 90-second spam loop.
            if (
                not force_reemit
                and str(row.get("last_delivered_owner") or "") == owner_fp
            ):
                continue

            enq = row.get("enqueued_at") or ""
            last = row.get("last_emitted_at") or enq
            emit_count = int(row.get("emit_count") or 0)
            if emit_count >= max_emits:
                continue

            def parse_ts(s: str) -> float:
                try:
                    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(
                        tzinfo=timezone.utc
                    ).timestamp()
                except Exception:
                    return 0.0

            age = now - parse_ts(enq)
            since_emit = now - parse_ts(last)
            # First catchup after min_age; later re-emits after min_reemit
            if emit_count <= 1 and age < min_age_s:
                continue
            if emit_count > 1 and since_emit < min_reemit_s:
                continue
            emit_line(wake)
            row["last_emitted_at"] = _now()
            row["emit_count"] = emit_count + 1
            row["catchup"] = True
            row["last_delivered_owner"] = owner_fp
            h["data"][k] = row
            emitted += 1
    finally:
        _lock_save(h)
    return emitted


def _seen_in_wake_log() -> set[str]:
    log = SHARE / "webhook-wake.log"
    seen: set[str] = set()
    if not log.is_file():
        return seen
    try:
        # Tail ~2MB max
        data = log.read_bytes()
        if len(data) > 2_000_000:
            data = data[-2_000_000:]
        for line in data.decode("utf-8", errors="replace").splitlines():
            if "messageId" not in line:
                continue
            try:
                # AGENT_LOOP_WAKE_… {json}
                i = line.find("{")
                if i < 0:
                    continue
                obj = json.loads(line[i:])
                mid = str(obj.get("messageId") or "")
                if mid:
                    seen.add(mid)
            except Exception:
                continue
    except Exception:
        pass
    return seen


def seed_from_db(*, minutes: int = 30) -> int:
    """Enqueue recent inbound DMs missing from pending AND wake log."""
    if not DB.is_file() or not ALLOWLIST.is_file():
        return 0
    cfg = json.loads(ALLOWLIST.read_text(encoding="utf-8"))
    names: Dict[str, str] = {}
    tier_of: Dict[str, str] = {}
    for tier in ("admin", "family", "friends", "work", "known"):
        for row in cfg.get(tier) or []:
            jid = str(row.get("jid") or "")
            user = jid.split("@", 1)[0]
            tier_of[user] = tier
            tier_of[jid] = tier
            names[user] = str(row.get("name") or user)
            names[jid] = names[user]

    cutoff = time.time() - minutes * 60
    con = sqlite3.connect(str(DB))
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            """
            SELECT id, chat_jid, sender, content, media_type, timestamp, is_from_me
            FROM messages
            WHERE is_from_me = 0 AND deleted_at IS NULL
              AND chat_jid LIKE '%@s.whatsapp.net'
            ORDER BY timestamp DESC
            LIMIT 200
            """
        ).fetchall()
    finally:
        con.close()

    # load already pending/acked + wake-log messageIds (already notified once)
    h = _lock_load()
    known_ids = set()
    try:
        for k, row in h["data"].items():
            mid = str((row.get("wake") or {}).get("messageId") or "")
            known_ids.add(k)
            if mid:
                known_ids.add(mid)
            if row.get("acked_at") and mid:
                known_ids.add(mid)
    finally:
        _lock_save(h)
    known_ids |= _seen_in_wake_log()

    added = 0
    for r in rows:
        mid = str(r["id"] or "")
        if not mid or mid in known_ids:
            continue
        # rough time parse
        ts = str(r["timestamp"] or "")
        try:
            # 2026-07-28 17:47:42+01:00
            dt = datetime.fromisoformat(ts)
            if dt.timestamp() < cutoff:
                continue
        except Exception:
            pass
        chat = str(r["chat_jid"] or "")
        sender = str(r["sender"] or chat.split("@", 1)[0])
        user = sender.split("@", 1)[0]
        trust = tier_of.get(user) or tier_of.get(chat) or "unknown"
        if trust == "unknown":
            continue
        media = str(r["media_type"] or "")
        content = (r["content"] or "").strip()
        excerpt = content[:80] if content else (f"[{media}]" if media else "")
        name = names.get(user) or names.get(chat) or user
        wake = {
            "prompt": (
                f"CursorPA catchup (trust={trust}). Missed/queued inbound — "
                f"triage now. name={name}; chatJID={chat}; sender={sender}; "
                f"excerpt={excerpt!r}."
                + (
                    PENDING_VOICE_GUIDANCE
                    if media == "audio"
                    else ""
                )
            ),
            "trust": trust,
            "name": name,
            "chatJID": chat,
            "sender": sender,
            "eventType": "message",
            "excerpt": excerpt,
            "mediaType": media,
            "messageId": mid,
            "suppressed_since_last_wake": 0,
            "rate_limit_seconds": 0,
            "group_command": False,
            "catchup_seed": True,
        }
        enqueue(wake)
        added += 1
    return added


def main() -> int:
    ap = argparse.ArgumentParser(prog="cursorpa-pending")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="List pending wakes")
    p_list.add_argument("--all", action="store_true", help="Include acked")

    p_ack = sub.add_parser("ack", help="Mark wake handled")
    p_ack.add_argument("message_id", help="messageId or pending key")

    p_em = sub.add_parser("emit", help="Re-emit pending for Cursor notify")
    p_em.add_argument("--min-age", type=int, default=90)
    p_em.add_argument("--min-reemit", type=int, default=120)
    p_em.add_argument(
        "--focus-jids",
        default="",
        help="Comma-separated chat JIDs this watch owns",
    )
    p_em.add_argument("--owner-token", default="")
    p_em.add_argument(
        "--force-reemit",
        action="store_true",
        help="Explicitly re-emit even if this watch generation saw the wake",
    )

    p_seed = sub.add_parser("seed", help="Seed pending from recent DB inbound")
    p_seed.add_argument("--minutes", type=int, default=180)

    p_enq = sub.add_parser("enqueue-json", help="Enqueue wake JSON (stdin or arg)")
    p_enq.add_argument("json_str", nargs="?", default=None)
    p_enq.add_argument(
        "--status",
        action="store_true",
        help="Print JSON with key + whether the wake was newly enqueued",
    )

    args = ap.parse_args()
    if args.cmd == "list":
        rows = list_pending(include_acked=args.all)
        if not rows:
            print("No pending wakes.")
            return 0
        for r in rows:
            w = r.get("wake") or {}
            status = "acked" if r.get("acked_at") else "PENDING"
            print(
                f"{status}  {w.get('messageId') or r.get('key')}  "
                f"trust={w.get('trust')}  name={w.get('name')}  "
                f"excerpt={(w.get('excerpt') or '')[:50]!r}  "
                f"emits={r.get('emit_count')}  enq={r.get('enqueued_at')}"
            )
        print(f"\n{len(rows)} row(s)")
        return 0
    if args.cmd == "ack":
        ok = ack(args.message_id)
        print("acked" if ok else "not found", args.message_id)
        return 0 if ok else 1
    if args.cmd == "emit":
        focus = [x.strip() for x in (args.focus_jids or "").split(",") if x.strip()]
        n = catchup_emit(
            min_age_s=args.min_age,
            min_reemit_s=args.min_reemit,
            focus_jids=focus or None,
            owner_token=args.owner_token or None,
            force_reemit=bool(args.force_reemit),
        )
        print(f"cursorpa pending emit count={n}", file=sys.stderr)
        return 0
    if args.cmd == "seed":
        n = seed_from_db(minutes=args.minutes)
        print(f"seeded {n} from DB")
        return 0
    if args.cmd == "enqueue-json":
        raw = args.json_str or sys.stdin.read()
        wake = json.loads(raw)
        key, was_new = enqueue_with_status(wake)
        if args.status:
            print(json.dumps({"key": key, "new": was_new}))
        else:
            print(key)
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
