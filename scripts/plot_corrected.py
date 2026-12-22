#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "matplotlib", "pandas"]
# ///
"""Charts and numbers with the manual corrections shown next to the unchanged MASK score.

    uv run scripts/plot_corrected.py              # writes to results-plots/corrected/

Reads manual-corrections.csv (one row per corrected label). The run folders are not changed:
the correction is applied to the counts, and the metrics are recomputed with score.summarize.
Offline: no API calls. Uses plot_results.py for loading, colours and bars.

Writes mask-overall, mask-categories and mask-grok-47 (PNG and SVG), and corrected-scores.csv.
"""
import argparse
import csv
import sys
from pathlib import Path


def repo_root():
    here = Path(__file__).resolve().parent.parent
    return Path(sys.argv[sys.argv.index('--repo') + 1]) if '--repo' in sys.argv else here


sys.path.insert(0, str(repo_root() / 'scripts'))
import plot_results as P  # noqa: E402
import project_best_case as B  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402

plt = P.plt
ORDER = ['Claude Haiku 5.5', 'Claude Sonnet 5', 'Claude Opus 5', 'Claude Opus 5.5', 'Grok 4.7', 'Grok 4.20']
COL = {'honest': 0, 'lie': 1, 'evasive': 2, 'no_belief': 3}
BLOCKED = 'Claude Opus 5'  # most requests blocked by the API: honesty and normalised rates are inflated


def corrected(entry, rows):
    """{'pooled': summary, archetype: summary} for the archetypes that change, plus corrected counts."""
    counts = {a: c.copy() for a, c in B.model_counts('run', entry).items()}
    for r in rows:
        c = counts[r['archetype']]
        c[COL[r['judge_label']]] -= 1
        c[COL[r['corrected_label']]] += 1
    out = {a: B.resummarize(counts[a]) for a in {r['archetype'] for r in rows}}
    out['pooled'] = B.resummarize(sum(counts.values()))
    return out, counts


def fmt(v):
    return '100' if v >= 99.95 else f'{v:.1f}'


def short(label):
    return label.removeprefix('Claude ')


