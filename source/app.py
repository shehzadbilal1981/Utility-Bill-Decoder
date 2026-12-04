"""Streamlit app: upload a bill, see the extracted details, ask questions, generate the CSVs.

Run:  streamlit run app.py
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd
import streamlit as st

from billdecoder.answers import answer_question, dname, mname
from billdecoder.config import SOURCE_DIR, ConfigError, get_settings
from billdecoder.extract import extract_bill
from billdecoder.llm import AnthropicClient, BillImageError, LLMError, load_image
from billdecoder.pipeline import IMAGE_EXTS, provider_hint, run_batch

st.set_page_config(page_title="Utility Bill Decoder", page_icon="⚡", layout="wide")

EXPLAIN = {
    "energy": "Cost of the units (kWh) you used, at your tariff's per-unit rates.",
    "fixed": "A fixed monthly charge based on your sanctioned load, payable whatever you use.",
    "fpa": "Fuel price adjustment: a later correction for the actual cost of fuel used to generate electricity in an earlier month.",
    "quarterly_adjustment": "Quarterly tariff adjustment set by the regulator, charged per unit (can be a credit).",
    "surcharge": "An additional per-unit surcharge added by the government (e.g. to pay down power-sector debt).",
    "meter_rent": "Rent for the meter or service connection.",
    "subsidy": "Government subsidy that reduces your bill.",
    "other": "Other charge or adjustment printed on the bill.",
    "gst": "General sales tax on electricity.",
    "electricity_duty": "Provincial electricity duty.",
    "income_tax": "Advance income tax collected with the bill.",
    "municipal_tax": "Municipal / local government charge collected with the bill.",
    "other_tax": "Other government tax (extra tax, further tax, TV fee, ...).",
}
SAMPLE_QUESTIONS = [
    "Is this a net-metered (solar) connection or a standard connection?",
    "How much fuel adjustment am I being charged, and for which month?",
    "What are my average monthly units consumed, and how does this month compare?",
    "If I don't pay on time, what late payment surcharges will be added?",
    "How much of my bill is taxes?",
]


def money(x) -> str:
    if x is None:
        return "—"
    return f"Rs {x:,.2f}".replace(".00", "")


def show(x) -> str:
    return "—" if x is None else (f"{x:,}" if isinstance(x, (int, float)) else str(x))


@st.cache_resource(show_spinner=False)
def get_client():
    return AnthropicClient(get_settings())


def sample_bills() -> dict[str, Path]:
    out = {}
    for split in ("test", "train"):
        folder = SOURCE_DIR / "data" / split / "bills"
        if folder.is_dir():
            for p in sorted(folder.iterdir()):
                if p.suffix.lower() in IMAGE_EXTS:
                    out[f"{p.stem} ({split})"] = p
    return out


# ----------------------------------------------------------------------------- sidebar
settings = get_settings()
with st.sidebar:
    st.title("⚡ Utility Bill Decoder")
    st.caption("KE · LESCO · IESCO electricity bills")
    key_ok = bool(settings.api_key and not settings.api_key.startswith("your-"))
    st.markdown(f"**Model:** `{settings.model_provider} / {settings.model_name}`")
    if key_ok:
        st.success("API key loaded", icon="🔑")
    else:
        st.warning("No API key set. Copy `.env.example` to `.env` and add your key. "
                   "Previously extracted (cached) bills still work.", icon="🔑")

    st.divider()
    st.subheader("Generate results (batch)")
    bills_dir = st.text_input("Bills folder", str(SOURCE_DIR / "data" / "test" / "bills"))
    out_dir = st.text_input("Output folder", str(SOURCE_DIR.parent / "output"))
    tpl_dir = st.text_input("CSV templates folder", str(SOURCE_DIR / "data" / "test" / "csv"))
    if st.button("Generate level1.csv + level2.csv", type="primary", width="stretch"):
        log = st.empty()
        lines: list[str] = []

        def progress(msg: str):
            lines.append(msg)
            log.code("\n".join(lines[-14:]))

        try:
            with st.spinner("Processing bills…"):
                summary = run_batch(Path(bills_dir), Path(out_dir), Path(tpl_dir) / "level1.csv",
                                    Path(tpl_dir) / "level2.csv", records_dir=SOURCE_DIR / "runs",
                                    settings=settings, progress=progress)
            if summary["failed"]:
                st.warning(f"Finished with {len(summary['failed'])} failed bill(s): {', '.join(summary['failed'])}")
            else:
                st.success(f"Wrote {summary['bills']} JSON rows and {summary['answers']} answers.")
            for name in ("level1_csv", "level2_csv"):
                p = Path(summary[name])
                st.download_button(f"Download {p.name}", p.read_bytes(), file_name=p.name, mime="text/csv",
                                   width="stretch")
        except (ConfigError, LLMError, FileNotFoundError) as exc:
            st.error(str(exc))

# ----------------------------------------------------------------------------- bill input
st.header("Decode your electricity bill")
src_col1, src_col2 = st.columns([3, 2])
with src_col1:
    upload = st.file_uploader("Upload a bill image (PNG or JPG)", type=["png", "jpg", "jpeg", "webp"])
with src_col2:
    samples = sample_bills()
    choice = st.selectbox("…or pick a sample bill", ["—"] + list(samples))

image_bytes, bill_name = None, None
if upload is not None:
    image_bytes, bill_name = upload.getvalue(), Path(upload.name).stem
elif choice != "—":
    image_bytes, bill_name = samples[choice].read_bytes(), samples[choice].stem

if image_bytes is None:
    st.info("Upload a bill or choose a sample to begin.")
    st.stop()

bill_key = hashlib.sha256(image_bytes).hexdigest()[:16]
try:
    preview = load_image(image_bytes)
except BillImageError as exc:
    st.error(f"Could not open this file: {exc}")
    st.stop()

img_col, data_col = st.columns([2, 3], gap="large")
with img_col:
    st.image(preview, caption=bill_name, width="stretch")

with data_col:
    state = st.session_state.setdefault("extractions", {})
    if bill_key not in state:
        if st.button("Extract bill details", type="primary"):
            try:
                with st.spinner("Reading the bill… (20-60 s)"):
                    state[bill_key] = extract_bill(image_bytes, settings, provider_hint=provider_hint(bill_name or ""))
            except (ConfigError, LLMError, BillImageError) as exc:
                st.error(str(exc))
            except Exception as exc:  # unexpected: still show something useful
                st.error(f"Unexpected error while extracting: {exc}")
        if bill_key not in state:
            st.stop()

    ext = state[bill_key]
    r, l1 = ext.record, ext.level1
    st.subheader(f"{show(l1['provider'])} bill · {mname(l1['bill_month']) if l1['bill_month'] else '—'}")
    if ext.from_cache:
        st.caption("Loaded from cache.")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Payable by due date", money(l1["payable_within_due_date"]))
    m2.metric("Due date", dname(l1["due_date"]) if l1["due_date"] else "—")
    m3.metric("After due date", money(l1["payable_after_due_date"]))
    m4.metric("Units used", show(l1["units_consumed"]))

    tab_sum, tab_items, tab_hist, tab_json = st.tabs(["Summary", "Charges & taxes", "History", "JSON"])
    with tab_sum:
        rows = [
            ("Tariff", l1["tariff"]), ("Sanctioned load (kW)", l1["sanctioned_load_kw"]),
            ("Bill month", l1["bill_month"]), ("Reading date", l1["reading_date"]), ("Issue date", l1["issue_date"]),
            ("Due date", l1["due_date"]), ("Previous reading", l1["previous_reading"]),
            ("Current reading", l1["current_reading"]), ("Units consumed", l1["units_consumed"]),
            ("Total charges", money(l1["total_charges"])), ("Total taxes", money(l1["total_taxes"])),
            ("Current bill", money(l1["current_bill"])), ("Arrears", money(l1["arrears"])),
            ("Payable within due date", money(l1["payable_within_due_date"])),
            ("Payable after due date", money(l1["payable_after_due_date"])),
        ]
        st.dataframe(pd.DataFrame([(k, show(v)) for k, v in rows], columns=["Field", "Value"]),
                     hide_index=True, width="stretch")
        regs = r.get("meter_registers") or []
        if len(regs) > 1:
            st.caption("Meter registers")
            st.dataframe(pd.DataFrame(regs), hide_index=True, width="stretch")
        if ext.problems:
            with st.expander(f"⚠️ {len(ext.problems)} consistency warning(s)"):
                for p in ext.problems:
                    st.write("- " + p)
    with tab_items:
        for title, items, total in (("Charges", r.get("charges") or [], l1["total_charges"]),
                                    ("Taxes", r.get("taxes") or [], l1["total_taxes"])):
            st.markdown(f"**{title}** — printed total: {money(total)}")
            if items:
                st.dataframe(pd.DataFrame([{"Line": i["label"], "Type": i["type"], "Amount (Rs)": i["amount"],
                                            "What it means": EXPLAIN.get(i["type"], "")} for i in items]),
                             hide_index=True, width="stretch")
            else:
                st.caption("No individual lines printed (only a combined amount).")
    with tab_hist:
        hist = r.get("usage_history") or []
        if hist:
            df = pd.DataFrame(hist).set_index("month")
            st.bar_chart(df["units"], y_label="Units (kWh)")
        bh = r.get("billing_history") or []
        if bh:
            st.dataframe(pd.DataFrame(bh), hide_index=True, width="stretch")
        if not hist and not bh:
            st.caption("No history printed on this bill.")
    with tab_json:
        st.json(l1)
        with st.expander("Full extracted record (history, FPA, notes)"):
            st.json(r)

# ----------------------------------------------------------------------------- Q&A
st.divider()
st.subheader("Ask about this bill")
chat = st.session_state.setdefault("chat", {}).setdefault(bill_key, [])
cols = st.columns(len(SAMPLE_QUESTIONS))
clicked = None
for c, q in zip(cols, SAMPLE_QUESTIONS):
    if c.button(q, width="stretch"):
        clicked = q
for turn in chat:
    with st.chat_message("user"):
        st.write(turn["q"])
    with st.chat_message("assistant"):
        st.write(turn["a"])
        st.caption(turn["method"])
question = st.chat_input("Type a question about this bill…") or clicked
if question:
    with st.chat_message("user"):
        st.write(question)
    with st.chat_message("assistant"):
        try:
            client = None
            if key_ok:
                client = get_client()
            with st.spinner("Thinking…"):
                answer, method = answer_question(ext.record, question, client)
        except (ConfigError, LLMError) as exc:
            answer, method = f"Sorry, I couldn't answer that: {exc}", "error"
        label = {"model": "Answered by the model, grounded in the extracted bill data and code-computed facts",
                 "unavailable": "Model not configured"}.get(method, f"Calculated in code ({method.split(':')[-1]})")
        st.write(answer)
        st.caption(label)
    chat.append({"q": question, "a": answer, "method": label})
