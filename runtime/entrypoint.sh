#!/bin/sh
set -eu
umask 077
unset OPENCODE_CONFIG_DIR
export TMPDIR=/run/opencode-tmp
if [ -z "${OPENCHAMBER_UI_PASSWORD:-}" ]; then
  echo 'OPENCHAMBER_UI_PASSWORD is required.' >&2
  exit 1
fi
if [ -n "${OPENCODE_CONFIG:-}${OPENCODE_CONFIG_CONTENT:-}${XDG_CONFIG_HOME:-}" ]; then
  echo 'Runtime requires standard global config paths; remove custom config environment variables.' >&2
  exit 1
fi
fleet-config start
node /opt/coding-fleet/platform-auth.mjs
if ! /opt/coding-fleet/seed-lllw.sh; then
  echo 'lllw seed failed; continuing without the default checkout' >&2
fi
exec bun /opt/openchamber/packages/web/build/bin/cli.js serve --foreground --port 3000
