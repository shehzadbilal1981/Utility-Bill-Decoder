"""The staff-facing bill check and case status (guide section 7.2).

Unlike `validate.py`, which decides whether the model should re-read an image, these four checks are shown to
helpdesk staff. They never change the extracted values.
"""
from __future__ import annotations

from dataclasses import dataclass

MATCH, MISMATCH, CANT_CHECK = "Match", "Doesn't match", "Can't check"
READY, NEEDS_REVIEW = "Ready", "Needs review"
TOLERANCE = 1.0
_EPS = 1e-6  # float noise, so a printed difference of exactly 1 still matches


@dataclass(frozen=True)
class Check:
    name: str
    result: str
    compared: str  # the numbers that were compared
    note: str = ""


def _n(x) -> str:
    return f"{x:,.2f}".rstrip("0").rstrip(".")


def _same(a, b) -> bool:
    return abs(a - b) <= TOLERANCE + _EPS


def _compare(name: str, left: float, right: float, left_text: str, right_text: str, fpa: list[float]) -> Check:
    compared = f"{left_text} vs {right_text}"
    if _same(left, right):
        return Check(name, MATCH, compared)
    diff = left - right
    note = f"Difference of {_n(abs(diff))}. Please review the bill: a value may be misread, or a line printed elsewhere."
    if any(_same(abs(diff), f) for f in fpa if f):
        note = (f"The difference of {_n(abs(diff))} equals the fuel adjustment (FPA), which this bill appears to print "
                f"outside this subtotal. Please confirm on the image.")
    return Check(name, MISMATCH, compared, note)


def _check_units(l1: dict, record: dict) -> Check:
    prev, cur, units = l1["previous_reading"], l1["current_reading"], l1["units_consumed"]
    missing = [n for n, v in (("previous reading", prev), ("current reading", cur), ("units consumed", units)) if v is None]
    if missing:
        note = f"Not available: {', '.join(missing)}."
        if len(record.get("meter_registers") or []) > 1:
            note += " The meter section has several reading rows (such as peak and off-peak), so there is no single pair to compare."
        return Check("Units", CANT_CHECK, "", note)
    mf = record.get("multiplying_factor")
    mf = 1 if mf is None else mf
    left = (cur - prev) * mf
    text = f"{_n(cur)} − {_n(prev)} = {_n(cur - prev)}"
    if mf != 1:
        text = f"({_n(cur)} − {_n(prev)}) × MF {_n(mf)} = {_n(left)}"
    return _compare("Units", left, units, text, f"units consumed {_n(units)}", [])


def _check_lines(name: str, lines: list[dict], total, what: str, fpa: list[float]) -> Check:
    if total is None:
        return Check(name, CANT_CHECK, "", f"No printed total for {what} was found.")
    if not lines:
        return Check(name, CANT_CHECK, "", f"The bill shows only a combined figure ({_n(total)}); no separate {what} lines.")
    s = sum(i["amount"] for i in lines)
    return _compare(name, s, total, f"{len(lines)} line{'s' if len(lines) != 1 else ''} add up to {_n(s)}",
                    f"printed total {_n(total)}", fpa)


def _check_current_bill(l1: dict, fpa: list[float]) -> Check:
    tc, tt, cb = l1["total_charges"], l1["total_taxes"], l1["current_bill"]
    missing = [n for n, v in (("total charges", tc), ("total taxes", tt), ("current bill", cb)) if v is None]
    if missing:
        return Check("Current bill", CANT_CHECK, "", f"Not available: {', '.join(missing)}.")
    return _compare("Current bill", tc + tt, cb, f"{_n(tc)} + {_n(tt)} = {_n(tc + tt)}", f"current bill {_n(cb)}", fpa)


def run_checks(level1: dict, record: dict) -> list[Check]:
    """The four checks. `record` supplies only what Level 1 has no field for: MF, reading rows and total FPA."""
    fpa = [abs(c["amount"]) for c in level1["charges"] if c["type"] == "fpa"]
    total_fpa = (record.get("fpa") or {}).get("amount")
    if total_fpa is not None:
        fpa.append(abs(total_fpa))
    return [
        _check_units(level1, record),
        _check_lines("Charges", level1["charges"], level1["total_charges"], "charge", fpa),
        _check_lines("Taxes", level1["taxes"], level1["total_taxes"], "tax", []),
        _check_current_bill(level1, fpa),
    ]


def case_status(level1: dict, checks: list[Check]) -> tuple[str, list[str]]:
    """Return (status, reasons). Reasons are empty when the case is Ready."""
    reasons = [f"{c.name} check doesn't match" for c in checks if c.result == MISMATCH]
    if level1["due_date"] is None:
        reasons.append("Due date is missing")
    if level1["payable_within_due_date"] is None:
        reasons.append("Amount payable by the due date is missing")
    return (NEEDS_REVIEW if reasons else READY), reasons
