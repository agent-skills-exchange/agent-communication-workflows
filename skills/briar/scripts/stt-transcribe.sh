#!/usr/bin/env bash
# Transcribe an audio file through a separately authorised STT endpoint.
# Usage: stt-transcribe.sh /path/to/audio.ogg
# Prints transcript text on stdout; JSON diagnostics on stderr if STT_DEBUG=1.
set -euo pipefail
STT_URL="${STT_URL:?Set STT_URL to the separately authorised transcription endpoint}"
FILE="${1:-}"
if [[ -z "$FILE" || ! -f "$FILE" ]]; then
  echo "usage: stt-transcribe.sh /path/to/audio" >&2
  exit 2
fi
RESP=$(curl -sfS -m 120 -F "file=@${FILE}" "$STT_URL")
if [[ "${STT_DEBUG:-0}" == "1" ]]; then
  echo "$RESP" >&2
fi
python3 - <<'PY' "$RESP"
import json, sys
raw = sys.argv[1]
try:
    data = json.loads(raw)
except Exception:
    print(raw.strip())
    raise SystemExit(0)
for key in ("text", "transcript", "transcription"):
    if isinstance(data.get(key), str) and data[key].strip():
        print(data[key].strip())
        raise SystemExit(0)
# faster-whisper style segments
segs = data.get("segments") or []
parts = [s.get("text", "").strip() for s in segs if isinstance(s, dict)]
parts = [p for p in parts if p]
if parts:
    print(" ".join(parts).strip())
    raise SystemExit(0)
print(raw.strip())
PY
