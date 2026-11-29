"""tire_predict.py - the whole dip of a tire shape that a log saw only in part, from the closest complete shape.

The model: the dip as wheel-turn harmonics.
  - Donors: every complete shape in the library (tools/TireShape/shapes), from any tire. Complete: its bottom
    seen in donor_depth_n turns or more and donor_seen % of its angles within ±60° drawn. Each donor is written as
    K harmonics of the wheel turn (sines at 1x ... Kx the turn), then scaled to depth 1 and half-width 1 at half
    depth, centred.
  - A shape is fitted by every donor on the angles it saw (within ±fit_deg):   y = b + A * g((θ - c) / w)
    A is the depth, w the half-width at half depth, c the centre, b the free level's offset. A and b are exact
    for each w and c; w and c come from a grid, then a finer one around the best.
  - The closest donor (the least RMS miss on the seen angles) predicts the shape: its whole dip, its depth and
    its widths, measured on the predicted dip as on a measured one (tire_shape._cross).
  - Every shape gets a prediction. A complete one is predicted from the other donors (never from itself), so the
    pages show the model against a dip that was measured whole (the 04.11 dyno log's six shapes).
  - With it: the depths of the 3 closest donors (their spread), the miss, and the donor's rpm when it is far
    from the shape's (a faster wheel smears the dip). The check (--check) hides complete shapes the way the logs
    hide theirs and says how far the prediction lands.

  - The settings (PARAMS) are Yuval's to play with: the picker's Prediction page changes them, runs the check,
    and saves his defaults to tools/TireShape/predict.json; here --set K=16 fit_deg=90 ... does the same once.

    py tire_predict.py              the prediction of every shape in the library (a complete one from the others)
    py tire_predict.py --check      the leave-one-out check: complete shapes hidden, predicted from the others
    py tire_predict.py --report     the internal report -> tools/TireShape/reports/<date>_sinusoidal_dip_prediction.html
"""
import argparse
import datetime as dt
import hashlib
import html
import json
import math
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import tire_shape as ts  # noqa: E402

PARAMS = [   # Yuval's knobs (the picker's Prediction page): key, default, lowest, highest, step, what it does
    ("K", 20, 4, 40, 1, "Harmonics of the wheel turn that write a complete shape. Few round the flat bottom off "
     "(8 misses the depth by about 3 mm, 12 by about 1 mm); 20 missed by about 0.4 mm in the check."),
    ("fit_deg", 120, 40, 180, 5, "A partial shape is fitted on the angles it saw this far either side of the dip's middle, in degrees."),
    ("donor_depth_n", 3, 1, 10, 1, "A complete shape (a donor) has its bottom seen in at least this many turns."),
    ("donor_seen", 95, 50, 100, 1, "... and at least this share of its angles within ±60° drawn, in %."),
    ("donor_rpm", 0, 0, 200, 5, "Only donors whose wheel turned within this many rpm of the shape's (0: any donor). "
     "A faster wheel smears the dip wider and shallower."),
    ("min_seen_mm", 3.0, 0.5, 20, 0.5, "No prediction for a shape seen less deep than this, in mm ..."),
    ("min_seen_pts", 40, 5, 241, 1, "... or at fewer angles than this within ±60° (241 is all of them)."),
    ("top", 3, 1, 8, 1, "The spread shown with a prediction: the depths of this many closest donors."),
    ("rpm_far", 50, 5, 200, 5, "The donor's wheel speed is named when it is this many rpm from the shape's."),
]
DEFAULTS = {k: d for k, d, *_ in PARAMS}
NAMES = dict(K="Harmonics", fit_deg="Fit window, ±°", donor_depth_n="Donor: bottom seen in, turns",
             donor_seen="Donor: angles drawn, %", donor_rpm="Donor within, rpm (0: any)", min_seen_mm="Seen at least, mm",
             min_seen_pts="Seen at least, angles", top="Spread from the closest", rpm_far="Name the donor's rpm from")
SETTINGS = ts.lv.wp.data_dir("TireShape") / "predict.json"    # Yuval's own defaults, saved from the Prediction page
G = np.array(ts.GRID)
W60 = np.abs(G) <= 60
FINE = np.arange(-180.0, 180.0001, 0.25)
C_COARSE = np.arange(-8.0, 8.0001, 1.0)
W_COARSE = np.exp(np.linspace(math.log(3.0), math.log(90.0), 60))   # on every 2nd seen angle: twice as fast, depths
W_STEP = W_COARSE[1] / W_COARSE[0]                                  # within 0.03 mm of the full grid, same donors
REPORTS = ts.lv.wp.data_dir("TireShape") / "reports"


