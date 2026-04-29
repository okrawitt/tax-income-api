"""
processor.py — Groups transactions by account and calendar year,
then totals interest and dividend income.

To add new income categories, just add to INCOME_KEYWORDS below.
"""

from typing import List, Dict
from collections import defaultdict


# ---------------------------------------------------------------------------
# Income keyword configuration — easy to modify
# ---------------------------------------------------------------------------

INCOME_KEYWORDS = {
    # Category name → list of keywords to match in description (case-insensitive)
    "interest": ["interest", " int ", "int.", "savings interest", "accrued int"],
    "dividends": ["dividend", " div ", "div.", "distribution", "reinvestment"],
}


# ---------------------------------------------------------------------------
# Main processor
# ---------------------------------------------------------------------------

def process_transactions(transactions: List[Dict]) -> Dict:
    """
    Group transactions by account_number and calendar year.
    Sum interest and dividend amounts (USD) for each group.

    Returns a dict shaped like:
    {
        "accounts": [...],
        "overall_totals": {...}
    }
    """

    # Structure: account_id → year → category → total
    account_data = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))

    for txn in transactions:
        account = txn.get("account_number") or "UNKNOWN"
        date = txn.get("transaction_date", "UNKNOWN")
        description = txn.get("description", "")
        amount_usd = txn.get("amount_usd", txn.get("amount", 0.0))

        # Extract year from date string
        year = _extract_year(date)

        # Classify the transaction
        category = _classify(description)
        if category is None:
            continue  # Not an income transaction we care about

        # Only count positive (income) amounts
        if amount_usd > 0:
            account_data[account][year][category] += amount_usd

    # --- Build output ---
    accounts_output = []
    overall = defaultdict(lambda: {"interest_usd": 0.0, "dividends_usd": 0.0})

    for account_id, years in account_data.items():
        yearly_totals = {}
        for year, categories in sorted(years.items()):
            interest = round(categories.get("interest", 0.0), 2)
            dividends = round(categories.get("dividends", 0.0), 2)

            yearly_totals[year] = {
                "interest_usd": interest,
                "dividends_usd": dividends,
            }

            # Roll up to overall totals
            overall[year]["interest_usd"] = round(
                overall[year]["interest_usd"] + interest, 2
            )
            overall[year]["dividends_usd"] = round(
                overall[year]["dividends_usd"] + dividends, 2
            )

        accounts_output.append({
            "account_id": account_id,
            "yearly_totals": yearly_totals,
        })

    return {
        "accounts": accounts_output,
        "overall_totals": dict(overall),
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _classify(description: str) -> str | None:
    """
    Return the income category name if description matches any keyword,
    otherwise return None (not a tracked income type).
    """
    desc_lower = description.lower()
    for category, keywords in INCOME_KEYWORDS.items():
        for kw in keywords:
            if kw.lower() in desc_lower:
                return category
    return None


def _extract_year(date_str: str) -> str:
    """
    Pull the 4-digit year from a YYYY-MM-DD string.
    Falls back to "UNKNOWN" if the date is malformed.
    """
    if date_str and len(date_str) >= 4 and date_str[:4].isdigit():
        return date_str[:4]
    return "UNKNOWN"
