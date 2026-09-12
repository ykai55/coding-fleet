#!/bin/sh
set -eu
umask 077
unset OPENCODE_CONFIG_DIR
if [ -z "${OPENCHAMBER_UI_PASSWORD:-}" ]; then
  echo 'OPENCHAMBER_UI_PASSWORD is required.' >&2
  exit 1
fi
if [ -n "${OPENCODE_CONFIG:-}${OPENCODE_CONFIG_CONTENT:-}${XDG_CONFIG_HOME:-}" ]; then
  echo 'Runtime requires standard global config paths; remove custom config environment variables.' >&2
  exit 1
fi
fleet-config start
exec bun /opt/openchamber/packages/web/bin/cli.js serve --foreground --port 3000
