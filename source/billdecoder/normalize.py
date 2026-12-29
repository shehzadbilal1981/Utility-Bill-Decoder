"""Deterministic clean-up of the model's raw record: numbers, signs, dates, line items."""
from __future__ import annotations

import re
from datetime import date

from .schema import CHARGE_TYPES, LEVEL1_FIELDS, TAX_TYPES

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}

PROVIDER_ALIASES = {"KE": "KE", "KESC": "KE", "K-ELECTRIC": "KE", "KELECTRIC": "KE",
                    "LESCO": "LESCO", "IESCO": "IESCO"}

# Labels that are subtotals / totals and must never appear as individual charge lines.
_SUBTOTAL_LABELS = re.compile(
    r"^(net electricity charges|current bill|grand total|total$|electricity charges$|taxes( and duties)?$|"
    r"arrears?|payable|amount payable)", re.I)


def to_number(value):
    """Coerce printed amounts to float/int. '38209CR' -> -38209, '1,280.14' -> 1280.14, '' -> None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
    else:
        s = str(value).strip().upper().replace(",", "").replace("RS.", "").replace("RS", "").replace("PKR", "")
        s = s.replace(" ", "")
        if s in {"", "-", "NULL", "NONE", "N/A"}:
            return None
        neg = False
        if s.endswith("CR"):
            neg, s = True, s[:-2]
        if s.startswith("(") and s.endswith(")"):
            neg, s = True, s[1:-1]
        try:
            num = float(s)
        except ValueError:
            return None
        if neg:
            num = -abs(num)
    return int(num) if num.is_integer() else round(num, 4)


def _year(y: str) -> int:
    y_int = int(y)
    return 2000 + y_int if y_int < 100 else y_int


def to_month(value) -> str | None:
    """'SEP 26', 'Sep-26', 'MAR 2026', '2026-03', '03/26', 'Sep25' -> 'YYYY-MM'."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    m = re.fullmatch(r"(\d{4})-(\d{1,2})(?:-\d{1,2})?", s)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}"
    m = re.fullmatch(r"(\d{1,2})\s*[/\-]\s*(\d{2,4})", s)
    if m:
        return f"{_year(m.group(2)):04d}-{int(m.group(1)):02d}"
    m = re.fullmatch(r"([A-Za-z]{3})[A-Za-z]*[\s\-/.]*'?(\d{2,4})", s)
    if m and m.group(1).lower() in MONTHS:
        return f"{_year(m.group(2)):04d}-{MONTHS[m.group(1).lower()]:02d}"
    return None