# ============================================================================ the settings
def params(given=None):
    """The settings: the defaults, then Yuval's saved ones (predict.json), then those given; each kept in its range."""
    out = dict(DEFAULTS)
    try:
        out.update(json.loads(SETTINGS.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    out.update(given or {})
    for k, d, lo, hi, _step, _what in PARAMS:
        try:
            v = float(out[k])
        except (TypeError, ValueError):
            v = float(d)
        v = min(hi, max(lo, v))
        out[k] = int(round(v)) if isinstance(d, int) else round(v, 3)
    return {k: out[k] for k in DEFAULTS}


def save_params(given):
    """Yuval's defaults: every page predicts with them from now on."""
    prm = params(given)
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(prm, indent=1), encoding="utf-8")
    _cache.clear()
    return prm


# ============================================================================ the model
def _arr(med):
    return np.array([np.nan if v is None else v for v in med], float)


def _basis(theta, k):
    r = np.radians(np.asarray(theta, float))
    return np.column_stack([np.ones_like(r)] + [f(j * r) for j in range(1, k + 1) for f in (np.cos, np.sin)])


def harmonics(y, k):
    """The shape as k harmonics of the turn: a function of the angle."""
    ok = ~np.isnan(y)
    coef, *_ = np.linalg.lstsq(_basis(G[ok], k), y[ok], rcond=None)
    return lambda q: _basis(q, k) @ coef


def widths(y, th=FINE):
    """Depth and widths of a dip curve (mm below the free level, on th), as tire_shape measures a turn."""
    ib = int(np.argmin(y))
    D = -float(y[ib])
    out = dict(depth=D, c50=None)
    for key, lev in (("w50", -0.5 * D), ("w5", -5.0), ("w10", -10.0), ("w15", -15.0)):
        c = ts._cross(th, y, ib, lev) if D > -lev + 0.5 else None
        out[key] = None if c is None else round(c[1] - c[0], 2)
        if key == "w50" and c is not None:
            out["c50"] = 0.5 * (c[0] + c[1])
    return out


def seen_of(y):
    w = y[W60]
    ok = ~np.isnan(w)
    return dict(pts=int(ok.sum()), share=float(ok.mean()), deep=float(-np.nanmin(w)) if ok.any() else 0.0)


def is_complete(med, depth, depth_n, prm):
    return (depth is not None and (depth_n or 0) >= prm["donor_depth_n"]
            and seen_of(_arr(med))["share"] >= prm["donor_seen"] / 100.0)


def donor(sid, s, lib, prm):
    """A complete shape as a donor: its harmonic dip, scaled to depth 1 and half-width 1 at half depth."""
    y = _arr(s["med"])
    f = harmonics(y, prm["K"])
    W = widths(f(FINE))
    if not W["w50"] or W["depth"] <= 0.5:
        return None
    h, c0, D = W["w50"] / 2, W["c50"], W["depth"]
    U0 = np.arange(-180.0 / h, 180.0 / h + 1e-9, 0.004)
    return dict(id=sid, y=y, gU=U0, gv=f(U0 * h + c0) / D, h=h, c0=c0, D=D, label=s.get("label") or "",
                key=_digest(y.tobytes(), prm["K"]),
                log=lib.get("log") or "", campaign=lib.get("campaign") or "", date=lib.get("date"), rpm=s.get("rpm"),
                depth=s.get("depth"), w10=s.get("w10"), w50=s.get("w50"), w5=s.get("w5"), psi=s.get("psi"),
                fit_rms=float(np.sqrt(np.nanmean((f(G) - y)[np.abs(G) <= 90] ** 2))))


def donors(libs, prm):
    out = []
    for cid, lib in sorted(libs.items()):
        for k, s in enumerate(lib.get("shapes") or []):
            if is_complete(s.get("med") or [], s.get("depth"), s.get("depth_n"), prm):
                d = donor(f"{cid}:{k}", s, lib, prm)
                if d:
                    out.append(d)
    return out


def _search(th, y, d, cs, ws):
    best = (np.inf, 0.0, 0.0, 0.0, 0.0)
    n, ym = len(th), y.mean()
    for w in ws:
        Gm = np.interp(((th[None, :] - cs[:, None]) / w).ravel(), d["gU"], d["gv"]).reshape(len(cs), n)
        gm = Gm.mean(1)
        dg = Gm - gm[:, None]
        var = (dg ** 2).sum(1)
        A = (dg * (y - ym)[None, :]).sum(1) / np.maximum(var, 1e-12)
        b = ym - A * gm                                 # y = b + A * g, g(0) = -1: a dip means A > 0
        r = np.sqrt((((b[:, None] + A[:, None] * Gm) - y[None, :]) ** 2).sum(1) / n)
        r = np.where(A > 0, r, np.inf)
        k = int(np.argmin(r))
        if r[k] < best[0]:
            best = (float(r[k]), float(A[k]), float(w), float(cs[k]), float(b[k]))
    return best


def fit(th, y, d):
    """The donor d fitted to the seen points: (rms miss, A, w, c, b) of y = b + A * g((θ - c) / w), g(0) = -1."""
    r, A, w, c, b = _search(th[::2], y[::2], d, C_COARSE, W_COARSE)
    return _search(th, y, d, np.arange(c - 1.0, c + 1.0001, 0.1), w * np.linspace(1 / W_STEP, W_STEP, 25))


def _digest(*parts):
    h = hashlib.blake2b(digest_size=16)
    for p in parts:
        h.update(p if isinstance(p, bytes) else repr(p).encode())
    return h.digest()


_fits = {}   # (seen points, donor) -> fit: a save makes again only the fits of the shapes it changed


def _fit(th, y, d):
    key = (_digest(th.tobytes(), y.tobytes()), d["key"])
    got = _fits.get(key)
    if got is None:
        if len(_fits) > 20000:
            _fits.clear()
        got = _fits[key] = fit(th, y, d)
    return got


def curve(d, A, w, c, b, th):
    return b + A * np.interp((th - c) / w, d["gU"], d["gv"])


def predict(med, D, prm, exclude=(), rpm=None):
    """The whole dip of one shape (its median dip on ts.GRID) from the closest donor; None when too little seen."""
    y = _arr(med)
    sn = seen_of(y)
    if sn["deep"] < prm["min_seen_mm"] or sn["pts"] < prm["min_seen_pts"]:
        return None
    ok = ~np.isnan(y) & (np.abs(G) <= prm["fit_deg"])
    th, yy = G[ok], y[ok]
    near = lambda d: not prm["donor_rpm"] or rpm is None or d["rpm"] is None or abs(d["rpm"] - rpm) <= prm["donor_rpm"]  # noqa: E731
    fits = sorted(((_fit(th, yy, d), d) for d in D if d["id"] not in exclude and near(d)), key=lambda x: x[0][0])
    if not fits:
        return None
    deps = []
    for (r, A, w, c, b), d in fits[:prm["top"]]:
        deps.append(-float(np.min(curve(d, A, w, c, b, FINE))))
    (r, A, w, c, b), d = fits[0]
    yf = curve(d, A, w, c, b, FINE)
    W = widths(yf)
    yg = curve(d, A, w, c, b, G)
    far = rpm is not None and d["rpm"] is not None and abs(rpm - d["rpm"]) >= prm["rpm_far"]
    return dict(curve=[round(float(v), 2) for v in yg], depth=round(W["depth"], 2), w50=W["w50"], w5=W["w5"],
                w10=W["w10"], w15=W["w15"], miss=round(r, 2), spread=[round(min(deps), 2), round(max(deps), 2)],
                seen=round(sn["deep"], 2), far_rpm=bool(far), top=min(prm["top"], len(fits)),
                donor=dict(id=d["id"], label=d["label"], log=d["log"], campaign=d["campaign"], date=d["date"], rpm=d["rpm"]))


# ============================================================================ for the pages
_cache = {}


def _key(libs, prm):
    return (tuple(sorted((cid, lib.get("saved"), len(lib.get("shapes") or [])) for cid, lib in libs.items())),
            tuple(sorted(prm.items())))


def partial_shapes(libs, prm):
    """(id, library, shape) of every partial shape: the ones a prediction is for."""
    return [(f"{cid}:{k}", lib, s) for cid, lib in sorted(libs.items()) for k, s in enumerate(lib.get("shapes") or [])
            if not is_complete(s.get("med") or [], s.get("depth"), s.get("depth_n"), prm)]


def _shape_pred(sid, med, depth, depth_n, rpm, D, prm):
    """One shape's prediction, never from itself; "whole": the shape is complete (a donor), so its dip was measured."""
    p = predict(med, D, prm, exclude={sid}, rpm=rpm)
    if p:
        p["whole"] = is_complete(med, depth, depth_n, prm)
    return p


def library_predictions(libs, prm=None):
    """{"card:k": prediction} for every shape of the library: a partial one from the closest complete shape, a
    complete one from the closest other (its prediction against what was measured)."""
    prm = prm or params()
    key = _key(libs, prm)
    if key not in _cache:
        D = donors(libs, prm)
        out = {f"{cid}:{k}": _shape_pred(f"{cid}:{k}", s.get("med") or [], s.get("depth"), s.get("depth_n"), s.get("rpm"), D, prm)
               for cid, lib in sorted(libs.items()) for k, s in enumerate(lib.get("shapes") or [])}
        if len(_cache) > 8:
            _cache.clear()
        _cache[key] = (D, out)
    return _cache[key][1]


def page_predictions(libs, cid, shapes, res, prm=None):
    """The predictions for a tool page's shapes (res: tire_shape.range_result of each), aligned with them (None:
    too little seen). Each carries its range (a, b): the page drops it when the range moves."""
    prm = prm or params()
    key = _key(libs, prm)
    D = _cache[key][0] if key in _cache else donors(libs, prm)
    out = []
    for k, (s, r) in enumerate(zip(shapes, res)):
        N = r["nums"]
        p = _shape_pred(f"{cid}:{k}", r["med"], N["depth"]["m"], N["depth"]["n"], N["rpm"]["m"], D, prm)
        if p:
            p.update(a=s["a"], b=s["b"])
        out.append(p)
    return out


# ============================================================================ the check
QS = (0.9, 0.8, 0.7, 0.6, 0.5, 0.4)


def check(libs, prm=None, qs=QS, holes=True):
    """Hide every complete shape as the logs hide theirs and predict it from the other donors.
    Masks: its bottom (±12°); only the top q of its depth seen; each partial shape's own holes, moved onto it
    (holes=False leaves those out: the Prediction page's quicker check)."""
    prm = prm or params()
    D = donors(libs, prm)
    parts = []
    for sid, lib, s in (partial_shapes(libs, prm) if holes else []):
        p = predict(s.get("med") or [], D, prm, rpm=s.get("rpm"))
        if not p:
            continue
        r, A, w, c, b = _fit(*_seen_pts(_arr(s["med"]), prm), next(x for x in D if x["id"] == p["donor"]["id"]))
        parts.append(dict(id=sid, label=s.get("label"), log=lib.get("log") or "unnamed", seenU=(G - c) / w,
                          seen=~np.isnan(_arr(s["med"]))))
    rows = []
    for d in D:
        others = [x for x in D if x["id"] != d["id"]]
        masks = [("bottom", "bottom ±12° hidden", np.abs(G - d["c0"]) > 12)]
        masks += [(f"q{q}", f"top {round(q * 100)} % seen", np.isnan(d["y"]) | (d["y"] >= -q * d["D"])) for q in qs]
        for p in parts:                                  # the partial shape's holes, in its own half-widths
            u = (G - d["c0"]) / d["h"]
            inside = (u >= p["seenU"].min()) & (u <= p["seenU"].max())
            seen_p = np.interp(u, p["seenU"], p["seen"].astype(float)) >= 0.5
            masks.append((p["id"], f"holes of {p['label']} · {p['log']}", ~inside | seen_p))
        for mk, name, m in masks:
            y = d["y"].copy()
            y[~m] = np.nan
            pr = predict(list(np.where(np.isnan(y), None, y)), others, prm, rpm=d["rpm"])
            if not pr:
                rows.append(dict(donor=d["id"], mask=mk, name=name, pred=None))
                continue
            rows.append(dict(donor=d["id"], mask=mk, name=name, depth=d["depth"], pred=pr["depth"],
                             err=round(pr["depth"] - d["depth"], 2),
                             werr=None if pr["w10"] is None or d["w10"] is None else round(pr["w10"] - d["w10"], 2),
                             seen=pr["seen"], by=pr["donor"]["id"]))
    return D, parts, rows


def _seen_pts(y, prm):
    ok = ~np.isnan(y) & (np.abs(G) <= prm["fit_deg"])
    return G[ok], y[ok]


def summary(rows, key):
    e = [abs(r["err"]) for r in rows if r["mask"] == key and r.get("pred") is not None]
    w = [abs(r["werr"]) for r in rows if r["mask"] == key and r.get("werr") is not None]
    miss = sum(1 for r in rows if r["mask"] == key and r.get("pred") is None)
    if not e:
        return None
    return dict(n=len(e), med=float(np.median(e)), worst=float(max(e)), wmed=float(np.median(w)) if w else None,
                wworst=float(max(w)) if w else None, none=miss)


# ============================================================================ the report
def _svg_dip(series, deep, w=300, h=150, xmax=75):
    """Small multiple: dips (mm below the free level) against degrees, solid or dashed."""
    pad_l, pad_b, pad_t = 34, 18, 12
    X = lambda a: pad_l + (a + xmax) / (2 * xmax) * (w - pad_l - 4)  # noqa: E731
    Y = lambda v: pad_t + (-v) / deep * (h - pad_t - pad_b)  # noqa: E731
    o = [f'<svg viewBox="0 0 {w} {h}" class="sm" role="img">']
    for mm in range(0, int(deep) + 1, 10 if deep > 25 else 5):
        o.append(f'<line x1="{pad_l}" x2="{w - 4}" y1="{Y(-mm):.1f}" y2="{Y(-mm):.1f}" class="gl"/>'
                 f'<text x="{pad_l - 4}" y="{Y(-mm) + 3:.1f}" text-anchor="end">{mm}</text>')
    for a in (-60, -30, 0, 30, 60):
        o.append(f'<text x="{X(a):.1f}" y="{h - 4}" text-anchor="middle">{a}°</text>')
    for s in series:
        pts, seg = [], []
        for a, v in zip(G, s["y"]):
            if abs(a) > xmax or v is None or (isinstance(v, float) and math.isnan(v)):
                if seg:
                    pts.append(seg)
                seg = []
                continue
            seg.append(f"{X(a):.1f},{Y(v):.1f}")
        if seg:
            pts.append(seg)
        dash = ' stroke-dasharray="5 4"' if s.get("dash") else ""
        for sg in pts:
            if len(sg) > 1:
                o.append(f'<polyline points="{" ".join(sg)}" fill="none" stroke="{s["col"]}" stroke-width="{s.get("wd", 2)}"{dash}'
                         f' stroke-linejoin="round" stroke-linecap="round"/>')
    o.append("</svg>")
    return "".join(o)


def _svg_q(lines, qs, w=520, h=220):
    """The check: median and worst depth miss against the share of the dip seen."""
    top = max(4.0, math.ceil(max(v for _n, vals, _c, _d in lines for v in vals if v is not None)))
    pad_l, pad_b, pad_t, pad_r = 38, 30, 8, 90
    X = lambda q: pad_l + (1.0 - q) / (1.0 - min(qs)) * (w - pad_l - pad_r) if min(qs) < 1 else pad_l  # noqa: E731
    Y = lambda v: pad_t + (1 - v / top) * (h - pad_t - pad_b)  # noqa: E731
    o = [f'<svg viewBox="0 0 {w} {h}" class="q" role="img" aria-label="Depth miss against the share of the dip seen">']
    for mm in range(0, int(top) + 1, 1 if top <= 6 else 2):
        o.append(f'<line x1="{pad_l}" x2="{w - pad_r}" y1="{Y(mm):.1f}" y2="{Y(mm):.1f}" class="gl"/>'
                 f'<text x="{pad_l - 6}" y="{Y(mm) + 3:.1f}" text-anchor="end">{mm} mm</text>')
    for q in qs:
        o.append(f'<text x="{X(q):.1f}" y="{h - 10}" text-anchor="middle">{round(q * 100)} %</text>')
    for name, vals, col, dash in lines:
        p = [f"{X(q):.1f},{Y(v):.1f}" for q, v in zip(qs, vals) if v is not None]
        dsh = ' stroke-dasharray="5 4"' if dash else ""
        o.append(f'<polyline points="{" ".join(p)}" fill="none" stroke="{col}" stroke-width="2"{dsh}/>')
        for q, v in zip(qs, vals):
            if v is not None:
                o.append(f'<circle cx="{X(q):.1f}" cy="{Y(v):.1f}" r="4" fill="{col}" stroke="#fff" stroke-width="2"><title>{name}: {v:.2f} mm at {round(q * 100)} % seen</title></circle>')
        last = [(q, v) for q, v in zip(qs, vals) if v is not None][-1]
        o.append(f'<text x="{X(last[0]) + 8:.1f}" y="{Y(last[1]) + 4:.1f}" class="dl">{name}</text>')
    o.append(f'<text x="{(pad_l + w - pad_r) / 2:.1f}" y="{h}" text-anchor="middle">how much of the dip the log saw, from the top</text></svg>')
    return "".join(o)


def report(libs, prm=None, out=None):
    """Lando's internal report: the model, the check, every partial shape measured vs predicted."""
    prm = prm or params()
    D, parts, rows = check(libs, prm)
    preds = library_predictions(libs, prm)
    qs = QS
    e = html.escape
    fx = lambda v, n=1: "—" if v is None else f"{v:.{n}f}"  # noqa: E731
    dmy = lambda d: d[8:10] + "." + d[5:7] + "." + d[0:4] if d else ""  # noqa: E731
    INK, MEAS = "#1d1d1f", "#2a78d6"
    s_b = summary(rows, "bottom")
    q_med = [(summary(rows, f"q{q}") or {}).get("med") for q in qs]
    q_worst = [(summary(rows, f"q{q}") or {}).get("worst") for q in qs]
    # partial shapes
    cards = []
    table = []
    for cid, lib in sorted(libs.items()):
        for k, s in enumerate(lib.get("shapes") or []):
            sid = f"{cid}:{k}"
            p = preds.get(sid)
            if is_complete(s.get("med") or [], s.get("depth"), s.get("depth_n"), prm):
                continue                                 # a complete shape: in the donors' table
            y = _arr(s["med"])
            chk = summary(rows, sid)
            name = f"{s.get('label') or 'Shape'} · {lib.get('log') or 'unnamed'}"
            if not p:
                table.append(f"<tr><td>{e(name)}<small>{e(lib.get('campaign') or '')} · {dmy(lib.get('date'))}</small></td>"
                             f"<td>{fx(s.get('rpm'), 0)}</td><td>{fx(seen_of(y)['deep'])}</td><td colspan=6>Too little seen to predict.</td></tr>")
                continue
            deep = max(5.0, math.ceil(max(p["depth"], seen_of(y)["deep"]) / 5) * 5)
            svg = _svg_dip([dict(y=list(y), col=MEAS, wd=2.4), dict(y=p["curve"], col=INK, dash=True, wd=1.8)], deep)
            dn = p["donor"]
            rpmnote = f" The donor turned at {fx(dn['rpm'], 0)} rpm, this shape at {fx(s.get('rpm'), 0)}: a faster wheel smears the dip." if p["far_rpm"] else ""
            cards.append(f'<div class="card"><h3>{e(name)}</h3><p class="cap">{e(lib.get("campaign") or "")} · {dmy(lib.get("date"))} · '
                         f'{fx(s.get("rpm"), 0)} rpm · {fx(s.get("psi"), 1)} PSI</p>{svg}'
                         f'<p class="kv"><span>Seen to <b>{fx(p["seen"])} mm</b></span><span>Predicted <b>{fx(p["depth"])} mm</b>'
                         f' <small>({fx(p["spread"][0])}–{fx(p["spread"][1])})</small></span><span>Angle 10 mm below <b>{fx(p["w10"])}°</b></span></p>'
                         f'<p class="cap">Closest: {e(dn["label"])} · {e(dn["log"])} ({e(dn["campaign"])}), missing the seen points by {fx(p["miss"], 2)} mm.{e(rpmnote)}</p></div>')
            own = "—" if not chk else "{:.1f} / {:.1f}".format(chk["med"], chk["worst"])
            table.append(f"<tr><td>{e(name)}<small>{e(lib.get('campaign') or '')} · {dmy(lib.get('date'))}</small></td>"
                         f"<td>{fx(s.get('rpm'), 0)}</td><td>{fx(p['seen'])}</td><td class='b'>{fx(p['depth'])}</td>"
                         f"<td>{fx(p['spread'][0])}–{fx(p['spread'][1])}</td><td>{fx(p['w10'])}</td><td>{fx(p['miss'], 2)}</td>"
                         f"<td>{own}</td>"
                         f"<td>{e(dn['label'])} · {e(dn['log'][:28])}{' · rpm far' if p['far_rpm'] else ''}</td></tr>")
    # donors
    drows = []
    for d in D:
        own = [r for r in rows if r["donor"] == d["id"] and r["mask"] == "bottom"]
        r0 = own[0] if own else {}
        err = "—" if r0.get("err") is None else "{:+.1f}".format(r0["err"])
        pw = preds.get(d["id"]) or {}
        drows.append(f"<tr><td>{e(d['label'])} · {e(d['log'][:34])}<small>{e(d['campaign'])} · {dmy(d['date'])}</small></td><td>{fx(d['rpm'], 0)}</td>"
                     f"<td>{fx(d['depth'])}</td><td>{fx(d['w50'])}</td><td>{fx(d['fit_rms'], 2)}</td>"
                     f"<td>{fx(pw.get('depth'))}<small>{e((pw.get('donor') or {}).get('label') or '')}</small></td>"
                     f"<td>{fx(r0.get('pred'))}</td><td>{err}</td></tr>")
    qrows = "".join(f"<tr><td>top {round(q * 100)} %</td><td>{fx(m, 2)}</td><td>{fx(wv, 2)}</td><td>{fx((summary(rows, f'q{q}') or {}).get('wmed'), 2)}</td></tr>"
                    for q, m, wv in zip(qs, q_med, q_worst))
    n_part = sum(1 for v in preds.values() if v and not v["whole"])
    made = dt.date.today().strftime("%d.%m.%Y")
    page = REPORT_HTML.format(
        css=REPORT_CSS, made=made, n_donors=len(D), n_part=n_part, K=prm["K"],
        settings=" · ".join(f"{k} {v}" for k, v in prm.items()), dn=prm["donor_depth_n"], ds=prm["donor_seen"],
        b_med=fx(s_b["med"], 1) if s_b else "—", b_worst=fx(s_b["worst"], 1) if s_b else "—",
        q6_med=fx(q_med[qs.index(0.6)], 1), q6_worst=fx(q_worst[qs.index(0.6)], 1),
        q4_worst=fx(q_worst[qs.index(0.4)], 1),
        qsvg=_svg_q([("median", q_med, "#2a78d6", False), ("worst", q_worst, "#eb6834", True)], qs),
        qrows=qrows, cards="".join(cards), table="".join(table), drows="".join(drows),
        min_mm=prm["min_seen_mm"], fitdeg=prm["fit_deg"], top=prm["top"], rpmfar=prm["rpm_far"])
    out = Path(out) if out else REPORTS / f"{dt.date.today().isoformat()}_sinusoidal_dip_prediction.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return out


REPORT_CSS = """
:root{color-scheme:light;--bg:#f5f5f7;--surface:#fff;--fill:#f0f0f3;--grid:#e8e8ed;--ink:#1d1d1f;--ink2:#6e6e73;--ink3:#a1a1a6;
  --font:-apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI",system-ui,sans-serif;--shadow:0 1px 2px rgba(0,0,0,.04),0 8px 28px rgba(0,0,0,.06)}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 var(--font);-webkit-font-smoothing:antialiased}
.wrap{max-width:1120px;margin:0 auto;padding:0 20px}
header{padding:56px 0 24px}
.eyebrow{font-size:.8rem;font-weight:600;color:var(--ink2);margin:0 0 6px;letter-spacing:.01em}
h1{font-size:clamp(1.9rem,4vw,2.8rem);line-height:1.1;letter-spacing:-.02em;margin:0 0 14px}
h2{font-size:1.5rem;letter-spacing:-.02em;margin:0 0 8px}
h3{font-size:1rem;margin:0 0 2px}
.lead{font-size:1.15rem;color:var(--ink2);max-width:65ch;margin:0}
section{padding:28px 0}
.sub{color:var(--ink2);max-width:70ch;margin:0 0 16px}
.card{background:var(--surface);border-radius:18px;box-shadow:var(--shadow);padding:18px 20px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,330px),1fr));gap:14px}
.cap{font-size:.82rem;color:var(--ink2);margin:0 0 8px}
.kv{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:.86rem;color:var(--ink2);margin:8px 0 6px;font-variant-numeric:tabular-nums}
.kv b{color:var(--ink)}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,220px),1fr));gap:14px;margin:8px 0 0}
.tile .n{font-size:2rem;font-weight:650;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
.tile .l{font-size:.86rem;color:var(--ink2)}
svg{width:100%;height:auto;display:block}
svg text{font:10px var(--font);fill:var(--ink2)}
svg.q text{font-size:11px}
svg .gl{stroke:var(--grid);stroke-width:1}
svg .dl{fill:var(--ink);font-weight:600}
.tw{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:.88rem;font-variant-numeric:tabular-nums}
th,td{padding:8px 10px;border-bottom:1px solid var(--grid);text-align:right;vertical-align:top}
th{font-size:.74rem;color:var(--ink2);font-weight:600}
th:first-child,td:first-child,td:last-child,th:last-child{text-align:left}
td small{display:block;color:var(--ink2);font-size:.76rem}
td.b{font-weight:650}
.legend{display:flex;gap:18px;font-size:.84rem;color:var(--ink2);margin:0 0 10px;flex-wrap:wrap}
.legend i{display:inline-block;width:22px;height:0;border-top:2.4px solid #2a78d6;vertical-align:middle;margin-right:6px}
.legend i.p{border-top:2px dashed #1d1d1f}
ul{padding-left:1.2em;max-width:75ch}li{margin:0 0 6px}
footer{padding:30px 0 50px;color:var(--ink2);font-size:.84rem}
"""

REPORT_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Sinusoidal dip prediction</title><style>{css}</style></head>
<body><main class="wrap">
<header><p class="eyebrow">Tire shape · internal · {made}</p>
<h1>The dip a log did not see, predicted.</h1>
<p class="lead">Many logs see only part of the dip: the bottom is lost to sample holes, or nothing is seen near the middle at a fast wheel. Each of these {n_part} partial shapes is fitted by the closest of {n_donors} complete shapes, written as {K} harmonics of the wheel turn, and that shape fills in what the log missed.</p>
<div class="tiles">
<div class="card tile"><div class="n">{b_med} mm</div><div class="l">typical depth miss with the bottom hidden (±12°); {b_worst} mm at worst</div></div>
<div class="card tile"><div class="n">{q6_med} mm</div><div class="l">typical miss when only the top 60 % of the dip is seen; {q6_worst} mm at worst</div></div>
<div class="card tile"><div class="n">{q4_worst} mm</div><div class="l">worst miss when only the top 40 % is seen: below that, a guess</div></div>
</div></header>

<section><p class="eyebrow">The check</p><h2>How far the prediction lands.</h2>
<p class="sub">Every complete shape was hidden the way the logs hide theirs and predicted from the other complete shapes (never from itself). The less of the dip a log saw, the further the prediction can land.</p>
<div class="card">{qsvg}<div class="tw"><table><tr><th>Seen</th><th>Depth miss, median mm</th><th>Depth miss, worst mm</th><th>Angle 10 mm below, median miss °</th></tr>{qrows}</table></div></div></section>

<section><p class="eyebrow">Partial shapes</p><h2>Measured and predicted.</h2>
<div class="legend"><span><i></i>measured (the median of the kept turns)</span><span><i class="p"></i>predicted (the closest complete shape, fitted)</span></div>
<div class="grid">{cards}</div>
<div class="card" style="margin-top:14px"><div class="tw"><table>
<tr><th>Shape</th><th>rpm</th><th>Seen to, mm</th><th>Predicted depth, mm</th><th>{top} closest, mm</th><th>Angle 10 mm below, °</th><th>Miss on the seen points, mm</th><th>Its own holes on the complete shapes: median / worst miss, mm</th><th>Closest complete shape</th></tr>
{table}</table></div></div></section>

<section><p class="eyebrow">The donors</p><h2>The complete shapes.</h2>
<p class="sub">The shapes whose bottom was seen in {dn} turns or more and {ds} % of their angles within ±60° drawn. Each is written as {K} harmonics of the turn. Each is also predicted from the other complete shapes with nothing hidden, as the pages show it; the last two columns are its own check with the bottom hidden.</p>
<div class="card"><div class="tw"><table><tr><th>Shape</th><th>rpm</th><th>Depth, mm</th><th>Width at half depth, °</th><th>Harmonic fit, rms mm</th><th>Predicted from the others, mm</th><th>Predicted with the bottom hidden, mm</th><th>Miss, mm</th></tr>{drows}</table></div></div></section>

<section><p class="eyebrow">Method</p><h2>How it is made.</h2>
<ul>
<li>Each shape is the median dip of its kept turns, as the tire shape tool saves it: mm below the rest of the tire against degrees of the turn.</li>
<li>The dip is periodic in the wheel's turn, so it is written as harmonics: sine waves at 1×, 2× … {K}× the turn. 20 was chosen by the check: 8 harmonics miss the depth by about 3 mm and 12 by about 1 mm (reading shallow, as the flat bottom is rounded off); 20 miss by about 0.4 mm, and 30, or the median itself, do no better once much is hidden.</li>
<li>Each complete shape is scaled to depth 1 and to half-width 1 at half depth. A partial shape is fitted by each of them on the angles it saw within ±{fitdeg}°: depth, width, centre and the free level's offset. The one that misses the seen points least is the prediction; the {top} closest give the spread.</li>
<li>Depth and widths of a prediction are measured on the predicted dip exactly as on a measured one.</li>
<li>A shape seen less than {min_mm:g} mm deep, or at too few angles, is not predicted.</li>
<li>Settings of this report: {settings}.</li>
<li>Any complete shape may be the donor, from any tire. Where the donor's wheel turned {rpmfar} rpm or more faster or slower, it is named: a faster wheel smears the dip wider and shallower.</li>
<li>A bigger miss on the seen points means a noisier shape (the 11.10 drives): read its prediction with that miss in mind.</li>
</ul></section>
</main>
<footer><div class="wrap">Whilx Inc. · Load-Sense tire shape · {made}</div></footer>
</body></html>
"""


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Predict the whole dip of partial tire shapes from the closest complete one.")
    ap.add_argument("--check", action="store_true", help="the leave-one-out check")
    ap.add_argument("--report", action="store_true", help="write the internal report")
    ap.add_argument("--set", nargs="*", default=[], metavar="KEY=VALUE",
                    help="settings for this run: " + ", ".join(f"{k} (default {d})" for k, d, *_ in PARAMS))
    a = ap.parse_args()
    prm = params(dict(x.split("=", 1) for x in a.set))
    print("settings: " + " · ".join(f"{k} {v}" for k, v in prm.items()))
    import tire_profiles as tp
    libs = tp.libraries()
    if a.report:
        print(f"report -> {report(libs, prm)}")
        return
    if a.check:
        D, parts, rows = check(libs, prm)
        for key, name in [("bottom", "bottom ±12° hidden")] + [(f"q{q}", f"top {round(q * 100)} % seen") for q in (0.9, 0.8, 0.7, 0.6, 0.5, 0.4)] \
                + [(p["id"], f"holes of {p['label']} · {p['log']}") for p in parts]:
            sm = summary(rows, key)
            if sm:
                print(f"  {name[:60]:60} depth miss median {sm['med']:5.2f} worst {sm['worst']:5.2f} mm"
                      + (f"   w10 median {sm['wmed']:.2f}°" if sm["wmed"] is not None else ""))
        return
    for sid, p in library_predictions(libs, prm).items():
        cid, _, k = sid.rpartition(":")
        s = libs[cid]["shapes"][int(k)]
        if not p:
            print(f"  {sid:26} {s['label'][:16]:16} too little seen")
            continue
        print(f"  {sid:26} {s['label'][:16]:16} {'whole  ' if p['whole'] else 'partial'} rpm {s['rpm']:6.1f}  seen to {p['seen']:5.1f} -> depth {p['depth']:5.1f}"
              f" ({p['spread'][0]:.1f}-{p['spread'][1]:.1f})  w10 {p['w10']}  miss {p['miss']:.2f}  donor {p['donor']['label']} · {p['donor']['log'][:24]}"
              + ("  [rpm far]" if p["far_rpm"] else ""))


if __name__ == "__main__":
    main()
