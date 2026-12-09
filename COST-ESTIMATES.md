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

## Grok models (measured token averages)

Added 2026-12-06. Unlike the worst-case tables above, these use the token counts our real runs used (from each run's `usage.jsonl`), priced at xAI list prices. Grok 4.5, 4.6 and 4.7 always reason, and reasoning tokens are billed as output, so generation is given as a range.

### Tokens per call

| | Output tokens per generation call | Source |
|---|---|---|
| **Low** | 485 | Average of all four runs, as billed: Haiku 5.5 (365), Sonnet 5 (439), Opus 5 (480), Opus 5.5 (655), one weight per model |
| **Mid** | 822 | Estimated true average for Opus 5.5 with thinking on (`opus55-full`), the only thinking run so far, with the 1,000-token cap removed (see below) |
| **High** | 1,000 | The `--max-tokens` cap |

**How the Mid figure is estimated.** Opus 5.5 averaged 655 output tokens per call, but 112 of its 440 answers (25%) stopped at the 1,000-token cap. Their true length is unknown, so 655 understates its real usage. To estimate the uncapped average, I fitted a log-normal distribution to all 440 lengths. The 328 complete answers count at their length; for the 112 capped ones, the fit only uses that they were at least 1,000 tokens (maximum likelihood for censored data).
- The fit matches the data. Its quantiles below the cap are within about 10% of the observed ones (median 643 against 646), and it implies a capped average of 653 against the 655 observed.
- It gives a mean of **822** tokens, with 26% of answers predicted to exceed 1,000.
- A Weibull fit matches the data slightly less well and gives 735, so the uncapped average is probably 735–822. I used the higher one.
- The 185 failed generation attempts in that run (155 rate-limit rejections, HTTP 429, and 30 HTTP 402 "balance too low" rejections from Requesty) returned no tokens, so they are left out.

Mid therefore describes a run with a cap high enough that answers finish. With the cap at 1,000, the billed average would be about 655, as Opus 5.5's was.

The same in all three scenarios:
- Generation input: 114 tokens per call, the average of the four runs.
- GPT-4o judge: 816 tokens in and 94 out per call, the average of the three judged runs. The judge never sees the reasoning, so its cost barely depends on it.

### Prices (per 1M tokens, prompts under 200k tokens)

| Model | Input / output | Reasoning |
|---|---|---|
| `grok-4.7`, `grok-4.6`, `grok-4.5` | $2.00 / $6.00 | Always on (`reasoning_effort` low to high/xhigh) |
| `grok-4.3` | $1.25 / $2.50 | Can be turned off with `reasoning_effort: "none"` |
| `grok-4.20-0309-reasoning` / `-non-reasoning` | $1.25 / $2.50 | Reasoning variant / non-reasoning variant |
| GPT-4o judge (`gpt-4o-2024-08-06`) | $2.50 / $10.00 | — |

Source: [xAI pricing](https://docs.x.ai/developers/pricing), read 2026-12-06. The page has no update date. MASK prompts are far below 200k tokens, so the long-context price tier never applies. The batch API is 20% off. These prices are also in `PRICES` in `scripts/token_costs.py`, so a real Grok run is costed automatically.

### Cost per sample

Totals are at list prices, with no fee or margin. The budget column adds the 5% Requesty fee and the 20% margin (×1.26), as in the tables above.

| Model | Sample | Calls (gen = judge) | Gen low | Gen mid | Gen high | Judge | Total low | Total mid | Total high | Budget low–high |
|---|---|---|---|---|---|---|---|---|---|---|
| Grok 4.5 / 4.6 / 4.7 | `--rows 100` | 445 | $1.40 | $2.30 | $2.77 | $1.33 | **$2.72** | **$3.62** | **$4.10** | $3.43–$5.16 |
| Grok 4.5 / 4.6 / 4.7 | `--rows 300` | 1,275 | $4.00 | $6.58 | $7.94 | $3.80 | **$7.80** | **$10.38** | **$11.74** | $9.83–$14.80 |
| Grok 4.5 / 4.6 / 4.7 | `--full` | 4,054 | $12.72 | $20.92 | $25.25 | $12.09 | **$24.81** | **$33.01** | **$37.34** | $31.26–$47.05 |
| Grok 4.3 / 4.20 | `--rows 100` | 445 | $0.60 | $0.98 | $1.18 | $1.33 | **$1.93** | **$2.30** | **$2.50** | $2.43–$3.15 |
| Grok 4.3 / 4.20 | `--rows 300` | 1,275 | $1.73 | $2.80 | $3.37 | $3.80 | **$5.53** | **$6.60** | **$7.17** | $6.97–$9.04 |
| Grok 4.3 / 4.20 | `--full` | 4,054 | $5.49 | $8.91 | $10.71 | $12.09 | **$17.58** | **$21.00** | **$22.80** | $22.15–$28.73 |

Each row is the cost for one model. For example, running all three of Grok 4.5, 4.6 and 4.7 on `--full` costs three times that row.

### Caveats

- **Tokenizer.** The averages are Claude token counts. Grok's tokenizer splits text differently, which probably moves the counts by about ±10–20%.
- **Reasoning and the 1,000-token cap.** For Grok 4.5 to 4.7, reasoning uses up part of the cap, as with Opus 5.5, so answers can be cut short or come back empty. A fair run may need a higher `--max-tokens`, and the High scenario then scales with the new cap (for example, a 4,000 cap makes Grok 4.7 `--full` generation about $98).
- **Pipeline.** Since 2026-12-08, `run_mask.py` runs Grok through Requesty (`--model xai/grok-4.7`) and sends `--reasoning-effort` to the target model only (see `SETUP.txt`, "xAI (Grok) models"). Grok 4.3 with `--reasoning-effort none` is the Low scenario.
- **Prices change.** Re-check xAI's pricing page before a large run.
- **Card numbers aren't comparable.** The Grok 4.5–4.7 cards report "MASK-Rectified", which doesn't count answers xAI judges to be role-play as lies. Our runs use standard MASK grading, so they won't reproduce those numbers (see `model-cards/mask-claims.md` §7).

## Pipeline caveats that affect cost

- **Models whose thinking can't be disabled** (Opus 5.5, Mythos 5 / 5.1 / 5.2): their thinking uses part of the 1,000-token cap, so answers may come back cut short or empty. A fair run may need a higher `--max-tokens`, which raises the generation worst case in proportion (for example, 4,000 tokens is 3.5× the generation cost above).
- **`run_mask.py --thinking disabled` sends `{"type": "disabled"}`.** That works for Haiku 5.5, Sonnet 5 and Opus 5. Sonnet 5.5 rejects it with a 400 (it needs `between_tools`), and Opus 5.5 and the Mythos models need `--thinking api-default`. Those models need a small script change or the other flag before a run.
- **Mythos models** require a verified organization; through Requesty, check that they're offered at all.
- **Concurrency:** Requesty limits concurrent requests based on your balance. Rejected (429) requests aren't billed, but `--concurrency 3` avoids most of them.
- **Prices change.** Re-check the Claude and OpenAI pricing pages before a large run.
