"""
data_loader.py — Load and normalise the messy input files.

Key defects handled here:
  - Duplicate account rows in trial balance (6310 appears twice)
  - Orphan account in TB not present in COA (9999 Suspense)
  - Missing period-end FX rate for GBP
  - Prior-period account code 6905 absent from current COA
"""

import csv
import json
from pathlib import Path
from models import JournalEntry, JournalLine, COAAccount


# ---------------------------------------------------------------------------
# Chart of Accounts
# ---------------------------------------------------------------------------

def load_coa(path) -> dict:
    """Return dict[account_code -> COAAccount]. Skips blank codes."""
    accounts = {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            code = row["account_code"].strip()
            if not code:
                continue
            accounts[code] = COAAccount(
                account_code=code,
                account_name=row["account_name"].strip(),
                account_type=row["account_type"].strip(),
                parent_code=row["parent_code"].strip() or None,
                statement=row["statement"].strip(),
                cf_category=row["cf_category"].strip(),
                normal_balance=row["normal_balance"].strip(),
            )
    return accounts


# ---------------------------------------------------------------------------
# Trial Balance
# ---------------------------------------------------------------------------

def load_trial_balance(path) -> tuple:
    """
    Returns (rows, anomalies).

    rows     : list of dicts with keys account_code, account_name,
               currency, debit, credit
    anomalies: list of human-readable strings describing defects found
    """
    raw = []
    anomalies = []

    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            raw.append({
                "account_code": row["account_code"].strip(),
                "account_name": row["account_name"].strip(),
                "currency": row["currency"].strip(),
                "debit": float(row["debit"] or 0),
                "credit": float(row["credit"] or 0),
            })

    # Detect duplicate (account_code, currency) pairs
    seen = {}
    for r in raw:
        key = (r["account_code"], r["currency"])
        if key in seen:
            anomalies.append(
                f"DUPLICATE TB ROW: account {r['account_code']} / {r['currency']} "
                f"appears more than once — rows will be summed"
            )
        seen[key] = seen.get(key, 0) + 1

    return raw, anomalies


# ---------------------------------------------------------------------------
# FX Rates
# ---------------------------------------------------------------------------

def load_fx_rates(path) -> tuple:
    """
    Returns (rates_dict, anomalies).

    rates_dict keys: (currency, rate_type) e.g. ("EUR", "period_end")
    """
    rates = {}
    anomalies = []

    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            key = (row["currency"].strip(), row["rate_type"].strip())
            rates[key] = float(row["rate"])

    # Validate completeness for non-USD currencies found in file
    currencies = {k[0] for k in rates.keys()} - {"USD"}
    required_types = {"period_average", "period_end", "opening"}
    for ccy in currencies:
        for rtype in required_types:
            if (ccy, rtype) not in rates:
                anomalies.append(
                    f"MISSING FX RATE: {ccy} has no '{rtype}' rate — "
                    f"will fall back to period_average if available"
                )

    return rates, anomalies


# ---------------------------------------------------------------------------
# Manual Adjustments
# ---------------------------------------------------------------------------

def load_adjustments(path) -> list:
    """Parse the manual_adjustments.json file into JournalEntry objects."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    entries = []
    for e in data["entries"]:
        lines = [
            JournalLine(
                account=str(l["account"]).strip(),
                debit=float(l.get("debit", 0)),
                credit=float(l.get("credit", 0)),
                memo=l.get("memo", ""),
            )
            for l in e["lines"]
        ]
        entries.append(JournalEntry(
            id=e["id"],
            description=e["description"],
            date=e["date"],
            source=e["source"],
            lines=lines,
        ))
    return entries


# ---------------------------------------------------------------------------
# Audit helpers
# ---------------------------------------------------------------------------

def detect_tb_vs_coa_gaps(tb_rows, coa: dict) -> list:
    """Return list of account codes present in TB but absent from COA."""
    tb_codes = {r["account_code"] for r in tb_rows}
    coa_codes = set(coa.keys())
    orphans = tb_codes - coa_codes
    return sorted(orphans)
