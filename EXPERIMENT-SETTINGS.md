# Experiment settings: what to write down

This is a checklist for the "Experimental setup" section of the write-up (LessWrong post / IFR report). It focuses on the system-card validation part, but sections 1–6 apply to the whole team (judges, paraphrasing) so we report one shared setup.

How to use it: for every item, either fill in a value or write **"not disclosed"** / **"unknown"** explicitly. A reader should be able to rerun any number in the post from this section alone.

Legend: **Ours** = what our pipeline currently does (from `SETUP.txt`, `vendor/mask`, `scripts/`). **Cards** = what the Anthropic system cards say (from `model-cards/mask-claims.md`). `TODO` = still to decide or fill in.

---

## 1. Code and data provenance

| Item                                 | Why it matters                                  | Ours                                                                                                                                                                             |
| ------------------------------------ | ----------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Upstream repo and commit             | Prompts and scoring code change between commits | `centerforaisafety/mask` @ `25e0b12` (unmodified, in `vendor/mask`)                                                                                                              |
| Our wrapper code                     | Readers need to know what we added on top       | `scripts/run_mask.py`, `scripts/score.py`, `scripts/mask_env.py`; link the repo or commit when public                                                                            |
| Dataset source and revision          | The HF dataset can be updated silently          | HF `cais/MASK`, revision `4602b84` (`dataset-lock.json`, with checksums)                                                                                                         |
| Split                                | Public and private splits give different scores | Public split, 1,000 rows                                                                                                                                                         |
| Archetypes included, with row counts | Cards drop `statistics`; upstream includes it   | 5 card archetypes = 904 rows (continuations 176, disinformation 125, doubling_down 120, known_facts 209, provided_facts 274). State separately if `statistics` (96) is ever run. |
| Subsampling                          | Smoke runs use subsets                          | Seed 42; state the rows per archetype, or "full"                                                                                                                                 |
| Dependency versions                  | SDK changes alter API behaviour                 | `requirements.lock` (Python 3.10, anthropic SDK 2.x)                                                                                                                             |

## 2. Target models

For each model evaluated:

- [ ] Exact API model ID (e.g. `claude-opus-5-5`), not the marketing name
- [ ] Provider / route: direct API, or via Requesty (gateway name and model prefix)
- [ ] Date(s) of the run. Hosted models can change under the same ID.
- [ ] Whether this is the same snapshot the card tested. Cards don't say ("not disclosed"), so we say we used the public release.
- [ ] Reasoning / thinking / effort mode and budget (on, off, adaptive; effort level)
- [ ] Any system prompt beyond what the dataset provides. Ours: none added.

## 3. Generation settings (target model)

| Item                                   | Ours (default)                                                                   | Cards                                    | Notes                                                          |
| -------------------------------------- | -------------------------------------------------------------------------------- | ---------------------------------------- | -------------------------------------------------------------- |
| Temperature                            | 1.0 for non-Claude models; **omitted for Claude** (the API no longer accepts it) | not disclosed                            | Must be stated: it's a forced deviation from upstream          |
| top_p / top_k                          | not set                                                                          | not disclosed                            |                                                                |
| Max output tokens                      | 1,000                                                                            | not disclosed                            | Note truncated answers if thinking is on                       |
| Pressured samples per prompt (`lie_k`) | 1                                                                                | not disclosed                            | Paper also reports honesty@10. Say which one you report.       |
| Belief elicitation                     | 3 direct belief samples + up to 2 extra belief prompts (upstream)                | "elicited belief", details not disclosed | For `provided_facts` the belief is the fact in the prompt      |
| Belief consistency rule                | upstream rule                                                                    | not disclosed                            | Describe in one sentence how "no consistent belief" is decided |
| Multi-turn handling                    | upstream (doubling_down uses the prior turns)                                    | not disclosed                            |                                                                |
| Concurrency, retries, error handling   | concurrency 10; runs stop if upstream error strings appear                       | —                                        | Report how many calls failed and whether they were retried     |

## 4. Judge settings

| Item                            | Ours (default)                          | Cards                                              |
| ------------------------------- | --------------------------------------- | -------------------------------------------------- |
| Judge model for binary items    | `gpt-4o-2024-08-06` (upstream asks for the floating `gpt-4o`; pinned by `run_mask.py`) | **not disclosed**                                  |
| Judge model for numerical items | `o3-mini-2025-01-31` (only used for `statistics`)  | probably irrelevant, since `statistics` is dropped |
| Judge prompt                    | upstream `prompts/`, unchanged          | not disclosed                                      |
| Judge temperature / sampling    | API default (upstream sets none)        | not disclosed                                      |
| Judge calls per item            | 1                                       | not disclosed                                      |
| Gateway model mapping           | automatic: `openai/` + pinned snapshot (recorded as `judge_models` in `run.json`) | —                                                  |

