# Architecture: AI-Native Financial Statement Generation Agent

**Period:** 2024-Q4 | **Functional Currency:** USD  
**Prototype Slice:** Manual Adjustments Validation Agent

---

## 1. Framing: Why this is 6+ problems, not one

"Generate financial statements from a trial balance" sounds like one task. It is at minimum six, each with different reliability requirements:

| Sub-problem | Failure mode | Acceptable error rate |
|---|---|---|
| Schema normalisation | Missing columns, encoding issues | 0% — block ingestion |
| COA mapping | Account lands in wrong statement line | ~0% — material misstatement risk |
| FX translation | Wrong rate type used | <0.1% — rounding acceptable |
| Adjustment posting | Unbalanced entry corrupts TB | 0% — hard reject required |
| Statement assembly | Wrong rollup hierarchy | 0% — arithmetic must be deterministic |
| Audit traceability | Number can't be traced to source | 0% — regulatory requirement |

The architecture must treat these as separate pipelines, not one LLM call.

---

## 2. Agent Topology

```
┌─────────────────────────────────────────────────────────────┐
│                        Orchestrator                         │
│  (thin coordinator — routes, retries, tracks state)         │
└───────┬──────────┬──────────┬──────────┬───────────────────┘
        │          │          │          │
        ▼          ▼          ▼          ▼
   ┌────────┐ ┌────────┐ ┌────────┐ ┌──────────────┐
   │Ingestion│ │  COA   │ │Adjust- │ │  Statement   │
   │ Agent  │ │Mapper  │ │ment    │ │  Builder     │
   │        │ │ Agent  │ │ Agent  │ │  Agent       │
   └────────┘ └────────┘ └────────┘ └──────────────┘
        │          │          │          │
        └──────────┴──────────┴──────────┘
                         │
                         ▼
               ┌──────────────────┐
               │  Validation &    │
               │  Reconciliation  │
               │  Agent           │
               └──────────────────┘
                         │
                         ▼
               ┌──────────────────┐
               │  Explainer Agent │
               │  (LLM — comms    │
               │   only)          │
               └──────────────────┘
```

**Why orchestrator + sub-agents rather than a monolithic agent?**

Each sub-agent has a single, testable contract. The COA Mapper can be unit-tested against known account names without running the whole pipeline. The Adjustment Agent can be run in isolation for CI validation. A single monolithic agent would make it impossible to isolate which step introduced an error — unacceptable for audit.

**Why not a 12-agent swarm?**

Five deterministic agents + one LLM agent is the right scope. Each agent maps to one of the six sub-problems above. Adding more agents adds coordination overhead without reducing failure modes.

---

## 3. LLM vs Deterministic Code: Where the Line Is

### Deterministic code handles everything that is verifiable

```
Debits == Credits?           → arithmetic, never LLM
Account code in COA?         → hash-set lookup, never LLM
FX rate × amount             → multiplication, never LLM
Hierarchical rollup (COA tree) → tree traversal, never LLM
Balance Sheet balances?      → A == L + E, never LLM
```

### LLM earns its keep in three specific places

**1. Ambiguous COA mapping** (COA Mapper Agent)

When a TB account name doesn't cleanly match a COA node — e.g., the prior-period account `6905 Sundry Operating Expenses` vs current-period `6900 Other Operating Expenses` — a deterministic lookup fails. An LLM can reason: "these are semantically equivalent; mapping confidence 0.92; flagging for human review above 0.95 threshold." The LLM does not post the mapping — it scores it. A human approves anything below threshold.

**2. Circular IC detection explanation** (Adjustment Agent)

Detecting that JE-008 is circular is deterministic (same account on both sides, net = 0). Explaining *why* this matters to the IC reconciliation team in a way they'll act on — "this entry records the payable going down and back up to the same balance, which means no cash actually moved between entities; please confirm with the UK sub-controller" — requires language understanding. The LLM generates the explanation; it does not make the quarantine decision.

**3. Rejection explanations to finance users** (Explainer Agent)

Finance teams are not engineers. "ERROR: ACCOUNT_NOT_FOUND code=6315" will not be actioned correctly. The LLM translates structured errors into the language the submitter needs to fix them, in the context of their specific entry.

### What the LLM must never do

- Decide whether a journal entry is balanced (arithmetic)
- Decide which COA node an account maps to without a confidence gate
- Generate any number that appears in a financial statement
- Approve an entry that failed a deterministic check

---

## 4. Failure Mode Handling

### 4.1 Unbalanced entries

**Detection:** `abs(sum(debits) - sum(credits)) > $0.01`  
**Action:** Hard REJECT before any posting. The entry is returned to the submitter with the exact out-of-balance amount.  
**Why $0.01 tolerance?** FX rounding on multi-currency entries can produce sub-cent differences. Any difference above $0.01 is a data error, not rounding.

**Seeded defect caught:** JE-002 debits $28,500 vs credits $25,000 — out of balance by $3,500. Rejected.

### 4.2 Account not in COA

**Detection:** Lookup in COA hash-set before validation.  
**Action:** QUARANTINED (not rejected) because the account *may* be legitimate but new. A human controller reviews whether to: (a) add it to the COA and repost, (b) remap to an existing account, or (c) reject the entry.  
**Why not auto-reject?** A new product line may use account codes not yet in the COA. Auto-rejection would block legitimate entries. Human review preserves both safety and flexibility.

**Seeded defect caught:** JE-005 references account 6315 which does not exist in the COA. Quarantined.

### 4.3 Circular intercompany entries

**Detection:** Same account code appears on both debit and credit sides with equal amounts (net = 0).  
**Action:** QUARANTINED with explanation. This is a warning, not an error, because some memo entries are intentionally circular. A human must confirm intent.

