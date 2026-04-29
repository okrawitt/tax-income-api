"""
parser.py — Parses uploaded PDF and CSV files into a standard list of transactions.

Each transaction is a dict with these keys:
  - account_number (str)
  - transaction_date (str, "YYYY-MM-DD")
  - description (str)
  - amount (float)
  - currency (str, e.g. "USD", "EUR")
"""

import csv
import re
import uuid
from datetime import datetime
from typing import List, Dict, Tuple

import pdfplumber
import pandas as pd


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def parse_file(filepath: str, ext: str) -> Tuple[List[Dict], List[str]]:
    if ext == "csv":
        return parse_csv(filepath)
    elif ext == "pdf":
        return parse_pdf(filepath)
    else:
        return [], [f"Unknown extension: {ext}"]


# ---------------------------------------------------------------------------
# CSV Parser
# ---------------------------------------------------------------------------

def parse_csv(filepath: str) -> Tuple[List[Dict], List[str]]:
    warnings = []
    transactions = []

    try:
        df = pd.read_csv(filepath, dtype=str)
        df.columns = [c.strip().lower() for c in df.columns]
        col_map = _build_column_map(df.columns)

        missing = [k for k in ("date", "amount", "description") if col_map.get(k) is None]
        if missing:
            warnings.append(
                f"CSV is missing recognizable columns for: {missing}. "
                "Expected headers like 'date', 'amount', 'description'."
            )

        fallback_account = f"UNKNOWN-{uuid.uuid4().hex[:6].upper()}"

        for _, row in df.iterrows():
            txn = _row_to_transaction(row, col_map, fallback_account, warnings)
            if txn:
                transactions.append(txn)

    except Exception as e:
        warnings.append(f"CSV parse error: {str(e)}")

    return transactions, warnings


def _build_column_map(columns) -> Dict[str, str]:
    DATE_ALIASES = ["date", "transaction date", "trans date", "posting date", "value date", "trade date"]
    AMOUNT_ALIASES = ["amount", "debit/credit", "value", "net amount", "payment", "credit", "debit"]
    DESC_ALIASES = ["description", "memo", "details", "narrative", "transaction", "particulars", "reference"]
    ACCOUNT_ALIASES = ["account", "account number", "account_number", "acct", "acct no", "account no"]
    CURRENCY_ALIASES = ["currency", "ccy", "curr", "iso", "fx"]

    def find(aliases):
        for alias in aliases:
            if alias in columns:
                return alias
        for col in columns:
            for alias in aliases:
                if alias in col:
                    return col
        return None

    return {
        "date": find(DATE_ALIASES),
        "amount": find(AMOUNT_ALIASES),
        "description": find(DESC_ALIASES),
        "account_number": find(ACCOUNT_ALIASES),
        "currency": find(CURRENCY_ALIASES),
    }


def _row_to_transaction(row, col_map, fallback_account, warnings) -> Dict | None:
    try:
        amount_raw = row.get(col_map.get("amount", ""), "")
        amount = _parse_amount(amount_raw)
        if amount is None:
            return None

        date_raw = row.get(col_map.get("date", ""), "")
        date_str = _parse_date(date_raw)
        description = str(row.get(col_map.get("description", ""), "")).strip()
        account = str(row.get(col_map.get("account_number", ""), "")).strip()
        currency = str(row.get(col_map.get("currency", ""), "USD")).strip().upper()

        if not account or account.lower() in ("nan", "none", ""):
            account = fallback_account
        if not currency or currency.lower() in ("nan", "none", ""):
            currency = "USD"

        return {
            "account_number": account,
            "transaction_date": date_str,
            "description": description,
            "amount": amount,
            "currency": currency,
        }
    except Exception as e:
        warnings.append(f"Skipped a CSV row due to error: {str(e)}")
        return None


# ---------------------------------------------------------------------------
# PDF Parser
# ---------------------------------------------------------------------------

def parse_pdf(filepath: str) -> Tuple[List[Dict], List[str]]:
    warnings = []
    transactions = []
    fallback_account = f"PDF-{uuid.uuid4().hex[:6].upper()}"

    try:
        with pdfplumber.open(filepath) as pdf:
            all_text = ""
            detected_account = None

            for page in pdf.pages:
                text = page.extract_text() or ""
                all_text += text + "\n"
                if not detected_account:
                    detected_account = _extract_account_from_text(text)

            account = detected_account or fallback_account
            currency = _detect_currency(all_text)

            # Try line-by-line text parsing first (works well for HSBC-style statements)
            txns, twarns = _parse_pdf_text(all_text, account, currency)
            transactions.extend(txns)
            warnings.extend(twarns)

            # If text parsing found nothing, try table extraction
            if not transactions:
                for page in pdf.pages:
                    tables = page.extract_tables()
                    for table in tables:
                        txns, twarns = _parse_pdf_table(table, account, currency)
                        transactions.extend(txns)
                        warnings.extend(twarns)

            if not transactions:
                warnings.append(
                    "Could not extract structured transactions from PDF. "
                    "The PDF may be scanned/image-based or use an unusual format."
                )

    except Exception as e:
        warnings.append(f"PDF parse error: {str(e)}")

    return transactions, warnings


