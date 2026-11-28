"""Cleaner Tahap 1 (aktifkan dengan: python trace2eps.py --clean)

Bekerja di SVG hasil VTracer (mode cutout: path tidak saling menimpa).
Langkah:
  1. Buang latar polos (path terbesar berwarna hampir putih/abu muda yang menutupi kanvas)
  2. Gabung warna yang hampir sama (jarak Lab < MERGE_DELTA) ke warna wakil
  3. Segmen kurva yang sebenarnya lurus -> garis, lalu gabung garis yang segaris (kurangi node)
  4. Gabung semua path dengan warna sama jadi satu path (satu layer per warna)
Tidak ada simetri / ellipse fitting (itu Tahap 2-3).
"""
from __future__ import annotations

import math
import re
from pathlib import Path

MERGE_DELTA = 2.5      # ambang gabung warna (CIE76 Lab). Lebih besar = warna lebih sedikit
STRAIGHT_TOL = 0.35    # px: kontrol kurva dalam jarak ini dari garis = dianggap lurus
COLLINEAR_TOL = 0.30   # px: titik tengah dalam jarak ini dari garis = dibuang
MIN_AREA = 0.0         # px^2: path lebih kecil dibuang (0 = nonaktif; hati-hati, bisa membuat lubang)
REMOVE_BG = True
SLIVER_REL = 0.0015         # bentuk luar (bukan lubang) lebih tipis dari ukuran gambar x ini dibuang: sliver anti-aliasing penyebab tepi kasar; 0 = mati
THIN_REL = 0.0              # bentuk yang lebih tipis dari (ukuran gambar x ini) dibuang: itu sliver anti-aliasing di tepi garis
DARK_SNAP = 26.0        # abu gelap netral dalam jarak ini dari hitam terdalam di gambar -> dijadikan hitam itu (0 = mati)
NOSTROKE_L = 22.0       # layer lebih gelap dari ini (kecerah L*) tidak diberi garis tepi: tergambar paling atas, geometrinya tetap
SMOOTH = True           # haluskan tepi bergerigi (resample -> kunci sudut -> Taubin -> fit Bezier); lihat smooth.py
GROW = True            # trapping tanpa stroke: bentuk dilebarkan secara geometri (node tetap), jadi EPS tidak punya path ganda fill+stroke
SPLIT_OBJECTS = True    # satu <path> per objek (bukan satu compound path besar per warna); lubang tetap ikut induknya
UNDERLAY = False        # alas: lapisan paling bawah berwarna tergelap = gabungan kontur luar semua bentuk, menutup celah putih
DARK_TRAP_REL = 0.0006  # garis tepi tipis untuk layer gelap (L* < NOSTROKE_L); 0 = mati
TRAP_REL = 0.0010       # trapping: garis tepi sewarna selebar (ukuran gambar x ini) menutup celah antar bentuk; 0 = mati
SNAP_AXIS = False      # EKSPERIMEN: bisa menimbulkan celah 1px antar bentuk bertetangga -> default mati
SNAP_ANGLE = 1.2       # derajat: garis yang miring kurang dari ini dari horizontal/vertikal dilurusin
SNAP_MIN_LEN = 6.0     # px: hanya segmen sepanjang ini yang dilurusin
FIT_ELLIPSE = True     # cocokkan bentuk tertutup yang hampir elips/lingkaran
ELLIPSE_TOL_ABS = 0.7  # px: simpangan maksimum bentuk dari elips
ELLIPSE_TOL_REL = 0.012  # ... atau fraksi dari sqrt(a*b), ambil yang lebih besar
KAPPA = 0.5522847498
SNAP_GRID = 0.5        # px: garis yang diluruskan dikunci ke kelipatan ini (tepi bersama jatuh ke nilai sama)

_NUM = re.compile(r"-?\d*\.?\d+(?:e-?\d+)?", re.I)
_PATH = re.compile(r"<path\b([^>]*?)/>", re.S)
_ATTR = re.compile(r'([\w:-]+)="([^"]*)"')


