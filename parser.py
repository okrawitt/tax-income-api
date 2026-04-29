import re
import uuid
from datetime import datetime
from typing import List, Dict, Tuple
import pdfplumber
import pandas as pd

def parse_file(filepath, ext):
    if ext == "csv":
        return parse_csv(filepath)
    elif ext == "pdf":
        return parse_pdf(filepath)
    return [], [f"Unknown extension: {ext}"]

def parse_csv(filepath):
    warnings = []
    transactions = []
    try:
        df = pd.read_csv(filepath, dtype=str)
        df.columns = [c.strip().lower() for c in df.columns]
        col_map = _build_column_map(list(df.columns))
        fallback_account = f"UNKNOWN-{uuid.uuid4().hex[:6].upper()}"
        for _, row in df.iterrows():
            txn = _row_to_transaction(dict(row), col_map, fallback_account, warnings)
            if txn:
                transactions.append(txn)
    except Exception as e:
        warnings.append(f"CSV parse error: {str(e)}")
    return transactions, warnings

def parse_pdf(filepath):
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
            for page in pdf.pages:
                tables = page.extract_tables()
                for table in tables:
                    txns, twarns = _parse_pdf_table(table, account, currency)
                    transactions.extend(txns)
                    warnings.extend(twarns)
            if not transactions:
                txns, twarns = _parse_pdf_text(all_text, account, currency)
                transactions.extend(txns)
                warnings.extend(twarns)
            if not transactions:
                warnings.append("Could not extract structured transactions from PDF.")
    except Exception as e:
        warnings.append(f"PDF parse error: {str(e)}")
    return transactions, warnings

def _parse_pdf_table(table, account, currency="USD"):
    warnings = []
    transactions = []
    if not table or len(table) < 2:
        return transactions, warnings
    raw_headers = [str(h).strip().lower() if h else "" for h in table[0]]
    date_col = _find_col(raw_headers, ["date", "transaction date", "trans date", "value date"])
    desc_col = _find_col(raw_headers, ["description", "details", "memo", "narrative", "particulars"])
    paid_in_col = _find_col(raw_headers, ["paid in", "credit", "money in", "deposit", "amount in"])
    paid_out_col = _find_col(raw_headers, ["paid out", "debit", "money out", "withdrawal", "amount out"])
    amount_col = _find_col(raw_headers, ["amount", "net amount", "value"])
    account_col = _find_col(raw_headers, ["account number", "account_number", "acct no"])

    for row in table[1:]:
        if not row or all(not cell for cell in row):
            continue
        def get(col_idx):
            if col_idx is None or col_idx >= len(row):
                return ""
            return str(row[col_idx]).strip() if row[col_idx] else ""
        date_str = _parse_date(get(date_col))
        if date_str == "UNKNOWN":
            continue
        description = get(desc_col)
        if not description:
            continue
        skip_keywords = ["balance brought forward", "opening balance", "closing balance", "brought forward"]
        if any(kw in description.lower() for kw in skip_keywords):
            continue
        row_account = get(account_col) if account_col is not None else account
        if not row_account or row_account.lower() in ("nan", "none", ""):
            row_account = account
        amount = None
        if paid_in_col is not None and paid_out_col is not None:
            paid_in = _parse_amount(get(paid_in_col))
            paid_out = _parse_amount(get(paid_out_col))
            if paid_in is not None and paid_in > 0:
                amount = paid_in
            elif paid_out is not None and paid_out > 0:
                amount = -paid_out
        elif amount_col is not None:
            amount = _parse_amount(get(amount_col))
        if amount is None:
            continue
        transactions.append({
            "account_number": row_account,
            "transaction_date": date_str,
            "description": description,
            "amount": amount,
            "currency": currency,
        })
    return transactions, warnings

def _find_col(headers, aliases):
    for i, header in enumerate(headers):
        for alias in aliases:
            if alias in header:
                return i
    return None