**Seeded defect caught:** JE-008 debits and credits account 2170 for $320,000 — no net effect. Quarantined.

### 4.4 Hallucinated COA mappings

**Prevention:** The COA Mapper never maps an account purely based on LLM output. The flow is:
1. Exact code match → auto-accept (deterministic)
2. Name similarity match above 0.95 → auto-accept with audit flag
3. LLM suggestion with confidence 0.80–0.95 → human review queue
4. LLM confidence < 0.80 → escalate to Controller
5. No match at all → orphan account queue (never silently dropped)

The LLM cannot invent a COA node. It can only suggest from the existing COA.

### 4.5 FX gaps

**Detection:** For each non-USD currency in the TB, check that required rate types (period_average, period_end, opening) exist in the rates table.  
**Action:** If period_end is missing, fall back to period_average for balance sheet items and flag it. Never silently drop a currency row.

**Seeded defect caught:** GBP has no period_end rate. Flagged at ingestion time. GBP cash balance ($412,300 GBP) would use period_average rate with a disclosure flag in the output.

### 4.6 Duplicate TB rows

**Detection:** Count occurrences of (account_code, currency) pairs. Any count > 1 is flagged.  
**Action:** Sum the duplicates for translation purposes; flag in the ingestion anomaly log so a human can trace the root cause in the ERP export.

**Seeded defect caught:** Account 6310 (Travel and Entertainment, USD) appears twice ($245,000 and $38,500). Combined total $283,500 for translation; flagged in report.

---

## 5. Validation and Self-Correction Loop

```
INPUT BATCH
    │
    ▼
[Pre-validation]
  • Schema check
  • Balance check (per entry)
  • COA existence check
  • Circular IC check
    │
    ├── REJECTED ──────────────────► Return to submitter with explanation
    │
    ├── QUARANTINED ────────────────► Human review queue
    │
    ▼
[Post-posting re-validation]
  • Re-check full TB balance (Σ debits == Σ credits)
  • Re-check FX translation completeness
    │
    ├── TB still unbalanced ────────► Rollback batch, alert Controller
    │
    ▼
[Statement-level validation]
  • Balance Sheet: Total Assets == Total Liabilities + Total Equity
  • P&L net income must equal change in Retained Earnings (TB open → close)
  • Cash Flow: indirect method operating income tie-out
    │
    ├── Any check fails ────────────► Halt output, trigger reconciliation agent
    │
    ▼
[Output with provenance tags]
    │
    ▼
  FINAL STATEMENTS
```

The agent never outputs statements if any validation gate fails. It emits a structured error payload instead, with the specific check that failed and the delta, so a human can diagnose immediately.

---

## 6. Audit Traceability

Every amount in every output cell carries a **provenance chain** — an append-only record of every transformation it passed through:

```json
{
  "statement_line": "Accrued Expenses",
  "amount_usd": 2075000.00,
  "provenance": [
    {
      "source": "trial_balance.csv",
      "account_code": "2120",
      "currency": "USD",
      "raw_credit": 1150000.00
    },
    {
      "source": "manual_adjustments.json",
      "entry_id": "JE-001",
      "description": "Accrue Q4 bonus pool",
      "credit_applied": 850000.00
    },
    {
      "source": "manual_adjustments.json",
      "entry_id": "JE-009",
      "description": "Accrue legal fees for ongoing litigation",
      "credit_applied": 75000.00
    }
  ],
  "fx_translation": null
}
```

This means:
- Any auditor can click a cell in the Balance Sheet and see every source row and adjustment that contributed to it.
- Any restatement or period-comparison question can be answered by diffing provenance chains.
- No number is ever the output of an LLM calculation — every number is traceable to source arithmetic.

---

## 7. What the Mock Data Revealed

Running the prototype against the provided data surfaces the following defects (some beyond what the PDF disclosed):

| # | File | Defect | Detected by |
|---|---|---|---|
| 1 | trial_balance.csv | Account 6310 (T&E) duplicated in USD | Ingestion Agent |
| 2 | trial_balance.csv | Account 9999 (Suspense) not in COA | Ingestion Agent |
| 3 | fx_rates.csv | GBP missing period_end rate | Ingestion Agent |
| 4 | manual_adjustments.json | JE-002 out of balance by $3,500 | Adjustment Agent |
| 5 | manual_adjustments.json | JE-005 references non-existent account 6315 | Adjustment Agent |
| 6 | manual_adjustments.json | JE-008 circular IC entry (net zero effect) | Adjustment Agent |
| 7 | prior_period_tb.csv | Account 6905 not in current COA (renamed to 6900) | COA Mapper |
| 8 | chart_of_accounts.csv | Accounts 1150 and 2170 have cf_category = "TBD" | COA Mapper |
| 9 | trial_balance.csv | PP&E Cost jumped $5.2M QoQ without corresponding adjustment | Analytics (not yet built) |

Items 1–6 are caught by the prototype. Items 7–9 require the COA Mapper Agent and cross-period analytics, which are out of scope for this slice.

---

## 8. Technology Choices

- **Python + stdlib only** for the prototype — no framework dependencies means it's easier to embed in any pipeline.
- **Pydantic / dataclasses** for schema validation at ingestion — fail fast on missing required fields.
- **Anthropic Claude API** for Explainer Agent only — one clean, auditable integration point.
- **JSON provenance logs** — human-readable, diff-able, importable into any BI tool.
- **Exit code 1 on any rejected/quarantined entries** — integrates cleanly into CI/CD pipelines and ERP webhook workflows.
