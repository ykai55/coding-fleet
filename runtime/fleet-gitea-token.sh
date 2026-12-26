#!/bin/sh
set -eu

token=${GITEA_TOKEN:-}
if [ -z "$token" ]; then
  echo 'GITEA_TOKEN is required' >&2
  exit 1
fi

repo=${1:-"$HOME/src/lllw"}
if [ ! -d "$repo/.git" ]; then
  echo "not a git repository: $repo" >&2
  exit 1
fi

api=${GITEA_API:-https://git.lllw.cc/api/v1}
profile=$(curl -fsS -H "Authorization: token $token" "$api/user") || {
  echo 'Gitea token validation failed; create it with read:user, write:repository and write:issue scopes' >&2
  exit 1
}
login=$(printf '%s' "$profile" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("login") or "")')
if [ -z "$login" ]; then
  echo 'Gitea did not return a login for this token' >&2
  exit 1
fi

origin=$(git -C "$repo" remote get-url origin)
case "$origin" in
  https://*) ;;
  *) echo "origin must be an HTTPS URL: $origin" >&2; exit 1 ;;
esac

cred_dir="$HOME/.config/coding-fleet"
cred_file="$cred_dir/gitea-credentials"
mkdir -p "$cred_dir"
chmod 700 "$cred_dir"
umask 077
LOGIN="$login" TOKEN="$token" ORIGIN="$origin" python3 -c '
import os, urllib.parse
login = urllib.parse.quote(os.environ["LOGIN"], safe="")
token = urllib.parse.quote(os.environ["TOKEN"], safe="")
url = urllib.parse.urlsplit(os.environ["ORIGIN"])
path = url.path.rstrip("/")
print(f"https://{login}:{token}@{url.netloc}")
print(f"https://{login}:{token}@{url.netloc}{path}")
' > "$cred_file"
chmod 600 "$cred_file"

git -C "$repo" config --local --replace-all credential.helper "store --file=$cred_file"
git -C "$repo" config --local credential.useHttpPath false
GIT_TERMINAL_PROMPT=0 git -C "$repo" ls-remote --heads origin >/dev/null

printf 'configured Gitea HTTPS credentials for %s\n' "$login"