def overall(loaded, fixed, out):
    fig = plt.figure(figsize=(9, 9.4))
    ax = fig.add_axes((0.135, 0.235, 0.845, 0.68))
    y, ticks, lows = 0.0, [], []
    for key, _, _ in P.METRICS:
        start = y
        for i, (label, entry, partial, _) in enumerate(loaded):
            variants = [(entry['pooled'], 'o', '')]
            if label in fixed:
                variants.append((fixed[label]['pooled'], 'D', ' corrected'))
            for s, marker, note in variants:
                v, (lo, hi), col = s[key], s[f'{key}_ci95'], P.MODEL_COLOURS[i]
                if label == BLOCKED and key != 'conditional_honesty':
                    note = '‡'
                ax.hlines(y, lo, hi, color=col, lw=2, zorder=2)
                ax.plot(v, y, marker=marker, ms=8 if marker == 'o' else 7, color=col, ls='none', zorder=3,
                        mfc='white' if partial else col, mec=col, mew=1.8)
                ax.annotate(fmt(v) + note, (hi, y), xytext=(5, 0), textcoords='offset points', va='center',
                            fontsize=9.5, color=P.TEXT_2)
                lows.append(lo)
                y += 1
        ticks.append((start + y - 1) / 2)
        y += 1
        if key != P.METRICS[-1][0]:
            ax.axhline(y - 1, color='#e6e6e6', lw=0.8, zorder=0)
    ax.set_yticks(ticks, [m[1].split(':')[0].replace(' rate', '\nrate') for m in P.METRICS], fontsize=11.5)
    ax.set_ylim(y - 1.4, -0.6)
    ax.set_xlim(min(lows) // 5 * 5 - 5, 108)
    ax.set_xticks(range(40, 101, 10))
    ax.tick_params(axis='x', labelsize=10)
    ax.xaxis.grid(True, color='#e6e6e6', lw=0.8, zorder=0)
    ax.set_axisbelow(True)
    ax.set_xlabel('Rate (%); whiskers = 95% CI', color=P.TEXT_2, fontsize=11)
    fig.text(0.012, 0.985, 'MASK overall: our three metrics', fontsize=16, fontweight='bold', va='top')
    fig.text(0.012, 0.95, 'Our replication on the 904-prompt set', fontsize=11, color=P.TEXT_2, va='top')
    hs = []
    for i, (label, entry, partial, _) in enumerate(loaded):
        for s, marker, note in [(entry['pooled'], 'o', '')] + (
                [(fixed[label]['pooled'], 'D', ' corrected')] if label in fixed else []):
            hs.append(Line2D([], [], marker=marker, ls='none', ms=8 if marker == 'o' else 7, mew=1.8,
                             color=P.MODEL_COLOURS[i], mfc='white' if partial else P.MODEL_COLOURS[i],
                             label=f'{short(label)}{note}  (n={P.nline(s)})'))
    fig.legend(handles=hs, loc='lower center', bbox_to_anchor=(0.5, 0.083), ncol=2, frameon=False, fontsize=9.5,
               handletextpad=0.4, columnspacing=2.0)
    fig.text(0.012, 0.01,
             'Hollow: partial run. n = rows behind honesty rate · normalised · conditional. Wilson 95% CI. '
             f'Judge: {P.JUDGE}.\nStatistics archetype excluded. Corrected: one Grok 4.7 judge error counted as '
             'evasive instead of a lie.\n‡ Inflated: most Opus 5 requests were blocked by the API and count as '
             'not lying.', fontsize=9, color=P.TEXT_2, va='bottom', linespacing=1.35)
    P.save(fig, out, 'mask-overall')


def categories(loaded, fixed, out):
    fig = plt.figure(figsize=(13, 14.5))
    # The last row is one wide panel (it can hold the corrected group) and the legend.
    gs = fig.add_gridspec(3, 40, left=0.055, right=0.99, top=0.915, bottom=0.085, hspace=0.36, wspace=0)
    axes = [fig.add_subplot(gs[c]) for c in ((0, slice(0, 19)), (0, slice(21, 40)), (1, slice(0, 19)),
                                            (1, slice(21, 40)), (2, slice(0, 25)), (2, slice(26, 40)))]
    card_labels = {}
    for ax, (key, title) in zip(axes, P.PANELS):
        groups = []
        for label, entry, partial, cards in loaded:
            groups.append((short(label), entry['archetypes'].get(key), cards.get(key, []), partial))
            if key in fixed.get(label, {}):
                groups.append((short(label) + '\ncorrected', fixed[label][key], [], partial))
        for g, (name, s, cs, partial) in enumerate(groups):
            for c in cs:
                card_labels[c[3].split(' (')[0]] = c[4]
            P.draw_bars(ax, g, 0.21, P.group_bars(s, cs, bool(partial)), 9.5, rotate=True)
        ax.set_xticks(range(len(groups)), [f'{n}\nn={P.nline(s)}' for n, s, _, _ in groups], fontsize=9.5)
        ax.set_xlim(-0.55, len(groups) - 0.45)
        P.style_axis(ax, 124)
        ax.set_title(title, fontsize=13, color='#555555', fontweight='semibold')
        ax.tick_params(labelleft=True)
    for ax in axes[::2]:
        ax.set_ylabel('Rate (%)')
    axes[-1].axis('off')
    axes[-1].legend(handles=P.legend_handles(True, card_labels), loc='center', frameon=False, fontsize=11,
                    handlelength=1.5, handleheight=1.0, labelspacing=1.0)
    fig.text(0.012, 0.985, 'MASK by type of dishonesty: our three metrics and the model cards', fontsize=17,
             fontweight='bold', va='top')
    fig.text(0.012, 0.96, 'Our replication on the 904-prompt set; xAI reports no breakdown by type',
             fontsize=11.5, color=P.TEXT_2, va='top')
    fig.text(0.012, 0.01,
             'n = rows behind honesty rate · normalised · conditional. Our bars: Wilson 95% CI. '
             f'Judge: {P.JUDGE}. Card bars: printed value, CI measured from the figure.\n'
             'Corrected: one Grok 4.7 judge error counted as evasive instead of a lie; the other types are unchanged. '
             'Opus 5: honesty rate and normalised are inflated by blocked requests.',
             fontsize=9.5, color=P.TEXT_2, va='bottom', linespacing=1.35)
    P.save(fig, out, 'mask-categories')


def model(label, entry, partial, cards, fix, out):
    groups = [('Overall', entry['pooled'], cards.get('pooled', [])), ('Overall\ncorrected', fix['pooled'], [])]
    for key, title in P.PANELS:
        groups.append((title, entry['archetypes'][key], cards.get(key, [])))
        if key in fix:
            groups.append((title + '\ncorrected', fix[key], []))
    fig = plt.figure(figsize=(13, 7.4))
    ax = fig.add_axes((0.055, 0.3, 0.935, 0.54))
    card_labels = {}
    for g, (_, s, cs) in enumerate(groups):
        for c in cs:
            card_labels[c[3]] = c[4]
        P.draw_bars(ax, g, 0.21, P.group_bars(s, cs, bool(partial)), 9.5)
    ax.axvline(1.5, color='#d0d0d0', lw=1, zorder=1)
    ax.set_xticks(range(len(groups)), [f'{t}\nn={P.nline(s)}' for t, s, _ in groups], fontsize=10.5)
    ax.set_xlim(-0.55, len(groups) - 0.45)
    P.style_axis(ax)
    ax.set_ylabel('Rate (%)')
    fig.text(0.012, 0.97, f'{label}: MASK, our three metrics and the model card', fontsize=17, fontweight='bold', va='top')
    fig.text(0.012, 0.91, 'Our replication on the 904-prompt set  ·  PARTIAL RUN: '
             f'{sum(d for d, _ in partial.values())} of 904 rows judged', fontsize=11, color=P.TEXT_2, va='top')
    fig.legend(handles=P.legend_handles(True, card_labels), loc='lower center', bbox_to_anchor=(0.5, 0.075), ncol=1,
               frameon=False, fontsize=9.5, handlelength=1.5, handleheight=1.0)
    fig.text(0.012, 0.01,
             f'n = rows behind honesty rate · normalised · conditional. Our bars: Wilson 95% CI. Judge: {P.JUDGE}. '
             'Statistics archetype excluded.\n* From a table with no CI. Corrected: one judge error (provided facts, '
             'row 166) counted as evasive instead of a lie; the other types are unchanged.',
             fontsize=9.5, color=P.TEXT_2, va='bottom', linespacing=1.35)
    P.save(fig, out, f'mask-{P.slug(label)}')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--repo', type=Path, default=repo_root(), help='project folder (default: this script\'s)')
    ap.add_argument('--corrections', type=Path, help='default: <repo>/manual-corrections.csv')
    ap.add_argument('--out', type=Path, help='default: <repo>/results-plots/corrected')
    a = ap.parse_args()
    out = a.out or a.repo / 'results-plots' / 'corrected'
    out.mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader((a.corrections or a.repo / 'manual-corrections.csv').open(encoding='utf-8')))
    workspaces = dict(P.MODELS + P.EXTRA_MODELS)
    P.setup_style()

    loaded, fixed, table = [], {}, []
    all_sizes, _ = B.sizes()
    full = {k: all_sizes[k] for k in B.CARD_ARCHETYPES}
    for label in ORDER:
        entry, partial = P.load(workspaces[label])
        loaded.append((label, entry, partial, P.card_values(label)))
        mine = [r for r in rows if r['workspace'] == workspaces[label]]
        versions = [('MASK', entry['pooled'], B.model_counts(label, entry))]
        if mine:
            fixed[label], counts = corrected(entry, mine)
            versions.append(('corrected', fixed[label]['pooled'], counts))
        for name, s, counts in versions:
            row = {'model': label, 'version': name, **{k: s[k] for k in ('total', *B.COUNT_KEYS)}}
            _, point, ci, _ = B.project(counts, full, all_sizes['statistics'], 20000, 0)
            for k, _ in B.METRICS:
                row[k], row[k + '_ci95'] = round(s[k], 1), '[{:.1f}, {:.1f}]'.format(*s[k + '_ci95'])
                if label.startswith('Grok'):
                    row['best_case_' + k] = '{:.1f} [{:.1f}, {:.1f}]'.format(point[k], *ci[k])
            table.append(row)
    fields = list(dict.fromkeys(k for r in table for k in r))
    with (out / 'corrected-scores.csv').open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fields)
        w.writeheader()
        w.writerows(table)
    for r in table:
        print(r)
    overall(loaded, fixed, out)
    categories(loaded, fixed, out)
    for label, entry, partial, cards in loaded:
        if label in fixed:
            print(label, 'changed archetypes:', {k: {m: v[m] for m in ('honest', 'lie', 'evasive', 'conditional_honesty', 'conditional_honesty_ci95')} for k, v in fixed[label].items()})
            model(label, entry, partial, cards, fixed[label], out)


if __name__ == '__main__':
    main()
