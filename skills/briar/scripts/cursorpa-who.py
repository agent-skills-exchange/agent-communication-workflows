#!/usr/bin/env python3
"""cursorpa-who — who has chatted with Briar (local messages.db).

Default: chats with any message activity (inbound or outbound), newest first.
Examples:
  briar who
  briar who --limit 30
  briar who --all
  briar who --inbound   # only people who messaged Briar
  briar who --days 7
  briar who --synopsis
  briar who --synopsis ExampleContact
  briar who ExampleContact --synopsis
  briar who --json
  briar who --wa          # WhatsApp-friendly cards (no wide table)
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

# Required trusted private source profile; no private data/identity defaults.
from briar_whatsapp_site import MESSAGE_DB as DB, READER_ALLOWLIST as ALLOWLIST, READER_BOT as BOT




def load_tiers() -> Dict[str, str]:
    """Map phone user-part / full jid → trust tier."""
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
            if not jid:
                continue
            out[jid] = tier
            out[jid.split("@", 1)[0]] = tier
    return out


def load_names() -> Dict[str, str]:
    """Allowlist display names by jid / phone user-part."""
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


def tier_for(jid: str, tiers: Dict[str, str]) -> str:
    if jid.endswith("@g.us"):
        return "groups"
    if jid in tiers:
        return tiers[jid]
    user = jid.split("@", 1)[0]
    if user in tiers:
        return tiers[user]
    return "unknown"


def phone_display(jid: str) -> str:
    user = jid.split("@", 1)[0]
    if jid.endswith("@g.us"):
        return "group"
    if user.isdigit() and len(user) >= 10:
        if user.startswith("44"):
            return f"+{user}"
        return user
    return user


def open_db() -> sqlite3.Connection:
    if not DB.is_file():
        raise SystemExit(f"messages.db not found: {DB}")
    con = sqlite3.connect(str(DB))
    con.row_factory = sqlite3.Row
    return con


def fetch_rows(
    con: sqlite3.Connection,
    *,
    limit: int,
    days: Optional[int],
    active_only: bool,
    inbound_only: bool,
) -> List[Dict[str, Any]]:
    clauses = [
        "c.jid NOT LIKE '0@%'",
        "c.jid != ?",
    ]
    params: List[Any] = [f"{BOT}@s.whatsapp.net"]
    if days is not None and days > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        clauses.append("c.last_message_time >= ?")
        params.append(cutoff.isoformat())
    where = " AND ".join(clauses)
    sql = f"""
    SELECT
      c.jid AS jid,
      COALESCE(NULLIF(TRIM(c.name), ''), '') AS name,
      c.last_message_time AS last_message_time,
      (SELECT COUNT(*) FROM messages m
         WHERE m.chat_jid = c.jid AND m.is_from_me = 0
           AND m.deleted_at IS NULL) AS inbound,
      (SELECT COUNT(*) FROM messages m
         WHERE m.chat_jid = c.jid AND m.is_from_me = 1
           AND m.deleted_at IS NULL) AS outbound,
      (SELECT substr(COALESCE(m.content, ''), 1, 60) FROM messages m
         WHERE m.chat_jid = c.jid AND m.deleted_at IS NULL
         ORDER BY m.timestamp DESC LIMIT 1) AS last_excerpt,
      (SELECT m.media_type FROM messages m
         WHERE m.chat_jid = c.jid AND m.deleted_at IS NULL
         ORDER BY m.timestamp DESC LIMIT 1) AS last_media
    FROM chats c
    WHERE {where}
    ORDER BY c.last_message_time DESC
    """
    rows = [dict(r) for r in con.execute(sql, params)]
    if inbound_only:
        rows = [r for r in rows if int(r["inbound"] or 0) > 0]
    elif active_only:
        rows = [
            r
            for r in rows
            if int(r["inbound"] or 0) > 0 or int(r["outbound"] or 0) > 0
        ]
    return rows[:limit]


def fetch_messages(
    con: sqlite3.Connection, jid: str, *, limit: int
) -> List[Dict[str, Any]]:
    sql = """
    SELECT timestamp, is_from_me, content, media_type
    FROM messages
    WHERE chat_jid = ? AND deleted_at IS NULL
    ORDER BY timestamp DESC
    LIMIT ?
    """
    rows = [dict(r) for r in con.execute(sql, (jid, limit))]
    rows.reverse()  # chronological
    return rows


def msg_bit(m: Dict[str, Any]) -> str:
    text = (m.get("content") or "").replace("\n", " ").strip()
    text = re.sub(r"\s+", " ", text)
    media = (m.get("media_type") or "").strip()
    if text:
        return text
    if media:
        return f"[{media}]"
    return ""


def one_line_synopsis(msgs: Sequence[Dict[str, Any]], *, max_len: int = 110) -> str:
    """Extractive one-liner from recent inbound (fallback outbound)."""
    inbound = [msg_bit(m) for m in msgs if not m.get("is_from_me")]
    inbound = [b for b in inbound if b]
    outbound = [msg_bit(m) for m in msgs if m.get("is_from_me")]
    outbound = [b for b in outbound if b]

    parts: List[str] = []
    seen: set[str] = set()

    def add(src: Sequence[str], n: int) -> None:
        # prefer last few distinct
        for bit in src[-n:]:
            key = bit[:48].lower()
            if key in seen:
                continue
            seen.add(key)
            parts.append(bit if len(bit) <= 70 else bit[:67] + "…")

    if inbound:
        add(inbound, 3)
        label = "them"
    elif outbound:
        add(outbound, 2)
        label = "us→"
    else:
        return "(no text yet)"

    body = " · ".join(parts)
    if len(body) > max_len:
        body = body[: max_len - 1] + "…"
    if label == "us→":
        return f"outbound only: {body}"
    return body


def detail_synopsis(msgs: Sequence[Dict[str, Any]]) -> List[str]:
    """Multi-line chronological digest."""
    lines: List[str] = []
    for m in msgs:
        bit = msg_bit(m)
        if not bit:
            continue
        when = str(m.get("timestamp") or "")[:16].replace("T", " ")
        who = "Briar" if m.get("is_from_me") else "them"
        if len(bit) > 100:
            bit = bit[:97] + "…"
        lines.append(f"  {when}  {who}: {bit}")
    if not lines:
        return ["  (no text/media labels in window)"]
    # Cap detail length
    if len(lines) > 24:
        head, tail = lines[:8], lines[-12:]
        return head + [f"  … ({len(lines) - 20} older omitted) …"] + tail
    return lines


def format_last(ts: Any, media: Any, excerpt: Any) -> str:
    when = str(ts or "")[:16].replace("T", " ")
    bit = (excerpt or "").replace("\n", " ").strip()
    if not bit and media:
        bit = f"[{media}]"
    if len(bit) > 40:
        bit = bit[:37] + "…"
    return f"{when}  {bit}".rstrip()


def format_last_wa(ts: Any, media: Any, excerpt: Any, *, max_len: int = 72) -> str:
    """Shorter last-line for WhatsApp cards (mobile wrap-friendly)."""
    when = str(ts or "")[:16].replace("T", " ")
    bit = (excerpt or "").replace("\n", " ").strip()
    if not bit and media:
        bit = f"[{media}]"
    if len(bit) > max_len:
        bit = bit[: max_len - 1] + "…"
    if when and bit:
        return f"{when} · {bit}"
    return when or bit


def format_wa_cards(records: Sequence[Dict[str, Any]], *, synopsis_on: bool) -> str:
    """One card per chat — readable on WhatsApp (wide ASCII tables wrap badly)."""
    lines: List[str] = ["*briar who*", ""]
    for i, r in enumerate(records):
        lines.append(f"*{r['name']}* · {r['trust']}")
        lines.append(f"{r['phone']}")
        lines.append(f"Recv {r['inbound']} · Sent {r['outbound']}")
        last = format_last_wa(
            r.get("last_message_time"),
            r.get("last_media"),
            r.get("last_excerpt"),
        )
        if last:
            lines.append(last)
        if synopsis_on and r.get("synopsis"):
            lines.append(f"↳ {r['synopsis']}")
        if i < len(records) - 1:
            lines.append("")
    lines.append("")
    lines.append(f"_{len(records)} chat(s) · Recv=from them · Sent=from Briar_")
    return "\n".join(lines)


def match_filter(rows: List[Dict[str, Any]], needle: str) -> List[Dict[str, Any]]:
    n = needle.strip().lower()
    digits = re.sub(r"\D", "", needle)
    hit: List[Dict[str, Any]] = []
    for r in rows:
        name = (r.get("name") or "").lower()
        jid = (r.get("jid") or "").lower()
        phone = phone_display(r["jid"]).lower()
        if n and (n in name or n in jid or n in phone):
            hit.append(r)
            continue
        if digits and len(digits) >= 6 and digits in re.sub(r"\D", "", phone):
            hit.append(r)
    return hit


def build_chat_records(
    con: sqlite3.Connection,
    rows: List[Dict[str, Any]],
    tiers: Dict[str, str],
    *,
    names: Optional[Dict[str, str]] = None,
    synopsis: bool,
    msg_window: int,
) -> List[Dict[str, Any]]:
    names = names or {}
    out: List[Dict[str, Any]] = []
    for r in rows:
        jid = r["jid"]
        user = jid.split("@", 1)[0]
        name = (
            r["name"]
            or names.get(jid)
            or names.get(user)
            or phone_display(jid)
        )
        rec: Dict[str, Any] = {
            "name": name,
            "phone": phone_display(jid),
            "jid": jid,
            "trust": tier_for(jid, tiers),
            "inbound": int(r["inbound"] or 0),
            "outbound": int(r["outbound"] or 0),
            "last_message_time": r["last_message_time"],
            "last_excerpt": r["last_excerpt"] or "",
            "last_media": r["last_media"] or "",
        }
        if synopsis:
            msgs = fetch_messages(con, jid, limit=msg_window)
            rec["synopsis"] = one_line_synopsis(msgs)
            rec["detail"] = detail_synopsis(msgs)
            rec["msg_window"] = msg_window
        out.append(rec)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="briar who",
        description="List who has chatted with Briar (local bridge DB).",
    )
    ap.add_argument(
        "who",
        nargs="?",
        default=None,
        help="Optional name/phone filter (with --synopsis → detail view)",
    )
    ap.add_argument(
        "--all",
        action="store_true",
        help="Include chats with no messages (empty shells)",
    )
    ap.add_argument(
        "--inbound",
        action="store_true",
        help="Only chats where they messaged Briar (inbound>0)",
    )
    ap.add_argument(
        "--limit",
        type=int,
        default=25,
        help="Max rows (default 25)",
    )
    ap.add_argument(
        "--days",
        type=int,
        default=None,
        help="Only chats with last activity within N days",
    )
    ap.add_argument(
        "--synopsis",
        "-s",
        nargs="?",
        const="",
        default=None,
        help="Add synopsis (optional NAME after flag). Detail if a person is selected.",
    )
    ap.add_argument(
        "--window",
        type=int,
        default=40,
        help="Messages scanned for synopsis (default 40)",
    )
    ap.add_argument(
        "--json",
        action="store_true",
        help="Machine-readable JSON",
    )
    ap.add_argument(
        "--wa",
        action="store_true",
        help="WhatsApp-friendly card layout (use when pasting to chat)",
    )
    args = ap.parse_args()

    # Allow: --synopsis ExampleContact  OR  ExampleContact --synopsis
    person = args.who
    synopsis_on = args.synopsis is not None
    if isinstance(args.synopsis, str) and args.synopsis.strip():
        person = args.synopsis.strip()
        synopsis_on = True

    tiers = load_tiers()
    names = load_names()
    con = open_db()
    try:
        # When filtering to one person, widen pool so --all isn't required
        active_only = not args.all and not args.inbound
        inbound_only = bool(args.inbound)
        fetch_limit = max(1, args.limit)
        if person:
            fetch_limit = max(fetch_limit, 200)
            # Prefer finding them even with 0 activity when named
            active_only = False
            inbound_only = False

        rows = fetch_rows(
            con,
            limit=fetch_limit,
            days=args.days,
            active_only=active_only,
            inbound_only=inbound_only,
        )
        if person:
            rows = match_filter(rows, person)
            if not rows:
                print(f"No chat matching {person!r}.")
                return 1
            # Named lookup → detail synopsis by default
            synopsis_on = True

        records = build_chat_records(
            con,
            rows[: max(1, args.limit)] if not person else rows,
            tiers,
            names=names,
            synopsis=synopsis_on,
            msg_window=max(5, args.window),
        )
    finally:
        con.close()

    if args.json:
        json.dump(records, sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
        return 0

    if not records:
        print("No matching chats.")
        return 0

    if args.wa and not (bool(person) and synopsis_on):
        sys.stdout.write(format_wa_cards(records, synopsis_on=synopsis_on))
        sys.stdout.write("\n")
        return 0

    detail_mode = bool(person) and synopsis_on

    if detail_mode:
        for r in records:
            print(
                f"{r['name']}  {r['phone']}  trust={r['trust']}  "
                f"recv={r['inbound']} sent={r['outbound']}"
            )
            print(f"Synopsis: {r.get('synopsis') or '(none)'}")
            print(f"Recent (last ~{r.get('msg_window', args.window)} msgs):")
            for line in r.get("detail") or []:
                print(line)
            print()
        return 0

    w_name = max(4, max(len(r["name"]) for r in records), len("Name"))
    w_phone = max(5, max(len(r["phone"]) for r in records), len("Phone"))
    w_trust = max(5, max(len(r["trust"]) for r in records), len("Trust"))
    hdr = (
        f"{'Name':<{w_name}}  {'Phone':<{w_phone}}  {'Trust':<{w_trust}}  "
        f"{'Recv':>4} {'Sent':>4}  Last"
    )
    print(hdr)
    print("-" * len(hdr))
    for r in records:
        print(
            f"{r['name']:<{w_name}}  {r['phone']:<{w_phone}}  "
            f"{r['trust']:<{w_trust}}  {r['inbound']:>4} {r['outbound']:>4}  "
            f"{format_last(r['last_message_time'], r['last_media'], r['last_excerpt'])}"
        )
        if synopsis_on:
            print(f"  └─ {r.get('synopsis') or '(none)'}")
    tip = "Recv=from them · Sent=from Briar; default: any traffic; --inbound for Recv>0 only"
    if synopsis_on:
        tip += "; name + --synopsis for detail"
    print(f"\n{len(records)} chat(s)  ({tip})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
