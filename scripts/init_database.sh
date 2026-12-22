#!/usr/bin/env bash
# Create the PostgreSQL database (if needed) and install Odoo's base module once.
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

echo "Starting PostgreSQL and waiting for it to become healthy..."
docker compose up -d --wait postgres

echo "Ensuring database '${DB_NAME}' exists..."
DB_EXISTS="$(docker compose exec -T postgres psql \
    -U "${POSTGRES_USER:-odoo}" -d postgres -tAc \
    "SELECT 1 FROM pg_database WHERE datname = '${DB_NAME}'")"
if [[ "${DB_EXISTS}" != "1" ]]; then
    docker compose exec -T postgres createdb -U "${POSTGRES_USER:-odoo}" "${DB_NAME}"
fi

echo "Installing Odoo base module into '${DB_NAME}'..."
docker compose run --rm --no-deps odoo \
    odoo -d "${DB_NAME}" -i base --without-demo=all --stop-after-init

echo
echo "Database initialized. Next steps:"
echo "  1. docker compose up -d"
echo "  2. ./scripts/set_admin_password.sh"
echo "  3. Open http://localhost and complete Accounting setup."
