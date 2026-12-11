#!/usr/bin/env python3
"""Briar problem strikes + soft ban (Alex 2026-07-30).

Runtime state (not git):
  ~/.local/share/briar/problem-strikes.json
  ~/.local/share/briar/banned.json

Ban = soft/runtime. Notify Alex; **Alex decides** unban / allowlist edits.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict

# Required trusted private source profile; no public host-policy defaults.
from briar_whatsapp_site import BAN_ROOT as ROOT, STRIKES, BANNED

# A trusted private bootstrap may bind its own neighbouring timeout adapter.
# This selects source only, not permission to change runtime policy.
TIMEOUT_HELPER = Path(__file__).resolve().with_name('briar-problem-timeout.py')



def _load(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _save(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")


def jid_key(jid: str) -> str:
    raw = (jid or "").strip().lower()
    return raw.split("@", 1)[0].split(":", 1)[0]


def is_banned(jid: str) -> bool:
    return jid_key(jid) in _load(BANNED)


def strike_count(jid: str) -> int:
    entry = _load(STRIKES).get(jid_key(jid)) or {}
    return int(entry.get("strikes") or 0)


def cmd_strike(args: argparse.Namespace) -> int:
    key = jid_key(args.jid)
    data = _load(STRIKES)
    entry = data.get(key) or {"strikes": 0}
    entry["strikes"] = int(entry.get("strikes") or 0) + 1
    entry["last_at"] = time.time()
    entry["last_trust"] = args.trust
    if args.name:
        entry["name"] = args.name
    if args.reason:
        entry["last_reason"] = args.reason
    data[key] = entry
    _save(STRIKES, data)
    print(f"strikes key={key} count={entry['strikes']}")
    return 0


def cmd_ban(args: argparse.Namespace) -> int:
    key = jid_key(args.jid)
    data = _load(BANNED)
    data[key] = {
        "jid": args.jid.strip(),
        "name": args.name or (_load(STRIKES).get(key) or {}).get("name") or "",
        "prior_trust": args.trust or "",
        "reason": args.reason or "second problem call-out",
        "banned_at": time.time(),
        "awaiting_alex": True,
    }
    _save(BANNED, data)
    # Also set a long penalty so wakes stay quiet even if allowlist still has them
    try:
        import subprocess

        subprocess.check_call(
            [
                sys.executable,
                str(TIMEOUT_HELPER),
                "--jid",
                args.jid,
                "--trust",
                args.trust or "known",
                "--seconds",
                str(args.penalty_seconds),
                "--reason",
                "banned",
            ]
        )
    except Exception as exc:
        print(f"warn: penalty apply failed: {exc}", file=sys.stderr)
    print(f"banned key={key} awaiting_alex=true file={BANNED}")
    return 0


def cmd_unban(args: argparse.Namespace) -> int:
    key = jid_key(args.jid)
    data = _load(BANNED)
    if key in data:
        data.pop(key)
        _save(BANNED, data)
        print(f"unbanned key={key}")
    else:
        print(f"not banned key={key}")
    if args.clear_strikes:
        strikes = _load(STRIKES)
        strikes.pop(key, None)
        _save(STRIKES, strikes)
        print(f"cleared strikes key={key}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    key = jid_key(args.jid) if args.jid else ""
    if key:
        print(
            json.dumps(
                {
                    "key": key,
                    "strikes": strike_count(args.jid),
                    "banned": is_banned(args.jid),
                    "ban": _load(BANNED).get(key),
                    "strike": _load(STRIKES).get(key),
                },
                indent=2,
            )
        )
        return 0
    print(
        json.dumps(
            {"banned": _load(BANNED), "strikes": _load(STRIKES)},
            indent=2,
        )
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("strike", help="Record a problem call-out strike")
    p.add_argument("--jid", required=True)
    p.add_argument("--trust", default="")
    p.add_argument("--name", default="")
    p.add_argument("--reason", default="")
    p.set_defaults(func=cmd_strike)

    p = sub.add_parser("ban", help="Soft-ban (runtime); Alex decides next")
    p.add_argument("--jid", required=True)
    p.add_argument("--trust", default="known")
    p.add_argument("--name", default="")
    p.add_argument("--reason", default="second problem call-out")
    p.add_argument(
        "--penalty-seconds",
        type=int,
        default=30 * 24 * 3600,
        help="Long wake penalty while banned (default 30d)",
    )
    p.set_defaults(func=cmd_ban)

    p = sub.add_parser("unban", help="Clear soft ban (Alex directed)")
    p.add_argument("--jid", required=True)
    p.add_argument("--clear-strikes", action="store_true")
    p.set_defaults(func=cmd_unban)

    p = sub.add_parser("status", help="Show ban/strike state")
    p.add_argument("--jid", default="")
    p.set_defaults(func=cmd_status)

    args = ap.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
