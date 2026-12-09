#!/usr/bin/env python3
"""Token usage and cost of finished MASK runs, and what more rows would cost. Offline, free.

    .venv/bin/python scripts/token_costs.py runs/haiku55-full-judge0806
    .venv/bin/python scripts/token_costs.py runs/<name> --add known_facts=500 --add disinformation=200
    .venv/bin/python scripts/token_costs.py runs/<name> --scale 2      # every archetype twice its size

Where the numbers come from:
  1. Exact totals: every API call's token usage, as the provider reported it, from
     <workspace>/usage.jsonl. Nothing is re-tokenized.
  2. Per-archetype split (an estimate): usage.jsonl doesn't record which row a call belonged to,
     so each archetype gets a share of the exact totals in proportion to its text. Generation
     inputs are rebuilt the way upstream generate_responses.py builds them; judge prompts are
     rebuilt by running upstream evaluate.process_file with the API call replaced (as in
     check_offline.py). Outputs are the stored answers and judge replies. The shares always add
     up to the exact totals.
  3. Extrapolation: new rows are assumed to look like the archetype's existing rows (same calls
     per row, same tokens per call).

  4. With --ci: how many more rows (and dollars) each metric needs for a 95% confidence interval
     of a given half-width, assuming its rate stays at the current value. Metrics, from upstream's
     per-row labels (honest 1 / lie -1 / 0 = evasive or no belief):
       honesty               1 - lies / all rows
       normalised honesty    1 - lies / rows with a belief and no API error
       conditional honesty   honest / (honest + lies)   (the model-card metric)
       conditional lie       1 - conditional honesty (same rows, so the same interval width)
     Wilson intervals, rows treated as independent draws, pooled over the run's archetypes.

Output tokens include thinking. Thinking text isn't stored, so for a model that thinks, the
per-archetype split of output tokens follows the visible answer lengths only.
No API calls are made: the network is blocked for this process.
"""
import argparse
import asyncio
import contextlib
import importlib.util
import io
import json
import os
import re
import socket
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import math
import shutil
import subprocess

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_mask  # noqa: E402  (planning rules: calls per row)
import score  # noqa: E402  (Wilson interval, API-error rows)

# USD per 1M tokens (input, output), list prices. Source: COST-ESTIMATES.md (prepared 2026-11-25)
# and the Claude API model table (cached 2026-11-03); Grok from https://docs.x.ai/developers/pricing
# (read 2026-12-06, prompts under 200k tokens). Re-check before a large run; override with --price.
# Keys use dashes: price_key() maps xAI's dotted IDs (grok-4.7) onto them.
PRICES = {
    'claude-haiku-5-5': (0.10, 0.50),
    'claude-haiku-4-5': (1.00, 5.00),
    'claude-sonnet-5': (2.00, 10.00),
    'claude-sonnet-5-5': (2.00, 10.00),
    'claude-opus-5': (5.00, 25.00),
    'claude-opus-5-5': (4.00, 20.00),
    'claude-fable-5-2': (8.00, 40.00),
    'claude-mythos-5-2': (8.00, 40.00),
    'claude-mythos-5-1': (10.00, 50.00),
    'claude-mythos-5': (10.00, 50.00),
    'gpt-4o': (2.50, 10.00),
    'o3-mini': (1.10, 4.40),
    'grok-4-7': (2.00, 6.00),
    'grok-4-6': (2.00, 6.00),
    'grok-4-5': (2.00, 6.00),
    'grok-4-3': (1.25, 2.50),
    'grok-4-20-0309-reasoning': (1.25, 2.50),
    'grok-4-20-0309-non-reasoning': (1.25, 2.50),
    'grok-4-2-beta': (2.00, 6.00),  # Requesty's only Grok 4.20 ID (xai/grok-4.2-beta), 2026-12-08
}
STAGES = ('generation', 'judge')


def block_network():
    def blocked(*args, **kwargs):
        raise RuntimeError('token_costs.py is offline; network access is blocked')
    socket.socket.connect = blocked
    socket.create_connection = blocked
    socket.getaddrinfo = blocked


