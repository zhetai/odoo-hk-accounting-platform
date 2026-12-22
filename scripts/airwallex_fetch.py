#!/usr/bin/env python3
"""Fetch settled Airwallex payments and normalize them for Odoo.

Required environment variables:
    AIRWALLEX_CLIENT_ID   Airwallex client ID
    AIRWALLEX_API_KEY     Airwallex API key

Optional:
    AIRWALLEX_API_BASE    Defaults to https://api.airwallex.com/api/v1
    HKD_RATES             JSON object, e.g. '{"USD": 7.80, "EUR": 8.45}'

The API's endpoint paths can differ by account/API version, so the base URL and
settled-payment path are deliberately configurable.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

DEFAULT_API_BASE = "https://api.airwallex.com/api/v1"
DEFAULT_SETTLED_PATH = "/payments/settled"
BID_ID_RE = re.compile(r"\b(?:BD-\d{8}-\d{2,}|bid[_-][A-Za-z0-9]+)\b")
CENT = Decimal("0.01")


class AirwallexError(RuntimeError):
    """Raised when the Airwallex API or its response cannot be used."""


def dec(value, field: str) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise AirwallexError(f"Invalid {field}: {value!r}") from exc


def money(value: Decimal) -> float:
    return float(value.quantize(CENT, rounding=ROUND_HALF_UP))


def extract_bid_id(descriptor: str | None) -> str | None:
    """Extract a project/audit ID such as bid_123 or BD-20260101-01."""
    if not descriptor:
        return None
    match = BID_ID_RE.search(descriptor)
    return match.group(0) if match else None


def _request_json(
    request: urllib.request.Request,
    opener=urllib.request.urlopen,
) -> dict:
    try:
        with opener(request) as response:
            body = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise AirwallexError(f"Airwallex API error {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise AirwallexError(f"Could not reach Airwallex: {exc.reason}") from exc

    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise AirwallexError("Airwallex returned a non-JSON response") from exc
    if not isinstance(data, dict):
        raise AirwallexError("Airwallex returned an unexpected response shape")
    return data


def get_access_token(client_id: str, api_key: str, api_base: str, opener=urllib.request.urlopen) -> str:
    request = urllib.request.Request(
        f"{api_base.rstrip('/')}/authentication/login",
        data=b"",
        method="POST",
        headers={
            "Content-Type": "application/json",
            "x-client-id": client_id,
            "x-api-key": api_key,
        },
    )
    payload = _request_json(request, opener=opener)
    token = payload.get("token")
    if not token:
        raise AirwallexError("Airwallex login response did not contain a token")
    return str(token)


def get_settled_transactions(
    token: str,
    from_date: str,
    to_date: str,
    api_base: str,
    settled_path: str = DEFAULT_SETTLED_PATH,
    opener=urllib.request.urlopen,
) -> list[dict]:
    query = urllib.parse.urlencode(
        {"from_date": from_date, "to_date": to_date, "page_size": 200}
    )
    page_url = f"{api_base.rstrip('/')}{settled_path}?{query}"
    transactions: list[dict] = []

    while page_url:
        request = urllib.request.Request(
            page_url,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
        )
        payload = _request_json(request, opener=opener)
        items = payload.get("items") or []
        if not isinstance(items, list):
            raise AirwallexError("Airwallex items field was not a list")
        transactions.extend(items)

        next_page = payload.get("next_page") or {}
        if isinstance(next_page, dict):
            next_url = next_page.get("url")
        else:
            next_url = next_page
        page_url = urllib.parse.urljoin(page_url, str(next_url)) if next_url else ""

    return transactions


def load_rates(raw: str | None) -> dict[str, Decimal]:
    """Load a JSON rate map from an inline string or a file path."""
    if not raw:
        return {"HKD": Decimal("1")}

    try:
        candidate = Path(raw)
        is_file = candidate.is_file()
    except OSError:
        is_file = False
    text = candidate.read_text(encoding="utf-8") if is_file else raw
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AirwallexError("HKD_RATES must be a JSON object or a path to one") from exc
    if not isinstance(data, dict):
        raise AirwallexError("HKD_RATES must be a JSON object")

    rates = {"HKD": Decimal("1")}
    for currency, rate in data.items():
        value = dec(rate, f"rate for {currency}")
        if value <= 0:
            raise AirwallexError(f"Rate for {currency} must be positive")
        rates[str(currency).upper()] = value
    return rates


def normalize_transactions(
    transactions: list[dict],
    hkd_rates: dict[str, Decimal] | None = None,
) -> list[dict]:
    rates = {"HKD": Decimal("1")}
    if hkd_rates:
        rates.update({str(k).upper(): dec(v, "HKD rate") for k, v in hkd_rates.items()})

    normalized: list[dict] = []
    for txn in transactions:
        txn_id = txn.get("id")
        if not txn_id:
            raise AirwallexError("Settled transaction is missing an id")
        currency = str(txn.get("currency") or "HKD").upper()
        if currency not in rates:
            raise AirwallexError(
                f"No HKD rate configured for {currency}; add it to HKD_RATES"
            )

        rate = rates[currency]
        amount = dec(txn.get("amount", 0), "amount")
        fee = abs(dec(txn.get("fee_amount", 0), "fee_amount"))
        amount_hkd = amount * rate
        fee_hkd = fee * rate

        created_at = str(txn.get("created_at") or "")
        txn_date = created_at[:10] if created_at else None
        if txn_date:
            try:
                datetime.strptime(txn_date, "%Y-%m-%d")
            except ValueError as exc:
                raise AirwallexError(
                    f"Transaction {txn_id} has an invalid created_at value"
                ) from exc

        normalized.append(
            {
                "airwallex_id": str(txn_id),
                "txn_date": txn_date,
                "currency": currency,
                "amount": money(amount),
                "fee": money(fee),
                "fx_rate": float(rate),
                "amount_hkd": money(amount_hkd),
                "fee_hkd": money(fee_hkd),
                "net_hkd": money(amount_hkd - fee_hkd),
                "bid_id": extract_bid_id(txn.get("descriptor")),
                "descriptor": str(txn.get("descriptor") or ""),
                "status": txn.get("status"),
            }
        )
    return normalized


def parse_args() -> argparse.Namespace:
    now = datetime.now(timezone.utc)
    parser = argparse.ArgumentParser(description="Fetch settled Airwallex payments.")
    parser.add_argument("--days", type=int, default=1, help="Look back N days (default: 1).")
    parser.add_argument("--from", dest="date_from", help="Start date, ISO 8601 UTC.")
    parser.add_argument("--to", dest="date_to", help="End date, ISO 8601 UTC.")
    parser.add_argument("--output", default="airwallex_transactions.json")
    parser.add_argument(
        "--rates",
        default=os.getenv("HKD_RATES"),
        help="JSON rate map, or path to a JSON file. HKD is always 1.",
    )
    parser.add_argument("--api-base", default=os.getenv("AIRWALLEX_API_BASE", DEFAULT_API_BASE))
    parser.add_argument(
        "--settled-path",
        default=os.getenv("AIRWALLEX_SETTLED_PATH", DEFAULT_SETTLED_PATH),
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    client_id = os.getenv("AIRWALLEX_CLIENT_ID")
    api_key = os.getenv("AIRWALLEX_API_KEY")
    if not client_id or not api_key:
        print(
            "Set AIRWALLEX_CLIENT_ID and AIRWALLEX_API_KEY before running this script.",
            file=sys.stderr,
        )
        return 1

    def parsed_datetime(value: str) -> datetime:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)

    try:
        to_dt = parsed_datetime(args.date_to) if args.date_to else datetime.now(timezone.utc)
        from_dt = (
            parsed_datetime(args.date_from)
            if args.date_from
            else to_dt - timedelta(days=args.days)
        )
    except ValueError as exc:
        raise AirwallexError("--from and --to must be valid ISO 8601 dates") from exc
    if from_dt > to_dt:
        print("--from must be earlier than --to.", file=sys.stderr)
        return 2
    fmt = "%Y-%m-%dT%H:%M:%SZ"

    rates = load_rates(args.rates)
    print(f"Fetching settled payments from {from_dt:%Y-%m-%d} to {to_dt:%Y-%m-%d}...")
    token = get_access_token(client_id, api_key, args.api_base)
    transactions = get_settled_transactions(
        token,
        from_dt.strftime(fmt),
        to_dt.strftime(fmt),
        args.api_base,
        args.settled_path,
    )
    normalized = normalize_transactions(transactions, rates)
    Path(args.output).write_text(
        json.dumps(normalized, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {len(normalized)} normalized transactions to {args.output}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AirwallexError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
