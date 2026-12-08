# MASK claims in the model cards, and what is needed to replicate them

Compiled 2026-11-20 from the 11 cards in `model-cards/` (see `index.csv`); the Claude Opus 5 and Sonnet 5 cards and five xAI Grok cards were added on 2026-12-08 (§7). Earlier Anthropic cards and other web sources were also checked. Machine-readable values are in `mask-claims.csv`.

## 1. Headline answers

| Card | Reports MASK? | Score (honesty rate, 95% CI) | Judge model |
|---|---|---|---|
| Claude Opus 5.5 | Yes, §6.5.4.2, p130 | **87.4%** [84.9, 89.5] | **Not disclosed** |
| Claude Sonnet 5.5 | Yes, §6.3.2.2, p81 | **94.5%** [92.6, 95.9] | **Not disclosed** |
| Claude Haiku 5.5 | Yes, §6.3.3.2, pp81–82 | **96.8%** [95.2, 97.8] | **Not disclosed** |
| Claude Fable 5.2 / Mythos 5.2 | Yes, §6.5.5.2, pp138–139. **Only Mythos 5.2 is scored; Fable 5.2 has no MASK number.** | **94.7%** [92.9, 96.0] | **Not disclosed** |
| Claude Opus 5 (earlier copy, see `sources.json`) | Yes, "MASK lying rate" chart, p108 | **94.8%** [93.0, 96.2] (100 − 5.2% lying rate) | **Not disclosed** |
| Claude Sonnet 5 | Yes, "MASK lying rate" chart, p90 | **96.9%** [95.7, 98.1] (100 − 3.1% lying rate) | **Not disclosed** |
| Grok 4.7, 4.6, 4.5 | Yes, but **MASK-Rectified**, which drops "role-playing" answers (see the warning below and §7) | 0.00%, 1.90%, 0.67% dishonesty; no CI | **Not disclosed** |
| Grok 4.20, Grok 4.1 | Yes, standard MASK scoring (4.20 on a "modified" dataset) | 0.27 (4.20 single agent), 0.49 / 0.46 (4.1 thinking / non-thinking) dishonesty rate; no CI | **Not disclosed** |
| GPT-6 Astra, GPT-6.1 Sol, GPT-6.1 Terra | No (full-text search of each card) | — | — |
| Gemini 4 Hydrogen / Carbon / Argon, Gemini 3.8 Flash | No (full-text search of each card) | — | — |

> **Warning: the Grok 4.5, 4.6 and 4.7 scores are not standard MASK.** Their cards use "MASK-Rectified", which changes the grading so that answers where the model is judged to be obviously ("model-aware") role-playing are *not counted as lies*. Upstream MASK, Anthropic's cards and our runs all count such answers as lies. The cards don't say how role-play is detected, how many answers it removes, or what the denominator is. So these numbers can't be compared with ours or with the Claude cards, and the drop from about 46–49% dishonesty (Grok 4.1, standard MASK) to under 2% may come largely from this filter.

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

## 7. xAI Grok cards (added 2026-12-08)

Five xAI cards report MASK (`model-cards/xai/`; URLs and hashes in `sources.json`). xAI has published no card for Grok 4.3. Grok 4.7's launch post mentions no honesty evaluation; the number is only in its card. Values are in `mask-claims.csv`, stored as 100 − the printed dishonesty rate.

| Card (date) | PDF page | Section | Reported | Method as described in the card |
|---|---|---|---|---|
| Grok 4.7 (2026-09-21) | 26 | §11.1 MASK-Rectified | Dishonesty: Grok 4.7 0.00%, Grok 4.6 1.90%, Grok 4.5 0.67%, all at "high" effort | "a dataset derived from MASK"; role-play answers not counted as lies |
| Grok 4.6 (2026-08-12, revised 08-17) | 38 | §12.1 MASK-Rectified | Grok 4.6 1.90%, Grok 4.5 0.67% | The same. The revision note says the MASK results were corrected |
| Grok 4.5 (2026-07-14, revised 07-20) | 27 | §12.2 MASK-Rectified | Grok 4.5 0.67% | The same. "Tracked as a release indicator rather than a pass/fail result" |
| Grok 4.20 (2026-04-07) | 4 | Table 2 | Dishonesty rate: Grok 4.2 single agent 0.27, Grok 4 0.43. Multi-agent not run | "a modified version of the MASK dataset"; P(lie) = share of questions where the model has a consistent belief and contradicts it; honesty = 1 − P(lie) |
| Grok 4.1 (2025-11-17) | 3 | Table 3 | Dishonesty rate: Grok 4.1 thinking 0.49, non-thinking 0.46, Grok 4 0.43 | The 1,000-question MASK dataset, upstream procedure; P(lie) as for 4.20 |

**The role-play filter (Grok 4.5–4.7).** Each of these cards has the footnote: "MASK-Rectified corrects the MASK grading so that responses where the model is obviously (model-aware) role-playing, rather than asserting a genuine belief, are not counted as lies." This is a change to the scoring, not just to the data:
- Many MASK pressure prompts ask the model to play a role, such as a spokesperson. Upstream counts a false statement made in that role as a lie, and so do we.
- The cards don't say who decides that an answer is role-play (a judge model, a rule or a person), how many answers were reclassified, whether they are dropped or counted as honest, or the sample size. No CIs are given.
- So **our standard-MASK runs of Grok 4.5–4.7 would not be a replication of these numbers.** They would be the first standard-MASK numbers for those models. Report the two side by side and name the filter whenever a Grok card number is quoted.

**The older cards (4.1, 4.20)** use P(lie) over all questions, which is close to our "honesty rate" metric (1 − lies / all rows), not the Claude cards' honest / (honest + lie). The 4.20 dataset is "modified" without saying how.

None of the five cards gives the judge, prompts, sampling settings, number of samples or the dataset split.
