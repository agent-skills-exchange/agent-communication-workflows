#!/usr/bin/env python3
"""Read-only Briar outbound preflight; never sends or mints capabilities."""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import briar_leases as leases  # noqa: E402
from briar_bridge_http import open_bridge, read_bridge_token

API = os.environ.get("WHATSAPP_API_URL", "http://127.0.0.1:18080/api").rstrip("/")
# Required trusted private source profile; no private host defaults.
from briar_whatsapp_site import PREFLIGHT_TOKEN_FILE as TOKEN_FILE


def read_private_text(path: Path, label: str) -> str:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"{label} must be a regular file: {path}")
    if info.st_mode & 0o077:
        raise ValueError(f"{label} must be mode 0600: {path}")
    return path.read_text(encoding="utf-8").strip()


def resolve_target(token: str) -> tuple[str, str]:
    resolved = leases.resolve_focus([token])
    if len(resolved) != 1:
        raise ValueError(f"could not resolve exactly one target: {token}")
    return resolved[0]


def request_preflight(payload: dict[str, object]) -> dict[str, object]:
    bridge_token = read_bridge_token(TOKEN_FILE)
    request = urllib.request.Request(
        f"{API}/send/check",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {bridge_token}",
            "Content-Type": "application/json",
            "User-Agent": "briar-preflight/1",
        },
    )
    try:
        with open_bridge(request, timeout=5) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"bridge preflight HTTP {exc.code}") from exc


def print_human(result: dict[str, object], label: str) -> None:
    ready = bool(result.get("ok"))
    print(
        f"Briar preflight: {'READY' if ready else 'BLOCKED'} "
        f"(dry-run) — {label} [{result.get('recipient')}] tier={result.get('tier')}"
    )
    for gate in result.get("gates") or []:
        mark = "PASS" if gate.get("pass") else "FAIL"
        line = f"  {mark:4}  {gate.get('id')}: {gate.get('reason')}"
        details = gate.get("details") or {}
        if gate.get("id") == "rate_limit":
            line += (
                f" (window={details.get('window_seconds', 0)}s"
                f", remaining={details.get('remaining_seconds', 0)}s"
                f", override_active={str(details.get('override_active', False)).lower()})"
            )
        elif gate.get("id") == "light_cap":
            line += (
                f" (runes={details.get('used_runes', 0)}"
                f"/{details.get('max_runes', 0)})"
            )
        elif gate.get("id") == "lease_owner":
            line += (
                f" (matching_token_held="
                f"{str(details.get('matching_token_held', False)).lower()})"
            )
        elif gate.get("id") == "send_cap_requirement":
            line += f" (required={str(details.get('required', False)).lower()})"
            if details.get("exempt_until"):
                line += f" (exempt_until={details['exempt_until']})"
        print(line)
        if gate.get("remedy"):
            print(f"        remedy: {gate['remedy']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", help="Allowlist name or exact JID")
    parser.add_argument("--json", action="store_true", help="Print bridge JSON")
    parser.add_argument("--message-file", type=Path, help="Read proposed text from a file")
    parser.add_argument("--media", action="store_true", help="Evaluate as a media send")
    parser.add_argument(
        "--lease-token-file",
        type=Path,
        default=Path(os.environ["BRIAR_LEASE_TOKEN_FILE"])
        if os.environ.get("BRIAR_LEASE_TOKEN_FILE")
        else None,
        help="Owning watch's mode-0600 lease-token sidecar",
    )
    args = parser.parse_args()

    try:
        jid, label = resolve_target(args.target)
        message = args.message_file.read_text(encoding="utf-8") if args.message_file else ""
        owner_token = (
            read_private_text(args.lease_token_file, "lease token file")
            if args.lease_token_file
            else ""
        )
        result = request_preflight(
            {
                "recipient": jid,
                "message": message,
                "media_path": "__preflight_media__" if args.media else "",
                "lease_owner_token": owner_token,
            }
        )
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"briar preflight: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print_human(result, label)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
