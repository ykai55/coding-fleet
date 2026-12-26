#!/bin/sh
set -eu

repo_url='ssh://git@git.lllw.cc:222/lllw/lllw.git'
https_url='https://git.lllw.cc/lllw/lllw.git'
key='/opt/coding-fleet/secrets/lllw_deploy_key'
known_hosts='/opt/coding-fleet/secrets/lllw_known_hosts'
dest="$HOME/src/lllw"

# Never overwrite an existing checkout or a user-created directory.
if [ ! -e "$dest" ]; then
  if [ ! -r "$key" ] || [ ! -r "$known_hosts" ]; then
    echo 'lllw seed: deploy key or known_hosts is missing' >&2
    exit 1
  fi

  mkdir -p "$HOME/src"
  tmp="$HOME/src/.lllw-seed-$$"
  trap 'rm -rf "$tmp"' EXIT INT TERM
  GIT_TERMINAL_PROMPT=0 \
  GIT_SSH_COMMAND="ssh -i $key -o IdentitiesOnly=yes -o UserKnownHostsFile=$known_hosts -o StrictHostKeyChecking=yes" \
    timeout 120 git clone --quiet "$repo_url" "$tmp"
  if [ ! -e "$dest" ]; then
    mv "$tmp" "$dest"
  fi
  trap - EXIT INT TERM
  echo 'lllw seed: cloned repository to ~/src/lllw' >&2
fi

if [ -x /usr/local/bin/fleet-gitea-token ]; then
  mkdir -p "$HOME/.local/bin"
  cp /usr/local/bin/fleet-gitea-token "$HOME/.local/bin/fleet-gitea-token"
  chmod 755 "$HOME/.local/bin/fleet-gitea-token"
fi

if [ -d "$dest/.git" ]; then
  current_url=$(git -C "$dest" remote get-url origin 2>/dev/null || true)
  if [ "$current_url" = "$repo_url" ]; then
    git -C "$dest" remote set-url origin "$https_url"
    echo 'lllw seed: switched origin to HTTPS' >&2
  fi
  python3 /opt/coding-fleet/register-lllw-project.py
fi
