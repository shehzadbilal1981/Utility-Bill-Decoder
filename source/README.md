# Utility Bill Decoder

Reads K-Electric, LESCO and IESCO electricity bills (scans, screenshots, phone photos), extracts the billing details
as structured JSON (Level 1), and answers customer questions in plain English (Level 2). It includes a Streamlit app
and a command-line batch run that generates `output/level1.csv` and `output/level2.csv`.

## Runtime and dependencies

- **Python 3.13** (developed and tested on 3.13; 3.12 also works)
- Exact dependency versions are pinned in [`requirements.txt`](requirements.txt): anthropic 2.17.0, streamlit 1.68.0,
  pandas 3.0.5, pillow 13.0.0.post1, python-dotenv 1.2.3, pytest 9.1.1
- An Anthropic API key

## Setup

```bash
cd source
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                 # Windows: copy .env.example .env
# edit .env and set ANTHROPIC_API_KEY=...
```

Bills and CSV templates are expected in `source/data/test/bills` and `source/data/test/csv` (already included here).
The five training bills are in `source/data/train/bills`.

## Start the app

```bash
cd source
streamlit run app.py
```

Then open http://localhost:8501 and:
1. Upload a bill image, or pick a sample bill. The image is shown on screen.
2. Click **Extract bill details** to see the summary amounts, dates, readings, charge and tax tables (each line
   explained in plain English), the consumption history chart, and the raw Level 1 JSON.
3. Ask a question in the chat box, or click a suggested question.
4. Use **Generate level1.csv + level2.csv** in the sidebar to run the whole folder of bills and download the CSVs.

Errors are shown in plain language: a missing API key, an unreadable or non-image file, model or network errors,
and bills that could not be read (the batch continues with the other bills).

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

Other commands:

```bash
python -m billdecoder extract data/train/bills/KESC_0008.png          # Level 1 JSON for one bill (--full for everything)
python -m billdecoder ask data/train/bills/KESC_0008.png "How much of my bill is taxes?"
python -m billdecoder.evaluate                                         # score extraction on the labelled training bills
python -m pytest -q                                                    # offline tests (no API key needed)
```

## How it works

```
bill image ──► vision model (forced tool call, strict JSON schema)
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
| `prompts.py` | All prompts (also in [`docs/API_PROMPTS.md`](../docs/API_PROMPTS.md)) |
| `llm.py` | Image loading and EXIF fix, crops, Anthropic call wrapper, friendly errors |
| `normalize.py` | Deterministic clean-up and the Level 1 projection |
| `validate.py` | Arithmetic and sanity checks that trigger a re-read |
| `extract.py` | Orchestration, re-read loop, cache |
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
- **Cost and reproducibility.** Results are cached by image hash, model and prompt version. Model calls use
  temperature 0.

## Known limitations

- Accuracy depends on the vision model's reading of small print. The KE 13-month bar-chart numbers and
  low-resolution phone photos are the weakest spots. The checks catch many slips, but not one where a value is
  misread consistently.
- The training data has no answer key. Expected values were hand-transcribed for 4 training bills
  (`tests/fixtures/`), and this small set is the basis for evaluation.
- The `total_charges` choice for the digital layout (Net rather than Total Electricity Charges) is an
  interpretation of "printed charges subtotal". It is documented above and easy to change in the prompt.
- Estimates (next month's units, monthly set-aside, the bill at last month's units) use only figures on the bill.
  Tariff slabs and rates are not modelled, because outside rate data is not allowed.
- Only the Anthropic provider is implemented (`MODEL_PROVIDER=anthropic`).

## AI usage

| Category | Used |
|---|---|
| LLMs / APIs in the solution | Anthropic Messages API: `claude-sonnet-5-5` (set by `MODEL_NAME`) for bill extraction from images (vision + forced tool call) and for free-form questions in the app |
| Other AI or cloud services | none |
| OCR libraries | none (the vision model reads the images directly) |
| Ready-made invoice/receipt extraction services | none |
| AI coding tools used to write the code | Claude (Anthropic, `claude-opus-5-5`) used as a coding agent through the Claude app |

Prompts and trajectory: [`docs/API_PROMPTS.md`](../docs/API_PROMPTS.md) (runtime prompts and schema) and
[`docs/AI_TRAJECTORY.md`](../docs/AI_TRAJECTORY.md) (coding-agent prompts and history).
