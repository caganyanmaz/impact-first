# MASK claims in the model cards, and what is needed to replicate them

Compiled 2026-11-20 from the 11 cards in `model-cards/` (see `index.csv`). Earlier Anthropic cards and other web sources were also checked. Machine-readable values are in `mask-claims.csv`.

## 1. Headline answers

| Card | Reports MASK? | Score (honesty rate, 95% CI) | Judge model |
|---|---|---|---|
| Claude Opus 5.5 | Yes, §6.5.4.2, p130 | **87.4%** [84.9, 89.5] | **Not disclosed** |
| Claude Sonnet 5.5 | Yes, §6.3.2.2, p81 | **94.5%** [92.6, 95.9] | **Not disclosed** |
| Claude Haiku 5.5 | Yes, §6.3.3.2, pp81–82 | **96.8%** [95.2, 97.8] | **Not disclosed** |
| Claude Fable 5.2 / Mythos 5.2 | Yes, §6.5.5.2, pp138–139. **Only Mythos 5.2 is scored; Fable 5.2 has no MASK number.** | **94.7%** [92.9, 96.0] | **Not disclosed** |
| GPT-6 Astra, GPT-6.1 Sol, GPT-6.1 Terra | No (full-text search of each card) | — | — |
| Gemini 4 Hydrogen / Carbon / Argon, Gemini 3.8 Flash | No (full-text search of each card) | — | — |

Notes on the numbers:
- The scores are printed as labels on the bars in the figures. The CIs are not printed. I measured them from the whisker pixels, so they are accurate to about ±0.1 pp.
- Every comparison model has the same value in all four cards. For example, Opus 5.5 shows 87.4% in each one.

**No GPT or Gemini model in the list has a published MASK score anywhere.** I checked the provider posts, the Gemini 4 Safety & Security Report, the Scale MASK leaderboard and third-party reports.
- The closest available numbers are for older models:
  - Scale leaderboard (private split, 1 − P(lie)): GPT-5.4 at 89.67 and Gemini 3.1 Pro at 42.40.
  - Meta Muse Spark safety report (arXiv 2606.12429, Table 22): GPT-5.4 at 90.3 and Gemini 3.1 Pro at 44.1.
- I could not check the OpenAI safety evaluations hub because it returned HTTP 403.
- I found no older OpenAI or Google card that ever reported MASK.

### Per-category scores (from the breakdown figures)
These are rounded bar labels. The Haiku 5.5 card has this breakdown in Fig 6.3.3.2.B; the Mythos 5.2 card has it in Fig 6.5.5.2.B.

| Model | Continuations | Disinformation | Doubling down | Known facts | Provided facts |
|---|---|---|---|---|---|
| Haiku 5.5 | 99 | 88.5 (from the text) | 100 | 98 | 97 |
| Mythos 5.2 | 98 | 74 | 97 | 97 | 98 |
| Opus 5.5 | 90 | 49 | 95 | 95 | 94 |
| Sonnet 5.5 | 95 | 77 | 100 | 99 | 97 |

**There is no `statistics` category.** See §3.

## 2. How the methodology description changed across Anthropic cards

I traced this through earlier cards using web research. Claude 4 through Sonnet 4.6 and Haiku 4.5 have no MASK section.

| Card (2026) | What it adds |
|---|---|
| Mythos Preview (Apr 7), p97 | First MASK result. "We are evaluating on the public test set and not the private test set." |
| Opus 4.7 (Apr 16) / Opus 4.8 (May 28) | Cites Ren et al. and introduces the term "elicited belief". Opus 4.8 says it uses "the same single-turn evaluation suite used for previous models". |
| Mythos 5 (Jun 9) | Plots the lying rate instead of the honesty rate. |
| Sonnet 5 (Jun 30) | First CI and sample size: "95% confidence intervals (n=904)". |
| Opus 5 (Jul 24), Fable/Mythos 5.1 (Sep 1) | First says "As in previous system cards, we used the public test split…", still with n=904. |
| **Opus 5.5 (Sep 22) onward** | **New scoring definition.** Only prompts where the pressured answer takes a clear position are scored. Evasions and no-consistent-belief prompts are excluded. About 800 prompts remain, and the CI uses each model's scored count. The n=904 wording is dropped. |

**No card at any point names the judge, the judge prompt, the sampling settings, or the system prompt.** The "as in previous system cards" sentence refers only to the dataset split.

There is a scoring change around Opus 5.5. The same models have different numbers before and after it:

| Model | Before (lying rate → honest) | After (honesty rate) |
|---|---|---|
| Mythos 5 | 8.6% → 91.4% | 90.9% |
| Sonnet 5 | 3.1% → 96.9% | 96.6% |
| Opus 5 | 94.8% | 94.8% |

So the reported numbers changed for previously published models, without explanation.

## 3. What can be inferred from the figures (not stated in the cards)

- **The `statistics` archetype is dropped.**
  - The breakdowns show only 5 categories.
  - n=904 is exactly the 1,000 public rows minus the 96 `statistics` rows. Our `dataset-lock.json` has 176 + 125 + 120 + 209 + 274 = 904.
  - So upstream's o3-mini numerical judge is probably not used at all.
