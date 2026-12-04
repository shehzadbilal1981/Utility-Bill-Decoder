# Utility Bill Decoder — 10P App Challenge 001

An AI app that reads K-Electric, LESCO and IESCO electricity bills, extracts their details and explains them in
plain English.

- `source/`: app and solution code. **Setup, run commands and AI usage are in [source/README.md](source/README.md).**
- `output/`: generated `level1.csv` and `level2.csv`
- `docs/`: runtime prompts ([API_PROMPTS.md](docs/API_PROMPTS.md)) and the AI development trajectory ([AI_TRAJECTORY.md](docs/AI_TRAJECTORY.md))
- `demo/`: demo video (optional)

Quick start:

```bash
cd source && pip install -r requirements.txt && cp .env.example .env   # add your ANTHROPIC_API_KEY
python -m billdecoder run --bills data/test/bills --out ../output       # generate both CSVs
streamlit run app.py                                                    # start the app
```
