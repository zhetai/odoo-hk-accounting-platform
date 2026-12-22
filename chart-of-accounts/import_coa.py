#!/usr/bin/env python3
"""Import the SME-FRS Hong Kong chart of accounts into Odoo 18.

Uses only the Python standard library. Run against the Nginx front end or a
local Odoo URL:

    python import_coa.py --url http://localhost --db odoo --user admin
"""
from __future__ import annotations

import argparse
import csv
import getpass
import io
import os
import sys
import xmlrpc.client
from pathlib import Path

ACCOUNT_TYPES = {
    "asset_receivable",
    "asset_cash",
    "asset_current",
    "asset_non_current",
    "asset_prepayments",
    "asset_fixed",
    "liability_payable",
    "liability_credit_card",
    "liability_current",
    "liability_non_current",
    "equity",
    "equity_unaffected",
    "income",
    "income_other",
    "expense",
    "expense_depreciation",
    "expense_direct_cost",
    "off_balance",
}

RECONCILABLE_TYPES = {"asset_receivable", "liability_payable", "asset_cash"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Import a Hong Kong SME-FRS chart of accounts into Odoo 18."
    )
    parser.add_argument("--url", default=os.getenv("ODOO_URL", "http://localhost"))
    parser.add_argument("--db", default=os.getenv("ODOO_DB", "odoo"))
    parser.add_argument("--user", default=os.getenv("ODOO_USER", "admin"))
    parser.add_argument("--password", default=os.getenv("ODOO_PASSWORD"))
    parser.add_argument("--company-id", type=int, default=None)
    parser.add_argument(
        "--csv",
        default=str(Path(__file__).with_name("sme-frs-hk-coa.csv")),
        help="Path to the chart-of-accounts CSV.",
    )
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def load_rows(path: str) -> list[dict[str, str]]:
    text = Path(path).read_text(encoding="utf-8-sig")
    data_lines = [
        line
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    reader = csv.DictReader(io.StringIO("\n".join(data_lines)))
    required = {"code", "name", "account_type"}
    if not reader.fieldnames or not required.issubset(reader.fieldnames):
        raise ValueError(f"CSV must contain columns: {sorted(required)}")

    rows = []
    seen: set[str] = set()
    for row in reader:
        code = (row.get("code") or "").strip()
        name = (row.get("name") or "").strip()
        account_type = (row.get("account_type") or "").strip()
        if not code or not name:
            raise ValueError(f"Missing code or name in row: {row}")
        if account_type not in ACCOUNT_TYPES:
            raise ValueError(f"Unsupported Odoo 18 account_type '{account_type}' for {code}")
        if code in seen:
            raise ValueError(f"Duplicate account code in CSV: {code}")
        seen.add(code)
        rows.append({"code": code, "name": name, "account_type": account_type})
    return rows


def get_company(models, uid, password, db, company_id: int | None) -> dict:
    fields = ["id", "name", "currency_id"]
    if company_id:
        companies = models.execute_kw(
            db, uid, password, "res.company", "read", [[company_id]], {"fields": fields}
        )
    else:
        companies = models.execute_kw(
            db, uid, password, "res.company", "search_read", [[]], {"fields": fields, "limit": 1}
        )
    if not companies:
        raise RuntimeError("No company found; pass --company-id explicitly.")
    return companies[0]


def import_coa(rows, models, uid, password, db, company_id: int, dry_run: bool) -> None:
    for row in rows:
        code = row["code"]
        domain = [("code", "=", code), ("company_ids", "in", [company_id])]
        existing_ids = models.execute_kw(
            db, uid, password, "account.account", "search", [domain], {"limit": 1}
        )
        desired_reconcile = row["account_type"] in RECONCILABLE_TYPES
        values = {
            "name": row["name"],
            "account_type": row["account_type"],
            "reconcile": desired_reconcile,
            "deprecated": False,
        }

        if existing_ids:
            current = models.execute_kw(
                db,
                uid,
                password,
                "account.account",
                "read",
                [existing_ids],
                {"fields": list(values.keys())},
            )[0]
            changes = {k: v for k, v in values.items() if current.get(k) != v}
            if not changes:
                print(f"  UNCHANGED {code} {row['name']}")
                continue
            if dry_run:
                print(f"  WOULD UPDATE {code} {row['name']} {changes}")
                continue
            models.execute_kw(
                db, uid, password, "account.account", "write", [existing_ids, changes]
            )
            print(f"  UPDATED   {code} {row['name']}")
            continue

        if dry_run:
            print(f"  WOULD CREATE {code} {row['name']}")
            continue

        values["code"] = code
        values["company_ids"] = [(6, 0, [company_id])]
        models.execute_kw(db, uid, password, "account.account", "create", [values])
        print(f"  CREATED   {code} {row['name']}")


def main() -> int:
    args = parse_args()
    password = args.password or getpass.getpass(f"Odoo password for {args.user}: ")
    rows = load_rows(args.csv)

    common = xmlrpc.client.ServerProxy(f"{args.url.rstrip('/')}/xmlrpc/2/common")
    uid = common.authenticate(args.db, args.user, password, {})
    if not uid:
        print("Authentication failed.", file=sys.stderr)
        return 1
    models = xmlrpc.client.ServerProxy(f"{args.url.rstrip('/')}/xmlrpc/2/object")
    company = get_company(models, uid, password, args.db, args.company_id)

    print(
        f"Connected as UID {uid}; importing {len(rows)} accounts into "
        f"company {company['id']} ({company['name']})."
    )
    import_coa(rows, models, uid, password, args.db, int(company["id"]), args.dry_run)
    print("Done." if not args.dry_run else "Dry run complete; nothing was changed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
