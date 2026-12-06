#!/usr/bin/env bash
set -euo pipefail

[[ ${EUID} -eq 0 ]] || {
  echo 'install-briar-slack-credential: must run as root' >&2
  exit 2
}
[[ $# -eq 1 ]] || {
  echo 'usage: install-briar-slack-credential bot|app|codex < secret-on-stdin' >&2
  exit 2
}

case "$1" in
  bot)
    credential_name=slack-bot-token
    target=/etc/credstore.encrypted/briar-slack-bot-token.cred
    prefix=xoxb-
    ;;
  app)
    credential_name=slack-app-token
    target=/etc/credstore.encrypted/briar-slack-app-token.cred
    prefix=xapp-
    ;;
  codex)
    credential_name=codex-api-key
    target=/etc/credstore.encrypted/briar-codex-api-key.cred
    prefix=sk-
    ;;
  *)
    echo 'usage: install-briar-slack-credential bot|app|codex < secret-on-stdin' >&2
    exit 2
    ;;
esac

credential_dir=/etc/credstore.encrypted
[[ -d ${credential_dir} && ! -L ${credential_dir} ]] || {
  echo 'encrypted credential directory is unavailable' >&2
  exit 2
}
[[ ! -e ${target} && ! -L ${target} ]] || {
  echo 'credential already exists; use the documented rotation procedure' >&2
  exit 2
}

umask 077
scratch=$(mktemp -d "${credential_dir}/.briar-slack.XXXXXX")
cleanup() {
  rm -rf -- "${scratch}"
}
trap cleanup EXIT

python3.12 -c '
import re
import sys

prefix = sys.argv[1].encode()
value = sys.stdin.buffer.read().strip()
if not 10 <= len(value) <= 512 or not value.startswith(prefix):
    raise SystemExit("credential input is malformed")
if not re.fullmatch(rb"\S+", value):
    raise SystemExit("credential input is malformed")
sys.stdout.buffer.write(value)
' "${prefix}" | systemd-creds encrypt --name="${credential_name}" - "${scratch}/credential" >/dev/null

chown root:root "${scratch}/credential"
chmod 0600 "${scratch}/credential"
mv -T -- "${scratch}/credential" "${target}"
echo "installed encrypted ${credential_name} credential"

