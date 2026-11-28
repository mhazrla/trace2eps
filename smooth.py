"""Penghalusan tepi (anti bergerigi): resample kontur -> kunci sudut asli -> haluskan (Taubin, tanpa mengecil)
-> cocokkan ulang ke kurva Bezier (Schneider). Hanya Python standar."""
from __future__ import annotations

import math

SPACING = 1.0        # px: jarak sampel kontur
CORNER_DEG = 42.0    # belokan (pada skala ~CORNER_SPAN px) lebih besar dari ini = sudut asli, dikunci
CORNER_SPAN = 5.0    # px: skala pengukuran sudut (tangga piksel 1-3 px tidak dianggap sudut)
TAUBIN_ITERS = 14    # makin banyak = makin halus
LAM, MU = 0.5, -0.53
FIT_TOL = 0.45       # px: simpangan maksimum kurva hasil dari titik yang sudah dihaluskan
MIN_PERIM = 24.0     # kontur lebih pendek dari ini tidak disentuh
MAX_SHIFT = 1.2      # px: batas pergeseran titik oleh penghalusan (aman untuk tepi bersama)


def _sample(sub, steps=16):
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


def _resample(pts, s):
    """Titik pada jarak s sepanjang kontur tertutup."""
    n = len(pts)
    out = []
    carry = 0.0
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        L = math.dist(a, b)
        if L < 1e-9:
            continue
        pos = carry
        while pos < L:
            t = pos / L
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
            pos += s
        carry = pos - L
    return out


