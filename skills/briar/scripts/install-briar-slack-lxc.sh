#!/usr/bin/env bash
set -euo pipefail

[[ ${EUID} -eq 0 ]] || {
  echo 'install-briar-slack-lxc: must run as root' >&2
  exit 2
}
[[ $# -eq 1 ]] || {
  echo 'usage: install-briar-slack-lxc.sh SOURCE_DIRECTORY' >&2
  exit 2
}

source_directory=$(readlink -f -- "$1")
[[ -d ${source_directory} && ! -L ${source_directory} ]] || {
  echo 'install-briar-slack-lxc: source must be a regular directory' >&2
  exit 2
}

# The private source profile is mandatory; refuse before changing the host.
require_private_profile() {
  local profile="$1/scripts/briar_slack_site.py"
  [[ -f ${profile} && ! -L ${profile} ]] || {
    echo 'install-briar-slack-lxc: trusted private source profile missing' >&2
    return 2
  }
  local profile_mode
  profile_mode=$(stat -c '%a' -- "${profile}")
  (( (8#${profile_mode} & 0022) == 0 )) || {
    echo 'install-briar-slack-lxc: private profile must not be group/world writable' >&2
    return 2
  }
}
require_private_profile "${source_directory}"

install_root=/opt/briar-slack
config_root=/etc/briar-slack
state_root=/var/lib/briar-slack

getent group briar-slack >/dev/null || groupadd --system briar-slack
id briar-slack >/dev/null 2>&1 || useradd \
  --system --gid briar-slack --home-dir "${state_root}" --shell /usr/sbin/nologin briar-slack

install -d -o root -g root -m 0755 "${install_root}"
install -d -o root -g briar-slack -m 0750 "${config_root}"
install -d -o briar-slack -g briar-slack -m 0700 "${state_root}"
install -m 0755 "${source_directory}/scripts/briar-slack.py" "${install_root}/briar-slack.py"
install -m 0644 "${source_directory}/scripts/briar_slack_home.py" "${install_root}/briar_slack_home.py"
install -m 0644 "${source_directory}/scripts/briar_slack_privilege.py" \
  "${install_root}/briar_slack_privilege.py"
install -m 0644 "${source_directory}/scripts/briar_passkey_receipt.py" \
  "${install_root}/briar_passkey_receipt.py"
install -m 0644 "${source_directory}/scripts/briar_slack_verifier.py" \
  "${install_root}/briar_slack_verifier.py"
install -m 0644 "${source_directory}/scripts/briar_slack_operator.py" \
  "${install_root}/briar_slack_operator.py"
install -m 0644 "${source_directory}/scripts/briar_slack_post.py" \
  "${install_root}/briar_slack_post.py"
install -m 0755 "${source_directory}/scripts/install-briar-slack-credential.sh" \
  /usr/local/sbin/briar-install-slack-credential
install -m 0644 "${source_directory}/SLACK.md" "${install_root}/SLACK.md"
install -m 0644 "${source_directory}/requirements-slack.txt" "${install_root}/requirements-slack.txt"
python3.12 -m venv "${install_root}/venv"
"${install_root}/venv/bin/pip" install --disable-pip-version-check \
  -r "${install_root}/requirements-slack.txt"
"${install_root}/venv/bin/pip" check
chown -R root:root "${install_root}"
find "${install_root}" -type d -exec chmod go-w {} +
find "${install_root}" -type f -exec chmod go-w {} +
install -o root -g briar-slack -m 0640 \
  "${source_directory}/scripts/briar_slack_site.py" "${install_root}/briar_slack_site.py"
install -m 0644 "${source_directory}/systemd/briar-slack.service" \
  /etc/systemd/system/briar-slack.service
systemctl daemon-reload

echo 'Briar Slack LXC runtime installed but not enabled or started.'

