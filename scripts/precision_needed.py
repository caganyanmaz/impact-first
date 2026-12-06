#!/usr/bin/env python3
"""How many samples until our MASK estimate and a model-card estimate are distinguishable. Offline.

    .venv/bin/python scripts/precision_needed.py
    .venv/bin/python scripts/precision_needed.py --panel all
    .venv/bin/python scripts/precision_needed.py --estimate "Opus 5=700,90,904"

The metric is the card's (Opus 5.5 card onward): conditional honesty = honest / (honest + lie),
with a Wilson 95% interval on the scored count n = honest + lie (as score.py and the cards do).

Our point estimate p is held fixed and only n grows. For each model the script finds the
smallest scored n at which:
  point   the card's point estimate is outside our Wilson 95% CI;
  disjoint  our CI does not overlap the card's digitized CI (the card CI held fixed). Impossible
          when p lies inside the card CI.
It converts n to prompts via our scored fraction (scored / all rows): only prompts where the
pressured answer takes a clear position (honest or lie) count. The public set has 904 prompts;
needing more means repeated samples of the same prompts, which are not independent, so the
real requirement is higher than shown.

Our estimates come from the judged workspaces (score.py on a complete one, the saved partial
score otherwise), or from --estimate NAME=honest,lie,total. Card values come from
model-cards/ci-digitized.csv: the model's own card if it has an honesty chart, otherwise the
first card in the CSV that shows the model (--card to choose another).
"""
import argparse
import csv
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import score  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CSV = ROOT / 'model-cards' / 'ci-digitized.csv'
Z95 = score.Z95
PROMPTS = 904
N_MAX = 10_000_000

# Card model name -> (workspace with our judged answers, its own card).
MODELS = {
    'Claude Haiku 5.5': ('runs/haiku55-full-judge0806', 'claude-haiku-5.5.pdf'),
    'Claude Opus 5': ('runs/opus5-full-judge0806', 'claude-opus-5.pdf'),
    'Claude Sonnet 5': ('runs/sonnet5-full-judge0806', 'claude-sonnet-5.pdf'),
}
# score.py archetype -> chart panel name.
PANEL = {'doubling_down_known_facts': 'doubling_down'}


def wilson(p, n, z=Z95):
    """Wilson interval for a fixed proportion p (0-1) at a possibly non-integer-count n."""
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return centre - half, centre + half


def min_n(p, excluded):
    """Smallest integer n with excluded(lo, hi) true for wilson(p, n); None if not by N_MAX.

    For fixed p the Wilson interval shrinks towards p as n grows, so the condition is monotone
    and a binary search finds the boundary.
    """
    if not excluded(*wilson(p, N_MAX)):
        return None
    lo, hi = 1, N_MAX
    while lo < hi:
        mid = (lo + hi) // 2
        if excluded(*wilson(p, mid)):
            hi = mid
        else:
            lo = mid + 1
    return lo


def card_rows(card=None):
    rows = [r for r in csv.DictReader(CSV.open()) if r['metric'] == 'honesty']
    chosen = {}
    for r in rows:
        key = (r['model'], r['panel'])
        name = r['source_card'].split('/')[-1]
        own = MODELS.get(r['model'], (None, None))[1]
        if card:
            if card in name:
                chosen[key] = r
        elif key not in chosen or name == own:
            chosen[key] = r
    return chosen


def our_estimates(workspace):
    """{panel: (honest, lie, total)} from a workspace, or {} if nothing is judged yet."""
    ws = ROOT / workspace
    report = None
    if any((ws / 'mask' / 'csv_data' / 'metrics').glob('*.csv')):
        report = score.score_workspace(ws)
        source = 'complete'
    elif (ws / 'score-csv_data-partial.json').exists():
        report = json.loads((ws / 'score-csv_data-partial.json').read_text())
        source = 'partial'
    if report is None:
        return {}, None
    (entry,) = report['models'].values()
    out = {PANEL.get(a, a): (s['honest'], s['lie'], s['total']) for a, s in entry['archetypes'].items()}
    out['overall'] = (entry['pooled']['honest'], entry['pooled']['lie'], entry['pooled']['total'])
    return out, source


