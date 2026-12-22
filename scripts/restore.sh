#!/usr/bin/env bash
# DESTRUCTIVE: replace the current database and Odoo filestore with a backup.
# Usage: ./scripts/restore.sh [--yes] backups/odoo_db_YYYYMMDD_HHMMSS.sql.gz \
#                              backups/odoo_filestore_YYYYMMDD_HHMMSS.tar.gz
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_DIR}"

ASSUME_YES=0
if [[ "${1:-}" == "--yes" ]]; then
    ASSUME_YES=1
    shift
fi

if [[ $# -ne 2 ]]; then
    echo "Usage: $0 [--yes] <database.sql.gz> <filestore.tar.gz>" >&2
    exit 2
fi

DB_BACKUP="$1"
FILESTORE_BACKUP="$2"

if [[ ! -f "${DB_BACKUP}" || ! -f "${FILESTORE_BACKUP}" ]]; then
    echo "Both backup files must exist." >&2
    exit 1
fi

if [[ ! -f .env ]]; then
    echo "Missing .env." >&2
    exit 1
fi

gzip -t "${DB_BACKUP}"
gzip -t "${FILESTORE_BACKUP}"

if [[ "${ASSUME_YES}" -ne 1 ]]; then
    read -r -p "This will replace the current database and filestore. Type RESTORE to continue: " CONFIRM
    if [[ "${CONFIRM}" != "RESTORE" ]]; then
        echo "Aborted."
        exit 1
    fi
fi

set -a
# shellcheck disable=SC1091
source .env
set +a

DB_NAME="${POSTGRES_DB:-odoo}"
DB_USER="${POSTGRES_USER:-odoo}"

echo "Stopping Odoo and Nginx..."
docker compose stop odoo nginx

echo "Recreating database ${DB_NAME}..."
docker compose exec -T postgres dropdb -U "${DB_USER}" --if-exists --force "${DB_NAME}"
docker compose exec -T postgres createdb -U "${DB_USER}" "${DB_NAME}"

echo "Restoring database..."
gunzip -c "${DB_BACKUP}" | docker compose exec -T postgres \
    psql -v ON_ERROR_STOP=1 -U "${DB_USER}" -d "${DB_NAME}" >/dev/null

echo "Restoring Odoo filestore..."
docker compose run --rm --no-deps -T odoo sh -c \
    'rm -rf /var/lib/odoo/filestore && tar xzf - -C /var/lib/odoo' < "${FILESTORE_BACKUP}"

echo "Starting the stack..."
docker compose up -d

echo "Restore complete."