def _turn(p, a, b):
    """Sudut belokan (derajat) di p antara a->p dan p->b."""
    v1 = (p[0] - a[0], p[1] - a[1])
    v2 = (b[0] - p[0], b[1] - p[1])
    n1, n2 = math.hypot(*v1), math.hypot(*v2)
    if n1 < 1e-9 or n2 < 1e-9:
        return 0.0
    c = (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def _corners(P, orig):
    n = len(P)
    k = max(2, int(round(CORNER_SPAN / SPACING)))
    ang = [_turn(P[i], P[(i - k) % n], P[(i + k) % n]) for i in range(n)]
    cs = []
    for i in range(n):
        if ang[i] < CORNER_DEG:
            continue
        w = range(i - k, i + k + 1)
        if all(ang[i] >= ang[j % n] for j in w) and ang[i] > ang[(i - 1) % n] - 1e-9:
            cs.append(i)
    # buang kembar bertetangga
    out = []
    for i in cs:
        if not out or i - out[-1] > k:
            out.append(i)
    if len(out) > 1 and out[0] + n - out[-1] <= k:
        out.pop()
    # tajamkan: pindah ke titik asli terdekat yang belokannya paling tajam
    on = len(orig)
    for idx, i in enumerate(out):
        best, bv = None, -1
        for j in range(on):
            if math.dist(orig[j], P[i]) <= 2.0:
                t = _turn(orig[j], orig[(j - 1) % on], orig[(j + 1) % on])
                if t > bv:
                    bv, best = t, orig[j]
        if best is not None:
            P[i] = best
    return out


def _taubin(run, closed, pinned_ends):
    n = len(run)
    if n < 5:
        return run
    cur = [list(p) for p in run]
    lo, hi = (0, n) if closed else (1, n - 1)
    for it in range(TAUBIN_ITERS):
        for f in (LAM, MU):
            new = [c[:] for c in cur]
            for i in range(lo, hi):
                a = cur[(i - 1) % n]
                b = cur[(i + 1) % n]
                new[i][0] = cur[i][0] + f * ((a[0] + b[0]) / 2 - cur[i][0])
                new[i][1] = cur[i][1] + f * ((a[1] + b[1]) / 2 - cur[i][1])
            cur = new
    out = []
    for c, o in zip(cur, run):
        dx, dy = c[0] - o[0], c[1] - o[1]
        d = math.hypot(dx, dy)
        if d > MAX_SHIFT:
            c = [o[0] + dx * MAX_SHIFT / d, o[1] + dy * MAX_SHIFT / d]
        out.append((c[0], c[1]))
    return out


# ---------------------------------------------------------------- Schneider curve fit
def _b(ctrl, t):
    u = 1 - t
    return (u**3 * ctrl[0][0] + 3*u*u*t * ctrl[1][0] + 3*u*t*t * ctrl[2][0] + t**3 * ctrl[3][0],
            u**3 * ctrl[0][1] + 3*u*u*t * ctrl[1][1] + 3*u*t*t * ctrl[2][1] + t**3 * ctrl[3][1])


def _b1(c, t):
    u = 1 - t
    return (3*u*u * (c[1][0] - c[0][0]) + 6*u*t * (c[2][0] - c[1][0]) + 3*t*t * (c[3][0] - c[2][0]),
            3*u*u * (c[1][1] - c[0][1]) + 6*u*t * (c[2][1] - c[1][1]) + 3*t*t * (c[3][1] - c[2][1]))


def _b2(c, t):
    u = 1 - t
    return (6*u * (c[2][0] - 2*c[1][0] + c[0][0]) + 6*t * (c[3][0] - 2*c[2][0] + c[1][0]),
            6*u * (c[2][1] - 2*c[1][1] + c[0][1]) + 6*t * (c[3][1] - 2*c[2][1] + c[1][1]))


def _norm(v):
    l = math.hypot(*v)
    return (v[0] / l, v[1] / l) if l > 1e-12 else (0.0, 0.0)


def _chord(pts):
    u = [0.0]
    for i in range(1, len(pts)):
        u.append(u[-1] + math.dist(pts[i], pts[i - 1]))
    t = u[-1] or 1.0
    return [x / t for x in u]


def _gen(pts, u, t1, t2):
    p0, p3 = pts[0], pts[-1]
    C = [[0.0, 0.0], [0.0, 0.0]]
    X = [0.0, 0.0]
    for p, t in zip(pts, u):
        b0, b1, b2, b3 = (1 - t)**3, 3*t*(1 - t)**2, 3*t*t*(1 - t), t**3
        a1 = (t1[0] * b1, t1[1] * b1)
        a2 = (t2[0] * b2, t2[1] * b2)
        C[0][0] += a1[0]*a1[0] + a1[1]*a1[1]
        C[0][1] += a1[0]*a2[0] + a1[1]*a2[1]
        C[1][1] += a2[0]*a2[0] + a2[1]*a2[1]
        tmp = (p[0] - (p0[0]*(b0 + b1) + p3[0]*(b2 + b3)), p[1] - (p0[1]*(b0 + b1) + p3[1]*(b2 + b3)))
        X[0] += a1[0]*tmp[0] + a1[1]*tmp[1]
        X[1] += a2[0]*tmp[0] + a2[1]*tmp[1]
    C[1][0] = C[0][1]
    det = C[0][0]*C[1][1] - C[1][0]*C[0][1]
    seg = math.dist(p0, p3)
    if abs(det) > 1e-12:
        al = (X[0]*C[1][1] - X[1]*C[0][1]) / det
        ar = (C[0][0]*X[1] - C[1][0]*X[0]) / det
    else:
        al = ar = 0.0
    eps = 1e-6 * seg
    if al < eps or ar < eps:
        al = ar = seg / 3
    return [p0, (p0[0] + t1[0]*al, p0[1] + t1[1]*al), (p3[0] + t2[0]*ar, p3[1] + t2[1]*ar), p3]


def _err(pts, c, u):
    m, k = 0.0, 0
    for i in range(1, len(pts) - 1):
        q = _b(c, u[i])
        d = (q[0] - pts[i][0])**2 + (q[1] - pts[i][1])**2
        if d > m:
            m, k = d, i
    return m, k


def _reparam(pts, u, c):
    out = []
    for p, t in zip(pts, u):
        q, d1, d2 = _b(c, t), _b1(c, t), _b2(c, t)
        num = (q[0] - p[0]) * d1[0] + (q[1] - p[1]) * d1[1]
        den = d1[0]**2 + d1[1]**2 + (q[0] - p[0]) * d2[0] + (q[1] - p[1]) * d2[1]
        out.append(t if abs(den) < 1e-12 else min(1.0, max(0.0, t - num / den)))
    return out


def _fit(pts, t1, t2, tol2, depth=0):
    n = len(pts)
    if n == 2:
        d = math.dist(pts[0], pts[1]) / 3
        return [[pts[0], (pts[0][0] + t1[0]*d, pts[0][1] + t1[1]*d), (pts[1][0] + t2[0]*d, pts[1][1] + t2[1]*d), pts[1]]]
    u = _chord(pts)
    c = _gen(pts, u, t1, t2)
    e, k = _err(pts, c, u)
    if e < tol2:
        return [c]
    if e < tol2 * 16:
        for _ in range(4):
            u = _reparam(pts, u, c)
            c = _gen(pts, u, t1, t2)
            e, k = _err(pts, c, u)
            if e < tol2:
                return [c]
    k = max(1, min(n - 2, k))
    tc = _norm((pts[k - 1][0] - pts[k + 1][0], pts[k - 1][1] - pts[k + 1][1]))
    if depth > 40:
        return [c]
    return _fit(pts[:k + 1], t1, tc, tol2, depth + 1) + _fit(pts[k:], (-tc[0], -tc[1]), t2, tol2, depth + 1)


def _tan(pts, i, j):
    return _norm((pts[j][0] - pts[i][0], pts[j][1] - pts[i][1]))


def smooth_sub(sub):
    """Kembalikan sub baru yang tepinya halus, atau sub asli bila terlalu kecil/gagal."""
    try:
        orig = _sample(sub)
        n0 = len(orig)
        perim = sum(math.dist(orig[i], orig[(i + 1) % n0]) for i in range(n0))
        if n0 < 6 or perim < MIN_PERIM:
            return sub
        P = _resample(orig, SPACING)
        n = len(P)
        if n < 12:
            return sub
        cs = _corners(P, orig)
        segs_out = []
        tol2 = FIT_TOL * FIT_TOL
        if not cs:
            S = _taubin(P, True, False)
            # tutup kontur: pecah di dua titik berlawanan agar tiap bagian punya tangen sendiri
            h = n // 2
            runs = [S[0:h + 1], S[h:] + [S[0]]]
            ends = [(_tan(S, 0, 1), None)]
            for r in runs:
                t1 = _tan(r, 0, min(3, len(r) - 1))
                t2 = _tan(r, len(r) - 1, max(0, len(r) - 4))
                for c in _fit(r, t1, t2, tol2):
                    segs_out.append(("C", c[1], c[2], c[3]))
            start = S[0]
        else:
            cs_sorted = sorted(cs)
            start = P[cs_sorted[0]]
            for a, b in zip(cs_sorted, cs_sorted[1:] + [cs_sorted[0] + n]):
                run = [P[i % n] for i in range(a, b + 1)]
                if len(run) < 3:
                    segs_out.append(("L", run[-1]))
                    continue
                S = _taubin(run, False, True)
                S[0], S[-1] = run[0], run[-1]
                t1 = _tan(S, 0, min(3, len(S) - 1))
                t2 = _tan(S, len(S) - 1, max(0, len(S) - 4))
                for c in _fit(S, t1, t2, tol2):
                    segs_out.append(("C", c[1], c[2], c[3]))
        if not segs_out:
            return sub
        return [start, segs_out, True]
    except Exception:
        return sub
