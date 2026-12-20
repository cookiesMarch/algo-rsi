"""Allowlisted development feedback from trusted evaluation adapters."""

_FAILURES = {
    "noSubmission",
    "rejectedSubmission",
    "constraint",
    "timeout",
    "memory",
    "execution",
    "format",
}


def project_cases(
    observations: list[tuple[str | None, int | None]], *, limit_ns: int
) -> dict:
    """Expose only anonymous positions, recognized failures and measured times."""
    cases = []
    for position, (failure, first_ns) in enumerate(observations, 1):
        row = {"case": position}
        if type(failure) is str and failure in _FAILURES:
            row["failure"] = failure
        elif type(first_ns) is int and 0 <= first_ns <= limit_ns:
            row["firstCompliantSeconds"] = round(first_ns / 1e9, 4)
        if len(row) > 1:
            cases.append(row)
    return {"cases": cases} if cases else {}
