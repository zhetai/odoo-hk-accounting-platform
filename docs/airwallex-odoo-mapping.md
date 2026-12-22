# Airwallex → Odoo mapping

## 1. Fetch

`scripts/airwallex_fetch.py` authenticates with the Airwallex client ID and API
key, requests settled payments for a UTC time window, and follows the API's
`next_page.url` pagination.

Environment variables:

| Variable | Purpose |
|---|---|
| `AIRWALLEX_CLIENT_ID` | Airwallex client ID |
| `AIRWALLEX_API_KEY` | Airwallex API key |
| `AIRWALLEX_API_BASE` | Defaults to `https://api.airwallex.com/api/v1` |
| `AIRWALLEX_SETTLED_PATH` | Defaults to `/payments/settled` |
| `HKD_RATES` | JSON map of currency → HKD rate, or path to a JSON file |

The endpoint and response contract can vary by account and API version, so both
the base URL and settled-payment path are configurable. Confirm them against the
API version enabled for your Airwallex account.

## 2. Normalize

Each API item is converted into this structure:

```json
{
  "airwallex_id": "pay_1234567890abcdef",
  "txn_date": "2026-01-15",
  "currency": "USD",
  "amount": 100.0,
  "fee": 3.0,
  "fx_rate": 7.8,
  "amount_hkd": 780.0,
  "fee_hkd": 23.4,
  "net_hkd": 756.6,
  "bid_id": "bid_HK01",
  "descriptor": "Invoice for bid_HK01 / Example Brand",
  "status": "SETTLED"
}
```

Rules:

- `fee_amount` is treated as a positive cost (`abs`).
- `amount_hkd = amount × fx_rate`; fee and net are converted the same way.
- HKD is always `1`.
- A non-HKD currency without a configured rate is a hard error. There is no
  implicit or stale fallback rate.
- `bid_id` is extracted from the descriptor using
  `\b(?:BD-\d{8}-\d{2,}|bid[_-][A-Za-z0-9]+)\b`.
- Malformed dates and missing transaction IDs are rejected.

## 3. Journal entry

For a positive customer receipt, the importer creates a balanced entry:

| Odoo account | Debit | Credit |
|---|---:|---:|
| Bank (`--bank-account`, default `1020`) | net HKD | |
| Bank fees (`--fee-account`, default `5090`) | fee HKD | |
| Revenue (`--income-account`, default `4020`) | | gross HKD |
| **Total** | **gross HKD** | **gross HKD** |

Other properties:

| Property | Value |
|---|---|
| Model | `account.move` |
| Type | `entry` |
| Reference | `AW-` + first 12 characters of `airwallex_id` |
| Journal | Code from `--journal` (default `BNK1`) |
| State | Draft unless `--post` is supplied |
| Duplicate check | `account.move.ref` |
| Analytic allocation | 100% to the first analytic account whose name/code contains `bid_id` |
| Partner | Optional; created from the descriptor only with `--create-partners` |

The importer reads the company currency and refuses to run unless it is HKD,
unless `--allow-non-hkd-company` is explicitly supplied. This avoids silently
treating HKD amounts as another company currency.

## 4. Deliberate limitations

- Refunds, chargebacks, and negative settlements are not auto-posted by this
  reference workflow. Extend the sign handling and accounting policy before
  using it for those cases.
- The descriptor is used as a simple partner/document hint. It is not a
  substitute for invoice matching or a full reconciliation engine.
- The fee line uses the `Bank fees` account. If your chart uses separate
  processing-fee accounts for different payment methods, add a mapping.
- FX is explicit. In production, populate `HKD_RATES` from a controlled rate
  source and retain the rate and timestamp used for each entry.
- Taxes, withholding, and invoice-level GST/VAT logic are outside this scope.

## 5. Dry-run checklist

```bash
python scripts/airwallex_to_odoo.py \
  --db odoo --user admin --dry-run --json airwallex_transactions.json
```

Verify:

1. the bank and fee accounts and the journal code exist;
2. the company currency is HKD;
3. the analytic accounts for the `bid_id` values are unique;
4. totals agree with the Airwallex settlement report;
5. you are comfortable with the fee treatment before posting.
