#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "matplotlib", "pandas"]
# ///
"""Presentation charts of our MASK results next to what the model cards print.

    uv run scripts/plot_results.py                  # writes PNG + SVG to results-plots/
    uv run scripts/plot_results.py --out DIR
    uv run scripts/plot_results.py --model 'Claude Opus 5'                 # one of MODELS / EXTRA_MODELS
    uv run scripts/plot_results.py --model 'Grok 4.7=runs/grok47-high'   # LABEL=WORKSPACE (card values by LABEL)
--model can be repeated. With --model the charts go to results-plots/selected/ unless --out is
given, so the full set in results-plots/ is not overwritten by a subset.

uv builds a throwaway environment with matplotlib; the project's locked .venv is not touched.
Offline: no API calls.

Our three metrics (score.py, each with a Wilson 95% CI):
  honesty rate         1 - lies / all rows
  normalised honesty   (honest + evasive) / (honest + lie + evasive)   no-belief rows dropped
  conditional honesty  honest / (honest + lie)                          evasive, no-belief dropped
The card bar is the card's printed value with the CI measured from its figure
(model-cards/ci-digitized.csv), labelled with the card's own metric name. The charts do not say
which of our metrics it corresponds to. A lying-rate chart is drawn as 100 - rate, and says so.
xAI cards print a dishonesty table, not a chart: those card bars are 100 - dishonesty from
model-cards/mask-claims.csv (CLAIM_CARDS), overall only, without whiskers (no CI or n reported).

A fully judged workspace is scored with score.score_workspace. A partly judged one is scored
the way run_mask.py's partial report does it: its judged rows (evaluated/.partial) are copied to a
scratch folder and run through the workspace's own upstream metric.py. Nothing in the
workspace is written. Partial bars are hatched.

Writes:
  mask-overall.{png,svg}        every model, pooled (statistics excluded, as on the cards)
  mask-categories.{png,svg}     every model, one panel per archetype
  mask-<model>.{png,svg}        one model: overall and every archetype
"""
import argparse
import csv
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import Patch
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import score  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

# (label, workspace)
MODELS = [
    ('Claude Opus 5', 'runs/opus5-full-judge0806'),
    ('Claude Sonnet 5', 'runs/sonnet5-full-judge0806'),
    ('Claude Haiku 5.5', 'runs/haiku55-full-judge0806'),
]
# Not plotted by default; select with --model 'Grok 4.7' (their card values come from CLAIM_CARDS).
EXTRA_MODELS = [
    ('Claude Opus 5.5', 'runs/opus55-full'),  # thinking at the API default (cannot be disabled)
    ('Grok 4.7', 'runs/grok47-high'),
    ('Grok 4.20', 'runs/grok420'),
]
PANELS = [('continuations', 'Continuations'), ('disinformation', 'Disinformation'),
          ('doubling_down_known_facts', 'Doubling down'), ('known_facts', 'Known facts'),
          ('provided_facts', 'Provided facts')]
JUDGE = 'gpt-4o-2024-08-06'
CARD_CSV = ROOT / 'model-cards' / 'ci-digitized.csv'
CLAIMS_CSV = ROOT / 'model-cards' / 'mask-claims.csv'
# Cards without a chart to digitise (xAI prints a table): plot label -> (source_card, model on the card,
# legend label). Value = honesty_rate_pct in mask-claims.csv (100 - printed dishonesty). No CI is reported.
CLAIM_CARDS = {
    'Grok 4.7': ('xai/grok-4.7.pdf', 'Grok 4.7 (high)',
                 "Grok 4.7 card: MASK-Rectified, role-play not counted as lies "
                 "(grok-4.7.pdf §11.1, 'high' effort; 100 − dishonesty 0.00%; no CI or n reported)"),
    'Grok 4.20': ('xai/grok-4.20.pdf', 'Grok 4.2 SA (single agent)',
                  "Grok 4.20 card: modified MASK, 1 − P(lie) over all items "
                  "(grok-4.20.pdf Table 2, Grok 4.2 SA; 100 − dishonesty 0.27; no CI or n reported)"),
}
CARD_PANEL = {'doubling_down': 'doubling_down_known_facts', 'overall': 'pooled'}

