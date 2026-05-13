"""
explainer.py — LLM-powered plain-English explanations for finance users.

This is the ONLY place in the prototype that calls an LLM.
Everything upstream (loading, validation, status determination) is
deterministic code. The LLM here is used purely for communication —
translating structured error codes into language a finance team member
can act on, without needing to understand system internals.

Requires: ANTHROPIC_API_KEY environment variable.
If not set, falls back to a template-based message.
"""

import json
import os
import urllib.request
import urllib.error

ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"
MODEL = "claude-sonnet-4-20250514"


def _build_prompt(entry_data: dict, issues: list, status: str) -> str:
    issues_text = "\n".join(f"  - [{i['severity']}] ({i['code']}) {i['message']}" for i in issues)
    entry_json = json.dumps(entry_data, indent=2)
    return f"""You are a financial controller reviewing journal entries for the finance team.
An automated validation system flagged the following journal entry before it could be posted.

Journal Entry:
{entry_json}

Validation Issues Found:
{issues_text}

Status determined by system: {status}

Your job:
1. Write a short explanation (2-3 sentences) telling the submitter WHAT is wrong, in plain English.
   Do not use codes like "ACCOUNT_NOT_FOUND". Speak as a helpful controller, not a system log.
2. Write a specific suggested fix (1-2 sentences) telling them exactly what to change.

Respond ONLY with valid JSON — no markdown fences, no preamble:
{{"explanation": "...", "suggested_fix": "..."}}"""


def explain_rejection(entry_data: dict, issues: list, status: str) -> tuple:
    """
    Returns (explanation: str, suggested_fix: str).
    Falls back gracefully if no API key or network error.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY", "")

    if not api_key:
        # Template fallback — still useful without LLM
        codes = {i["code"] for i in issues}
        if "UNBALANCED" in codes:
            diff = None
            for i in issues:
                if i["code"] == "UNBALANCED":
                    diff = i["message"]
            return (
                f"This journal entry cannot be posted because it is out of balance. {diff}. "
                f"Every journal entry must have equal debits and credits.",
                "Review the line amounts and correct so that total debits equal total credits, then resubmit.",
            )
        if "ACCOUNT_NOT_FOUND" in codes:
            missing = [i["message"].split("Account ")[1].split(" ")[0] for i in issues if i["code"] == "ACCOUNT_NOT_FOUND"]
            return (
                f"This entry references account(s) {', '.join(missing)} that do not exist in the current "
                f"Chart of Accounts. The entry has been quarantined until the account mapping is resolved.",
                "Check whether the account code is a typo or a new account that needs to be added to the COA first. "
                "Contact the Controller if unsure.",
            )
        if "CIRCULAR_ENTRY" in codes:
            return (
                "This entry debits and credits the same account for the same amount, which produces no net change. "
                "It has been flagged for review because it may be a recording error or a duplicate.",
                "Confirm whether this entry is intentional (e.g., a memo entry). "
                "If it is a genuine intercompany settlement, ensure the offsetting entity's entry is also posted.",
            )
        return (
            "This entry was flagged by automated validation. See issue details above.",
            "Review and correct the issues listed, then resubmit.",
        )

    # --- Call Claude ---
    payload = json.dumps({
        "model": MODEL,
        "max_tokens": 400,
        "messages": [{"role": "user", "content": _build_prompt(entry_data, issues, status)}],
    }).encode("utf-8")

    req = urllib.request.Request(
        ANTHROPIC_API_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            text = data["content"][0]["text"].strip()
            # Strip markdown fences if model adds them
            if text.startswith("```"):
                lines = text.splitlines()
                text = "\n".join(lines[1:-1] if lines[-1].startswith("```") else lines[1:])
            parsed = json.loads(text)
            return parsed.get("explanation", ""), parsed.get("suggested_fix", "")
    except urllib.error.HTTPError as e:
        return f"API error {e.code}: could not generate explanation.", "Review issues manually."
    except Exception as e:
        return f"Could not generate explanation ({e}).", "Review issues manually."