def _hex_rgb(h: str):
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _lab(rgb):
    def f(c):
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (f(c) for c in rgb)
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883
    g_ = lambda t: t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
    fx, fy, fz = g_(x), g_(y), g_(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def _dist(a, b):
    return math.dist(a, b)


def parse_subpaths(d: str, dx: float, dy: float):
    """-> list[(start, [("C", c1, c2, p) | ("L", p)], closed)] dengan translate sudah ditempel."""
    toks = re.findall(r"[MCLZmclz]|-?\d*\.?\d+(?:e-?\d+)?", d)
    subs, cur, i, cmd = [], None, 0, None
    pt = lambda a, b: (float(a) + dx, float(b) + dy)
    while i < len(toks):
        t = toks[i]
        if t in "MCLZmclz":
            cmd = t.upper()
            i += 1
            if cmd == "Z":
                if cur:
                    cur[2] = True
                    subs.append(cur)
                    cur = None
                continue
        if cmd == "M":
            if cur:
                subs.append(cur)
            cur = [pt(toks[i], toks[i + 1]), [], False]
            i += 2
            cmd = "L"  # koordinat tambahan setelah M = lineto
        elif cmd == "C":
            cur[1].append(("C", pt(toks[i], toks[i + 1]), pt(toks[i + 2], toks[i + 3]), pt(toks[i + 4], toks[i + 5])))
            i += 6
        elif cmd == "L":
            cur[1].append(("L", pt(toks[i], toks[i + 1])))
            i += 2
        else:
            i += 1
    if cur:
        subs.append(cur)
    return subs


def _pt_line_dist(p, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L = math.hypot(dx, dy)
    if L < 1e-9:
        return math.dist(p, a)
    return abs((p[0] - ax) * dy - (p[1] - ay) * dx) / L


def _between(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dy * dy
    if L2 < 1e-12:
        return True
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2
    return -0.05 <= t <= 1.05


def simplify_sub(sub):
    """Kurva lurus -> L, gabung L segaris. Kembalikan (sub_baru, node_sebelum, node_sesudah)."""
    start, segs, closed = sub
    n0 = len(segs)
    cur = start
    out = []
    for s in segs:
        if s[0] == "C":
            _, c1, c2, p = s
            if (_pt_line_dist(c1, cur, p) <= STRAIGHT_TOL and _pt_line_dist(c2, cur, p) <= STRAIGHT_TOL
                    and _between(c1, cur, p) and _between(c2, cur, p)):
                s = ("L", p)
        if s[0] == "L" and math.dist(cur, s[1]) < 1e-6:
            cur = s[1]
            continue
        out.append(s)
        cur = s[-1]
    # gabung L-L yang segaris (titik tengah di antara & dekat garis)
    merged = []   # list segmen
    starts = []   # titik awal tiap segmen di merged
    pos = start
    for s in out:
        if s[0] == "L" and merged and merged[-1][0] == "L":
            ps = starts[-1]
            if _pt_line_dist(pos, ps, s[1]) <= COLLINEAR_TOL and _between(pos, ps, s[1]):
                merged[-1] = ("L", s[1])
                pos = s[1]
                continue
        starts.append(pos)
        merged.append(s)
        pos = s[-1]
    return [start, merged, closed], n0, len(merged)


def _sample_poly(sub, steps=16):
    start, segs, _ = sub
    pts, cur = [start], start
    for sg in segs:
        if sg[0] == "L":
            pts.append(sg[1])
        else:
            _, c1, c2, p = sg
            for k in range(1, steps + 1):
                t = k / steps
                u = 1 - t
                pts.append((u**3 * cur[0] + 3*u*u*t * c1[0] + 3*u*t*t * c2[0] + t**3 * p[0],
                            u**3 * cur[1] + 3*u*u*t * c1[1] + 3*u*t*t * c2[1] + t**3 * p[1]))
        cur = sg[-1]
    if len(pts) > 1 and math.dist(pts[0], pts[-1]) < 1e-6:
        pts.pop()
    return pts


def fit_ellipse(sub):
    """Kembalikan sub baru (4 kurva Bezier) kalau bentuknya hampir elips; kalau tidak, None.
    Memakai momen area poligon (tepat untuk elips) -> tanpa numpy."""
    if not sub[2] or len(sub[1]) < 3:
        return None
    pts = _sample_poly(sub)
    n = len(pts)
    if n < 8:
        return None
    A = Sx = Sy = Ixx = Iyy = Ixy = 0.0
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        cr = x1 * y2 - x2 * y1
        A += cr
        Sx += (x1 + x2) * cr
        Sy += (y1 + y2) * cr
        Ixx += (x1*x1 + x1*x2 + x2*x2) * cr
        Iyy += (y1*y1 + y1*y2 + y2*y2) * cr
        Ixy += (x1*y2 + 2*x1*y1 + 2*x2*y2 + x2*y1) * cr
    if abs(A) < 1e-6:
        return None
    area = A / 2
    cx, cy = Sx / (3 * A), Sy / (3 * A)
    mxx = Ixx / (6 * A) - cx * cx   # varians x
    myy = Iyy / (6 * A) - cy * cy
    mxy = Ixy / (12 * A) - cx * cy
    tr, det = mxx + myy, mxx * myy - mxy * mxy
    disc = math.sqrt(max(tr * tr / 4 - det, 0))
    l1, l2 = tr / 2 + disc, tr / 2 - disc
    if l2 <= 0:
        return None
    a, b = 2 * math.sqrt(l1), 2 * math.sqrt(l2)
    if b < 1.5 or abs(abs(area) - math.pi * a * b) > 0.06 * abs(area):
        return None
    th = 0.5 * math.atan2(2 * mxy, mxx - myy)
    if (a - b) / a < 0.03:           # lingkaran
        a = b = (a + b) / 2
        th = 0.0
    ct, st = math.cos(th), math.sin(th)
    tol = max(ELLIPSE_TOL_ABS, ELLIPSE_TOL_REL * math.sqrt(a * b))
    for x, y in pts:
        u, v = (x - cx) * ct + (y - cy) * st, -(x - cx) * st + (y - cy) * ct
        if abs(math.hypot(u / a, v / b) - 1) * math.sqrt(a * b) > tol:
            return None
    sgn = 1 if area > 0 else -1
    u0 = (sub[0][0] - cx) * ct + (sub[0][1] - cy) * st
    v0 = -(sub[0][0] - cx) * st + (sub[0][1] - cy) * ct
    t0 = math.atan2(v0 / b, u0 / a)

    def P(t):
        u, v = a * math.cos(t), b * math.sin(t)
        return (cx + u * ct - v * st, cy + u * st + v * ct)

    def D(t):
        u, v = -a * math.sin(t), b * math.cos(t)
        return (u * ct - v * st, u * st + v * ct)

    segs, h = [], sgn * math.pi / 2
    for k in range(4):
        ta, tb = t0 + k * h, t0 + (k + 1) * h
        pa, pb, da, db = P(ta), P(tb), D(ta), D(tb)
        f = sgn * KAPPA
        segs.append(("C", (pa[0] + f * da[0], pa[1] + f * da[1]), (pb[0] - f * db[0], pb[1] - f * db[1]), pb))
    return [P(t0), segs, True]


def _grid(v):
    return round(v / SNAP_GRID) * SNAP_GRID


def _key(p):
    return (round(p[0], 2), round(p[1], 2))


def _vertices(sub):
    start, segs, closed = sub
    V = [start] + [sg[-1] for sg in segs]
    last = len(segs) if (closed and math.dist(V[-1], V[0]) < 1e-6) else None
    return V, last


def snap_collect(sub, want):
    """Kumpulkan target pelurusan ke `want` (global, kunci = koordinat simpul ASLI + sumbu).
    Simpul yang berimpit di banyak bentuk memakai target yang sama -> tepi bersama tidak berjarak."""
    segs = sub[1]
    V, _ = _vertices(sub)
    sa = math.sin(math.radians(SNAP_ANGLE))
    n = 0
    for i, sg in enumerate(segs):
        if sg[0] != "L":
            continue
        p0, p1 = V[i], V[i + 1]
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        L = math.hypot(dx, dy)
        if L < SNAP_MIN_LEN:
            continue
        if abs(dx) > abs(dy) and abs(dy) <= L * sa:
            ax, val = 1, _grid((p0[1] + p1[1]) / 2)
        elif abs(dy) >= abs(dx) and abs(dx) <= L * sa:
            ax, val = 0, _grid((p0[0] + p1[0]) / 2)
        else:
            continue
        for p in (p0, p1):
            want.setdefault((_key(p), ax), []).append(val)
        n += 1
    return n


def snap_apply(sub, want):
    """Terapkan target global ke satu bentuk; titik kontrol kurva ikut bergeser. -> (sub, jumlah simpul bergeser)."""
    start, segs, closed = sub
    V, last = _vertices(sub)
    newV, moved = [], 0
    for p in V:
        q = list(p)
        for ax in (0, 1):
            vals = want.get((_key(p), ax))
            if vals:
                q[ax] = sum(vals) / len(vals)
        if q != list(p):
            moved += 1
        newV.append(tuple(q))
    if last is not None:
        newV[last] = newV[0]
    if not moved:
        return sub, 0
    out = []
    for i, sg in enumerate(segs):
        end = newV[i + 1]
        if sg[0] == "L":
            out.append(("L", end))
        else:
            _, c1, c2, p = sg
            d0 = (newV[i][0] - V[i][0], newV[i][1] - V[i][1])
            d1 = (end[0] - p[0], end[1] - p[1])
            out.append(("C", (c1[0] + d0[0], c1[1] + d0[1]), (c2[0] + d1[0], c2[1] + d1[1]), end))
    return [newV[0], out, closed], moved


def thickness(subs):
    """Ketebalan rata-rata sebuah path (2 x luas bersih / keliling). Rendah = sliver tipis."""
    area = 0.0
    per = 0.0
    for sub in subs:
        pts = _sample_poly(sub, 8)
        n = len(pts)
        if n < 3:
            continue
        a = 0.0
        for i in range(n):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % n]
            a += x1 * y2 - x2 * y1
            per += math.hypot(x2 - x1, y2 - y1)
        area += a / 2
    return 2 * abs(area) / per if per else 0.0


def sub_area(sub):
    """Luas (shoelace pada titik kontrol - cukup untuk perkiraan)."""
    pts = [sub[0]] + [s[-1] for s in sub[1]]
    a = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        a += x1 * y2 - x2 * y1
    return a / 2


def _reverse_sub(sub):
    """Balik arah sub-path [start, segs, closed] (kurva ikut dibalik)."""
    start, segs, closed = sub
    pts = [start] + [sg[-1] for sg in segs]
    out = []
    for i in range(len(segs) - 1, -1, -1):
        sg = segs[i]
        if sg[0] == "L":
            out.append(("L", pts[i]))
        else:
            out.append(("C", sg[2], sg[1], pts[i]))
    return [pts[-1], out, closed]


def fmt(v: float) -> str:
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def write_d(subs) -> str:
    parts = []
    for start, segs, closed in subs:
        parts.append(f"M{fmt(start[0])} {fmt(start[1])}")
        for s in segs:
            if s[0] == "L":
                parts.append(f"L{fmt(s[1][0])} {fmt(s[1][1])}")
            else:
                parts.append("C" + " ".join(f"{fmt(p[0])} {fmt(p[1])}" for p in s[1:]))
        if closed:
            parts.append("Z")
    return " ".join(parts)


def _in_poly(pt, poly):
    x, y = pt
    ins = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi:
            ins = not ins
        j = i
    return ins


def _unit(v):
    n = math.hypot(v[0], v[1])
    return (v[0] / n, v[1] / n) if n > 1e-9 else None


def grow_sub(sub, d, sign=1.0):
    """Geser tiap anchor sejauh d searah normal luar (handle ikut digeser); jumlah node tetap."""
    start, segs, closed = sub
    n = len(segs)
    if n < 3 or d <= 0:
        return sub
    pts = [start] + [sg[-1] for sg in segs]
    if closed or math.dist(pts[0], pts[-1]) < 1e-6:
        pts = pts[:-1]          # anchor terakhir = anchor awal
    m = len(pts)
    if m < 3:
        return sub
    def out_dir(i):             # arah tangen keluar dari anchor i
        sg = segs[i % n]
        t = _unit((sg[1][0] - pts[i][0], sg[1][1] - pts[i][1])) if sg[0] == "C" else None
        if t is None:
            t = _unit((sg[-1][0] - pts[i][0], sg[-1][1] - pts[i][1]))
        return t
    def in_dir(i):              # arah tangen masuk ke anchor i
        sg = segs[(i - 1) % n]
        prev = pts[(i - 1) % m]
        t = _unit((pts[i][0] - sg[2][0], pts[i][1] - sg[2][1])) if sg[0] == "C" else None
        if t is None:
            t = _unit((pts[i][0] - prev[0], pts[i][1] - prev[1]))
        return t
    vec = []
    for i in range(m):
        t1, t2 = in_dir(i), out_dir(i)
        if t1 is None and t2 is None:
            vec.append((0.0, 0.0)); continue
        t1 = t1 or t2
        t2 = t2 or t1
        n1 = (t1[1] * sign, -t1[0] * sign)
        n2 = (t2[1] * sign, -t2[0] * sign)
        dot = n1[0] * n2[0] + n1[1] * n2[1]
        bis = _unit((n1[0] + n2[0], n1[1] + n2[1]))
        if bis is None:
            vec.append((n1[0] * d, n1[1] * d)); continue
        k = 1.0 / max(1.0 + dot, 0.5) if dot > -0.5 else 1.0     # miter dibatasi
        k = min(k, 2.0)
        vec.append((bis[0] * d * k, bis[1] * d * k))
    sh = lambda p, v: (p[0] + v[0], p[1] + v[1])
    ns = []
    for i, sg in enumerate(segs):
        va, vb = vec[i % m], vec[(i + 1) % m]
        if sg[0] == "L":
            ns.append(("L", sh(sg[1], vb)))
        else:
            ns.append(("C", sh(sg[1], va), sh(sg[2], vb), sh(sg[3], vb)))
    return [sh(start, vec[0]), ns, closed]


def split_compounds(subs):
    """Pecah daftar sub-path satu warna jadi objek terpisah: [[outer, hole, hole...], ...]."""
    if len(subs) <= 1:
        return [list(subs)] if subs else []
    ar = [sub_area(x) for x in subs]
    big = max(range(len(ar)), key=lambda k: abs(ar[k]))
    sg = ar[big] > 0
    outers = [k for k in range(len(subs)) if (ar[k] > 0) == sg]
    holes = [k for k in range(len(subs)) if (ar[k] > 0) != sg]
    groups = {k: [subs[k]] for k in outers}
    if holes:
        polys = {k: _sample_poly(subs[k], 6) for k in outers}
        order = sorted(outers, key=lambda k: abs(ar[k]))      # induk terkecil yang memuat lubang
        for h in holes:
            p = subs[h][0]
            for k in order:
                if abs(ar[k]) > abs(ar[h]) and _in_poly(p, polys[k]):
                    groups[k].append(subs[h])
                    break
            else:
                groups[h] = [subs[h]]                         # tak ada induk: biarkan berdiri sendiri
    return list(groups.values())


def clean_svg(src: Path, dst: Path, log=print) -> dict:
    text = Path(src).read_text(encoding="utf-8")
    head = text[: text.index("<path")] if "<path" in text else text
    m = re.search(r'width="(\d+(?:\.\d+)?)"\s+height="(\d+(?:\.\d+)?)"', head)
    W, H = (float(m.group(1)), float(m.group(2))) if m else (0, 0)

    items = []  # (rgb, subs)
    for pm in _PATH.finditer(text):
        attrs = dict(_ATTR.findall(pm.group(1)))
        d, fill = attrs.get("d"), attrs.get("fill", "#000000")
        if not d or not fill.startswith("#"):
            continue
        tm = re.search(r"translate\(\s*(-?[\d.]+)[ ,]+(-?[\d.]+)\s*\)", attrs.get("transform", ""))
        dx, dy = (float(tm.group(1)), float(tm.group(2))) if tm else (0.0, 0.0)
        items.append((_hex_rgb(fill), parse_subpaths(d, dx, dy)))
    n_in = len(items)
    colors_in = len({c for c, _ in items})

    # 1. latar polos
    removed_bg = 0
    if REMOVE_BG and items and W and H:
        def bbox(subs):
            xs = [p[0] for s in subs for p in [s[0]] + [q for seg in s[1] for q in seg[1:]]]
            ys = [p[1] for s in subs for p in [s[0]] + [q for seg in s[1] for q in seg[1:]]]
            return min(xs), min(ys), max(xs), max(ys)
        c, subs = items[0]
        x0, y0, x1, y1 = bbox(subs)
        if x0 <= 2 and y0 <= 2 and x1 >= W - 2 and y1 >= H - 2 and min(c) >= 235:
            items.pop(0)
            removed_bg = 1

    # 1b. buang bentuk yang sangat tipis (sliver anti-aliasing); tetangganya menutup lewat trapping
    removed_thin = 0
    if THIN_REL and W and H:
        tmin = THIN_REL * max(W, H)
        keep = []
        for c, subs in items:
            if thickness(subs) < tmin:
                removed_thin += 1
            else:
                keep.append((c, subs))
        items = keep

    # 2. gabung warna mirip (wakil = warna dengan luas terbesar)
    area_by_color = {}
    for c, subs in items:
        area_by_color[c] = area_by_color.get(c, 0) + sum(abs(sub_area(s)) for s in subs)
    reps = []  # (rgb, lab)
    mapping = {}
    for c in sorted(area_by_color, key=lambda k: -area_by_color[k]):
        lab = _lab(c)
        best = min(reps, key=lambda r: _dist(lab, r[1]), default=None)
        if best and _dist(lab, best[1]) < MERGE_DELTA:
            mapping[c] = best[0]
        else:
            reps.append((c, lab))
            mapping[c] = c

    if DARK_SNAP and reps:
        total = sum(area_by_color.values()) or 1
        cand = [r for r in reps if area_by_color[r[0]] / total >= 0.002]
        if cand:
            black = min(cand, key=lambda r: r[1][0])
            def neutral_dark(lab):
                return lab[0] < 32 and math.hypot(lab[1], lab[2]) < 14
            for c in list(mapping):
                rep = mapping[c]
                lab = _lab(rep)
                if rep != black[0] and neutral_dark(lab) and _dist(lab, black[1]) < DARK_SNAP:
                    mapping[c] = black[0]

    # 3 + 4. sederhanakan node, gabung per warna (urutan kemunculan pertama)
    groups: dict = {}
    nodes_before = nodes_after = removed_small = 0
    n_ellipse = n_snap = 0
    prepared = []                 # (warna, sub, boleh_diluruskan)
    want: dict = {}
    sl_min = SLIVER_REL * max(W, H) if (SLIVER_REL and W and H) else 0
    removed_sliver = 0
    for c, subs in items:
        rc = mapping[c]
        dom = None
        if sl_min and len(subs) > 1:
            dom = sub_area(max(subs, key=lambda x: abs(sub_area(x)))) > 0
        for sub in subs:
            if dom is not None and (sub_area(sub) > 0) == dom and thickness([sub]) < sl_min:
                removed_sliver += 1
                continue
            nodes_before += len(sub[1])
            new = fit_ellipse(sub) if FIT_ELLIPSE else None
            if new:
                n_ellipse += 1
                prepared.append((rc, new, False))
            else:
                new, _, _ = simplify_sub(sub)
                if SMOOTH:
                    from smooth import smooth_sub
                    new, _, _ = simplify_sub(smooth_sub(new))
                if SNAP_AXIS:
                    n_snap += snap_collect(new, want)
                prepared.append((rc, new, True))
    for rc, sub, snappable in prepared:
        if SNAP_AXIS and snappable and want:
            sub, moved = snap_apply(sub, want)
            if moved:
                sub, _, _ = simplify_sub(sub)
        if MIN_AREA and abs(sub_area(sub)) < MIN_AREA:
            removed_small += 1
            continue
        nodes_after += len(sub[1])
        groups.setdefault(rc, []).append(sub)

    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg version="1.1" xmlns="http://www.w3.org/2000/svg" width="{fmt(W)}" height="{fmt(H)}" viewBox="0 0 {fmt(W)} {fmt(H)}">',
    ]
    tw = round(max(0.6, TRAP_REL * max(W, H)), 2) if (TRAP_REL and W and H) else 0
    # terang di bawah, gelap di atas (trapping: warna terang melebar DI BAWAH warna gelap)
    ordered = sorted(groups.items(), key=lambda kv: -_lab(kv[0])[0])
    if UNDERLAY and ordered:
        dk = ordered[-1][0]
        outer = []
        for rc, subs in ordered:
            ar = [sub_area(x) for x in subs]
            big = max(range(len(ar)), key=lambda k: abs(ar[k]))
            sg = ar[big] > 0
            for x, a in zip(subs, ar):
                if (a > 0) != sg:
                    continue
                outer.append(x if a > 0 else _reverse_sub(x))   # semua searah: tumpang tindih tidak saling menghapus (nonzero)
        hx_ = f"#{dk[0]:02X}{dk[1]:02X}{dk[2]:02X}"
        if GROW:
            outer = [grow_sub(x, 0.5, 1.0) for x in outer]
        _st = "" if GROW else ' stroke="%s" stroke-width="1" stroke-linejoin="round"' % hx_
        if SPLIT_OBJECTS:
            out.append(f'<g id="alas" fill="{hx_}"{_st}>')
            out += [f'<path d="{write_d([x])}"/>' for x in outer]
            out.append("</g>")
        else:
            out.append(f'<path id="alas" fill="{hx_}"{_st} d="{write_d(outer)}"/>')
    dtw = round(max(0.5, DARK_TRAP_REL * max(W, H)), 2) if (DARK_TRAP_REL and W and H) else 0
    for i, (rc, subs) in enumerate(ordered, 1):
        hx = f"#{rc[0]:02X}{rc[1]:02X}{rc[2]:02X}"
        w_ = tw if _lab(rc)[0] >= NOSTROKE_L else dtw
        trap = (f' stroke="{hx}" stroke-width="{fmt(w_)}" stroke-linejoin="round"' if (w_ and not GROW) else "")
        if GROW and w_:
            ar_ = [sub_area(x) for x in subs]
            sgn = 1.0 if ar_[max(range(len(ar_)), key=lambda k: abs(ar_[k]))] > 0 else -1.0
            subs = [grow_sub(x, w_ / 2, sgn) for x in subs]
        if SPLIT_OBJECTS:
            out.append(f'<g id="warna{i}" fill="{hx}"{trap}>')
            out += [f'<path d="{write_d(c)}"/>' for c in split_compounds(subs)]
            out.append("</g>")
        else:
            out.append(f'<path id="warna{i}" fill="{hx}"{trap} d="{write_d(subs)}"/>')
    out.append("</svg>")
    Path(dst).write_text("\n".join(out), encoding="utf-8")

    stats = {"path": f"{n_in}->{len(groups)}", "warna": f"{colors_in}->{len(groups)}",
             "node": f"{nodes_before}->{nodes_after}", "elips": n_ellipse, "latar_dibuang": removed_bg, "sliver_dibuang": removed_thin + removed_sliver}
    if n_snap:
        stats["garis_diluruskan"] = n_snap
    if removed_small:
        stats["kecil_dibuang"] = removed_small
    log(stats)
    return stats


if __name__ == "__main__":
    import sys
    print(clean_svg(Path(sys.argv[1]), Path(sys.argv[2])))
