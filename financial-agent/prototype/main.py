#!/usr/bin/env python3
"""
main.py — Manual Adjustments Validation Agent
=============================================

Prototype slice: validates manual journal entries before posting.

Usage:
    python main.py
    python main.py --inputs ../inputs --output ../output
    python main.py --no-llm          # skip Claude API, use template fallbacks

The agent:
  1. Loads COA, trial balance, and adjustment batch
  2. Reports TB-level anomalies (duplicates, orphans, FX gaps) found during ingestion
  3. Validates each journal entry deterministically (balance, COA existence, circular IC)
  4. Calls Claude API to translate failures into plain English for the finance team
  5. Outputs a structured JSON report and human-readable console summary

Exit codes: 0 = all accepted, 1 = some rejected/quarantined
"""

import json
import sys
import argparse
from pathlib import Path
from dataclasses import asdict

from data_loader import load_coa, load_trial_balance, load_fx_rates, load_adjustments, detect_tb_vs_coa_gaps
from validators import validate_entry, ValidationStatus
from explainer import explain_rejection


ICONS = {
    ValidationStatus.ACCEPTED: "✓",
    ValidationStatus.REJECTED: "✗",
    ValidationStatus.QUARANTINED: "⚠",
}


def run(inputs_dir: Path, output_dir: Path, use_llm: bool = True) -> dict:
    sep = "=" * 64
    print(sep)
    print("  Manual Adjustments Validator — 2024-Q4")
    print(sep)

    # -----------------------------------------------------------------------
    # 1. Load inputs
    # -----------------------------------------------------------------------
    coa = load_coa(inputs_dir / "chart_of_accounts.csv")
    tb_rows, tb_anomalies = load_trial_balance(inputs_dir / "trial_balance.csv")
    fx_rates, fx_anomalies = load_fx_rates(inputs_dir / "fx_rates.csv")
    entries = load_adjustments(inputs_dir / "manual_adjustments.json")
    orphan_codes = detect_tb_vs_coa_gaps(tb_rows, coa)

    print(f"\nLoaded: {len(coa)} COA accounts | {len(tb_rows)} TB rows | "
          f"{len(entries)} journal entries\n")

    # -----------------------------------------------------------------------
    # 2. Ingest-time anomalies
    # -----------------------------------------------------------------------
    all_ingest_issues = tb_anomalies + fx_anomalies
    if orphan_codes:
        all_ingest_issues.append(
            f"ORPHAN TB ACCOUNTS (not in COA): {', '.join(orphan_codes)}"
        )

    if all_ingest_issues:
        print("── Data Quality Issues Found During Ingestion ──")
        for issue in all_ingest_issues:
            print(f"  ⚠  {issue}")
        print()

    # -----------------------------------------------------------------------
    # 3. Validate each journal entry
    # -----------------------------------------------------------------------
    valid_codes = set(coa.keys())
    results = []
    counts = {s: 0 for s in ValidationStatus}

    print("── Journal Entry Validation ──\n")

    for entry in entries:
        result = validate_entry(entry, valid_codes)
        counts[result.status] += 1

        icon = ICONS[result.status]
        print(f"  {icon}  {entry.id}: {entry.description}")
        print(f"     Date: {entry.date} | Source: {entry.source}")
        print(f"     DR {result.total_debit:>14,.2f}  |  CR {result.total_credit:>14,.2f}")
        print(f"     Status: {result.status.value}")

        if result.issues:
            for issue in result.issues:
                print(f"     [{issue.severity}] {issue.message}")

            if use_llm:
                entry_data = {
                    "id": entry.id,
                    "description": entry.description,
                    "date": entry.date,
                    "source": entry.source,
                    "lines": [
                        {"account": l.account, "debit": l.debit,
                         "credit": l.credit, "memo": l.memo}
                        for l in entry.lines
                    ],
                }
                issues_data = [
                    {"severity": i.severity, "code": i.code, "message": i.message}
                    for i in result.issues
                ]
                result.explanation, result.suggested_fix = explain_rejection(
                    entry_data, issues_data, result.status.value
                )

            if result.explanation:
                print(f"\n     Plain-English Explanation:")
                print(f"     {result.explanation}")
            if result.suggested_fix:
                print(f"\n     Suggested Fix:")
                print(f"     {result.suggested_fix}")

        print()
        results.append(result)

    # -----------------------------------------------------------------------
    # 4. Summary
    # -----------------------------------------------------------------------
    print(sep)
    print("  Validation Summary")
    print(sep)
    for status in ValidationStatus:
        bar = "█" * counts[status]
        print(f"  {status.value:<12} {counts[status]:>3}  {bar}")
    print(f"  {'TOTAL':<12} {len(results):>3}")
    print()

    accepted = [r for r in results if r.status == ValidationStatus.ACCEPTED]
    rejected = [r for r in results if r.status == ValidationStatus.REJECTED]
    quarantined = [r for r in results if r.status == ValidationStatus.QUARANTINED]

    if accepted:
        print("  Ready to post:", ", ".join(r.entry_id for r in accepted))
    if rejected:
        print("  Returned to submitter:", ", ".join(r.entry_id for r in rejected))
    if quarantined:
        print("  Escalated for human review:", ", ".join(r.entry_id for r in quarantined))
    print()

    # -----------------------------------------------------------------------
    # 5. Save report
    # -----------------------------------------------------------------------
    output_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "period": "2024-Q4",
        "functional_currency": "USD",
        "summary": {s.value: counts[s] for s in ValidationStatus},
        "ingest_anomalies": all_ingest_issues,
        "results": [
            {
                "entry_id": r.entry_id,
                "description": r.description,
                "status": r.status.value,
                "total_debit": r.total_debit,
                "total_credit": r.total_credit,
                "balance_diff": abs(r.total_debit - r.total_credit),
                "issues": [
                    {"severity": i.severity, "code": i.code, "message": i.message}
                    for i in r.issues
                ],
                "explanation": r.explanation,
                "suggested_fix": r.suggested_fix,
            }
            for r in results
        ],
    }

    report_path = output_dir / "validation_report.json"
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(f"  Report written to: {report_path}")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Validate manual journal entries before posting to the ledger."
    )
    parser.add_argument(
        "--inputs", default="../inputs",
        help="Path to the inputs directory (default: ../inputs)"
    )
    parser.add_argument(
        "--output", default="../output",
        help="Path to the output directory (default: ../output)"
    )
    parser.add_argument(
        "--no-llm", action="store_true",
        help="Disable Claude API calls; use template-based explanations instead"
    )
    args = parser.parse_args()

    report = run(Path(args.inputs), Path(args.output), use_llm=not args.no_llm)
    has_issues = report["summary"]["REJECTED"] + report["summary"]["QUARANTINED"] > 0
    sys.exit(1 if has_issues else 0)
