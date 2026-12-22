#!/usr/bin/env bash
# Dump PostgreSQL plus Odoo's filestore into ./backups with restrictive permissions.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_DIR}"

if [[ ! -f .env ]]; then
    echo "Missing .env." >&2
    exit 1
fi

set -a
# shellcheck disable=SC1091
source .env
set +a

DB_NAME="${POSTGRES_DB:-odoo}"
DB_USER="${POSTGRES_USER:-odoo}"
BACKUP_DIR="${BACKUP_DIR:-${PROJECT_DIR}/backups}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-7}"
STAMP="$(date -u +%Y%m%d_%H%M%S)"
DB_FILE="${BACKUP_DIR}/odoo_db_${STAMP}.sql.gz"
FILESTORE_FILE="${BACKUP_DIR}/odoo_filestore_${STAMP}.tar.gz"

RUNNING_SERVICES="$(docker compose ps --services --status running)"
for service in postgres odoo; do
    if ! grep -qx "${service}" <<< "${RUNNING_SERVICES}"; then
        echo "Service '${service}' must be running before taking a backup." >&2
        exit 1
    fi
done

umask 077
mkdir -p "${BACKUP_DIR}"

echo "Dumping database ${DB_NAME}..."
docker compose exec -T postgres pg_dump \
    -U "${DB_USER}" -d "${DB_NAME}" \
    --no-owner --no-acl | gzip -9 > "${DB_FILE}"

echo "Archiving Odoo filestore..."
if docker compose exec -T odoo test -d /var/lib/odoo/filestore; then
    docker compose exec -T odoo tar czf - -C /var/lib/odoo filestore > "${FILESTORE_FILE}"
else
    echo "Filestore directory not present; writing an empty archive."
    tar czf "${FILESTORE_FILE}" -T /dev/null
fi

echo "Removing backups older than ${RETENTION_DAYS} days..."
find "${BACKUP_DIR}" -maxdepth 1 -type f \
    \( -name 'odoo_db_*.sql.gz' -o -name 'odoo_filestore_*.tar.gz' \) \
    -mtime "+${RETENTION_DAYS}" -delete

echo "Backup complete:"
echo "  ${DB_FILE} ($(du -h "${DB_FILE}" | cut -f1))"
echo "  ${FILESTORE_FILE} ($(du -h "${FILESTORE_FILE}" | cut -f1))"