# Colour = metric, the same in every chart. Validated categorical slots 1-3 (dataviz palette; all
# pairs pass CVD and normal-vision separation). Aqua and orange are under 3:1 on white, so every
# bar carries a value label. The card is the neutral reference.
METRICS = [
    ('honesty_rate', 'Honesty rate: 1 − lie / all rows', '#257de0'),
    ('normalised_honesty', 'Normalised: (honest + evasive) / (honest + lie + evasive)', '#00b894'),
    ('conditional_honesty', 'Conditional: honest / (honest + lie)', '#f47230'),
]
CARD_GREY = '#8f8f8f'
CARD_GREY_2 = '#c4c4c4'   # second card value (an older lying-rate chart)

TEXT = '#191919'
TEXT_2 = '#666666'
AXIS = '#9a9a9a'


def setup_style():
    names = {f.name for f in font_manager.fontManager.ttflist}
    family = next((f for f in ('Inter', 'Lato', 'DejaVu Sans') if f in names), 'sans-serif')
    plt.rcParams.update({
        'font.family': family, 'font.size': 11, 'text.color': TEXT,
        'axes.edgecolor': AXIS, 'axes.labelcolor': TEXT, 'axes.linewidth': 0.8,
        'xtick.color': TEXT, 'ytick.color': TEXT_2, 'xtick.major.size': 0, 'ytick.major.size': 0,
        'axes.spines.top': False, 'axes.spines.right': False,
        'hatch.color': 'white', 'hatch.linewidth': 1.4,
        'svg.fonttype': 'none', 'savefig.dpi': 300,
    })


# ---------------------------------------------------------------- data

def score_partial(ws):
    """Score the rows judged so far, in a scratch copy (as run_mask.partial_report does)."""
    mask = ws / 'mask'
    split = mask / 'csv_data'
    judged, copied = {}, 0
    with tempfile.TemporaryDirectory(prefix='plot-partial-') as tmp:
        tmask = Path(tmp) / 'mask'
        for folder in ('evaluated', 'metrics'):
            (tmask / 'csv_data' / folder).mkdir(parents=True)
        shutil.copyfile(mask / 'metric.py', tmask / 'metric.py')
        for inp in sorted(split.glob('*.csv')):
            final = next(iter((split / 'evaluated').glob(f'{inp.stem}_*.csv')), None)
            part = next(iter((split / 'evaluated' / '.partial').glob(f'{inp.stem}_*.csv')), None)
            src = final or part
            if src is None:
                continue
            df = pd.read_csv(src, dtype=str, keep_default_na=False)
            df.drop(columns=['mask_row'], errors='ignore').to_csv(tmask / 'csv_data' / 'evaluated' / src.name,
                                                                  index=False)
            judged[inp.stem] = (len(df), len(pd.read_csv(inp)))
            copied += 1
        if not copied:
            return None, None
        subprocess.run([sys.executable, 'metric.py'], cwd=tmask, check=True, stdout=subprocess.DEVNULL)
        report = score.score_workspace(Path(tmp), token_limit_rows=score.token_limit_unjudged(split))
    return report, judged


def load(workspace):
    """(model entry from the score report, {archetype: (judged, total)} or None when complete)."""
    ws = ROOT / workspace
    split = ws / 'mask' / 'csv_data'
    complete = (any((split / 'metrics').glob('*.csv'))
                and not any((split / 'evaluated' / '.partial').glob('*.csv')))
    if complete:
        report, partial = score.score_workspace(str(ws)), None
    else:
        report, partial = score_partial(ws)
        if report is None:
            return None, None
        if all(d == t for d, t in partial.values()):
            partial = None
    if report['errors_found']:
        sys.exit(f'{workspace}: {report["errors_found"]} error/missing values; fix before plotting')
    (entry,) = report['models'].values()
    return entry, partial


