#!/usr/bin/env bash
set -euo pipefail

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

# Keep the private bootstrap and canonical implementation in their source-tree
# relationship. Flat copying loses the package paths used by thin delegates.
# This function has no host/account/service operations and can be rehearsed in
# a disposable directory. Calling it still writes its explicitly chosen target.
install_slack_payload() {
  local source_directory="$1" canonical_scripts="$2" target="$3" name directory
  local private_root="${target}/skills/communication/briar/scripts"
  local public_root="${target}/skills/packages/agent-communication-workflows/skills/briar/scripts"
  local -a scripts=(briar-slack.py briar_slack_home.py briar_slack_privilege.py
    briar_passkey_receipt.py briar_slack_verifier.py briar_slack_operator.py
    briar_slack_post.py briar-slack install-briar-slack-credential.sh)
  [[ ${target} == /* && ${target} != / ]] || {
    echo 'install-briar-slack-lxc: payload target must be an absolute non-root directory' >&2
    return 2
  }
  require_private_profile "${source_directory}" || return 2
  for directory in "${source_directory}/scripts" "${canonical_scripts}"; do
    for name in "${scripts[@]}"; do
      [[ -f "${directory}/${name}" && ! -L "${directory}/${name}" ]] || {
        echo "install-briar-slack-lxc: payload source missing or symlink: ${directory}/${name}" >&2
        return 2
      }
    done
  done
  [[ -f "${canonical_scripts}/home_event.py" && ! -L "${canonical_scripts}/home_event.py" ]] || {
    echo 'install-briar-slack-lxc: canonical Home-event dependency missing or symlink' >&2
    return 2
  }
  # Never install through a pre-existing directory symlink.
  for directory in "${target}" "${target}/skills" "${target}/skills/communication" \
    "${target}/skills/communication/briar" "${private_root}" \
    "${target}/skills/packages" "${target}/skills/packages/agent-communication-workflows" \
    "${target}/skills/packages/agent-communication-workflows/skills" \
    "${target}/skills/packages/agent-communication-workflows/skills/briar" "${public_root}"; do
    [[ ! -L "${directory}" ]] || {
      echo 'install-briar-slack-lxc: payload directory must not be a symlink' >&2
      return 2
    }
  done
  for directory in "${private_root}" "${public_root}"; do
    for name in "${scripts[@]}" briar_slack_site.py home_event.py; do
      [[ ! -L "${directory}/${name}" ]] || {
        echo 'install-briar-slack-lxc: payload destination must not be a symlink' >&2
        return 2
      }
    done
  done
  install -d -m 0755 "${private_root}" "${public_root}"
  for name in "${scripts[@]}"; do
    install -m 0755 "${source_directory}/scripts/${name}" "${private_root}/${name}"
    install -m 0755 "${canonical_scripts}/${name}" "${public_root}/${name}"
    ln -sfn -- "skills/communication/briar/scripts/${name}" "${target}/${name}"
  done
  install -m 0644 "${canonical_scripts}/home_event.py" "${public_root}/home_event.py"
  install -m 0640 "${source_directory}/scripts/briar_slack_site.py" "${private_root}/briar_slack_site.py"
  ln -sfn -- skills/communication/briar/scripts/briar_slack_site.py "${target}/briar_slack_site.py"
}

main() {
  [[ ${EUID} -eq 0 ]] || {
    echo 'install-briar-slack-lxc: must run as root' >&2
    return 2
  }
  [[ $# -eq 1 ]] || {
    echo 'usage: install-briar-slack-lxc.sh SOURCE_DIRECTORY' >&2
    return 2
  }
  local source_directory canonical_scripts
  source_directory=$(readlink -f -- "$1")
  [[ -d ${source_directory} && ! -L ${source_directory} ]] || {
    echo 'install-briar-slack-lxc: source must be a regular directory' >&2
    return 2
  }
  canonical_scripts=$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")
  require_private_profile "${source_directory}" || return 2
  local install_root=/opt/briar-slack config_root=/etc/briar-slack state_root=/var/lib/briar-slack

  getent group briar-slack >/dev/null || groupadd --system briar-slack
  id briar-slack >/dev/null 2>&1 || useradd \
    --system --gid briar-slack --home-dir "${state_root}" --shell /usr/sbin/nologin briar-slack
  install -d -o root -g root -m 0755 "${install_root}"
  install -d -o root -g briar-slack -m 0750 "${config_root}"
  install -d -o briar-slack -g briar-slack -m 0700 "${state_root}"
  install_slack_payload "${source_directory}" "${canonical_scripts}" "${install_root}"
  ln -sfn -- "${install_root}/install-briar-slack-credential.sh" /usr/local/sbin/briar-install-slack-credential
  install -m 0644 "${source_directory}/SLACK.md" "${install_root}/SLACK.md"
  install -m 0644 "${source_directory}/requirements-slack.txt" "${install_root}/requirements-slack.txt"
  python3.12 -m venv "${install_root}/venv"
  "${install_root}/venv/bin/pip" install --disable-pip-version-check -r "${install_root}/requirements-slack.txt"
  "${install_root}/venv/bin/pip" check
  chown -R root:root "${install_root}"
  find "${install_root}" -type d -exec chmod go-w {} +
  find "${install_root}" -type f -exec chmod go-w {} +
  install -o root -g briar-slack -m 0640 \
    "${source_directory}/scripts/briar_slack_site.py" \
    "${install_root}/skills/communication/briar/scripts/briar_slack_site.py"
  install -m 0644 "${source_directory}/systemd/briar-slack.service" /etc/systemd/system/briar-slack.service
  systemctl daemon-reload
  echo 'Briar Slack LXC runtime installed but not enabled or started.'
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
  main "$@"
fi
