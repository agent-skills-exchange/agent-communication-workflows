#!/usr/bin/env python3
"""briar search — find messages in local Briar messages.db.

Examples:
  briar search ExampleContact table
  briar search ExampleContact "google doc"
  briar search --all navy
  briar search --days 14 ExampleProject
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
            if jid and name:
                out[jid] = name
                out[jid.split("@", 1)[0]] = name
    return out


def phone_display(jid: str) -> str:
    user = jid.split("@", 1)[0]
    if jid.endswith("@g.us"):
        return "group"
    if user.isdigit() and len(user) >= 10 and user.startswith("44"):
        return f"+{user}"
    return user


def open_db() -> sqlite3.Connection:
    if not DB.is_file():
        raise SystemExit(f"messages.db not found: {DB}")
    con = sqlite3.connect(str(DB))
    con.row_factory = sqlite3.Row
    return con


def list_chats(con: sqlite3.Connection) -> List[Dict[str, Any]]:
    sql = """
    SELECT jid, COALESCE(NULLIF(TRIM(name), ''), '') AS name, last_message_time
    FROM chats
    WHERE jid NOT LIKE '0@%' AND jid != ?
    ORDER BY last_message_time DESC
    """
    return [dict(r) for r in con.execute(sql, (f"{BOT}@s.whatsapp.net",))]


def match_chats(
    chats: Sequence[Dict[str, Any]], needle: str, names: Dict[str, str]
) -> List[Dict[str, Any]]:
    n = needle.strip().lower()
    digits = re.sub(r"\D", "", needle)
    hit: List[Dict[str, Any]] = []
    for c in chats:
        jid = c["jid"]
        user = jid.split("@", 1)[0]
        label = (c.get("name") or names.get(jid) or names.get(user) or "").lower()
        phone = phone_display(jid).lower()
        if n and (n in label or n in jid.lower() or n in phone):
            hit.append(c)
            continue
        if digits and len(digits) >= 6 and digits in re.sub(r"\D", "", phone):
            hit.append(c)
    return hit


def display_name(c: Dict[str, Any], names: Dict[str, str]) -> str:
    jid = c["jid"]
    user = jid.split("@", 1)[0]
    return c.get("name") or names.get(jid) or names.get(user) or phone_display(jid)


def search_messages(
    con: sqlite3.Connection,
    *,
    query: str,
    chat_jids: Optional[Sequence[str]],
    days: Optional[int],
    limit: int,
) -> List[Dict[str, Any]]:
    clauses = ["deleted_at IS NULL", "content IS NOT NULL", "TRIM(content) != ''"]
    params: List[Any] = []
    if chat_jids is not None:
        if not chat_jids:
            return []
        placeholders = ",".join("?" for _ in chat_jids)
        clauses.append(f"chat_jid IN ({placeholders})")
        params.extend(chat_jids)
    if days is not None and days > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        clauses.append("timestamp >= ?")
        params.append(cutoff.isoformat())
    clauses.append("LOWER(content) LIKE ?")
    params.append(f"%{query.lower()}%")
    where = " AND ".join(clauses)
    sql = f"""
    SELECT id, chat_jid, timestamp, is_from_me, content, media_type
    FROM messages
    WHERE {where}
    ORDER BY timestamp DESC
    LIMIT ?
    """
    params.append(limit)
    return [dict(r) for r in con.execute(sql, params)]


def clip(text: str, n: int = 140) -> str:
    t = re.sub(r"\s+", " ", (text or "").replace("\n", " ")).strip()
    return t if len(t) <= n else t[: n - 1] + "…"


def parse_args(argv: Optional[Sequence[str]] = None) -> Tuple[argparse.Namespace, str, Optional[str]]:
    ap = argparse.ArgumentParser(
        description="Search Briar local WhatsApp message history.",
        epilog="Examples: briar search ExampleContact table · briar search --all navy",
    )
    ap.add_argument(
        "terms",
        nargs="*",
        help="Optional contact, then query words (or just query with --all)",
    )
    ap.add_argument("--all", action="store_true", help="Search all chats")
    ap.add_argument("--days", type=int, default=90, help="Look-back window (default 90)")
    ap.add_argument("--limit", type=int, default=30, help="Max hits (default 30)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    terms = list(args.terms or [])
    contact: Optional[str] = None
    if args.all:
        query = " ".join(terms).strip()
    elif len(terms) >= 2:
        contact = terms[0]
        query = " ".join(terms[1:]).strip()
    elif len(terms) == 1:
        # Ambiguous single term: treat as query across allowlisted-active chats? Prefer fail closed.
        raise SystemExit(
            "Need a contact + query, or --all <query>.\n"
            "  briar search ExampleContact table\n"
            "  briar search --all navy"
        )
    else:
        ap.print_help()
        raise SystemExit(2)

    if not query:
        raise SystemExit("Empty query.")
    return args, query, contact


def main(argv: Optional[Sequence[str]] = None) -> int:
    args, query, contact = parse_args(argv)
    names = load_names()
    con = open_db()
    chats = list_chats(con)
    chat_jids: Optional[List[str]] = None
    label = "all chats"

    if contact:
        hits = match_chats(chats, contact, names)
        if not hits:
            print(f"No chat matched contact {contact!r}.", file=sys.stderr)
            return 2
        if len(hits) > 1:
            # Prefer exact allowlist / name equality
            exact = [
                h
                for h in hits
                if display_name(h, names).lower() == contact.strip().lower()
            ]
            if len(exact) == 1:
                hits = exact
            else:
                print(
                    f"Ambiguous contact {contact!r} — matches "
                    + ", ".join(display_name(h, names) for h in hits[:8]),
                    file=sys.stderr,
                )
                print("Ask with a clearer name (SOUL 4a).", file=sys.stderr)
                return 2
        chat_jids = [hits[0]["jid"]]
        label = display_name(hits[0], names)

    rows = search_messages(
        con,
        query=query,
        chat_jids=chat_jids,
        days=args.days if args.days > 0 else None,
        limit=max(1, args.limit),
    )
    con.close()

    # Attach display names
    name_by_jid = {
        c["jid"]: display_name(c, names) for c in chats
    }
    out_rows = []
    for r in rows:
        out_rows.append(
            {
                "when": str(r.get("timestamp") or "")[:19].replace("T", " "),
                "who": "Briar" if r.get("is_from_me") else "them",
                "chat": name_by_jid.get(r["chat_jid"], phone_display(r["chat_jid"])),
                "jid": r["chat_jid"],
                "id": r["id"],
                "text": clip(r.get("content") or "", 200),
                "media": r.get("media_type") or "",
            }
        )

    if args.json:
        print(
            json.dumps(
                {"query": query, "scope": label, "count": len(out_rows), "hits": out_rows},
                indent=2,
            )
        )
        return 0

    print(f"briar search · {label!r} · query={query!r} · {len(out_rows)} hit(s)")
    if not out_rows:
        print("(no matches)")
        return 0
    for h in out_rows:
        chat_bit = f" [{h['chat']}]" if args.all else ""
        print(f"  {h['when']}  {h['who']}{chat_bit}: {h['text']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
