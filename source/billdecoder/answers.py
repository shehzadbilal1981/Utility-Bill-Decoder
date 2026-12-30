"""Level 2: answer customer questions from an extracted bill record.

All arithmetic happens here, in code. The 12 standard question types are answered by deterministic
calculators (precise and reproducible); any other question goes to the model together with the record
and these pre-computed facts (see `answer_question`).
"""
from __future__ import annotations

import re
from statistics import mean
from typing import Callable

MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
               "October", "November", "December"]
SUMMER, WINTER = (6, 7, 8), (12, 1, 2)


# ----------------------------------------------------------------------------- formatting helpers
def add_months(ym: str, n: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    idx = y * 12 + (m - 1) + n
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


def mname(ym: str | None) -> str:
    if not ym:
        return "an unstated month"
    return f"{MONTH_NAMES[int(ym[5:7]) - 1]} {ym[:4]}"


def num(x, decimals: int | None = None) -> str:
    if x is None:
        return "n/a"
    if decimals is None:
        decimals = 0 if float(x).is_integer() else 2
    return f"{x:,.{decimals}f}"


def dname(iso: str | None) -> str:
    """'2026-04-21' -> '21 April 2026'."""
    if not iso:
        return "date not shown"
    return f"{int(iso[8:10])} {MONTH_NAMES[int(iso[5:7]) - 1]} {iso[:4]}"


def pkr(x, decimals: int | None = None) -> str:
    return f"PKR {num(x, decimals)}"


def units_str(x) -> str:
    return f"{num(x)} units" if x is not None else "an unknown number of units"


def pct(part, whole) -> str:
    return f"{part / whole * 100:.1f}%" if whole else "n/a"


def _close(a, b, tol_abs=10.0, tol_rel=0.01) -> bool:
    return abs(a - b) <= max(tol_abs, tol_rel * max(abs(a), abs(b)))


# ----------------------------------------------------------------------------- data access
class BillView:
    """Convenience accessors over a normalised record."""

    def __init__(self, record: dict):
        self.r = record
        self.bm: str | None = record.get("bill_month")
        self.units = record.get("units_consumed")
        self.usage = {h["month"]: h["units"] for h in record.get("usage_history") or [] if h.get("units") is not None}
        self.billing = {h["month"]: h for h in record.get("billing_history") or []}
        if self.bm and self.units is None and self.bm in self.usage:
            self.units = self.usage[self.bm]

    def units_for(self, ym: str):
        if ym == self.bm and self.units is not None:
            return self.units
        return self.usage.get(ym)

    def prev12(self) -> list[tuple[str, float]]:
        """(month, units) for the 12 months before the bill month that are printed."""
        if not self.bm:
            return sorted((m, u) for m, u in self.usage.items())[-12:]
        months = [add_months(self.bm, -k) for k in range(12, 0, -1)]
        return [(m, self.usage[m]) for m in months if m in self.usage]

    def fixed_charges(self) -> float:
        return sum(c["amount"] for c in self.r.get("charges") or [] if c["type"] == "fixed")

    def fpa_amount(self):
        fpa = (self.r.get("fpa") or {}).get("amount")
        if fpa is not None:
            return fpa
        lines = [c["amount"] for c in self.r.get("charges") or [] if c["type"] == "fpa"]
        return sum(lines) if lines else None

    @property
    def net_metered(self) -> bool:
        return bool((self.r.get("net_metering") or {}).get("is_net_metered"))


# ----------------------------------------------------------------------------- Q1..Q12
def q_net_metering(v: BillView) -> str:
    ev = [e.rstrip(".") for e in (v.r.get("net_metering") or {}).get("evidence") or []][:4]
    regs = v.r.get("meter_registers") or []
    if v.net_metered:
        lead = "This is a net-metered (solar) connection."
    else:
        lead = "This is a standard connection, not a net-metered (solar) one."
        # Fixed wording: the model's own evidence for a standard connection is often beside the point.
        ev = ["there is no net-metering label, no export/import meter readings and no net-metering credit on the bill"]
    if regs and not v.net_metered:
        names = ", ".join(r["name"] for r in regs if r.get("name"))
        if names:
            ev.append(f"the meter section shows only consumption readings ({names})")
    return f"{lead} How I can tell: {'; '.join(ev)}."


def q_highest_month(v: BillView) -> str:
    hist = v.prev12()
    if not hist:
        return "The bill does not show a readable monthly usage history, so I can't tell which month was highest."
    top = max(u for _, u in hist)
    tops = [m for m, u in hist if u == top]
    span = f"{mname(hist[0][0])} to {mname(hist[-1][0])}"
    ans = (f"In the 12 months of history before this bill ({span}), the highest consumption was "
           f"{' and '.join(mname(m) for m in tops)} with {units_str(top)}.")
    if len(hist) < 12:
        ans += f" (Only {len(hist)} of those months are readable on the bill.)"
    if v.units is not None and v.bm:
        if v.units > top:
            ans += (f" If you count the current bill month, {mname(v.bm)} is higher still at {units_str(v.units)}, "
                    f"making it the highest of the last 12 months.")
        else:
            ans += f" The current bill month ({mname(v.bm)}) used {units_str(v.units)}, which is lower, so the answer is the same either way."
    return ans


def q_fpa(v: BillView) -> str:
    fpa = v.r.get("fpa") or {}
    total = v.fpa_amount()
    if total is None:
        return "The bill does not show a fuel price adjustment (FPA/FCA) charge."
    ref = fpa.get("reference_month")
    ans = f"Your bill includes a fuel price adjustment (FPA/FCA) of {pkr(total)}"
    ans += f", which relates to electricity used in {mname(ref)}." if ref else ". The bill does not state which month's consumption it relates to."
    if fpa.get("units") is not None and fpa.get("rate_per_unit") is not None:
        ans += f" It is calculated on {units_str(fpa['units'])} at PKR {fpa['rate_per_unit']:g} per unit."
    elif fpa.get("units") == 0:
        used = v.units_for(ref) if ref else None
        ans += " The bill's note prints 0 units for that month" + (
            f", although its history shows {units_str(used)}, so the rate per unit can't be confirmed." if used else ".")
    elif fpa.get("units") is not None:
        ans += f" It is applied to {units_str(fpa['units'])} from that month."
    elif fpa.get("rate_per_unit") is not None:
        ans += f" The rate shown is PKR {fpa['rate_per_unit']:g} per unit."
    lines = [c["amount"] for c in v.r.get("charges") or [] if c["type"] == "fpa"]
    if lines and not _close(sum(lines), total, 1.0, 0.0):
        ans += (f" The FPA charge line itself is {pkr(sum(lines))}; the difference to the total is tax charged on the FPA "
                f"(for example GST/ED on FPA).")
    return ans


_WINDOW_DATE = re.compile(r"\b(\d{1,2})(?:[-/ ]([A-Za-z]{3,9})|[-/](\d{1,2})|--(CT))(?:[-/ ](\d{4}|\d{2}))?\b")


def _window_text(window: str | None, due: str | None) -> str:
    """'Till 15-OCT-26' -> 'until 15 October 2026'. Any part that isn't a clear date is kept as printed."""
    if not window:
        return "after the due date"
    printed_badly = False

    def date(m: re.Match) -> str:
        nonlocal printed_badly
        day, name, number, broken, year = m.groups()
        if broken:  # some LESCO bills print 01-OCT as "01--CT"
            printed_badly, name = True, "OCT"
        month = int(number) if number else next(
            (i for i, n in enumerate(MONTH_NAMES, 1) if n[:3].lower() == name[:3].lower()), 0)
        if not (1 <= month <= 12 and 1 <= int(day) <= 31):
            return m.group(0)
        if year:
            y = int(year) + (2000 if len(year) == 2 else 0)
        elif due:
            y = int(due[:4]) + (1 if month < int(due[5:7]) else 0)
        else:
            return f"{int(day)} {MONTH_NAMES[month - 1]}"
        return f"{int(day)} {MONTH_NAMES[month - 1]} {y}"

    text = _WINDOW_DATE.sub(date, window.strip())
    text = re.sub(r"^(till|upto|up to|until)\b", "until", text, flags=re.I)
    text = re.sub(r"^(from|after)\b", lambda m: m.group(1).lower(), text, flags=re.I)
    text = re.sub(r"(\d{4}) ?- ?(?=\d)", r"\1 to ", text)
    if re.match(r"\d.* to \d", text):
        text = f"from {text}"
    return text + (f" (printed as '{window.strip()}')" if printed_badly else "")


def q_late_payment(v: BillView) -> str:
    r = v.r
    pw, due = r.get("payable_within_due_date"), r.get("due_date")
    opts = [o for o in r.get("late_payment_options") or [] if o.get("payable_amount") is not None or o.get("surcharge_amount") is not None]
    if pw is None:
        return ("The amount payable by the due date isn't readable on this bill, so I can't say how much a late payment "
                "would add." + (f" The highest late amount printed is {pkr(r['payable_after_due_date'])}."
                                if r.get("payable_after_due_date") is not None else ""))
    if pw <= 0:
        return (f"Nothing is payable on this bill (amount payable {pkr(pw)}), so no late payment surcharge applies.")
    if not opts and r.get("payable_after_due_date") is None:
        return "The bill does not show the late payment surcharge or the amount payable after the due date."
    ans = f"If you pay by the due date ({dname(due)}) you pay {pkr(pw)}."
    parts = []
    for o in opts:
        sur = o.get("surcharge_amount")
        pay = o.get("payable_amount")
        if sur is None and pay is not None and pw is not None:
            sur = pay - pw
        label = _window_text(o.get("window"), due)
        rate = f" ({o['surcharge_rate']})" if o.get("surcharge_rate") else ""
        if pay is None and sur is not None and pw is not None:
            pay = pw + sur
        amount = f"a late payment surcharge of {pkr(sur)}{rate}" if sur is not None else "a late payment surcharge"
        parts.append(f"{label}: {amount}" + (f", making the total {pkr(pay)}" if pay is not None else ""))
    if parts:
        ans += " If you pay late: " + "; ".join(parts) + "."
    else:
        pa = r.get("payable_after_due_date")
        ans += f" After the due date the amount payable becomes {pkr(pa)}, i.e. {pkr(pa - pw)} more."
    totals = [o["payable_amount"] for o in opts if o.get("payable_amount") is not None]
    if len(totals) > 1 and totals[0] != totals[-1]:
        ans += " These are alternative totals depending on when you pay; the surcharges are not added together."
    return ans


def q_same_month_last_year(v: BillView) -> str:
    if not v.bm or v.units is None:
        return "The bill month or this month's units are not readable, so I can't compare with last year."
    ly = add_months(v.bm, -12)
    prev = v.usage.get(ly)
    if prev is None:
        return (f"This month ({mname(v.bm)}) you used {units_str(v.units)}, but the bill's history does not show "
                f"{mname(ly)}, so I can't compare with the same month last year.")
    diff = v.units - prev
    if diff == 0:
        return f"No. You used {units_str(v.units)} in {mname(v.bm)}, exactly the same as {mname(ly)}."
    word = "more" if diff > 0 else "fewer"
    yes_no = "Yes" if diff > 0 else "No"
    change = f" ({pct(abs(diff), prev)} {'higher' if diff > 0 else 'lower'})" if prev > 0 else ""
    return (f"{yes_no}. You used {units_str(v.units)} in {mname(v.bm)} compared with {units_str(prev)} in {mname(ly)}, "
            f"which is {num(abs(diff))} units {word}{change}.")


def q_average(v: BillView) -> str:
    hist = v.prev12()
    if not hist:
        return "The bill does not show a readable usage history, so I can't work out a monthly average."
    avg = mean(u for _, u in hist)
    ans = (f"Over the {len(hist)} months of history shown before this bill ({mname(hist[0][0])} to {mname(hist[-1][0])}), "
           f"you used {num(sum(u for _, u in hist))} units in total, an average of {num(avg, 1)} units per month.")
    if v.units is not None:
        diff = v.units - avg
        rel = "above" if diff > 0 else "below"
        ans += (f" This month ({mname(v.bm)}) you used {units_str(v.units)}, which is {num(abs(diff), 1)} units "
                f"{f'({pct(abs(diff), avg)}) ' if avg > 0 else ''}{rel} that average." if diff else " This month is exactly at the average.")
    return ans


def q_summer_winter(v: BillView) -> str:
    hist = v.prev12()
    s = [(m, u) for m, u in hist if int(m[5:7]) in SUMMER]
    w = [(m, u) for m, u in hist if int(m[5:7]) in WINTER]
    if not s or not w:
        return "The bill's history doesn't include both summer (June-August) and winter (December-February) months, so I can't compare them."
    st, wt = sum(u for _, u in s), sum(u for _, u in w)
    sa, wa = st / len(s), wt / len(w)
    fmt = lambda xs: ", ".join(f"{mname(m)[:3]} {m[2:4]}: {num(u)}" for m, u in xs)
    diff = st - wt
    more = "more" if diff >= 0 else "less"
    ans = (f"Using the 12-month history on the bill: summer (June-August) totals {num(st)} units ({fmt(s)}) and winter "
           f"(December-February) totals {num(wt)} units ({fmt(w)}). So you use {num(abs(diff))} units {more} in summer than "
           f"in winter, which is about {num(abs(sa - wa), 1)} units {more} per month on average "
           f"({num(sa, 1)} vs {num(wa, 1)} units/month)")
    ans += f", or {sa / wa:.1f} times as much." if wa > 0 and sa / wa >= 1.05 else "."
    if len(s) < 3 or len(w) < 3:
        ans += " Note: not all six months are readable on the bill, so averages use the months available."
    return ans


def q_payments(v: BillView) -> str:
    bh = [h for h in v.r.get("billing_history") or [] if h.get("billed_amount") is not None]
    if v.bm:
        bh = [h for h in bh if h["month"] < v.bm]
    if not bh:
        return "The bill does not show a payment history, so I can't check whether every bill was paid."
    unpaid, partial, paid, nothing_due, unmatched = [], [], [], [], []
    for h in bh:
        b, p = h["billed_amount"], h.get("payment_amount")
        if h.get("pay_date") and h["pay_date"][:7] < h["month"]:
            unmatched.append(h)  # paid before the bill's month, so it can't be a payment of that bill
        elif b <= 0:
            nothing_due.append(h)
        elif p is None or p == 0:
            unpaid.append(h)
        elif p < b and not _close(p, b):
            partial.append(h)
        else:
            paid.append(h)
    n = len(bh)
    span = f"{mname(bh[0]['month'])} to {mname(bh[-1]['month'])}"
    if n < 12:
        ans = f"The bill only shows payment history for {n} month{'s' if n != 1 else ''} ({span}), not 12, so I can only check those. "
    else:
        ans = f"Checking the {n} months of billing history shown ({span}): "
    if unmatched:
        ans += ("The latest payments printed are " + ", ".join(
            f"{pkr(h['payment_amount'])} on {dname(h['pay_date'])}" for h in sorted(unmatched, key=lambda h: h["pay_date"]))
            + ". They were made before the bills printed beside them (" + ", ".join(
            f"{mname(h['month'])}: {pkr(h['billed_amount'])}" for h in unmatched)
            + "), so the bill shows no payment made against those bills.")
        if paid or partial or unpaid:
            ans += f" Of the other bills shown, {len(paid)} were paid in full and {len(partial) + len(unpaid)} were not."
    elif not unpaid and not partial:
        ans += f"{'Of those, e' if n < 12 else 'e'}very bill shown was paid in full ({len(paid)} paid"
        ans += f", {len(nothing_due)} with nothing due)." if nothing_due else ")."
    else:
        ans += f"{'Of those, n' if n < 12 else 'n'}ot every bill was paid in full. {len(paid)} were paid in full"
        if unpaid:
            ans += "; no payment was recorded for " + ", ".join(
                f"{mname(h['month'])} (bill {pkr(h['billed_amount'])})" for h in unpaid)
        if partial:
            ans += "; part-payments were made for " + ", ".join(
                f"{mname(h['month'])} (paid {pkr(h['payment_amount'])} of {pkr(h['billed_amount'])})" for h in partial)
        ans += "."
        overs = [h for h in paid if h.get("payment_amount") and h["payment_amount"] > h["billed_amount"] * 1.05]
        if overs:
            ans += " Some later payments were larger than that month's bill, e.g. " + ", ".join(
                f"{mname(h['month'])} (paid {pkr(h['payment_amount'])} on a {pkr(h['billed_amount'])} bill)" for h in overs[:2]) + "."
    if v.net_metered:
        ans += " Note: this is a net-metered connection, so solar export credits also offset some bills."
    arr = v.r.get("arrears")
    if arr is not None and arr > 0:
        ans += f" This bill also carries arrears of {pkr(arr)} from earlier unpaid amounts."
    elif arr is not None and arr < 0:
        ans += f" The previous balance on this bill is {pkr(arr)}, a credit, so nothing was outstanding when this bill was issued."
    elif arr == 0:
        ans += " This bill shows no arrears, so nothing was outstanding when it was issued."
    return ans


def q_trend3(v: BillView) -> str:
    if not v.bm:
        return "The bill month isn't readable, so I can't identify the last three months."
    months = [add_months(v.bm, -2), add_months(v.bm, -1), v.bm]
    vals = [v.units_for(m) for m in months]
    if any(x is None for x in vals):
        return "The units for one of the last three months are not readable on the bill, so I can't describe the trend."
    a, b, c = vals
    seq = ", ".join(f"{mname(m)}: {units_str(x)}" for m, x in zip(months, vals))
    if a < b < c:
        trend = "gone up each month"
    elif a > b > c:
        trend = "gone down each month"
    elif c > a:
        trend = "gone up overall, though not steadily"
    elif c < a:
        trend = "gone down overall, though not steadily"
    else:
        trend = "ended where they started"
    ans = f"Taking the last 3 months as the current bill month and the two before it ({seq}), your units have {trend}"
    if a:
        ans += f": a change of {'+' if c - a >= 0 else '-'}{num(abs(c - a))} units ({pct(abs(c - a), a)}) from {mname(months[0])} to {mname(months[2])}."
    else:
        ans += "."
    return ans


def forecast_next(v: BillView) -> tuple[float | None, str]:
    """Seasonal estimate for next month's units, with an explanation of the method."""
    if not v.bm:
        return None, "the bill month isn't readable"
    nxt = add_months(v.bm, 1)
    ly_cur, ly_next = v.usage.get(add_months(v.bm, -12)), v.usage.get(add_months(nxt, -12))
    hist = v.prev12()
    if ly_next is not None and ly_cur and v.units and ly_cur > 0 and v.units > 0:
        ratio = v.units / ly_cur
        if 0.5 <= ratio <= 2.0:
            est = ly_next * ratio
            return est, (f"last year you used {units_str(ly_next)} in {mname(add_months(nxt, -12))}; this month's usage "
                         f"({units_str(v.units)}) is {ratio:.2f}x the same month last year ({units_str(ly_cur)}), so I scaled "
                         f"last year's figure by that ratio")
        recent = [(m, v.units_for(m)) for m in (add_months(v.bm, -2), add_months(v.bm, -1), v.bm)]
        recent = [(m, u) for m, u in recent if u is not None]
        months = ", ".join(f"{mname(m)}: {num(u)}" for m, u in recent)
        return mean(u for _, u in recent), (
            f"I averaged your most recent months ({months}). Last year's figures ({mname(add_months(v.bm, -12))}: "
            f"{num(ly_cur)}, {mname(add_months(nxt, -12))}: {num(ly_next)}) are too different from this year's to give a "
            f"reliable pattern")
    if ly_next is not None:
        return ly_next, f"I used the same month last year ({mname(add_months(nxt, -12))}: {units_str(ly_next)})"
    recent = [v.units_for(add_months(v.bm, -k)) for k in range(0, 3)]
    recent = [x for x in recent if x is not None]
    if recent:
        return mean(recent), "I averaged the last three months because the history doesn't show the same month last year"
    if hist:
        return mean(u for _, u in hist), "I used the 12-month average"
    return None, "the bill has no readable usage history"


def q_forecast(v: BillView) -> str:
    est, how = forecast_next(v)
    if est is None:
        return f"I can't estimate next month's units because {how}."
    nxt = add_months(v.bm, 1)
    ans = f"Estimate: about {num(round(est))} units for {mname(nxt)}. How: {how}."
    hist = v.prev12()
    if hist:
        ans += f" For reference, your 12-month average is {num(mean(u for _, u in hist), 1)} units/month."
    ans += " Actual use will depend on weather and appliance use."
    return ans


def effective_rate(v: BillView) -> tuple[float | None, str]:
    """PKR per unit from bills that show both amount and units (excludes months with <= 0 units)."""
    pairs = []
    if v.r.get("current_bill") is not None and v.units and v.units > 0:
        pairs.append((v.bm, v.r["current_bill"], v.units))
    for m, h in v.billing.items():
        u = v.usage.get(m)
        if m != v.bm and h.get("billed_amount") is not None and u and u > 0:
            pairs.append((m, h["billed_amount"], u))
    if not pairs:
        return None, ""
    amt, uts = sum(p[1] for p in pairs), sum(p[2] for p in pairs)
    return amt / uts, f"PKR {amt:,.0f} billed for {uts:,.0f} units across {len(pairs)} bill(s) = PKR {amt / uts:,.2f} per unit"


def q_set_aside(v: BillView) -> str:
    if not v.bm:
        return "The bill month isn't readable, so I can't build a 12-month view."
    months = [add_months(v.bm, -k) for k in range(12, 0, -1)]
    billed = [(m, v.billing[m]["billed_amount"]) for m in months if m in v.billing and v.billing[m].get("billed_amount") is not None]
    if len(billed) >= 10:
        total = sum(b for _, b in billed)
        avg = total / len(billed)
        if avg <= 0:
            return (f"You don't need to set anything aside based on this history: the {len(billed)} monthly bills from "
                    f"{mname(billed[0][0])} to {mname(billed[-1][0])} total {pkr(round(total))}, which is a credit balance "
                    f"rather than an amount to pay.")
        ans = (f"Estimate: set aside about {pkr(round(avg))} a month. The bill history shows {len(billed)} monthly bills from "
               f"{mname(billed[0][0])} to {mname(billed[-1][0])} totalling {pkr(round(total))}; divided by "
               f"{len(billed)} that is {pkr(avg, 2)} per month (based on amounts billed, as printed).")
        unpaid = [m for m, b in billed if b > 0 and not v.billing[m].get("payment_amount")]
        paid_total = sum(v.billing[m].get("payment_amount") or 0 for m, _ in billed)
        if unpaid and 0 < paid_total < total:
            ans += (f" Note: no payment is shown for {len(unpaid)} of these bills, and later bills may include those unpaid amounts, "
                    f"so this could be on the high side. The payments shown total {pkr(round(paid_total))}, or about "
                    f"{pkr(round(paid_total / len(billed)))} a month.")
        cb = v.r.get("current_bill")
        if cb is not None:
            ans += f" For comparison, this month's current bill is {pkr(cb)}."
        return ans
    rate, how = effective_rate(v)
    last12 = [(m, v.units_for(m)) for m in [add_months(v.bm, -k) for k in range(11, -1, -1)]]
    last12 = [(m, u) for m, u in last12 if u is not None]
    if rate is None or not last12:
        return "The bill doesn't show enough billed amounts or usage history to work out a yearly cost."
    total_units = sum(u for _, u in last12)
    yearly = total_units * rate
    return (f"Estimate: set aside about {pkr(round(yearly / 12))} a month. The bill doesn't print 12 months of bill amounts "
            f"(only {len(v.billing)} shown), so I estimated: your last {len(last12)} months of usage total "
            f"{num(total_units)} units; at your average cost of PKR {rate:,.2f} per unit ({how}) that is about "
            f"{pkr(round(yearly))} a year, or {pkr(round(yearly / 12))} per month. Actual rates vary "
            f"with usage." + (" Net-metering credits are not included, so your actual "
            f"payments may be lower." if v.net_metered else ""))


def q_same_as_last_month(v: BillView) -> str:
    cb, units = v.r.get("current_bill"), v.units
    if cb is None or not units or not v.bm:
        return "The bill doesn't show this month's charges and units clearly enough to estimate that."
    prev_m = add_months(v.bm, -1)
    prev_u = v.usage.get(prev_m)
    fixed = v.fixed_charges()
    variable_rate = (cb - fixed) / units if units else None
    fpa = v.fpa_amount()
    fpa_note = ""
    tc, tt = v.r.get("total_charges"), v.r.get("total_taxes")
    outside = v.r.get("layout") == "digital_breakdown" or (
        None not in (tc, tt) and _close(cb + (fpa or 0), tc + tt, 1.0, 0.0))
    if fpa and outside:
        fpa_note = f" plus any fuel price adjustment (this bill's was {pkr(fpa)})"
    caveat = (" This is an estimate: it assumes this bill's charges per unit stay the same; tariff slabs, fuel "
              "adjustments and taxes can change, and it excludes arrears and late fees.")
    if v.net_metered:
        caveat += " Because this is a net-metered connection, solar export credits can change the result a lot."
    parts = []
    if prev_u is not None and prev_u > 0:
        est = fixed + variable_rate * prev_u
        basis = (f"fixed charges of {pkr(fixed)} plus {pkr(variable_rate, 2)} per unit" if fixed
                 else f"an average of {pkr(cb / units, 2)} per unit, from the current bill of {pkr(cb)} divided by {units_str(units)}")
        parts.append(f"Last month ({mname(prev_m)}) you used {units_str(prev_u)}. At this bill's rates ({basis}), the same "
                     f"usage would cost roughly {pkr(round(est))}{fpa_note}.")
        hb = v.billing.get(prev_m, {}).get("billed_amount")
        if hb is not None:
            parts.append(f"For reference, the bill actually issued for {mname(prev_m)} was {pkr(hb)}.")
    parts.append(f"If by 'last month' you mean this bill's month ({units_str(units)}), using the same units again would "
                 f"cost about the same as this month's current bill, {pkr(cb)}{fpa_note}.")
    return " ".join(parts) + caveat


def q_taxes(v: BillView) -> str:
    r = v.r
    tt, cb = r.get("total_taxes"), r.get("current_bill")
    taxes = r.get("taxes") or []
    if tt is None and taxes:
        tt = sum(t["amount"] for t in taxes)
    if tt is None:
        return "The bill does not show a tax amount."
    ans = f"Taxes and duties total {pkr(tt)}"
    if cb:
        ans += f" out of your current bill of {pkr(cb)}, or about {pct(tt, cb)}"
    ans += "."
    if taxes:
        ans += " The tax lines are " + ", ".join(f"{t['label'] or t['type']} ({pkr(t['amount'])})" for t in taxes) + "."
    else:
        ans += " The bill prints only a combined tax figure, not individual tax lines."
    return ans


def _charges_before_tax(v: BillView) -> tuple[float | None, str]:
    """Pre-tax amount for this month and how it was found."""
    tc, tt, cb = v.r.get("total_charges"), v.r.get("total_taxes"), v.r.get("current_bill")
    if None not in (cb, tt) and (tc is None or _close(cb - tt, tc, 0.011, 0.0)):
        return round(cb - tt, 2), f"That is the current bill minus {pkr(tt)} in taxes and duties."
    if tc is not None:
        taxes = f" Taxes of {pkr(tt)} are added to it." if tt is not None else ""
        return tc, f"That is the charges subtotal printed on the bill.{taxes}"
    return None, ""


def q_before_taxes(v: BillView) -> str:
    amount, how = _charges_before_tax(v)
    if amount is None:
        return "The bill doesn't show the charges and taxes clearly enough to separate them."
    cb = v.r.get("current_bill")
    share = f", about {pct(amount, cb)} of your current bill of {pkr(cb)}" if cb and 0 < amount <= cb else ""
    ans = f"Your charges before taxes are {pkr(amount)}{share}. {how}"
    fpa = v.fpa_amount()
    if v.r.get("layout") == "digital_breakdown" and fpa:
        ans += f" The fuel price adjustment of {pkr(fpa)} is printed separately and is not included."
    return ans


def q_cost_per_unit(v: BillView) -> str:
    cb = v.r.get("current_bill")
    if cb is None or not v.units or v.units <= 0:
        return "The bill doesn't show a current bill amount and a positive number of units, so I can't work out a cost per unit."
    ans = (f"About {pkr(cb / v.units, 2)} per unit, including taxes. This is an estimate: the current bill of {pkr(cb)} "
           f"divided by {units_str(v.units)}.")
    before, _ = _charges_before_tax(v)
    if before is not None and before <= cb:
        ans += f" Without taxes, it is about {pkr(before / v.units, 2)}."
    if v.net_metered:
        ans += " Net-metering credits are not included."
    return ans


_MONTH = re.compile(r"\b(" + "|".join(f"{m}|{m[:3]}" for m in MONTH_NAMES) + r")\b[\s,'-]*(20\d\d)?", re.I)


def _named_month(v: BillView, question: str) -> str | None:
    """The one month named in the question. Without a year, take the latest such month up to the bill month."""
    found = _MONTH.findall(question)
    if len(found) != 1 or not v.bm:
        return None
    name, year = found[0]
    month = next(i for i, m in enumerate(MONTH_NAMES, 1) if m[:3].lower() == name[:3].lower())
    if year:
        return f"{year}-{month:02d}"
    bill_year = int(v.bm[:4])
    ym = f"{bill_year}-{month:02d}"
    return ym if ym < v.bm else f"{bill_year - 1}-{month:02d}"


def q_compare_month(v: BillView, question: str) -> str:
    ym = _named_month(v, question)
    if ym is None or v.units is None:
        return "The bill month or this month's units aren't readable, so I can't make that comparison."
    then = v.units_for(ym)
    if then is None:
        return (f"The bill doesn't show units for {mname(ym)}, so I can't compare. This month ({mname(v.bm)}) shows "
                f"{units_str(v.units)}.")
    diff = v.units - then
    if diff == 0:
        return f"Your usage is the same: {units_str(v.units)} in both {mname(v.bm)} and {mname(ym)}."
    change = f", or about {pct(abs(diff), then)}" if then > 0 else ""
    return (f"You used {'more' if diff > 0 else 'less'}. This month ({mname(v.bm)}) shows {units_str(v.units)} and "
            f"{mname(ym)} shows {num(then)}, so usage is {'up' if diff > 0 else 'down'} by {num(abs(diff))} units{change}.")


def q_why_high(v: BillView) -> str:
    """Set out what the bill shows about the size of this bill, without claiming a cause it can't show."""
    r, cb = v.r, v.r.get("current_bill")
    if cb is None:
        return "The current bill amount isn't readable, so I can't explain what makes it up."
    ans = f"Your current bill is {pkr(cb)}" + (f" for {units_str(v.units)}" if v.units is not None else "") + "."
    if v.bm and v.units is not None:
        points = []
        hist = v.prev12()
        for ym, label in ((add_months(v.bm, -1), "last month"), (add_months(v.bm, -12), "the same month last year")):
            u = v.usage.get(ym)
            if u is not None:
                d = v.units - u
                points.append(f"{num(abs(d))} units {'more' if d > 0 else 'fewer'} than {label} ({mname(ym)}: {num(u)})"
                              if d else f"the same as {label} ({mname(ym)}: {num(u)})")
        if hist:
            avg = mean(u for _, u in hist)
            points.append(f"{'above' if v.units > avg else 'at or below'} your average of {num(avg, 1)} units a month")
        if points:
            ans += " Your usage is " + "; ".join(points) + "."
    big = sorted((c for c in r.get("charges") or [] if c["amount"] > 0), key=lambda c: -c["amount"])[:3]
    if big:
        ans += " The largest charges are " + ", ".join(f"{c['label'] or c['type']} ({pkr(c['amount'])})" for c in big) + "."
    credits = [c for c in r.get("charges") or [] if c["amount"] < 0]
    if credits:
        ans += " These lines reduce it: " + ", ".join(f"{c['label'] or c['type']} ({pkr(c['amount'])})" for c in credits) + "."
    if r.get("total_taxes") is not None:
        ans += f" Taxes add {pkr(r['total_taxes'])}."
    arr, pw = r.get("arrears"), r.get("payable_within_due_date")
    if arr and arr > 0 and pw is not None:
        ans += f" The amount payable, {pkr(pw)}, also includes {pkr(arr)} in arrears from earlier bills."
    return ans + " The bill doesn't show which appliances used the electricity."


# ----------------------------------------------------------------------------- routing
INTENTS: list[tuple[str, re.Pattern, Callable[[BillView], str]]] = [
    ("net_metering", re.compile(r"net[- ]?meter|solar", re.I), q_net_metering),
    ("fpa", re.compile(r"fuel|\bFPA\b|\bFCA\b", re.I), q_fpa),
    ("late_payment", re.compile(r"\bpay(ing|ment)?\b.*\blate\b|\blate (pay|fee|surcharge)|pay on time|(pay|miss).*after the due date|miss the due date", re.I), q_late_payment),
    ("same_month_last_year", re.compile(r"same month last year", re.I), q_same_month_last_year),
    ("summer_winter", re.compile(r"summer.*winter|winter.*summer", re.I), q_summer_winter),
    ("payments", re.compile(r"paying every|paid every|payments? (for|history)|have i been paying", re.I), q_payments),
    ("same_as_last_month", re.compile(r"same units as last month|same (usage|consumption) as last month", re.I), q_same_as_last_month),
    ("set_aside", re.compile(r"set aside|spread .*evenly", re.I), q_set_aside),
    ("forecast", re.compile(r"units.*next month|next month.*units|(forecast|predict).*(units|usage|consumption)", re.I), q_forecast),
    ("trend3", re.compile(r"last (3|three) months|gone up or down", re.I), q_trend3),
    ("before_taxes", re.compile(r"(before|without|excluding|exclusive of|minus) (any |the )?tax", re.I), q_before_taxes),
    ("cost_per_unit", re.compile(r"(each|per|one|a single) unit.*\bcost|\bcost.*(each|per|one|a single) unit|per[- ]unit (cost|price|rate)", re.I), q_cost_per_unit),
    ("why_high", re.compile(r"\bwhy\b.*\b(so|this|too) (high|much|big|expensive)|\bwhy\b.*bill.*\b(high|higher|increase|gone up)", re.I), q_why_high),
    ("taxes", re.compile(r"(how much|what|total|share|percent).*\btax(es)?\b", re.I), q_taxes),
    ("highest_month", re.compile(r"highest units|most units|highest consumption|highest usage", re.I), q_highest_month),
    ("average", re.compile(r"average monthly units|average.*units|units.*average", re.I), q_average),
]


_COMPARE = re.compile(r"compar|versus|\bvs\b|\bthan\b|differ", re.I)
_USAGE = re.compile(r"\bus(e|ed|age|ing)\b|units|consum", re.I)
_MONEY = re.compile(r"\bpaid\b|\bpay|\bcost|\bamount|\brs\b|\bpkr\b", re.I)


def is_month_comparison(question: str) -> bool:
    """A usage comparison with exactly one named month, such as 'How does my usage compare with July 2025?'."""
    return bool(len(_MONTH.findall(question)) == 1 and _COMPARE.search(question) and _USAGE.search(question)
                and not _MONEY.search(question))


def match_intent(question: str) -> tuple[str, Callable[[BillView], str]] | None:
    question = question or ""
    if is_month_comparison(question):
        return "compare_month", lambda v: q_compare_month(v, question)
    for name, pattern, fn in INTENTS:
        if pattern.search(question):
            return name, fn
    return None


def compute_facts(record: dict) -> dict:
    """All standard calculations, used as grounding for free-form model answers."""
    v = BillView(record)
    facts: dict = {}
    for name, _, fn in INTENTS:
        try:
            facts[name] = fn(v)
        except Exception as exc:  # a broken calculator must not break the other facts
            facts[name] = f"(could not compute: {exc})"
    hist = v.prev12()
    if hist:
        facts["history_12_months_before_bill"] = {m: u for m, u in hist}
        facts["average_units_12_months"] = round(mean(u for _, u in hist), 2)
    rate, how = effective_rate(v)
    if rate:
        facts["average_cost_per_unit"] = how
    if record.get("current_bill") and record.get("total_taxes") is not None:
        facts["tax_share_of_current_bill"] = pct(record["total_taxes"], record["current_bill"])
    return facts


def answer_standard(record: dict, question: str) -> str | None:
    """Deterministic answer if the question matches a known type, else None."""
    m = match_intent(question)
    if not m:
        return None
    return m[1](BillView(record))


def answer_question(record: dict, question: str, client=None) -> tuple[str, str]:
    """Return (answer, method). method is 'calculator:<intent>' or 'model'."""
    m = match_intent(question)
    if m:
        return m[1](BillView(record)), f"calculator:{m[0]}"
    if client is None:
        return ("I can only answer the standard bill questions without a model connection. "
                "Set an API key in source/.env to ask free-form questions."), "unavailable"
    import json

    from .prompts import QA_SYSTEM, QA_USER

    slim = {k: v for k, v in record.items() if k != "notes"}
    text = client.complete(QA_SYSTEM, QA_USER.format(record=json.dumps(slim, ensure_ascii=False),
                                                     facts=json.dumps(compute_facts(record), ensure_ascii=False),
                                                     question=question))
    return text, "model"
