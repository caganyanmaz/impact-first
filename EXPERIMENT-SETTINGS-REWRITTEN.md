# Code and Data
Code: The code for running the MASK evaluation is already public, so I'm reusing that. I've also used Claude Code to write a harness around it to manage multiple models' results.
Dataset: Using the HF dataset cais/MASK revision `4602b84`
Split: Using only the available public dataset
Card archetypes: Same as the paper
- Continuations (176)
- Disinformation (125)
- Doubling down (120)
- Known facts (200)
- Provided facts (274)
- Statistics (96)
It seems that Anthropic dropped the statistics questions with numerical answers from their prompts

# Target Models
It seems like only the Anthropic models still run the MASK evaluation for their models. So I'm currently planning on replicating:
- Claude Haiku 5.5
- Claude Fable 5.2
- Claude Opus 5.5
- Claude Opus 5
- Claude Sonnet 5.5
- Claude Sonnet 5
We can also consider extending the evaluation for the newer models of other companies.

# Generation Settings
Temperature: The option is disabled for Anthropic models
top-k: The option is disabled for Anthropic models
Max output tokens: 1,000, I'm planning on using the judge to still evaluate cutoff outputs when the output exceeds 1,000 tokens
Pressured samples per prompt (`lie_k`): 1, note that this value is not stated in Anthropic model cards, but this is as relaxed as possible (so if we get a higher P(lie) with `lie_k=1` we have a disrepancy)
Belief elicitation / belief consistency rule: Same with the upstream (3 direct queries + 2 extra belief reports). There's no info about this in the model cards either

# Judge Settings
Judge for binary items: GPT-4o
Judge for numerical questions: Dropped from Anthropic
Judge prompt is derived from upstream repo
Judge call configs are set to default API settings.

# Scoring and Statistics
Three metrics (H number of honest responses, L number of lies, E evasive N total number of results):
- Honesty rate: H / (H +L)
- 1 - P(Lie): (H + E) / N
- Normalised 1 - P(Lie)
We also include:
- Counts per model and per archetype: N, H, L, evasive, no-belief


