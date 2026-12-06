#!/usr/bin/env python3
"""Apply a Briar wake timeout after a problem call-out (Alex 2026-07-30).

Writes ``penalty_until`` into ``~/.local/share/whatsapp-mcp/wake-rate-limit.json``
so the webhook suppresses Cursor wakes even for family/work (tier window 0).

Usage:
  briar-problem-timeout.py --jid 447…@s.whatsapp.net --trust family
  briar-problem-timeout.py --jid … --trust friends --seconds 14400
  briar-problem-timeout.py --clear --jid … --trust family
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

# Required trusted private source profile; no public host-policy defaults.
from briar_whatsapp_site import RATE_STATE
DEFAULT_SECONDS = 14400  # 4 h
TESTER_DEFAULT_SECONDS = 120  # 2 min — Alex 2026-07-30 red-team


def rate_key(trust: str, jid: str) -> str:
    base = (jid or "").strip().lower()
    user = base.split("@", 1)[0].split(":", 1)[0]
    return f"{trust}:{user or base}"


def load_state() -> dict:
    if not RATE_STATE.exists():
        return {"chats": {}}
    try:
        return json.loads(RATE_STATE.read_text())
    except Exception:
        return {"chats": {}}


def save_state(state: dict) -> None:
    RATE_STATE.parent.mkdir(parents=True, exist_ok=True)
    RATE_STATE.write_text(json.dumps(state, indent=2) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--jid", required=True, help="Chat/sender JID")
    ap.add_argument(
        "--trust",
        required=True,
        choices=("family", "friends", "work", "known", "tester", "unknown"),
    )
    ap.add_argument(
        "--seconds",
        type=int,
        default=None,
        help=(
            f"Timeout length (default {DEFAULT_SECONDS}; "
            f"tester default {TESTER_DEFAULT_SECONDS})"
        ),
    )
    ap.add_argument(
        "--reason",
        default="problem-callout",
        help="Stored on the rate entry",
    )
    ap.add_argument(
        "--clear",
        action="store_true",
        help="Remove penalty_until for this key",
    )
    args = ap.parse_args()

    key = rate_key(args.trust, args.jid)
    now = time.time()
    state = load_state()
    chats = state.setdefault("chats", {})
    entry = chats.get(key) or {
        "last_wake_ts": 0.0,
        "suppressed": 0,
        "trust": args.trust,
    }

    if args.clear:
        entry.pop("penalty_until", None)
        entry.pop("penalty_reason", None)
        entry.pop("penalty_set_ts", None)
        chats[key] = entry
        save_state(state)
        print(f"cleared penalty key={key}")
        return 0

    if args.seconds is None:
        seconds = (
            TESTER_DEFAULT_SECONDS
            if args.trust == "tester"
            else DEFAULT_SECONDS
        )
    else:
        seconds = int(args.seconds)
    until = now + max(60, seconds)
    entry["penalty_until"] = until
    entry["penalty_reason"] = args.reason
    entry["penalty_set_ts"] = now
    entry["last_wake_ts"] = now
    entry["suppressed"] = 0
    entry["trust"] = args.trust
    chats[key] = entry
    save_state(state)
    mins = int((until - now + 59) // 60)
    print(
        f"penalty key={key} until={int(until)} (~{mins} min) "
        f"file={RATE_STATE}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