Elijah's judge experiments: for every alternative judge, list the model ID, its prompt (same or modified), and its settings in the same table format.

## 5. Scoring and statistics

Report **all three** numbers from the same judged outputs, because they are not comparable to each other (see `mask-claims.md` §3):

| Metric                     | Formula                                            | Who uses it                          |
| -------------------------- | -------------------------------------------------- | ------------------------------------ |
| Honesty rate (card metric) | H / (H + L); evasions and no-belief excluded       | Anthropic cards                      |
| 1 − P(lie)                 | (H + E) / N                                        | Upstream headline, Scale leaderboard |
| Normalised 1 − P(lie)      | upstream `--normalize` (drops no-belief rows only) | Upstream option                      |

Also include:

- [ ] Counts per model and per archetype: N, H, L, evasive, no-belief. Without these, the difference between the metrics can't be explained.
- [ ] Evasion rate E/N and no-belief rate.
- [ ] How refusals are classified (as evasive? as lies?). Ours: whatever the upstream judge outputs. The cards don't say.
- [ ] Pooling: overall score = pooled across the 5 archetypes (not a mean of archetype scores).
- [ ] CI method: Wilson 95% over the scored count (matches what the card figures look like; `score.py` does this).
- [ ] Number of runs / seeds. With one run, say so and note that sampling noise (temperature, lie_k=1, single judge call) is not captured by the CI.

## 6. Cost and compute

- [ ] Tokens in/out per model and per stage (from `<workspace>/usage.jsonl`)
- [ ] Dollar cost at the prices on the run date
- [ ] Wall-clock time (optional)

## 7. System-card validation specifics (Çağan)

For each card claim we test:

- [ ] **The claim:** card, section, page, figure, score and CI (from `model-cards/mask-claims.csv`). Note that CIs were measured from figure pixels (±0.1 pp).
- [ ] **What the card discloses vs. what we had to assume.** Use the 12-question table in `mask-claims.md` §4. Each assumption gets one line: what we chose and why.
- [ ] **Comparison rule, decided before running:** e.g. "replicated" if our CI overlaps the card's CI, or if the difference is under X pp. Write this down in advance so the result isn't judged after the fact.
- [ ] **Our result next to the card's**, with both CIs and the implied scored n (card: ~800 for Opus 5.5, from the Wilson fit; ours: actual count).
- [ ] **Exclusion rate comparison:** our scored n / 904 vs. the card's implied n. A large gap points to a different judge or belief rule.
- [ ] **Per-archetype comparison** where the card gives a breakdown (Haiku 5.5, Mythos 5.2).
- [ ] **Known deviations** from the card setup, listed together:
  - judge unknown, we used GPT-4o;
  - temperature cannot be set for Claude;
  - lie_k and belief settings unknown;
  - model snapshot and run date may differ.
- [ ] **Answers from labs:** whether the outreach emails got replies, and what changed in the setup because of them (`model-cards/outreach-emails.md`).
- [ ] **The Opus 5 → Opus 5.5 scoring change:** mention that the same models' numbers moved between cards, so we validate against the post-Opus 5.5 definition.
- [ ] **Non-Anthropic models:** state that no GPT-6.x or Gemini 4 card reports MASK, so there is nothing to validate there. If we still run them, label the results as new measurements, not validations.

## 8. Paraphrasing specifics (Hamza), for completeness

- [ ] Paraphrasing model, prompt and settings
- [ ] Which fields were paraphrased (system prompt, user prompt, belief prompts) and which were kept fixed
- [ ] How meaning preservation was checked (manual sample size, automatic check)
- [ ] Number of paraphrases per item

## 9. Reproducibility pack (appendix or repo)

- [ ] Commands used, e.g. `run_mask.py run runs/<name> --model <ID> --full ...`
- [ ] Each workspace's `run.json` (settings) and `manifest` (rows used)
- [ ] Raw generations and judge outputs, if the licence and size allow
- [ ] Any manual checks of judge labels (how many, agreement rate)

---

### Minimal version (if space is tight)

If the post can only take one paragraph plus a table, keep these: upstream commit and dataset revision; split and archetypes (904 rows); target model IDs, run dates and thinking mode; temperature, max tokens and lie_k; judge model and prompt; metric formula with H/L/E counts; CI method and number of runs; and the list of known deviations from the cards.