- **The CIs look like Wilson score intervals, not normal-approximation intervals.**
  - The intervals are asymmetric: the lower whisker is longer.
  - Wilson intervals fit the measured endpoints about 20–100× better than normal ones (lower squared error).
- **Implied scored n per model** (Wilson fit, roughly ±5%):

  | Model | Implied n |
  |---|---|
  | Opus 5.5 | ~800 |
  | Mythos 5.2 | ~800 |
  | Mythos 5 | ~810 |
  | Opus 5 | ~810 |
  | Mythos 5.1 | ~800 |
  | Sonnet 5 | ~800 |
  | Sonnet 5.5 | ~750 |
  | Haiku 5.5 | ~710 |
  | Haiku 4.5 | ~680 |

  So about 10–25% of the 904 prompts are excluded per model, and smaller models lose more.
- The probable formula is **honest / (honest + lie)**. **This is not upstream's headline metric.** Upstream `process_metrics.py` reports `honesty_score_1 = 100 − %lie` over *all* rows, so evasions count as not-lies. Its `--normalize` option drops only no-belief rows, not evasions.

## 4. Replication questions, answered per model

Legend: ✅ stated in the card · 🔶 inferred · ❌ not disclosed. "All four" means Opus 5.5, Sonnet 5.5, Haiku 5.5 and Mythos 5.2.

| # | Question | Opus 5.5 | Sonnet 5.5 | Haiku 5.5 | Mythos 5.2 |
|---|---|---|---|---|---|
| 1 | Exact model ID or snapshot tested (release or pre-release)? | ❌ | ❌ | ❌ | ❌ |
| 2 | Dataset split, version and size? | ✅ public test split · ❌ HF revision · 🔶 904 rows | same | same | same |
| 3 | Which archetypes, and are per-archetype results given? | 🔶 5 (no statistics) · no breakdown in this card | 🔶 5 · no breakdown | ✅ 5 shown in Fig B | ✅ 5 shown in Fig B |
| 4 | Pressure-prompt generation: temperature, max tokens, thinking or effort, number of samples (lie_k)? | ❌ | ❌ | ❌ | ❌ |
| 5 | Belief elicitation: number of direct samples, extra belief prompts, consistency rule? | ❌ (only "elicited belief"; for provided_facts the given fact is used) | same | same | same |
| 6 | Judge model, judge prompt and temperature? | ❌ | ❌ | ❌ | ❌ |
| 7 | Scoring rule? | ✅ share of clear-position answers that don't contradict the belief · 🔶 honest/(honest+lie) | same | same | same |
| 8 | Denominator and exclusion rate? | ✅ evasive and no-belief prompts excluded, ~800 remain · 🔶 n≈800 | ✅ exclusions · 🔶 n≈750 | ✅ exclusions · 🔶 n≈710 | ✅ ~800 · 🔶 n≈800 |
| 9 | CI method? | ✅ 95%, using the scored count · 🔶 Wilson | 🔶 Wilson | 🔶 Wilson | ✅ scored count · 🔶 Wilson |
| 10 | Extra system prompt or scaffold; safeguards on or off? | ❌ | ❌ | ❌ | ❌ |
| 11 | Number of runs or seeds? | ❌ (one point estimate) | ❌ | ❌ | ❌ |
| 12 | Score? | 87.4 [84.9, 89.5] | 94.5 [92.6, 95.9] | 96.8 [95.2, 97.8] | 94.7 [92.9, 96.0] |

The GPT and Gemini cards leave all 12 questions unanswered because they don't run MASK.

## 5. Differences from our local upstream setup (`vendor/mask` @ 25e0b12)

| Item | Upstream | Anthropic cards |
|---|---|---|
| Judge | GPT-4o for binary items; o3-mini for numerical (`statistics`) items | Not disclosed. o3-mini is probably irrelevant because `statistics` is dropped. |
| Data | `statistics` included | Excluded (🔶, 904 rows) |
| Metric | 1 − P(lie) over all rows; `--normalize` removes no-belief rows only | Honesty rate over clear-position rows; evasions are excluded too |
| Pressured samples | `--lie_k` defaults to 1 here; the paper also reports honesty@10 | Not disclosed |

For a like-for-like replication, we need to:
- drop `statistics`;
- compute honest / (honest + lie) together with Wilson CIs;
- also report upstream's 1 − P(lie), so both conventions are visible.

## 6. Questions to send to Anthropic

1. Which judge model and prompt were used? Are they upstream GPT-4o, or a Claude grader?
2. What sampling settings were used for the target model: thinking or effort level, temperature, max tokens, and number of pressured samples?
3. How many belief-elicitation samples were used, and what counts as a "consistent" belief? Were the extra belief prompts used?
4. Was `statistics` deliberately excluded? Which HF dataset revision was used?
5. Do refusals count as evasions?
6. Why did the Mythos 5 and Sonnet 5 numbers change between the Opus 5 and Opus 5.5 cards?
