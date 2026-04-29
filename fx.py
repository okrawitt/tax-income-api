"""
fx.py — Currency conversion to USD.

Uses the free Frankfurter API (https://api.frankfurter.app) — no API key needed.
If the API is unavailable, we assume 1:1 (USD) and add a warning.

To swap in a different FX provider, only change _fetch_rate() below.
"""

import requests
from typing import List, Dict, Tuple

# How long to wait for the FX API before giving up (seconds)
FX_TIMEOUT_SECONDS = 5

# Cache rates during a single request to avoid duplicate API calls
_rate_cache: Dict[str, float] = {}


def convert_to_usd(transactions: List[Dict]) -> Tuple[List[Dict], List[str]]:
    """
    Add an 'amount_usd' field to each transaction.
    For USD transactions, amount_usd == amount.
    For others, we fetch the rate and convert.

    Returns (updated_transactions, warnings).
    """
    warnings = []

    for txn in transactions:
        currency = (txn.get("currency") or "USD").upper().strip()
        amount = txn.get("amount", 0.0)

        if currency == "USD":
            txn["amount_usd"] = round(amount, 2)
            continue

        rate, warn = _get_rate(currency)
        if warn:
            warnings.append(warn)

        txn["amount_usd"] = round(amount * rate, 2)

    return transactions, warnings


def _get_rate(currency: str) -> Tuple[float, str | None]:
    """
    Return the USD exchange rate for the given currency code.
    Example: _get_rate("EUR") might return (1.08, None).

    Falls back to 1.0 (assume USD) if the API fails.
    """
    if currency in _rate_cache:
        return _rate_cache[currency], None

    try:
        # Frankfurter API: free, no key, updated daily
        # Example: https://api.frankfurter.app/latest?from=EUR&to=USD
        url = f"https://api.frankfurter.app/latest?from={currency}&to=USD"
        response = requests.get(url, timeout=FX_TIMEOUT_SECONDS)
        response.raise_for_status()

        data = response.json()
        rate = data["rates"]["USD"]
        _rate_cache[currency] = rate
        return rate, None

    except requests.exceptions.Timeout:
        warn = (
            f"FX rate lookup timed out for {currency}. "
            "Assuming 1:1 with USD — please verify totals manually."
        )
        _rate_cache[currency] = 1.0
        return 1.0, warn

    except requests.exceptions.HTTPError as e:
        warn = (
            f"FX API returned an error for {currency} ({str(e)}). "
            "Assuming 1:1 with USD — please verify totals manually."
        )
        _rate_cache[currency] = 1.0
        return 1.0, warn

    except Exception as e:
        warn = (
            f"Could not fetch FX rate for {currency}: {str(e)}. "
            "Assuming 1:1 with USD — please verify totals manually."
        )
        _rate_cache[currency] = 1.0
        return 1.0, warn
