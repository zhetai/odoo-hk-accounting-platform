#!/usr/bin/env python3
"""Import normalized Airwallex settlements into Odoo 18 as account.move entries.

The generated entry is balanced:

    Debit  Bank                 net HKD
    Debit  Bank fees            fee HKD
    Credit Revenue              gross HKD

`ref` is `AW-<first 12 characters of the Airwallex id>` and is checked before
every insert, which makes reruns idempotent.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import xmlrpc.client
from collections import defaultdict
from pathlib import Path

SETTLED_STATUSES = {"SETTLED", "PAID", "COMPLETED"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Push Airwallex settlements into Odoo.")
    parser.add_argument("--url", default=os.getenv("ODOO_URL", "http://localhost"))
    parser.add_argument("--db", default=os.getenv("ODOO_DB", "odoo"))
    parser.add_argument("--user", default=os.getenv("ODOO_USER", "admin"))
    parser.add_argument("--password", default=os.getenv("ODOO_PASSWORD"))
    parser.add_argument("--json", default="airwallex_transactions.json")
    parser.add_argument("--journal", default="BNK1", help="Bank journal code (default: BNK1).")
    parser.add_argument("--bank-account", default="1020")
    parser.add_argument("--income-account", default="4020")
    parser.add_argument("--fee-account", default="5090")
    parser.add_argument("--post", action="store_true", help="Post each entry after creating it.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--create-partners",
        action="store_true",
        help="Create a res.partner from the descriptor when no exact match exists.",
    )
    parser.add_argument(
        "--allow-non-hkd-company",
        action="store_true",
        help="Allow a company whose currency is not HKD (amounts are still imported as HKD).",
    )
    return parser.parse_args()


class OdooClient:
    def __init__(self, url: str, db: str, user: str, password: str):
        self.url = url.rstrip("/")
        self.db = db
        self.password = password
        common = xmlrpc.client.ServerProxy(f"{self.url}/xmlrpc/2/common")
        uid = common.authenticate(db, user, password, {})
        if not uid:
            raise RuntimeError("Odoo authentication failed")
        self.uid = uid
        self.models = xmlrpc.client.ServerProxy(f"{self.url}/xmlrpc/2/object")

    def execute(self, model: str, method: str, args: list, kwargs: dict | None = None):
        return self.models.execute_kw(
            self.db, self.uid, self.password, model, method, args, kwargs or {}
        )


def ref_for(txn: dict) -> str:
    txn_id = txn.get("airwallex_id")
    if not txn_id:
        raise ValueError("Transaction is missing airwallex_id")
    return f"AW-{str(txn_id)[:12]}"


def build_move_values(
    txn: dict,
    *,
    bank_account_id: int,
    income_account_id: int,
    fee_account_id: int,
    journal_id: int,
    analytic_id: int | None = None,
    partner_id: int | None = None,
) -> dict:
    """Build a balanced Odoo account.move payload from a normalized transaction."""
    if not txn.get("airwallex_id"):
        raise ValueError("Transaction is missing airwallex_id")
    if not txn.get("txn_date"):
        raise ValueError(f"Transaction {txn['airwallex_id']} is missing txn_date")

    gross = round(float(txn.get("amount_hkd", 0)), 2)
    fee = round(abs(float(txn.get("fee_hkd", 0))), 2)
    net = round(gross - fee, 2)
    if gross <= 0:
        raise ValueError(f"Transaction {txn['airwallex_id']} has a non-positive gross amount")
    if fee < 0 or net <= 0:
        raise ValueError(f"Transaction {txn['airwallex_id']} has an invalid net amount")

    descriptor = str(txn.get("descriptor") or "Airwallex settlement")[:128]
    analytic = {str(analytic_id): 100.0} if analytic_id else None

    def base(account_id: int, name: str) -> dict:
        line = {
            "account_id": account_id,
            "name": name[:128],
            "debit": 0.0,
            "credit": 0.0,
        }
        if partner_id:
            line["partner_id"] = partner_id
        return line

    bank_line = base(bank_account_id, descriptor)
    bank_line["debit"] = net

    lines = [bank_line]
    if fee:
        fee_line = base(fee_account_id, "Airwallex processing fee")
        fee_line["debit"] = fee
        if analytic:
            fee_line["analytic_distribution"] = analytic
        lines.append(fee_line)

    income_line = base(income_account_id, descriptor)
    income_line["credit"] = gross
    if analytic:
        income_line["analytic_distribution"] = analytic
    lines.append(income_line)

    debit_total = round(sum(line["debit"] for line in lines), 2)
    credit_total = round(sum(line["credit"] for line in lines), 2)
    if debit_total != credit_total:
        raise ValueError(f"Unbalanced entry: debit {debit_total}, credit {credit_total}")

    return {
        "move_type": "entry",
        "ref": ref_for(txn),
        "date": str(txn["txn_date"])[:10],
        "journal_id": journal_id,
        "line_ids": [(0, 0, line) for line in lines],
    }


def resolve_account(client: OdooClient, code: str) -> int:
    ids = client.execute("account.account", "search", [[("code", "=", code)]], {"limit": 1})
    if not ids:
        raise RuntimeError(f"Account code {code} was not found")
    return int(ids[0])


def resolve_journal(client: OdooClient, code: str) -> dict:
    journals = client.execute(
        "account.journal",
        "search_read",
        [[("code", "=", code)]],
        {"fields": ["id", "name", "company_id"], "limit": 1},
    )
    if not journals:
        raise RuntimeError(f"Journal code {code} was not found")
    return journals[0]


def assert_company_currency(client: OdooClient, company_id: int, allow_non_hkd: bool) -> None:
    company = client.execute(
        "res.company", "read", [[company_id]], {"fields": ["name", "currency_id"]}
    )[0]
    currency_id = company.get("currency_id")
    currency_name = ""
    if isinstance(currency_id, list) and currency_id:
        currency_name = client.execute(
            "res.currency", "read", [[currency_id[0]]], {"fields": ["name"]}
        )[0].get("name", "")
    if currency_name != "HKD" and not allow_non_hkd:
        raise RuntimeError(
            f"Company '{company['name']}' uses {currency_name or 'an unknown currency'}, "
            "not HKD. Use --allow-non-hkd-company to override."
        )


def find_analytic(client: OdooClient, bid_id: str | None, cache: dict) -> int | None:
    if not bid_id:
        return None
    if bid_id in cache:
        return cache[bid_id]
    ids = client.execute(
        "account.analytic.account",
        "search",
        [[("name", "ilike", bid_id)]],
        {"limit": 1},
    )
    cache[bid_id] = int(ids[0]) if ids else None
    return cache[bid_id]


def find_or_create_partner(
    client: OdooClient, descriptor: str, enabled: bool, cache: dict
) -> int | None:
    name = descriptor.strip()[:128]
    if not enabled or not name:
        return None
    if name in cache:
        return cache[name]
    ids = client.execute("res.partner", "search", [[("name", "=", name)]], {"limit": 1})
    if ids:
        partner_id = int(ids[0])
    else:
        partner_id = int(client.execute("res.partner", "create", [{"name": name}]))
    cache[name] = partner_id
    return partner_id


def main() -> int:
    args = parse_args()
    password = args.password or getpass.getpass(f"Odoo password for {args.user}: ")
    transactions = json.loads(Path(args.json).read_text(encoding="utf-8"))
    if not isinstance(transactions, list):
        raise RuntimeError("The input JSON must contain a list of transactions")

    client = OdooClient(args.url, args.db, args.user, password)
    journal = resolve_journal(client, args.journal)
    journal_id = int(journal["id"])
    company_id = journal["company_id"][0] if isinstance(journal["company_id"], list) else int(journal["company_id"])
    assert_company_currency(client, company_id, args.allow_non_hkd_company)

    bank_id = resolve_account(client, args.bank_account)
    income_id = resolve_account(client, args.income_account)
    fee_id = resolve_account(client, args.fee_account)

    analytic_cache: dict = {}
    partner_cache: dict = {}
    counts = defaultdict(int)

    for txn in transactions:
        txn_id = txn.get("airwallex_id", "<unknown>")
        try:
            status = str(txn.get("status") or "").upper()
            if status and status not in SETTLED_STATUSES:
                print(f"SKIP  {txn_id}: status is {status}")
                counts["skipped"] += 1
                continue

            ref = ref_for(txn)
            if client.execute("account.move", "search", [[("ref", "=", ref)]], {"limit": 1}):
                print(f"SKIP  {txn_id}: {ref} already exists")
                counts["skipped"] += 1
                continue

            analytic_id = find_analytic(client, txn.get("bid_id"), analytic_cache)
            partner_id = find_or_create_partner(
                client,
                str(txn.get("descriptor") or ""),
                args.create_partners and not args.dry_run,
                partner_cache,
            )
            values = build_move_values(
                txn,
                bank_account_id=bank_id,
                income_account_id=income_id,
                fee_account_id=fee_id,
                journal_id=journal_id,
                analytic_id=analytic_id,
                partner_id=partner_id,
            )

            if args.dry_run:
                print(
                    f"DRY   {txn_id}: debit {txn.get('amount_hkd', 0)} HKD, "
                    f"fee {txn.get('fee_hkd', 0)} HKD, ref {ref}"
                )
                counts["dry_run"] += 1
                continue

            move_id = int(client.execute("account.move", "create", [values]))
            if args.post:
                client.execute("account.move", "action_post", [[move_id]])
            print(f"OK    {txn_id}: account.move {move_id} ({'posted' if args.post else 'draft'})")
            counts["created"] += 1
        except (ValueError, RuntimeError, xmlrpc.client.Fault) as exc:
            print(f"ERROR {txn_id}: {exc}", file=sys.stderr)
            counts["failed"] += 1

    print(
        "Done: "
        + ", ".join(f"{key}={value}" for key, value in sorted(counts.items()))
    )
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, xmlrpc.client.Fault) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