def _parse_pdf_text(text, account, currency="USD"):
    warnings = []
    transactions = []
    skip_keywords = ["balance brought forward", "opening balance", "closing balance",
                    "payments in", "payments out", "date description", "statement period",
                    "account summary", "sort code", "iban", "bic", "your statement",
                    "hsbc", "account number", "paid out", "paid in", "balance ("]
    paid_out_keywords = ["transfer", "card payment", "shop", "withdrawal", "faster payment - salary"]
    for line in text.split("\n"):
        line = line.strip()
        if not line or any(kw in line.lower() for kw in skip_keywords):
            continue
        match = re.match(r"^(\d{1,2}\s+\w{3}\s+\d{4})\s+(.+?)\s+([\d,]+\.\d{2})\s+([\d,]+\.\d{2})\s*$", line)
        if match:
            date_str = _parse_date(match.group(1))
            description = match.group(2).strip()
            amount_val = _parse_amount(match.group(3))
            is_outgoing = any(kw in description.lower() for kw in paid_out_keywords)
            amount = -amount_val if (is_outgoing and amount_val) else amount_val
            if amount is not None and date_str != "UNKNOWN":
                transactions.append({"account_number": account, "transaction_date": date_str, "description": description, "amount": amount, "currency": currency})
    return transactions, warnings

def _build_column_map(columns):
    DATE_ALIASES = ["date", "transaction date", "trans date", "posting date", "value date"]
    AMOUNT_ALIASES = ["amount", "debit/credit", "value", "net amount", "payment", "credit", "debit"]
    DESC_ALIASES = ["description", "memo", "details", "narrative", "transaction", "particulars"]
    ACCOUNT_ALIASES = ["account", "account number", "account_number", "acct"]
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
    return {"date": find(DATE_ALIASES), "amount": find(AMOUNT_ALIASES), "description": find(DESC_ALIASES), "account_number": find(ACCOUNT_ALIASES), "currency": find(CURRENCY_ALIASES)}

def _row_to_transaction(row, col_map, fallback_account, warnings):
    try:
        amount = _parse_amount(row.get(col_map.get("amount", ""), ""))
        if amount is None:
            return None
        date_str = _parse_date(row.get(col_map.get("date", ""), ""))
        description = str(row.get(col_map.get("description", ""), "")).strip()
        account = str(row.get(col_map.get("account_number", ""), "")).strip()
        currency = str(row.get(col_map.get("currency", ""), "USD")).strip().upper()
        if not account or account.lower() in ("nan", "none", ""):
            account = fallback_account
        if not currency or currency.lower() in ("nan", "none", ""):
            currency = "USD"
        return {"account_number": account, "transaction_date": date_str, "description": description, "amount": amount, "currency": currency}
    except Exception as e:
        warnings.append(f"Skipped row: {str(e)}")
        return None

def _detect_currency(text):
    t = text.upper()
    if "GBP" in t or "£" in text: return "GBP"
    if "EUR" in t or "€" in text: return "EUR"
    if "CHF" in t: return "CHF"
    return "USD"

def _extract_account_from_text(text):
    for pat in [r"account\s*(?:number|no\.?|#)?\s*[:\-]?\s*([X\*\d]{4,20})", r"\b(\d{8,18})\b"]:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            return m.group(1).strip()
    return None

def _parse_amount(raw):
    if not raw or str(raw).strip().lower() in ("nan", "none", ""):
        return None
    s = str(raw).strip()
    if not s:
        return None
    negative = s.startswith("(") and s.endswith(")")
    s = s.replace("(", "").replace(")", "")
    s = re.sub(r"[£€$¥\s]", "", s)
    s = s.replace(",", "")
    try:
        val = float(s)
        return -val if negative else val
    except ValueError:
        return None

def _parse_date(raw):
    if not raw or str(raw).strip().lower() in ("nan", "none", ""):
        return "UNKNOWN"
    raw = str(raw).strip()
    for fmt in ["%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%d-%m-%Y", "%d %b %Y", "%d %b %y", "%d/%m/%y"]:
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return "UNKNOWN"
