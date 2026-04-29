"""
main.py — FastAPI entry point for the Tax Income API
Accepts uploaded PDF/CSV financial statements and returns
a 1099-style summary of interest and dividend income by year.
"""

import os
import uuid
import traceback
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from typing import List

from parser import parse_file
from processor import process_transactions
from fx import convert_to_usd

# --- App Setup ---
app = FastAPI(
    title="Tax Income API",
    description="Extracts interest and dividend income from financial statements for US tax reporting.",
    version="1.0.0",
)

# Allow requests from any frontend (e.g. Lovable, localhost)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def health_check():
    """Simple health check so Render knows the app is running."""
    return {"status": "ok", "message": "Tax Income API is running."}


@app.post("/upload")
async def upload_files(files: List[UploadFile] = File(...)):
    """
    Accept one or more PDF or CSV files.
    Parse each file, extract transactions, convert to USD,
    and return yearly interest + dividend totals.
    """
    all_transactions = []
    warnings = []

    for upload in files:
        # Validate file type
        filename = upload.filename or "unknown"
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if ext not in ("pdf", "csv"):
            warnings.append(f"Skipped '{filename}': unsupported file type (use PDF or CSV).")
            continue

        # Save to /tmp (required on Render — no persistent disk)
        tmp_path = f"/tmp/{uuid.uuid4()}_{filename}"
        try:
            contents = await upload.read()
            with open(tmp_path, "wb") as f:
                f.write(contents)
        except Exception as e:
            warnings.append(f"Could not save '{filename}': {str(e)}")
            continue

        # Parse the file into a list of transaction dicts
        try:
            transactions, parse_warnings = parse_file(tmp_path, ext)
            all_transactions.extend(transactions)
            warnings.extend(parse_warnings)
        except Exception as e:
            warnings.append(f"Failed to parse '{filename}': {str(e)}")
            traceback.print_exc()
        finally:
            # Clean up temp file
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    if not all_transactions:
        return {
            "accounts": [],
            "overall_totals": {},
            "warnings": warnings or ["No transactions found in uploaded files."],
        }

    # Convert all amounts to USD
    all_transactions, fx_warnings = convert_to_usd(all_transactions)
    warnings.extend(fx_warnings)

    # Group by account and year, sum interest + dividends
    result = process_transactions(all_transactions)
    result["warnings"] = warnings

    return result
