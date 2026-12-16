"""Phase 9.4: plain-language explanations for every way an Ecommerce diagnostic run can fail or come back incomplete.

Two separate things can go wrong and they are explained separately:
* the RUN failed (``error_kind``): the service could not be reached, refused the authorisation, replied wrongly, was busy ...
* the run COMPLETED but the diagnostic itself reported an error (``result.error_code``): the database guard refused the
  connection, the database was unavailable, the time budget ran out ...

The texts are fixed strings: nothing from the service, the driver or the database is ever copied into them, and none of them
suggests a retry that would reuse a consumed authorisation (every retry needs a NEW admission).
"""

from __future__ import annotations

from typing import Any

from app.persistence.diagnostic_runs import ERROR_KINDS

NEW_ADMISSION = "The one-shot authorisation for this decision is consumed; admit a new decision to try again."

EXPLANATIONS: dict[str, str] = {
    "busy": "The Ecommerce service runs ONE diagnostic at a time and was busy. " + NEW_ADMISSION,
    "timeout": "The diagnostic did not finish within its time limit. Its authorisation is consumed; admit a new decision to try again.",
    "service_unavailable": ("The Ecommerce service could not be reached, or its connection could not be trusted (the service was not "
                            "running, refused the connection, or its certificate was not the pinned one). " + NEW_ADMISSION +
                            " Ask the owner to check that the service is running and that its certificate matches the one the API pins."),
    "identity_mismatch": ("The service replied for a different decision, tool or invocation than the one sent, so the reply was thrown away. "
                          + NEW_ADMISSION),
    "authorisation_rejected": ("The service refused the invocation authorisation (expired, already used, not for this tool or arguments, or "
                               "signed by an unknown key). Nothing was run. " + NEW_ADMISSION),
    "output_rejected": ("The service replied, but the reply failed the independent safety checks (shape, size, digest or sensitive "
                        "content), so it was discarded and not stored. " + NEW_ADMISSION),
    "result_too_large": "The diagnostic result was larger than the allowed size and was discarded. " + NEW_ADMISSION,
    "guard_refused": ("The database guard refused the connection or a statement, so nothing was read. The service must run as the "
                      "dedicated read-only account. " + NEW_ADMISSION),
    "db_error": "The database could not complete the diagnostic (details withheld). " + NEW_ADMISSION,
    "tool_error": "The diagnostic could not be run as requested (for example an invalid argument). " + NEW_ADMISSION,
    "cancelled": ("Cancellation was requested and this run's worker has now exited. Nothing is claimed about the read-only query at the "
                  "service, which stops at its own time limit."),
    "expired": "The run did not finish before its deadline and was expired.",
    "interrupted": "The API restarted while this run was active, after its deadline.",
}

RESULT_CODE_EXPLANATIONS: dict[str, str] = {
    "ECOM-GUARD-REFUSED": ("The read-only database guard refused the connection (wrong database, wrong account, impersonation, missing "
                           "read-only proof, or access to the simulation database). Nothing was queried. This cannot be bypassed."),
    "ECOM-DB-ERROR": "The database reported an error and the diagnostic could not finish (details withheld). Nothing was changed.",
    "ECOM-SCHEMA-MISMATCH": "The database does not have the tables or columns this check needs. Run the target check to see which are missing.",
    "ECOM-RULE-CONFIG": "The data-quality rule file could not be used, so the check did not run.",
    "ECOM-TIMEOUT": "The diagnostic ran out of time. This is an incomplete run, not a clean one. Nothing was changed.",
    "ECOM-BUSY": "The service had no free worker, so nothing was queried. This is an incomplete run, not a clean one.",
    "ECOM-PARTIAL": "Some rules could not be assessed. The counts come only from the rules that ran; an unassessed rule is not a pass.",
    "DIAG-INVALID-INPUT": "The diagnostic rejected an argument as invalid. Nothing was queried.",
    "DIAG-INTERNAL": "The diagnostic hit an unexpected internal error (details withheld).",
}


def run_explanation(error_kind: str | None) -> str | None:
    return EXPLANATIONS.get(error_kind) if error_kind else None


def result_explanation(result: Any) -> str | None:
    """The explanation for a completed run whose diagnostic reported an error code (looked up by fixed code only)."""
    if not isinstance(result, dict):
        return None
    code = result.get("error_code")
    return RESULT_CODE_EXPLANATIONS.get(code) if isinstance(code, str) else None


assert set(EXPLANATIONS) == set(ERROR_KINDS), "every run error kind needs an explanation"
