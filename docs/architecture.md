# Architecture and design notes

## Components

| Component | Responsibility | Boundary |
|---|---|---|
| Nginx | Public HTTP entry point, static caching, websocket proxy, security headers | Published on port 80 |
| Odoo 18 | Accounting UI, ERP data model, XML-RPC API | Internal `odoo:8069/8072` |
| PostgreSQL 16 | Transactional storage for Odoo | Internal `postgres:5432` |
| Airwallex fetch script | API authentication, pagination, FX normalization | Runs as a scheduled job |
| Airwallex Odoo importer | Duplicate detection, entry construction, analytic allocation | XML-RPC into Odoo |
| `hk_offshore_claim` addon | Period aggregation and CSV working paper | Runs inside Odoo |
| Paperclip Worker | Document upload, metadata, signed downloads | Separate Cloudflare deployment |
| R2 / D1 | Document objects and searchable metadata | Cloudflare managed services |

## Data flow

1. A scheduled job runs `scripts/airwallex_fetch.py` with a UTC date window.
2. The script authenticates, pages through settlements, converts each item with
   an explicit HKD rate, and writes normalized JSON.
3. `scripts/airwallex_to_odoo.py` authenticates to Odoo over XML-RPC, resolves
   accounts/journal/analytic IDs, and checks `account.move.ref` before creating
   entries.
4. Odoo stores the entries in PostgreSQL.
5. Accountants review and post entries. The offshore addon reads posted items
   and their analytic distributions.
6. Supporting contracts and invoices can be uploaded to the Worker and linked
   to a project via the sanitized `bid_id`.

## Design decisions

### XML-RPC instead of direct database writes

The integration creates Odoo records through its public XML-RPC API. It avoids
writing to PostgreSQL directly, preserves Odoo's access controls and model
logic, and keeps the scripts independent of Odoo's internal ORM.

### Explicit FX table

A missing exchange rate is an error. This is safer than defaulting to 1.0 for
unknown currencies. In production, the rate table should come from a controlled
feed and the rate used should be retained with the entry or import batch.

### Idempotent import refs

Odoo's `ref` field is used as the import key. Re-running the importer after a
partial failure skips already-created entries. The short ID prefix is convenient
for review; if your Airwallex IDs share long prefixes, increase the prefix
length or store the full ID in a dedicated field.

### Analytic allocation, not text parsing

The `bid_id` is used only to locate an analytic account. Actual allocation is
then stored in Odoo's standard analytic distribution on the journal lines. That
keeps the analysis native to Odoo and avoids a parallel project ledger.

### Separate optional document vault

The Worker is deliberately decoupled from the Odoo Compose stack. It can be
deployed, rotated, or removed without changing the ERP deployment. Its
management API is token-protected; downloads use HMAC-signed, time-limited
links.

### Configuration and secrets

- Secrets live in `.env` for local Compose and in Cloudflare secrets for the
  Worker.
- `.env.example` contains placeholders only.
- The Odoo entrypoint renders the config inside the container and sets mode
  `0600`.
- Databases and backups are not part of the repository.

## Failure modes

| Failure | Behaviour |
|---|---|
| Airwallex auth failure | The fetch exits non-zero before writing output |
| Missing FX rate | The fetch fails for that run |
| Odoo auth failure | The importer exits non-zero |
| Missing account/journal | A clear error identifies the missing code |
| Duplicate move | The transaction is skipped and counted |
| Unbalanced values | The entry builder raises before touching Odoo |
| Database restore | Requires explicit `RESTORE` confirmation unless `--yes` |

## Out of scope

Invoice matching, payment allocation/reconciliation, tax calculation, bank
statement import, multi-entity consolidation, and a complete production backup
strategy (offsite encryption, key management, monitoring) are intentionally not
claimed by this public reference implementation.
