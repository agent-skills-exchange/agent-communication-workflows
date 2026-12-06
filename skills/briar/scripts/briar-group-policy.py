#!/usr/bin/env python3
"""Manage Briar's explicit, fail-closed WhatsApp group post capability."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Tuple

# Required trusted private source profile; no public host-policy defaults.
from briar_whatsapp_site import GROUP_POLICY as POLICY, GROUP_POLICY_LOCK as LOCK



def load_policy() -> Dict[str, Any]:
    try:
        data = json.loads(POLICY.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"refused: group policy unavailable: {exc}") from exc
    if not isinstance(data.get("groups"), list):
        raise SystemExit("refused: group policy groups must be a list")
    return data


def resolve_group(data: Dict[str, Any], focus: str) -> Tuple[int, Dict[str, Any]]:
    wanted = focus.strip().lower()
    matches = []
    for index, row in enumerate(data["groups"]):
        if not isinstance(row, dict):
            continue
        jid = str(row.get("jid") or "").strip().lower()
        name = str(row.get("name") or "").strip().lower()
        if wanted in (jid, name):
            matches.append((index, row))
    if not matches:
        raise SystemExit(f"refused: group not observed: {focus}")
    if len(matches) != 1:
        raise SystemExit(f"refused: ambiguous group: {focus}")
    return matches[0]


def save_policy(data: Dict[str, Any]) -> None:
    POLICY.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_path = tempfile.mkstemp(
        prefix=POLICY.name + ".", suffix=".tmp", dir=str(POLICY.parent)
    )
    tmp = Path(raw_path)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, POLICY)
    finally:
        tmp.unlink(missing_ok=True)


def snapshot(data: Dict[str, Any]) -> Dict[str, Any]:
    rows = []
    for row in data["groups"]:
        if not isinstance(row, dict):
            continue
        rows.append(
            {
                "jid": row.get("jid"),
                "name": row.get("name"),
                "post_allowed": row.get("post_allowed") is True,
                "converse": row.get("converse") is True,
            }
        )
    return {
        "version": data.get("version"),
        "observed": len(rows),
        "post_allowed": sum(1 for row in rows if row["post_allowed"]),
        "groups": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="briar group")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Show observe/converse/post capabilities")
    allow = sub.add_parser(
        "allow-post",
        help="Alex superuser only: enable exact group post capability",
    )
    allow.add_argument("--focus", required=True)
    deny = sub.add_parser("deny-post", help="Revoke exact group post capability")
    deny.add_argument("--focus", required=True)
    args = parser.parse_args()

    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with LOCK.open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        data = load_policy()
        if args.command == "status":
            print(json.dumps(snapshot(data), indent=2, ensure_ascii=False))
            return 0
        if args.command == "allow-post":
            print(
                "refused: enabling group posting requires a verified authority path; "
                "unavailable in this source candidate",
                file=sys.stderr,
            )
            return 2
        _, row = resolve_group(data, args.focus)
        row["post_allowed"] = args.command == "allow-post"
        data["version"] = int(data.get("version") or 0) + 1
        save_policy(data)
        print(
            json.dumps(
                {
                    "ok": True,
                    "jid": row.get("jid"),
                    "name": row.get("name"),
                    "post_allowed": row["post_allowed"],
                    "version": data["version"],
                    "gate": "alex-superuser" if args.command == "allow-post" else "deny",
                },
                ensure_ascii=False,
            )
        )
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
