#!/usr/bin/env bash
# Briar inbox agent watch — fail-closed focus + exclusive lease.
# Composer Shell notify_on_output pattern: ^AGENT_LOOP_WAKE_cursorpa_inbox
#
# Usage:
#   briar watch --focus "Example Group"
#   briar watch --focus Name --focus Other
#
# Kill switch: CURSORPA_INBOX_WATCH=0
set -u

ROOT="$(CDPATH= cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")" && pwd)"
PENDING_PY="$ROOT/cursorpa-pending.py"
DUTY_PY="$ROOT/briar-duty.py"
UNIT="cursorpa-webhook-wake"
CATCHUP_EVERY_S="${CURSORPA_CATCHUP_EVERY_S:-45}"
MIN_AGE="${CURSORPA_CATCHUP_MIN_AGE_S:-60}"
MIN_REEMIT="${CURSORPA_CATCHUP_MIN_REEMIT_S:-90}"
HEARTBEAT_EVERY_S="${BRIAR_LEASE_HEARTBEAT_S:-60}"
TOKEN_FILE=""

case "${CURSORPA_INBOX_WATCH:-1}" in
  0|false|FALSE|no|NO|off|OFF)
    echo "briar inbox-watch disabled (CURSORPA_INBOX_WATCH=0)"
    exit 0
    ;;
esac

FOCUS_ARGS=()
LABEL=""
SESSION_HINT=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --focus)
      shift
      [[ $# -gt 0 ]] || { echo "briar watch: --focus needs Name|JID" >&2; exit 2; }
      FOCUS_ARGS+=(--focus "$1")
      shift
      ;;
    --label)
      shift
      LABEL="${1:-}"
      shift || true
      ;;
    --session-hint)
      shift
      SESSION_HINT="${1:-}"
      shift || true
      ;;
    -h|--help)
      cat <<H
briar watch --focus Name|JID   # required (repeatable)
H
      exit 0
      ;;
    --*)
      echo "briar watch: unsupported option: $1" >&2
      exit 2
      ;;
    *)
      # treat bare token as focus for convenience
      FOCUS_ARGS+=(--focus "$1")
      shift
      ;;
  esac
done

