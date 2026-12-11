"""Read journal lines on stdin; emit only wakes with exact focus and lease token."""
import json
import os
import sys


def jid_key(j: str) -> str:
    return (j or "").strip().lower().split("@", 1)[0].split(":", 1)[0]


def main() -> None:
    focus = {x.strip() for x in os.environ.get("BRIAR_WATCH_FOCUS_JIDS", "").split(",") if x.strip()}
    token = os.environ.get("BRIAR_OWNER_TOKEN", "")
    prefix = "AGENT_LOOP_WAKE_cursorpa_inbox "
    focus_keys = {jid_key(j) for j in focus}
    if not focus_keys or not token:
        return
    for line in sys.stdin:
        line = line.rstrip("\n")
        if not line.startswith(prefix):
            continue
        raw = line[len(prefix):].strip()
        try:
            wake = json.loads(raw)
        except Exception:
            continue
        if not isinstance(wake, dict):
            continue
        chat = str(wake.get("chatJID") or wake.get("chat_jid") or "")
        if jid_key(chat) not in focus_keys:
            continue
        # Missing,unowned and legacy stamps still fail closed.
        lease_tok = str(wake.get("lease_owner_token") or "")
        if not token or lease_tok != token:
            continue
        print(line, flush=True)


if __name__ == '__main__':
    main()