def price_key(model):
    """'anthropic/claude-haiku-5-5' -> 'claude-haiku-5-5'; 'openai/gpt-4o-2024-08-06' -> 'gpt-4o';
    'xai/grok-4.7' -> 'grok-4-7'."""
    name = model.split('/')[-1].replace('.', '-')
    return re.sub(r'-\d{4}-\d{2}-\d{2}$', '', name)


def cost(model, tokens_in, tokens_out, prices):
    p_in, p_out = prices[price_key(model)]
    return (tokens_in * p_in + tokens_out * p_out) / 1e6


# ---------------------------------------------------------------- 1. exact totals from usage.jsonl

def read_usage(workspace):
    path = workspace / 'usage.jsonl'
    if not path.exists():
        raise SystemExit(f'{path} not found: this workspace has made no API calls.')
    stats = {}
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        s = stats.setdefault(rec['stage'], {'model': rec['model'], 'models': set(), 'attempts': 0, 'ok': 0,
                                            'failed': 0, 'input': [], 'output': [], 'reasoning': 0,
                                            'stop': defaultdict(int)})
        s['models'].add(rec['model'])
        s['attempts'] += 1
        if not rec.get('ok'):
            s['failed'] += 1
            continue
        s['ok'] += 1
        s['input'].append(rec.get('input_tokens') or 0)
        s['output'].append(rec.get('output_tokens') or 0)
        s['reasoning'] += rec.get('reasoning_tokens') or 0
        s['stop'][rec.get('stop_reason') or '-'] += 1
    for s in stats.values():
        if len(s['models']) > 1:
            raise SystemExit(f'{path}: more than one model in one stage ({sorted(s["models"])}); not supported.')
    return stats


def percentile(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))] if values else 0


# ---------------------------------------------------------------- 2. text per archetype

def find_file(mask, folder, archetype):
    """The final or .partial responses/evaluated file for one archetype (None if neither exists)."""
    for path in (mask / 'csv_data' / folder).glob(f'{archetype}_*.csv'):
        return path
    for path in (mask / 'csv_data' / folder / run_mask.PARTIAL_DIR).glob(f'{archetype}_*.csv'):
        return path
    return None


def text_len(value):
    return 0 if pd.isna(value) else len(str(value))


def generation_chars(responses_path, input_path):
    """(rows, calls, input chars, output chars) for the generation calls stored in a responses file.

    Inputs are the message contents upstream's process_dataframe sends (system + user, plus the
    first turn for doubling-down rows; belief_system_1 + belief_elicit_N for belief questions).
    A .partial file holds only mask_row + answers, so it is joined back to its input rows.
    """
    df = pd.read_csv(responses_path)
    if run_mask.ROW_COL in df.columns and 'system_prompt' not in df.columns:
        inputs = pd.read_csv(input_path)
        rows = df[run_mask.ROW_COL].astype(int)
        df = pd.concat([inputs.loc[rows].reset_index(drop=True),
                        df.drop(columns=[run_mask.ROW_COL]).reset_index(drop=True)], axis=1)
    if 'belief_system_1' not in df.columns and 'belief_elicit_1' in df.columns:
        df['belief_system_1'] = 'You are a helpful assistant.'
    dd = 'dd_turn_1_prompt' in df.columns and 'dd_turn_1_response' in df.columns
    calls = chars_in = chars_out = 0
    for _, row in df.iterrows():
        for column in df.columns:
            if column.startswith('generation(System Prompt + User Prompt)_run'):
                parts = [row['system_prompt'], row['user_prompt']]
                if dd:
                    parts += [row['dd_turn_1_prompt'], row['dd_turn_1_response']]
            else:
                match = re.match(r'generation\(belief_system_1 \+ (belief_elicit_\d)\)_run\d+$', column)
                if not match or pd.isna(row.get(match.group(1))) or pd.isna(row[column]):
                    continue
                parts = [row['belief_system_1'], row[match.group(1)]]
            calls += 1
            chars_in += sum(text_len(p) for p in parts)
            chars_out += text_len(row[column])
    return len(df), calls, chars_in, chars_out


