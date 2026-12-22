#!/usr/bin/env bash
# Set the Odoo `admin` user password without putting it on the command line.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_DIR}"

if [[ ! -f .env ]]; then
    echo "Missing .env. Copy .env.example to .env and edit the passwords first." >&2
    exit 1
fi

set -a
# shellcheck disable=SC1091
source .env
set +a

DB_NAME="${POSTGRES_DB:-odoo}"

while true; do
    IFS= read -r -s -p "New Odoo admin password (minimum 12 characters): " NEW_ADMIN_PASSWORD
    printf '\n'
    if [[ ${#NEW_ADMIN_PASSWORD} -ge 12 ]]; then
        break
    fi
    echo "Password is too short; try again." >&2
done

export NEW_ADMIN_PASSWORD
trap 'unset NEW_ADMIN_PASSWORD' EXIT

docker compose run --rm -T -e NEW_ADMIN_PASSWORD odoo \
    odoo shell -d "${DB_NAME}" <<'PY'
import os

admin = env.ref("base.user_admin")
admin.write({"password": os.environ["NEW_ADMIN_PASSWORD"]})
env.cr.commit()
print(f"Password updated for Odoo user '{admin.login}'.")
PY