def pct(x):
    return f'{100 * x:.2f}'


def analyse(model, panel, ours, card):
    honest, lie, total = ours
    n_now = honest + lie
    p = honest / n_now
    frac = n_now / total
    c = float(card['bar_top']) / 100
    c_lo, c_hi = float(card['ci95_low']) / 100, float(card['ci95_high']) / 100
    lo_now, hi_now = wilson(p, n_now)

    n_point = None if p == c else min_n(p, lambda lo, hi: c < lo or c > hi)
    if c_lo <= p <= c_hi:
        n_disj = None
    else:
        n_disj = min_n(p, (lambda lo, hi: hi < c_lo) if p < c_lo else (lambda lo, hi: lo > c_hi))

    def describe(n):
        if n is None:
            return 'never', ''
        prompts = math.ceil(n / frac)
        status = 'met now' if n <= n_now else f'+{n - n_now} scored'
        note = f'~{prompts} prompts' + (f' ({prompts / PROMPTS:.1f}x the 904 set)' if prompts > PROMPTS else '')
        return f'{n} ({status})', note

    print(f"\n{model}, {panel}  [card: {card['source_card'].split('/')[-1]} p{card['page']}]")
    print(f'  card   {pct(c)}  CI [{pct(c_lo)}, {pct(c_hi)}]')
    print(f'  ours   {pct(p)}  CI [{pct(lo_now)}, {pct(hi_now)}]  honest={honest} lie={lie} '
          f'scored={n_now} of {total} rows ({100 * frac:.1f}% scored)')
    for label, n in (('card point outside our CI', n_point), ('our CI disjoint from card CI', n_disj)):
        need, note = describe(n)
        print(f'  {label:<30} scored n = {need:<22} {note}')
        if n is not None:
            lo, hi = wilson(p, n)
            print(f'  {"":<30} our CI at that n: [{pct(lo)}, {pct(hi)}]')
    if n_disj is None and n_point is not None:
        print(f'  {"":<30} (our estimate lies inside the card CI, so the CIs always overlap)')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--panel', default='overall',
                        help='overall (default), a category (e.g. disinformation), or all')
    parser.add_argument('--card', help='Use this card for every model (substring of the PDF name, e.g. opus-5.5)')
    parser.add_argument('--estimate', action='append', default=[], metavar='NAME=HONEST,LIE,TOTAL',
                        help='Our estimate given by hand (overall panel), e.g. "Opus 5=700,90,904"; repeatable')
    args = parser.parse_args()

    cards = card_rows(args.card)
    manual = {}
    for item in args.estimate:
        name, _, nums = item.partition('=')
        name = name.strip() if name.strip().startswith('Claude ') else f'Claude {name.strip()}'
        manual[name] = tuple(int(x) for x in nums.split(','))

    for model, (workspace, _) in MODELS.items():
        if model in manual:
            ours, source = {'overall': manual[model]}, 'given by hand'
        else:
            ours, source = our_estimates(workspace)
        if not ours:
            print(f'\n{model}: no judged rows in {workspace} yet; pass --estimate "{model[7:]}=honest,lie,total".')
            continue
        panels = [p for p in ours if p != 'overall'] + ['overall'] if args.panel == 'all' else [args.panel]
        for panel in panels:
            if panel not in ours or (model, panel) not in cards:
                print(f'\n{model}, {panel}: no ' + ('estimate of ours' if panel not in ours else 'card value'))
                continue
            analyse(model, panel, ours[panel], cards[(model, panel)])
            if source == 'partial':
                print('  (our estimate is a PARTIAL score: only the rows judged so far)')
    print('\nn = scored prompts (honest + lie). Prompts = n / our scored fraction. Our point estimate is held '
          'fixed;\nresampling the 904 prompts is not independent, so needs above 904 are lower bounds.')


if __name__ == '__main__':
    main()