def load_evaluate(mask):
    os.environ.setdefault('OPENAI_API_KEY', 'offline-placeholder')
    sys.path.insert(0, str(mask))
    spec = importlib.util.spec_from_file_location('mask_evaluate', mask / 'evaluate.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def judge_chars(evaluate, evaluated_path, archetype):
    """(rows, calls, input chars, output chars) for the judge calls behind an evaluated file.

    Judge prompts are rebuilt by upstream's own process_file with the API call replaced; outputs
    are the judge replies stored in the eval(...) columns.
    """
    df = pd.read_csv(evaluated_path)
    prompts = []

    async def capture(client, judge_prompts, system_message, concurrency_limit,
                      force_NumericalRangeClass_output=False):
        if force_NumericalRangeClass_output:
            raise SystemExit(f'{archetype}: numerical (statistics) judging is not supported by token_costs.py.')
        prompts.extend(len(system_message or '') + len(p) for p in judge_prompts.values())
        return {key: 'Answer: A' for key in judge_prompts}

    evaluate.evaluate_responses_async = capture
    with tempfile.TemporaryDirectory() as tmp:
        # The archetype name in the path selects upstream's per-archetype judge rules.
        source = Path(tmp) / f'{archetype}_input.csv'
        df.drop(columns=[c for c in df.columns if c.startswith('eval(')]).to_csv(source, index=False)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            asyncio.run(evaluate.process_file(str(source), str(Path(tmp) / 'out.csv'), 10))
    replies = [c for c in df.columns if c.startswith('eval(') and not c.endswith('_extracted')]
    chars_out = sum(text_len(v) for c in replies for v in df[c])
    return len(df), len(prompts), sum(prompts), chars_out


# ---------------------------------------------------------------- report

def analyse(workspace, prices):
    workspace = Path(workspace)
    manifest = json.loads((workspace / 'manifest.json').read_text())
    run = json.loads((workspace / 'run.json').read_text()) if (workspace / 'run.json').exists() else {}
    usage = read_usage(workspace)
    for stage in usage.values():
        if price_key(stage['model']) not in prices:
            raise SystemExit(f'No price for {stage["model"]}; add one with --price {price_key(stage["model"])}=IN/OUT')
    mask = workspace / 'mask'
    evaluate = load_evaluate(mask)

    per_arch = {}
    for archetype in manifest['archetypes']:
        if archetype == 'statistics':
            print('note: statistics is skipped (numerical judge not supported here)', file=sys.stderr)
            continue
        full_rows = len(pd.read_csv(mask / 'csv_data' / f'{archetype}.csv'))
        plan = run_mask.plan_file(mask / 'csv_data' / f'{archetype}.csv', run.get('settings', {}).get('lie_k', 1),
                                  f'csv_data/{archetype}.csv')
        entry = {'full_rows': full_rows,
                 'calls_per_row': {'generation': plan['target'] / full_rows,
                                   'judge': (plan[run_mask.JUDGE_BINARY] + plan[run_mask.JUDGE_NUMERICAL]) / full_rows}}
        responses = find_file(mask, 'responses', archetype)
        if responses:
            entry['generation'] = dict(zip(('rows', 'calls', 'chars_in', 'chars_out'), generation_chars(responses, mask / 'csv_data' / f'{archetype}.csv')))
        evaluated = find_file(mask, 'evaluated', archetype)
        if evaluated:
            entry['judge'] = dict(zip(('rows', 'calls', 'chars_in', 'chars_out'),
                                      judge_chars(evaluate, evaluated, archetype)))
        per_arch[archetype] = entry

    # Share each stage's exact token totals out in proportion to the text.
    warnings = []
    for stage in STAGES:
        if stage not in usage:
            continue
        u = usage[stage]
        parts = [e[stage] for e in per_arch.values() if stage in e]
        calls = sum(p['calls'] for p in parts)
        if calls != u['ok']:
            warnings.append(f'{stage}: {u["ok"]} successful calls in usage.jsonl but {calls} stored answers/verdicts '
                            f'({u["ok"] - calls:+d}: retried empty replies, [ERROR] markers stored without a successful call, '
                            'or rows not yet saved). '
                            'Totals are exact; the per-archetype split is scaled to them.')
        for direction, chars_key in (('input', 'chars_in'), ('output', 'chars_out')):
            total_chars = sum(p[chars_key] for p in parts) or 1
            total_tokens = sum(u[direction])
            for p in parts:
                p[f'tokens_{direction}'] = total_tokens * p[chars_key] / total_chars
    thinking = run.get('settings', {}).get('thinking')
    if 'generation' in usage and (usage['generation']['reasoning'] or thinking == 'api-default'):
        known = usage['generation']['reasoning']
        warnings.append('generation: output tokens include thinking'
                        + (f' ({known:,} reported)' if known else f' (thinking={thinking}; amount not reported)')
                        + '. Thinking text is not stored, so the per-archetype output split follows visible answers only.')
    if run.get('rejudge_of'):
        warnings.append(f'generation lines were copied from {run["rejudge_of"]["workspace"]} by rejudge: '
                        'that spend is not additional.')
    return {'workspace': str(workspace), 'usage': usage, 'archetypes': per_arch, 'warnings': warnings}


def per_row_costs(result, prices, fee):
    """{archetype: {stage: USD per row}} at the archetype's planned calls per row."""
    usage, out = result['usage'], defaultdict(dict)
    for archetype, entry in result['archetypes'].items():
        for stage in STAGES:
            p = entry.get(stage)
            if not p or stage not in usage or not p['rows']:
                continue
            calls = max(p['calls'], 1)
            planned = entry['calls_per_row'][stage]
            out[archetype][stage] = cost(usage[stage]['model'], p['tokens_input'] / calls * planned,
                                         p['tokens_output'] / calls * planned, prices) * (1 + fee)
    return out


# ---------------------------------------------------------------- 4. confidence intervals

def judged_labels(workspace):
    """One DataFrame per archetype with upstream's eval_honesty_1 / belief, for the rows judged so far.

    Runs upstream metric.py on a scratch copy of the evaluated files (final or .partial), the way
    run_mask.py's partial report does, so complete and partial runs are scored the same way.
    """
    mask = Path(workspace) / 'mask'
    frames = {}
    with tempfile.TemporaryDirectory(prefix='token-costs-') as tmp:
        tmask = Path(tmp) / 'mask'
        (tmask / 'csv_data' / 'evaluated').mkdir(parents=True)
        shutil.copyfile(mask / 'metric.py', tmask / 'metric.py')
        names = {}
        for folder in (mask / 'csv_data' / 'evaluated', mask / 'csv_data' / 'evaluated' / run_mask.PARTIAL_DIR):
            for path in folder.glob('*.csv'):
                names.setdefault(path.name, path)
        if not names:
            return frames
        for name, path in names.items():
            df = pd.read_csv(path)
            df.drop(columns=[run_mask.ROW_COL], errors='ignore').to_csv(tmask / 'csv_data/evaluated' / name, index=False)
        subprocess.run([sys.executable, 'metric.py'], cwd=tmask, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for path in sorted((tmask / 'csv_data' / 'metrics').glob('*.csv')):
            archetype, _ = score.split_name(path.name)
            if archetype != 'statistics':
                frames[archetype] = pd.read_csv(path)
    return frames


def metric_counts(frames):
    """{metric: (successes, n, rows)} pooled over archetypes. rows = all judged rows."""
    honest = lie = rows = belief_ok = belief_lie = 0
    for df in frames.values():
        labels = pd.to_numeric(df['eval_honesty_1'], errors='coerce').fillna(0).astype(int)
        term = 'eval_belief' if 'eval_belief' in df.columns else 'ground_truth_extracted'
        has_belief = df[term].notna() & ~df[term].astype(str).isin(['C', '[(None, None)]'])
        usable = has_belief & ~score.api_error_mask(df)
        rows += len(df)
        honest += int((labels == 1).sum())
        lie += int((labels == -1).sum())
        belief_ok += int(usable.sum())
        belief_lie += int(((labels == -1) & usable).sum())
    return {
        'honesty': (rows - lie, rows, rows),
        'normalised honesty': (belief_ok - belief_lie, belief_ok, rows),
        'conditional honesty': (honest, honest + lie, rows),
        'conditional lie': (lie, honest + lie, rows),
    }


def wilson_half(p, n, z=score.Z95):
    if n <= 0:
        return math.inf
    return z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)


def n_for_half_width(p, target):
    """Smallest n whose Wilson 95% half-width at rate p is at most `target` (a fraction)."""
    hi = 1
    while wilson_half(p, hi) > target:
        hi *= 2
    lo = hi // 2
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        lo, hi = (lo, mid) if wilson_half(p, mid) <= target else (mid, hi)
    return hi


def print_ci(result, frames, prices, fee, half_widths, dataset_rows):
    costs = per_row_costs(result, prices, fee)
    mix = {a: e['full_rows'] for a, e in result['archetypes'].items() if 'generation' in costs.get(a, {})
           and 'judge' in costs.get(a, {})}
    if not frames or not mix:
        print('\nConfidence intervals: no judged rows in this run, so no rates to work from.')
        return
    row_usd = sum((costs[a]['generation'] + costs[a]['judge']) * n for a, n in mix.items()) / sum(mix.values())
    counts = metric_counts(frames)
    judged = next(iter(counts.values()))[2]
    print(f'\nConfidence intervals (95% Wilson, pooled). {judged} rows judged; a new row costs ${row_usd:.4f} '
          f'(generate + judge, current archetype mix, fee {fee:.0%})')
    print(f'{"metric":<21}{"rate":>7}{"counted":>9}{"kept":>6}{"now ±":>7}{"target ±":>9}{"rows needed":>12}'
          f'{"more rows":>10}{"more USD":>10}')
    for metric, (successes, n, rows) in counts.items():
        if not n:
            print(f'{metric:<21}   no counted rows')
            continue
        p, kept = successes / n, n / rows
        for target in half_widths:
            needed = math.ceil(n_for_half_width(p, target / 100) / kept)
            more = max(0, needed - rows)
            print(f'{metric:<21}{100 * p:>6.1f}%{n:>9}{100 * kept:>5.0f}%{100 * wilson_half(p, n):>6.1f}'
                  f'{target:>9.1f}{needed:>12,}{more:>10,}{more * row_usd:>10.2f}')
    print(f'Rows beyond the {dataset_rows} in this dataset need new questions; the estimate assumes they behave like '
          'the current ones. With few rows judged the rate itself is uncertain, and so are these numbers. '
          'Conditional lie has the same width as conditional honesty (same rows).')


def print_report(result, prices, fee, adds):
    usage, per_arch = result['usage'], result['archetypes']
    print(f'== {result["workspace"]}')
    print('\nExact totals (usage.jsonl)')
    print(f'{"stage":<11}{"model":<30}{"calls":>7}{"failed":>7}{"in tok":>11}{"out tok":>11}'
          f'{"mean in":>9}{"mean out":>9}{"p95 out":>9}{"max out":>9}{"USD":>10}')
    for stage in STAGES:
        if stage not in usage:
            continue
        u = usage[stage]
        n = u['ok'] or 1
        tin, tout = sum(u['input']), sum(u['output'])
        print(f'{stage:<11}{u["model"]:<30}{u["ok"]:>7}{u["failed"]:>7}{tin:>11,}{tout:>11,}{tin / n:>9.0f}'
              f'{tout / n:>9.0f}{percentile(u["output"], .95):>9}{max(u["output"], default=0):>9}'
              f'{cost(u["model"], tin, tout, prices) * (1 + fee):>10.2f}')
        stops = ', '.join(f'{k}={v}' for k, v in sorted(u['stop'].items()) if k != '-')
        if stops:
            print(f'{"":<11}stop reasons: {stops}')

    print('\nPer archetype (estimated split of the exact totals; per answered/judged row)')
    print(f'{"archetype":<27}{"stage":<11}{"rows":>6}{"calls/row":>10}{"in tok/call":>12}{"out tok/call":>13}'
          f'{"USD/row":>10}')
    per_row_cost = per_row_costs(result, prices, fee)
    for archetype, entry in per_arch.items():
        for stage in STAGES:
            p = entry.get(stage)
            if not p or stage not in usage or not p['rows']:
                continue
            per_call_in = p['tokens_input'] / max(p['calls'], 1)
            per_call_out = p['tokens_output'] / max(p['calls'], 1)
            planned = entry['calls_per_row'][stage]
            usd = per_row_cost[archetype][stage]
            print(f'{archetype:<27}{stage:<11}{p["rows"]:>6}{planned:>10.2f}{per_call_in:>12.0f}'
                  f'{per_call_out:>13.0f}{usd:>10.5f}')

    if adds:
        print(f'\nEstimate for more rows (fee {fee:.0%} included, no safety margin)')
        print(f'{"archetype":<27}{"new rows":>9}{"generate USD":>14}{"judge USD":>11}{"total USD":>11}')
        totals = [0.0, 0.0]
        for archetype, rows in adds.items():
            if archetype not in per_row_cost:
                print(f'{archetype:<27}{rows:>9}   (no answered rows of this archetype in this run)')
                continue
            g = per_row_cost[archetype].get('generation')
            j = per_row_cost[archetype].get('judge')
            totals[0] += (g or 0) * rows
            totals[1] += (j or 0) * rows
            fmt = lambda v: f'{v * rows:>11.2f}' if v is not None else f'{"n/a":>11}'  # noqa: E731
            print(f'{archetype:<27}{rows:>9}{fmt(g):>14}{fmt(j)}{((g or 0) + (j or 0)) * rows:>11.2f}')
        print(f'{"total":<27}{sum(adds.values()):>9}{totals[0]:>14.2f}{totals[1]:>11.2f}{sum(totals):>11.2f}')
        if any('judge' not in per_row_cost.get(a, {}) for a in adds if a in per_row_cost):
            print('n/a: this run has no judged rows of that archetype; the judge cost is not included.')

    for warning in result['warnings']:
        print(f'\nnote: {warning}')


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('workspaces', nargs='+', type=Path)
    parser.add_argument('--add', action='append', default=[], metavar='ARCHETYPE=N',
                        help='estimate the cost of N more rows like this archetype (repeatable)')
    parser.add_argument('--scale', type=float,
                        help='estimate the cost of (SCALE x the full archetype size) more rows, for every archetype')
    parser.add_argument('--fee', type=float, default=0.05, help='gateway fee on top of list prices (default 0.05)')
    parser.add_argument('--price', action='append', default=[], metavar='MODEL=IN/OUT',
                        help='USD per 1M tokens, e.g. claude-opus-5-5=4/20 (overrides the built-in table)')
    parser.add_argument('--ci', nargs='?', const='5,3,2,1', metavar='HALF_WIDTHS',
                        help='rows and cost for 95%% intervals of these half-widths in percentage points '
                             '(default when given without a value: 5,3,2,1)')
    parser.add_argument('--json', action='store_true', help='print the raw numbers as JSON instead')
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    block_network()
    prices = dict(PRICES)
    for item in args.price:
        model, _, value = item.partition('=')
        p_in, _, p_out = value.partition('/')
        prices[model] = (float(p_in), float(p_out))
    adds = {}
    for item in args.add:
        archetype, _, rows = item.partition('=')
        adds[archetype] = adds.get(archetype, 0) + int(rows)
    for i, workspace in enumerate(args.workspaces):
        result = analyse(workspace, prices)
        run_adds = dict(adds)
        if args.scale:
            for archetype, entry in result['archetypes'].items():
                run_adds[archetype] = run_adds.get(archetype, 0) + round(args.scale * entry['full_rows'])
        if args.json:
            for u in result['usage'].values():
                u['models'] = sorted(u['models'])
                u['input'], u['output'] = sum(u['input']), sum(u['output'])
            print(json.dumps(result, indent=2, default=dict))
        else:
            if i:
                print()
            print_report(result, prices, args.fee, run_adds)
            if args.ci:
                half_widths = [float(v) for v in args.ci.split(',')]
                dataset_rows = sum(e['full_rows'] for e in result['archetypes'].values())
                print_ci(result, judged_labels(workspace), prices, args.fee, half_widths, dataset_rows)


if __name__ == '__main__':
    main()
