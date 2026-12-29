"""JSON schema for the extraction tool call and the Level 1 output field list.

The model fills a *rich* record (Level 1 fields plus history, FPA details, late-payment
options and net-metering evidence). Level 2 answers are computed from that record in code.
"""
from __future__ import annotations

CHARGE_TYPES = ["energy", "fixed", "fpa", "quarterly_adjustment", "surcharge", "meter_rent", "subsidy", "other"]
TAX_TYPES = ["gst", "electricity_duty", "income_tax", "municipal_tax", "other_tax"]

LEVEL1_FIELDS = [
    "provider",
    "tariff",
    "sanctioned_load_kw",
    "bill_month",
    "reading_date",
    "issue_date",
    "due_date",
    "previous_reading",
    "current_reading",
    "units_consumed",
    "charges",
    "total_charges",
    "taxes",
    "total_taxes",
    "current_bill",
    "arrears",
    "payable_within_due_date",
    "payable_after_due_date",
]

_num = {"type": ["number", "null"]}
_str = {"type": ["string", "null"]}

EXTRACTION_TOOL = {
    "name": "record_bill",
    "description": "Record every value read from the electricity bill image(s).",
    "input_schema": {
        "type": "object",
        "properties": {
            "provider": {"type": ["string", "null"], "enum": ["KE", "LESCO", "IESCO", None]},
            "layout": {
                "type": "string",
                "enum": ["ke", "digital_breakdown", "legacy_itemised", "other"],
                "description": "ke = K-Electric orange bill; digital_breakdown = IESCO/LESCO bill with a "
                "'BILL CHARGES BREAKDOWN' box (Total Electricity Charges / Subsidies / Net / Taxes / Current "
                "Bill); legacy_itemised = LESCO/IESCO bill with separate itemised company and government "
                "charge columns.",
            },
            "tariff": _str,
            "sanctioned_load_kw": _num,
            "bill_month": {"type": ["string", "null"], "description": "YYYY-MM"},
            "reading_date": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
            "issue_date": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
            "due_date": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
            "previous_reading": _num,
            "current_reading": _num,
            "units_consumed": _num,
            "multiplying_factor": {**_num, "description": "Meter multiplying factor (MF) if printed, else null."},
            "meter_registers": {
                "type": "array",
                "description": "Every meter-reading row printed (e.g. Energy, Off Peak, Peak, Import, Export).",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "previous_reading": _num,
                        "current_reading": _num,
                        "units": _num,
                    },
                    "required": ["name"],
                },
            },
            "charges": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "label": {"type": "string", "description": "Line label as printed (English)."},
                        "type": {"type": "string", "enum": CHARGE_TYPES},
                        "amount": {"type": "number"},
                    },
                    "required": ["label", "type", "amount"],
                },
            },
            "total_charges": _num,
            "taxes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "label": {"type": "string"},
                        "type": {"type": "string", "enum": TAX_TYPES},
                        "amount": {"type": "number"},
                    },
                    "required": ["label", "type", "amount"],
                },
            },
            "total_taxes": _num,
            "current_bill": _num,
            "arrears": _num,
            "payable_within_due_date": _num,
            "late_payment_options": {
                "type": "array",
                "description": "Every late-payment stage printed: surcharge amount and the total payable at that "
                "stage, with its date window as printed.",
                "items": {
                    "type": "object",
                    "properties": {
                        "window": {"type": ["string", "null"], "description": "e.g. 'Till 15-OCT-26' or 'after 25-Sep-26'"},
                        "surcharge_amount": _num,
                        "payable_amount": _num,
                        "surcharge_rate": {"type": ["string", "null"], "description": "e.g. '5%' if printed"},
                    },
                },
            },
            "payable_after_due_date": _num,
            "fpa": {
                "type": "object",
                "description": "Fuel price / fuel charge adjustment details.",
                "properties": {
                    "amount": {**_num, "description": "Total FPA/FCA amount charged on this bill."},
                    "reference_month": {"type": ["string", "null"], "description": "YYYY-MM of the consumption month the FPA relates to."},
                    "units": {**_num, "description": "Units the FPA is applied to, if printed."},
                    "rate_per_unit": _num,
                    "evidence": {"type": ["string", "null"], "description": "English translation/quote of where this was read."},
                },
            },
            "net_metering": {
                "type": "object",
                "properties": {
                    "is_net_metered": {"type": "boolean"},
                    "evidence": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["is_net_metered", "evidence"],
            },
            "usage_history": {
                "type": "array",
                "description": "Monthly units from the history table or bar chart, one entry per month printed.",
                "items": {
                    "type": "object",
                    "properties": {"month": {"type": "string", "description": "YYYY-MM"}, "units": _num},
                    "required": ["month", "units"],
                },
            },
            "billing_history": {
                "type": "array",
                "description": "Monthly billed amount and payment, one entry per month printed.",
                "items": {
                    "type": "object",
                    "properties": {
                        "month": {"type": "string", "description": "YYYY-MM"},
                        "billed_amount": _num,
                        "payment_amount": _num,
                        "pay_date": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
                        "status": _str,
                    },
                    "required": ["month"],
                },
            },
            "notes": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Anything uncertain, hidden by grey boxes, handwritten or unreadable.",
            },
        },
        "required": [
            "provider", "layout", "tariff", "sanctioned_load_kw", "bill_month", "reading_date", "issue_date",
            "due_date", "previous_reading", "current_reading", "units_consumed", "multiplying_factor",
            "meter_registers", "charges",
            "total_charges", "taxes", "total_taxes", "current_bill", "arrears", "payable_within_due_date",
            "late_payment_options", "payable_after_due_date", "fpa", "net_metering", "usage_history",
            "billing_history", "notes",
        ],
    },
}