def _detect_currency(text: str) -> str:
    """Detect the currency used in the document from symbols or codes."""
    text_upper = text.upper()
    if "GBP" in text_upper or "£" in text:
        return "GBP"
    if "EUR" in text_upper or "€" in text:
        return "EUR"
    if "CHF" in text_upper:
        return "CHF"
    if "JPY" in text_upper or "¥" in text:
        return "JPY"
    if "CAD" in text_upper:
        return "CAD"
    if "AUD" in text_upper:
        return "AUD"
    return "USD"


def _extract_account_from_text(text: str) -> str | None:
    patterns = [
        r"account\s*(?:number|no\.?|#)?\s*[:\-]?\s*([X\*\d]{4,20})",
        r"acct\s*[:\-]?\s*([X\*\d]{4,20})",
        r"\b(\d{8,18})\b",
    ]
    for pat in patterns:
        match = re.search(pat, text, re.IGNORECASE)
        if match:
            return match.group(1).strip()
    return None


def _parse_pdf_text(text: str, account: str, currency: str = "USD") -> Tuple[List[Dict], List[str]]:
    """
    Parse raw PDF text line by line.
    Handles HSBC-style statements where each line looks like:
    '23 Jul 2024 CR GROSS INTEREST 107.88 9,478.28'
    """
    warnings = []
    transactions = []

    lines = text.split("\n")

    for line in lines:
        line = line.strip()
        if not line:
            continue

        skip_keywords = ["balance brought forward", "opening balance", "closing balance",
                        "payments in", "payments out", "date description", "statement period",
                        "account summary", "sort code", "iban", "bic", "your statement",
                        "hsbc", "account number", "paid out", "paid in", "balance"]
        if any(kw in line.lower() for kw in skip_keywords):
            continue

        # Pattern: date at start, description in middle, two numbers at end
        # e.g. "23 Jul 2024 CR GROSS INTEREST 107.88 9,478.28"
        match = re.match(
            r"^(\d{1,2}\s+\w{3}\s+\d{4})\s+(.+?)\s+([\d,]+\.\d{2})\s+([\d,]+\.\d{2})\s*$",
            line
        )
        if match:
            date_str = _parse_date(match.group(1))
            description = match.group(2).strip()
            second_num = _parse_amount(match.group(3))

            # Determine sign: outgoing payments are negative
            paid_out_keywords = ["transfer", "card payment", "shop", "withdrawal", "faster payment"]
            is_outgoing = any(kw in description.lower() for kw in paid_out_keywords)
            amount = -second_num if (is_outgoing and second_num is not None) else second_num

            if amount is not None and date_str != "UNKNOWN":
                transactions.append({
                    "account_number": account,
                    "transaction_date": date_str,
                    "description": description,
                    "amount": amount,
                    "currency": currency,
                })
            continue

        # Simpler pattern: date + description + one number
        match2 = re.match(
            r"^(\d{1,2}\s+\w{3}\s+\d{4})\s+(.+?)\s+([\d,]+\.\d{2})\s*$",
            line
        )
        if match2:
            date_str = _parse_date(match2.group(1))
            description = match2.group(2).strip()
            amount = _parse_amount(match2.group(3))
            if amount is not None and date_str != "UNKNOWN":
                transactions.append({
                    "account_number": account,
                    "transaction_date": date_str,
                    "description": description,
                    "amount": amount,
                    "currency": currency,
                })

    return transactions, warnings


def _parse_pdf_table(table: List, account: str, currency: str = "USD") -> Tuple[List[Dict], List[str]]:
    warnings = []
    transactions = []

    if not table or len(table) < 2:
        return transactions, warnings

    headers = [str(h).strip().lower() if h else "" for h in table[0]]
    col_map = _build_column_map(headers)

    for row in table[1:]:
        if not row:
            continue
        row_dict = {headers[i]: (str(row[i]).strip() if i < len(row) and row[i] else "") for i in range(len(headers))}
        txn = _row_to_transaction(row_dict, col_map, account, warnings)
        if txn:
            txn["currency"] = currency
            transactions.append(txn)

    return transactions, warnings


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_amount(raw: str) -> float | None:
    if not raw or str(raw).strip().lower() in ("nan", "none", ""):
        return None
    s = str(raw).strip()
    negative = s.startswith("(") and s.endswith(")")
    s = s.replace("(", "").replace(")", "")
    s = re.sub(r"[£€$£¥\s]", "", s)
    if re.match(r"^\d{1,3}(\.\d{3})+(,\d+)?$", s):
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", "")
    try:
        val = float(s)
        return -val if negative else val
    except ValueError:
        return None


def _parse_date(raw: str) -> str:
    if not raw or str(raw).strip().lower() in ("nan", "none", ""):
        return "UNKNOWN"
    raw = str(raw).strip()
    formats = [
        "%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%m-%d-%Y",
        "%d-%m-%Y", "%Y/%m/%d", "%d.%m.%Y", "%m.%d.%Y",
        "%b %d, %Y", "%d %b %Y", "%B %d, %Y", "%d %B %Y",
        "%m/%d/%y", "%d/%m/%y", "%d %b %y",
    ]
    for fmt in formats:
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return "UNKNOWN"
