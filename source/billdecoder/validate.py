"""Arithmetic and sanity checks on an extracted record. Failures trigger a model re-read."""
from __future__ import annotations

from .normalize import to_month


def _close(a, b, tol_abs=1.01, tol_rel=0.0) -> bool:
    return abs(a - b) <= max(tol_abs, tol_rel * max(abs(a), abs(b)))


def _prev_month(ym: str, n: int = 1) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    idx = y * 12 + (m - 1) - n
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


def check_record(r: dict) -> list[str]:
    """Return human-readable problems. An empty list means the record looks internally consistent."""
    problems: list[str] = []

    for f in ("provider", "bill_month", "due_date", "units_consumed", "current_bill", "payable_within_due_date"):
        if r.get(f) is None:
            problems.append(f"`{f}` is missing; re-check whether it is printed.")

    prev, cur, units = r.get("previous_reading"), r.get("current_reading"), r.get("units_consumed")
    if prev is not None and cur is not None and units is not None and not r.get("net_metering", {}).get("is_net_metered"):
        used = (cur - prev) * (r.get("multiplying_factor") or 1)
        if not _close(used, units):
            problems.append(f"(current_reading - previous_reading) x MF = {used:g} but units_consumed = {units:g}.")

    charges = r.get("charges") or []
    tc = r.get("total_charges")
    layout = r.get("layout")
    if charges and tc is not None:
        s = sum(c["amount"] for c in charges)
        if layout == "digital_breakdown":
            # Total FPA is printed outside the subtotal on this layout.
            s = sum(c["amount"] for c in charges if c["type"] != "fpa")
        if not _close(s, tc):
            problems.append(f"charge lines sum to {s:,.2f} but total_charges = {tc:,.2f}.")

    taxes = r.get("taxes") or []
    tt = r.get("total_taxes")
    if taxes and tt is not None and not _close(sum(t["amount"] for t in taxes), tt):
        problems.append(f"tax lines sum to {sum(t['amount'] for t in taxes):,.2f} but total_taxes = {tt:,.2f}.")

    cb = r.get("current_bill")
    if layout in ("ke", "digital_breakdown") and None not in (tc, tt, cb) and not _close(tc + tt, cb):
        problems.append(f"total_charges + total_taxes = {tc + tt:,.2f} but current_bill = {cb:,.2f}.")

    pw, pa = r.get("payable_within_due_date"), r.get("payable_after_due_date")
    if pw is not None and pa is not None and pa < pw and pw > 0:
        problems.append(f"payable_after_due_date ({pa:g}) is lower than payable_within_due_date ({pw:g}).")

    bm = r.get("bill_month")
    hist = r.get("usage_history") or []
    if bm and hist:
        months = [h["month"] for h in hist]
        if len(months) < 12:
            problems.append(f"usage_history has only {len(months)} months; the history usually shows 12-13.")
        if any(m > bm for m in months):
            problems.append("usage_history contains months after the bill month; check the years.")
        expected = {_prev_month(bm, k) for k in range(1, 12)}
        missing = sorted(expected - set(months))
        if len(hist) >= 6 and missing:
            problems.append(f"usage_history is missing months {missing}; check month/year labels.")
        if bm in months:
            cur_hist = next(h["units"] for h in hist if h["month"] == bm)
            if units is not None and cur_hist is not None and not _close(cur_hist, units, 1.5, 0):
                problems.append(f"usage_history shows {cur_hist:g} units for the bill month but units_consumed = {units:g}.")

    fpa_month = (r.get("fpa") or {}).get("reference_month")
    if fpa_month and bm and to_month(fpa_month) and fpa_month > bm:
        problems.append("fpa.reference_month is after the bill month; check the year.")
    return problems
