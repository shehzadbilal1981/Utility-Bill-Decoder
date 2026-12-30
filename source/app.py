"""Bill Helpdesk Assistant: upload bills, review each case, answer the customer, generate the CSVs.

Run:  streamlit run app.py
All extraction, checking and answering lives in `billdecoder`; this file is only the screen.
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
import streamlit as st

from billdecoder.answers import BillView, answer_question, dname, mname
from billdecoder.checks import CANT_CHECK, MATCH, NEEDS_REVIEW, READY, Check, case_status, run_checks
from billdecoder.config import SOURCE_DIR, ConfigError, get_settings
from billdecoder.extract import Extraction, extract_bill
from billdecoder.llm import BillImageError, LLMError, load_image, make_client
from billdecoder.pipeline import IMAGE_EXTS, provider_hint, run_batch
from billdecoder.reply import LANGUAGES, draft_reply

log = logging.getLogger(__name__)
UNREADABLE = "Couldn't read"
STATUS_ICON = {READY: "🟢", NEEDS_REVIEW: "🟠", UNREADABLE: "🔴"}
CHARGE_NAMES = {"energy": "Energy", "fixed": "Fixed", "fpa": "Fuel adjustment", "quarterly_adjustment": "Quarterly adjustment",
                "surcharge": "Surcharge", "meter_rent": "Meter rent", "subsidy": "Subsidy", "other": "Other",
                "gst": "GST", "electricity_duty": "Electricity duty", "income_tax": "Income tax",
                "municipal_tax": "Municipal tax", "other_tax": "Other tax"}
EXAMPLES = ["Why is it so high?", "If I don't pay on time, what late payment surcharges will be added?",
            "What am I paying before taxes?", "Am I consuming more units than in the same month last year?"]


@dataclass
class Case:
    key: str
    name: str
    image: bytes
    extraction: Extraction | None = None
    error: str | None = None
    checks: list[Check] = field(default_factory=list)
    status: str = UNREADABLE
    reasons: list[str] = field(default_factory=list)
    answers: list[dict] = field(default_factory=list)


# ----------------------------------------------------------------------------- helpers
def money(x) -> str:
    if x is None:
        return "Not shown"
    return f"PKR {x:,.2f}".removesuffix(".00")


def show(x) -> str:
    if x is None:
        return "Not shown"
    return f"{x:,}" if isinstance(x, (int, float)) else str(x)


def cases() -> dict[str, Case]:
    return st.session_state.setdefault("cases", {})


@st.cache_resource(show_spinner=False)
def get_client(_settings, model: str, key_hash: str):
    """One client per model and key; the hash makes a changed key take effect without exposing it."""
    return make_client(_settings)


def client_or_none(settings):
    if not settings.has_api_key:
        return None
    return get_client(settings, settings.model_name, hashlib.sha256(settings.api_key.encode()).hexdigest())


def read_case(case: Case, settings) -> None:
    """Extract and check one bill. Problems are stored on the case, so one bad file never blocks the rest."""
    case.error = None
    try:
        case.extraction = extract_bill(case.image, settings, provider_hint=provider_hint(case.name))
    except (ConfigError, LLMError, BillImageError) as exc:
        case.error, case.status = str(exc), UNREADABLE
        return
    except Exception:
        log.exception("Unexpected error while reading %s", case.name)
        case.error, case.status = "Something unexpected went wrong while reading this bill. Try again.", UNREADABLE
        return
    case.checks = run_checks(case.extraction.level1, case.extraction.record)
    case.status, case.reasons = case_status(case.extraction.level1, case.checks)


def add_bills(files: list[tuple[str, bytes]], settings) -> None:
    new = []
    for name, data in files:
        key = hashlib.sha256(data).hexdigest()[:16]
        if key not in cases():
            new.append(Case(key, Path(name).stem, data))
    if not new:
        st.toast("Those bills are already in the case list.")
        return
    bar = st.progress(0.0)
    for i, case in enumerate(new):
        bar.progress(i / len(new), f"Reading {case.name} ({i + 1} of {len(new)})")
        read_case(case, settings)
        cases()[case.key] = case
    bar.empty()
    st.session_state["selected"] = new[0].key


# ----------------------------------------------------------------------------- sidebar: results
def sidebar(settings) -> None:
    with st.sidebar:
        st.header("Generate results")
        st.caption("Reads every bill in a folder and writes level1.csv and level2.csv.")
        bills = st.text_input("Bills folder", str(SOURCE_DIR / "data" / "test" / "bills"))
        templates = st.text_input("CSV templates folder", str(SOURCE_DIR / "data" / "test" / "csv"))
        out = st.text_input("Output folder", str(SOURCE_DIR.parent / "output"))
        if st.button("Generate CSV files", width="stretch"):
            generate(Path(bills), Path(templates), Path(out), settings)
        for path in st.session_state.get("generated", []):
            if Path(path).exists():
                st.download_button(f"Download {Path(path).name}", Path(path).read_bytes(), file_name=Path(path).name,
                                   mime="text/csv", width="stretch")
        st.divider()
        st.caption(f"Model: {settings.model_name} ({settings.model_provider})")


def generate(bills: Path, templates: Path, out: Path, settings) -> None:
    lines: list[str] = []
    box = st.empty()

    def progress(msg: str) -> None:
        lines.append(msg)
        box.code("\n".join(line for line in lines if not line.startswith("Done:")))

    try:
        with st.spinner("Reading the bills"):
            summary = run_batch(bills, out, templates / "level1.csv", templates / "level2.csv",
                                records_dir=SOURCE_DIR / "runs", settings=settings, progress=progress)
    except (ConfigError, LLMError, OSError) as exc:
        st.error(str(exc))
        return
    st.session_state["generated"] = [summary["level1_csv"], summary["level2_csv"]]
    if summary["failed"]:
        st.warning(f"These bills could not be read: {', '.join(summary['failed'])}. Run it again before submitting.")
    else:
        st.success(f"{summary['bills']} bills and {summary['answers']} answers written.")


# ----------------------------------------------------------------------------- upload and case list
def upload_area(settings) -> None:
    with st.expander("Add bills", expanded=not cases()):
        with st.form("upload", clear_on_submit=True, border=False):
            files = st.file_uploader("Bill images (PNG or JPG)", type=["png", "jpg", "jpeg"], accept_multiple_files=True)
            submitted = st.form_submit_button("Read bills", type="primary")
        if submitted:
            if files:
                add_bills([(f.name, f.getvalue()) for f in files], settings)
                st.rerun()
            else:
                st.info("Choose one or more bill images first.")
        folder = SOURCE_DIR / "data" / "train" / "bills"
        if folder.is_dir() and st.button("Use the training bills"):
            add_bills([(p.name, p.read_bytes()) for p in sorted(folder.iterdir()) if p.suffix.lower() in IMAGE_EXTS], settings)
            st.rerun()


def case_list() -> Case | None:
    """Filterable list; returns the selected case."""
    everything = list(cases().values())
    counts = {s: sum(c.status == s for c in everything) for s in STATUS_ICON}
    st.subheader("Cases")
    st.caption(" · ".join(f"{STATUS_ICON[s]} {n} {s.lower()}" for s, n in counts.items() if n))

    f1, f2, f3 = st.columns(3)
    status = f1.selectbox("Status", ["All", *[s for s in STATUS_ICON if counts[s]]])
    providers = sorted({c.extraction.level1["provider"] or "Unknown" for c in everything if c.extraction})
    provider = f2.selectbox("Provider", ["All", *providers])
    order = f3.selectbox("Sort by", ["Order added", "Due date (earliest first)", "Amount payable (highest first)"])

    def l1(c: Case, name: str):
        return c.extraction.level1[name] if c.extraction else None

    rows = [c for c in everything if status in ("All", c.status)
            and (provider == "All" or (c.extraction and (l1(c, "provider") or "Unknown") == provider))]
    if order.startswith("Due"):
        rows.sort(key=lambda c: l1(c, "due_date") or "9999")
    elif order.startswith("Amount"):
        rows.sort(key=lambda c: -(l1(c, "payable_within_due_date") or 0))
    if not rows:
        st.info("No cases match these filters.")
        return None

    table = pd.DataFrame([{"Case": c.name, "Status": f"{STATUS_ICON[c.status]} {c.status}"} if c.extraction is None else {
        "Case": c.name, "Provider": show(l1(c, "provider")),
        "Bill month": mname(l1(c, "bill_month")) if l1(c, "bill_month") else "Not shown",
        "Amount payable": money(l1(c, "payable_within_due_date")),
        "Due date": dname(l1(c, "due_date")) if l1(c, "due_date") else "Not shown",
        "Status": f"{STATUS_ICON[c.status]} {c.status}"} for c in rows],
        columns=["Case", "Provider", "Bill month", "Amount payable", "Due date", "Status"]).fillna("")
    # The key changes with the visible rows, so a stale row selection never points at a different case.
    key = "cases-" + hashlib.md5("".join(c.key for c in rows).encode()).hexdigest()[:8]
    picked = st.dataframe(table, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row", key=key)
    if picked.selection.rows:
        st.session_state["selected"] = rows[picked.selection.rows[0]].key
    st.caption("Tick a row to open that case.")
    visible = {c.key: c for c in rows}
    return visible.get(st.session_state.get("selected")) or rows[0]


# ----------------------------------------------------------------------------- one case
def details_tab(case: Case) -> None:
    l1, record = case.extraction.level1, case.extraction.record
    a, b = st.columns(2)
    a.metric("Payable by due date", money(l1["payable_within_due_date"]))
    b.metric("Payable after due date", money(l1["payable_after_due_date"]))

    def table(rows: list[tuple[str, str]]) -> None:
        st.dataframe(pd.DataFrame(rows, columns=["Detail", "Value"]), hide_index=True, width="stretch")

    st.markdown("**Bill and dates**")
    table([("Provider", show(l1["provider"])), ("Tariff", show(l1["tariff"])),
           ("Sanctioned load", f"{show(l1['sanctioned_load_kw'])} kW" if l1["sanctioned_load_kw"] is not None else "Not shown"),
           ("Bill month", mname(l1["bill_month"]) if l1["bill_month"] else "Not shown"),
           *[(label, dname(l1[k]) if l1[k] else "Not shown") for label, k in
             (("Reading date", "reading_date"), ("Issue date", "issue_date"), ("Due date", "due_date"))]])
    st.markdown("**Readings**")
    table([("Previous reading", show(l1["previous_reading"])), ("Current reading", show(l1["current_reading"])),
           ("Units consumed", show(l1["units_consumed"]))])
    registers = record.get("meter_registers") or []
    if len(registers) > 1:
        st.caption("This bill has several meter rows:")
        st.dataframe(pd.DataFrame([{"Row": r["name"], "Previous": show(r["previous_reading"]),
                                    "Current": show(r["current_reading"]), "Units": show(r["units"])} for r in registers]),
                     hide_index=True, width="stretch")
    for title, items, total, empty in (
            ("Charges", record["charges"], l1["total_charges"], "No separate charge lines were found."),
            ("Taxes", record["taxes"], l1["total_taxes"], "The bill shows no separate tax lines.")):
        st.markdown(f"**{title}**")
        if items:
            st.dataframe(pd.DataFrame([{"Line": i["label"], "Type": CHARGE_NAMES.get(i["type"], i["type"]),
                                        "Amount": money(i["amount"])} for i in items]), hide_index=True, width="stretch")
        else:
            st.caption(empty)
        st.markdown(f"Printed total: {money(total)}")
    st.markdown("**Amounts**")
    table([("Current bill", money(l1["current_bill"])), ("Arrears", money(l1["arrears"])),
           ("Payable by due date", money(l1["payable_within_due_date"])),
           ("Payable after due date", money(l1["payable_after_due_date"]))])
    with st.expander("Level 1 JSON"):
        st.json(l1)


def checks_tab(case: Case) -> None:
    if case.status == READY:
        st.success("Ready. No check found a mismatch.")
    else:
        st.warning("Needs review. " + ". ".join(case.reasons) + ".")
    for c in case.checks:
        icon = {MATCH: "✅", CANT_CHECK: "➖"}.get(c.result, "⚠️")
        with st.container(border=True):
            st.markdown(f"{icon} **{c.name}: {c.result}**")
            if c.compared:
                st.write(c.compared)
            if c.note:
                st.caption(c.note)
    st.caption("Differences of up to 1 are treated as rounding. The checks never change the extracted values.")


def usage_tab(case: Case) -> None:
    v = BillView(case.extraction.record)
    usage = dict(v.usage)
    if v.bm and v.units is not None:
        usage[v.bm] = v.units
    if len(usage) < 2:
        st.info("No readable usage history on this bill.")
        return
    df = pd.DataFrame({"Month": sorted(usage), "Units": [usage[m] for m in sorted(usage)]})
    st.bar_chart(df, x="Month", y="Units")
    history = [u for _, u in v.prev12()]
    average = sum(history) / len(history) if history else 0
    unusual = [m for m in sorted(usage) if average > 0 and (usage[m] > 1.5 * average or usage[m] < 0.5 * average)]
    if average > 0:
        st.write(f"Average before this bill: {average:,.1f} units a month.")
        if unusual:
            st.write("Unusual months (more than 50% above or below average): "
                     + ", ".join(f"{mname(m)} ({usage[m]:,g} units)" for m in unusual) + ".")


def ask_tab(case: Case, settings) -> None:
    st.caption("Examples")
    cols = st.columns(2)
    for i, q in enumerate(EXAMPLES):
        if cols[i % 2].button(q, key=f"ex-{case.key}-{i}", width="stretch"):
            st.session_state[f"q-{case.key}"] = q
    with st.form(f"ask-{case.key}", border=False):
        question = st.text_area("Customer's question", key=f"q-{case.key}", height=80)
        asked = st.form_submit_button("Get answer", type="primary")
    if asked and question.strip():
        try:
            with st.spinner("Working out the answer"):
                answer, method = answer_question(case.extraction.record, question.strip(), client_or_none(settings))
            if method == "unavailable":
                st.error("This question needs the model, and no API key is set. Add one to source/.env and restart the app.")
            else:
                case.answers.insert(0, {"q": question.strip(), "a": answer, "method": method, "draft": None, "note": ""})
        except (ConfigError, LLMError) as exc:
            st.error(f"The question couldn't be answered. {exc}")
    elif asked:
        st.info("Type a question first.")

    for n, item in enumerate(case.answers):
        ident = f"{case.key}-{len(case.answers) - n}"
        with st.container(border=True):
            st.markdown(f"**{item['q']}**")
            st.text(item["a"])
            st.caption("Answered by the model from the bill's data. Check the figures before replying."
                       if item["method"] == "model" else "Calculated in code from the bill's figures.")
            c1, c2 = st.columns([1, 1], vertical_alignment="bottom")
            language = c1.selectbox("Reply language", LANGUAGES, key=f"lang-{ident}")
            if c2.button("Draft reply", key=f"draft-{ident}", width="stretch"):
                with st.spinner("Drafting"):
                    item["draft"], item["note"] = draft_reply(item["q"], item["a"], client_or_none(settings), language)
                st.session_state[f"text-{ident}"] = item["draft"]
            if item["draft"]:
                if case.status != READY:
                    st.warning("This case needs review. Check the bill before sending a reply.")
                st.session_state.setdefault(f"text-{ident}", item["draft"])
                item["draft"] = st.text_area("Reply (edit before sending)", key=f"text-{ident}", height=280)
                st.caption(item["note"])
                with st.expander("Copy the reply"):
                    st.code(item["draft"], language=None, wrap_lines=True)


def case_view(case: Case, settings) -> None:
    st.divider()
    st.subheader(f"{STATUS_ICON[case.status]} {case.name}")
    left, right = st.columns(2, gap="large")
    with left:
        try:
            st.image(load_image(case.image), width="stretch")
        except BillImageError:
            st.info("This file can't be shown as an image.")
    with right:
        if case.extraction is None:
            st.error(f"This bill couldn't be read. {case.error}")
            c1, c2 = st.columns(2)
            if c1.button("Try again", type="primary", width="stretch"):
                with st.spinner("Reading the bill"):
                    read_case(case, settings)
                st.rerun()
            if c2.button("Remove case", width="stretch"):
                cases().pop(case.key)
                st.rerun()
            return
        details, checks, ask, usage = st.tabs(["Details", "Bill check", "Questions and reply", "Usage history"])
        with details:
            details_tab(case)
        with checks:
            checks_tab(case)
        with ask:
            ask_tab(case, settings)
        with usage:
            usage_tab(case)


def main() -> None:
    st.set_page_config(page_title="Bill Helpdesk Assistant", page_icon="⚡", layout="wide")
    settings = get_settings()
    st.title("Bill Helpdesk Assistant")
    try:
        settings.check_provider()
    except ConfigError as exc:
        st.error(f"{exc} Update source/.env and restart the app.")
        return
    sidebar(settings)
    if not settings.has_api_key:
        st.warning("No API key is set, so new bills can't be read. Copy source/.env.example to source/.env, "
                   "add your key and restart the app.")
    upload_area(settings)
    if not cases():
        st.info("Add one or more bills to start.")
        return
    case = case_list()
    if case:
        case_view(case, settings)


main()
