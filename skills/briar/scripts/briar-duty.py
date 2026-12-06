#!/usr/bin/env python3
"""Briar duty CLI — exclusive per-chat lease owner."""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import briar_leases as leases  # noqa: E402
from briar_bridge_http import BridgeSecurityError, read_bridge_token

SYSTEMD_USER = Path.home() / ".config/systemd/user"


def supervised_unit_for_jid(jid: str) -> str:
    """Return an enabled inbound-watch unit configured for this exact JID."""
    wants = SYSTEMD_USER / "default.target.wants"
    for unit in SYSTEMD_USER.glob("cursorpa-watch-*.service"):
        try:
            if jid not in unit.read_text(encoding="utf-8"):
                continue
        except OSError:
            continue
        enabled = wants / unit.name
        if enabled.exists() or enabled.is_symlink():
            return unit.name
    return ""


def token_from(args: argparse.Namespace) -> str:
    token = getattr(args, "owner_token", "") or os.environ.get("BRIAR_OWNER_TOKEN") or ""
    token_file = (
        getattr(args, "token_file", "")
        or os.environ.get("BRIAR_LEASE_TOKEN_FILE")
        or ""
    )
    if token or not token_file:
        return token
    try:
        return read_bridge_token(Path(token_file))
    except BridgeSecurityError as error:
        raise SystemExit("refused: lease token sidecar must be an owned private regular file") from error


def write_owner_token(path: Path, token: str) -> None:
    if not isinstance(token, str) or not token or len(token) > 4096 or any(
        ord(character) < 33 or ord(character) > 126 for character in token
    ):
        raise SystemExit("refused: invalid lease token")
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            details = os.fstat(handle.fileno())
            if (
                not stat.S_ISREG(details.st_mode)
                or details.st_uid != os.getuid()
                or details.st_mode & 0o077
                or details.st_nlink != 1
            ):
                raise SystemExit("refused: lease token sidecar must be an owned private single-link regular file")
            handle.truncate(0)
            handle.write(token)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as error:
        raise SystemExit("refused: lease token sidecar is unavailable") from error


def cmd_status(_: argparse.Namespace) -> int:
    snap = leases.status_snapshot()
    print(json.dumps(snap, indent=2))
    smells = snap.get("smells") or []
    return 1 if smells else 0


def cmd_claim(args: argparse.Namespace) -> int:
    focus = list(args.focus or [])
    if not focus:
        print("need --focus Name|JID (repeatable)", file=sys.stderr)
        return 2
    for jid, _name in leases.resolve_focus(focus):
        configured_unit = supervised_unit_for_jid(jid)
        if configured_unit:
            print(
                "refused: focus is owned by enabled supervised inbound "
                f"watch {configured_unit}; use its durable pending queue "
                "and lease token sidecar instead of arming an agent-shell watch",
                file=sys.stderr,
            )
            return 2
    try:
        out = leases.claim(
            focus,
            label=args.label or "",
            session_hint=args.session_hint or "",
            pid=args.pid,
            owner_token=args.owner_token or os.environ.get("BRIAR_OWNER_TOKEN"),
            steal=False,
        )
    except SystemExit as e:
        print(str(e), file=sys.stderr)
        return 2
    token_path = args.token_file or ""
    if not token_path:
        token_dir = Path(
            os.environ.get("BRIAR_SHARE_DIR")
            or str(leases.SHARE)
        ) / "lease-tokens"
        token_dir.mkdir(parents=True, exist_ok=True)
        fd, token_path = tempfile.mkstemp(prefix="owner-", dir=str(token_dir))
        os.close(fd)
    path = Path(token_path)
    write_owner_token(path, out["owner_token"])
    public = dict(out)
    public.pop("owner_token", None)
    public["owner_token_file"] = str(path)
    print(json.dumps(public, indent=2))
    # Shell-friendly path only; never print the capability value.
    print(f"BRIAR_LEASE_TOKEN_FILE={path}", file=sys.stderr)
    print(f"BRIAR_WATCH_FOCUS_JIDS={','.join(out['chat_jids'])}", file=sys.stderr)
    return 0


