#!/usr/bin/env python3
"""Briar allowlist list status / gated move (Alex 2026-07-30).

Only the principal may authorise moving people between tiers. ``move`` is
unavailable until the verified authority path is integrated; no CLI flag grants approval.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Required trusted private source profile; no public host-policy defaults.
from briar_whatsapp_site import LIST_ALLOWLIST as ALLOWLIST, LIST_ALLOWLIST_LOCK as LOCK

PEOPLE_TIERS = ("admin", "family", "friends", "work", "known", "tester")


def _load() -> Dict[str, Any]:
    return json.loads(ALLOWLIST.read_text())


def _save(data: Dict[str, Any]) -> None:
    fd, raw_path = tempfile.mkstemp(
        prefix=ALLOWLIST.name + ".", suffix=".tmp", dir=str(ALLOWLIST.parent)
    )
    tmp = Path(raw_path)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, ALLOWLIST)
    finally:
        tmp.unlink(missing_ok=True)


def jid_key(jid: str) -> str:
    return (jid or "").strip().lower().split("@", 1)[0].split(":", 1)[0]


def find_membership(data: Dict[str, Any], jid: str) -> List[Tuple[str, Dict[str, Any]]]:
    key = jid_key(jid)
    found: List[Tuple[str, Dict[str, Any]]] = []
    for tier in PEOPLE_TIERS:
        for row in data.get(tier) or []:
            if not isinstance(row, dict):
                continue
            if jid_key(str(row.get("jid") or "")) == key:
                found.append((tier, row))
    return found


def cmd_status(args: argparse.Namespace) -> int:
    data = _load()
    if args.jid:
        hits = find_membership(data, args.jid)
        print(
            json.dumps(
                {
                    "jid": args.jid.strip(),
                    "key": jid_key(args.jid),
                    "memberships": [
                        {"tier": t, "row": r} for t, r in hits
                    ],
                    "tier": hits[0][0] if hits else "unknown",
                },
                indent=2,
            )
        )
        return 0
    out = {t: data.get(t) or [] for t in PEOPLE_TIERS}
    out["version"] = data.get("version")
    print(json.dumps(out, indent=2))
    return 0


def cmd_move(args: argparse.Namespace) -> int:
    print(
        "refused: tier changes require a verified authority path; "
        "unavailable in this source candidate",
        file=sys.stderr,
    )
    return 2


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("status", help="Show tier membership")
    p.add_argument("--jid", default="")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("move", help="Move JID to a tier (Alex-gated)")
    p.add_argument("--jid", required=True)
    p.add_argument("--to", required=True, choices=list(PEOPLE_TIERS))
    p.add_argument("--name", default="")
    p.add_argument("--notes", default="")
    p.set_defaults(func=cmd_move)

    args = ap.parse_args()
    if args.cmd == "move":
        LOCK.parent.mkdir(parents=True, exist_ok=True)
        with LOCK.open("a+", encoding="utf-8") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            return int(args.func(args))
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
