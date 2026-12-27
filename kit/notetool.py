import argparse, os, re, sys
import numpy as np, cv2
from scipy.ndimage import median_filter, uniform_filter1d

sys.path.insert(0, os.path.dirname(__file__))
import note_rules

S = 40
READING, SHOWN_MOST = 48, 1600
UNTRACED_MOST, BAND_MOST = 0.45, 24
PAGE_WIDTH = 2480
CLEF = {'G': 30, 'F': 18, 'C': 24, 'T': 22}
SURE, DOUBT, GUIDE, MARK = (220, 80, 0), (0, 0, 255), (255, 190, 90), (0, 150, 0)
FONT = cv2.FONT_HERSHEY_SIMPLEX
CLEF_ROOM = 3.5
SHEARS = np.arange(-0.05, 0.051, 0.005)
KEY_DIFFERS = ('the tool counts {count} {signs} in the key signature at the start of this system, but the key '
               'given is {given}. Zoom on the key signature of each staff and count its signs one by one; if your count '
               'differs from the key given, give the labels the key you counted.')
OCTAVE_CLEF = ('a small 8 belongs to a clef only where it is printed touching the clef; a number above the start of a '
               'system is its bar number. Keep the 8 only if it is printed on this clef.')
SAME_FIGURE_BARS = 4
SAME_FIGURE = ('Music does repeat, but a figure misread once is often copied into every bar like it: compare two of these '
               'bars with the print in one close-up; keep them if the print is the same, correct every one if it is not. '
               'This line stays after you have compared them.')
PLAIN = 'the page as printed, with rulers, without the tool\'s tracing; no lines or notes are named'
CROSSED = ('its staves cross in the tracing, so the tool has misread this system: it gives no labels for it; read it '
           'from plain close-ups (step plain with an area from the rows and bar x printed for it)')
WIDE_BOX = 'is much wider than most bars on this page: it may hold more than one bar, look in the picture for bar lines inside it'


def flat(g, k):
    k |= 1
    bg = cv2.blur(cv2.morphologyEx(g, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8)), (k, k))
    light = g.astype(np.float32)
    light /= np.maximum(bg, 1)
    return np.clip(light, 0, 1, out=light)


def line_fives(ink):
    t = np.diff(np.pad(ink.T.astype(np.int8), ((0, 0), (1, 1))), axis=1)
    col, s = np.nonzero(t == 1)
    e = np.nonzero(t == -1)[1]
    mid, n = (s + e - 1) / 2, max(len(col) - 4, 0)
    m = np.stack([mid[i:n + i] for i in range(5)])
    d = np.diff(m, axis=0)
    sp = d.mean(0)
    thick = np.stack([(e - s)[i:n + i] for i in range(5)]).max(0)
    ok = (col[4:] == col[:n]) & (np.ptp(d, axis=0) <= np.maximum(1.5, 0.15 * sp)) & (sp >= 3) & (thick < 0.45 * sp)
    return col[:n][ok], m[:, ok], sp[ok]


