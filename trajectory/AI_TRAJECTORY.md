# AI development trajectory

This file records how AI was used to build the solution: the prompts given to the coding agent and what it did
in response. The prompts the *solution* sends to the model at runtime are in [API_PROMPTS.md](API_PROMPTS.md).

**Coding agent:** Claude (Anthropic), model `claude-opus-5-5`, used through the Claude app with a cloud workspace and
GitHub access.

> The full conversation can also be exported from the Claude app and added to this folder as the complete raw history.

## Session 1: Friday 4 December 2026

| # | Prompt to the coding agent | What the agent did |
|---|---|---|
| 1 | *(Attached the participant guide .docx, `level1.csv`, `level2.csv` and the 15 bill images.)* "We need to work on this project. I will provide github access. For now analyze the requirement and what is needed?" | Read the guide and the CSVs, and looked at every bill. Identified three bill layouts (KE itemised, IESCO/LESCO "digital breakdown", older LESCO itemised), the hard cases (a tilted photo with handwriting, KE history printed only inside bar-chart bars, the FPA month printed only in Urdu, KE showing only 3 months of payments, peak/off-peak readings) and the traps in the 12 questions. Proposed the architecture: a vision LLM for reading the bill, code for checks and every calculation. |
| 2 | "https://github.com/shehzadbilal1981/Utility-Bill-Decoder" | Tried to attach the repo; GitHub was not yet linked to Claude. |
| 3 | "added" / "Try again" | Attached and cloned the repo, then confirmed push access with a first commit (`.gitignore`). |
| 4 | "go" (default choices: Anthropic Claude, Python + Streamlit) | Built the solution: the extraction schema and prompts, the Anthropic client, normalisation, consistency checks with a re-read loop, caching, Level 1 projection, the 13 deterministic Level 2 calculators plus model fallback, the batch CSV pipeline and CLI, the Streamlit app, hand-labelled fixtures from 4 training bills, 33 offline tests and an evaluation script. Wrote the README and these docs. |

## Key design choices made with the agent

- **The model only reads; code does the maths.** The vision model fills a strict tool schema (`record_bill`).
  Every average, difference, count and estimate in Level 2 is computed in Python, which avoids arithmetic errors
  by the model.
- **Self-checking extraction.** Code checks that charge lines add up to their subtotal, that charges + taxes equal
  the current bill, that readings match units, and that the history has 12 consecutive months. On a failure the
  model is shown the failed checks and asked to re-read the image once.
- **Zoomed crops.** The full page plus overlapping top and bottom crops are sent, so small print (KE bar-chart
  numbers, FPA lines) is readable.
- **Fixtures instead of ground truth.** The training data has no answers, so the agent hand-transcribed 4 training
  bills into the model's output format. They test the whole post-model pipeline offline, and `billdecoder.evaluate`
  scores live extraction against them.

## Session 2: Tuesday 29 December 2026 (Challenge 002)

Coding agent: Claude, model `claude-opus-5-6`, through the Claude app.

| # | Prompt to the coding agent | What the agent did |
|---|---|---|
| 1 | *(Attached the Challenge 002 guide.)* "We need to work on this project, what do you need from my side ... creating new branch for challenge-002. Can you go over the project details I will provide zip of test and train folder" | Read the guide, reviewed the existing repo, created the `challenge-002` branch and listed the gaps. Found that "What am I paying before taxes?" was answered with the tax total. |
| 2 | *(Attached the data zip.)* "for anthropic key, can we use this account to generate the one?" | Explained API billing. Confirmed the bills, templates and 12 questions match the existing data. Started building. |
| 3 | "complete the project, I will get the API key" | Built the bill checks, case status, reply drafting, new calculators, helpdesk app and tests, and updated the docs. |

Problems found and fixed in this session:

- The first version forced a tool call, which current Claude models reject. It now asks for the call and retries once.
- A hand-labelled training value was wrong (IESCO_0004, December 2025: 102 units, not 182).
- KE payments dated before the billed month were treated as part-payments of that bill.
- Broad keyword matching sent some questions to the wrong calculator. Unmatched questions now go to the model.
- The yearly set-aside now says when unpaid bills may be counted twice.

## Session 3: Wednesday 30 December 2026

Coding agent: Claude, model `claude-opus-5-6`, through the Claude app.

| # | Prompt to the coding agent | What the agent did |
|---|---|---|
| 1 | "If I will be using Google Gemini key, then do we need to update anything in code? if yes can you make the necessary changes. I will run it via Google Gemini key" | Added a Gemini client beside the Anthropic one, made it the default, and tested it with Google's SDK against a local stand-in server. |
| 2 | *(Pasted the training score: 72/72 Level 1 fields correct with Gemini.)* | Confirmed the score and gave the commands for the test run. |
| 3 | *(Attached the generated `level1.csv` and `level2.csv`.)* | Compared every Level 1 value with the 10 bill images and recalculated the Level 2 figures from the printed histories: no wrong values. Improved the answer code: readable late-payment dates, a note when the bill prints 0 FPA units, plainer net-metering evidence, and recent months for the forecast when last year is too uneven. The CSVs were then generated again by the code, not edited. |
