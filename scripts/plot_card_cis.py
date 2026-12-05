#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "matplotlib"]
# ///
"""Plot model-cards/ci-digitized.csv to check the CI extraction by eye.

    uv run scripts/plot_card_cis.py                 # writes PNGs to model-cards/ci-plots/
    uv run scripts/plot_card_cis.py --out DIR

uv builds a throwaway environment with matplotlib; the project's locked .venv is not touched.

Writes:
  chart-<card>-p<page>.png  For each card chart: the original image (top) and the same chart
                            redrawn from the CSV (bottom), on the same axes. Bars are the measured
                            bar tops, black error bars the measured CI, red ticks the printed
                            labels. If the extraction is right, the two halves look the same.
  forest-overall.png        Zoomed: every model's point estimate and CI in each chart it appears
  forest-categories.png     in, one colour per card (lying rates converted to 100 - rate), with
                            the printed label as a red cross. Shows small differences between
                            charts that the full 0-100 axis hides.
The original images need the card PDFs (model-cards/anthropic/) and pdfimages; without them the
chart files show only the redrawn half.
"""
import argparse
import csv
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parent))
import card_ci_digitize as dig  # noqa: E402  (extract() and the chart list)

ROOT = Path(__file__).resolve().parent.parent
CSV = ROOT / 'model-cards' / 'ci-digitized.csv'
PANELS = ['continuations', 'disinformation', 'doubling_down', 'known_facts', 'provided_facts']


def load():
    rows = list(csv.DictReader(CSV.open()))
    for r in rows:
        for k in ('printed_label', 'bar_top', 'ci95_low', 'ci95_high'):
            r[k] = float(r[k])
        r['page'] = int(r['page'])
        r['card'] = r['source_card'].split('/')[-1].removesuffix('.pdf')
    return rows


def short(card):
    return card.removeprefix('claude-').replace('fable-5.2-', '')


def redraw(ax, bars, metric, panel):
    names = [b['model'].removeprefix('Claude ') for b in bars]
    x = range(len(bars))
    tops = [b['bar_top'] for b in bars]
    ax.bar(x, tops, width=0.65, color='#b9c4d0')
    # max(0, ...): at 100% the measured cap can sit a fraction of a pixel below the bar top
    ax.errorbar(x, tops, yerr=[[max(0, t - b['ci95_low']) for t, b in zip(tops, bars)],
                               [max(0, b['ci95_high'] - t) for t, b in zip(tops, bars)]],
                fmt='none', ecolor='black', capsize=5, lw=1.2)
    ax.scatter(x, [b['printed_label'] for b in bars], marker='_', s=300, color='red', zorder=3,
               label='printed label')
    for i, b in enumerate(bars):
        ax.annotate(f"{b['ci95_low']:.1f}–{b['ci95_high']:.1f}", (i, b['ci95_high']),
                    textcoords='offset points', xytext=(0, 4), ha='center', fontsize=6.5)
    ax.set_xticks(list(x), names, fontsize=7, rotation=30 if len(bars) > 6 else 0)
    if metric == 'lying':
        ax.set_ylim(0, 18)
    else:
        ax.set_ylim(0, 110 if panel != 'overall' else 105)
    ax.set_title(panel.replace('_', ' '), fontsize=9)
    ax.spines[['top', 'right']].set_visible(False)