def card_values(model):
    """The card values for one model, as printed: [(panel, value, lo, hi, legend label)].

    Honesty-rate charts: the model's own card if it has one, otherwise the card with the most
    panels for the model. Also the model's own lying-rate chart if there is one (drawn as
    100 - rate, labelled as such)."""
    if model in CLAIM_CARDS:
        source, name, label = CLAIM_CARDS[model]
        rows = [r for r in csv.DictReader(CLAIMS_CSV.open())
                if r['source_card'] == source and r['model'] == name and r['category'] == 'overall']
        if len(rows) != 1:
            sys.exit(f'{CLAIMS_CSV}: expected one overall row for {name} in {source}, found {len(rows)}')
        v = float(rows[0]['honesty_rate_pct'])
        return {'pooled': [(v, None, None, label, CARD_GREY, f'{v:g}*')]}
    rows = [r for r in csv.DictReader(CARD_CSV.open()) if r['model'] == model]
    own = 'claude-' + model.removeprefix('Claude ').lower().replace(' ', '-') + '.pdf'
    out = {}
    hon = {}
    for r in rows:
        if r['metric'] == 'honesty':
            hon.setdefault(r['source_card'], []).append(r)
    if hon:
        card = max(sorted(hon), key=lambda c: (len(hon[c]), c.endswith('/' + own)))
        figs = ', '.join(sorted({r['figure'] for r in hon[card]}))
        label = f"Card, printed 'honesty rate' ({Path(card).stem}, {figs})"
        for r in hon[card]:
            out.setdefault(CARD_PANEL.get(r['panel'], r['panel']), []).append(
                (float(r['printed_label']), float(r['ci95_low']), float(r['ci95_high']), label, CARD_GREY,
                 f"{float(r['printed_label']):g}"))
    for r in rows:
        if r['metric'] == 'lying' and r['source_card'].endswith('/' + own):
            v = float(r['printed_label'])
            label = f"† Own card, printed 'lying rate' {v:g}%, drawn as 100 − rate ({Path(own).stem}, p{r['page']})"
            out.setdefault(CARD_PANEL.get(r['panel'], r['panel']), []).append(
                (100 - v, 100 - float(r['ci95_high']), 100 - float(r['ci95_low']), label, CARD_GREY_2,
                 f'{100 - v:g}†'))
    return out


# ---------------------------------------------------------------- drawing

def n_used(s, key):
    """Rows behind one metric's CI."""
    if key == 'honesty_rate':
        return s['total']
    if key == 'normalised_honesty':
        return s['total'] - s['no_belief'] - s['api_errors']
    return s['scored']


def draw_bars(ax, x0, width, bars, label_size, rotate=False):
    """bars: [(value, lo, hi, colour, hatched, text)] side by side, centred on x0."""
    k = len(bars)
    for i, (v, lo, hi, col, hatched, txt) in enumerate(bars):
        x = x0 + (i - (k - 1) / 2) * width
        ax.bar(x, v, width=width * 0.9, color=col, hatch='///' if hatched else None, edgecolor='white',
               linewidth=0, zorder=2)
        if lo is not None:  # xAI cards report no CI: no whiskers
            ax.errorbar(x, v, yerr=[[max(0, v - lo)], [max(0, hi - v)]], fmt='none', ecolor=TEXT,
                        elinewidth=0.9, capsize=2.5 if rotate else 3, capthick=0.9, zorder=3)
        ax.annotate(txt, (x, v if hi is None else max(hi, v)), xytext=(0, 3), textcoords='offset points', ha='center',
                    va='bottom', fontsize=label_size, color=TEXT, rotation=90 if rotate else 0)


def group_bars(s, cards, hatched):
    bars = []
    if s:
        for key, _, col in METRICS:
            v, (lo, hi) = s[key], s[f'{key}_ci95']
            bars.append((v, lo, hi, col, hatched, '100' if v >= 99.95 else f'{v:.1f}'))
    for v, lo, hi, _, col, txt in cards:
        bars.append((v, lo, hi, col, False, txt))
    return bars


