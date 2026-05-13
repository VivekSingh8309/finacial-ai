from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class ValidationStatus(str, Enum):
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    QUARANTINED = "QUARANTINED"  # Needs human review


@dataclass
class JournalLine:
    account: str
    debit: float
    credit: float
    memo: str = ""


@dataclass
class JournalEntry:
    id: str
    description: str
    date: str
    source: str
    lines: list

    @property
    def total_debit(self) -> float:
        return sum(l.debit for l in self.lines)

    @property
    def total_credit(self) -> float:
        return sum(l.credit for l in self.lines)


@dataclass
class COAAccount:
    account_code: str
    account_name: str
    account_type: str
    parent_code: Optional[str]
    statement: str       # BS or PL
    cf_category: str
    normal_balance: str


@dataclass
class ValidationIssue:
    severity: str   # ERROR | WARNING
    code: str
    message: str


@dataclass
class ValidationResult:
    entry_id: str
    description: str
    status: ValidationStatus
    issues: list = field(default_factory=list)
    explanation: str = ""       # LLM-generated plain English
    suggested_fix: str = ""     # LLM-generated
    total_debit: float = 0.0
    total_credit: float = 0.0
