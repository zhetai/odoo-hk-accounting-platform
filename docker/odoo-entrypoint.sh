#!/bin/bash
# Render the small Odoo config template from environment variables, then hand
# over to the official image entrypoint. Odoo 18 does not expand ${VAR} in its
# configuration file, so rendering here keeps secrets out of docker-compose.yml.
set -euo pipefail

if [[ "${1:-}" == "odoo" || "${1:-}" == -* || $# -eq 0 ]]; then
    : "${ODOO_ADMIN_PASSWD:?ODOO_ADMIN_PASSWD is required}"
    : "${ODOO_DB_NAME:?ODOO_DB_NAME is required}"
    : "${ODOO_DB_USER:?ODOO_DB_USER is required}"

    python3 - <<'PY'
import os
from pathlib import Path

template = Path("/etc/odoo/odoo.conf.template").read_text(encoding="utf-8")
replacements = {
    "${ODOO_ADMIN_PASSWD}": os.environ["ODOO_ADMIN_PASSWD"],
    "${ODOO_DB_NAME}": os.environ["ODOO_DB_NAME"],
    "${ODOO_DB_USER}": os.environ["ODOO_DB_USER"],
}
for placeholder, value in replacements.items():
    template = template.replace(placeholder, value)

target = Path("/tmp/odoo.conf")
target.write_text(template, encoding="utf-8")
target.chmod(0o600)
PY

    export ODOO_RC=/tmp/odoo.conf
    if [[ $# -eq 0 ]]; then
        exec /entrypoint.sh odoo
    fi
    exec /entrypoint.sh "$@"
fi

# Allow maintenance commands such as `docker compose run --rm odoo sh`.
exec "$@"