if [[ ${#FOCUS_ARGS[@]} -eq 0 ]]; then
  echo "briar watch: refuse bare watch — pass exact --focus Name|JID" >&2
  exit 2
fi

if [[ -n "${BRIAR_LEASE_TOKEN_FILE_PATH:-}" ]]; then
  TOKEN_FILE="$BRIAR_LEASE_TOKEN_FILE_PATH"
  install -m 600 /dev/null "$TOKEN_FILE"
else
  TOKEN_FILE=$(mktemp "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/briar-lease.XXXXXX")
fi
chmod 600 "$TOKEN_FILE"
CLAIM_ERR=$(mktemp "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/briar-claim.XXXXXX")
chmod 600 "$CLAIM_ERR"
CLAIM_JSON=$(/usr/bin/python3 "$DUTY_PY" claim \
  "${FOCUS_ARGS[@]}" \
  ${LABEL:+--label "$LABEL"} \
  ${SESSION_HINT:+--session-hint "$SESSION_HINT"} \
  --pid $$ --token-file "$TOKEN_FILE" 2>"$CLAIM_ERR") || {
  cat "$CLAIM_ERR" >&2
  rm -f "$TOKEN_FILE" "$CLAIM_ERR"
  exit 2
}
rm -f "$CLAIM_ERR"
OWNER_TOKEN=$(<"$TOKEN_FILE")
FOCUS_JIDS=$(python3 -c 'import json,sys; print(",".join(json.load(sys.stdin)["chat_jids"]))' <<<"$CLAIM_JSON")
export BRIAR_OWNER_TOKEN="$OWNER_TOKEN"
export BRIAR_LEASE_TOKEN_FILE="$TOKEN_FILE"
export BRIAR_WATCH_FOCUS_JIDS="$FOCUS_JIDS"

cleanup() {
  /usr/bin/python3 "$DUTY_PY" release --owner-token "$OWNER_TOKEN" --pid $$ --all-mine >/dev/null 2>&1 || true
  rm -f "$TOKEN_FILE"
  kill ${CATCHUP_PID:-} ${HEARTBEAT_PID:-} ${FILTER_PID:-} 2>/dev/null || true
}
trap cleanup EXIT
# Signal traps must exit. Calling cleanup and returning here leaves the
# journal-follow loop alive and creates an orphan watch with no lease.
trap 'exit 0' HUP INT TERM

# Seed + focused catch-up
/usr/bin/python3 "$PENDING_PY" seed --minutes "${CURSORPA_SEED_MINUTES:-30}" \
  >/dev/null 2>&1 || true
if [[ "${BRIAR_WATCH_REEMIT_ON_ARM:-1}" == "1" ]]; then
  /usr/bin/python3 "$PENDING_PY" emit --min-age 0 --min-reemit 0 \
    --owner-token "$OWNER_TOKEN" \
    --focus-jids "$FOCUS_JIDS" 2>/dev/null || true
fi

if [[ "${BRIAR_WATCH_PERIODIC_CATCHUP:-1}" == "1" ]]; then
  (
    while true; do
      sleep "$CATCHUP_EVERY_S" || exit 0
      /usr/bin/python3 "$PENDING_PY" emit --min-age "$MIN_AGE" --min-reemit "$MIN_REEMIT" \
        --owner-token "$OWNER_TOKEN" \
        --focus-jids "$FOCUS_JIDS" 2>/dev/null || true
    done
  ) &
  CATCHUP_PID=$!
fi

(
  while true; do
    sleep "$HEARTBEAT_EVERY_S" || exit 0
    /usr/bin/python3 "$DUTY_PY" heartbeat --owner-token "$OWNER_TOKEN" --pid $$ \
      >/dev/null 2>&1 || true
  done
) &
HEARTBEAT_PID=$!

echo "briar inbox-watch armed unit=$UNIT focus_jids=$FOCUS_JIDS pid=$$ lease_token_file=$TOKEN_FILE" >&2

# Filter journal: only print wakes for owned focus JIDs (and matching owner token).
filter_python=$(cat <<'PY'
import json, os, sys
focus = {x.strip() for x in os.environ.get("BRIAR_WATCH_FOCUS_JIDS", "").split(",") if x.strip()}
token = os.environ.get("BRIAR_OWNER_TOKEN", "")
prefix = "AGENT_LOOP_WAKE_cursorpa_inbox "

def jid_key(j: str) -> str:
    return (j or "").strip().lower().split("@", 1)[0].split(":", 1)[0]

focus_keys = {jid_key(j) for j in focus}
if not focus_keys or not token:
    sys.exit(0)

for line in sys.stdin:
    line = line.rstrip("\n")
    if not line.startswith(prefix):
        # keep non-wake diagnostics quiet
        continue
    raw = line[len(prefix):].strip()
    try:
        wake = json.loads(raw)
    except Exception:
        continue
    chat = str(wake.get("chatJID") or wake.get("chat_jid") or "")
    if jid_key(chat) not in focus_keys:
        continue
    # Exact capability match is required. Missing/unowned/legacy stamps fail
    # closed now that migration is complete.
    lease_tok = str(wake.get("lease_owner_token") or "")
    if not token or lease_tok != token:
        continue
    print(line, flush=True)
PY
)

while true; do
  journalctl --user -u "$UNIT" -f -n0 --output=cat \
    | BRIAR_OWNER_TOKEN="$OWNER_TOKEN" BRIAR_WATCH_FOCUS_JIDS="$FOCUS_JIDS" \
      /usr/bin/python3 -c "$filter_python" || true
  echo "briar inbox-watch: journalctl exited — restarting in 1s" >&2
  sleep 1 || exit 0
done
