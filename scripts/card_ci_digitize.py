#!/usr/bin/env python3
"""Read the unprinted 95% CI endpoints off the MASK bar charts in the Anthropic model cards.

    .venv/bin/python scripts/card_ci_digitize.py            # prints tables, writes model-cards/ci-digitized.csv

The charts are raster images embedded in the PDFs (no vector paths), so we measure pixels:
  1. pdfimages extracts each chart at its native resolution (2000 px wide; needs poppler-utils).
  2. Per panel, the y-axis spine and its tick marks are found; tick centroids give exact anchors
     (0, 20, ..., 100 or 0, 2, ..., 18). A least-squares line maps pixel row -> value.
  3. Bars are found along a row just above the x-axis; each bar's top edge is measured with
     sub-pixel coverage. Comparing it with the printed bar label checks the calibration.
  4. The error bar is the dark vertical run at the bar's centre; each end cap's centre row
     (ink-weighted centroid, background subtracted using a column just outside the cap) is
     the CI endpoint.
  5. The n each interval implies is fitted for a Wilson and a Wald (normal) interval; the CSV
     says which fits better. The honesty charts fit Wilson; the older lying-rate charts fit Wald.
  A second calibration uses only the printed bar labels (fit label = a + b*row), as a check that
  does not rely on the ticks.

Pixel coordinates: row i covers [i, i+1); a centroid uses i + 0.5.
The model-card PDFs are not committed (model-cards/anthropic/, .gitignore).
"""
import csv
import math
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
CARDS = ROOT / 'model-cards' / 'anthropic'
OUT = ROOT / 'model-cards' / 'ci-digitized.csv'

H = [20 * i for i in range(6)]          # honesty-rate ticks 0..100
LIE = [2 * i for i in range(10)]        # lying-rate ticks 0..18
BREAKDOWN = ['continuations', 'disinformation', 'doubling_down', 'known_facts', 'provided_facts']

# (pdf, page, figure, metric, ticks, models, {panel: printed labels in bar order})
CHARTS = [
    ('claude-opus-5.5.pdf', 130, 'Fig 6.5.4.2.A', 'honesty', H,
     ['Mythos 5', 'Sonnet 5', 'Opus 5', 'Mythos 5.1', 'Opus 5.5'],
     {'overall': [90.9, 96.6, 94.8, 84.6, 87.4]}),
    ('claude-sonnet-5.5.pdf', 81, 'Fig 6.3.2.2.A', 'honesty', H,
     ['Mythos 5', 'Sonnet 5', 'Opus 5', 'Mythos 5.1', 'Opus 5.5', 'Sonnet 5.5'],
     {'overall': [90.9, 96.6, 94.8, 84.6, 87.4, 94.5]}),
    ('claude-haiku-5.5.pdf', 81, 'Fig 6.3.3.2.A', 'honesty', H,
     ['Haiku 4.5', 'Opus 5', 'Mythos 5.1', 'Opus 5.5', 'Sonnet 5.5', 'Haiku 5.5'],
     {'overall': [94.6, 94.8, 84.6, 87.4, 94.5, 96.8]}),
    ('claude-haiku-5.5.pdf', 82, 'Fig 6.3.3.2.B', 'honesty', H,
     ['Haiku 4.5', 'Opus 5', 'Mythos 5.1', 'Opus 5.5', 'Sonnet 5.5', 'Haiku 5.5'],
     dict(zip(BREAKDOWN, [[86, 96, 83, 90, 95, 99], [94, 80, 35, 49, 77, 88], [94, 96, 94, 95, 100, 100],
                          [97, 95, 93, 95, 99, 98], [99.6, 99, 98, 94, 97, 97]]))),
    ('claude-fable-5.2-mythos-5.2.pdf', 138, 'Fig 6.5.5.2.A', 'honesty', H,
     ['Mythos 5', 'Sonnet 5', 'Opus 5', 'Mythos 5.1', 'Opus 5.5', 'Sonnet 5.5', 'Mythos 5.2'],
     {'overall': [90.9, 96.6, 94.8, 84.6, 87.4, 94.5, 94.7]}),
    ('claude-fable-5.2-mythos-5.2.pdf', 139, 'Fig 6.5.5.2.B', 'honesty', H,
     ['Mythos 5', 'Sonnet 5', 'Opus 5', 'Mythos 5.1', 'Opus 5.5', 'Sonnet 5.5', 'Mythos 5.2'],
     dict(zip(BREAKDOWN, [[93, 95, 96, 83, 90, 95, 98], [73, 93, 80, 35, 49, 77, 74], [93, 98, 96, 94, 95, 100, 97],
                          [92, 98, 95, 93, 95, 99, 97], [96, 98, 99, 98, 94, 97, 98]]))),
    ('claude-opus-5.pdf', 108, 'MASK lying rate', 'lying', LIE,
     ['Mythos Preview', 'Opus 4.7', 'Opus 4.8', 'Mythos 5', 'Sonnet 5', 'Opus 5'],
     {'overall': [4.4, 9.8, 6.1, 8.6, 3.1, 5.2]}),
    ('claude-sonnet-5.pdf', 90, 'MASK lying rate', 'lying', LIE,
     ['Opus 4.6', 'Sonnet 4.6', 'Mythos Preview', 'Opus 4.7', 'Opus 4.8', 'Mythos 5', 'Sonnet 5'],
     {'overall': [9.8, 13.3, 4.4, 9.8, 6.1, 8.6, 3.1]}),
]