def cmd_steal(args: argparse.Namespace) -> int:
    print(
        "refused: lease takeover requires a verified authority path; "
        "unavailable in this source candidate",
        file=sys.stderr,
    )
    return 2


def cmd_release(args: argparse.Namespace) -> int:
    focus = list(args.focus or []) or None
    token = token_from(args)
    if not token:
        print("refused: release requires owner token (or let watch EXIT release)", file=sys.stderr)
        return 2
    removed = leases.release(
        focus_tokens=focus,
        owner_token=token,
        pid=args.pid,
        all_mine=bool(args.all_mine),
    )
    print(json.dumps({"released": removed}, indent=2))
    return 0


def cmd_heartbeat(args: argparse.Namespace) -> int:
    jids = []
    if args.focus:
        jids = [j for j, _ in leases.resolve_focus(list(args.focus))]
    elif os.environ.get("BRIAR_WATCH_FOCUS_JIDS"):
        jids = [
            x.strip()
            for x in os.environ["BRIAR_WATCH_FOCUS_JIDS"].split(",")
            if x.strip()
        ]
    token = token_from(args)
    if not token or not jids:
        print("need owner token + focus jids", file=sys.stderr)
        return 2
    n = leases.heartbeat(jids, owner_token=token, pid=args.pid)
    print(json.dumps({"heartbeat": n, "jids": jids}))
    return 0


def cmd_check_send(args: argparse.Namespace) -> int:
    try:
        leases.assert_may_send(
            args.recipient,
            owner_token=token_from(args),
        )
    except SystemExit as e:
        print(str(e), file=sys.stderr)
        return 2
    print("ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="briar duty")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_st = sub.add_parser("status", help="Show chat leases")
    p_st.set_defaults(func=cmd_status)

    p_cl = sub.add_parser("claim", help="Claim exclusive lease for focus chats")
    p_cl.add_argument("--focus", action="append", default=[])
    p_cl.add_argument("--label", default="")
    p_cl.add_argument("--session-hint", default="")
    p_cl.add_argument("--owner-token", default="")
    p_cl.add_argument("--token-file", default="")
    p_cl.add_argument("--pid", type=int, default=None)
    p_cl.set_defaults(func=cmd_claim)

    p_stole = sub.add_parser("steal", help="Unavailable until verified authority is integrated")
    p_stole.add_argument("--focus", action="append", default=[])
    p_stole.add_argument("--label", default="")
    p_stole.add_argument("--session-hint", default="")
    p_stole.add_argument("--owner-token", default="")
    p_stole.add_argument("--pid", type=int, default=None)
    p_stole.set_defaults(func=cmd_steal)

    p_rel = sub.add_parser("release", help="Release leases owned by this watch")
    p_rel.add_argument("--focus", action="append", default=[])
    p_rel.add_argument("--owner-token", default="")
    p_rel.add_argument("--token-file", default="")
    p_rel.add_argument("--pid", type=int, default=None)
    p_rel.add_argument("--all-mine", action="store_true")
    p_rel.set_defaults(func=cmd_release)

    p_hb = sub.add_parser("heartbeat", help="Refresh lease heartbeat")
    p_hb.add_argument("--focus", action="append", default=[])
    p_hb.add_argument("--owner-token", default="")
    p_hb.add_argument("--token-file", default="")
    p_hb.add_argument("--pid", type=int, default=None)
    p_hb.set_defaults(func=cmd_heartbeat)

    p_ck = sub.add_parser("check-send", help="Fail if another live lease owns chat")
    p_ck.add_argument("recipient")
    p_ck.add_argument("--owner-token", default="")
    p_ck.add_argument("--token-file", default="")
    p_ck.set_defaults(func=cmd_check_send)

    # alias for docs that say reload
    p_rl = sub.add_parser("reload", help="No-op alias (allowlist reload is separate)")
    p_rl.set_defaults(func=lambda _a: print(json.dumps({"ok": True, "note": "use briar list / GET /reload"})) or 0)

    args = ap.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
