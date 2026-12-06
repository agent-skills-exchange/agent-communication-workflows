#!/usr/bin/env python3
"""briar status — local health for Briar bridge + wake + pending queue."""
from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

# Required trusted private source profile; no private host defaults.
from briar_whatsapp_site import MESSAGE_DB as DB, STATUS_TOKEN_FILE as TOKEN, PENDING_STATE as PENDING, STATUS_ALLOWLIST as ALLOWLIST



BRIDGE_URL = "http://127.0.0.1:18080/api/health"
WAKE_URL = "http://127.0.0.1:8769/health"
UNITS = ("cursorpa-whatsapp-bridge", "cursorpa-webhook-wake")


def unit_active(name: str) -> str:
    try:
        r = subprocess.run(
            ["systemctl", "--user", "is-active", name],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        return (r.stdout or r.stderr or "unknown").strip() or "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "error"


def http_json(url: str, *, bearer: Optional[str] = None, timeout: float = 3.0) -> Dict[str, Any]:
    headers = {"Accept": "application/json"}
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(body) if body else {}
            except json.JSONDecodeError:
                data = {"raw": body[:200]}
            return {"ok": True, "http": resp.status, "data": data}
    except urllib.error.HTTPError as e:
        return {"ok": False, "http": e.code, "error": str(e.reason)}
    except Exception as e:  # noqa: BLE001 — status should never raise
        return {"ok": False, "http": None, "error": str(e)}


def pending_summary() -> Dict[str, Any]:
    if not PENDING.is_file():
        return {"count": 0, "path": str(PENDING), "exists": False}
    try:
        data = json.loads(PENDING.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"count": -1, "path": str(PENDING), "exists": True, "error": "invalid json"}
    if not isinstance(data, dict):
        return {"count": 0, "path": str(PENDING), "exists": True}
    open_rows = [r for r in data.values() if isinstance(r, dict) and not r.get("acked_at")]
    names: List[str] = []
    for r in open_rows[:8]:
        wake = r.get("wake") if isinstance(r.get("wake"), dict) else {}
        names.append(str(wake.get("name") or wake.get("trust") or r.get("key") or "?"))
    return {
        "count": len(open_rows),
        "path": str(PENDING),
        "exists": True,
        "sample": names,
    }


def db_summary() -> Dict[str, Any]:
    if not DB.is_file():
        return {"exists": False, "path": str(DB)}
    st = DB.stat()
    out: Dict[str, Any] = {
        "exists": True,
        "path": str(DB),
        "size_mb": round(st.st_size / (1024 * 1024), 2),
        "mtime": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)
        .strftime("%Y-%m-%d %H:%M:%SZ"),
    }
    try:
        con = sqlite3.connect(str(DB))
        chats = con.execute("SELECT COUNT(*) FROM chats").fetchone()[0]
        msgs = con.execute(
            "SELECT COUNT(*) FROM messages WHERE deleted_at IS NULL"
        ).fetchone()[0]
        last = con.execute(
            "SELECT MAX(timestamp) FROM messages WHERE deleted_at IS NULL"
        ).fetchone()[0]
        con.close()
        out.update({"chats": chats, "messages": msgs, "last_message": last})
    except sqlite3.Error as e:
        out["error"] = str(e)
    return out


def group_policy_summary() -> Dict[str, Any]:
    try:
        data = json.loads(ALLOWLIST.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": str(exc), "path": str(ALLOWLIST)}
    groups = data.get("groups")
    if not isinstance(groups, list):
        return {"ok": False, "error": "groups must be a list", "path": str(ALLOWLIST)}
    seen: set[str] = set()
    enabled: List[str] = []
    errors: List[str] = []
    for index, row in enumerate(groups):
        if not isinstance(row, dict):
            errors.append(f"groups[{index}] is not an object")
            continue
        jid = str(row.get("jid") or "").strip().lower()
        name = str(row.get("name") or jid or f"groups[{index}]")
        if not jid.endswith("@g.us"):
            errors.append(f"{name}: invalid group JID")
        if jid in seen:
            errors.append(f"{name}: duplicate JID")
        seen.add(jid)
        if not isinstance(row.get("post_allowed"), bool):
            errors.append(f"{name}: post_allowed must be explicit true/false")
        elif row["post_allowed"]:
            enabled.append(name)
    return {
        "ok": not errors,
        "path": str(ALLOWLIST),
        "observed": len(groups),
        "post_allowed": len(enabled),
        "post_allowed_names": enabled,
        "errors": errors,
    }


def collect() -> Dict[str, Any]:
    token = TOKEN.read_text(encoding="utf-8").strip() if TOKEN.is_file() else ""
    units = {u: unit_active(u) for u in UNITS}
    bridge = http_json(BRIDGE_URL, bearer=token or None)
    wake = http_json(WAKE_URL)
    pending = pending_summary()
    db = db_summary()
    group_policy = group_policy_summary()
    ok = (
        all(v == "active" for v in units.values())
        and bridge.get("ok")
        and wake.get("ok")
        and db.get("exists")
        and group_policy.get("ok")
        and int(pending.get("count") or 0) >= 0
    )
    return {
        "ok": ok,
        "units": units,
        "bridge": bridge,
        "wake": wake,
        "pending": pending,
        "db": db,
        "group_policy": group_policy,
        "checked_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def print_human(report: Dict[str, Any]) -> None:
    flag = "OK" if report["ok"] else "DEGRADED"
    print(f"briar status — {flag}")
    print()
    for name, state in report["units"].items():
        mark = "✓" if state == "active" else "✗"
        print(f"  {mark} systemd {name}: {state}")
    b = report["bridge"]
    if b.get("ok"):
        data = b.get("data") or {}
        print(
            f"  ✓ bridge :18080 health http={b.get('http')} "
            f"connected={data.get('connected')} status={data.get('status')}"
        )
    else:
        print(f"  ✗ bridge :18080 — {b.get('error') or b}")
    w = report["wake"]
    if w.get("ok"):
        data = w.get("data") or {}
        print(
            f"  ✓ wake   :8769 health http={w.get('http')} "
            f"service={data.get('service')}"
        )
    else:
        print(f"  ✗ wake   :8769 — {w.get('error') or w}")
    p = report["pending"]
    sample = p.get("sample") or []
    extra = f" ({', '.join(sample)})" if sample else ""
    print(f"  · pending wakes: {p.get('count')}{extra}")
    gp = report["group_policy"]
    if gp.get("ok"):
        enabled = gp.get("post_allowed_names") or []
        suffix = f" ({', '.join(enabled)})" if enabled else " (hard deny all)"
        print(
            f"  ✓ group posts: {gp.get('post_allowed')}/{gp.get('observed')} allowed"
            f"{suffix}"
        )
    else:
        print(f"  ✗ group post policy: {gp.get('error') or gp.get('errors')}")
    d = report["db"]
    if d.get("exists"):
        print(
            f"  · db: {d.get('chats')} chats · {d.get('messages')} msgs · "
            f"last={d.get('last_message')} · {d.get('size_mb')} MB"
        )
    else:
        print(f"  ✗ db missing: {d.get('path')}")
    print()
    print(f"checked {report['checked_at']}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Briar local health check")
    ap.add_argument("--json", action="store_true", help="Machine-readable JSON")
    args = ap.parse_args()
    report = collect()
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        print_human(report)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
