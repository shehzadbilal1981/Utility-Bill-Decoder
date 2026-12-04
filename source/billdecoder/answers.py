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
        if not ev:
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
    elif fpa.get("units") is not None:
        ans += f" It is applied to {units_str(fpa['units'])} from that month."
    elif fpa.get("rate_per_unit") is not None:
        ans += f" The rate shown is PKR {fpa['rate_per_unit']:g} per unit."
    lines = [c["amount"] for c in v.r.get("charges") or [] if c["type"] == "fpa"]
    if lines and not _close(sum(lines), total, 1.0, 0.0):
        ans += (f" The FPA charge line itself is {pkr(sum(lines))}; the difference to the total is tax charged on the FPA "
                f"(for example GST/ED on FPA).")
    return ans


def q_late_payment(v: BillView) -> str:
    r = v.r
    pw, due = r.get("payable_within_due_date"), r.get("due_date")
    opts = [o for o in r.get("late_payment_options") or [] if o.get("payable_amount") is not None or o.get("surcharge_amount") is not None]
    if pw is not None and pw <= 0:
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
        label = o.get("window") or "after the due date"
        rate = f" ({o['surcharge_rate']})" if o.get("surcharge_rate") else ""
        parts.append(f"{label}: a late payment surcharge of {pkr(sur)}{rate}, making the total {pkr(pay)}")
    if parts:
        ans += " If you pay late: " + "; ".join(parts) + "."
    else:
        pa = r.get("payable_after_due_date")
        ans += f" After the due date the amount payable becomes {pkr(pa)}, i.e. {pkr(pa - pw)} more."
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
                f"({pct(abs(diff), avg)}) {rel} that average." if diff else " This month is exactly at the average.")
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
    ans += f", or {sa / wa:.1f} times as much." if wa > 0 and diff > 0 else "."
    if len(s) < 3 or len(w) < 3:
        ans += " Note: not all six months are readable on the bill, so averages use the months available."
    return ans


def q_payments(v: BillView) -> str:
    bh = [h for h in v.r.get("billing_history") or [] if h.get("billed_amount") is not None]
    if v.bm:
        bh = [h for h in bh if h["month"] < v.bm]
    if not bh:
        return "The bill does not show a payment history, so I can't check whether every bill was paid."
    unpaid, partial, paid, nothing_due = [], [], [], []
    for h in bh:
        b, p = h["billed_amount"], h.get("payment_amount")
        if b <= 0:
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
    if not unpaid and not partial:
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
    elif arr is not None and n < 12:
        ans += f" The previous balance carried into this bill is {pkr(arr)}, so nothing was outstanding when this bill was issued."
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
        return ly_next, (f"I used last year's figure for {mname(add_months(nxt, -12))} ({units_str(ly_next)}) without "
                         f"adjustment, because this year's change vs last year ({ratio:.2f}x) is too large to apply reliably")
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
        ans = (f"Set aside about {pkr(round(avg))} a month. The bill history shows {len(billed)} monthly bills from "
               f"{mname(billed[0][0])} to {mname(billed[-1][0])} totalling {pkr(round(total))}; divided by "
               f"{len(billed)} that is {pkr(avg, 2)} per month (based on amounts billed, as printed).")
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
            f"{pkr(round(yearly))} a year, or {pkr(round(yearly / 12))} per month. Summer months cost more, so the "
            f"monthly set-aside smooths that out." + (" Net-metering credits are not included, so your actual "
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
    if v.r.get("layout") == "digital_breakdown" and fpa:
        fpa_note = f" plus any fuel price adjustment (this bill's was {pkr(fpa)})"
    caveat = (" This is an estimate: it assumes this bill's charges per unit stay the same; tariff slabs, fuel "
              "adjustments and taxes can change, and it excludes arrears and late fees.")
    if v.net_metered:
        caveat += " Because this is a net-metered connection, solar export credits can change the result a lot."
    parts = []
    if prev_u is not None and prev_u > 0:
        est = fixed + variable_rate * prev_u
        basis = (f"fixed charges of {pkr(fixed)} plus {pkr(variable_rate, 2)} per unit" if fixed
                 else f"this bill's average of {pkr(cb / units, 2)} per unit (current bill {pkr(cb)} / {units_str(units)})")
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


# ----------------------------------------------------------------------------- routing
INTENTS: list[tuple[str, re.Pattern, Callable[[BillView], str]]] = [
    ("net_metering", re.compile(r"net[- ]?meter|solar", re.I), q_net_metering),
    ("fpa", re.compile(r"fuel|\bFPA\b|\bFCA\b", re.I), q_fpa),
    ("late_payment", re.compile(r"\blate\b|pay on time|after the due date|surcharge", re.I), q_late_payment),
    ("same_month_last_year", re.compile(r"same month last year", re.I), q_same_month_last_year),
    ("summer_winter", re.compile(r"summer.*winter|winter.*summer", re.I), q_summer_winter),
    ("payments", re.compile(r"paying every|paid every|payments? (for|history)|have i been paying", re.I), q_payments),
    ("same_as_last_month", re.compile(r"same units as last month|same (usage|consumption) as last month", re.I), q_same_as_last_month),
    ("set_aside", re.compile(r"set aside|spread .*evenly|budget", re.I), q_set_aside),
    ("forecast", re.compile(r"expect .*next month|next month|forecast|predict", re.I), q_forecast),
    ("trend3", re.compile(r"last (3|three) months|gone up or down", re.I), q_trend3),
    ("taxes", re.compile(r"\btax(es)?\b", re.I), q_taxes),
    ("highest_month", re.compile(r"highest units|most units|highest consumption|highest usage", re.I), q_highest_month),
    ("average", re.compile(r"average monthly units|average.*units|units.*average", re.I), q_average),
]


def match_intent(question: str) -> tuple[str, Callable[[BillView], str]] | None:
    for name, pattern, fn in INTENTS:
        if pattern.search(question or ""):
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
                "Set ANTHROPIC_API_KEY to ask free-form questions."), "unavailable"
    import json

    from .prompts import QA_SYSTEM, QA_USER

    slim = {k: v for k, v in record.items() if k != "notes"}
    text = client.complete(QA_SYSTEM, QA_USER.format(record=json.dumps(slim, ensure_ascii=False),
                                                     facts=json.dumps(compute_facts(record), ensure_ascii=False),
                                                     question=question))
    return text, "model"
