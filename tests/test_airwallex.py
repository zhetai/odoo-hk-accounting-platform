from __future__ import annotations

import importlib.util
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_module(relative_path: str, name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {relative_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fetch = load_module("scripts/airwallex_fetch.py", "airwallex_fetch")
push = load_module("scripts/airwallex_to_odoo.py", "airwallex_to_odoo")
coa = load_module("chart-of-accounts/import_coa.py", "import_coa")


class AirwallexNormalizationTests(unittest.TestCase):
    def test_extract_bid_id_supports_both_formats(self) -> None:
        self.assertEqual(
            fetch.extract_bid_id("Invoice for bid_ABC123 / Example Brand"),
            "bid_ABC123",
        )
        self.assertEqual(
            fetch.extract_bid_id("BD-20260115-01 production"),
            "BD-20260115-01",
        )
        self.assertIsNone(fetch.extract_bid_id("No project reference"))

    def test_normalize_hkd_transaction(self) -> None:
        rows = fetch.normalize_transactions(
            [
                {
                    "id": "pay_1234567890abcdef",
                    "created_at": "2026-01-15T10:00:00Z",
                    "currency": "HKD",
                    "amount": "1000.00",
                    "fee_amount": "30.00",
                    "status": "SETTLED",
                    "descriptor": "Invoice bid_HK01",
                }
            ]
        )
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["txn_date"], "2026-01-15")
        self.assertEqual(row["amount_hkd"], 1000.0)
        self.assertEqual(row["fee_hkd"], 30.0)
        self.assertEqual(row["net_hkd"], 970.0)
        self.assertEqual(row["bid_id"], "bid_HK01")
        self.assertEqual(row["fx_rate"], 1.0)

    def test_normalize_uses_configured_fx_rate(self) -> None:
        rows = fetch.normalize_transactions(
            [
                {
                    "id": "pay_usd",
                    "created_at": "2026-01-15T10:00:00Z",
                    "currency": "usd",
                    "amount": "100.00",
                    "fee_amount": "3.00",
                    "status": "SETTLED",
                }
            ],
            {"USD": Decimal("7.80")},
        )
        self.assertEqual(rows[0]["amount_hkd"], 780.0)
        self.assertEqual(rows[0]["fee_hkd"], 23.4)
        self.assertEqual(rows[0]["net_hkd"], 756.6)
        self.assertEqual(rows[0]["fx_rate"], 7.8)

    def test_missing_rate_is_an_error(self) -> None:
        with self.assertRaises(fetch.AirwallexError):
            fetch.normalize_transactions(
                [
                    {
                        "id": "pay_eur",
                        "created_at": "2026-01-15T10:00:00Z",
                        "currency": "EUR",
                        "amount": "100.00",
                    }
                ]
            )

    def test_load_rates_from_inline_json_and_file(self) -> None:
        rates = fetch.load_rates('{"usd": 7.8, "EUR": "8.5"}')
        self.assertEqual(rates["USD"], Decimal("7.8"))
        self.assertEqual(rates["EUR"], Decimal("8.5"))
        self.assertEqual(rates["HKD"], Decimal("1"))

        fixture = ROOT / "tests" / "fixtures" / "rates.json"
        self.assertEqual(fetch.load_rates(str(fixture))["GBP"], Decimal("10.1"))

    def test_zero_or_negative_rate_is_rejected(self) -> None:
        with self.assertRaises(fetch.AirwallexError):
            fetch.load_rates('{"USD": 0}')
        with self.assertRaises(fetch.AirwallexError):
            fetch.load_rates('{"USD": -1}')

    def test_transaction_without_id_is_rejected(self) -> None:
        with self.assertRaises(fetch.AirwallexError):
            fetch.normalize_transactions([{"amount": "10.00"}])


class OdooEntryBuildingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.txn = {
            "airwallex_id": "pay_1234567890abcdef",
            "txn_date": "2026-01-15",
            "amount_hkd": 1000.0,
            "fee_hkd": 30.0,
            "net_hkd": 970.0,
            "descriptor": "Example Brand settlement",
            "bid_id": "bid_HK01",
        }

    def test_entry_is_balanced_and_uses_the_expected_accounts(self) -> None:
        move = push.build_move_values(
            self.txn,
            bank_account_id=1020,
            income_account_id=4020,
            fee_account_id=5090,
            journal_id=7,
            analytic_id=42,
        )
        self.assertEqual(move["ref"], "AW-pay_12345678")
        self.assertEqual(move["journal_id"], 7)
        self.assertEqual(move["move_type"], "entry")

        lines = [command[2] for command in move["line_ids"]]
        self.assertEqual(sum(line["debit"] for line in lines), 1000.0)
        self.assertEqual(sum(line["credit"] for line in lines), 1000.0)

        bank = next(line for line in lines if line["account_id"] == 1020)
        fee = next(line for line in lines if line["account_id"] == 5090)
        income = next(line for line in lines if line["account_id"] == 4020)
        self.assertEqual(bank["debit"], 970.0)
        self.assertEqual(fee["debit"], 30.0)
        self.assertEqual(income["credit"], 1000.0)
        self.assertEqual(fee["analytic_distribution"], {"42": 100.0})
        self.assertEqual(income["analytic_distribution"], {"42": 100.0})
        self.assertNotIn("analytic_distribution", bank)

    def test_no_fee_line_when_fee_is_zero(self) -> None:
        txn = {**self.txn, "fee_hkd": 0.0, "net_hkd": 1000.0}
        move = push.build_move_values(
            txn,
            bank_account_id=1020,
            income_account_id=4020,
            fee_account_id=5090,
            journal_id=7,
        )
        lines = [command[2] for command in move["line_ids"]]
        self.assertEqual(len(lines), 2)
        self.assertTrue(all("analytic_distribution" not in line for line in lines))

    def test_net_amount_must_be_positive(self) -> None:
        txn = {**self.txn, "fee_hkd": 1000.0}
        with self.assertRaises(ValueError):
            push.build_move_values(
                txn,
                bank_account_id=1020,
                income_account_id=4020,
                fee_account_id=5090,
                journal_id=7,
            )

    def test_missing_date_is_rejected(self) -> None:
        txn = {key: value for key, value in self.txn.items() if key != "txn_date"}
        with self.assertRaises(ValueError):
            push.build_move_values(
                txn,
                bank_account_id=1020,
                income_account_id=4020,
                fee_account_id=5090,
                journal_id=7,
            )


class ChartOfAccountsTests(unittest.TestCase):
    def test_csv_loads_and_has_unique_codes(self) -> None:
        rows = coa.load_rows(str(ROOT / "chart-of-accounts" / "sme-frs-hk-coa.csv"))
        self.assertGreaterEqual(len(rows), 30)
        codes = [row["code"] for row in rows]
        self.assertEqual(len(codes), len(set(codes)))
        self.assertIn("4020", codes)
        self.assertIn("5010", codes)
        self.assertIn("5090", codes)
        self.assertTrue(all(row["account_type"] for row in rows))


if __name__ == "__main__":
    unittest.main()