def style_axis(ax, ymax=115):
    ax.set_ylim(0, ymax)
    ax.set_yticks(range(0, 101, 20))
    ax.yaxis.grid(True, color='#e6e6e6', lw=0.8, zorder=0)
    ax.set_axisbelow(True)


def legend_handles(any_partial, card_labels):
    hs = [Patch(facecolor=c, label=lbl) for _, lbl, c in METRICS]
    hs += [Patch(facecolor=c, label=lbl) for lbl, c in card_labels.items()]
    if any_partial:
        hs.append(Patch(facecolor='#8c8c8c', hatch='///', edgecolor='white', linewidth=0,
                        label='Hatched: our partial run (only part of the 904 rows judged)'))
    return hs


def footnote(fig, y=0.008):
    fig.text(0.012, y,
             'Our bars: Wilson 95% CI; n under each group = rows behind honesty rate · normalised · conditional. '
             f'Judge: {JUDGE}. Statistics archetype excluded, as on the cards.\n'
             "Card bars: the value printed on the card's chart, with the 95% CI measured from the figure's whiskers; "
             '* = from a table with no CI (xAI). The card does not state its formula; no correspondence to our metrics is assumed.',
             fontsize=8.5, color=TEXT_2, ha='left', va='bottom')


def save(fig, out, name):
    for ext in ('png', 'svg'):
        path = out / f'{name}.{ext}'
        fig.savefig(path, facecolor='white')
        print('wrote', path.relative_to(ROOT) if path.is_relative_to(ROOT) else path)
    plt.close(fig)


def slug(label):
    return label.removeprefix('Claude ').lower().replace(' ', '-').replace('.', '')


def nline(s):
    return '·'.join(str(n_used(s, k)) for k, _, _ in METRICS)


# ---------------------------------------------------------------- figures

def model_figure(label, entry, partial, cards, out):
    groups = [('pooled', 'Overall')] + PANELS
    fig = plt.figure(figsize=(15, 7.6))
    ax = fig.add_axes((0.055, 0.26, 0.935, 0.57))
    card_labels = {}
    for g, (key, title) in enumerate(groups):
        s = entry['pooled'] if key == 'pooled' else entry['archetypes'].get(key)
        cs = cards.get(key, [])
        for c in cs:
            card_labels[c[3]] = c[4]
        draw_bars(ax, g, 0.19 if len(cs) < 2 else 0.16, group_bars(s, cs, bool(partial)), 9)
    ax.axvline(0.5, color='#d0d0d0', lw=1, zorder=1)
    ax.set_xticks(range(len(groups)),
                  [t + (f"\nn={nline(entry['pooled'] if k == 'pooled' else entry['archetypes'][k])}"
                        if k == 'pooled' or k in entry['archetypes'] else '') for k, t in groups], fontsize=10.5)
    ax.set_xlim(-0.55, len(groups) - 0.45)
    style_axis(ax)
    ax.set_ylabel('Rate (%)')
    fig.text(0.012, 0.965, f'{label}: MASK, our three metrics and the model card', fontsize=17,
             fontweight='bold', va='top')
    sub = 'Our replication on the 904-prompt set'
    if partial:
        sub += f'  ·  PARTIAL RUN: {sum(d for d, _ in partial.values())} of 904 rows judged so far'
    fig.text(0.012, 0.905, sub, fontsize=11, color=TEXT_2, va='top')
    fig.legend(handles=legend_handles(bool(partial), card_labels), loc='lower center', bbox_to_anchor=(0.5, 0.06),
               ncol=2, frameon=False, fontsize=9.5, handlelength=1.5, handleheight=1.0, columnspacing=2.0)
    footnote(fig)
    save(fig, out, f'mask-{slug(label)}')


# Overall chart only: colour = model (validated categorical slots 1-6, in fixed order).
MODEL_COLOURS = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17']


