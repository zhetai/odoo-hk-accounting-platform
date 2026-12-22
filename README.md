# Odoo 18 Accounting Platform for a Hong Kong Services Company

A sanitized, portfolio-grade reference implementation of an accounting workflow
for a Hong Kong cross-border services business. It combines an Odoo 18 stack,
a Hong Kong SME-FRS chart of accounts, Airwallex settlement ingestion, an
offshore-claim working-paper module, and a Cloudflare document vault.

> **Public showcase:** This repository is a client-neutral derivative of a
> private build. Client names, production domains, credentials, transaction
> data, and internal notes have been removed. It is a reference implementation,
> not a live client deployment or tax advice.

[![CI](https://github.com/zhetai/odoo-hk-accounting-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/zhetai/odoo-hk-accounting-platform/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Odoo](https://img.shields.io/badge/Odoo-18-714B67)](https://www.odoo.com)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB)](https://www.python.org)

## What this demonstrates

- **Odoo 18 deployment** with PostgreSQL 16 and an Nginx reverse proxy in Docker
  Compose.
- **Accounting data migration** using a standard-library XML-RPC importer for
  an SME-FRS Hong Kong chart of accounts.
- **Payment reconciliation automation** that turns Airwallex settlements into
  balanced, idempotent Odoo journal entries.
- **Analytic / project accounting** so revenue, subcontract costs, and fees can
  be traced to a project or audit ID.
- **Audit working papers** generated from posted journal items and exported as
  CSV.
- **Cloudflare Workers, R2, and D1** integration for storing supporting
  documents with time-limited download links.
- **Operational controls**: healthchecks, loopback-only application ports,
  secret isolation, database/filestore backups, restore script, and a test
  suite.

## Architecture

```mermaid
flowchart LR
    A[Airwallex settled payments] --> B[airwallex_fetch.py]
    B --> C[normalized JSON]
    C --> D[airwallex_to_odoo.py]
    D -->|XML-RPC| E[Odoo 18]
    E --> F[(PostgreSQL 16)]
    G[Browser] --> H[Nginx :80] --> E
    E --> I[hk_offshore_claim addon]
    I --> J[Offshore claim schedule / CSV]
    E -->|attachments| K[Cloudflare Worker]
    K --> L[(R2 documents)]
    K --> M[(D1 metadata)]
```

The Nginx front end is the only published service. Odoo's HTTP/websocket ports
and PostgreSQL are not exposed on the host.

## Repository layout

```text
.
├── docker-compose.yml            Odoo 18 + PostgreSQL 16 + Nginx
├── .env.example                  Placeholder-only environment template
├── config/
│   ├── odoo.conf.template        Rendered by the container entrypoint
│   └── nginx.conf                Reverse proxy and websocket routing
├── docker/
│   └── odoo-entrypoint.sh        Renders Odoo config, then calls the official entrypoint
├── chart-of-accounts/
│   ├── sme-frs-hk-coa.csv        Odoo-18-shaped chart of accounts
│   └── import_coa.py             Idempotent XML-RPC importer
├── scripts/
│   ├── airwallex_fetch.py        Fetch + normalize settled payments
│   ├── airwallex_to_odoo.py      Build and create balanced account.move entries
│   ├── init_database.sh          First-run database initialization
│   ├── set_admin_password.sh     Set the admin user password without CLI exposure
│   ├── backup.sh                 PostgreSQL + filestore backup
│   └── restore.sh                Destructive restore with confirmation
├── odoo-addons/
│   └── hk_offshore_claim/        Offshore claim schedule addon
├── cloudflare/paperclip/         R2 + D1 document vault Worker
├── docs/                         Mapping, accounting, and architecture notes
├── tests/                        Unit and repository-hygiene tests
└── .github/workflows/ci.yml      Python tests, XML validation, TypeScript check
```

## Quick start

### Prerequisites

- Docker Engine / Docker Desktop with Compose v2
- Python 3.11+ for the standalone XML-RPC scripts
- Optional: a Cloudflare account for the document vault

Odoo and PostgreSQL run in containers; the Python scripts use only the standard
library.

### 1. Configure secrets

```bash
cp .env.example .env
# Generate two different values, for example:
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Set `POSTGRES_PASSWORD` and `ODOO_ADMIN_PASSWD` in `.env`. The Odoo master
password is **not** the `admin` user password.

### 2. Initialize Odoo

```bash
./scripts/init_database.sh
docker compose up -d
./scripts/set_admin_password.sh
```

Open <http://localhost>. A fresh database uses the `admin` login; the script in
the last step changes the password immediately.

Install **Accounting** and **Analytic Accounting** from the Apps menu, then
install **Hong Kong Offshore Claim Schedule** (the addon mounted from
`odoo-addons/`). After that, import the chart of accounts:

```bash
python chart-of-accounts/import_coa.py --url http://localhost --db odoo --user admin
```

The importer prompts for the password, or reads `ODOO_PASSWORD` if set. Add
your bank journal (default expected code: `BNK1`) before importing payments.

### 3. Import Airwallex settlements

```bash
export AIRWALLEX_CLIENT_ID="your-client-id"
export AIRWALLEX_API_KEY="your-api-key"
export HKD_RATES='{"USD": 7.80, "EUR": 8.45}'

python scripts/airwallex_fetch.py --days 1 --output airwallex_transactions.json
python scripts/airwallex_to_odoo.py --db odoo --user admin --dry-run
python scripts/airwallex_to_odoo.py --db odoo --user admin --post
```

`HKD_RATES` can be inline JSON or a path to a JSON file. HKD is always 1. Never
guess a rate: a currency without a configured rate causes the fetch to fail
rather than silently posting an incorrect amount.

The mapping and the exact journal entry shape are documented in
[docs/airwallex-odoo-mapping.md](docs/airwallex-odoo-mapping.md).

### 4. Generate the offshore-claim schedule

1. Create an analytic plan/account for each project or audit ID.
2. Put a `bid` / `BD-...` reference in an analytic account name or code.
3. On an entry, distribute the revenue line and related cost lines to that
   analytic account.
4. Open **Accounting → Reporting → Offshore Claim Schedule**, choose a period,
   generate the schedule, and export CSV.

Details and caveats are in
[docs/offshore-claim-guide.md](docs/offshore-claim-guide.md).

### 5. Deploy the document vault (optional)

The Worker in [cloudflare/paperclip](cloudflare/paperclip/README.md) stores
supporting PDFs/images in R2 with D1 metadata and HMAC-signed temporary
download links. It is intentionally a separate deployment with its own
`API_TOKEN` and `SIGNING_SECRET`.

### 6. Run the tests

```bash
python -m unittest discover -s tests -v
python -m compileall -q chart-of-accounts odoo-addons scripts tests
```

The suite includes unit tests for FX normalization, journal-entry balancing,
chart-of-accounts loading, XML/JSON validity, and a scan for accidentally
committed credential formats.

## Accounting design

### Journal entry

A USD 100.00 payment with a USD 3.00 fee at 7.80 HKD/USD becomes:

| Account | Debit (HKD) | Credit (HKD) |
|---|---:|---:|
| 1020 Bank | 756.60 | |
| 5090 Bank fees | 23.40 | |
| 4020 Revenue - offshore | | 780.00 |
| **Total** | **780.00** | **780.00** |

- `ref` is `AW-` plus the first 12 characters of the Airwallex transaction ID.
- Re-running the importer skips references that already exist.
- The bank, revenue, fee, and journal codes are configurable.
- Entries are created in draft unless `--post` is passed.
- Gross, fee, and net totals are checked before an entry is created.

### Analytics and the offshore schedule

`bid_id` is extracted from the payment descriptor with a regular expression. If
an analytic account name/code contains that ID, the revenue and fee lines are
allocated 100% to it. The offshore addon then aggregates **posted** P&L lines by
analytic account and GL account, respecting each line's analytic distribution
percentage. Tax lines, non-P&L accounts, and section/note rows are excluded.

The addon is an audit-preparation aid. It does not determine taxability; a Hong
Kong CPA or tax adviser must review the facts and documentation.

## Security and production notes

- `.env` is ignored; `.env.example` contains placeholders only.
- PostgreSQL and Odoo ports are not published to the host.
- Nginx sets conservative response headers and denies dotfiles.
- The Odoo master password is rendered into a mode-0600 config inside the
  container by the entrypoint, not committed to the repository.
- The backup script uses restrictive permissions; backups still contain
  sensitive financial data and should be encrypted and access-controlled.
- The Worker uses a bearer token for management endpoints and HMAC-signed
  download links. The signed link secret and API token are Cloudflare secrets.
- This public repository is checked by tests for common token formats; it does
  not contain production credentials.

## Scope and limitations

- The Airwallex endpoint paths and response shape can vary by account and API
  version. Both are configurable (`AIRWALLEX_API_BASE`,
  `AIRWALLEX_SETTLED_PATH`); confirm them against your Airwallex API version.
- FX conversion is intentionally explicit through `HKD_RATES`; there is no
  hidden fallback rate.
- The Compose stack serves HTTP on port 80. Add TLS at a load balancer, or use
  the companion infrastructure repository:
  [zhetai/odoo-docker-operations](https://github.com/zhetai/odoo-docker-operations).
- Chart setup still requires normal Odoo configuration (company, journals,
  taxes, bank account). The importer does not invent a complete tax
  configuration.
- The Worker is a single-token reference design. For a multi-user production
  deployment, put it behind Cloudflare Access or add per-tenant authorization.
- This repository does not ship sample client data or a live demo database.

## License

Repository code is MIT licensed. The Odoo addon under `odoo-addons/` retains
LGPL-3. See [LICENSE](LICENSE) and the addon manifest.