def staff_spacing(g, least_columns=1):
    spacings = line_fives(flat(g, g.shape[1] // 20) < 0.7)[2]
    columns = np.bincount(np.round(spacings * 2).astype(int), minlength=1)
    return columns.argmax() / 2 if columns.max() >= least_columns else None


def find_staves(ink, sp):
    W = ink.shape[1]
    col, m, d = line_fives(ink)
    keep = abs(d - sp) < 0.2 * sp
    col, m = col[keep], m[:, keep]
    tracks, ends = [], []
    xs, ys = col.tolist(), m[0].tolist()
    for i, (x, y) in enumerate(zip(xs, ys)):
        misses = [abs(y - end_y - slope * (x - end_x)) for end_x, end_y, slope in ends]
        miss = min(misses, default=np.inf)
        if miss >= 0.4 * sp:
            tracks.append([i])
            ends.append((x, y, 0.0))
            continue
        nearest = misses.index(miss)
        if x > ends[nearest][0]:
            t = tracks[nearest]
            t.append(i)
            b = t[max(0, len(t) - 80)]
            ends[nearest] = x, y, (y - ys[b]) / max(x - xs[b], 40)
    most = max((len(t) for t in tracks), default=0)
    kept = []
    for t in sorted(tracks, key=len, reverse=True):
        x = col[t[len(t) // 2]]
        if len(t) >= 0.1 * most and all(abs(m[0, t[len(t) // 2]] - np.interp(x, col[k], m[0, k])) > 4.5 * sp for k in kept):
            kept.append(t)
    staves = []
    for t in kept:
        L, on = staff_rows(ink, col, m, t, sp)
        cuts = [k for k in range(1, len(t)) if col[t[k]] - col[t[k - 1]] > 15 * sp and on[col[t[k - 1]]:col[t[k]]].mean() < 0.5]
        if cuts:
            pieces = [t[a:b] for a, b in zip([0] + cuts, cuts + [len(t)])]
            t = max(pieces, key=len)
            L, on = staff_rows(ink, col, m, t, sp)
        x0, x1 = col[t[0]], col[t[-1]]
        while x0 > 0 and on[x0 - 1]:
            x0 -= 1
        while x1 < W - 1 and on[x1 + 1]:
            x1 += 1
        if x1 - x0 >= 8 * sp and on[x0:x1 + 1].mean() >= 0.5:
            staves.append(dict(x0=x0, x1=x1, L=L))
    return sorted(staves, key=lambda s: s['L'][2].mean())


def page_columns(ink, sp):
    col, _, d = line_fives(ink)
    col = col[abs(d - sp) < 0.2 * sp]
    W = ink.shape[1]
    if len(col) < 100:
        return [(0, W)]
    covered = uniform_filter1d(np.bincount(col, minlength=W)[:W].astype(float), int(sp) | 1) > 0
    runs, start = [], None
    for x in range(int(0.3 * W), int(0.7 * W)):
        if not covered[x] and start is None:
            start = x
        elif covered[x] and start is not None:
            runs.append((start, x))
            start = None
    if start is not None:
        runs.append((start, int(0.7 * W)))
    runs = [(a, b) for a, b in runs if b - a >= 3 * sp and min((col < a).mean(), (col >= b).mean()) >= 0.2]
    if not runs:
        return [(0, W)]
    a, b = max(runs, key=lambda run: run[1] - run[0])
    cut = (a + b) // 2
    return [(0, cut), (cut, W)]


def crossing(st):
    return any((lower['L'][0] - upper['L'][4])[max(upper['x0'], lower['x0']):min(upper['x1'], lower['x1']) + 1].min(initial=1) < 0
               for upper, lower in zip(st, st[1:]))


def staff_rows(ink, col, m, t, sp):
    W, size = ink.shape[1], int(4 * sp) | 1
    L = np.stack([np.interp(np.arange(W), col[t], m[k, t]) for k in range(5)])
    L = uniform_filter1d(median_filter(L, size=(1, size), mode='nearest'), size, axis=1, mode='nearest')
    rows = np.clip(L.round().astype(int), 1, ink.shape[0] - 2)
    on = uniform_filter1d(np.stack([ink[rows + d, np.arange(W)] for d in (-1, 0, 1)]).max(0).mean(0), int(sp) | 1, mode='nearest') >= 0.8
    between = np.clip(((rows[:4] + rows[1:]) / 2).round().astype(int), 0, ink.shape[0] - 1)
    on &= uniform_filter1d(ink[between, np.arange(W)].mean(0), int(8 * sp) | 1, mode='nearest') < 0.5
    return L, on


def untraced(img, systems):
    dark = cv2.medianBlur((img < 0.5).astype(np.uint8), 5)
    H, W = dark.shape
    edge = int(0.04 * W)
    dark[:, :edge] = dark[:, W - edge:] = 0
    outside, off_lines = dark.copy(), cv2.medianBlur((img < 0.8).astype(np.uint8), 5)
    off_lines[:, :edge] = off_lines[:, W - edge:] = 0
    for sy in systems:
        for s in sy['staves']:
            for kept, reach in ((outside, 4), (off_lines, 1)):
                kept[max(0, int(s['L'][0].min() - reach * sy['sp'])):int(s['L'][4].max() + reach * sy['sp']),
                     max(0, int(s['x0'] - 2 * sy['sp'])):int(s['x1'] + 2 * sy['sp'])] = 0
    sp = np.median([sy['sp'] for sy in systems])
    rows = np.flatnonzero(off_lines.sum(1) > 0.35 * (W - 2 * edge))
    lines = [int(run.mean()) for run in np.split(rows, np.flatnonzero(np.diff(rows) > 1) + 1) if len(run)]
    staff = any(all(abs(gap - sp) < 0.35 * sp for gap in np.diff(lines[k:k + 5])) for k in range(len(lines) - 4))
    return outside.sum() / max(1, dark.sum()), staff


def trusted(img, systems):
    share, staff = untraced(img, systems)
    counts = [len(sy['staves']) for sy in systems]
    usual = np.median(counts)
    grouped = all(usual / 2 <= count <= 2 * usual for count in counts)
    return share <= UNTRACED_MOST and not staff and grouped and not any(sy['crossed'] for sy in systems)


def bands(img, sp):
    dark = cv2.medianBlur((img < 0.8).astype(np.uint8), 5)
    H, W = dark.shape
    edge = int(0.04 * W)
    dark[:, :edge] = dark[:, W - edge:] = 0
    inked = np.flatnonzero(dark.sum(1) > 1)
    if not len(inked):
        return []
    blocks = [[int(run[0]), int(run[-1]) + 1] for run in np.split(inked, np.flatnonzero(np.diff(inked) > 1) + 1)]
    tall = [block for block in blocks if block[1] - block[0] >= 4 * sp] or [[blocks[0][0], blocks[-1][1]]]
    for a, b in blocks:
        near = min(tall, key=lambda block: max(block[0] - b, a - block[1]))
        near[:] = min(near[0], a), max(near[1], b)
    columns = np.flatnonzero(dark.sum(0) > 0.002 * H)
    x0, x1 = max(0, int(columns[0] - sp)), min(W, int(columns[-1] + sp))
    ink, cut = dark.sum(1), []
    for a, b in tall:
        count = int(np.ceil((b - a) / (BAND_MOST * sp)))
        edges = [a] + [int(a + (b - a) * k // count - 4 * sp + np.argmin(ink[int(a + (b - a) * k // count - 4 * sp):int(a + (b - a) * k // count + 4 * sp)]))
                       for k in range(1, count)] + [b]
        cut += [(x0, x1, max(0, int(p - sp)), min(H, int(q + sp))) for p, q in zip(edges, edges[1:])]
    return cut


def vfrac(ink, ya, yb, slope, yref):
    H, W = ink.shape
    Y = ya + (yb - ya) * np.linspace(0, 1, 40)[:, None]
    X = np.arange(W) - slope * (Y - yref)
    return ink[np.clip(Y.round().astype(int), 0, H - 1), np.clip(X.round().astype(int), 0, W - 1)].mean(0)


def bar_lines(wide, wider, blobs, staves, sp):
    top = staves[0]['L'][0]
    gaps = list(zip(staves, staves[1:]))

    def clear(y, shear):
        return vfrac(wider, y + 0.3 * sp, y + 1.2 * sp, shear, top) < 0.6

    tries = []
    for shear in SHEARS:
        ok = clear(top - 1.5 * sp, shear) & clear(staves[-1]['L'][4], shear)
        for s in staves:
            for ya, yb in ((s['L'][0], s['L'][4]), (s['L'][0], s['L'][0] + sp / 2), (s['L'][4] - sp / 2, s['L'][4])):
                ok &= vfrac(wide, ya, yb, shear, top) >= 0.9
            ok &= vfrac(blobs, s['L'][0], s['L'][4], shear, top) < 0.2
        tries.append((ok, [vfrac(wide, a['L'][4], b['L'][0], shear, top) for a, b in gaps],
                      [clear(a['L'][4], shear) & clear(b['L'][0] - 1.5 * sp, shear) for a, b in gaps]))
    found = sum(ok for ok, _, _ in tries) > 0
    for k in range(len(gaps)):
        joined = sum(ok & (inked[k] >= 0.9) for ok, inked, _ in tries) > 0
        for ok, inked, apart in tries:
            ok &= inked[k] >= 0.75 if joined.sum() > found.sum() / 2 else apart[k]
    found = sum(ok for ok, _, _ in tries) > 0
    xs = [x for x in np.nonzero(found)[0] if staves[0]['x0'] - sp <= x <= staves[0]['x1'] + sp]
    groups = []
    for x in xs:
        if groups and x - groups[-1][-1] <= 1.2 * sp:
            groups[-1].append(x)
        else:
            groups.append([x])
    return [int(np.mean(g)) for g in groups]


def analyse(path, with_bar_lines=True):
    g = cv2.imread(path, 0)
    if g is None:
        raise SystemExit(f'cannot read image {path}')
    sp = staff_spacing(g)
    if not sp:
        raise SystemExit(f'no staff lines found in {path}')
    z = int(np.ceil(12 / sp))
    ink = (flat(cv2.resize(g, None, fx=z, fy=z, interpolation=cv2.INTER_CUBIC), int(4 * sp * z)) < 0.7).astype(np.uint8)
    columns = []
    for a, b in page_columns(ink, sp * z):
        part = np.zeros_like(ink)
        part[:, a:b] = ink[:, a:b]
        columns.append(find_staves(part, sp * z))
    if not any(columns):
        raise SystemExit(f'no staves found in {path}')
    k = round(sp * z / 12)
    wide = cv2.dilate(ink, np.ones((1, 2 * k + 1), np.uint8))
    wider = cv2.dilate(ink, np.ones((1, 6 * k + 1), np.uint8))
    b = round(0.8 * sp * z)
    blobs = cv2.erode(cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((b, 1), np.uint8)), np.ones((1, b), np.uint8))
    blobs = cv2.dilate(blobs, np.ones((1, 2 * (b // 2) + 1), np.uint8))
    systems = []
    for staves in filter(None, columns):
        systems.append([staves[0]])
        for a, b in zip(staves, staves[1:]):
            lo, hi = max(min(a['x0'], b['x0']) - int(2 * sp * z), 0), min(a['x1'], b['x1']) + k
            joined = any(vfrac(wide, a['L'][4], b['L'][0], sh, a['L'][4])[lo:hi].max() >= 0.9 for sh in SHEARS)
            systems[-1].append(b) if joined else systems.append([b])
    out, H = [], g.shape[0]
    for st in systems:
        lines = [x // z for x in bar_lines(wide, wider, blobs, st, sp * z)] if with_bar_lines else []
        for s in st:
            s.update(x0=s['x0'] // z, x1=s['x1'] // z, L=(s['L'][:, ::z] + 0.5) / z - 0.5)
        x0, x1 = min(s['x0'] for s in st), max(s['x1'] for s in st)
        edges = [x0] + [x for x in lines if x0 + 2 * sp < x < x1 - 2 * sp] + [x1]
        if len(edges) > 2 and x1 - edges[-2] < 6 * sp and not any(x >= x1 - 2 * sp for x in lines):
            edges.pop()
        out.append(dict(staves=st, x0=x0, x1=x1, lines=lines, bars=list(zip(edges, edges[1:])), crossed=crossing(st),
                        sp=np.mean([(s['L'][4] - s['L'][0])[x0:x1].mean() / 4 for s in st])))
    for i, sy in enumerate(out):
        mid = (sy['x0'] + sy['x1']) // 2
        top, bottom = sy['staves'][0]['L'][0, mid], sy['staves'][-1]['L'][4, mid]
        before = i and out[i - 1]['staves'][-1]['L'][4, mid] < top
        after = i + 1 < len(out) and out[i + 1]['staves'][0]['L'][0, mid] > bottom
        above = 0.6 * (top - out[i - 1]['staves'][-1]['L'][4, mid]) if before else top
        below = 0.6 * (out[i + 1]['staves'][0]['L'][0, mid] - bottom) if after else H - bottom
        sy['pad'] = [min(9, d / sy['sp']) for d in (above, below)]
    mark_wide_boxes(out)
    return flat(g, int(4 * sp)), out


def mark_wide_boxes(systems):
    widths = [[(q - p) / sy['sp'] - (4 if n == 0 else 0) for n, (p, q) in enumerate(sy['bars'])] for sy in systems]
    full = [w for ws in widths for w in ws if w > 6]
    for sy, ws in zip(systems, widths):
        sy['wide'] = [n for n, w in enumerate(ws, 1) if len(full) > 2 and w > 1.7 * np.median(full)]


def layout(a):
    img, systems = analyse(a.image)
    H, W = img.shape
    f = 1600 / W
    ov = cv2.cvtColor(cv2.resize((img * 255).astype(np.uint8), None, fx=f, fy=f, interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_CUBIC), cv2.COLOR_GRAY2BGR)

    def at(x, y):
        return int(x * f), int(y * f)

    print(f'image {W}x{H}: {len(systems)} systems')
    for i, sy in enumerate(systems, 1):
        st = sy['staves']
        print(f"system {i}: x {sy['x0']}-{sy['x1']}, {len(st)} staves, staff spacing {sy['sp']:.1f} px, skew {100 * (st[0]['L'][2, sy['x1']] - st[0]['L'][2, sy['x0']]) / (sy['x1'] - sy['x0']):+.1f}%")
        for j, s in enumerate(st, 1):
            ya, yb = s['L'][:, s['x0']], s['L'][:, s['x1']]
            print(f'  staff {i}.{j}: rows {ya[0]:.0f}-{ya[4]:.0f} at the left end, {yb[0]:.0f}-{yb[4]:.0f} at the right end')
            xs = np.arange(s['x0'], s['x1'], 4)
            for k in (0, 4):
                cv2.polylines(ov, [np.stack([xs * f, s['L'][k, xs] * f], 1).astype(np.int32)], False, SURE, 2)
            x, y = at(s['x0'], ya[2])
            cv2.putText(ov, f'{i}.{j}', (max(0, x - 50), y + 6), FONT, 0.6, SURE, 2)
        print(f"  bar lines ({len(sy['lines'])}): {' '.join(map(str, sy['lines']))}")
        print(f"  bars ({len(sy['bars'])}): " + ', '.join(f'{n}: {p}-{q}' for n, (p, q) in enumerate(sy['bars'], 1)))
        for n in sy['wide']:
            print(f"  bar {n} {WIDE_BOX}")
        if sy['crossed']:
            print(f"  system {i}: {CROSSED}")
        ya, yb = at(0, st[0]['L'][0].min())[1] - 12, at(0, st[-1]['L'][4].max())[1] + 12
        for x in sy['lines']:
            cv2.line(ov, (at(x, 0)[0], ya), (at(x, 0)[0], yb), DOUBT, 2)
        for n, (p, q) in enumerate(sy['bars'], 1):
            cv2.putText(ov, f'{n} wide?' if n in sy['wide'] else str(n), (at((p + q) / 2, 0)[0] - 6, ya - 4), FONT, 0.6, DOUBT, 2)
    cv2.imwrite(a.out, ov)


def rectify(img, sy, scale, xa, xb):
    st, k = sy['staves'], scale / sy['sp']
    xs = xa + np.arange(int((xb - xa) * k)) / k
    cols = np.clip(xs.round().astype(int), 0, img.shape[1] - 1)
    T, B = [s['L'][0, cols] for s in st], [s['L'][4, cols] for s in st]
    tops = [sy['pad'][0] * scale + (t.mean() - T[0].mean()) * k for t in T]
    src = [T[0] - sy['pad'][0] * (B[0] - T[0]) / 4] + [v for tb in zip(T, B) for v in tb] + [B[-1] + sy['pad'][1] * (B[-1] - T[-1]) / 4]
    dst = [0] + [v for t in tops for v in (t, t + 4 * scale)] + [tops[-1] + (4 + sy['pad'][1]) * scale]
    pos = np.interp(np.arange(int(dst[-1])), dst, np.arange(len(dst)))
    i = np.minimum(pos.astype(int), len(dst) - 2)
    src = np.array(src)
    my = src[i] + (src[i + 1] - src[i]) * (pos - i)[:, None]
    mx = np.repeat(xs[None], len(my), 0)
    R = cv2.remap(img, mx.astype(np.float32), my.astype(np.float32), cv2.INTER_CUBIC, borderValue=1)
    return np.clip(R, 0, 1), xs, my, [t + 4 * scale for t in tops]


STRETCH_SAMPLES = 3
HEAD_OVAL = (23, 17)
SAMPLE_GAP = 0.75
FIT_SPAN = 1
SLOPE_LEAST, SLOPE_MOST = 0.8, 1.25
FIT_REACH = 1


def ledger_steps(ink, cx, out, edge, sign):
    rows = (edge + sign * np.arange(8, 10 * out + 7)).astype(int)
    rows = rows[(rows >= 0) & (rows < len(ink))]
    sides = []
    for side in (ink[rows, cx - 20:cx - 16], ink[rows, cx + 17:cx + 21]):
        on = np.diff(np.pad(side.any(1), 1).astype(np.int8))
        sides.append([8 + (p + q - 1) / 2 for p, q in zip(np.nonzero(on == 1)[0], np.nonzero(on == -1)[0]) if q - p <= 7])
    lines = [l for l in sides[0] if any(abs(l - r) <= 4 for r in sides[1])]
    if lines:
        return 2 * len(lines) + (10 * out - lines[-1]) / 10


def _one_oval_covers(whole, p, q):
    a, b = HEAD_OVAL[0] / 2, HEAD_OVAL[1] / 2
    (x1, y1), (x2, y2) = (p['x'] / 2, p['y'] / 2), (q['x'] / 2, q['y'] / 2)
    if abs(x1 - x2) >= 2 * a or abs(y1 - y2) >= 2 * b:
        return False
    ys, xs = np.mgrid[int(max(y1, y2) - b):int(min(y1, y2) + b) + 1, int(max(x1, x2) - a):int(min(x1, x2) + a) + 1]
    inside = (((xs - x1) / a) ** 2 + ((ys - y1) / b) ** 2 <= 1) & (((xs - x2) / a) ** 2 + ((ys - y2) / b) ** 2 <= 1)
    inside &= (ys >= 0) & (ys < whole.shape[0]) & (xs >= 0) & (xs < whole.shape[1])
    return bool(whole[ys[inside], xs[inside]].any())


def _one_per_head(heads, whole):
    kept = []
    for h in heads:
        twin = next((o for o in kept if o['shape'][0] == h['shape'][0] and o['shape'][1] != h['shape'][1] and _one_oval_covers(whole, o, h)), None)
        if twin:
            twin['step'] = (twin['step'] + h['step']) / 2
        else:
            kept.append(h)
    return kept


def find_heads(R, bottoms):
    s = S // 2
    small = cv2.resize(R, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    ink = (small < 0.65).astype(np.uint8)
    core = cv2.erode(ink, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 11)))
    whole = cv2.erode(ink, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, HEAD_OVAL))
    stems = cv2.morphologyEx((small < 0.85).astype(np.uint8), cv2.MORPH_OPEN, np.ones((30, 1), np.uint8))
    n, lab, stat, _ = cv2.connectedComponentsWithStats(core)
    heads, usual = [], np.median([a for _, _, w, h, a in stat[1:] if 8 <= h <= 20 and w <= 24] or [0])
    stretch = {}
    for k, (x, y, w, h, area) in enumerate(stat[1:], 1):
        if h < 8 or w > 44 or w > 24 and h < 18 or h <= 20 and area < 0.7 * usual:
            continue
        blob = lab[y:y + h, x:x + w] == k
        for side, band in enumerate(np.array_split(np.arange(w), 1 if w <= 24 else 2)):
            part = blob[:, band]
            inked = np.nonzero(part.any(1))[0]
            for rows in np.array_split(inked, max(1, round((len(inked) - 12) / 20) + 1)):
                ys, xs = np.nonzero(part[rows])
                cx, cy = x + band[0] + xs.mean(), y + rows[0] + ys.mean()
                if stems[max(0, int(cy - 12)):int(cy + 12), max(0, int(cx - 18)):int(cx + 18)].any():
                    j = int(np.argmin([abs(b / 2 - 2 * s - cy) for b in bottoms]))
                    step = (bottoms[j] / 2 - cy) / (s / 2)
                    out = step - 8 if step > 4 else -step
                    seen = ledger_steps(ink, int(cx), out, bottoms[j] / 2 - (4 * s if step > 4 else 0), -1 if step > 4 else 1) if out > 1.5 else None
                    counted = seen is not None and abs(seen - out) < 1.3
                    if counted and abs(seen - out) < SAMPLE_GAP:
                        stretch.setdefault((j, step > 4), []).append((out, seen))
                    heads.append(dict(x=2 * cx, y=2 * cy, staff=j, step=8 + (seen if counted else out) if step > 4 else -(seen if counted else out),
                                      loose=out > 1.5 and not counted, out=out, above=step > 4, shape=(k, side)))
    fits = {side: (min(o for o, _ in found), max(o for o, _ in found), np.polyfit(*zip(*found), 1)) for side, found in stretch.items()
            if len(found) >= STRETCH_SAMPLES and np.ptp([o for o, _ in found]) >= FIT_SPAN}
    for h in heads:
        lo, hi, (scale, shift) = fits.get((h['staff'], h['above']), (0, 0, (0, 0)))
        if h['loose'] and lo - FIT_REACH <= h['out'] <= hi + FIT_REACH and SLOPE_LEAST <= scale <= SLOPE_MOST:
            out = h['out'] * scale + shift
            h['step'] = 8 + out if h['above'] else -out
    heads = _one_per_head(heads, whole)
    for h in heads:
        r = round(h['step'])
        near = any(o is not h and np.hypot(o['x'] - h['x'], o['y'] - h['y']) < 1.3 * S for o in heads)
        h['doubt'] = ' '.join(w for w, bad in (('off', abs(h['step'] - r) > 0.3), ('ledger', h['loose']), ('touching', near)) if bad)
    return sorted(heads, key=lambda h: h['x'])


def pitch(step, clef, key={}):
    n = CLEF[clef] + step
    letter = 'CDEFGAB'[n % 7]
    return f"{letter}{key.get(letter, '')}{n // 7}"


def key_accidentals(text):
    m = re.fullmatch(r'0|([1-7])([#sbf])', text)
    if not m:
        raise SystemExit('write --key as the number of sharps or flats in the key signature, for example 3# or 2b, or 0 for none')
    if text == '0':
        return {}
    sharp = m[2] in '#s'
    return {l: '#' if sharp else 'b' for l in ('FCGDAEB' if sharp else 'BEADGCF')[:int(m[1])]}


def key_name(accidentals):
    return f"{len(accidentals)}{next(iter(accidentals.values()))}" if accidentals else '0'


def key_signs(img, sy, j):
    R, _, _, bottoms = rectify(img, sy, S, sy['x0'], min(img.shape[1], sy['x0'] + 18 * sy['sp']))
    top = int(max(0, bottoms[j] - 6 * S))
    ink = (R[top:int(bottoms[j] + 2 * S)] < 0.7).astype(np.uint8)
    lines = cv2.dilate(cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, int(1.5 * S)), np.uint8)), np.ones((3, 1), np.uint8))
    bare = ink & (1 - lines)
    staff_top = bottoms[j] - 4 * S - top
    strokes = [(x, y, w, h) for x, y, w, h, _ in sorted(cv2.connectedComponentsWithStats(
        cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((int(1.7 * S), 1), np.uint8)))[2][1:].tolist())
               if w <= 0.4 * S and h <= 3.4 * S and x >= 3.4 * S and 0.3 * S <= y + h - staff_top <= 5.5 * S]
    signs, k = [], 0
    while k < len(strokes) and strokes[k][0] - (signs[-1][1] if signs else 3.6 * S) <= 1.9 * S:
        x, y, w, h = strokes[k]
        pair = strokes[k + 1] if k + 1 < len(strokes) else None
        if pair and pair[0] - x <= 0.9 * S and abs(pair[1] - y) < 0.6 * S and abs(pair[3] - h) < 0.4 * S:
            signs.append(('#', pair[0]))
            k += 2
            continue
        right = bare[y:y + h, x + w + 2:min(x + w + int(0.7 * S), pair[0] - 1 if pair else len(bare[0]))]
        upper, lower = right[:h // 3].mean(), right[-(h // 3):].mean()
        if not (lower > 0.15 and upper < 0.5 * lower):
            break
        signs.append(('b', x))
        k += 1
    kinds = {kind for kind, _ in signs}
    return None if len(kinds) > 1 else f'{len(signs)}{kinds.pop()}' if signs else '0'


def printed_key(img, sy):
    counted = [key_signs(img, sy, j) for j in range(len(sy['staves']))]
    sure = [c for c in counted if c]
    return sure[0] if len(set(sure)) == 1 and sure[0] != '0' and len(sure) >= min(2, len(counted)) else None


def overlay(R, draw):
    base = cv2.cvtColor((R * 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)
    top = base.copy()
    draw(top)
    return np.where(R[..., None] > 0.6, top, base)


def rulers(crop, xs, ys):
    h, w = crop.shape[:2]
    out = np.full((h + 30, w + 60, 3), 255, np.uint8)
    out[30:, 60:] = crop
    step = next(v for v in (10, 20, 50, 100, 200, 500, 1000) if v * w / (xs[-1] - xs[0]) > 110)
    for m in range(int(xs[0] // step + 1) * step, int(xs[-1]), step):
        u = 60 + int(np.interp(m, xs, np.arange(w)))
        cv2.line(out, (u, 22), (u, 30), 0, 2)
        cv2.putText(out, f'x{m}', (u - 20, 18), FONT, 0.5, 0, 1)
    for m in range(int(ys[0] // step + 1) * step, int(ys[-1]), step):
        v = 30 + int(np.interp(m, ys, np.arange(h)))
        cv2.line(out, (52, v), (60, v), 0, 2)
        cv2.putText(out, f'y{m}', (2, v + 5), FONT, 0.45, 0, 1)
    return out


def label(a):
    img, systems = analyse(a.image)
    given = {len(clefs): clefs for clefs in (part.split(',') for part in a.clefs.split(';'))}
    opening, *later = a.key.split(',')
    keys = [(0, 0, key_accidentals(opening))]
    for change in later:
        m = re.fullmatch(r'(\d+)@(\d+)=(\S+)', change)
        if not m:
            raise SystemExit('write a key change as SYSTEM@X=KEY, for example --key 4#,2@672=5b')
        keys.append((int(m[1]), int(m[2]), key_accidentals(m[3])))
    keys.sort(key=lambda k: k[:2])
    changes = sorted((int(i), int(j), int(x), c) for i, j, x, c in re.findall(r'(\d+)\.(\d+)@(\d+)=(\w+)', a.change))
    if len(changes) != len(a.change.split(',')) - (not a.change) or ({c for *_, c in changes} | {c for clefs in given.values() for c in clefs}) - set(CLEF):
        raise SystemExit('clefs are G F C T; write changes as SYSTEM.STAFF@X=CLEF, for example 2.2@1450=G')
    os.makedirs(a.outdir, exist_ok=True)
    for i, sy in enumerate(systems, 1):
        st = sy['staves']
        if sy['crossed']:
            print(f'system {i}: SKIPPED, {CROSSED}')
            continue
        if len(st) not in given:
            print(f'system {i}: SKIPPED, the tool traced {len(st)} staves here but no --clefs list names {len(st)}; give one after a semicolon '
                  f"(for example {';'.join(map(','.join, given.values()))};{','.join(['G'] * len(st))}) to have crops and labels for this system")
            continue
        clefs = given[len(st)]
        pad = int(sy['sp'])
        R, xs, my, bottoms = rectify(img, sy, S, max(0, sy['x0'] - pad), min(img.shape[1], sy['x1'] + pad))
        heads = [h for h in find_heads(R, bottoms) if xs[min(int(h['x']), len(xs) - 1)] >= sy['x0'] + CLEF_ROOM * sy['sp']]
        marks = [[(0, clefs[j])] + [(x, c) for ci, cj, x, c in changes if (ci, cj) == (i, j + 1)] for j in range(len(st))]
        given[len(st)] = [m[-1][1] for m in marks]
        for h in heads:
            h['src'] = int(xs[min(int(h['x']), len(xs) - 1)])
            h['name'] = pitch(round(h['step']), [c for x, c in marks[h['staff']] if x <= h['src']][-1],
                              [k for si, x, k in keys if (si, x) <= (i, h['src'])][-1])

        def draw(im):
            for j, b in enumerate(bottoms):
                reach = min(6, int(sy['pad'][0]) if j == 0 else int((b - 4 * S - bottoms[j - 1]) / S / 2))
                below = min(6, int(sy['pad'][1]) if j == len(st) - 1 else int((bottoms[j + 1] - 4 * S - b) / S / 2))
                for n in [-n for n in range(1, reach + 1)] + list(range(5, 5 + below)):
                    cv2.line(im, (0, int(b - 4 * S + n * S)), (im.shape[1], int(b - 4 * S + n * S)), GUIDE, 1)
                for x, c in marks[j]:
                    u = int(np.searchsorted(xs, x))
                    cv2.putText(im, f'{i}.{j + 1} clef {c}', (u + 4, int(b - 4.4 * S)), FONT, 0.6, MARK, 2)
            for n, (p, q) in enumerate(sy['bars'], 1):
                cv2.putText(im, f'bar {n} wide?' if n in sy['wide'] else f'bar {n}', (int(np.searchsorted(xs, p)) + 8, 24), FONT, 0.8, MARK, 2)

        full = overlay(R, draw)
        for h in heads:
            at = (int(h['x'] + 0.4 * S), int(h['y'] - 0.45 * S))
            cv2.putText(full, h['name'], at, FONT, 0.65, (255, 255, 255), 5)
            cv2.putText(full, h['name'], at, FONT, 0.65, DOUBT if h['doubt'] else SURE, 2)
        opening_key = [k for si, x, k in keys if (si, x) <= (i, 0)][-1]
        in_force = [key_name(opening_key)] + [f'{key_name(k)} from x={x}' for si, x, k in keys if si == i and x]
        print(f"system {i}: key {' then '.join(in_force)}, " + ', '.join(f"staff {i}.{j + 1} clef " + ' then '.join(c if not x else f'{c} from x={x}' for x, c in m) for j, m in enumerate(marks)))
        if (counted := printed_key(img, sy)) and counted != key_name(opening_key):
            print(f"KEY DIFFERS in system {i}: {KEY_DIFFERS.format(count=counted[:-1], signs=('sharp' if counted[-1] == '#' else 'flat') + 's' * (counted != f'1{counted[-1]}'), given=key_name(opening_key))}")
        wide, parts = 1700 * sy['sp'] / S, []
        for n, (p, q) in enumerate(sy['bars'], 1):
            cuts = np.linspace(p, q, int(np.ceil((q - p) / wide)) + 1)
            parts += [(n, c0, c1) for c0, c1 in zip(cuts, cuts[1:])]
        groups = [[parts[0]]]
        for part in parts[1:]:
            if part[2] - groups[-1][0][1] <= wide:
                groups[-1].append(part)
            else:
                groups.append([part])
        for k, g in enumerate(groups, 1):
            u0, u1 = (int(np.searchsorted(xs, x)) for x in (g[0][1] - pad, g[-1][2] + pad))
            for j0 in range(0, len(st), 2):
                j1 = min(j0 + 2, len(st)) - 1
                v0 = 0 if j0 == 0 else int((bottoms[j0 - 1] + bottoms[j0] - 4 * S) / 2 - 2 * S)
                v1 = len(R) if j1 == len(st) - 1 else int((bottoms[j1] + bottoms[j1 + 1] - 4 * S) / 2 + 2 * S)
                name = f'{a.outdir}/s{i}_{k}' + (f'_staves{j0 + 1}-{j1 + 1}.png' if len(st) > 2 else '.png')
                cv2.imwrite(name, rulers(full[v0:v1, u0:u1], xs[u0:u1], my[v0:v1, u0]))
                print(f' crop {name}: bars {g[0][0]}-{g[-1][0]}, x {int(g[0][1])}-{int(g[-1][2])}, staves {i}.{j0 + 1}-{i}.{j1 + 1}')
        for n, (p, q) in enumerate(sy['bars'], 1):
            print(f' bar {n} (x {p}-{q})' + (f' {WIDE_BOX}' if n in sy['wide'] else ''))
            for j in range(len(st)):
                chords = []
                for h in [h for h in heads if h['staff'] == j and p <= h['src'] < q]:
                    if chords and h['x'] - chords[-1][0]['x'] < 1.4 * S:
                        chords[-1].append(h)
                    else:
                        chords.append([h])
                words = [f"x{c[0]['src']} " + '+'.join(h['name'] + (f"?({h['doubt']})" if h['doubt'] else '') for h in sorted(c, key=lambda h: -h['y'])) for c in chords]
                print(f'  {i}.{j + 1}: ' + ' | '.join(words))


def plain_picture(img, area=None, f=None):
    H, W = img.shape[:2]
    x0, x1, y0, y1 = area or (0, W, 0, H)
    if not (0 <= x0 < x1 <= W and 0 <= y0 < y1 <= H):
        raise SystemExit(f'the area must lie inside the page, which is {W} pixels wide and {H} pixels high')
    f = f or max(1, min(4, 1400 / max(x1 - x0, y1 - y0)))
    crop = cv2.resize(img[y0:y1, x0:x1], None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC)
    crop = cv2.cvtColor(crop, cv2.COLOR_GRAY2BGR) if crop.ndim == 2 else crop
    return rulers(crop, np.linspace(x0, x1, crop.shape[1]), np.linspace(y0, y1, crop.shape[0]))


def pieces(a0, a1, most, overlap):
    count = int(np.ceil((a1 - a0) / most))
    edges = np.linspace(a0, a1, count + 1).astype(int)
    return [(max(a0, p - overlap), min(a1, q + overlap)) for p, q in zip(edges, edges[1:])]


def plain_tiles(area, sp):
    x0, x1, y0, y1 = area
    f = max(min(4, 1400 / max(x1 - x0, y1 - y0)), READING / sp)
    most, overlap = int(SHOWN_MOST / f), int(sp)
    return f, [(a, b, c, d) for c, d in pieces(y0, y1, most, overlap) for a, b in pieces(x0, x1, most, overlap)]


def plain(a):
    img = cv2.imread(a.image)
    if img is None:
        raise SystemExit(f'cannot read image {a.image}')
    cv2.imwrite(a.out, plain_picture(img, a.area))
    print(f'{a.out}: {PLAIN}')


def zoom(a):
    img, systems = analyse(a.image)
    xm, ym = (a.x0 + a.x1) // 2, (a.y0 + a.y1) / 2
    sy = min(systems, key=lambda sy: min(abs(s['L'][2, xm] - ym) for s in sy['staves']))
    j = int(np.argmin([abs(s['L'][2, xm] - ym) for s in sy['staves']]))
    scale = max(READING, min(100, int(1400 * sy['sp'] / max(a.x1 - a.x0, a.y1 - a.y0))))
    parts = pieces(a.x0, a.x1, int(SHOWN_MOST * sy['sp'] / scale), int(sy['sp']))
    for k, (x0, x1) in enumerate(parts, 1):
        out = a.out if len(parts) == 1 else a.out.replace('.png', f'-{k}.png')
        zoom_picture(img, systems, sy, j, scale, x0, x1, a.y0, a.y1, a.clef, out)


def zoom_picture(img, systems, sy, j, scale, x0, x1, y0, y1, clef, out_file):
    R, xs, my, bottoms = rectify(img, sy, scale, x0, x1)
    v0, v1 = (int(np.interp(y, my[:, 0], np.arange(len(my)))) for y in (y0, y1))
    rows = [(n, int(bottoms[j] - n * scale / 2)) for n in range(-16, 26, 2) if v0 + 10 < bottoms[j] - n * scale / 2 < v1 - 10]

    def draw(im):
        for n, y in rows:
            cv2.line(im, (0, y), (im.shape[1], y), MARK if 0 <= n <= 8 else GUIDE, 1)

    out = rulers(overlay(R, draw)[v0:v1], xs, my[v0:v1, 0])
    out = np.hstack([out, np.full((len(out), 110, 3), 255, np.uint8)])
    for n, y in rows:
        text = pitch(n, clef) if clef else f'line {n // 2 + 1}' if 0 <= n <= 8 else f'ledger {(n - 8) // 2 if n > 0 else n // 2:+d}'
        cv2.putText(out, text, (out.shape[1] - 104, y - v0 + 36), FONT, 0.6, MARK if 0 <= n <= 8 else DOUBT, 2)
    cv2.imwrite(out_file, out)
    print(f'{out_file}: x {x0}-{x1}, guide lines belong to staff {next(k for k, other in enumerate(systems, 1) if other is sy)}.{j + 1}')


def partly_tied(voices):
    found, before = [], {}
    for bar, lines in voices:
        for label in set(before) - {label for label, _ in lines}:
            del before[label]
        for label, tokens in lines:
            for token in tokens:
                sign = note_rules.MARKED.fullmatch(token)
                if token.isdigit() or note_rules.CLEF.fullmatch(token) or note_rules.OCTAVE_LINE.fullmatch(token) or sign[2].startswith(('g', 'u')):
                    continue
                names = sign[2].split('+')
                struck = {name.rstrip('~') for name in names}
                where, chord = before.get(label, ('', []))
                loose = [name for name in chord if '~' not in name and name in struck]
                if loose and any('~' in name for name in chord):
                    found.append(f"{where} {label}: {'+'.join(chord)} ties only {' and '.join(name[:-1] for name in chord if '~' in name)}; the next chord "
                                 f"has {' and '.join(loose)} again: look for an arc at each, and write ~ after each pitch that has one")
                before[label] = (bar, names)
    return found


def back_to_the_key(voices, signatures):
    found, held = [], set()
    for (bar, lines), signature in zip(voices, signatures):
        written = []
        for label, tokens in lines:
            staff, at, duration = int(label.split('.')[0]), 0, 0
            for token in tokens:
                if token.isdigit():
                    duration = int(token)
                    continue
                if note_rules.CLEF.fullmatch(token) or note_rules.OCTAVE_LINE.fullmatch(token):
                    continue
                names = note_rules.MARKED.fullmatch(token)[2]
                grace = names.startswith(('g', 'u'))
                for name in names.lstrip('gu').split('+') if names != 'r' else []:
                    pitch = name.rstrip('~')
                    if not note_rules.NAMED_PITCH.fullmatch(pitch):
                        continue
                    if grace or (label, pitch) not in held:
                        written.append((at, not grace, label, staff, pitch))
                if not grace:
                    held = {(voice, name) for voice, name in held if voice != label} | {(label, name[:-1]) for name in names.split('+') if name.endswith('~')}
                    at += duration
        last = {}
        for _, _, label, staff, pitch in sorted(written, key=lambda note: note[:2]):
            place, sign = (staff, pitch[0], pitch[-1]), pitch[1:-1]
            if sign != last.get(place, sign) and sign == signature(staff).get(pitch[0], ''):
                earlier = f'{pitch[0]}{last[place]}{pitch[-1]}'
                found.append(f'{bar} {label}: {pitch} comes after {earlier} in this bar: find the sign printed at this {pitch}; without one it is {earlier}')
            last[place] = sign
    return found


def check(a):
    text = open(a.file).read()
    if answer := re.match(r'\s*(NOT READ page=[1-9]\d*:|NO MUSIC\b)', text):
        print(f'0 errors; {answer[1]} is a whole answer without notes: ' + ('right only for a page whose note heads cannot be seen even in a close-up of one bar (tool.md, step 7)' if 'READ' in answer[1] else 'right only for a page with no music on it'))
        return
    found = note_rules.problems(text)
    for problem in found:
        print(problem)
    lines = text.strip().splitlines()
    head = re.fullmatch(r'N1 page=[1-9]\d* div=([1-9]\d*) ts=([1-9]\d*)/([1-9]\d*)\?? ks=(0|[1-7][sf])', lines[0].strip()) if lines else None
    notes = 0
    if head:
        div = int(head[1])

        full, opening, bar = div * 4 * int(head[2]) // int(head[3]), head[4], None
        keys, sig, clefs, figures, tied, voices, signatures = {}, key_accidentals(opening), {}, {}, {}, [], []
        for line in filter(None, map(str.strip, lines[1:])):
            if stated := note_rules.staff_key(line):
                keys[stated[0]] = key_accidentals(stated[1])
                if signatures:
                    signatures[-1] = (lambda staff, own=dict(keys), key=sig: own.get(staff, key))
                continue
            m = re.fullmatch(r'(m\d+) len=(\d+)((?: (?:ts=[1-9]\d*/[1-9]\d*|ks=(?:0|[1-7][sf])|rep=\S+|ending=\S+|no=\S+))*)', line)
            if m:
                bar, length = m[1], int(m[2])
                for kind, value in re.findall(r'(ts|ks)=(\S+)', m[3]):
                    if kind == 'ks':
                        sig = key_accidentals(value)
                    else:
                        full = div * 4 * int(value.split('/')[0]) // int(value.split('/')[1])
                if length > full:
                    print(f'{bar}: NOTE len={length} is longer than a full bar of {full}: look for a missed bar line, and for a run of notes that is a tuplet; it is right only where the print leaves the beat, as in a cadenza in small notes')
                elif length != full:
                    print(f'{bar}: NOTE len={length} but a full bar is {full}; only a pickup or a bar split in two may be shorter: by a repeat sign, by the page turn, or by the end of a line or a double bar line (its second part then takes the same number)')
                voices.append((bar, []))
                signatures.append(lambda staff, own=dict(keys), key=sig: own.get(staff, key))
                continue
            m = re.fullmatch(r'(\d+\.\d+):(.*)', line)
            if not m or bar is None:
                continue
            voices[-1][1].append((m[1], m[2].split()))
            staff = int(m[1].split('.')[0])
            staff_sig = keys.get(staff, sig)
            figure = ' '.join(t for t in m[2].split() if not note_rules.CLEF.fullmatch(t))
            for shape in {figure} | {t.lstrip('gu').replace('~', '') for t in figure.split() if t.count('+') >= 2}:
                if re.search(r'[A-G]', shape) and bar not in figures.setdefault((m[1], shape), []):
                    figures[(m[1], shape)].append(bar)
            for t in m[2].split():
                if clef := note_rules.CLEF.fullmatch(t):
                    if clef[2] and clefs.get(staff) == clef[1]:
                        print(f'{bar} {m[1]}: NOTE {t} after clef={clef[1]} on this staff: {OCTAVE_CLEF}')
                    clefs[staff] = clef[1] + (clef[2] or '') + (clef[3] or '')
                pitches = re.findall(r'(([A-G])(##?|bb?)?\d)(~?)', t)
                grace = t.lstrip('(').startswith(('g', 'u'))
                for name, letter, acc, _ in pitches:
                    if acc != staff_sig.get(letter, '') and (grace or name not in tied.get(m[1], ())):
                        print(f'{bar} {m[1]}: {name} departs from the key signature: find its printed accidental')
                        notes += 1
                if (sign := note_rules.MARKED.fullmatch(t)) and sign[2] == 'r':
                    tied[m[1]] = set()
                elif pitches and not grace:
                    tied[m[1]] = {name for name, _, _, held in pitches if held}
        for reminder in [] if found else partly_tied(voices) + back_to_the_key(voices, signatures):
            print(reminder)
        for (voice, figure), bars in sorted(figures.items(), key=lambda item: -len(item[1]))[:1]:
            if len(bars) >= SAME_FIGURE_BARS:
                print(f"{voice}: SAME FIGURE in {len(bars)} bars ({', '.join(bars)}): {figure[:80]}. {SAME_FIGURE}")
    print(f'{len(found)} errors, {notes} pitches outside the key signature')


def pages(a):
    import pypdfium2
    os.makedirs(a.outdir, exist_ok=True)
    pdf = pypdfium2.PdfDocument(a.file)
    for number, page in enumerate(pdf, 1):
        page.render(scale=PAGE_WIDTH / page.get_width()).to_pil().convert('RGB').save(os.path.join(a.outdir, f'page{number}.png'))
    print(f'{len(pdf)} pages written to {a.outdir}')


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    for name, run, args in (('layout', layout, ['image', 'out']), ('label', label, ['image', 'outdir']),
                            ('zoom', zoom, ['image', 'x0', 'x1', 'y0', 'y1', 'out']), ('check', check, ['file']),
                            ('plain', plain, ['image', 'out']), ('pages', pages, ['file', 'outdir'])):
        p = sub.add_parser(name)
        for arg in args:
            p.add_argument(arg, type=int if arg[0] in 'xy' else str)
        p.set_defaults(run=run)
    sub.choices['label'].add_argument('--clefs', required=True, help='one clef per staff of a system, top to bottom: G F C T, e.g. G,F')
    sub.choices['label'].add_argument('--change', default='', help='clef changes SYSTEM.STAFF@X=CLEF separated by commas, e.g. 2.2@1450=G,3.2@900=F')
    sub.choices['label'].add_argument('--key', default='0', help='key signature added to the labels, e.g. 3# or 2b, then changes SYSTEM@X=KEY, e.g. 4#,2@672=5b')
    sub.choices['zoom'].add_argument('--clef', choices=list(CLEF))
    sub.choices['plain'].add_argument('--area', type=int, nargs=4, metavar=('X0', 'X1', 'Y0', 'Y1'), help='a close-up of this area instead of the whole page')
    a = ap.parse_args()
    a.run(a)
