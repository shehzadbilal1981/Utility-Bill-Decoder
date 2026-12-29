# Bill Helpdesk Assistant: 10P App Challenge 002

An AI app that reads K-Electric, LESCO and IESCO electricity bills, extracts and checks
their details, and helps helpdesk staff answer customers.

- `source/`: app and solution code. **Setup, run commands and AI usage are in [source/README.md](source/README.md).**
- `output/`: generated `level1.csv` and `level2.csv`
- `trajectory/`: runtime prompts ([API_PROMPTS.md](trajectory/API_PROMPTS.md)) and the AI development history ([AI_TRAJECTORY.md](trajectory/AI_TRAJECTORY.md))
- `demo/`: demo video (optional)

Quick start:

```bash
cd source && pip install -r requirements.txt && cp .env.example .env   # add your ANTHROPIC_API_KEY
python -m billdecoder run --bills data/test/bills --out ../output       # generate both CSVs
streamlit run app.py                                                    # start the app
```
