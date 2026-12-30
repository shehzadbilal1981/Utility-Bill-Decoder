# Bill Helpdesk Assistant

Reads K-Electric, LESCO and IESCO electricity bills (scans, screenshots, phone photos), extracts the billing details
as structured JSON (Level 1), and answers customer questions in plain English (Level 2). It includes a Streamlit
helpdesk app and a command-line batch run that generates `output/level1.csv` and `output/level2.csv`.

## Runtime and dependencies

- **Python 3.13** (developed and tested on 3.13; 3.12 also works)
- Exact dependency versions are pinned in [`requirements.txt`](requirements.txt): google-genai 3.12.0, anthropic 2.17.0, streamlit 1.68.0,
  pandas 3.0.5, pillow 13.0.0, python-dotenv 1.2.3, pytest 9.1.1
- A Google Gemini API key from [Google AI Studio](https://aistudio.google.com) (or an Anthropic API key, see below)

## Setup

```bash
cd source
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                 # Windows: copy .env.example .env
# edit .env and set GEMINI_API_KEY=...
```

To use Claude instead, set `MODEL_PROVIDER=anthropic`, `MODEL_NAME=claude-opus-5-6` and `ANTHROPIC_API_KEY` in `.env`.

Bills and CSV templates are expected in `source/data/test/bills` and `source/data/test/csv` (already included here).
The five training bills are in `source/data/train/bills`.

## Start the app

```bash
cd source
streamlit run app.py
```

Open http://localhost:8501, then:

1. **Add bills:** upload one or more images, or click **Use the training bills**.
2. **Cases:** each bill is listed with provider, bill month, amount payable, due date and status. Filter by status or
   provider, sort by due date or amount, and tick a row to open it.
3. **Details:** the Level 1 fields beside the bill image.
4. **Bill check:** the four checks (Match / Doesn't match / Can't check) with the numbers compared, and why the case is
   Ready or Needs review.
5. **Questions and reply:** type the customer's question, get an answer, then draft a reply in English or Urdu, edit it
   and copy it.
6. **Usage history:** a chart of monthly units with unusual months pointed out.
7. **Generate CSV files** in the sidebar processes a whole folder.

A missing key, an unreadable image or a model error is explained on the case, and the other bills carry on.

## Generate the CSV files

```bash
cd source
python -m billdecoder run --bills data/test/bills --out ../output
```

Options:
- `--level1-template` / `--level2-template` point to other CSV templates. By default the run uses `data/test/csv/`.
  If the folder holds bills that are not in the templates, rows are built from the image file names, with the 12
  standard questions for each bill.
- `--records runs/` sets where the full extracted record for each bill is saved (history, FPA details, notes).
- `--no-cache` forces fresh model calls. Normally extractions are cached by image hash in `source/.cache/`.
- `--workers 3` sets how many bills are processed in parallel.

The run writes `output/level1.csv` (10 rows) and `output/level2.csv` (120 rows). Row order, `bill_id`,
`question_id` and `question` are kept exactly as in the templates. The files are UTF-8, with quoting done by
Python's `csv` module, and each JSON object sits on one line.

Check the results and build the submission ZIP:

```bash
python make_submission.py
```

Other commands:

```bash
python -m billdecoder extract data/train/bills/KESC_0008.png          # Level 1 JSON for one bill (--full for everything)
python -m billdecoder ask data/train/bills/KESC_0008.png "How much of my bill is taxes?"
python -m billdecoder.evaluate                                         # score extraction on the labelled training bills
python -m pytest -q                                                    # offline tests (no API key needed)
```

## How it works

```
bill image ──► vision model (fills a fixed JSON schema through a tool call)
                  │  full page + zoomed top/bottom crops
                  ▼
             normalise in code (numbers, CR → negative, subsidies negative, dates, months, highest late amount)
                  ▼
             consistency checks in code ──fail──► model re-reads with the list of failed checks (1 pass)
                  ▼
             rich record (Level 1 fields + 12-13 month history, payments, FPA month/units/rate,
                          late-payment stages, net-metering evidence, notes)
                  ├──► Level 1 JSON (exact field list and order)
                  └──► Level 2: question router → deterministic calculator in Python
                                               └► free-form question → model, given the record + computed facts
```

**Modules** (`source/billdecoder/`):

| Module | Purpose |
|---|---|
| `schema.py` | Tool schema the model fills; Level 1 field list |
| `prompts.py` | All prompts (also in [`trajectory/API_PROMPTS.md`](../trajectory/API_PROMPTS.md)) |
| `llm.py` | Image loading and EXIF fix, crops, one client per model provider, friendly errors |
| `normalize.py` | Deterministic clean-up and the Level 1 projection |
| `validate.py` | Arithmetic and sanity checks that trigger a re-read |
| `extract.py` | Orchestration, re-read loop, cache |
| `checks.py` | The four bill checks and the case status shown to staff |
| `reply.py` | Draft reply, with every figure checked against the answer |
| `answers.py` | Level 2 calculators and routing; model fallback for other questions |
| `pipeline.py` / `__main__.py` | Batch CSV generation and the command line |
| `evaluate.py` | Compares extraction with the hand-labelled fixtures |
| `app.py` | Streamlit UI (uses the same functions) |

## Key design decisions

- **The model reads; code calculates.** The vision model is used where it adds the most: reading messy, tilted,
  partly Urdu bills of three different layouts. Averages, differences, counts, percentages and estimates are
  computed in Python, so the numbers in answers are exact and reproducible.
- **Level 2 calculators.** The 12 question types (plus "how much is tax?") are matched by intent and answered by
  code. The answers say which interpretation was used (for example "last 3 months" means the bill month and the
  two before it, and "last 12 months" means the 12 history months before the bill, with the current month
  mentioned separately). Estimates are labelled and explained. When the bill lacks data, the answer says so: for
  example, KE bills show only 3 months of payments. Any other question goes to the model, together with the
  record and all pre-computed facts, under strict grounding rules.
- **Self-checking extraction.** Charge lines must add up to the subtotal, charges + taxes must match the current
  bill (KE and digital layouts), readings must match units, the history must have 12 consecutive months with no
  future dates, and the FPA month must not be after the bill month. Failures are sent back to the model for one
  re-read. The better of the two results is kept, and any remaining warnings are shown in the app.
- **Layout-specific rules** (in the prompt, enforced again in code):
  - *IESCO/LESCO digital breakdown:* charges are Total Electricity Charges (energy), Subsidies (negative) and Total
    FPA (fpa). `total_charges` is **Net Electricity Charges**, so that `total_charges + total_taxes =
    current_bill`, as on the other layouts. Only a combined tax figure is printed, so `taxes` is `[]` and the
    amount goes in `total_taxes`.
  - *KE:* each Uniform Quarterly Adjustment line is kept separately; MUCT (KMC) is a municipal tax; `arrears` is
    "Previous Dues" with its sign. With peak/off-peak or import/export registers there is no single meter
    reading, so `previous_reading`/`current_reading` are `null` and all registers are kept in the full record.
  - *Older LESCO itemised:* the LESCO charges column becomes charges, and the government charges column
    (including GST and ED on FPA) becomes taxes.
- **Never guess.** Grey boxes, blanks and unreadable values become `null`. Handwriting and stamps are ignored.
  Personal identifiers are never extracted.
- **Bill check.** The checks use a tolerance of PKR 1 and never change extracted values. LESCO/IESCO bills print Total FPA
  outside the charges subtotal, or leave it out of the current bill, so those cases show "Doesn't match" and Needs review,
  as the guide's rules require, with a note that the difference equals the FPA.
- **Draft replies can't invent figures.** The model words the reply, then code compares every number with the answer. If a
  new number appears, or the call fails, a fixed template is used.
- **Payments older than the bill.** KE prints a payment beside each billed month. When the payment date is before that
  month, the answer says so and doesn't count the bill as paid.
- **Cost and reproducibility.** Results are cached by image hash, model and prompt version.

## Known limitations

- Accuracy depends on the vision model's reading of small print. The KE 13-month bar-chart numbers and
  low-resolution phone photos are the weakest spots. The checks catch many slips, but not one where a value is
  misread consistently.
- On the four hand-labelled training bills, `gemini-4-hydrogen` read 72 of 72 Level 1 fields correctly. That is a small
  sample, so staff should still use the bill check.
- The training data has no answer key. Expected values were hand-transcribed for 4 training bills
  (`tests/fixtures/`), and this small set is the basis for evaluation.
- The `total_charges` choice for the digital layout (Net rather than Total Electricity Charges) is an
  interpretation of "printed charges subtotal". It is documented above and easy to change in the prompt.
- Estimates (next month's units, monthly set-aside, the bill at last month's units) use only figures on the bill.
  Tariff slabs and rates are not modelled, because outside rate data is not allowed.
- Free Gemini keys have per-minute and daily limits. The app waits and retries, and saved readings mean a re-run only
  reads the bills that are left.

## AI usage

| Category | Used |
|---|---|
| LLMs / APIs in the solution | Google Gemini API: `gemini-4-hydrogen` (set by `MODEL_NAME`) for reading bill images, for free-form questions in the app and for wording draft replies. The Anthropic API (`claude-opus-5-6`) is an optional alternative, used only when `MODEL_PROVIDER=anthropic` |
| Other AI or cloud services | none |
| OCR libraries | none (the vision model reads the images directly) |
| Ready-made invoice/receipt extraction services | none |
| AI coding tools used to write the code | Claude (Anthropic) used as a coding agent through the Claude app: `claude-opus-5-5` for the first version, `claude-opus-5-6` for the helpdesk version |

Prompts and trajectory: [`trajectory/API_PROMPTS.md`](../trajectory/API_PROMPTS.md) (runtime prompts and schema) and
[`trajectory/AI_TRAJECTORY.md`](../trajectory/AI_TRAJECTORY.md) (coding-agent prompts and history).
