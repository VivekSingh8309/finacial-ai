"""
validators.py — Pure deterministic validation logic.

All checks here are arithmetic or lookup-based — NO LLM involved.
LLM is only used downstream in explainer.py to translate failures
into plain English for finance users.
"""

from models import JournalEntry, ValidationIssue, ValidationStatus, ValidationResult

BALANCE_TOLERANCE = 0.01  # $0.01 rounding tolerance


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------

def check_balance(entry: JournalEntry) -> list:
    """Debits must equal credits within tolerance."""
    diff = abs(entry.total_debit - entry.total_credit)
    if diff > BALANCE_TOLERANCE:
        return [ValidationIssue(
            severity="ERROR",
            code="UNBALANCED",
            message=(
                f"Debits ({entry.total_debit:,.2f}) ≠ Credits ({entry.total_credit:,.2f}); "
                f"out of balance by {diff:,.2f}"
            ),
        )]
    return []


def check_coa_existence(entry: JournalEntry, valid_codes: set) -> list:
    """Every account on every line must exist in the COA."""
    issues = []
    seen_missing = set()
    for line in entry.lines:
        if line.account not in valid_codes and line.account not in seen_missing:
            issues.append(ValidationIssue(
                severity="ERROR",
                code="ACCOUNT_NOT_FOUND",
                message=(
                    f"Account {line.account} ('{line.memo}') does not exist "
                    f"in the Chart of Accounts"
                ),
            ))
            seen_missing.add(line.account)
    return issues


def check_circular_ic(entry: JournalEntry) -> list:
    """
    Detect entries where the same account appears on both sides for equal amounts.
    This produces zero net effect (no economic substance) and is a red flag for
    intercompany entries that self-cancel — common in IC reconciliation errors.
    """
    issues = []
    acc_debit = {}
    acc_credit = {}
    for line in entry.lines:
        acc_debit[line.account] = acc_debit.get(line.account, 0.0) + line.debit
        acc_credit[line.account] = acc_credit.get(line.account, 0.0) + line.credit

    for acc in set(acc_debit) & set(acc_credit):
        d = acc_debit[acc]
        c = acc_credit[acc]
        if d > BALANCE_TOLERANCE and c > BALANCE_TOLERANCE and abs(d - c) < BALANCE_TOLERANCE:
            issues.append(ValidationIssue(
                severity="WARNING",
                code="CIRCULAR_ENTRY",
                message=(
                    f"Account {acc} is debited and credited for equal amounts "
                    f"({d:,.2f}) — net effect on this account is zero. "
                    f"This entry has no economic substance."
                ),
            ))
    return issues


def check_line_signs(entry: JournalEntry) -> list:
    """Each line should have debit XOR credit populated, not both."""
    issues = []
    for i, line in enumerate(entry.lines):
        if line.debit > 0 and line.credit > 0:
            issues.append(ValidationIssue(
                severity="WARNING",
                code="BOTH_DR_CR_POPULATED",
                message=(
                    f"Line {i+1} (account {line.account}) has both debit "
                    f"({line.debit:,.2f}) and credit ({line.credit:,.2f}) — "
                    f"this is unusual and may indicate a data entry error"
                ),
            ))
    return issues


# ---------------------------------------------------------------------------
# Composite validator
# ---------------------------------------------------------------------------

def validate_entry(entry: JournalEntry, valid_coa_codes: set) -> ValidationResult:
    """
    Run all checks and determine status:
      ACCEPTED    — no issues
      REJECTED    — unbalanced (can be corrected and resubmitted)
      QUARANTINED — account missing from COA or circular IC (needs human review)
    """
    issues = []
    issues += check_balance(entry)
    issues += check_coa_existence(entry, valid_coa_codes)
    issues += check_circular_ic(entry)
    issues += check_line_signs(entry)

    errors   = [i for i in issues if i.severity == "ERROR"]
    warnings = [i for i in issues if i.severity == "WARNING"]

    if not issues:
        status = ValidationStatus.ACCEPTED
    elif any(i.code == "ACCOUNT_NOT_FOUND" for i in errors):
        # Can't safely post an entry referencing a non-existent account
        status = ValidationStatus.QUARANTINED
    elif any(i.code == "CIRCULAR_ENTRY" for i in warnings):
        # Technically balanced but semantically suspect — route to human
        status = ValidationStatus.QUARANTINED
    else:
        # Unbalanced: clear error, finance team can fix and resubmit
        status = ValidationStatus.REJECTED

    return ValidationResult(
        entry_id=entry.id,
        description=entry.description,
        status=status,
        issues=issues,
        total_debit=entry.total_debit,
        total_credit=entry.total_credit,
    )
