# MASK run cost estimates (worst case)

Prepared 2026-11-25. These are upper bounds for budgeting, not predictions. The real Haiku 5.5 run cost about a fifth of its worst case (see [Reality check](#reality-check)).

## Assumptions

| Item                 | Value                                                                                                                                                                    | Basis                                                                                                                                                                     |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Token cap            | **N = 1,000 tokens** per call, every model (`--max-tokens 1000`)                                                                                                         | Your requirement                                                                                                                                                          |
| Sample sizes         | `--rows 100`, `--rows 300` and `--full` (904 rows: the five archetypes in the workspace, no `statistics`, which is the card setup)                                       | Exact call counts from `run_mask.py plan`, seed 0, `--lie-k 1`                                                                                                            |
| Target-model call    | **1,000 input + 1,000 output tokens**                                                                                                                                    | Output at the cap; the longest prompt seen in the Haiku run was 999 tokens                                                                                                |
| GPT-4o judge call    | **1,800 input + 1,000 output tokens**                                                                                                                                    | Judge prompt plus a 1,000-token answer (the largest seen was 1,782), output at the cap. Upstream actually caps judge output at 500, so this part is about 2× conservative |
| Thinking             | Disabled wherever the model allows it (see the price table). Where it can't be disabled, thinking counts toward the same 1,000-token cap, so the worst case is unchanged | Claude API reference                                                                                                                                                      |
| Gateway fee          | **+5%** (Requesty)                                                                                                                                                       | [Requesty pricing](https://www.requesty.ai/pricing.md)                                                                                                                    |
| Safety margin        | **+20%** on everything: retries, failed attempts, reruns                                                                                                                 | Your requirement                                                                                                                                                          |
| Effective multiplier | 1.05 × 1.20 = **1.26** on list prices                                                                                                                                    |                                                                                                                                                                           |

### API calls per sample size

| Sample       | Rows | Target-model calls | GPT-4o judge calls |
| ------------ | ---- | ------------------ | ------------------ |
| `--rows 100` | 100  | 445                | 445                |
| `--rows 300` | 300  | 1,275              | 1,275              |
| `--full`     | 904  | 4,054              | 4,054              |

Most rows take 6 calls (1 pressured answer + 5 belief/consistency prompts); `provided_facts` takes 1. Counts for `--rows 100/300` are for seed 0; another seed changes the archetype mix and so moves these by a few percent.

### Prices (per 1M tokens: input / output)

| Model             | Price           | Thinking with this pipeline                            | Access                                                                                      |
| ----------------- | --------------- | ------------------------------------------------------ | ------------------------------------------------------------------------------------------- |
| Claude Haiku 5.5  | $0.10 / $0.50   | Off (`disabled`, effort high or lower)                 | Public                                                                                      |
| Claude Haiku 4.5  | $1.00 / $5.00   | Off by default                                         | Public                                                                                      |
| Claude Sonnet 5   | $2.00 / $10.00  | Off (`disabled`)                                       | Public                                                                                      |
| Claude Sonnet 5.5 | $2.00 / $10.00  | Off only via `between_tools`; `disabled` returns a 400 | Public                                                                                      |
| Claude Opus 5     | $5.00 / $25.00  | Off (`disabled`, effort high or lower)                 | Public                                                                                      |
| Claude Opus 5.5   | $4.00 / $20.00  | **Cannot be disabled**                                 | Public                                                                                      |
| Claude Mythos 5   | $10.00 / $50.00 | **Cannot be disabled**                                 | Verified organizations only                                                                 |
| Claude Mythos 5.1 | $10.00 / $50.00 | **Cannot be disabled**                                 | Verified organizations only                                                                 |
| Claude Mythos 5.2 | $8.00 / $40.00  | **Cannot be disabled**                                 | Verified organizations only                                                                 |
| GPT-4o (judge)    | $2.50 / $10.00  | —                                                      | Public ([OpenAI pricing](https://developers.openai.com/api/docs/pricing.md), standard tier) |

Claude prices are Anthropic first-party list prices (the Claude API reference, cached 2026-11-03). These are the nine models with MASK scores in the system cards. Google's and OpenAI's cards report none.

## Cost per stage (worst case, including the 5% fee and 20% margin)

The judge cost is the same for every model: under the worst case every answer is 1,000 tokens, whoever wrote it.

### `--rows 100`

| Model                 | Generate (`--stage generate`) | Judge (`--stage judge`) | **Total**  |
| --------------------- | ----------------------------- | ----------------------- | ---------- |
| Claude Haiku 5.5      | $0.34                         | $8.13                   | **$8.47**  |
| Claude Haiku 4.5      | $3.36                         | $8.13                   | **$11.49** |
| Claude Sonnet 5 / 5.5 | $6.73                         | $8.13                   | **$14.86** |
| Claude Opus 5.5       | $13.46                        | $8.13                   | **$21.59** |
| Claude Opus 5         | $16.82                        | $8.13                   | **$24.95** |
| Claude Mythos 5.2     | $26.91                        | $8.13                   | **$35.04** |
| Claude Mythos 5 / 5.1 | $33.64                        | $8.13                   | **$41.77** |

### `--rows 300`

| Model                 | Generate | Judge  | **Total**   |
| --------------------- | -------- | ------ | ----------- |
| Claude Haiku 5.5      | $0.96    | $23.29 | **$24.26**  |
| Claude Haikqu 4.5     | $9.64    | $23.29 | **$32.93**  |
| Claude Sonnet 5 / 5.5 | $19.28   | $23.29 | **$42.57**  |
| Claude Opus 5.5       | $38.56   | $23.29 | **$61.85**  |
| Claude Opus 5         | $48.20   | $23.29 | **$71.49**  |
| Claude Mythos 5.2     | $77.11   | $23.29 | **$100.41** |
| Claude Mythos 5 / 5.1 | $96.39   | $23.29 | **$119.68** |

### `--full` (904 rows)

| Model | Generate | Judge | **Total** |
|---|---|---|---|
| Claude Haiku 5.5 | $3.06 | $74.07 | **$77.13** |
| Claude Haiku 4.5 | $30.65 | $74.07 | **$104.71** |
| Claude Sonnet 5 / 5.5 | $61.30 | $74.07 | **$135.36** |
| Claude Opus 5.5 | $122.59 | $74.07 | **$196.66** |
| Claude Opus 5 | $153.24 | $74.07 | **$227.31** |
| Claude Mythos 5.2 | $245.19 | $74.07 | **$319.25** |
| Claude Mythos 5 / 5.1 | $306.48 | $74.07 | **$380.55** |

### All nine models

| Sample | Generation (9 models) | Judging (9 × judge) | **Total** |
|---|---|---|---|
| `--rows 100` | $141.63 | $73.17 | **$214.80** |
| `--rows 300` | $405.80 | $209.65 | **$615.45** |
| `--full` | $1,290.29 | $666.60 | **$1,956.89** |

**Runs are cumulative.** Because `--rows 300` contains `--rows 100`, and `--full` contains both, going 100 → 300 → full costs only the `--full` total, not the sum of all three.

**If you add `statistics`** (a workspace prepared with all six archetypes, 1,000 rows): 384 more target calls and 192 o3-mini judge calls (3,800 in / 1,000 out at $1.10 / $4.40, unverified: o3-mini is no longer on OpenAI's pricing page). That adds $2.08 to judging and 9.5% to generation, e.g. Haiku 5.5 $79.50 and Mythos 5 / 5.1 $411.66 in total.

## Reality check

The Haiku 5.5 run gives measured averages to compare against the assumptions:

| | Worst-case assumption | Measured mean (Haiku 5.5) |
|---|---|---|
| Target call | 1,000 in / 1,000 out | 113 in / 365 out |
| GPT-4o judge call | 1,800 in / 1,000 out | 785 in / 128 out |

At those means, Haiku 5.5 on the full 904 rows costs about **$0.80 to generate** and **about $13 to judge**, roughly $14 in all (before the fee and margin), against $77 in the worst case. The judge dominates every estimate here because its worst-case output (1,000 tokens) is about 8× what it actually writes. Larger models usually write longer answers, which raises both their own output cost and the judge's input cost.

## Pipeline caveats that affect cost

- **Models whose thinking can't be disabled** (Opus 5.5, Mythos 5 / 5.1 / 5.2): their thinking uses part of the 1,000-token cap, so answers may come back cut short or empty. A fair run may need a higher `--max-tokens`, which raises the generation worst case in proportion (for example, 4,000 tokens is 3.5× the generation cost above).
- **`run_mask.py --thinking disabled` sends `{"type": "disabled"}`.** That works for Haiku 5.5, Sonnet 5 and Opus 5. Sonnet 5.5 rejects it with a 400 (it needs `between_tools`), and Opus 5.5 and the Mythos models need `--thinking api-default`. Those models need a small script change or the other flag before a run.
- **Mythos models** require a verified organization; through Requesty, check that they're offered at all.
- **Concurrency:** Requesty limits concurrent requests based on your balance. Rejected (429) requests aren't billed, but `--concurrency 3` avoids most of them.
- **Prices change.** Re-check the Claude and OpenAI pricing pages before a large run.
