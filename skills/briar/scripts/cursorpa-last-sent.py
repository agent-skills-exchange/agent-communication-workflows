#!/usr/bin/env python3
"""cursorpa-last-sent — show / replay the last CursorPA outbound to someone.

Examples:
  cursorpa last-sent ExampleContact
  cursorpa last-sent ExampleContact --to-me          # resend that payload to Alex
  cursorpa last-sent 15550000008 --json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from briar_bridge_http import open_bridge, read_bridge_token

# Required trusted private source profile; no private data/identity defaults.
from briar_whatsapp_site import MESSAGE_DB as DB, READER_ALLOWLIST as ALLOWLIST, REPLAY_TOKEN_FILE as TOKEN, REPLAY_OUTBOX as OUTBOX, REPLAY_STORE as STORE, REPLAY_PRINCIPAL as ALEX

BRIDGE = "http://127.0.0.1:18080"






def load_names() -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not ALLOWLIST.is_file():
        return out
    try:
        data = json.loads(ALLOWLIST.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return out
    for tier in ("admin", "family", "friends", "work", "known"):
        for row in data.get(tier) or []:
            jid = str(row.get("jid") or "").strip()
            name = str(row.get("name") or "").strip()
            if not jid or not name:
                continue
            out[jid] = name
            out[jid.split("@", 1)[0]] = name
    return out


def phone_display(jid: str) -> str:
    user = jid.split("@", 1)[0]
    if user.isdigit() and user.startswith("44") and len(user) >= 12:
        return f"+{user}"
    if user.isdigit():
        return user if user.startswith("+") else user
    return user


def open_db() -> sqlite3.Connection:
    con = sqlite3.connect(str(DB))
    con.row_factory = sqlite3.Row
    return con


def match_chats(con: sqlite3.Connection, needle: str) -> List[Dict[str, Any]]:
    names = load_names()
    n = needle.strip().lower()
    digits = re.sub(r"\D", "", needle)
    rows = con.execute(
        "SELECT jid, name FROM chats ORDER BY last_message_time DESC"
    ).fetchall()
    hit: List[Dict[str, Any]] = []
    for r in rows:
        jid = r["jid"] or ""
        user = jid.split("@", 1)[0]
        name = (r["name"] or names.get(jid) or names.get(user) or "").strip()
        phone = phone_display(jid).lower()
        if n and (
            n in name.lower()
            or n in jid.lower()
            or n in phone
            or n in user
        ):
            hit.append({"jid": jid, "name": name or phone_display(jid)})
            continue
        if digits and len(digits) >= 6 and digits in re.sub(r"\D", "", phone):
            hit.append({"jid": jid, "name": name or phone_display(jid)})
    return hit


def last_outbound(con: sqlite3.Connection, jid: str) -> Optional[Dict[str, Any]]:
    row = con.execute(
        """
        SELECT id, timestamp, content, media_type, filename, url
        FROM messages
        WHERE chat_jid = ? AND is_from_me = 1
        ORDER BY timestamp DESC
        LIMIT 1
        """,
        (jid,),
    ).fetchone()
    if not row:
        return None
    return dict(row)


def resolve_media(rec: Dict[str, Any], chat_jid: str) -> Optional[Path]:
    """Best-effort local path for outbound media (outbox filename or store)."""
    filename = (rec.get("filename") or "").strip()
    media = (rec.get("media_type") or "").strip()
    if not filename and not media:
        return None
    candidates: List[Path] = []
    if filename:
        candidates.append(OUTBOX / filename)
        candidates.append(STORE / chat_jid / filename)
        # bare basename variants
        candidates.append(OUTBOX / Path(filename).name)
    # newest outbox match by basename stem
    if filename:
        stem = Path(filename).stem
        for p in sorted(OUTBOX.glob(f"{stem}.*"), reverse=True):
            candidates.append(p)
    for p in candidates:
        if p.is_file() and p.stat().st_size > 0:
            return p
    return None


def bridge_send(*, recipient: str, message: str = "", media_path: Optional[str] = None) -> str:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import briar_leases as leases

    lease_owner_token = os.environ.get("BRIAR_OWNER_TOKEN") or ""
    lease_token_file = os.environ.get("BRIAR_LEASE_TOKEN_FILE") or ""
    if not lease_owner_token and lease_token_file:
        sidecar = Path(lease_token_file)
        mode = sidecar.stat().st_mode & 0o777
        if mode != 0o600 or sidecar.stat().st_uid != os.getuid():
            raise SystemExit("refused: lease token sidecar must be owner-only mode 0600")
        lease_owner_token = sidecar.read_text(encoding="utf-8").strip()
    leases.assert_may_send(recipient, owner_token=lease_owner_token)
    token = read_bridge_token(TOKEN)
    body: Dict[str, Any] = {"recipient": recipient}
    if lease_owner_token:
        body["lease_owner_token"] = lease_owner_token
    if message is not None:
        body["message"] = message
    if media_path:
        body["media_path"] = media_path
        body.setdefault("message", "")
    req = urllib.request.Request(
        f"{BRIDGE}/api/send",
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with open_bridge(req, timeout=120) as resp:
        return resp.read().decode()


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="cursorpa-last-sent",
        description="Show or replay the last CursorPA outbound to someone.",
    )
    ap.add_argument("who", help="Name or phone filter (allowlist / chats)")
    ap.add_argument(
        "--to-me",
        action="store_true",
        help="Resend that last outbound payload to Alex (admin)",
    )
    ap.add_argument("--json", action="store_true", help="Machine-readable JSON")
    args = ap.parse_args()

    if not DB.is_file():
        print(f"No messages DB at {DB}", file=sys.stderr)
        return 1

    con = open_db()
    try:
        chats = match_chats(con, args.who)
        if not chats:
            print(f"No chat matching {args.who!r}.", file=sys.stderr)
            return 1
        if len(chats) > 1:
            # prefer exact-ish name match; else list
            exact = [
                c
                for c in chats
                if args.who.strip().lower() in (c["name"] or "").lower()
            ]
            if len(exact) == 1:
                chats = exact
            else:
                print("Ambiguous — matches:", file=sys.stderr)
                for c in chats[:10]:
                    print(f"  {c['name']}  {c['jid']}", file=sys.stderr)
                return 2
        chat = chats[0]
        rec = last_outbound(con, chat["jid"])
    finally:
        con.close()

    if not rec:
        print(f"No outbound messages to {chat['name']}.", file=sys.stderr)
        return 1

    media_path = resolve_media(rec, chat["jid"])
    payload = {
        "name": chat["name"],
        "jid": chat["jid"],
        "phone": phone_display(chat["jid"]),
        "message_id": rec.get("id"),
        "timestamp": rec.get("timestamp"),
        "media_type": rec.get("media_type") or "",
        "filename": rec.get("filename") or "",
        "content": rec.get("content") or "",
        "media_path": str(media_path) if media_path else None,
    }

    if args.json and not args.to_me:
        json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
        return 0

    if not args.to_me:
        print(f"Last sent → {payload['name']}  ({payload['phone']})")
        print(f"When: {payload['timestamp']}")
        if payload["media_type"]:
            print(f"Media: {payload['media_type']}  {payload['filename']}")
            print(f"Local: {payload['media_path'] or '(not found on disk)'}")
        if payload["content"]:
            print("Text:")
            print(payload["content"])
        elif not payload["media_type"]:
            print("(empty)")
        return 0

    # Replay to Alex ONLY — never re-blast the original recipient (SOUL §9).
    note = (
        f"Replay — last CursorPA outbound to {payload['name']} "
        f"({payload['timestamp']})"
    )
    if media_path:
        # caption then media (bridge may ignore caption with media — send text first)
        print(bridge_send(recipient=ALEX, message=note + "\n\nCursorPA"))
        print(
            bridge_send(
                recipient=ALEX,
                message="",
                media_path=str(media_path),
            )
        )
    else:
        body = note + "\n\n"
        if payload["content"]:
            body += payload["content"]
        else:
            body += "(no text; media file not found locally)"
        body += "\n\nCursorPA"
        print(bridge_send(recipient=ALEX, message=body))
    print(
        f"Replayed last outbound to {payload['name']} → Alex "
        f"({payload['media_type'] or 'text'})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