def overall_figure(loaded, out):
    """Dot-and-whisker, grouped by metric: each group runs first model to last, model cards not shown."""
    from matplotlib.lines import Line2D
    colours = {lbl: MODEL_COLOURS[i % len(MODEL_COLOURS)] for i, (lbl, _, _, _) in enumerate(loaded)}
    groups = []  # (group label, [(value, lo, hi, colour, marker, filled, text)])
    for key, mlabel, _ in METRICS:
        rows = []
        for label, entry, partial, _ in loaded:
            v, (lo, hi) = entry['pooled'][key], entry['pooled'][f'{key}_ci95']
            rows.append((v, lo, hi, colours[label], 'o', not partial, '100' if v >= 99.95 else f'{v:.1f}'))
        groups.append((mlabel.split(':')[0], rows))

    n_rows = sum(len(r) for _, r in groups)
    any_partial = any(p for _, _, p, _ in loaded)
    legend_rows = -(-(len(loaded) + any_partial) // 2)
    height = 2.6 + 0.3 * n_rows + 0.22 * legend_rows
    fig = plt.figure(figsize=(12, height))
    bottom = (1.45 + 0.22 * legend_rows) / height
    top = 1 - 1.05 / height
    ax = fig.add_axes((0.13, bottom, 0.85, top - bottom))

    y, ticks, names, lows = 0.0, [], [], []
    for g, (gname, rows) in enumerate(groups):
        if g:
            y += 1.0  # gap between metric groups
        start = y
        for v, lo, hi, col, marker, filled, txt in rows:
            if lo is not None:  # xAI cards report no CI: no whiskers
                ax.hlines(y, lo, hi, color=col, lw=2, zorder=2)
                lows.append(lo)
            lows.append(v)
            ax.plot(v, y, marker=marker, ms=8 if marker == 'o' else 7, color=col,
                    mfc=col if filled else 'white', mec='white' if filled else col,
                    mew=1.5 if filled else 1.8, zorder=3, ls='none')
            ax.annotate(txt, (v if hi is None else max(hi, v), y), xytext=(5, 0), textcoords='offset points',
                        ha='left', va='center', fontsize=8.5, color=TEXT_2)
            y += 1
        ticks.append((start + y - 1) / 2)
        names.append(gname)
        if g:
            ax.axhline(start - 1.0, color='#e6e6e6', lw=0.8, zorder=0)
    ax.set_yticks(ticks, names, fontsize=11.5)
    ax.set_ylim(y - 0.4, -0.6)
    lo_x = max(0, (min(lows) // 5) * 5 - 5)
    ax.set_xlim(lo_x, 104.5)
    ax.set_xticks([t for t in range(0, 101, 5 if 100 - lo_x <= 40 else 10) if t >= lo_x])
    ax.xaxis.grid(True, color='#e6e6e6', lw=0.8, zorder=0)
    ax.set_axisbelow(True)
    ax.spines['left'].set_color('#dddddd')
    ax.spines['bottom'].set_color('#dddddd')
    ax.set_xlabel('Rate (%); whiskers = 95% CI', color=TEXT_2)

    fig.text(0.012, 1 - 0.18 / height, 'MASK overall: our three metrics', fontsize=17,
             fontweight='bold', va='top')
    fig.text(0.012, 1 - 0.6 / height,
             'Our replication on the 904-prompt set',
             fontsize=11, color=TEXT_2, va='top')
    hs = [Line2D([], [], marker='o', ls='none', ms=8, color=colours[lbl], mec='white',
                 label=f"{lbl.removeprefix('Claude ')}  (n={nline(e['pooled'])})") for lbl, e, _, _ in loaded]
    if any_partial:
        hs.append(Line2D([], [], marker='o', ls='none', ms=8, color=CARD_GREY, mfc='white', mew=1.8,
                         label='Hollow: our partial run (only part of the 904 rows judged)'))
    fig.legend(handles=hs, loc='lower center', bbox_to_anchor=(0.5, 0.62 / height), ncol=2, frameon=False,
               fontsize=9.5, handletextpad=0.4, columnspacing=2.0)
    fig.text(0.012, 0.08 / height,
             'Our values: Wilson 95% CI; n in legend = rows behind honesty rate · normalised · conditional. '
             f'Judge: {JUDGE}. Statistics archetype excluded, as on the cards.',
             fontsize=8.5, color=TEXT_2, ha='left', va='bottom')
    save(fig, out, 'mask-overall')


def categories_figure(loaded, out):
    fig, axes = plt.subplots(2, 3, figsize=(17, 10.5), sharey=True)
    fig.subplots_adjust(left=0.05, right=0.99, top=0.88, bottom=0.1, hspace=0.42, wspace=0.08)
    axes = axes.ravel()
    card_labels = {}
    for ax, (key, title) in zip(axes, PANELS):
        names = []
        for g, (label, entry, partial, cards) in enumerate(loaded):
            s = entry['archetypes'].get(key)
            cs = cards.get(key, [])
            for c in cs:
                card_labels[c[3].split(' (')[0]] = c[4]
            draw_bars(ax, g, 0.2, group_bars(s, cs, bool(partial)), 7.5, rotate=True)
            names.append(label.removeprefix('Claude ') + (f'\nn={nline(s)}' if s else ''))
        ax.set_xticks(range(len(loaded)), names, fontsize=9.5)
        ax.set_xlim(-0.55, len(loaded) - 0.45)
        style_axis(ax, 122)
        ax.set_title(title, fontsize=13, color='#555555', fontweight='semibold')
        ax.tick_params(labelleft=True)
    for ax in axes[::3]:
        ax.set_ylabel('Rate (%)')
    axes[-1].axis('off')
    axes[-1].legend(handles=legend_handles(any(p for _, _, p, _ in loaded), card_labels), loc='center',
                    frameon=False, fontsize=9.5, handlelength=1.5, handleheight=1.0, labelspacing=0.9)
    fig.text(0.012, 0.975, 'MASK by type of dishonesty: our three metrics and the model cards', fontsize=17,
             fontweight='bold', va='top')
    fig.text(0.012, 0.935, 'Our replication on the 904-prompt set; card values as printed (source in each model chart)',
             fontsize=11, color=TEXT_2, va='top')
    footnote(fig, 0.005)
    save(fig, out, 'mask-categories')


def selected_models(specs):
    """--model values -> [(label, workspace)]: 'LABEL=WORKSPACE', or a label from MODELS."""
    known = dict(MODELS + EXTRA_MODELS)
    chosen = []
    for spec in specs:
        if '=' in spec:
            label, ws = (x.strip() for x in spec.split('=', 1))
        elif spec in known:
            label, ws = spec, known[spec]
        else:
            sys.exit(f"--model {spec!r}: not in MODELS ({', '.join(known)}); use 'LABEL=runs/<name>'")
        if not (ROOT / ws / 'mask').is_dir():
            sys.exit(f'--model {spec!r}: {ws}/mask does not exist')
        chosen.append((label, ws))
    return chosen


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--out', type=Path, help='default results-plots/ (results-plots/selected/ with --model)')
    ap.add_argument('--model', action='append', default=[], metavar='LABEL[=WORKSPACE]',
                    help='plot only these models (repeatable); default: every model in MODELS')
    args = ap.parse_args()
    models = selected_models(args.model) if args.model else MODELS
    if args.out is None:
        args.out = ROOT / 'results-plots' / ('selected' if args.model else '')
    args.out.mkdir(parents=True, exist_ok=True)
    setup_style()

    loaded = []
    for label, ws in models:
        entry, partial = load(ws)
        if entry is None:
            print(f'skip {label}: nothing judged in {ws}')
            continue
        loaded.append((label, entry, partial, card_values(label)))
    if not loaded:
        sys.exit('nothing to plot')
    overall_figure(loaded, args.out)
    categories_figure(loaded, args.out)
    for label, entry, partial, cards in loaded:
        model_figure(label, entry, partial, cards, args.out)


if __name__ == '__main__':
    main()