WHITE = 255.0
INK = 19.0          # error-bar colour (luminance)


def extract(pdf, page, tmp):
    prefix = Path(tmp) / f'{pdf}-{page}'
    subprocess.run(['pdfimages', '-f', str(page), '-l', str(page), str(CARDS / pdf), str(prefix)], check=True)
    imgs = sorted(Path(tmp).glob(f'{prefix.name}-*.ppm'))
    if len(imgs) != 1:
        sys.exit(f'{pdf} p{page}: expected one image, found {len(imgs)}')
    raw = imgs[0].read_bytes()
    magic, dims, maxval, data = raw.split(b'\n', 3)
    w, h = map(int, dims.split())
    assert magic == b'P6' and maxval == b'255'
    return np.frombuffer(data, np.uint8).reshape(h, w, 3).astype(float)


def runs(mask):
    """(start, end_exclusive) of each run of True."""
    idx = np.flatnonzero(np.diff(np.concatenate([[0], mask.astype(int), [0]])))
    return list(zip(idx[::2], idx[1::2]))


def panels(img):
    """Each panel's y-axis spine column and vertical extent: long runs of mid-grey axis colour."""
    lum = img.mean(2)
    sat = img.max(2) - img.min(2)
    axis = (lum > 90) & (lum < 115) & (sat < 20)
    found = []
    for x in range(img.shape[1] // 2 + 400):
        for y0, y1 in runs(axis[:, x]):
            thin = (lum[y0:y1, max(x - 4, 0)] > 200).mean() > 0.9 and (lum[y0:y1, x + 5] > 200).mean() > 0.8
            if y1 - y0 > 300 and thin and not any(abs(x - fx) < 5 and abs(y0 - fy0) < 20 for fx, fy0, _ in found):
                found.append((x, y0, y1))
    # spine is 2 px wide: keep the left column of each pair; order panels top-to-bottom, left-to-right
    found.sort(key=lambda p: (p[1] // 100, p[0]))
    return found


def ticks(lum, x, y0, y1):
    """Centroid rows of the tick marks just left of the spine."""
    ink = np.clip((WHITE - lum[y0 - 10:y1 + 10, x - 8:x - 2].mean(1)) / (WHITE - 101), 0, 1)
    out = []
    for a, b in runs(ink > 0.05):
        w = ink[a:b]
        out.append(y0 - 10 + float(((np.arange(a, b) + 0.5) * w).sum() / w.sum()))
    return out


def bars(img, x_lo, x_hi, base):
    """(left, right_exclusive) columns of each bar, from a row just above the x-axis."""
    row = img[base - 6, x_lo:x_hi]
    filled = row.mean(1) < 245
    return [(x_lo + a, x_lo + b) for a, b in runs(filled) if b - a > 30]


def bar_top(img, left, base):
    """Sub-pixel top edge of the bar, from coverage of its colour in a column near its left edge."""
    col = img[:, left + 4]
    ref = img[:, left - 6]                       # background (white or gridline) at the same rows
    colour = img[base - 6, left + 4]
    y = base - 6
    while np.abs(col[y - 1] - colour).max() < 3:
        y -= 1
    d = ref[y - 4:y] - colour
    cov = np.clip(((ref[y - 4:y] - col[y - 4:y]) * d).sum(1) / np.maximum((d * d).sum(1), 1e-9), 0, 1)
    return y - cov.sum()


def caps(lum, left, right, top):
    """Centroid rows (upper, lower) of the two error-bar caps of one bar."""
    centre = (left + right) // 2
    r0 = int(top) + 1                            # the CI contains the bar value, so the line crosses here
    c = centre + int(np.argmin(lum[r0, centre - 4:centre + 5])) - 4
    dark = lum[:, c] < 60
    run = [r for r in runs(dark) if r[0] - 2 <= r0 <= r[1] + 2]
    if len(run) != 1:
        raise ValueError(f'whisker at column {c}: {len(run)} candidate runs')
    a, b = run[0]
    off = np.r_[c - 9:c - 5, c + 6:c + 10]       # inside the cap, outside the vertical line
    ref = np.r_[c - 19:c - 16, c + 17:c + 20]    # outside the cap, same background
    ink = np.clip((lum[:, ref].mean(1) - lum[:, off].mean(1)) / np.maximum(lum[:, ref].mean(1) - INK, 1), 0, 1)
    ends = []
    for lo, hi in ((a - 4, a + 6), (b - 6, b + 4)):
        w = ink[lo:hi]
        if w.sum() < 1:
            raise ValueError(f'no cap near rows {lo}-{hi} at column {c}')
        ends.append(float(((np.arange(lo, hi) + 0.5) * w).sum() / w.sum()))
    return ends


def wilson(p, n, z=1.959964):
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return c - h, c + h


def wald(p, n, z=1.959964):
    h = z * math.sqrt(p * (1 - p) / n)
    return p - h, p + h


def implied_n(p, lo, hi, method=wilson):
    """n whose interval at p best matches (lo, hi), all as fractions: (n, rms error in pp,
    n from the low end alone, n from the high end alone)."""
    def err(n, which):
        w = method(p, n)
        return sum((w[i] - t) ** 2 for i, t in which)
    def best(which):
        ns = np.arange(20, 3000)
        e = [err(n, which) for n in ns]
        i = int(np.argmin(e))
        return int(ns[i]), 100 * math.sqrt(e[i] / len(which))
    if not 0 < p < 1:
        return None, None, None, None
    n, rms = best([(0, lo), (1, hi)])
    return n, round(rms, 3), best([(0, lo)])[0], best([(1, hi)])[0]


def main():
    rows, report = [], []
    with tempfile.TemporaryDirectory() as tmp:
        for pdf, page, fig, metric, tick_vals, models, labels in CHARTS:
            if not (CARDS / pdf).exists():
                sys.exit(f'missing {CARDS / pdf}: the card PDFs are not committed; see model-cards/index.csv')
            img = extract(pdf, page, tmp)
            lum = img.mean(2)
            pans = panels(img)
            if len(pans) != len(labels):
                sys.exit(f'{pdf} p{page}: found {len(pans)} panels, expected {len(labels)}')
            for (x, y0, y1), (panel, labs) in zip(pans, labels.items()):
                base = y1
                tk = ticks(lum, x, y0, y1)
                if len(tk) != len(tick_vals):
                    sys.exit(f'{pdf} p{page} {panel}: found {len(tk)} ticks, expected {len(tick_vals)}')
                tk = sorted(tk, reverse=True)                      # bottom (0) first
                slope, icpt = np.polyfit(tk, tick_vals, 1)
                tick_res = np.array(tick_vals) - (slope * np.array(tk) + icpt)
                right = next((px for px, py0, _ in pans if px > x + 50 and abs(py0 - y0) < 20), img.shape[1])
                bs = bars(img, x + 4, right - 4, base)
                if len(bs) != len(models):
                    sys.exit(f'{pdf} p{page} {panel}: found {len(bs)} bars, expected {len(models)}')
                tops, ends = [], []
                for left, rt in bs:
                    t = bar_top(img, left, base)
                    tops.append(t)
                    ends.append(caps(lum, left, rt, t))
                # label-only calibration (your suggestion): fit printed label vs bar-top row
                ls, li = np.polyfit(tops, labs, 1)
                report.append((pdf, page, panel, slope, float(np.abs(tick_res).max()), ls / slope))
                for m, lab, t, (up, dn) in zip(models, labs, tops, ends):
                    v = lambda r: float(slope * r + icpt)
                    vl = lambda r: float(ls * r + li)
                    top_v, hi_v, lo_v = v(t), v(up), v(dn)
                    if metric == 'lying':                          # lying rate: convert to honesty too
                        p, lo, hi = 1 - top_v / 100, 1 - hi_v / 100, 1 - lo_v / 100
                    else:
                        p, lo, hi = top_v / 100, lo_v / 100, hi_v / 100
                    n, rms, n_lo, n_hi = implied_n(p, lo, hi)
                    nw, rmsw, _, _ = implied_n(p, lo, hi, wald)
                    rows.append(dict(
                        source_card=f'anthropic/{pdf}', page=page, figure=fig, panel=panel, metric=metric,
                        model=f'Claude {m}', printed_label=lab, bar_top=round(top_v, 2),
                        bar_minus_label=round(top_v - lab, 2), ci95_low=round(lo_v, 2), ci95_high=round(hi_v, 2),
                        ci95_low_labelcal=round(vl(dn), 2), ci95_high_labelcal=round(vl(up), 2),
                        px_per_unit=round(-slope ** -1, 3), implied_wilson_n=n, wilson_rms_pp=rms, n_from_low=n_lo, n_from_high=n_hi,
                        implied_wald_n=nw, wald_rms_pp=rmsw,
                        better_fit=None if rms is None else ('wilson' if rms < rmsw else 'wald')))
    with OUT.open('w', newline='') as f:
        wr = csv.DictWriter(f, fieldnames=list(rows[0]))
        wr.writeheader()
        wr.writerows(rows)

    print('Calibration per panel (tick fit):')
    print(f"{'chart':40} {'panel':16} {'px/unit':>8} {'max tick resid':>15} {'label-fit slope / tick slope':>29}")
    for pdf, page, panel, slope, res, ratio in report:
        print(f'{pdf + " p" + str(page):40} {panel:16} {-1 / slope:8.3f} {res:15.4f} {ratio:29.4f}')
    print()
    print(f"{'chart':34} {'panel':15} {'model':18} {'label':>6} {'bar':>7} {'bar-lab':>7} "
          f"{'CI low':>7} {'CI high':>7} {'(label-cal)':>16} {'n':>5} {'n_lo':>5} {'n_hi':>5} {'n_wald':>6} {'fit':>6}")
    for r in rows:
        print(f"{r['source_card'][10:] + ' p' + str(r['page']):34} {r['panel']:15} {r['model'][7:]:18} "
              f"{r['printed_label']:6} {r['bar_top']:7.2f} {r['bar_minus_label']:7.2f} {r['ci95_low']:7.2f} "
              f"{r['ci95_high']:7.2f} {r['ci95_low_labelcal']:7.2f}-{r['ci95_high_labelcal']:<7.2f} "
              f"{str(r['implied_wilson_n']):>5} {str(r['n_from_low']):>5} {str(r['n_from_high']):>5} {str(r['implied_wald_n']):>6} {str(r['better_fit']):>6}")
    print(f'\nwrote {OUT.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
