#!/usr/bin/env python3
"""Exclusive per-chat WhatsApp leases for Briar (hard single-agent owner).

SoT: ~/.local/share/whatsapp-mcp/chat-leases.json
Legacy: migrates focus[] from duty.json on first load.
"""
from __future__ import annotations

import fcntl
import json
import os
import secrets
import socket
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

# Mandatory trusted private source profile; no public identity/path fallback.
from briar_whatsapp_site import SHARE, LEASES, LEGACY_DUTY, ALLOWLIST, ALEX_JIDS




TTL_H = 12
STALE_HEARTBEAT_S = 180
VERSION = 2

# Ops alerts to Alex may bypass lease ownership.



def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(s: str) -> Optional[datetime]:
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except Exception:
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:
            return None


def jid_key(jid: str) -> str:
    return (jid or "").strip().lower().split("@", 1)[0].split(":", 1)[0]


def normalize_jid(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return s
    if "@" in s:
        return s
    # Groups are numeric long ids; DMs are phone-like.
    if len(s) > 15 and s.isdigit():
        return f"{s}@g.us"
    return f"{s}@s.whatsapp.net"


def hostname() -> str:
    return socket.gethostname().split(".", 1)[0]


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def load_allowlist() -> Dict[str, Any]:
    if not ALLOWLIST.is_file():
        return {}
    try:
        return json.loads(ALLOWLIST.read_text(encoding="utf-8"))
    except Exception:
        return {}


def resolve_focus(tokens: Iterable[str]) -> List[Tuple[str, str]]:
    """Return list of (jid, display_name) for focus tokens (name or jid)."""
    cfg = load_allowlist()
    name_to_jid: Dict[str, Tuple[str, str]] = {}
    for tier in ("admin", "family", "friends", "work", "known", "tester"):
        for row in cfg.get(tier) or []:
            if not isinstance(row, dict):
                continue
            jid = str(row.get("jid") or "").strip()
            name = str(row.get("name") or "").strip()
            if not jid:
                continue
            if name:
                name_to_jid[name.lower()] = (jid, name)
            name_to_jid[jid_key(jid)] = (jid, name or jid_key(jid))
    for row in cfg.get("groups") or []:
        if not isinstance(row, dict):
            continue
        jid = str(row.get("jid") or "").strip()
        name = str(row.get("name") or "").strip()
        if not jid:
            continue
        if name:
            name_to_jid[name.lower()] = (jid, name)
        name_to_jid[jid_key(jid)] = (jid, name or jid_key(jid))

    out: List[Tuple[str, str]] = []
    seen: set[str] = set()
    for tok in tokens:
        t = (tok or "").strip()
        if not t:
            continue
        hit = name_to_jid.get(t.lower()) or name_to_jid.get(jid_key(t))
        if hit:
            jid, name = hit
        else:
            jid = normalize_jid(t)
            name = t
        if jid in seen:
            continue
        seen.add(jid)
        out.append((jid, name))
    return out


def _empty_store() -> Dict[str, Any]:
    return {"version": VERSION, "leases": {}}


def _migrate_legacy(store: Dict[str, Any]) -> None:
    if store.get("leases"):
        return
    if store.get("legacy_migrated"):
        return
    if not LEGACY_DUTY.is_file():
        store["legacy_migrated"] = True
        return
    try:
        legacy = json.loads(LEGACY_DUTY.read_text(encoding="utf-8"))
    except Exception:
        store["legacy_migrated"] = True
        return
    focus = legacy.get("focus") or []
    resolved = resolve_focus([str(x) for x in focus])
    store["legacy_migrated"] = True
    if not resolved:
        return
    token = secrets.token_urlsafe(16)
    claimed = legacy.get("claimed_at") or _iso(_now())
    expires = legacy.get("expires_at") or _iso(_now() + timedelta(hours=TTL_H))
    for jid, name in resolved:
        store["leases"][jid] = {
            "label": legacy.get("label") or "migrated-duty",
            "owner_token": token,
            "pid": int(legacy.get("pid") or 0),
            "host": legacy.get("host") or hostname(),
            "focus_names": [name],
            "claimed_at": claimed,
            "heartbeat_at": claimed,
            "expires_at": expires,
            "session_hint": legacy.get("notes") or "",
        }


class LeaseStore:
    def __init__(self, path: Path = LEASES) -> None:
        self.path = path
        self._f = None
        self.data: Dict[str, Any] = _empty_store()

    def __enter__(self) -> "LeaseStore":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._f = self.path.open("a+", encoding="utf-8")
        fcntl.flock(self._f.fileno(), fcntl.LOCK_EX)
        self._f.seek(0)
        raw = self._f.read().strip() or "{}"
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            fcntl.flock(self._f.fileno(), fcntl.LOCK_UN)
            self._f.close()
            self._f = None
            raise RuntimeError(
                f"lease store is corrupt; refusing to discard locks: {self.path}: {exc}"
            ) from exc
        if not isinstance(data, dict):
            data = _empty_store()
        data.setdefault("version", VERSION)
        data.setdefault("leases", {})
        if not isinstance(data["leases"], dict):
            data["leases"] = {}
        _migrate_legacy(data)
        self.data = data
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        assert self._f is not None
        if exc_type is None:
            self._f.seek(0)
            self._f.truncate()
            json.dump(self.data, self._f, indent=2, ensure_ascii=False)
            self._f.write("\n")
            self._f.flush()
            os.fsync(self._f.fileno())
        fcntl.flock(self._f.fileno(), fcntl.LOCK_UN)
        self._f.close()
        self._f = None

    def leases(self) -> Dict[str, Dict[str, Any]]:
        return self.data["leases"]


def lease_is_live(lease: Dict[str, Any], *, now: Optional[datetime] = None) -> bool:
    now = now or _now()
    exp = _parse_iso(str(lease.get("expires_at") or ""))
    if exp and exp < now:
        return False
    hb = _parse_iso(str(lease.get("heartbeat_at") or lease.get("claimed_at") or ""))
    if hb and (now - hb).total_seconds() > STALE_HEARTBEAT_S:
        return False
    pid = int(lease.get("pid") or 0)
    host = str(lease.get("host") or "")
    if host and host != hostname():
        # v1: foreign-host leases are treated live until expiry (no remote kill).
        return True
    if pid and not pid_alive(pid):
        return False
    return True


def get_lease(chat_jid: str) -> Optional[Dict[str, Any]]:
    jid = normalize_jid(chat_jid) if chat_jid and "@" not in chat_jid else (chat_jid or "")
    with LeaseStore() as store:
        lease = store.leases().get(jid) or store.leases().get(normalize_jid(chat_jid))
        if not lease:
            # also try key match
            key = jid_key(chat_jid)
            for k, v in store.leases().items():
                if jid_key(k) == key:
                    lease = v
                    jid = k
                    break
        if not lease:
            return None
        out = dict(lease)
        out["chat_jid"] = jid
        out["live"] = lease_is_live(lease)
        return out


def claim(
    focus_tokens: List[str],
    *,
    label: str = "",
    session_hint: str = "",
    pid: Optional[int] = None,
    owner_token: Optional[str] = None,
    steal: bool = False,
) -> Dict[str, Any]:
    resolved = resolve_focus(focus_tokens)
    if not resolved:
        raise SystemExit("no focus resolved — pass Name or JID")
    if steal:
        raise SystemExit("refused: lease takeover requires a verified authority path; unavailable in this source candidate")

    pid = int(pid or os.getpid())
    token = owner_token or secrets.token_urlsafe(16)
    now = _now()
    expires = _iso(now + timedelta(hours=TTL_H))
    claimed_at = _iso(now)
    label = label or f"briar-{pid}"

    with LeaseStore() as store:
        leases = store.leases()
        owned: List[str] = []
        for jid, name in resolved:
            cur = leases.get(jid)
            same = bool(cur) and same_token(cur, token, pid)
            if cur and lease_is_live(cur) and not same and not steal:
                raise SystemExit(
                    "lease held: "
                    f"chat={jid} label={cur.get('label')} "
                    f"pid={cur.get('pid')} host={cur.get('host')} "
                    f"token={(str(cur.get('owner_token') or '')[:8])}… "
                    "(owner must release, or wait for expiry; takeover requires verified authority)"
                )
            names = list(cur.get("focus_names") or []) if cur else []
            if name not in names:
                names.append(name)
            entry = {
                "label": label,
                "owner_token": token,
                "pid": pid,
                "host": hostname(),
                "focus_names": names,
                "claimed_at": (cur.get("claimed_at") if same and cur else claimed_at),
                "heartbeat_at": claimed_at,
                "expires_at": expires,
                "session_hint": session_hint
                or ((cur or {}).get("session_hint") if cur else "")
                or "",
            }
            if steal and cur and not same:
                entry["stolen_from"] = {
                    "label": cur.get("label"),
                    "pid": cur.get("pid"),
                    "host": cur.get("host"),
                    "at": claimed_at,
                }
            leases[jid] = entry
            owned.append(jid)
        return {
            "ok": True,
            "owner_token": token,
            "pid": pid,
            "label": label,
            "chat_jids": owned,
            "expires_at": expires,
        }


def same_token(lease: Dict[str, Any], token: str, pid: int) -> bool:
    """Authenticate ownership by capability token, never by caller-supplied PID."""
    del pid
    return bool(token) and secrets.compare_digest(
        str(lease.get("owner_token") or ""), token
    )


def heartbeat(
    chat_jids: Iterable[str],
    *,
    owner_token: str,
    pid: Optional[int] = None,
) -> int:
    pid = int(pid or os.getpid())
    now = _iso(_now())
    n = 0
    with LeaseStore() as store:
        for jid in chat_jids:
            jid = normalize_jid(jid) if "@" not in jid else jid
            cur = store.leases().get(jid)
            if not cur:
                continue
            if not same_token(cur, owner_token, pid):
                continue
            cur["heartbeat_at"] = now
            cur["expires_at"] = _iso(_now() + timedelta(hours=TTL_H))
            cur["pid"] = pid
            store.leases()[jid] = cur
            n += 1
    return n


def release(
    *,
    focus_tokens: Optional[List[str]] = None,
    owner_token: Optional[str] = None,
    pid: Optional[int] = None,
    all_mine: bool = False,
) -> List[str]:
    pid = int(pid or os.getpid())
    token = owner_token or ""
    removed: List[str] = []
    targets: Optional[set[str]] = None
    if focus_tokens:
        targets = {j for j, _ in resolve_focus(focus_tokens)}
    with LeaseStore() as store:
        for jid, cur in list(store.leases().items()):
            if targets is not None and jid not in targets:
                continue
            mine = same_token(cur, token, pid)
            if not mine:
                continue
            del store.leases()[jid]
            removed.append(jid)
    return removed


def caller_is_owner(
    chat_jid: str,
    *,
    owner_token: Optional[str] = None,
    pid: Optional[int] = None,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Return (allowed, lease). Unleased chats are allowed. Live foreign lease blocks.

    Ownership proof requires the unguessable ``owner_token``. PIDs are status
    metadata only: they are caller-controlled and may be reused.
    """
    lease = get_lease(chat_jid)
    if not lease:
        return True, None
    if not lease.get("live"):
        return True, lease
    pid = int(pid or os.getpid())
    token = (
        owner_token
        if owner_token is not None
        else (os.environ.get("BRIAR_OWNER_TOKEN") or "")
    )
    token = token or ""
    lease_tok = str(lease.get("owner_token") or "")
    if token and secrets.compare_digest(token, lease_tok):
        return True, lease
    return False, lease


def assert_may_send(chat_or_recipient: str, *, owner_token: Optional[str] = None) -> None:
    raw = (chat_or_recipient or "").strip()
    if not raw:
        return
    # phone without domain
    jid = normalize_jid(raw) if "@" not in raw else raw
    if jid_key(jid) in {jid_key(x) for x in ALEX_JIDS}:
        return
    ok, lease = caller_is_owner(jid, owner_token=owner_token)
    if ok:
        return
    assert lease is not None
    raise SystemExit(
        "refused: chat lease held by "
        f"label={lease.get('label')} pid={lease.get('pid')} "
        f"host={lease.get('host')} — not owner (briar duty status)"
    )


def list_watch_pids() -> List[int]:
    """Top-level inbox-agent-watch.sh PIDs on this host.

    Bash subshells inherit the script argv, so ``pgrep -f`` alone reports the
    catch-up and heartbeat workers as extra watches. Exclude candidates whose
    parent is another candidate.
    """
    try:
        r = subprocess.run(
            ["pgrep", "-f", "/inbox-agent-watch\\.sh"],
            capture_output=True,
            text=True,
            check=False,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    out = []
    for line in (r.stdout or "").splitlines():
        line = line.strip()
        if line.isdigit():
            out.append(int(line))
    candidates = set(out)
    top_level: List[int] = []
    for pid in sorted(candidates):
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
            # comm may contain spaces inside parentheses; fields after the
            # final ')' begin with state then PPID.
            ppid = int(stat.rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        if ppid not in candidates:
            top_level.append(pid)
    return top_level


def status_snapshot() -> Dict[str, Any]:
    now = _now()
    rows = []
    with LeaseStore() as store:
        for jid, lease in sorted(store.leases().items()):
            live = lease_is_live(lease, now=now)
            rows.append(
                {
                    "chat_jid": jid,
                    "live": live,
                    "label": lease.get("label"),
                    "pid": lease.get("pid"),
                    "host": lease.get("host"),
                    "focus_names": lease.get("focus_names"),
                    "heartbeat_at": lease.get("heartbeat_at"),
                    "expires_at": lease.get("expires_at"),
                    "owner_token_prefix": (str(lease.get("owner_token") or "")[:8] + "…")
                    if lease.get("owner_token")
                    else "",
                    "session_hint": lease.get("session_hint") or "",
                    "pid_alive": pid_alive(int(lease.get("pid") or 0))
                    if str(lease.get("host") or "") in ("", hostname())
                    else None,
                }
            )
    watch_pids = list_watch_pids()
    lease_pids = {
        int(r["pid"])
        for r in rows
        if r.get("live") and r.get("pid") and r.get("host") in ("", hostname())
    }
    smells: List[str] = []
    orphan_watches = [p for p in watch_pids if p not in lease_pids]
    if orphan_watches:
        smells.append(
            "watch_without_live_lease: pids=" + ",".join(str(p) for p in orphan_watches)
        )
    leased_no_watch = sorted(lease_pids - set(watch_pids))
    if leased_no_watch:
        smells.append(
            "live_lease_without_watch_pid: pids="
            + ",".join(str(p) for p in leased_no_watch)
        )
    if len(watch_pids) > 1 and not rows:
        smells.append("multiple_watches_but_no_leases")
    return {
        "version": VERSION,
        "host": hostname(),
        "leases": rows,
        "watch_pids": watch_pids,
        "smells": smells,
    }
