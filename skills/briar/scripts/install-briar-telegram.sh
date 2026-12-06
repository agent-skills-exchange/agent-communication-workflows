#!/usr/bin/env bash
set -euo pipefail

SKILL_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="${HOME}/.local/share/briar/telegram-venv"
LOCAL_BIN="${HOME}/.local/bin"
CONFIG_DIR="${HOME}/.config/cursorpa"
SYSTEMD_DIR="${HOME}/.config/systemd/user"
UNIT="cursorpa-telegram-poll.service"

command -v uv >/dev/null 2>&1 || {
  echo "install-briar-telegram: uv is required (see TELEGRAM.md)" >&2
  exit 2
}
uv python find 3.12 >/dev/null 2>&1 || {
  echo "install-briar-telegram: Python 3.12 is required" >&2
  exit 2
}

mkdir -p "${VENV%/*}" "${LOCAL_BIN}" "${CONFIG_DIR}" "${SYSTEMD_DIR}"
chmod 700 "${CONFIG_DIR}"

uv venv --python 3.12 "${VENV}"
uv pip install \
  --python "${VENV}/bin/python" \
  -r "${SKILL_DIR}/requirements-telegram.txt"
uv pip check --python "${VENV}/bin/python"

chmod +x \
  "${SKILL_DIR}/scripts/briar-telegram" \
  "${SKILL_DIR}/scripts/briar-telegram.py"
ln -sfn "${SKILL_DIR}/scripts/briar-telegram" "${LOCAL_BIN}/briar-telegram"

# Missing and empty both deny all group/channel sends. Create the explicit
# empty policy on first install, but never overwrite live authorization.
if [[ ! -e "${CONFIG_DIR}/telegram-allowed-groups.json" ]]; then
  install -m 600 \
    "${SKILL_DIR}/telegram-allowed-groups.example.json" \
    "${CONFIG_DIR}/telegram-allowed-groups.json"
fi

install -m 644 "${SKILL_DIR}/systemd/${UNIT}" "${SYSTEMD_DIR}/${UNIT}"
systemctl --user daemon-reload

cat <<EOF
Briar Telegram runtime installed.

Next:
  1. Open the separately approved bot and press Start.
  2. Run: capture-secret BRIAR_TELEGRAM_BOT_TOKEN
  3. Run: briar-telegram get-me
  4. Message the bot, then run:
     briar-telegram discover --write-alex-identity
  5. When Alex asks, self-test only to alex:
     briar-telegram send --to alex --text "Briar Telegram self-test"
  6. Optional receiver: systemctl --user enable --now ${UNIT}

No Telegram service was started and no existing identity or allowlist was overwritten.
EOF
