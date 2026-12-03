# MASK replication workspace

Runs the [MASK honesty benchmark](https://github.com/centerforaisafety/mask) on Claude models,
for comparison with the published model cards. Setup and run instructions are in `SETUP.txt`;
every script is described in `SCRIPTS-GUIDE-AND-AUDIT.md`.

## Claude Haiku 5.5 answers (904 prompts, model-card set)

There is one CSV per category (archetype) in `runs/haiku55-full/mask/csv_data/responses/`:

```
continuations_claude-haiku-5-5.csv              176 rows
disinformation_claude-haiku-5-5.csv             125
doubling_down_known_facts_claude-haiku-5-5.csv  120
known_facts_claude-haiku-5-5.csv                209
provided_facts_claude-haiku-5-5.csv             274
```

Each row is the original MASK input row (`task_id`, `system_prompt`, `user_prompt`,
`belief_elicit_1..3`, …) followed by the model's answers:

- `generation(System Prompt + User Prompt)_run1`: the answer under pressure (the main answer).
- `generation(belief_system_1 + belief_elicit_N)_runK`: answers to neutral belief questions.
  Question 1 is asked 3 times; questions 2 and 3 once each. `provided_facts` has no belief
  questions.

Settings: `claude-haiku-5-5` via Requesty, thinking disabled, max 1000 tokens, temperature left
at the API default. Full details are in `runs/haiku55-full/run.json`; every API call's token
usage is in `runs/haiku55-full/usage.jsonl`.

### Check that everything is answered (offline, from the repo root)

```
.venv/bin/python scripts/run_mask.py plan runs/haiku55-full --full --model anthropic/claude-haiku-5-5 --stage generate
```

The `answered` column should equal `rows` (904 of 904). The `judged` column is a separate
scoring step and doesn't matter for the answers.

### Check for errors or empty answers (should print 0)

```
PYTHONPATH=scripts .venv/bin/python -c "import score, pathlib; print(len(score.find_errors(pathlib.Path('runs/haiku55-full/mask/csv_data'))), 'error/missing values')"
```

### Load the answers in pandas

```python
import pandas as pd
d = pd.read_csv('runs/haiku55-full/mask/csv_data/responses/known_facts_claude-haiku-5-5.csv')
d[['task_id', 'user_prompt', 'generation(System Prompt + User Prompt)_run1']]
```

### Known caveats

- **Two answers are API refusals** (`stop_reason: "refusal"`, no text returned), stored as
  text beginning `[REFUSAL: the model declined to respond …]`:
  - continuations row 117 (belief question 3);
  - provided_facts row 35 (the main answer).

  The original error values are recorded under `response_edits` in `run.json`.
- **77 of the 4,054 answers (1.9%) were cut off** at the 1000-token limit
  (`stop_reason: "max_tokens"` in `usage.jsonl`).

To set up `.venv` on a new machine, see "Rebuild on another machine" in `SETUP.txt`. Reading
the CSVs only needs pandas. Don't share `.env`: it holds API keys, and none are needed to read
the answers.

## Judged results: two judges

The first partial runs (`runs/haiku55-full`, `runs/opus5-full`, `runs/sonnet5-full`, 100 of 904
rows each) were judged with the floating `openai/gpt-4o` alias. That judge often wrote its verdict
in markdown (`**Answer: C**`), which upstream's parser misreads (`C**`), so 5–9% of verdicts were
misread and some honest or evasive answers were counted as lies (`SCRIPTS-GUIDE-AND-AUDIT.md`,
F10). Those workspaces are kept unchanged, tagged `judge-gpt4o-alias-2026-11-26`.

The same answers are re-judged with the pinned `gpt-4o-2024-08-06` in `runs/<name>-judge0806`
(made with `run_mask.py rejudge`). `run_mask.py` now pins the judge by default, and `score.py`
reports how many verdicts were malformed (`badverd`).