def to_date(value) -> str | None:
    """'22nd Sep 2026', '04-Sep-26', '15 SEP 26', '2026-09-22', '27/08/26' -> 'YYYY-MM-DD'."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?[\s\-/.]*([A-Za-z]{3})[A-Za-z]*[\s\-/.,]*(\d{2,4})", s)
        if m and m.group(2).lower() in MONTHS:
            d, mo, y = int(m.group(1)), MONTHS[m.group(2).lower()], _year(m.group(3))
        else:
            m = re.fullmatch(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})", s)
            if not m:
                return None
            d, mo, y = int(m.group(1)), int(m.group(2)), _year(m.group(3))
    try:
        return date(y, mo, d).isoformat()
    except ValueError:
        return None


def _clean_items(items, allowed_types, default_type, is_charge):
    out = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        amount = to_number(item.get("amount"))
        if amount is None or amount == 0:
            continue  # rule: skip blank lines and lines printed as 0
        label = str(item.get("label") or "").strip()
        if is_charge and label and _SUBTOTAL_LABELS.match(label):
            continue
        typ = str(item.get("type") or "").strip().lower()
        if typ not in allowed_types:
            typ = default_type
        if is_charge and typ == "subsidy":
            amount = -abs(amount)
        out.append({"label": label, "type": typ, "amount": amount})
    return out


def normalize_record(raw: dict) -> dict:
    """Return a cleaned copy of the model's rich record."""
    r = dict(raw or {})
    prov = str(r.get("provider") or "").strip().upper()
    r["provider"] = PROVIDER_ALIASES.get(prov)
    r["tariff"] = (str(r["tariff"]).strip() or None) if r.get("tariff") is not None else None
    r["bill_month"] = to_month(r.get("bill_month"))
    for k in ("reading_date", "issue_date", "due_date"):
        r[k] = to_date(r.get(k))
    for k in ("sanctioned_load_kw", "previous_reading", "current_reading", "units_consumed", "multiplying_factor", "total_charges",
              "total_taxes", "current_bill", "arrears", "payable_within_due_date", "payable_after_due_date"):
        r[k] = to_number(r.get(k))

    r["charges"] = _clean_items(r.get("charges"), CHARGE_TYPES, "other", True)
    r["taxes"] = _clean_items(r.get("taxes"), TAX_TYPES, "other_tax", False)

    regs = []
    for reg in r.get("meter_registers") or []:
        if isinstance(reg, dict):
            regs.append({"name": str(reg.get("name") or "").strip(),
                         "previous_reading": to_number(reg.get("previous_reading")),
                         "current_reading": to_number(reg.get("current_reading")),
                         "units": to_number(reg.get("units"))})
    r["meter_registers"] = regs

    opts = []
    for o in r.get("late_payment_options") or []:
        if isinstance(o, dict):
            opts.append({"window": (str(o.get("window")).strip() if o.get("window") else None),
                         "surcharge_amount": to_number(o.get("surcharge_amount")),
                         "payable_amount": to_number(o.get("payable_amount")),
                         "surcharge_rate": o.get("surcharge_rate")})
    r["late_payment_options"] = opts
    # payable_after_due_date: highest printed late amount
    late_amounts = [o["payable_amount"] for o in opts if o["payable_amount"] is not None]
    if late_amounts:
        highest = max(late_amounts)
        if r["payable_after_due_date"] is None or highest > r["payable_after_due_date"]:
            r["payable_after_due_date"] = highest

    fpa = dict(r.get("fpa") or {})
    r["fpa"] = {"amount": to_number(fpa.get("amount")), "reference_month": to_month(fpa.get("reference_month")),
                "units": to_number(fpa.get("units")), "rate_per_unit": to_number(fpa.get("rate_per_unit")),
                "evidence": fpa.get("evidence")}

    nm = dict(r.get("net_metering") or {})
    r["net_metering"] = {"is_net_metered": bool(nm.get("is_net_metered")),
                         "evidence": [str(e) for e in (nm.get("evidence") or [])]}

    usage: dict[str, float | None] = {}
    for h in r.get("usage_history") or []:
        if isinstance(h, dict) and to_month(h.get("month")):
            usage[to_month(h.get("month"))] = to_number(h.get("units"))
    r["usage_history"] = [{"month": m, "units": usage[m]} for m in sorted(usage)]

    billing: dict[str, dict] = {}
    for h in r.get("billing_history") or []:
        if isinstance(h, dict) and to_month(h.get("month")):
            billing[to_month(h.get("month"))] = {
                "month": to_month(h.get("month")),
                "billed_amount": to_number(h.get("billed_amount")),
                "payment_amount": to_number(h.get("payment_amount")),
                "pay_date": to_date(h.get("pay_date")),
                "status": (str(h.get("status")).strip() or None) if h.get("status") else None,
            }
    r["billing_history"] = [billing[m] for m in sorted(billing)]
    r["notes"] = [str(n) for n in (r.get("notes") or [])]
    return r


def to_level1(record: dict) -> dict:
    """Project the rich record to the exact Level 1 JSON (all fields, fixed order, no labels)."""
    out = {}
    for f in LEVEL1_FIELDS:
        if f == "charges":
            out[f] = [{"type": c["type"], "amount": c["amount"]} for c in record.get("charges") or []]
        elif f == "taxes":
            out[f] = [{"type": t["type"], "amount": t["amount"]} for t in record.get("taxes") or []]
        else:
            out[f] = record.get(f)
    return out