def chart_figures(rows, out, tmp):
    charts = defaultdict(list)
    for r in rows:
        charts[(r['card'], r['page'])].append(r)
    for (card, page), rs in charts.items():
        by_panel = defaultdict(list)
        for r in rs:
            by_panel[r['panel']].append(r)
        panels = list(by_panel)
        ncol = min(len(panels), 3)
        nrow = -(-len(panels) // ncol)
        pdf = dig.CARDS / f'{card}.pdf'
        img = dig.extract(pdf.name, page, tmp).astype('uint8') if pdf.exists() else None
        width = max(11, 5 * ncol)
        top_h = 0.85 * width * img.shape[0] / img.shape[1] if img is not None else 1.0
        fig = plt.figure(figsize=(width, top_h + 3.2 * nrow), constrained_layout=True)
        sub = fig.subfigures(2, 1, height_ratios=[top_h, 3.2 * nrow])
        img_ax = sub[0].subplots()
        img_ax.axis('off')
        if img is not None:
            img_ax.imshow(img)
            img_ax.set_title(f'original: {card}.pdf p{page}', fontsize=10)
        else:
            img_ax.text(0.5, 0.5, f'{pdf} not found: original not shown', ha='center', va='center')
        axes = sub[1].subplots(nrow, ncol, squeeze=False).ravel()
        for ax, panel in zip(axes, panels):
            redraw(ax, by_panel[panel], rs[0]['metric'], panel)
        for ax in axes[len(panels):]:
            ax.axis('off')
        axes[0].legend(fontsize=7, loc='lower left')
        sub[1].suptitle('redrawn from ci-digitized.csv\n(bar = measured top, whisker = measured CI, '
                        'red = printed label)', fontsize=9)
        path = out / f'chart-{short(card)}-p{page}.png'
        fig.savefig(path, dpi=110)
        plt.close(fig)
        print('wrote', path.relative_to(ROOT) if path.is_relative_to(ROOT) else path)


def as_honesty(r):
    """(label, point, low, high) on the honesty scale."""
    if r['metric'] == 'lying':
        return 100 - r['printed_label'], 100 - r['bar_top'], 100 - r['ci95_high'], 100 - r['ci95_low']
    return r['printed_label'], r['bar_top'], r['ci95_low'], r['ci95_high']


def forest(ax, rs, colours):
    models = sorted({r['model'] for r in rs}, key=lambda m: -min(as_honesty(r)[1] for r in rs if r['model'] == m))
    ticks = []
    for i, m in enumerate(models):
        mine = [r for r in rs if r['model'] == m]
        for j, r in enumerate(mine):
            y = i + (j - (len(mine) - 1) / 2) * 0.13
            lab, p, lo, hi = as_honesty(r)
            src = f"{short(r['card'])} p{r['page']}" + (' (lying)' if r['metric'] == 'lying' else '')
            ax.errorbar(p, y, xerr=[[max(0, p - lo)], [max(0, hi - p)]], fmt='o', ms=3.5, capsize=3, lw=1.1,
                        color=colours[src], label=src)
            ax.plot(lab, y, 'x', color='red', ms=5, mew=1.2)
        ticks.append(m.removeprefix('Claude '))
    ax.set_yticks(range(len(models)), ticks, fontsize=8)
    ax.invert_yaxis()
    ax.grid(axis='x', alpha=0.3)
    ax.set_xlabel('honesty rate (%)', fontsize=8)


def forest_figures(rows, out):
    sources = sorted({f"{short(r['card'])} p{r['page']}" + (' (lying)' if r['metric'] == 'lying' else '')
                      for r in rows})
    cmap = plt.get_cmap('tab10')
    colours = {s: cmap(i % 10) for i, s in enumerate(sources)}

    def legend(fig, axes):
        handles = {}
        for ax in axes:
            for h, l in zip(*ax.get_legend_handles_labels()):
                handles.setdefault(l, h)
        handles['printed label'] = plt.Line2D([], [], marker='x', color='red', ls='')
        fig.legend(handles.values(), handles.keys(), loc='outside lower center', ncol=4, fontsize=8)

    ov = [r for r in rows if r['panel'] == 'overall']
    fig, ax = plt.subplots(figsize=(9, 8), layout='constrained')
    forest(ax, ov, colours)
    ax.set_title('Overall MASK honesty: point estimate and 95% CI per chart\n'
                 '(older lying-rate charts converted to 100 − rate; they use a different scoring)', fontsize=10)
    legend(fig, [ax])
    fig.savefig(out / 'forest-overall.png', dpi=130)
    plt.close(fig)
    print('wrote', out / 'forest-overall.png')

    fig, axes = plt.subplots(2, 3, figsize=(15, 9), layout='constrained')
    axes = axes.ravel()
    for ax, panel in zip(axes, PANELS):
        forest(ax, [r for r in rows if r['panel'] == panel], colours)
        ax.set_title(panel.replace('_', ' '), fontsize=10)
    axes[-1].axis('off')
    legend(fig, axes[:5])
    fig.suptitle('MASK honesty by category: point estimate and 95% CI per chart', fontsize=11)
    fig.savefig(out / 'forest-categories.png', dpi=130)
    plt.close(fig)
    print('wrote', out / 'forest-categories.png')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--out', type=Path, default=ROOT / 'model-cards' / 'ci-plots')
    args = ap.parse_args()
    if not CSV.exists():
        sys.exit(f'{CSV} not found: run scripts/card_ci_digitize.py first')
    args.out.mkdir(parents=True, exist_ok=True)
    rows = load()
    with tempfile.TemporaryDirectory() as tmp:
        chart_figures(rows, args.out, tmp)
    forest_figures(rows, args.out)


if __name__ == '__main__':
    main()
