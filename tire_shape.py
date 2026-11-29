"""tire_shape.py - mark the shapes of a tire in a Load-Sense log and compare them.

    py tire_shape.py                        the picker (tire_profiles.py): every log with a tire shape, by campaign
                                            and kind; mark its shapes, save them, compare saved shapes across logs
    py tire_shape.py "<log.xlsx>"           the tool page: mark each shape's start and finish on the log's
                                            timeline; the shapes and the comparisons follow at once
        --ranges <file>                     start from these shapes (the page's "Save ranges" writes the file);
                                            the business brief is written too
        --internal                          also the internal note: sample holes, cold air after a deflate
        --tire "235/55 R18"                 the tire's size: widths in mm and the round view to scale
        --out <page.html>                   the tool page (default "<log name> shapes.html" next to the log)
        --no-open                           write the pages, don't open them

Reads a web_dashboard log the way log_viewer.py does, finds every wheel turn with the Load Algo page's dip
trigger, and writes self-contained HTML pages (Chart.js inlined from dash/vendor/, so they open with no
internet). How the numbers are made: NOTES below (on the tool page under "How the shapes are made").

The ranges file: one shape a line, "m:ss-m:ss  label" (times from the log's first row). A "group:" line
starts a group (two at most), "project:" names the project for the tool page's footer, "tire:" the size.
A label with "kN" and "PSI" numbers ("6 kN 35 PSI") lets the pages say how the shape changes per kN or PSI.
"""
import argparse
import datetime as dt
import hashlib
import html
import json
import math
import re
import sys
import webbrowser
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True            # importing from dash/ must not touch its tracked .pyc files
sys.path.insert(0, str(HERE))
import log_viewer as lv  # noqa: E402  (reading, the Load Algo page's dips, the file dialog; puts dash/ + tools/Algo on the path)
import log_loader  # noqa: E402

CHART_JS = lv.SW / "dash" / "vendor" / "chart.umd.js"

FREE_DEG = (100.0, 180.0)    # the free level: the median of the turn this far from the dip
CORE_DEG = 70.0              # the dip lies within this of its centre
BOTTOM_GAP_DEG = 3.0         # the bottom counts only with no hole wider than this below half depth
CROSS_GAP_DEG = 4.0          # a width needs samples this close on both sides of its crossing (egged_algo)
PROFILE_GAP_DEG = 2.5        # a turn's shape is not drawn across a hole wider than this
CENTRE_MM = 5.0              # 0 degrees = the middle of the dip where it is this deep
REL = (25, 50, 75, 90)       # widths at these shares of the depth ...
ABS = (5, 10, 15, 20)        # ... and this far below the free level (the load algo's levels)
KEEP_DEPTH_MM = 2.0          # a turn in a range is kept when its depth is this close to the range's median ...
KEEP_WIDTH_DEG = 6.0         # ... and its width 10 mm below (5 mm on shallow dips) this close.
#   Set by the road noise of the 24.09 Real Egged logs (one shape each; turns 0.4-1 mm and 2-4° apart): the least
#   that gives every one its shape, with 2/3 or more of its turns kept. 0.3 mm / 1.5° (the dyno's) left three
#   without a shape; on the 04.11 dyno this keeps 3 turns more and moves the shapes 0.04 mm / 0.04° at most.
MIN_SHARE = 0.25             # an angle of the shape needs this share of the kept turns (and 3 at least)
GRID = np.concatenate([np.arange(-180.0, -60.0, 1.0), np.arange(-60.0, 60.0001, 0.5),
                       np.arange(61.0, 180.0001, 1.0)])
PSI_PER_BAR = 14.5037738
KG_PER_KN = 101.97
T_AIR_K = 293.15             # the tire air's temperature for the cold-air estimate (not in the log)
RAMPS = {1: ["#f0a07a", "#d4541c", "#8f3a14"],   # group 1: orange, light -> dark = a bigger flat spot
         2: ["#86b6ef", "#2a78d6", "#104281"],   # group 2: blue (both validated as ordinal ramps)
         0: ["#a1a1a6", "#6e6e73", "#3a3a3c"]}   # no group: grey

NOTES = [
    "Every dip in the distance is one wheel turn. The dips are found with the Load Algo page's dip trigger"
    " (load_algo_dash.html, dip_views.js) over the whole log, as log_viewer.py finds them.",
    "There is no IMU in these logs, so the wheel angle comes from time: each turn's own period, from one dip to"
    " the next. 0° is the middle of the dip where it is 5 mm deep.",
    f"The rest of the tire (the free level) is the median distance {FREE_DEG[0]:g}-{FREE_DEG[1]:g}° away from"
    " the dip. Depth is the free level minus the dip's lowest point (a 3-sample mean). It is only taken when"
    f" no samples are missing below half depth (no hole wider than {BOTTOM_GAP_DEG:g}°).",
    "Widths are measured at 25, 50, 75 and 90 % of the depth (half depth is what the Load Algo page shows) and"
    " 5, 10, 15 and 20 mm below the free level (the load algo's levels). A width is only taken when the"
    f" samples on both sides of each crossing are at most {CROSS_GAP_DEG:g}° apart.",
    f"In each range, a turn is kept when its depth is within {KEEP_DEPTH_MM:g} mm of the range's median and its"
    f" width 10 mm below is within {KEEP_WIDTH_DEG:g}° of the median: turns on a load or pressure change drop"
    " out. A turn with samples missing at the bottom adds its other samples to the shape, not its depth.",
    "The shape is the median of the kept turns at every angle (every 0.5° within 60° of the dip, every 1°"
    f" beyond). An angle needs {MIN_SHARE:.0%} of the kept turns, and 3 at least. The noise band holds the"
    " middle 80 % of the turns (10th to 90th percentile). Each number is the median of the kept turns' values.",
    "The round view is the shape around the whole turn, seen from the wheel's centre. Without the tire's size"
    " it is a drawing: the flat spot is drawn deeper so the change shows, the same for every shape.",
    "Loads are the bench's settings, as written in the labels: the log itself has no load.",
    "On a faster wheel the samples lie further apart in degrees; every hole limit above then widens to twice the"
    " angle between two samples.",
    "Compare shapes at one wheel speed: a faster wheel smears the dip (wider and shallower).",
]


# ============================================================================ reading
def load(path, unit=None):
    """One Load-Sense unit of the log (the sheet named unit; else the one with the most distance): clean
    distance samples on the log's clock, the pressure, commands."""
    sheets = lv.read_log(path)
    ls = [sh for sh in sheets if len(sh["dist"]) >= 100 and (unit is None or sh["sheet"] == unit)]
    if not ls:
        raise SystemExit(f"{Path(path).name}: no Load-Sense distance in this log"
                         + (f" for {unit}" if unit else "") + " - the tire shape needs it")
    sh = max(ls, key=lambda s: len(s["dist"]))
    t0 = min(s["t_min"] for s in sheets)
    dev0 = min(x[0] for x in sh["dist"])
    s = log_loader._build(dict(imu=sh["imu"], dist=sh["dist"], status=[], states=[], t0=dev0, rows=sh["rows"],
                               device_id=None, timebase="device"), "dash_xlsx")
    dist = s["dist"]
    if len(dist) < 100:
        raise SystemExit(f"{Path(path).name}: too few clean distance samples for a tire shape")
    # the device clock on the log's: the frame with the least delay is the closest to none (log_viewer)
    dist[:, 0] += dev0 / 1000.0 + float(np.percentile(sh["off"], 2)) - t0
    P = sorted((t - t0, p) for t, p in sh["P"])
    cmds = []
    for t, text, _dev in sorted(sh["C"]):
        c = lv.parse_cmd(text)
        if c["kind"] in ("INF", "DEF", "STOP") and not (cmds and cmds[-1][1] == c["kind"] and t - t0 - cmds[-1][0] < 3):
            cmds.append((round(t - t0, 2), c["kind"], c["words"]))
    first = dt.datetime.fromtimestamp(t0)
    unit = max(sh["devs"], key=sh["devs"].get) if sh["devs"] else sh["sheet"]
    return dict(t=dist[:, 0].copy(), d=dist[:, 1].copy(), tP=np.array([x[0] for x in P]),
                pP=np.array([x[1] for x in P]), cmds=cmds, unit=unit, dur=sh["t_max"] - t0,
                date=first.strftime("%d.%m.%Y"), clock=first.strftime("%H:%M:%S"),
                day0=(first - first.replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds())


# ============================================================================ one record per wheel turn
def _gap(a, fixed):
    """A hole limit [deg]: the fixed one, or twice the angle between two samples on a faster wheel."""
    sp = float(np.median(np.diff(a))) if len(a) > 2 else 0.0
    return max(fixed, 2.0 * sp)


def _cross(a, dd, ib, y):
    """The dip's falling and rising crossings of level y [deg], or None when a hole sits on one."""
    left, right = np.nonzero(dd[:ib] >= y)[0], np.nonzero(dd[ib:] >= y)[0]
    if not len(left) or not len(right):
        return None
    i, j = int(left[-1]), ib + int(right[0])
    lim = _gap(a, CROSS_GAP_DEG)
    if i + 1 >= len(a) or a[i + 1] - a[i] > lim or a[j] - a[j - 1] > lim:
        return None
    af = a[i] + (dd[i] - y) / (dd[i] - dd[i + 1]) * (a[i + 1] - a[i]) if dd[i] != dd[i + 1] else a[i]
    ar = a[j - 1] + (y - dd[j - 1]) / (dd[j] - dd[j - 1]) * (a[j] - a[j - 1]) if dd[j] != dd[j - 1] else a[j]
    return float(af), float(ar)


def _measure(a, dd):
    """Free level, bottom and widths of one turn's samples (a: degrees from a centre guess)."""
    fm = (np.abs(a) >= FREE_DEG[0]) & (np.abs(a) <= FREE_DEG[1])
    core = np.nonzero(np.abs(a) <= CORE_DEG)[0]
    if fm.sum() < 20 or len(core) < 10:
        return None
    F = float(np.median(dd[fm]))
    sm = np.convolve(dd, np.ones(3) / 3, "same")              # against the sensor's 0.08 mm steps
    ib = int(core[np.argmin(sm[core])])
    B = float(sm[ib]) if 0 < ib < len(dd) - 1 else float(dd[ib])
    depth = F - B
    below = np.nonzero((dd < F - 0.5 * depth) & (np.abs(a) <= CORE_DEG))[0]
    whole = False
    if len(below) >= 5:
        i0, i1 = max(0, below[0] - 1), min(len(a) - 1, below[-1] + 1)
        whole = float(np.max(np.diff(a[i0:i1 + 1]))) <= _gap(a, BOTTOM_GAP_DEG)
    w = {}
    for f in REL:
        c = _cross(a, dd, ib, F - f / 100 * depth) if whole else None
        w[f"r{f}"] = c
    for L in ABS:
        w[f"a{L}"] = _cross(a, dd, ib, F - L) if depth > L + 0.5 else None
    return dict(F=F, B=B, depth=depth, whole=whole, w=w)


def turns(t, d, dips):
    """One record per dip: its period, free level, bottom, widths and its shape on GRID (mm below the free level)."""
    per = np.array([x["period"] if x["period"] else np.nan for x in dips])
    gm = float(np.nanmedian(per)) if np.isfinite(per).any() else None
    out = []
    for k, x in enumerate(dips):
        near = per[max(0, k - 5):k + 6]
        near = near[np.isfinite(near)]
        P = float(np.median(near)) if len(near) >= 3 else gm
        if not P:
            continue
        c = x["t"]
        lo, hi = np.searchsorted(t, c - P / 2), np.searchsorted(t, c + P / 2)
        if hi - lo < 50:
            continue
        m = _measure((t[lo:hi] - c) / P * 360.0, d[lo:hi])
        if m is None:
            continue
        # 0 deg = the middle of the dip 5 mm down (it survives a hole at the bottom); a hole on one of
        # those crossings: 10 mm down, then half depth
        mid = m["w"]["a5"] or m["w"]["a10"] or m["w"]["r50"]
        if mid is None:
            out.append(dict(t=c, P=P, prof=None, **m))
            continue
        c += 0.5 * (mid[0] + mid[1]) / 360.0 * P
        lo, hi = np.searchsorted(t, c - P / 2), np.searchsorted(t, c + P / 2)
        a, dd = (t[lo:hi] - c) / P * 360.0, d[lo:hi]
        m = _measure(a, dd)
        if m is None:
            continue
        # the turn's shape on GRID: straight lines between samples, nothing across a hole
        i1 = np.clip(np.searchsorted(a, GRID), 1, len(a) - 1)
        i0 = i1 - 1
        gap = a[i1] - a[i0]
        ok = (GRID >= a[0]) & (GRID <= a[-1]) & (gap <= _gap(a, PROFILE_GAP_DEG))
        f = (GRID - a[i0]) / np.where(gap > 0, gap, 1.0)
        prof = np.where(ok, dd[i0] + f * (dd[i1] - dd[i0]) - m["F"], np.nan)
        out.append(dict(t=c, P=P, prof=prof, **m))
    return out


def turn_table(R, tP, pP):
    """The turns as columns, rounded the way the page gets them (the page's numbers come from these)."""
    r2 = lambda v, n=2: None if v is None or not math.isfinite(v) else round(float(v), n)
    wd = lambda c: None if c is None else c[1] - c[0]
    T = dict(t=[r2(x["t"], 3) for x in R], P=[r2(x["P"], 4) for x in R], F=[r2(x["F"]) for x in R],
             B=[r2(x["B"]) for x in R], depth=[r2(x["depth"]) if x["whole"] else None for x in R],
             whole=[int(x["whole"]) for x in R],
             psi=[r2(float(np.interp(x["t"], tP, pP))) if len(tP) else None for x in R],
             rpm=[r2(60.0 / x["P"]) for x in R],
             w={f"r{f}": [r2(wd(x["w"][f"r{f}"])) for x in R] for f in REL},
             prof=[None if x["prof"] is None else [None if not math.isfinite(v) else int(round(v * 100)) for v in x["prof"]]
                   for x in R])
    T["w"].update({f"a{L}": [r2(wd(x["w"][f"a{L}"])) for x in R] for L in ABS})
    return T


# ============================================================================ a range -> its shape (the page's engine, mirrored)
def pct(v, q):
    """Linear-interpolated percentile (numpy's default); the page's pct() is the same."""
    s = sorted(v)
    if not s:
        return None
    pos = (len(s) - 1) * q
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def range_result(T, a, b):
    """The kept turns of one range, its median shape (with the noise band) and its numbers."""
    n = len(T["t"])
    ins = [k for k in range(n) if a <= T["t"][k] <= b and T["prof"][k] is not None]
    md = pct([T["depth"][k] for k in ins if T["depth"][k] is not None], .5)
    wkey = "a10" if ins and 2 * sum(T["w"]["a10"][k] is not None for k in ins) >= len(ins) else "a5"
    mw = pct([T["w"][wkey][k] for k in ins if T["w"][wkey][k] is not None], .5)
    kept = [k for k in ins
            if not (md is not None and T["depth"][k] is not None and abs(T["depth"][k] - md) > KEEP_DEPTH_MM)
            and not (mw is not None and T["w"][wkey][k] is not None and abs(T["w"][wkey][k] - mw) > KEEP_WIDTH_DEG)]
    need = max(3, math.ceil(MIN_SHARE * len(kept)))
    med, lo, hi = [], [], []
    for j in range(len(GRID)):
        v = [T["prof"][k][j] for k in kept if T["prof"][k][j] is not None]
        ok = len(v) >= need
        med.append(pct(v, .5) / 100 if ok else None)
        lo.append(pct(v, .1) / 100 if ok else None)
        hi.append(pct(v, .9) / 100 if ok else None)

    def stat(vals):
        vals = [v for v in vals if v is not None]
        return dict(m=pct(vals, .5), lo=pct(vals, .1), hi=pct(vals, .9), n=len(vals))
    nums = {key: stat([T[key][k] for k in kept]) for key in ("F", "depth", "psi", "rpm")}
    nums.update({key: stat([T["w"][key][k] for k in kept]) for key in T["w"]})
    return dict(a=a, b=b, n_in=len(ins), kept=kept, wkey=wkey, med=med, lo=lo, hi=hi, nums=nums)


def parse_label(label):
    kn = re.search(r"(\d+(?:\.\d+)?)\s*kN", label, re.I)
    psi = re.search(r"(\d+(?:\.\d+)?)\s*PSI", label, re.I)
    return (float(kn.group(1)) if kn else None), (float(psi.group(1)) if psi else None)


def group_info(shapes, res, g):
    """What changes in group g (load at one pressure, or pressure at one load), its order and its slopes."""
    mem = [i for i, s in enumerate(shapes) if s["g"] == g]
    lab = {i: parse_label(shapes[i]["label"]) for i in mem}
    both = [i for i in mem if None not in lab[i]]
    kind = None
    if len(both) >= 2 and len(both) == len(mem):
        kn, ps = [lab[i][0] for i in mem], [lab[i][1] for i in mem]
        if max(ps) - min(ps) <= 0.5 and max(kn) - min(kn) >= 0.5:
            kind = "load"
        elif max(kn) - min(kn) <= 0.5 and max(ps) - min(ps) >= 0.5:
            kind = "psi"
    order = (sorted(mem, key=lambda i: lab[i][0]) if kind == "load" else
             sorted(mem, key=lambda i: -lab[i][1]) if kind == "psi" else mem)
    info = dict(g=g, mem=mem, order=order, kind=kind)
    if kind:
        x = {i: lab[i][0] if kind == "load" else lab[i][1] for i in mem}

        def slope(key):
            pts = [(x[i], res[i]["nums"][key]["m"]) for i in mem if res[i]["nums"][key]["m"] is not None]
            if len(pts) < 2:
                return None
            xs, ys = np.array([p[0] for p in pts]), np.array([p[1] for p in pts])
            return float(np.polyfit(xs, ys, 1)[0]) if np.ptp(xs) > 0 else None
        info.update(x=x, depth_slope=slope("depth"), w10_slope=slope("a10"), w50_slope=slope("r50"))
    return info


def colours(shapes, infos):
    """One hue a group, light -> dark in the group's order (a bigger flat spot is darker)."""
    col = {}
    grouped = {i for inf in infos for i in inf["order"]}
    lanes = [(inf["g"], inf["order"]) for inf in infos] + [(0, [i for i in range(len(shapes)) if i not in grouped])]
    for g, order in lanes:
        ramp = RAMPS[g]
        n = len(order)
        for k, i in enumerate(order):
            pos = 1.0 if n == 1 else 2.0 * k / (n - 1)
            a, b = int(math.floor(pos)), min(2, int(math.floor(pos)) + 1)
            col[i] = _mix(ramp[a], ramp[b], pos - a)
    return [col[i] for i in range(len(shapes))]


def _mix(c1, c2, f):
    p = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    q = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(u + (v - u) * f):02x}" for u, v in zip(p, q))


# ============================================================================ ranges files
def _sec(s):
    s = s.strip()
    if ":" in s:
        m, sec = s.rsplit(":", 1)
        return int(m) * 60 + float(sec)
    return float(s)


RANGE_RE = re.compile(r"^(\d+(?::\d{1,2}(?:\.\d+)?)?|\d+\.\d+)\s*[-–]\s*(\d+(?::\d{1,2}(?:\.\d+)?)?|\d+\.\d+)\s+(.+)$")


def read_ranges(path):
    """A ranges file -> dict(project, tire, groups, shapes=[{a, b, label, g}])."""
    out = dict(project="", tire="", groups=["", ""], shapes=[])
    g = 0
    for raw in Path(path).read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, _, val = line.partition(":")
        if key.strip().lower() in ("project", "tire") and _:
            out[key.strip().lower()] = val.strip()
            continue
        if key.strip().lower() == "group" and _:
            g += 1
            if g <= 2:
                out["groups"][g - 1] = val.strip()
            else:
                print(f"  ranges: only two groups - '{val.strip()}' and its shapes are not grouped")
            continue
        m = RANGE_RE.match(line)
        if not m:
            print(f"  ranges: not understood, skipped: {line}")
            continue
        a, b = sorted((_sec(m.group(1)), _sec(m.group(2))))
        out["shapes"].append(dict(a=a, b=b, label=m.group(3).strip(), g=g if g <= 2 else 0))
    return out


def mss(s, frac=False):
    s = max(0.0, s)
    if frac:
        return f"{int(s // 60)}:{s % 60:04.1f}"
    s = int(round(s))
    return f"{s // 60}:{s % 60:02d}"


# ============================================================================ the internal note's numbers
def holes(t, R):
    """Every hole in the distance stream: frame-sized (a lost radio frame) or held back (another length)."""
    dt_ = np.diff(t)
    gi = np.nonzero(dt_ > 0.015)[0]
    if not len(gi):
        return dict(frame=None, list=[])
    ms = dt_[gi] * 1000
    cand = ms[(ms > 40) & (ms < 80)]
    frame = float(np.median(cand)) if len(cand) >= 5 else None
    tc = np.array([x["t"] for x in R])
    Pp = np.array([x["P"] for x in R])
    out = []
    for i, m in zip(gi, ms):
        mid = 0.5 * (t[i] + t[i + 1])
        k = int(np.argmin(np.abs(tc - mid))) if len(tc) else None
        ang = None if k is None else float((mid - tc[k]) / Pp[k] * 360.0)
        if ang is not None and abs(ang) > 180:
            ang = None
        # radio: whole frames, or less than one and a half (part of a frame); the rest was held back on the device
        fr = bool(frame and (m < 1.5 * frame or any(abs(m - j * frame) <= 6 for j in range(1, 5))))
        out.append([round(float(mid), 2), round(float(m), 1), None if ang is None else round(ang, 1), int(fr)])
    return dict(frame=None if frame is None else round(frame, 1), list=out)


def cold_air(T, tP, pP, cmds, dur):
    """After each deflate: how far the free level and the pressure come back (both say how cold the air got)."""
    out = []
    tt = np.array(T["t"])
    F = np.array([np.nan if v is None else v for v in T["F"]])
    nxt = [c[0] for c in cmds]
    for k, (tc, kind, words) in enumerate(cmds):
        if kind != "DEF" or not len(tP):
            continue
        t_next = next((x for x in nxt if x > tc + 3), dur)
        w = (tP > tc) & (tP < min(tc + 90, t_next))
        if w.sum() < 3:
            continue
        i = int(np.argmin(np.where(w, pP, np.inf)))
        t_end, p_min = float(tP[i]), float(pP[i])
        last = (tP >= t_next - 10) & (tP < t_next)
        if last.sum() < 2 or t_next - t_end < 25:
            continue
        p_set = float(np.median(pP[last]))
        a = (tt >= t_end + 3) & (tt <= t_end + 12)
        z = np.nonzero((tt > t_end) & (tt < t_next))[0][-5:]
        if a.sum() < 2 or len(z) < 3:
            continue
        f_cold, f_set = float(np.nanmedian(F[a])), float(np.nanmedian(F[z]))
        out.append(dict(t_cmd=tc, t_end=round(t_end, 1), t_next=round(t_next, 1), words=words,
                        p_min=round(p_min, 2), p_set=round(p_set, 2), dp=round(p_set - p_min, 2),
                        f_cold=round(f_cold, 2), f_set=round(f_set, 2), df=round(f_cold - f_set, 2),
                        dT_p=round(T_AIR_K * (p_set - p_min) / (p_set + PSI_PER_BAR), 1),
                        dT_f=round(2 * T_AIR_K * (f_cold - f_set) / f_set, 1)))
    return out


# ============================================================================ build
def build(log, ranges, tire, unit=None):
    L = load(log, unit)
    t, d = L["t"], L["d"]
    dips = lv.dips_from_distance(t, d)
    R = turns(t, d, dips)
    if not R:
        raise SystemExit(f"{Path(log).name}: no wheel turns found in the distance")
    T = turn_table(R, L["tP"], L["pP"])
    span = (t[-1] - t[0]) or 1.0
    stamp = hashlib.sha1(json.dumps(ranges, sort_keys=True).encode()).hexdigest()[:10]
    name = Path(log).name
    title = re.sub(r"^\d{2}_\d{2}_\d{4}_\d{2}_\d{2}_\d{2}\s*", "", Path(log).stem).strip(" -") or Path(log).stem
    thin = max(1, len(L["tP"]) // 4000)
    data = dict(log=name, title=title, date=L["date"], clock=L["clock"], day0=round(L["day0"], 3),
                unit=L["unit"], dur=round(L["dur"], 2), hz=round(len(t) / span), n_dips=len(dips),
                made=dt.date.today().strftime("%d.%m.%Y"), grid=[float(g) for g in GRID],
                keep=dict(depth=KEEP_DEPTH_MM, width=KEEP_WIDTH_DEG, share=MIN_SHARE),
                ramps={str(k): v for k, v in RAMPS.items()}, kg_per_kn=KG_PER_KN, psi_per_bar=PSI_PER_BAR,
                T=T, pressure=[[round(float(a), 2), round(float(b), 2)] for a, b in zip(L["tP"][::thin], L["pP"][::thin])],
                cmds=L["cmds"], notes=NOTES,
                preset=dict(stamp=stamp, project=ranges.get("project", ""), tire=tire or ranges.get("tire", ""),
                            groups=ranges.get("groups", ["", ""]), shapes=ranges.get("shapes", [])))
    return data, L, R


def results(data):
    """The Python engine over the preset ranges (the page computes the same live)."""
    shapes = data["preset"]["shapes"]
    res = [range_result(data["T"], s["a"], s["b"]) for s in shapes]
    infos = [group_info(shapes, res, g) for g in (1, 2) if any(s["g"] == g for s in shapes)]
    return res, infos, colours(shapes, infos)


def console(data, res, infos):
    print(f"{data['log']}: unit {data['unit']}, {mss(data['dur'])} long, {data['n_dips']} dips ->"
          f" {len(data['T']['t'])} turns, {data['hz']} distance samples/s")
    f = lambda v, n=2: "   -  " if v is None else f"{v:6.{n}f}"
    shapes = data["preset"]["shapes"]
    if shapes:
        print("   #  range          turns kept  PSI     free   depth(n)    w50    w5    w10    w15  label")
    for i, (s, r) in enumerate(zip(shapes, res)):
        N = r["nums"]
        print(f"  {i + 1:2d}  {mss(s['a'])}-{mss(s['b']):<7} {r['n_in']:5d} {len(r['kept']):4d}  {f(N['psi']['m'])}"
              f" {f(N['F']['m'])} {f(N['depth']['m'])}({N['depth']['n']:2d}) {f(N['r50']['m'], 1)} {f(N['a5']['m'], 1)}"
              f" {f(N['a10']['m'], 1)} {f(N['a15']['m'], 1)}  {s['label']}")
        dropped = [k for k in range(len(data["T"]["t"])) if s["a"] <= data["T"]["t"][k] <= s["b"]
                   and data["T"]["prof"][k] is not None and k not in r["kept"]]
        if dropped:
            print(f"        dropped: {', '.join(mss(data['T']['t'][k], True) for k in dropped)}")
    for inf in infos:
        if inf["kind"]:
            u = "kN" if inf["kind"] == "load" else "PSI"
            print(f"  group {inf['g']} ({inf['kind']}): depth {inf['depth_slope']:+.3f} mm/{u},"
                  f" w10 {inf['w10_slope'] if inf['w10_slope'] is None else round(inf['w10_slope'], 3)} deg/{u},"
                  f" w50 {inf['w50_slope'] if inf['w50_slope'] is None else round(inf['w50_slope'], 3)} deg/{u}")


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Mark the shapes of a tire in a Load-Sense log and compare them.")
    ap.add_argument("log", nargs="?", help="the log (.xlsx / .csv); a file dialog opens when left out")
    ap.add_argument("--ranges", help="the shapes: a ranges file (the page's Save ranges writes one)")
    ap.add_argument("--internal", action="store_true", help="also write the internal note (sample holes, cold air)")
    ap.add_argument("--tire", help='the tire size, e.g. "235/55 R18": widths in mm, the round view to scale')
    ap.add_argument("--out", help='the tool page (default: "<log name> shapes.html" next to the log)')
    ap.add_argument("--no-open", action="store_true", help="write the pages, don't open them")
    ap.add_argument("--summary", action="store_true", help="print the numbers only, write nothing")
    a = ap.parse_args()
    if not a.log:                          # no log named: pick one from the tire shape profiles
        import tire_profiles
        tire_profiles.serve(open_browser=not a.no_open)
        return
    log = Path(a.log)
    if log.name.startswith("~$"):
        raise SystemExit(f"{log.name} is Excel's lock file - pick the log itself")
    ranges = read_ranges(a.ranges) if a.ranges else dict(project="", tire="", groups=["", ""], shapes=[])
    print(f"log {log}")
    data, L, R = build(log, ranges, a.tire)
    res, infos, cols = results(data)
    console(data, res, infos)
    try:                                   # the predicted dip of every shape, from the shape library
        import tire_profiles
        data["pred"] = tire_profiles.page_preds(None, data, data["preset"]["shapes"])
    except Exception as e:  # noqa: BLE001
        print(f"no prediction: {type(e).__name__}: {e}")
    if a.summary:
        return
    out = Path(a.out) if a.out else log.with_name(f"{log.stem} shapes.html")
    written = [out]
    out.write_text(tool_page(data), encoding="utf-8")
    if ranges["shapes"]:
        brief = out.with_name(f"{out.stem} - brief.html")
        brief.write_text(brief_page(data, res, infos, cols), encoding="utf-8")
        written.append(brief)
    if a.internal:
        note = out.with_name(f"{out.stem} - internal.html")
        note.write_text(note_page(data, L, R, res, cols), encoding="utf-8")
        written.append(note)
    for p in written:
        print(f"wrote {p}")
    if not a.no_open:
        webbrowser.open(out.resolve().as_uri())


def _blob(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def _chartjs():
    return CHART_JS.read_text(encoding="utf-8").replace("</script", "<\\/script")


def tool_page(data):
    return (TOOL_HTML.replace("__TITLE__", html.escape(data["title"])).replace("__CSS__", CSS)
            .replace("__CHARTJS__", _chartjs()).replace("__SHARED__", SHARED_JS).replace("__DATA__", _blob(data)))


def _about(v):
    return f"{abs(v):.0f}" if abs(v) >= 2 else f"{abs(v):.1f}"


def _list(xs):
    xs = [f"{x:g}" for x in xs]
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def brief_page(data, res, infos, cols):
    """The business brief: plain words and pictures, only the median shapes, no customer or project name."""
    shapes, G = data["preset"]["shapes"], np.array(data["grid"])
    e = html.escape
    lab = [parse_label(s["label"]) for s in shapes]

    def filled(med):                        # the drawing: holes in the median bridged straight (a picture)
        v = np.array([np.nan if x is None else x for x in med], float)
        ok = np.isfinite(v)
        return None if ok.sum() < 10 else [round(float(x), 2) for x in np.interp(G, G[ok], v[ok])]
    m = lambda i, k: res[i]["nums"][k]["m"]
    S = [dict(label=s["label"], col=cols[i], r=filled(res[i]["med"]), depth=m(i, "depth"), w10=m(i, "a10"))
         for i, s in enumerate(shapes)]
    Lg = next((f for f in infos if f["kind"] == "load"), None)
    Pg = next((f for f in infos if f["kind"] == "psi"), None)
    rpm = pct([v for v in data["T"]["rpm"] if v is not None], .5) or 0
    month = dt.datetime.strptime(data["date"], "%d.%m.%Y").strftime("%B %Y")
    bar = lambda p: (p + 0) / PSI_PER_BAR          # gauge PSI -> gauge bar
    stats, secs, points = [], [], []

    def per_mm(inf):
        o = [i for i in inf["order"] if m(i, "depth") is not None and m(i, "a10") is not None]
        if len(o) < 2 or abs(m(o[-1], "depth") - m(o[0], "depth")) < .2:
            return None
        return (m(o[-1], "a10") - m(o[0], "a10")) / (m(o[-1], "depth") - m(o[0], "depth"))

    def switch(inf, gid):
        btn = "".join(f'<button type="button" data-i="{i}" aria-pressed="{str(k == len(inf["order"]) - 1).lower()}">{e(shapes[i]["label"])}</button>'
                      for k, i in enumerate(inf["order"]))
        return (f'<div class="seg" data-sec="{gid}" role="group" aria-label="Pick a shape">{btn}<button type="button" data-i="all" aria-pressed="false">All</button></div>'
                f'<svg class="tire" id="{gid}" viewBox="0 0 400 400" role="img" aria-label="The tire\'s outline for each shape"></svg><p class="read" id="{gid}r"></p>')
    if Lg and Lg["depth_slope"] is not None:
        o = Lg["order"]
        p = lab[o[0]][1]
        stats.append((f"≈ {_about(Lg['depth_slope'])}", "mm", f"flatter for every extra kN on the tire (about {round(KG_PER_KN, -1):.0f} kg)"))
        w0, w1 = m(o[0], "a10"), m(o[-1], "a10")
        longer = (f" The flattened part also got longer: 10 mm in from the tire's round shape it spans {w0:.0f}° of the wheel's"
                  f" turn at {Lg['x'][o[0]]:g} kN and {w1:.0f}° at {Lg['x'][o[-1]]:g} kN.") if w0 and w1 else ""
        secs.append(f"""<section id="load"><p class="eyebrow">More load</p><h2>More load, a bigger flat spot.</h2>
          <p class="sub">At {p:g} PSI the test bench pressed the tire down with {_list([Lg['x'][i] for i in o])} kN. Each extra kN pushed the
          tire in about {Lg['depth_slope']:.1f} mm more, from {m(o[0], 'depth'):.1f} mm to {m(o[-1], 'depth'):.1f} mm.{longer}</p>
          <div class="card">{switch(Lg, 'tL')}</div></section>""")
    if Pg and Pg["depth_slope"] is not None:
        o = Pg["order"]
        p0, p1, kn = Pg["x"][o[0]], Pg["x"][o[-1]], lab[o[0]][0]
        dd = m(o[-1], "depth") - m(o[0], "depth")
        stats.append((f"≈ {_about(dd)}", "mm", f"flatter from {p0:g} to {p1:g} PSI ({bar(p0):.1f} → {bar(p1):.1f} bar)"))
        secs.append(f"""<section id="air"><p class="eyebrow">Less air</p><h2>Less air, a bigger flat spot, and a different one.</h2>
          <p class="sub">At {kn:g} kN we let air out of the tire, from {p0:g} to {p1:g} PSI. It sank in {dd:.1f} mm more, from
          {m(o[0], 'depth'):.1f} mm to {m(o[-1], 'depth'):.1f} mm: about {-Pg['depth_slope']:.1f} mm for every PSI it lost.</p>
          <div class="card">{switch(Pg, 'tP')}</div></section>""")
    stats.append(("Every", "turn", f"a new reading of the shape, {rpm:.0f} times a minute in this test"))
    kl, kp = (per_mm(Lg) if Lg else None), (per_mm(Pg) if Pg else None)
    fp = None
    if kl is not None and kp is not None:
        if kl > 1.15 * kp:
            fp = ("Both make the tire flatter, but not in the same way. For the same extra depth, more load spreads the flat"
                  f" spot further than less air does: about {kl:.1f}° of the turn per mm, against {kp:.1f}°.")
        elif kp > 1.15 * kl:
            fp = ("Both make the tire flatter, but not in the same way. For the same extra depth, less air spreads the flat"
                  f" spot further than more load does: about {kp:.1f}° of the turn per mm, against {kl:.1f}°.")
        if fp:
            secs.append(f"""<section id="marks"><p class="eyebrow">Two causes</p><h2>Two causes, two fingerprints.</h2>
              <p class="sub">{fp} The unit also measures the tire's pressure directly, so the two can be kept apart and the shape
              read as load.</p><div class="card"><svg class="map" id="fpMap" viewBox="0 0 640 360" role="img"
              aria-label="Depth against length of the flat spot: one line for load, one for pressure"></svg>
              <p class="read">Each dot is one shape. Across: how long the flat spot is, 10 mm in. Down: how deep it is.</p></div></section>""")
    points.append(("Load, from inside the tire.", "The flat spot's depth and length follow the load on the wheel, turn by turn."))
    if fp:
        points.append(("Air loss and extra load, told apart.", "They leave different marks on the shape, and the unit reads the pressure itself."))
    points.append(("Seen on every turn.", f"No extra test needed: the shape is there each time the wheel goes round ({rpm:.0f} a minute here)."))
    loads = sorted({x for x, _ in lab if x is not None})
    psis = sorted({p for _, p in lab if p is not None}, reverse=True)
    cond = (f"Measured on a test bench (dyno) at {rpm:.0f} rpm" + (f", with the bench set to {_list(loads)} kN" if loads else "")
            + (f" and the tire at {_list(psis)} PSI" if psis else "") + ". Loads are the bench's settings.")
    hero_shape = int(np.argmin([abs((x["depth"] or 0) - np.median([y["depth"] or 0 for y in S])) for x in S]))
    B = dict(grid=data["grid"], shapes=S, hero=hero_shape,
             groups={"tL": Lg["order"] if Lg else [], "tP": Pg["order"] if Pg else []},
             fp=[[dict(x=m(i, "a10"), y=m(i, "depth"), col=cols[i], label=shapes[i]["label"]) for i in f["order"]]
                 for f in (Lg, Pg) if f] if fp else [])
    stat_html = "".join(f'<div class="stat"><div class="n">{n}<span class="u">{u}</span></div><div class="d">{e(d)}</div></div>' for n, u, d in stats[:3])
    pts_html = "".join(f"<li><b>{e(a)}</b> {e(b)}</li>" for a, b in points)
    return (BRIEF_HTML.replace("__STATS__", stat_html).replace("__SECTIONS__", "\n".join(secs))
            .replace("__POINTS__", pts_html).replace("__COND__", e(cond))
            .replace("__FOOT__", e(f"Whilx Inc. · Tire shape · {month}"))
            .replace("__SHARED__", SHARED_JS).replace("__DATA__", _blob(B)))


def note_page(data, L, R, res, cols):
    """The internal note: where samples go missing and how cold air after a deflate makes the ultrasonic read long."""
    e = html.escape
    H = holes(L["t"], R)
    cold = cold_air(data["T"], L["tP"], L["pP"], data["cmds"], data["dur"])
    shapes = data["preset"]["shapes"]
    lst = H["list"]
    near = lambda h: h[2] is not None and abs(h[2]) <= 45
    frame = [h for h in lst if h[3]]
    held = [h for h in lst if not h[3]]
    held_near = sum(near(h) for h in held)
    turns_n = len(data["T"]["t"])
    per_turn = len(frame) / turns_n if turns_n else 0
    rows = []
    for i, s in enumerate(shapes):
        r = res[i]
        inr = [h for h in lst if s["a"] <= h[0] <= s["b"]]
        rows.append(dict(label=s["label"], rng=f"{mss(s['a'])}–{mss(s['b'])}", kept=len(r["kept"]), n_in=r["n_in"],
                         bottom=r["nums"]["depth"]["n"], frame=sum(h[3] for h in inr), held=sum(1 - h[3] for h in inr),
                         held_near=sum((1 - h[3]) and near(h) for h in inr), col=cols[i]))
    gate = held and held_near / len(held) >= 0.5
    worst = min(rows, key=lambda x: x["bottom"] / max(1, x["kept"])) if rows else None
    find = []
    frame_near = sum(near(h) for h in frame)
    find.append(f"<b>Radio frames.</b> {len(frame)} holes are lost frames or parts of one ({H['frame']} ms a frame), about"
                f" {per_turn:.1f} a turn, spread around the whole turn ({frame_near} of them within 45° of the dip). They cost a"
                " few samples; the turn's other samples still give its shape.")
    if held:
        find.append(f"<b>Held back on the device.</b> {len(held)} holes are longer than a frame and a half but not whole frames."
                    f" {held_near} of them sit within 45° of the dip's middle, on the steep side going down and at the bottom."
                    + (f" Worst at {e(worst['label'])}: the bottom was seen in {worst['bottom']} of {worst['kept']} kept turns." if worst else ""))
    if gate:
        find.append("<b>Why: the firmware's distance gate.</b> <code>DistanceGate</code> (lib/hardware/DistanceGate.h) holds back"
                    " a sample more than <code>DIST_GATE_MM</code> = 2 mm from the last one it sent, unless"
                    " <code>DIST_GATE_N</code> = 10 in a row agree (src/mitigation_PCB.cpp). On a deep dip two samples 5 ms apart"
                    " differ by more than 2 mm, so the flank is dropped until ten samples at the flat bottom agree, or the"
                    " signal comes back near the held value. Deeper or faster dips lose more: the 05.11 dips at 132 rpm that read"
                    " 6 mm deep may be this gate, not the sensor smearing them (worth a look).")
    if cold:
        dts = [x for c in cold for x in (c["dT_p"], c["dT_f"])]
        find.append(f"<b>Cold air after a deflate.</b> After each deflate the free level reads long by"
                    f" {_list(sorted({round(c['df'], 1) for c in cold}))} mm and comes back over about a minute, while the pressure"
                    f" climbs back {_list(sorted({round(c['dp'], 1) for c in cold}))} PSI. Both point to the same cooling of about"
                    f" {min(dts):.0f}–{max(dts):.0f} K: the air cooled as it expanded, sound is slower in cold air, so the ultrasonic"
                    " reads long. For about a minute after a pressure change, every distance (and the dip depth in mm) reads up to"
                    f" about {max(c['df'] / c['f_set'] * 100 for c in cold):.1f} % long a few seconds after the deflate, and more"
                    " just after it; widths in degrees don't change.")
    checks = ["Look at the gate against the dip's slope: the mm between two samples at the wheel's speed, or let samples"
              " through while the signal is inside a dip. A report, not a change: the firmware stays as it is." if gate else None,
              "Correct the ultrasonic for the air's temperature (speed of sound grows with the square root of the temperature), or"
              " wait for the pressure to settle before reading a shape." if cold else None,
              "Check the 05.11 132 rpm log for the same held-back holes." if gate else None]
    N = dict(t=data["T"]["t"], F=data["T"]["F"], pressure=data["pressure"], cmds=data["cmds"], dur=data["dur"],
             holes=lst, ranges=[[s["a"], s["b"], cols[i]] for i, s in enumerate(shapes)])
    table =("<tr><th>Shape</th><th>Range</th><th>Turns kept</th><th>Bottom seen</th><th>Radio holes</th><th>Held back</th>"
             "<th>… near the dip</th></tr>"
             + "".join(f'<tr><td><i class="dot" style="background:{r["col"]}"></i> {e(r["label"])}</td><td>{r["rng"]}</td>'
                       f'<td>{r["kept"]} / {r["n_in"]}</td><td>{r["bottom"]}</td><td>{r["frame"]}</td><td>{r["held"]}</td>'
                       f'<td>{r["held_near"]}</td></tr>' for r in rows))
    ctab = ("<tr><th>Deflate at</th><th>Pressure low → settled</th><th>Free level cold → settled</th><th>Cooling, from the"
            " pressure</th><th>… from the free level</th></tr>"
            + "".join(f"<tr><td>{mss(c['t_cmd'])}</td><td>{c['p_min']:.2f} → {c['p_set']:.2f} PSI</td>"
                      f"<td>{c['f_cold']:.2f} → {c['f_set']:.2f} mm</td><td>{c['dT_p']:.1f} K</td><td>{c['dT_f']:.1f} K</td></tr>"
                      for c in cold))
    foot = " · ".join(x for x in ("Whilx Inc.", data["preset"].get("project", "").strip(),
                                  f"Tire shape test {data['date']}", "internal") if x)
    return (NOTE_HTML.replace("__TITLE__", e(data["title"])).replace("__CHARTJS__", _chartjs()).replace("__CSS__", CSS)
            .replace("__HEAD__", e(f"Load-Sense log · {data['date']} · {data['clock']} · unit {data['unit']}"))
            .replace("__FIND__", "".join(f"<li>{x}</li>" for x in find))
            .replace("__CHECKS__", "".join(f"<li>{e(x)}</li>" for x in checks if x))
            .replace("__TABLE__", table).replace("__CTAB__", ctab if cold else "<tr><td>No deflate with a settled stretch after it in this log.</td></tr>")
            .replace("__FOOT__", e(foot)).replace("__DATA__", _blob(N)))


# ============================================================================ the tool page
CSS = r"""
:root{
  color-scheme:light;
  --bg:#f5f5f7; --surface:#ffffff; --fill:#f0f0f3; --grid:#e8e8ed; --line:#d2d2d7;
  --ink:#1d1d1f; --ink2:#6e6e73; --ink3:#a1a1a6;
  --accent:#0071e3;                                  /* controls and links only, never data */
  --radius:24px;
  --shadow:0 1px 2px rgba(0,0,0,.04),0 8px 28px rgba(0,0,0,.06);
  --ease-out:cubic-bezier(.23,1,.32,1);
  --font:-apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI",system-ui,sans-serif;
  font-size:112.5%;
}
*{box-sizing:border-box}
html{scroll-behavior:smooth;-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font-family:var(--font);line-height:1.5;-webkit-font-smoothing:antialiased}
.wrap{max-width:1120px;margin:0 auto;padding:0 max(20px,env(safe-area-inset-left)) 0 max(20px,env(safe-area-inset-right))}
nav.top{position:sticky;top:0;z-index:10;background:rgba(245,245,247,.8);-webkit-backdrop-filter:saturate(180%) blur(20px);backdrop-filter:saturate(180%) blur(20px);border-bottom:1px solid rgba(0,0,0,.07)}
nav.top .wrap{display:flex;align-items:center;gap:22px;height:54px;overflow-x:auto;scrollbar-width:none}
nav.top .wrap::-webkit-scrollbar{display:none}
nav.top b{font-size:1rem;font-weight:600;white-space:nowrap;letter-spacing:-.01em}
nav.top a{color:var(--ink2);text-decoration:none;font-size:.8rem;white-space:nowrap}
nav.top .ctl{margin-left:auto;display:flex;gap:10px;align-items:center;flex:none}
@media (hover:hover) and (pointer:fine){nav.top a:hover{color:var(--ink)}}
header.hero{text-align:center;padding:clamp(48px,8vw,100px) 0 clamp(28px,4vw,48px)}
.eyebrow{font-size:.9rem;font-weight:600;color:var(--ink2);letter-spacing:.01em;margin:0}
h1{font-size:clamp(2.6rem,7vw,4.6rem);line-height:1.03;letter-spacing:-.03em;font-weight:700;margin:.2em 0 .3em}
.lead{font-size:clamp(1.15rem,2.4vw,1.5rem);line-height:1.4;color:var(--ink2);max-width:34em;margin:0 auto;letter-spacing:-.01em}
section{padding-top:clamp(56px,9vw,104px);scroll-margin-top:54px}
h2{font-size:clamp(2rem,5vw,3.2rem);line-height:1.06;letter-spacing:-.028em;font-weight:700;margin:.15em 0 .3em;max-width:18em}
.sub{font-size:clamp(1.05rem,2vw,1.3rem);color:var(--ink2);max-width:38em;margin:0 0 28px;line-height:1.42}
h3{font-size:1.05rem;font-weight:600;margin:0 0 2px;letter-spacing:-.01em}
.cap{font-size:.85rem;color:var(--ink2);margin:0 0 12px}
.card{background:var(--surface);border-radius:var(--radius);box-shadow:var(--shadow);padding:clamp(18px,3vw,32px)}
.card + .card{margin-top:16px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,230px),1fr));gap:16px;margin-top:8px}
.n{font-size:clamp(2.3rem,5vw,3.3rem);font-weight:700;letter-spacing:-.035em;line-height:1;font-variant-numeric:tabular-nums}
.u{font-size:1rem;color:var(--ink2);font-weight:500;letter-spacing:0;margin-left:6px}
.stat .t{font-size:1.05rem;font-weight:600;margin-top:14px;letter-spacing:-.01em}
.stat .d{font-size:.92rem;color:var(--ink2);margin-top:6px;line-height:1.4}
.chart{position:relative;height:clamp(220px,32vw,340px)}
.chart.xs{height:110px}
.chart.sm{height:200px}
.bar{display:flex;flex-wrap:wrap;align-items:flex-end;justify-content:space-between;gap:12px 16px;margin-bottom:6px}
.seg{display:inline-flex;background:var(--fill);border-radius:11px;padding:3px;gap:2px;flex:none}
.seg button{border:0;background:transparent;font:inherit;font-size:.85rem;font-weight:500;color:var(--ink);padding:7px 13px;border-radius:9px;cursor:pointer;white-space:nowrap;
  transition:background-color 200ms ease,box-shadow 200ms ease,transform 120ms var(--ease-out)}
.seg button[aria-pressed="true"]{background:#fff;box-shadow:0 1px 3px rgba(0,0,0,.12),0 1px 1px rgba(0,0,0,.04)}
.seg button:active,.btn:active,.chip:active,.tog:active{transform:scale(.97)}
button:focus-visible,input:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.btn{border:0;background:var(--fill);font:inherit;font-size:.88rem;font-weight:500;color:var(--ink);padding:9px 15px;border-radius:11px;cursor:pointer;transition:transform 120ms var(--ease-out),background-color 200ms ease}
.btn.pri{background:var(--accent);color:#fff}
.tog{border:0;font:inherit;font-size:.82rem;font-weight:500;padding:7px 12px 7px 10px;border-radius:999px;cursor:pointer;background:var(--fill);color:var(--ink);display:inline-flex;align-items:center;gap:8px;white-space:nowrap;transition:transform 120ms var(--ease-out)}
.tog i{width:26px;height:16px;border-radius:999px;background:var(--line);position:relative;transition:background-color 200ms ease}
.tog i::after{content:"";position:absolute;top:2px;left:2px;width:12px;height:12px;border-radius:50%;background:#fff;box-shadow:0 1px 2px rgba(0,0,0,.2);transition:transform 200ms var(--ease-out)}
.tog[aria-pressed="true"] i{background:var(--accent)}
.tog[aria-pressed="true"] i::after{transform:translateX(10px)}
.legend{display:flex;flex-wrap:wrap;gap:4px 16px;margin:4px 0 10px}
.legend button{display:inline-flex;align-items:center;gap:8px;border:0;background:none;font:inherit;font-size:.88rem;color:var(--ink);cursor:pointer;padding:6px 0}
.legend button[aria-pressed="false"]{color:var(--ink3)}
.legend button[aria-pressed="false"] i{opacity:.25}
.legend i,.dot{width:11px;height:11px;border-radius:50%;display:inline-block;flex:none;background:var(--c)}
.tlwrap{position:relative}
.selbox{position:absolute;pointer-events:none;background:rgba(0,113,227,.08);border:1px solid rgba(0,113,227,.35);border-radius:4px}
.dual{position:relative;height:34px;margin:4px 0 6px}
.dual .track{position:absolute;left:0;right:0;top:15px;height:4px;border-radius:2px;background:var(--grid)}
.dual .span{position:absolute;top:15px;height:4px;border-radius:2px;background:var(--c,var(--ink2))}
.dual input{position:absolute;left:0;top:0;width:100%;height:34px;margin:0;pointer-events:none;-webkit-appearance:none;appearance:none;background:transparent}
.dual input::-webkit-slider-runnable-track{background:transparent;height:34px}
.dual input::-moz-range-track{background:transparent}
.dual input::-webkit-slider-thumb{-webkit-appearance:none;pointer-events:auto;width:24px;height:24px;margin-top:5px;border-radius:50%;background:#fff;cursor:ew-resize;
  box-shadow:0 0 0 2px var(--c,var(--ink2)),0 2px 8px rgba(0,0,0,.18)}
.dual input::-moz-range-thumb{pointer-events:auto;width:22px;height:22px;border:0;border-radius:50%;background:#fff;cursor:ew-resize;box-shadow:0 0 0 2px var(--c,var(--ink2)),0 2px 8px rgba(0,0,0,.18)}
.dual input:disabled{display:none}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin:14px 0 12px}
.chip{border:0;font:inherit;font-size:.88rem;color:var(--ink);background:var(--fill);padding:8px 13px;border-radius:999px;cursor:pointer;display:inline-flex;align-items:center;gap:8px;
  transition:transform 120ms var(--ease-out),box-shadow 200ms ease,background-color 200ms ease}
.chip[aria-pressed="true"]{background:#fff;box-shadow:0 0 0 2px var(--c),0 2px 8px rgba(0,0,0,.08)}
.chip b{font-weight:600}
.chip.add{color:var(--accent);background:transparent;box-shadow:inset 0 0 0 1px var(--line)}
.edit{display:flex;flex-wrap:wrap;align-items:center;gap:10px 14px;padding:14px 0 4px;border-top:1px solid var(--grid)}
.edit label{display:flex;align-items:center;gap:8px;font-size:.88rem;color:var(--ink2)}
.edit input[type=text]{font:inherit;font-size:.95rem;color:var(--ink);background:var(--fill);border:0;border-radius:10px;padding:8px 11px;min-width:0}
#lab{width:15em}#g1n,#g2n{width:13em}#tireIn{width:9em}
.readout{font-size:.9rem;color:var(--ink2);margin:8px 0 0;font-variant-numeric:tabular-nums}
.readout b{color:var(--ink);font-weight:600}
.row2{display:flex;flex-wrap:wrap;gap:10px 14px;align-items:center;margin-top:14px;padding-top:14px;border-top:1px solid var(--grid)}
.row2 .note{font-size:.82rem;color:var(--ink2)}
.shapes{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,500px),1fr));gap:16px}
.shead{display:flex;gap:12px;align-items:flex-start}
.shead .dot{margin-top:7px}
.pair{display:grid;grid-template-columns:minmax(150px,200px) 1fr;gap:16px;align-items:center;margin-top:8px}
.pair.big{grid-template-columns:minmax(220px,340px) 1fr}
.pair.big .chart{height:clamp(260px,34vw,360px)}
.round{width:100%;height:auto;display:block}
.kv{display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));gap:10px;margin-top:14px}
.kv div{background:var(--fill);border-radius:14px;padding:10px 12px}
.kv span{display:block;font-size:.75rem;color:var(--ink2);font-weight:500}
.kv b{display:block;font-size:1.25rem;font-weight:600;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
.spread{display:none;font-size:.72rem;color:var(--ink2);font-variant-numeric:tabular-nums}
.pl{display:block;font-size:.72rem;font-weight:500;color:var(--ink2)}
body.noise .spread{display:block}
.foot{font-size:.88rem;color:var(--ink2);margin:14px 0 0;max-width:60em}
.empty{color:var(--ink2);font-size:1rem}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
.tw{overflow-x:auto}
.nums th{font-size:.75rem;color:var(--ink2);font-weight:600;text-align:right;padding:6px 10px;border-bottom:1px solid var(--grid);white-space:nowrap;vertical-align:bottom}
.nums td{padding:10px;text-align:right;border-bottom:1px solid var(--grid);white-space:nowrap;vertical-align:top;font-size:.92rem}
.nums th:nth-child(-n+3),.nums td:nth-child(-n+3){text-align:left}
.nums td.big{font-size:1.05rem;font-weight:600}
details{background:var(--surface);border-radius:18px;box-shadow:var(--shadow);margin-top:12px}
summary{list-style:none;cursor:pointer;padding:18px 22px;font-weight:600;font-size:1rem;display:flex;align-items:center;justify-content:space-between;gap:16px}
summary::-webkit-details-marker{display:none}
summary::after{content:"";flex:none;width:9px;height:9px;border-right:2px solid var(--ink3);border-bottom:2px solid var(--ink3);transform:translateY(-3px) rotate(45deg);transition:transform 200ms var(--ease-out)}
details[open] summary::after{transform:translateY(2px) rotate(-135deg)}
.dc{padding:0 22px 22px}
.dc li{margin:8px 0;font-size:.92rem;line-height:1.5;max-width:70ch}
footer{margin:clamp(56px,9vw,100px) 0 0;padding:22px 0 calc(28px + env(safe-area-inset-bottom));border-top:1px solid var(--line);color:var(--ink2);font-size:.8rem;text-align:center}
@media (max-width:640px){:root{font-size:106.25%} .pair,.pair.big{grid-template-columns:1fr} .round{max-width:260px;margin:0 auto} nav.top .ctl .seg{display:none}}
@media (prefers-reduced-motion:reduce){html{scroll-behavior:auto} *{transition:none!important}}
@media print{nav.top,.dual,.chips,.edit,.row2{display:none} body{background:#fff} .card,details{box-shadow:none;border:1px solid var(--line);break-inside:avoid}}
"""

TOOL_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Tire shape · __TITLE__</title>
<script>__CHARTJS__</script>
<style>__CSS__</style>
</head>
<body>
<nav class="top"><div class="wrap">
  <b>Tire shape</b>
  <a href="#test">The test</a><a href="#shapes">Shapes</a><a href="#g1" id="nav1">Group 1</a><a href="#g2" id="nav2">Group 2</a><a href="#all">All</a><a href="#numbers">Numbers</a>
  <span class="ctl">
    <button type="button" class="tog" id="noiseBtn" aria-pressed="false"><i></i>Show the noise</button>
    <span class="seg" id="viewSeg" role="group" aria-label="Dip view"><button type="button" data-v="rel" aria-pressed="true">Dip</button><button type="button" data-v="abs" aria-pressed="false">From the sensor</button></span>
  </span>
</div></nav>

<main class="wrap">
<header class="hero">
  <p class="eyebrow" id="eyebrow"></p>
  <h1 id="h1">Tire shape</h1>
  <p class="lead" id="lead"></p>
</header>
<div class="stats" id="stats"></div>

<section id="test">
  <p class="eyebrow">The test</p>
  <h2>Mark each shape.</h2>
  <p class="sub">Every dot is one turn of the wheel. Pick a shape below, then drag across the chart to mark where it starts and ends, or move the two handles under it. The turns that are not steady drop out by themselves.</p>
  <div class="card">
    <h3>Tire pressure</h3><p class="cap">PSI</p>
    <div class="chart xs"><canvas id="cP" aria-label="Tire pressure over the log"></canvas></div>
    <div class="bar" style="margin-top:14px">
      <div><h3 id="tlH">Dip depth, every turn</h3><p class="cap" id="tlCap"></p></div>
      <span class="seg" id="tlSeg" role="group" aria-label="Timeline shows"><button type="button" data-m="depth" aria-pressed="true">Depth</button><button type="button" data-m="w10" aria-pressed="false">Width 10 mm below</button></span>
    </div>
    <div class="tlwrap"><div class="chart"><canvas id="cT" aria-label="Dip depth of every wheel turn, with the marked shapes"></canvas></div><div class="selbox" id="selbox" hidden></div></div>
    <div class="dual" id="dual"><div class="track"></div><div class="span" id="dualSpan"></div>
      <input type="range" id="rA" min="0" max="1" step="0.1" value="0" aria-label="Start of the shape">
      <input type="range" id="rB" min="0" max="1" step="0.1" value="1" aria-label="End of the shape"></div>
    <div class="chips" id="chips"></div>
    <div class="edit" id="edit">
      <label>Label <input type="text" id="lab" autocomplete="off" spellcheck="false"></label>
      <span class="seg" id="grpSeg" role="group" aria-label="Group"></span>
      <button type="button" class="btn" id="delBtn">Delete</button>
    </div>
    <p class="readout" id="readout"></p>
    <div class="row2">
      <label class="note">Group 1 <input type="text" id="g1n" autocomplete="off" style="font:inherit;font-size:.9rem;background:var(--fill);border:0;border-radius:10px;padding:7px 10px"></label>
      <label class="note">Group 2 <input type="text" id="g2n" autocomplete="off" style="font:inherit;font-size:.9rem;background:var(--fill);border:0;border-radius:10px;padding:7px 10px"></label>
      <label class="note">Tire size <input type="text" id="tireIn" placeholder="e.g. 235/55 R18" autocomplete="off" style="font:inherit;font-size:.9rem;background:var(--fill);border:0;border-radius:10px;padding:7px 10px"></label>
      <span class="note" id="tireNote"></span>
      <span style="margin-left:auto;display:flex;gap:8px;align-items:center"><span class="note" id="saveNote"></span><button type="button" class="btn" id="resetBtn">Back to the file's ranges</button><button type="button" class="btn pri" id="saveBtn">Save ranges</button></span>
    </div>
  </div>
</section>

<section id="shapes">
  <p class="eyebrow">Every shape</p>
  <h2 id="shapesH">The shapes.</h2>
  <p class="sub" id="shapesSub"></p>
  <div class="shapes" id="shapeGrid"></div>
</section>

<section id="g1" hidden>
  <p class="eyebrow" id="g1E"></p><h2 id="g1H"></h2><p class="sub" id="g1S"></p>
  <div class="card"><div class="legend" id="g1L"></div><div class="pair big"><svg class="round" id="g1R" viewBox="0 0 240 240" role="img" aria-label="Round view of the group's shapes"></svg><div class="chart"><canvas id="g1C" aria-label="Dip profiles of the group"></canvas></div></div><p class="foot" id="g1F"></p></div>
</section>
<section id="g2" hidden>
  <p class="eyebrow" id="g2E"></p><h2 id="g2H"></h2><p class="sub" id="g2S"></p>
  <div class="card"><div class="legend" id="g2L"></div><div class="pair big"><svg class="round" id="g2R" viewBox="0 0 240 240" role="img" aria-label="Round view of the group's shapes"></svg><div class="chart"><canvas id="g2C" aria-label="Dip profiles of the group"></canvas></div></div><p class="foot" id="g2F"></p></div>
</section>

<section id="all">
  <p class="eyebrow">All together</p>
  <h2 id="allH">Every shape at once.</h2>
  <p class="sub" id="allS"></p>
  <div class="card"><div class="legend" id="aL"></div><div class="pair big"><svg class="round" id="aR" viewBox="0 0 240 240" role="img" aria-label="Round view of every shape"></svg><div class="chart"><canvas id="aC" aria-label="Dip profiles of every shape"></canvas></div></div></div>
  <div class="card">
    <div class="bar"><div><h3 id="mapH">Load or pressure?</h3><p class="cap" id="mapCap">Each dot is one shape: how wide its dip is against how deep it is. The lines join each group in its order.</p></div>
      <span class="seg" id="mapSeg" role="group" aria-label="Width measured at"><button type="button" data-w="r50" aria-pressed="false">Half depth</button><button type="button" data-w="a5" aria-pressed="false">5 mm</button><button type="button" data-w="a10" aria-pressed="true">10 mm</button><button type="button" data-w="a15" aria-pressed="false">15 mm</button></span></div>
    <div class="chart"><canvas id="mC" aria-label="Dip width against dip depth for every shape"></canvas></div>
    <p class="foot" id="mapF"></p>
  </div>
</section>

<section id="numbers">
  <p class="eyebrow">Numbers</p>
  <h2>Every shape, measured.</h2>
  <p class="sub">The median of each shape's kept turns. With the noise on, the 10th to 90th percentile of the turns sits under each value.</p>
  <div class="card"><div class="tw"><table class="nums" id="numT"></table></div></div>
  <details><summary>How the shapes are made</summary><div class="dc"><ul id="notes"></ul></div></details>
</section>
</main>

<footer><div class="wrap" id="foot"></div></footer>

<script id="data" type="application/json">__DATA__</script>
<script>__SHARED__</script>
<script>
const D = JSON.parse(document.getElementById('data').textContent);
const $ = id => document.getElementById(id);
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const C = {ink:css('--ink'), ink2:css('--ink2'), ink3:css('--ink3'), grid:css('--grid'), accent:css('--accent'), fill:css('--fill')};
const T = D.T, G = D.grid, K = D.keep, N = T.t.length, GL = G.length, mss = TS.mss;
const fx = (v, n = 1) => v == null ? '—' : v.toFixed(n);
const sgn = (v, n = 1) => v == null ? '—' : (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(n);
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;'}[c]));
const alpha = (hex, a) => { const p = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16)); return `rgba(${p[0]},${p[1]},${p[2]},${a})`; };
const W = {r50:'at half depth', a5:'5 mm below', a10:'10 mm below', a15:'15 mm below'};
const rpmAll = TS.pct(T.rpm.filter(x => x != null), .5);

// ---- state: served by the picker, the shapes live in its library (saved on every change, below); a page on its
// own keeps them in the browser for this log, and a new file's ranges win over old marks ----
const KEY = 'tire_shape:' + D.log;
const fresh = () => JSON.parse(JSON.stringify({stamp:D.preset.stamp, project:D.preset.project, tire:D.preset.tire,
                                                groups:D.preset.groups, shapes:D.preset.shapes}));
function loadState(){
  if (D.serve) return fresh();
  try { const s = JSON.parse(localStorage.getItem(KEY)); if (s && s.stamp === D.preset.stamp && Array.isArray(s.shapes)) return s; } catch (e) {}
  return fresh();
}
let st = loadState(), sel = st.shapes.length ? 0 : -1;
let noise = false, view = 'rel', tlMode = 'depth', mapW = 'a10', tire = TS.parseTire(st.tire);
let saveT = 0;
const save = () => { if (D.serve) return autosave();
  clearTimeout(saveT); saveT = setTimeout(() => { try { localStorage.setItem(KEY, JSON.stringify(st)); } catch (e) {} }, 300); };

// ---- the engine over the marked ranges ----
const cache = new Map();
let R = [], INF = [], COL = [];
// the predicted dip of each shape (tire_predict.py, from the closest other complete shape), for the ranges it was
// made for: served, every save brings it again; a shape moved since shows none until then
let PRED = D.pred || [];
const predOf = i => { const p = PRED[i], s = st.shapes[i]; return p && s && p.a === s.a && p.b === s.b ? p : null; };
function resOf(s){
  const k = s.a.toFixed(2) + '|' + s.b.toFixed(2);
  if (!cache.has(k)) { if (cache.size > 400) cache.clear(); cache.set(k, TS.rangeResult(T, s.a, s.b, K, GL)); }
  return cache.get(k);
}
function compute(){
  R = st.shapes.map(resOf);
  INF = [1, 2].filter(g => st.shapes.some(s => s.g === g)).map(g => TS.groupInfo(st.shapes, R, g));
  COL = TS.colours(st.shapes, INF, D.ramps);
}
const gName = g => (st.groups[g - 1] || '').trim() || `Group ${g}`;
const nameOf = i => `${i + 1} · ${st.shapes[i].label}`;
const infoOf = g => INF.find(f => f.g === g);
compute();                                         // the charts below draw the ranges in their colours at once

// ---- charts: quiet axes, horizontal grid only, no animation ----
Chart.defaults.font.family = css('--font');
Chart.defaults.font.size = innerWidth < 640 ? 11 : 12;
Chart.defaults.color = C.ink2;
Chart.defaults.borderColor = C.grid;
Object.assign(Chart.defaults.plugins.tooltip, {backgroundColor:'rgba(255,255,255,0.97)', titleColor:C.ink, bodyColor:C.ink,
  borderColor:'rgba(0,0,0,0.1)', borderWidth:1, padding:10, cornerRadius:10, displayColors:false, caretSize:0});
Chart.defaults.plugins.tooltip.bodyFont = {size:12, weight:'500'};
const AXW = 58;                                      // both timeline charts: one y-axis width, so their x line up
const fitY = s => { s.width = AXW; };

// shaded ranges on both timeline charts
const rangesPlug = {id:'ranges', beforeDatasetsDraw(ch){
  const {ctx, chartArea:a, scales:{x}} = ch;
  ctx.save();
  st.shapes.forEach((s, i) => {
    const x1 = Math.max(a.left, x.getPixelForValue(s.a)), x2 = Math.min(a.right, x.getPixelForValue(s.b));
    if (x2 <= x1 || !COL[i]) return;
    ctx.fillStyle = alpha(COL[i], i === sel ? .2 : .1);
    ctx.fillRect(x1, a.top, x2 - x1, a.bottom - a.top);
    if (i === sel && ch.canvas.id === 'cT') {
      ctx.fillStyle = C.ink;
      for (const xe of [x1, x2]) { ctx.fillRect(xe - 1, a.top, 2, a.bottom - a.top); ctx.beginPath(); ctx.roundRect(xe - 4, (a.top + a.bottom) / 2 - 12, 8, 24, 4); ctx.fill(); }
    }
  });
  ctx.restore();
}};
const cmdPlug = {id:'cmds', afterDatasetsDraw(ch){
  const {ctx, chartArea:a, scales:{x}} = ch;
  ctx.save(); ctx.setLineDash([3, 3]); ctx.strokeStyle = C.ink3; ctx.lineWidth = 1;
  ctx.font = `500 11px ${css('--font')}`; ctx.fillStyle = C.ink2; ctx.textBaseline = 'top';
  D.cmds.forEach(([t, kind]) => { const px = x.getPixelForValue(t); if (px < a.left || px > a.right) return;
    ctx.beginPath(); ctx.moveTo(px, a.top); ctx.lineTo(px, a.bottom); ctx.stroke();
    ctx.fillText(kind === 'DEF' ? 'Deflate' : kind === 'INF' ? 'Inflate' : 'Stop', px + 4, a.top + 2); });
  ctx.restore();
}};
const xTime = top => ({type:'linear', min:0, max:D.dur, grid:{display:false}, border:{color:C.grid},
  ticks:{display:!top, maxTicksLimit:10, maxRotation:0, callback:v => mss(v)}});
const cP = new Chart($('cP'), {type:'line', plugins:[rangesPlug, cmdPlug],
  data:{datasets:[{data:D.pressure.map(p => ({x:p[0], y:p[1]})), borderColor:C.ink, borderWidth:1.5, pointRadius:0, pointHitRadius:6}]},
  options:{responsive:true, maintainAspectRatio:false, animation:false, parsing:false, normalized:true,
    interaction:{mode:'nearest', axis:'x', intersect:false},
    scales:{x:xTime(true), y:{grid:{color:C.grid}, border:{display:false}, ticks:{maxTicksLimit:3}, afterFit:fitY}},
    plugins:{legend:{display:false}, tooltip:{callbacks:{title:() => '', label:it => `${mss(it.parsed.x)} · ${fx(it.parsed.y, 2)} PSI`}}}}});
const dualPlug = {id:'dual', afterLayout(ch){ const a = ch.chartArea, el = $('dual'); el.style.marginLeft = a.left + 'px'; el.style.width = (a.right - a.left) + 'px'; }};
const cT = new Chart($('cT'), {type:'scatter', plugins:[rangesPlug, cmdPlug, dualPlug], data:{datasets:[]},
  options:{responsive:true, maintainAspectRatio:false, animation:false, parsing:false, normalized:true,
    interaction:{mode:'nearest', axis:'xy', intersect:false},
    scales:{x:xTime(false), y:{grid:{color:C.grid}, border:{display:false}, ticks:{maxTicksLimit:5}, afterFit:fitY}},
    plugins:{legend:{display:false}, tooltip:{callbacks:{title:() => '', label:it => it.raw.tip}}}}});

function tlSets(){
  const owner = new Array(N).fill(-1), kept = new Array(N).fill(false);
  st.shapes.forEach((s, i) => { for (let k = 0; k < N; k++) if (owner[k] < 0 && T.t[k] >= s.a && T.t[k] <= s.b) owner[k] = i;
                                R[i].kept.forEach(k => { kept[k] = true; }); });
  const y = k => tlMode === 'depth' ? (T.depth[k] != null ? T.depth[k] : T.F[k] - T.B[k]) : T.w.a10[k];
  const groups = {};
  const put = (key, style) => (groups[key] = groups[key] || Object.assign({data:[], showLine:false}, style)).data;
  for (let k = 0; k < N; k++) {
    const v = y(k); if (v == null) continue;
    const i = owner[k], whole = T.depth[k] != null || tlMode !== 'depth';
    let how = whole ? '' : ' (bottom not seen: at least this deep)';
    let key, style;
    if (i < 0) { key = whole ? 'o' : 'oh'; style = whole ? {backgroundColor:alpha(C.ink3, .55), borderWidth:0, pointRadius:2.5}
                                                      : {backgroundColor:'transparent', borderColor:C.ink3, borderWidth:1.2, pointRadius:2.5}; }
    else if (!kept[k]) { key = 'x' + i; how += ' · not kept: off the range\'s steady value'; style = {pointStyle:'crossRot', borderColor:COL[i], borderWidth:2, pointRadius:5}; }
    else { key = (whole ? 'k' : 'kh') + i; style = whole ? {backgroundColor:COL[i], borderColor:'#fff', borderWidth:1, pointRadius:4}
                                                         : {backgroundColor:'#fff', borderColor:COL[i], borderWidth:1.6, pointRadius:4}; }
    put(key, style).push({x:T.t[k], y:v, tip:`${mss(T.t[k], true)} · ${fx(v, 2)} ${tlMode === 'depth' ? 'mm deep' : '° wide 10 mm below'} · ${fx(T.psi[k], 2)} PSI${how}`});
  }
  return Object.values(groups);
}

// ---- marking on the timeline: drag = the selected shape's range, its edges move one end ----
const cv = $('cT');
cv.style.touchAction = 'pan-y';
let drag = null;
const at = e => { const r = cv.getBoundingClientRect(), x = e.clientX - r.left; return {x, t:Math.max(0, Math.min(D.dur, cT.scales.x.getValueForPixel(x)))}; };
const r1 = v => Math.round(v * 10) / 10;
function edgeAt(x){
  const s = st.shapes[sel]; if (!s) return null;
  if (Math.abs(x - cT.scales.x.getPixelForValue(s.a)) <= 9) return 'a';
  if (Math.abs(x - cT.scales.x.getPixelForValue(s.b)) <= 9) return 'b';
  return null;
}
cv.addEventListener('pointerdown', e => {
  if (e.button !== 0) return;
  const {x, t} = at(e), A = cT.chartArea;
  if (x < A.left - 10 || x > A.right + 10) return;
  const edge = edgeAt(x);
  drag = edge ? {mode:edge} : {mode:'new', x0:x, t0:t, moved:false};
  cv.setPointerCapture(e.pointerId);
});
cv.addEventListener('pointermove', e => {
  const {x, t} = at(e);
  if (!drag) { cv.style.cursor = edgeAt(x) ? 'ew-resize' : 'crosshair'; return; }
  const s = st.shapes[sel];
  if (drag.mode === 'a') { s.a = Math.min(r1(t), s.b - .5); live(); return; }      // the edge follows the pointer 1:1
  if (drag.mode === 'b') { s.b = Math.max(r1(t), s.a + .5); live(); return; }
  if (!drag.moved && Math.abs(x - drag.x0) > 6) drag.moved = true;
  if (drag.moved) {
    const A = cT.chartArea, x1 = Math.max(A.left, Math.min(x, drag.x0)), x2 = Math.min(A.right, Math.max(x, drag.x0)), box = $('selbox');
    Object.assign(box.style, {left:x1 + 'px', width:(x2 - x1) + 'px', top:A.top + 'px', height:(A.bottom - A.top) + 'px'}); box.hidden = false;
    drag.t1 = t;
  }
});
function endDrag(e, cancel){
  if (!drag) return;
  const d = drag; drag = null; $('selbox').hidden = true;
  if (cancel) { renderAll(); return; }
  if (d.mode === 'new') {
    if (d.moved) {
      const a = r1(Math.min(d.t0, d.t1)), b = r1(Math.max(d.t0, d.t1));
      if (b - a >= .5) { if (sel >= 0) Object.assign(st.shapes[sel], {a, b}); else addShape(a, b); }
    } else {
      const t = at(e).t, i = st.shapes.findIndex(s => t >= s.a && t <= s.b);
      if (i >= 0) sel = i;
    }
  }
  renderAll();
}
cv.addEventListener('pointerup', e => endDrag(e, false));
cv.addEventListener('pointercancel', e => endDrag(e, true));

// the two handles under the chart
const rA = $('rA'), rB = $('rB');
[rA, rB].forEach(el => { el.max = Math.ceil(D.dur * 10) / 10; });
rA.addEventListener('input', () => { const s = st.shapes[sel]; if (!s) return; s.a = Math.min(+rA.value, s.b - .5); live(); });
rB.addEventListener('input', () => { const s = st.shapes[sel]; if (!s) return; s.b = Math.max(+rB.value, s.a + .5); live(); });
[rA, rB].forEach(el => el.addEventListener('keydown', e => {
  if (!e.shiftKey || !['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) return;
  e.preventDefault(); el.value = +el.value + (e.key === 'ArrowLeft' || e.key === 'ArrowDown' ? -1 : 1); el.dispatchEvent(new Event('input'));
}));
[rA, rB].forEach(el => el.addEventListener('change', () => renderAll()));

let liveReq = 0;
function live(){ if (!liveReq) liveReq = requestAnimationFrame(() => { liveReq = 0; renderAll(); }); }

function addShape(a, b){
  const last = st.shapes[st.shapes.length - 1];
  if (a == null) { a = last ? Math.min(D.dur - 5, last.b + 5) : 0; b = Math.min(D.dur, a + 20); }
  st.shapes.push({a:r1(a), b:r1(b), label:`Shape ${st.shapes.length + 1}`, g:0});
  sel = st.shapes.length - 1;
}

// ---- the editing row ----
function renderEdit(){
  const s = st.shapes[sel], on = !!s;
  ['lab', 'delBtn'].forEach(id => { $(id).disabled = !on; });
  rA.disabled = rB.disabled = !on;
  $('edit').style.opacity = on ? 1 : .5;
  if (document.activeElement !== $('lab')) $('lab').value = on ? s.label : '';
  $('grpSeg').innerHTML = [1, 2, 0].map(g => `<button type="button" data-g="${g}" aria-pressed="${on && s.g === g}">${g ? esc(gName(g)) : 'No group'}</button>`).join('');
  const dual = $('dual');
  if (on) {
    rA.value = s.a; rB.value = s.b; dual.style.setProperty('--c', COL[sel]);
    const span = $('dualSpan'), w = dual.clientWidth, mx = +rA.max || 1;
    span.style.left = (s.a / mx * w) + 'px'; span.style.width = ((s.b - s.a) / mx * w) + 'px'; span.hidden = false;
    const r = R[sel], Nn = r.nums;
    $('readout').innerHTML = `<b>${esc(nameOf(sel))}</b> · ${mss(s.a, true)} – ${mss(s.b, true)} · ${fx(s.b - s.a, 1)} s · `
      + `<b>${r.kept.length}</b> of ${r.n_in} turns kept · ${fx(Nn.psi.m, 2)} PSI · ${fx(Nn.rpm.m, 1)} rpm`
      + (Nn.depth.n < r.kept.length ? ` · bottom seen in ${Nn.depth.n}` : '');
  } else {
    $('dualSpan').hidden = true;
    $('readout').textContent = st.shapes.length ? 'Pick a shape to move its range.' : 'Add a shape, then drag across the chart to mark it.';
  }
}
$('lab').addEventListener('input', e => { const s = st.shapes[sel]; if (s) { s.label = e.target.value; renderAll(); } });
$('grpSeg').addEventListener('click', e => { const b = e.target.closest('button'); const s = st.shapes[sel]; if (!b || !s) return; s.g = +b.dataset.g; renderAll(); });
$('delBtn').addEventListener('click', () => { if (sel < 0) return; st.shapes.splice(sel, 1); sel = Math.min(sel, st.shapes.length - 1); renderAll(); });
$('g1n').addEventListener('input', e => { st.groups[0] = e.target.value; renderAll(); });
$('g2n').addEventListener('input', e => { st.groups[1] = e.target.value; renderAll(); });
$('tireIn').addEventListener('input', e => { st.tire = e.target.value; tire = TS.parseTire(st.tire); renderAll(); });
$('resetBtn').addEventListener('click', () => {
  if (!confirm(D.serve ? 'Go back to the shapes as they were when you opened this page? The changes since are dropped.'
                       : "Go back to the ranges this page was made with? Your marks here are dropped.")) return;
  st = fresh(); sel = st.shapes.length ? 0 : -1; tire = TS.parseTire(st.tire); syncInputs(); renderAll();
});
// served by the picker (tire_profiles.py): every change goes to the library on this laptop
// (tools/TireShape/shapes/<log>.json) a moment after the last edit, so closing the picker loses nothing.
// A page on its own: Save downloads the ranges file.
const SAVE_URL = D.serve ? '/api/save?id=' + encodeURIComponent(D.serve.id) : '';
const snapOf = () => JSON.stringify({project:st.project, tire:st.tire, groups:st.groups, shapes:st.shapes});
let lastSaved = snapOf(), srvT = 0, sending = false;
function saveLook(k){
  const b = $('saveBtn');
  b.disabled = k === 'saved' || k === 'saving';
  b.textContent = {saved:'Saved', saving:'Saving…', failed:'Not saved, try again'}[k] || 'Save the shapes';
}
function savedLinks(n){
  const q = encodeURIComponent(D.serve.id);
  $('saveNote').innerHTML = n ? `${n} shape${n === 1 ? '' : 's'} kept · <a href="/brief?id=${q}" target="_blank">the brief</a> · <a href="/note?id=${q}" target="_blank">the internal note</a>`
                              : 'No shapes kept for this log';
}
function autosave(){
  if (snapOf() === lastSaved) { if (!sending) saveLook('saved'); return; }
  saveLook('dirty'); clearTimeout(srvT); srvT = setTimeout(push, 800);
}
async function push(){
  clearTimeout(srvT);
  if (sending) return;                                   // the reply sends what changed meanwhile
  const body = snapOf();
  if (body === lastSaved) { saveLook('saved'); return; }
  sending = true; saveLook('saving');
  let ok = false;
  try {
    const j = await (await fetch(SAVE_URL, {method:'POST', headers:{'Content-Type':'application/json'}, body})).json();
    if (!j.ok) throw new Error(j.error || 'not saved');
    lastSaved = body; ok = true; savedLinks(j.n);
    if (j.pred) { PRED = j.pred; renderAll(); }
  } catch (e) {
    saveLook('failed'); $('saveNote').textContent = `Not saved (${e.message || e}). Is the picker still running?`;
  }
  sending = false;
  if (ok) { if (snapOf() !== lastSaved) push(); else saveLook('saved'); }
}
if (D.serve) {
  saveLook('saved'); if (st.shapes.length) savedLinks(st.shapes.length);
  $('resetBtn').textContent = 'Undo my changes';
  const back = document.createElement('a'); back.href = '/'; back.textContent = '← All logs'; back.style.fontWeight = '600';
  document.querySelector('nav.top .wrap').insertBefore(back, document.querySelector('nav.top .wrap').firstChild);
  back.addEventListener('click', async e => {             // the picker shows the shapes as just kept
    if (!sending && snapOf() === lastSaved) return;
    e.preventDefault();
    while (sending) await new Promise(r => setTimeout(r, 80));
    await push(); location.href = '/';
  });
  addEventListener('pagehide', () => { if (snapOf() !== lastSaved) navigator.sendBeacon(SAVE_URL, new Blob([snapOf()], {type:'application/json'})); });
}
$('saveBtn').addEventListener('click', () => {
  if (D.serve) { push(); return; }
  const line = s => { const f = v => Number.isInteger(v) ? mss(v) : mss(v, true); return `${f(s.a)}-${f(s.b)}  ${s.label}`; };
  const txt = ['# Tire shape ranges (tire_shape.py), saved ' + new Date().toLocaleString() + ' from ' + D.log,
    '# One shape a line: m:ss-m:ss from the log\'s first row, then its label. A "group:" line starts a group.',
    'project: ' + (st.project || ''), 'tire: ' + (st.tire || ''), '',
    ...st.shapes.filter(s => !s.g).map(line),
    ...[1, 2].flatMap(g => st.shapes.some(s => s.g === g) ? ['', 'group: ' + gName(g), ...st.shapes.filter(s => s.g === g).map(line)] : [])].join('\n') + '\n';
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([txt], {type:'text/plain'}));
  a.download = D.log.replace(/\.[^.]+$/, '') + ' shapes.txt';
  document.body.appendChild(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 0);
});
function syncInputs(){ $('g1n').value = st.groups[0] || ''; $('g2n').value = st.groups[1] || ''; $('tireIn').value = st.tire || ''; }

function renderChips(){
  $('chips').innerHTML = st.shapes.map((s, i) => `<button type="button" class="chip" data-i="${i}" aria-pressed="${i === sel}" style="--c:${COL[i]}"><i class="dot"></i><b>${i + 1}</b>${esc(s.label)}</button>`).join('')
    + '<button type="button" class="chip add" id="addBtn">+ Add a shape</button>';
}
$('chips').addEventListener('click', e => {
  const b = e.target.closest('button'); if (!b) return;
  if (b.id === 'addBtn') addShape(); else sel = +b.dataset.i;
  renderAll();
});

// ---- the shapes: round view + dip profile ----
const scaleInfo = () => {
  let deep = 1;
  R.forEach(r => r.med.forEach(v => { if (v != null && -v > deep) deep = -v; }));
  return deep;
};
function roundSVG(svg, items, size){
  const c = size / 2, Rr = size * 0.36, deep = scaleInfo();
  const s = tire ? Rr / tire.R : 0.16 * Rr / deep;               // to scale, or the deepest dip at 16 % of the radius
  let out = `<circle cx="${c}" cy="${c}" r="${Rr}" fill="none" stroke="${C.grid}" stroke-width="1.2" stroke-dasharray="3 4"/>`
          + `<circle cx="${c}" cy="${c}" r="${(Rr * 0.5).toFixed(1)}" fill="${C.fill}"/><circle cx="${c}" cy="${c}" r="3" fill="${C.ink3}"/>`;
  items.forEach(o => { const d = TS.outline(G, o.med, c, c, Rr, s); if (d) out += `<path d="${d}" fill="none" stroke="${o.col}" stroke-width="${o.w || 2}" stroke-linejoin="round"${o.dash ? ' stroke-dasharray="5 4"' : ''}/>`; });
  svg.innerHTML = out;
}
const scaleNote = () => tire ? `Round view to scale: ${tire.text}, outer radius about ${Math.round(tire.R)} mm.`
                             : 'Round view not to scale: the flat spot is drawn deeper so the change shows, the same for every shape.';
function yRange(list, extra = []){
  let lo = 0, hi = 0;
  if (view !== 'abs') extra.forEach(a => a.forEach(v => { if (v != null) lo = Math.min(lo, v); }));
  list.forEach(r => { const off = view === 'abs' ? (r.nums.F.m || 0) : 0;
    (noise ? r.lo : r.med).forEach(v => { if (v != null) lo = Math.min(lo, v + off); });
    (noise ? r.hi : r.med).forEach(v => { if (v != null) hi = Math.max(hi, v + off); }); });
  if (view === 'abs') { const mins = list.map(r => (r.nums.F.m || 0)).filter(Boolean); hi = Math.max(hi, ...mins); return [Math.floor(lo - 2), Math.ceil(hi + 2)]; }
  return [Math.floor(lo - 2), Math.max(2, Math.ceil(hi + 1))];
}
function dipSets(list){
  const out = [];
  list.forEach(o => {
    const off = view === 'abs' ? (o.r.nums.F.m || 0) : 0, pts = arr => G.map((x, j) => ({x, y:arr[j] == null ? null : arr[j] + off}));
    out.push({data:pts(o.r.lo), borderWidth:0, borderColor:'transparent', pointRadius:0, pointHitRadius:0, fill:false, hidden:!noise || o.hide, _band:1});
    out.push({data:pts(o.r.hi), borderWidth:0, borderColor:'transparent', pointRadius:0, pointHitRadius:0, fill:'-1', backgroundColor:alpha(o.col, .2), hidden:!noise || o.hide, _band:1});
    out.push({data:pts(o.r.med), borderColor:o.col, backgroundColor:o.col, borderWidth:o.w || 2, pointRadius:0, hidden:!!o.hide, _name:o.name, _main:1});
    if (o.pred) out.push({data:pts(o.pred), borderColor:o.col, backgroundColor:o.col, borderWidth:1.6, borderDash:[5, 4], pointRadius:0, hidden:!!o.hide, _name:o.name + ' · predicted', _main:1});
  });
  return out;
}
function dipChart(canvas){
  return new Chart(canvas, {type:'line', data:{datasets:[]}, options:{responsive:true, maintainAspectRatio:false, animation:false, parsing:false, normalized:true, spanGaps:false,
    interaction:{mode:'nearest', axis:'x', intersect:false},
    elements:{point:{radius:0, hitRadius:6, hoverRadius:4, hoverBorderWidth:2, hoverBackgroundColor:'#fff'}, line:{tension:0}},
    scales:{x:{type:'linear', min:-75, max:75, grid:{display:false}, border:{color:C.grid}, ticks:{stepSize:25, maxRotation:0, callback:v => v + '°'}},
            y:{grid:{color:C.grid}, border:{display:false}, ticks:{maxTicksLimit:6, callback:v => v + ' mm'}}},
    plugins:{legend:{display:false}, tooltip:{filter:it => !!it.dataset._main, callbacks:{title:() => '',
      label:it => `${it.dataset._name} · ${fx(it.parsed.x, 1)}° · ${fx(it.parsed.y, 1)} mm`}}}}});
}
function setDip(ch, list, yr){
  ch.data.datasets = dipSets(list);
  Object.assign(ch.options.scales.y, {min:yr[0], max:yr[1]});
  ch.options.scales.y.title = {display:true, text:view === 'abs' ? 'mm from the sensor' : 'mm, below the rest of the tire', color:C.ink2};
  ch.update('none');
}
const cell = (v, n, u, st_) => `<b>${fx(v, n)}${v == null ? '' : u}</b>` + (st_ && st_.lo != null ? `<small class="spread">${fx(st_.lo, n)}–${fx(st_.hi, n)}</small>` : '');
const contact = deg => tire && deg != null ? tire.R * deg * Math.PI / 180 : null;

let cards = [], cardsKey = '';
function renderShapes(){
  const grid = $('shapeGrid'), key = st.shapes.length + '';
  $('shapes').hidden = !st.shapes.length;
  if (!st.shapes.length) return;
  if (key !== cardsKey) {
    cards.forEach(c => c.ch.destroy());
    grid.innerHTML = st.shapes.map((s, i) => `<div class="card"><div class="shead"><i class="dot" id="sd${i}"></i><div><h3 id="sh${i}"></h3><p class="cap" id="sc${i}"></p></div></div>
      <div class="pair"><svg class="round" id="sr${i}" viewBox="0 0 200 200" role="img" aria-label="Round view"></svg><div class="chart sm"><canvas id="sx${i}"></canvas></div></div>
      <div class="kv" id="sk${i}"></div><p class="cap" id="sp${i}" style="margin:12px 0 0"></p></div>`).join('');
    cards = st.shapes.map((s, i) => ({ch:dipChart($('sx' + i))}));
    cardsKey = key;
  }
  const yr = yRange(R, st.shapes.map((s, i) => predOf(i)).filter(Boolean).map(p => p.curve));
  const pcell = (v, n, u) => `<b>≈ ${fx(v, n)}${u}</b><small class="pl">predicted</small>`;
  st.shapes.forEach((s, i) => {
    const r = R[i], Nn = r.nums, p = predOf(i);
    $('sd' + i).style.setProperty('--c', COL[i]);
    $('sh' + i).textContent = nameOf(i) + (s.g ? ` · ${gName(s.g)}` : '');
    $('sc' + i).textContent = `${mss(s.a)}–${mss(s.b)} · ${r.kept.length} of ${r.n_in} turns · ${fx(Nn.psi.m, 2)} PSI`;
    roundSVG($('sr' + i), [{med:r.med, col:COL[i], w:2.4}, ...(p ? [{med:p.curve, col:COL[i], w:1.6, dash:true}] : [])], 200);
    setDip(cards[i].ch, [{r, col:COL[i], name:nameOf(i), pred:p && p.curve}], yr);
    $('sk' + i).innerHTML = `<div><span>Depth</span>${Nn.depth.m == null && p ? pcell(p.depth, 1, ' mm') : cell(Nn.depth.m, 1, ' mm', Nn.depth)}</div>`
      + `<div><span>Width at half depth</span>${Nn.r50.m == null && p && p.w50 != null ? pcell(p.w50, 1, '°') : cell(Nn.r50.m, 1, '°', Nn.r50)}</div>`
      + `<div><span>Width 10 mm below</span>${Nn.a10.m == null && p && p.w10 != null ? pcell(p.w10, 1, '°') : cell(Nn.a10.m, 1, '°', Nn.a10)}</div>`
      + (tire ? `<div><span>Contact, half depth</span><b>≈ ${fx(contact(Nn.r50.m), 0)} mm</b></div>` : '');
    $('sp' + i).textContent = p ? `Dashed: ${p.note || 'the dip predicted from the closest complete shape.'}` : '';
  });
  $('shapesH').textContent = st.shapes.length === 1 ? 'One shape.' : `${st.shapes.length} shapes.`;
  $('shapesSub').textContent = `Each shape is the median of its kept turns, on the same scale. Left: around the whole turn. Right: the dip, in degrees of the wheel's turn from its middle. ${scaleNote()}`;
}

// ---- groups and all together ----
const hidden = {g1:new Set(), g2:new Set(), all:new Set()};
const overlayCh = {g1:dipChart($('g1C')), g2:dipChart($('g2C')), all:dipChart($('aC'))};
function overlay(id, idx, Lid, Rid){
  const H = hidden[id];
  $(Lid).innerHTML = idx.map(i => `<button type="button" data-i="${i}" aria-pressed="${!H.has(i)}"><i style="--c:${COL[i]}"></i>${esc(nameOf(i))}</button>`).join('');
  $(Lid).onclick = e => { const b = e.target.closest('button'); if (!b) return; const i = +b.dataset.i; H.has(i) ? H.delete(i) : H.add(i); renderAll(); };
  const vis = idx.filter(i => !H.has(i));
  roundSVG($(Rid), vis.map(i => ({med:R[i].med, col:COL[i], w:2.2})), 240);
  setDip(overlayCh[id], idx.map(i => ({r:R[i], col:COL[i], name:nameOf(i), hide:H.has(i), w:2.2})), yRange(idx.map(i => R[i])));
}
const wkeyOf = idx => idx.every(i => R[i].nums.a10.m != null) ? 'a10' : 'a5';
function groupText(inf){
  const idx = inf.order, k = wkeyOf(idx), N0 = R[idx[0]].nums, N1 = R[idx[idx.length - 1]].nums;
  const span = `the dip goes from ${fx(N0.depth.m)} to ${fx(N1.depth.m)} mm deep and from ${fx(N0[k].m)}° to ${fx(N1[k].m)}° wide ${W[k]}`;
  if (inf.kind === 'load') {
    const x0 = inf.x[idx[0]], x1 = inf.x[idx[idx.length - 1]], p = TS.parseLabel(st.shapes[idx[0]].label)[1];
    return {h:'More load, a deeper and longer dip.', s:`At ${p} PSI, from ${x0} to ${x1} kN ${span}: ${sgn(inf.depth_slope)} mm and ${sgn(k === 'a10' ? inf.w10_slope : null)}° for every kN.`};
  }
  if (inf.kind === 'psi') {
    const x0 = inf.x[idx[0]], x1 = inf.x[idx[idx.length - 1]], l = TS.parseLabel(st.shapes[idx[0]].label)[0];
    return {h:'Less air, a deeper dip.', s:`At ${l} kN, from ${x0} to ${x1} PSI ${span}: ${sgn(inf.depth_slope == null ? null : -inf.depth_slope, 2)} mm and ${sgn(k === 'a10' && inf.w10_slope != null ? -inf.w10_slope : null, 2)}° for every PSI less.`};
  }
  return {h:gName(inf.g) + '.', s:`From ${st.shapes[idx[0]].label} to ${st.shapes[idx[idx.length - 1]].label}, ${span}.`};
}
function renderGroups(){
  [1, 2].forEach(g => {
    const inf = infoOf(g), sec = $('g' + g);
    sec.hidden = !inf; $('nav' + g).hidden = !inf;
    if (!inf) return;
    $('nav' + g).textContent = gName(g);
    $(`g${g}E`).textContent = gName(g);
    const t = groupText(inf);
    $(`g${g}H`).textContent = t.h; $(`g${g}S`).textContent = t.s;
    $(`g${g}F`).textContent = scaleNote();
    overlay('g' + g, inf.order, `g${g}L`, `g${g}R`);
  });
}
const mapCh = new Chart($('mC'), {type:'scatter', data:{datasets:[]}, plugins:[{id:'labels', afterDatasetsDraw(ch){
    const {ctx} = ch; ctx.save(); ctx.font = `500 12px ${css('--font')}`; ctx.fillStyle = C.ink2; ctx.textBaseline = 'middle';
    ch.data.datasets.forEach((ds, di) => { if (!ds._labels || !ch.isDatasetVisible(di)) return;
      ch.getDatasetMeta(di).data.forEach((pt, j) => { if (ds._labels[j]) ctx.fillText(ds._labels[j], pt.x + 10, pt.y); }); });
    ctx.restore(); }}],
  options:{responsive:true, maintainAspectRatio:false, animation:false, parsing:false,
    layout:{padding:{right:90}},
    scales:{x:{type:'linear', grid:{display:false}, border:{color:C.grid}, title:{display:true, color:C.ink2, text:''}, ticks:{callback:v => v + '°'}},
            y:{grid:{color:C.grid}, border:{display:false}, title:{display:true, color:C.ink2, text:'Dip depth, mm'}}},
    plugins:{legend:{display:false}, tooltip:{callbacks:{title:() => '', label:it => it.raw.tip}}}}});
function renderAllSec(){
  const idx = st.shapes.map((s, i) => i);
  $('all').hidden = !idx.length;
  if (!idx.length) return;
  overlay('all', idx, 'aL', 'aR');
  $('allS').textContent = 'Every shape on one scale. Tap a name to hide it. ' + scaleNote();
  // the map
  const pt = i => R[i].nums[mapW].m != null && R[i].nums.depth.m != null
    ? {x:R[i].nums[mapW].m, y:R[i].nums.depth.m, tip:`${nameOf(i)} · ${fx(R[i].nums[mapW].m)}° wide ${W[mapW]} · ${fx(R[i].nums.depth.m)} mm deep`} : null;
  const sets = [];
  const grouped = new Set();
  INF.forEach(inf => {
    inf.order.forEach(i => grouped.add(i));
    const ord = inf.order.filter(i => pt(i));
    sets.push({data:ord.map(pt), showLine:true, borderColor:alpha(COL[ord[Math.floor(ord.length / 2)]] || C.ink3, .55), borderWidth:2,
               pointBackgroundColor:ord.map(i => COL[i]), pointBorderColor:'#fff', pointBorderWidth:1.5, pointRadius:7, pointHoverRadius:9,
               _labels:ord.map(i => String(i + 1) + ' ' + st.shapes[i].label)});
  });
  const rest = idx.filter(i => !grouped.has(i) && pt(i));
  if (rest.length) sets.push({data:rest.map(pt), showLine:false, pointBackgroundColor:rest.map(i => COL[i]), pointBorderColor:'#fff', pointBorderWidth:1.5, pointRadius:7,
                              _labels:rest.map(i => String(i + 1) + ' ' + st.shapes[i].label)});
  mapCh.data.datasets = sets;
  mapCh.options.scales.x.title.text = `Dip width ${W[mapW]}, degrees of the turn`;
  mapCh.update('none');
  const per = inf => { const o = inf.order.filter(i => pt(i)); if (o.length < 2) return null;
    const a = R[o[0]].nums, b = R[o[o.length - 1]].nums, dd = b.depth.m - a.depth.m; return Math.abs(dd) > .2 ? (b[mapW].m - a[mapW].m) / dd : null; };
  const L = INF.find(f => f.kind === 'load'), P = INF.find(f => f.kind === 'psi');
  const kl = L && per(L), kp = P && per(P);
  if (kl != null && kp != null) {
    $('mapH').textContent = kl > 1.15 * kp ? 'Load widens the dip more than air loss does.' : kp > 1.15 * kl ? 'Air loss widens the dip more than load does.' : 'Load and air loss change the dip alike.';
    $('mapF').textContent = `For each extra mm of depth, more load widened the dip ${fx(kl, 2)}° and less air ${fx(kp, 2)}° (width ${W[mapW]}). `
      + 'Two causes that move the shape along different lines can be told apart, and the unit measures the pressure itself.';
  } else { $('mapH').textContent = 'Width against depth.'; $('mapF').textContent = ''; }
}
$('mapSeg').addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return; mapW = b.dataset.w;
  document.querySelectorAll('#mapSeg button').forEach(x => x.setAttribute('aria-pressed', x === b)); renderAll(); });

// ---- numbers ----
function renderNumbers(){
  $('numbers').hidden = !st.shapes.length;
  const sp = s => s && s.lo != null ? `<small class="spread">${fx(s.lo, 1)}–${fx(s.hi, 1)}</small>` : '';
  const c = (s, n = 1, pv = null) => s.m == null && pv != null ? `<td class="big">≈ ${fx(pv, n)}<small class="pl">predicted</small></td>` : `<td class="big">${fx(s.m, n)}${sp(s)}</td>`;
  $('numT').innerHTML = `<thead><tr><th>#</th><th>Shape</th><th>Range</th><th>Turns kept</th><th>PSI</th><th>Free level, mm</th><th>Depth, mm</th>
      <th>Width at<br>half depth, °</th><th>5 mm<br>below, °</th><th>10 mm<br>below, °</th><th>15 mm<br>below, °</th>${tire ? '<th>Contact at<br>half depth, mm</th>' : ''}</tr></thead><tbody>`
    + st.shapes.map((s, i) => { const r = R[i], Nn = r.nums, p = predOf(i) || {};
      return `<tr><td><i class="dot" style="--c:${COL[i]}"></i> ${i + 1}</td><td>${esc(s.label)}${s.g ? `<small class="spread" style="display:block">${esc(gName(s.g))}</small>` : ''}</td>
        <td>${mss(s.a)}–${mss(s.b)}</td><td>${r.kept.length} / ${r.n_in}</td><td>${fx(Nn.psi.m, 2)}</td><td>${fx(Nn.F.m, 2)}</td>
        <td class="big">${Nn.depth.m == null && p.depth != null ? `≈ ${fx(p.depth, 2)}<small class="pl">predicted</small>` : fx(Nn.depth.m, 2) + sp(Nn.depth)}${Nn.depth.m != null && Nn.depth.n < r.kept.length ? `<small style="display:block;color:var(--ink2)">from ${Nn.depth.n} turns</small>` : ''}</td>
        ${c(Nn.r50, 1, p.w50)}${c(Nn.a5, 1, p.w5)}${c(Nn.a10, 1, p.w10)}${c(Nn.a15, 1, p.w15)}${tire ? `<td>≈ ${fx(contact(Nn.r50.m), 0)}</td>` : ''}</tr>`; }).join('') + '</tbody>';
  const extra = st.shapes.map((s, i) => R[i].nums.depth.n < Math.min(5, R[i].kept.length)
    ? `${s.label}: the bottom of the dip was seen in ${R[i].nums.depth.n} of the ${R[i].kept.length} kept turns, so its depth comes from those turns.` : null).filter(Boolean);
  $('notes').innerHTML = [...D.notes, ...extra].map(t => `<li>${esc(t)}</li>`).join('');
}

// ---- the page's head ----
function renderHead(){
  const v = tire && rpmAll ? ` · about ${fx(rpmAll / 60 * 2 * Math.PI * tire.R / 1000 * 3.6, 1)} km/h` : '';
  $('eyebrow').textContent = `Load-Sense log · ${D.date} · ${D.clock} · unit ${D.unit} · ${fx(rpmAll, 0)} rpm${v}`;
  const L = INF.find(f => f.kind === 'load'), P = INF.find(f => f.kind === 'psi');
  const list = (inf, k) => inf.order.map(i => inf.x[i]).join(', ').replace(/, ([^,]*)$/, ' and $1');
  if (!st.shapes.length) { $('h1').textContent = 'Tire shape'; $('lead').textContent = 'Mark the shapes on the timeline: add a shape, then drag across the chart where the tire was steady.'; }
  else {
    $('h1').textContent = st.shapes.length === 1 ? 'One tire shape.' : `${st.shapes.length} shapes of one tire.`;
    const bits = [];
    if (L) bits.push(`at ${TS.parseLabel(st.shapes[L.order[0]].label)[1]} PSI under ${list(L)} kN`);
    if (P) bits.push(`at ${TS.parseLabel(st.shapes[P.order[0]].label)[0]} kN with ${list(P)} PSI`);
    $('lead').textContent = (bits.length ? `The same tire ${bits.join(', and ')}. ` : `${D.title}. `)
      + 'Each shape is the median of its steady turns, as the distance sensor inside the wheel saw them.';
  }
  const stat = (n, u, t, d) => `<div class="card stat"><div class="n">${n}<span class="u">${u}</span></div><div class="t">${t}</div><div class="d">${d}</div></div>`;
  const S = [];
  const ends = inf => [inf.order[0], inf.order[inf.order.length - 1]].map(i => R[i].nums);
  if (L && L.depth_slope != null) { const [a, b] = ends(L);
    S.push(stat(sgn(L.depth_slope), 'mm per kN', 'A deeper dip with load', `At ${TS.parseLabel(st.shapes[L.order[0]].label)[1]} PSI, ${L.x[L.order[0]]} → ${L.x[L.order[L.order.length - 1]]} kN: ${fx(a.depth.m)} → ${fx(b.depth.m)} mm.`));
    if (L.w10_slope != null) S.push(stat(sgn(L.w10_slope), '° per kN', 'A longer dip with load', `Width 10 mm below the rest of the tire: ${fx(a.a10.m)}° → ${fx(b.a10.m)}°.`)); }
  if (P && P.depth_slope != null) { const [a, b] = ends(P);
    S.push(stat(sgn(-P.depth_slope, 2), 'mm per PSI less', 'A deeper dip as air goes', `At ${TS.parseLabel(st.shapes[P.order[0]].label)[0]} kN, ${P.x[P.order[0]]} → ${P.x[P.order[P.order.length - 1]]} PSI: ${fx(a.depth.m)} → ${fx(b.depth.m)} mm.`)); }
  const used = R.reduce((s, r) => s + r.kept.length, 0), inr = R.reduce((s, r) => s + r.n_in, 0);
  if (st.shapes.length) S.push(stat(used, 'turns', 'Steady turns used', `Of ${inr} turns inside the ranges, at about ${fx(rpmAll, 0)} rpm.`));
  $('stats').innerHTML = S.slice(0, 4).join('');
  $('tlH').textContent = tlMode === 'depth' ? 'Dip depth, every turn' : 'Dip width 10 mm below, every turn';
  $('tlCap').textContent = (tlMode === 'depth' ? 'mm below the rest of the tire. A ring: the bottom was not seen (samples missing), so at least this deep. ' : 'Degrees of the turn. ')
    + 'Filled: kept in its shape. ✕: inside a range but not steady.';
  $('foot').textContent = ['Whilx Inc.', (st.project || '').trim(), `Tire shape test ${D.date}`].filter(Boolean).join(' · ');
  $('tireNote').textContent = st.tire && !tire ? 'Not understood: write it like 235/55 R18.' : tire ? `Outer radius ≈ ${Math.round(tire.R)} mm` : '';
}

$('tlSeg').addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return; tlMode = b.dataset.m;
  document.querySelectorAll('#tlSeg button').forEach(x => x.setAttribute('aria-pressed', x === b)); renderAll(); });
$('viewSeg').addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return; view = b.dataset.v;
  document.querySelectorAll('#viewSeg button').forEach(x => x.setAttribute('aria-pressed', x === b)); renderAll(); });
$('noiseBtn').addEventListener('click', () => { noise = !noise; $('noiseBtn').setAttribute('aria-pressed', noise); document.body.classList.toggle('noise', noise); renderAll(); });

function renderAll(){
  if (sel >= st.shapes.length) sel = st.shapes.length - 1;
  compute();
  renderHead(); renderChips(); renderEdit();
  cT.data.datasets = tlSets(); cT.update('none'); cP.update('none');
  renderShapes(); renderGroups(); renderAllSec(); renderNumbers();
  save();
}
syncInputs();
renderAll();
addEventListener('resize', () => renderEdit());
</script>
</body>
</html>
"""


# ============================================================================ the business brief (no names, no raw data)
BRIEF_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>The shape of a working tire</title>
<style>
:root{color-scheme:light;--bg:#fbfbfd;--surface:#fff;--fill:#f0f0f3;--grid:#e8e8ed;--line:#d2d2d7;--ink:#1d1d1f;--ink2:#6e6e73;--ink3:#a1a1a6;
  --accent:#0071e3;--radius:28px;--shadow:0 1px 2px rgba(0,0,0,.04),0 10px 32px rgba(0,0,0,.06);--ease-out:cubic-bezier(.23,1,.32,1);
  --font:-apple-system,BlinkMacSystemFont,"SF Pro Display","SF Pro Text","Segoe UI",system-ui,sans-serif;font-size:118.75%}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font-family:var(--font);line-height:1.5;-webkit-font-smoothing:antialiased}
.wrap{max-width:1040px;margin:0 auto;padding:0 max(22px,env(safe-area-inset-left)) 0 max(22px,env(safe-area-inset-right))}
header.hero{text-align:center;padding:clamp(72px,12vw,150px) 0 clamp(40px,6vw,70px)}
.eyebrow{font-size:.95rem;font-weight:600;color:var(--accent);margin:0;letter-spacing:.01em}
h1{font-size:clamp(2.8rem,8.5vw,5.6rem);line-height:1.02;letter-spacing:-.035em;font-weight:700;margin:.18em 0 .3em}
.lead{font-size:clamp(1.2rem,2.7vw,1.7rem);line-height:1.38;color:var(--ink2);max-width:30em;margin:0 auto;letter-spacing:-.01em}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));gap:18px}
.stat{background:var(--surface);border-radius:var(--radius);box-shadow:var(--shadow);padding:28px 30px}
.stat .n{font-size:clamp(2.6rem,6vw,3.8rem);font-weight:700;letter-spacing:-.04em;line-height:1;font-variant-numeric:tabular-nums}
.stat .u{font-size:1.1rem;color:var(--ink2);font-weight:500;margin-left:8px;letter-spacing:0}
.stat .d{font-size:1.02rem;color:var(--ink2);margin-top:14px;line-height:1.4}
section{padding-top:clamp(84px,12vw,150px)}
h2{font-size:clamp(2.2rem,6vw,3.8rem);line-height:1.05;letter-spacing:-.03em;font-weight:700;margin:.15em 0 .35em;max-width:15em}
.sub{font-size:clamp(1.12rem,2.3vw,1.42rem);color:var(--ink2);max-width:33em;margin:0 0 34px;line-height:1.45}
.card{background:var(--surface);border-radius:var(--radius);box-shadow:var(--shadow);padding:clamp(22px,4vw,44px)}
.how{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.25fr);gap:clamp(18px,4vw,44px);align-items:center}
svg.tire{width:100%;max-width:440px;display:block;margin:0 auto}
svg.trace,svg.map{width:100%;display:block}
.seg{display:flex;flex-wrap:wrap;justify-content:center;background:var(--fill);border-radius:13px;padding:4px;gap:3px;width:max-content;max-width:100%;margin:0 auto 18px}
.seg button{border:0;background:transparent;font:inherit;font-size:.95rem;font-weight:500;color:var(--ink);padding:10px 18px;border-radius:10px;cursor:pointer;
  transition:background-color 200ms ease,box-shadow 200ms ease,transform 120ms var(--ease-out)}
.seg button[aria-pressed="true"]{background:#fff;box-shadow:0 1px 3px rgba(0,0,0,.12),0 1px 1px rgba(0,0,0,.04)}
.seg button:active,.btn:active{transform:scale(.97)}
button:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.btn{border:0;background:var(--fill);font:inherit;font-size:.92rem;font-weight:500;color:var(--ink);padding:9px 16px;border-radius:11px;cursor:pointer;transition:transform 120ms var(--ease-out)}
.read{text-align:center;color:var(--ink2);font-size:1.02rem;margin:14px 0 0;font-variant-numeric:tabular-nums}
.howside{display:flex;flex-direction:column;align-items:center;gap:10px}
ol.points{list-style:none;margin:0;padding:0;counter-reset:n}
ol.points li{counter-increment:n;position:relative;padding:20px 0 20px 58px;border-top:1px solid var(--grid);font-size:clamp(1.05rem,2vw,1.25rem);line-height:1.45;color:var(--ink2)}
ol.points li:first-child{border-top:0;padding-top:6px}
ol.points li b{color:var(--ink);font-weight:600}
ol.points li::before{content:counter(n);position:absolute;left:0;top:16px;width:38px;height:38px;border-radius:50%;background:var(--fill);font-weight:600;font-size:1rem;
  display:flex;align-items:center;justify-content:center;color:var(--ink)}
ol.points li:first-child::before{top:2px}
.cond{font-size:.92rem;color:var(--ink2);margin:22px 0 0;padding-top:18px;border-top:1px solid var(--grid)}
footer{margin:clamp(70px,10vw,120px) 0 0;padding:24px 0 calc(30px + env(safe-area-inset-bottom));border-top:1px solid var(--line);color:var(--ink2);font-size:.82rem;text-align:center}
@media (max-width:700px){:root{font-size:106.25%} .how{grid-template-columns:1fr}}
@media (prefers-reduced-motion:reduce){*{transition:none!important} #replay{display:none}}
@media print{body{background:#fff} .card,.stat{box-shadow:none;border:1px solid var(--line);break-inside:avoid} #replay,.seg{display:none} section{padding-top:40px}}
</style>
</head>
<body>
<main class="wrap">
<header class="hero">
  <p class="eyebrow">Load sensing from inside the tire</p>
  <h1>The shape of a working tire.</h1>
  <p class="lead">A sensor inside the wheel watches the tire from the inside. Every turn, it sees the tire flatten where it meets the road. How deep and how long that flat spot is tells how hard the tire is working.</p>
</header>
<div class="stats">__STATS__</div>

<section id="how">
  <p class="eyebrow">How we see it</p>
  <h2>One turn, one picture.</h2>
  <p class="sub">The sensor rides on the rim and measures how far it is to the inside of the tire. Most of the way round, that distance stays the same. At the bottom, where the tire meets the road, the tire is pushed in and the distance drops. That dip is the tire's shape.</p>
  <div class="card"><div class="how">
    <svg class="tire" id="hw" viewBox="0 0 400 400" role="img" aria-label="A wheel: the sensor on the rim measures the distance to the tire"></svg>
    <div class="howside"><svg class="trace" id="ht" viewBox="0 0 520 250" role="img" aria-label="The distance the sensor measures around one turn: flat, with a dip at the bottom"></svg>
      <button type="button" class="btn" id="replay">Play the turn again</button></div>
  </div><p class="read">The flat spot is drawn deeper than it is, so it shows.</p></div>
</section>

__SECTIONS__

<section id="means">
  <p class="eyebrow">What this means</p>
  <h2>What the shape tells you.</h2>
  <div class="card"><ol class="points">__POINTS__</ol><p class="cond">__COND__</p></div>
</section>
</main>
<footer>__FOOT__</footer>

<script id="data" type="application/json">__DATA__</script>
<script>__SHARED__</script>
<script>
const B = JSON.parse(document.getElementById('data').textContent);
const G = B.grid, $ = id => document.getElementById(id);
const RM = matchMedia('(prefers-reduced-motion: reduce)').matches;
const INK = '#1d1d1f', INK2 = '#6e6e73', INK3 = '#a1a1a6', GRID = '#e8e8ed', ACC = '#0071e3';
const fx = (v, n = 1) => v == null ? '—' : v.toFixed(n);
let deep = 1;
B.shapes.forEach(s => s.r && s.r.forEach(v => { if (-v > deep) deep = -v; }));
const RR = 150, CX = 200, CY = 192, SC = 0.18 * RR / deep, RIM = 0.6 * RR;   // the deepest dip drawn at 18 % of the radius
const pos = (r, g) => { const t = g * Math.PI / 180; return [CX - r * Math.sin(t), CY + r * Math.cos(t)]; };
const rimPath = `M${CX + RIM} ${CY}A${RIM} ${RIM} 0 1 0 ${CX - RIM} ${CY}A${RIM} ${RIM} 0 1 0 ${CX + RIM} ${CY}Z`;

function tireSVG(svg, list, ground, extra){
  const main = list[list.length - 1];
  let out = '';
  if (main && main.r) {
    out += `<path d="${TS.outline(G, main.r, CX, CY, RR, SC)} ${rimPath}" fill="#2c2c2e" fill-opacity=".08" fill-rule="evenodd"/>`;
    if (ground) { const low = Math.max(...G.map((g, j) => pos(RR + main.r[j] * SC, g)[1]));
      out += `<line x1="30" x2="370" y1="${low.toFixed(1)}" y2="${low.toFixed(1)}" stroke="${INK3}" stroke-width="2.5" stroke-linecap="round"/>`; }
  }
  out += `<circle cx="${CX}" cy="${CY}" r="${RIM}" fill="#fff" stroke="${GRID}" stroke-width="2.5"/><circle cx="${CX}" cy="${CY}" r="${RIM * .22}" fill="${GRID}"/>`;
  list.forEach(o => { if (o.r) out += `<path d="${TS.outline(G, o.r, CX, CY, RR, SC)}" fill="none" stroke="${o.col}" stroke-width="${o.w || 3}" stroke-linejoin="round"/>`; });
  svg.innerHTML = out + (extra || '');
}

// ---- how we see it: the sensor rides round once and draws the dip ----
const Hs = B.shapes[B.hero];
const TW = 520, TH = 250, TX = a => 24 + (a + 180) / 360 * (TW - 48), TY = v => 54 + (-v) / deep * (TH - 104);
function drawHow(phi, full){
  if (!Hs || !Hs.r) return;
  const j = G.reduce((b, g, k) => Math.abs(g - phi) < Math.abs(G[b] - phi) ? k : b, 0);
  const [sx, sy] = pos(RIM, phi), [tx, ty] = pos(RR + Hs.r[j] * SC, phi);
  tireSVG($('hw'), [{r:Hs.r, col:INK, w:3}], true,
    `<line x1="${sx.toFixed(1)}" y1="${sy.toFixed(1)}" x2="${tx.toFixed(1)}" y2="${ty.toFixed(1)}" stroke="${ACC}" stroke-width="2.5" stroke-dasharray="4 4"/>`
    + `<circle cx="${sx.toFixed(1)}" cy="${sy.toFixed(1)}" r="8" fill="${ACC}" stroke="#fff" stroke-width="3"/>`);
  const line = upto => G.map((g, k) => [g, Hs.r[k]]).filter(([g]) => g <= upto).map(([g, v], k) => (k ? 'L' : 'M') + TX(g).toFixed(1) + ' ' + TY(v).toFixed(1)).join('');
  let out = `<line x1="24" x2="${TW - 24}" y1="${TY(0)}" y2="${TY(0)}" stroke="${GRID}" stroke-width="1.5"/>`
    + `<path d="${line(180)}" fill="none" stroke="${GRID}" stroke-width="3"/>`
    + `<path d="${line(full ? 180 : phi)}" fill="none" stroke="${INK}" stroke-width="3" stroke-linejoin="round"/>`;
  if (!full) out += `<circle cx="${TX(G[j]).toFixed(1)}" cy="${TY(Hs.r[j]).toFixed(1)}" r="7" fill="${ACC}" stroke="#fff" stroke-width="3"/>`;
  out += `<text x="24" y="${TH - 14}" font-size="15" fill="${INK2}">top of the turn</text><text x="${TX(0)}" y="${TH - 14}" font-size="15" fill="${INK2}" text-anchor="middle">bottom: the flat spot</text>`
       + `<text x="${TW - 24}" y="${TH - 14}" font-size="15" fill="${INK2}" text-anchor="end">top again</text>`
       + `<text x="24" y="28" font-size="15" fill="${INK2}">distance to the tire</text>`;
  $('ht').innerHTML = out;
}
let howAnim = 0;
function playHow(){
  cancelAnimationFrame(howAnim);
  if (RM) { drawHow(0, true); return; }
  const t0 = performance.now(), dur = 3600;                     // a steady wheel: constant speed, no easing
  const step = now => { const p = Math.min(1, (now - t0) / dur); drawHow(-180 + 360 * p, false); if (p < 1) howAnim = requestAnimationFrame(step); else drawHow(180, true); };
  howAnim = requestAnimationFrame(step);
}
drawHow(0, true);
$('replay').addEventListener('click', playHow);
if (!RM && 'IntersectionObserver' in window) {
  const io = new IntersectionObserver(es => { if (es.some(x => x.isIntersecting)) { io.disconnect(); playHow(); } }, {threshold:.45});
  io.observe($('hw'));
}

// ---- the load and air sections: pick a shape, its outline moves to it ----
function setupSwitch(gid){
  const order = (B.groups[gid] || []).filter(k => B.shapes[k].r), svg = $(gid);
  if (!order.length || !svg) return;
  const seg = document.querySelector(`.seg[data-sec="${gid}"]`), read = $(gid + 'r');
  let curR = B.shapes[order[order.length - 1]].r.slice(), anim = 0;
  function show(i){
    seg.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.i === String(i))));
    cancelAnimationFrame(anim);
    if (i === 'all') {
      tireSVG(svg, order.map(k => ({r:B.shapes[k].r, col:B.shapes[k].col, w:2.6})), false);
      read.textContent = order.map(k => `${B.shapes[k].label}: ${fx(B.shapes[k].depth)} mm`).join('  ·  ');
      return;
    }
    const s = B.shapes[i], from = curR.slice(), to = s.r, t0 = performance.now(), dur = RM ? 0 : 380;
    const step = now => {
      const p = dur ? Math.min(1, (now - t0) / dur) : 1, e = 1 - Math.pow(1 - p, 3);
      curR = from.map((v, j) => v + (to[j] - v) * e);
      tireSVG(svg, [{r:curR, col:s.col, w:3.6}], true);
      if (p < 1) anim = requestAnimationFrame(step);
    };
    anim = requestAnimationFrame(step);
    read.textContent = `${s.label}: pushed in ${fx(s.depth)} mm` + (s.w10 ? `, the flat part spans ${Math.round(s.w10)}° of the turn` : '');
  }
  seg.addEventListener('click', e => { const b = e.target.closest('button'); if (b) show(b.dataset.i === 'all' ? 'all' : +b.dataset.i); });
  show(order[order.length - 1]);
}
setupSwitch('tL'); setupSwitch('tP');

// ---- two fingerprints ----
(function(){
  const svg = $('fpMap'); if (!svg || !B.fp.length) return;
  const all = B.fp.flat(), W = 640, H = 360, L = 70, Rm = 180, T = 30, Bm = 50;
  const xs = all.map(p => p.x), ys = all.map(p => p.y);
  const x0 = Math.floor(Math.min(...xs) - 2), x1 = Math.ceil(Math.max(...xs) + 2), y0 = Math.floor(Math.min(...ys) - 1), y1 = Math.ceil(Math.max(...ys) + 1);
  const X = v => L + (v - x0) / (x1 - x0) * (W - L - Rm), Y = v => T + (v - y0) / (y1 - y0) * (H - T - Bm);
  let out = `<line x1="${L}" x2="${W - Rm}" y1="${H - Bm}" y2="${H - Bm}" stroke="${GRID}" stroke-width="1.5"/><line x1="${L}" x2="${L}" y1="${T}" y2="${H - Bm}" stroke="${GRID}" stroke-width="1.5"/>`
    + `<text x="${W - Rm}" y="${H - 16}" font-size="15" fill="${INK2}" text-anchor="end">a longer flat spot →</text>`
    + `<text x="${L - 12}" y="${H - Bm}" font-size="15" fill="${INK2}" text-anchor="end" transform="rotate(-90 ${L - 12} ${H - Bm})">a deeper flat spot →</text>`;
  B.fp.forEach(line => {
    const mid = line[Math.floor(line.length / 2)].col;
    out += `<polyline points="${line.map(p => X(p.x).toFixed(1) + ',' + Y(p.y).toFixed(1)).join(' ')}" fill="none" stroke="${mid}" stroke-opacity=".5" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"/>`;
    line.forEach(p => { out += `<circle cx="${X(p.x).toFixed(1)}" cy="${Y(p.y).toFixed(1)}" r="9" fill="${p.col}" stroke="#fff" stroke-width="3"/>`
      + `<text x="${(X(p.x) + 16).toFixed(1)}" y="${(Y(p.y) + 5).toFixed(1)}" font-size="15" fill="${INK}">${p.label.replace(/[&<>]/g, '')}</text>`; });
  });
  svg.innerHTML = out;
})();
</script>
</body>
</html>
"""

# ============================================================================ the internal note
NOTE_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Internal note · __TITLE__</title>
<script>__CHARTJS__</script>
<style>__CSS__
ol.find{margin:0;padding-left:22px}ol.find li{margin:12px 0;font-size:1rem;line-height:1.5;max-width:72ch}
ul.chk li{margin:8px 0;max-width:72ch}
code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:.88em;background:var(--fill);padding:1px 5px;border-radius:5px}
.nums td,.nums th{text-align:right}.nums td:first-child,.nums th:first-child,.nums td:nth-child(2),.nums th:nth-child(2){text-align:left}
</style>
</head>
<body>
<main class="wrap">
<header class="hero">
  <p class="eyebrow">__HEAD__ · for the Whilx team</p>
  <h1>Internal note.</h1>
  <p class="lead">What the log says about the data behind the tire shapes: where samples go missing, and why the distance reads long after a deflate. Not for customers.</p>
</header>
<div class="card"><h3>Findings</h3><ol class="find">__FIND__</ol></div>

<section>
  <p class="eyebrow">Sample holes</p><h2>Where the samples go missing.</h2>
  <div class="card"><h3>Holes by where they fall in the turn</h3><p class="cap">0° is the middle of the dip. Grey: lost radio frames. Orange: held back on the device.</p>
    <div class="chart"><canvas id="hH" aria-label="Sample holes by their angle in the turn"></canvas></div></div>
  <div class="card"><div class="tw"><table class="nums">__TABLE__</table></div></div>
</section>

<section>
  <p class="eyebrow">Cold air</p><h2>After a deflate, the distance reads long.</h2>
  <div class="card"><h3>Free level, every turn</h3><p class="cap">mm from the sensor to the tire away from the dip</p>
    <div class="chart"><canvas id="hF" aria-label="Free level of every turn"></canvas></div>
    <h3 style="margin-top:16px">Tire pressure</h3><p class="cap">PSI</p>
    <div class="chart xs"><canvas id="hP" aria-label="Tire pressure"></canvas></div></div>
  <div class="card"><div class="tw"><table class="nums">__CTAB__</table></div>
    <p class="foot">Cooling from the pressure: T × (settled − low) / settled, absolute. From the free level: 2 × T × (cold − settled) / settled, since sound speed goes with √T. T = 293 K (the tire air's own temperature is not in the log).</p></div>
</section>

<section>
  <p class="eyebrow">Next</p><h2>What to check.</h2>
  <div class="card"><ul class="chk">__CHECKS__</ul></div>
</section>
</main>
<footer><div class="wrap">__FOOT__</div></footer>
<script id="data" type="application/json">__DATA__</script>
<script>
const N = JSON.parse(document.getElementById('data').textContent);
const $ = id => document.getElementById(id);
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const C = {ink:css('--ink'), ink2:css('--ink2'), ink3:css('--ink3'), grid:css('--grid')};
const mss = s => { s = Math.round(s); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };
Chart.defaults.font.family = css('--font'); Chart.defaults.font.size = 12; Chart.defaults.color = C.ink2; Chart.defaults.borderColor = C.grid;
Object.assign(Chart.defaults.plugins.tooltip, {backgroundColor:'rgba(255,255,255,0.97)', titleColor:C.ink, bodyColor:C.ink, borderColor:'rgba(0,0,0,0.1)', borderWidth:1, displayColors:false});
const bins = []; for (let a = -180; a < 180; a += 10) bins.push(a);
const cnt = fr => bins.map(a => N.holes.filter(h => h[2] != null && h[3] === fr && h[2] >= a && h[2] < a + 10).length);
new Chart($('hH'), {type:'bar', data:{labels:bins.map(a => a + 5), datasets:[
    {label:'Lost radio frames', data:cnt(1), backgroundColor:C.ink3, borderRadius:4},
    {label:'Held back on the device', data:cnt(0), backgroundColor:'#d4541c', borderRadius:4}]},
  options:{responsive:true, maintainAspectRatio:false, animation:false, scales:{x:{stacked:true, grid:{display:false}, ticks:{callback:(v, i) => bins[i] % 60 === 0 ? bins[i] + '°' : ''}},
    y:{stacked:true, grid:{color:C.grid}, border:{display:false}, ticks:{precision:0}}},
    plugins:{legend:{display:true, position:'top', align:'start', labels:{boxWidth:11, boxHeight:11, useBorderRadius:true, borderRadius:6}},
      tooltip:{callbacks:{title:it => `${bins[it[0].dataIndex]}° to ${bins[it[0].dataIndex] + 10}°`}}}}});
const shade = {id:'shade', beforeDatasetsDraw(ch){ const {ctx, chartArea:a, scales:{x}} = ch; ctx.save();
  N.ranges.forEach(([t0, t1, c]) => { const x1 = Math.max(a.left, x.getPixelForValue(t0)), x2 = Math.min(a.right, x.getPixelForValue(t1));
    if (x2 > x1) { ctx.fillStyle = c + '22'; ctx.fillRect(x1, a.top, x2 - x1, a.bottom - a.top); } });
  ctx.setLineDash([3, 3]); ctx.strokeStyle = C.ink3;
  N.cmds.forEach(([t, k]) => { if (k !== 'DEF' && k !== 'INF') return; const px = x.getPixelForValue(t); ctx.beginPath(); ctx.moveTo(px, a.top); ctx.lineTo(px, a.bottom); ctx.stroke(); });
  ctx.restore(); }};
const tx = {type:'linear', min:0, max:N.dur, grid:{display:false}, ticks:{maxTicksLimit:10, callback:v => mss(v)}};
const fit = s => { s.width = 58; };
new Chart($('hF'), {type:'scatter', plugins:[shade], data:{datasets:[{data:N.t.map((t, k) => ({x:t, y:N.F[k]})).filter(p => p.y != null), backgroundColor:C.ink, pointRadius:2.5}]},
  options:{responsive:true, maintainAspectRatio:false, animation:false, parsing:false, scales:{x:tx, y:{grid:{color:C.grid}, border:{display:false}, afterFit:fit}},
    plugins:{legend:{display:false}, tooltip:{callbacks:{label:it => `${mss(it.parsed.x)} · ${it.parsed.y.toFixed(2)} mm`}}}}});
new Chart($('hP'), {type:'line', plugins:[shade], data:{datasets:[{data:N.pressure.map(p => ({x:p[0], y:p[1]})), borderColor:C.ink, borderWidth:1.5, pointRadius:0}]},
  options:{responsive:true, maintainAspectRatio:false, animation:false, parsing:false, scales:{x:tx, y:{grid:{color:C.grid}, border:{display:false}, ticks:{maxTicksLimit:3}, afterFit:fit}},
    plugins:{legend:{display:false}, tooltip:{callbacks:{label:it => `${mss(it.parsed.x)} · ${it.parsed.y.toFixed(2)} PSI`}}}}});
</script>
</body>
</html>
"""


# The page's engine: range_result / group_info / colours above, line for line (a Node check runs both).
SHARED_JS = r"""
const TS = (() => {
  const pct = (v, q) => {
    if (!v.length) return null;
    const s = v.slice().sort((a, b) => a - b), pos = (s.length - 1) * q, lo = Math.floor(pos), hi = Math.min(lo + 1, s.length - 1);
    return s[lo] + (s[hi] - s[lo]) * (pos - lo);
  };
  const stat = vals => { const v = vals.filter(x => x != null); return {m: pct(v, .5), lo: pct(v, .1), hi: pct(v, .9), n: v.length}; };
  function rangeResult(T, a, b, K, GL){
    const n = T.t.length, ins = [];
    for (let k = 0; k < n; k++) if (T.t[k] >= a && T.t[k] <= b && T.prof[k]) ins.push(k);
    const md = pct(ins.map(k => T.depth[k]).filter(x => x != null), .5);
    const wkey = ins.length && 2 * ins.filter(k => T.w.a10[k] != null).length >= ins.length ? 'a10' : 'a5';
    const mw = pct(ins.map(k => T.w[wkey][k]).filter(x => x != null), .5);
    const kept = ins.filter(k => !(md != null && T.depth[k] != null && Math.abs(T.depth[k] - md) > K.depth)
                              && !(mw != null && T.w[wkey][k] != null && Math.abs(T.w[wkey][k] - mw) > K.width));
    const need = Math.max(3, Math.ceil(K.share * kept.length));
    const med = [], lo = [], hi = [];
    for (let j = 0; j < GL; j++) {
      const v = [];
      for (const k of kept) { const x = T.prof[k][j]; if (x != null) v.push(x); }
      const ok = v.length >= need;
      med.push(ok ? pct(v, .5) / 100 : null); lo.push(ok ? pct(v, .1) / 100 : null); hi.push(ok ? pct(v, .9) / 100 : null);
    }
    const nums = {};
    for (const key of ['F', 'depth', 'psi', 'rpm']) nums[key] = stat(kept.map(k => T[key][k]));
    for (const key in T.w) nums[key] = stat(kept.map(k => T.w[key][k]));
    return {a, b, n_in: ins.length, kept, wkey, med, lo, hi, nums};
  }
  function parseLabel(l){
    const kn = /(\d+(?:\.\d+)?)\s*kN/i.exec(l), psi = /(\d+(?:\.\d+)?)\s*PSI/i.exec(l);
    return [kn ? +kn[1] : null, psi ? +psi[1] : null];
  }
  function slopeOf(pts){
    if (pts.length < 2) return null;
    const mx = pts.reduce((s, p) => s + p[0], 0) / pts.length, my = pts.reduce((s, p) => s + p[1], 0) / pts.length;
    let sxx = 0, sxy = 0;
    for (const [x, y] of pts) { sxx += (x - mx) * (x - mx); sxy += (x - mx) * (y - my); }
    return sxx > 0 ? sxy / sxx : null;
  }
  function groupInfo(shapes, res, g){
    const mem = [];
    shapes.forEach((s, i) => { if (s.g === g) mem.push(i); });
    const lab = {};
    mem.forEach(i => { lab[i] = parseLabel(shapes[i].label); });
    const both = mem.filter(i => lab[i][0] != null && lab[i][1] != null);
    let kind = null;
    if (both.length >= 2 && both.length === mem.length) {
      const kn = mem.map(i => lab[i][0]), ps = mem.map(i => lab[i][1]);
      const span = v => Math.max(...v) - Math.min(...v);
      if (span(ps) <= 0.5 && span(kn) >= 0.5) kind = 'load';
      else if (span(kn) <= 0.5 && span(ps) >= 0.5) kind = 'psi';
    }
    const order = kind === 'load' ? mem.slice().sort((a, b) => lab[a][0] - lab[b][0])
                : kind === 'psi' ? mem.slice().sort((a, b) => lab[b][1] - lab[a][1]) : mem.slice();
    const info = {g, mem, order, kind};
    if (kind) {
      const x = {};
      mem.forEach(i => { x[i] = kind === 'load' ? lab[i][0] : lab[i][1]; });
      const slope = key => slopeOf(mem.filter(i => res[i].nums[key].m != null).map(i => [x[i], res[i].nums[key].m]));
      Object.assign(info, {x, depth_slope: slope('depth'), w10_slope: slope('a10'), w50_slope: slope('r50')});
    }
    return info;
  }
  function mix(c1, c2, f){
    const p = [1, 3, 5].map(i => parseInt(c1.slice(i, i + 2), 16)), q = [1, 3, 5].map(i => parseInt(c2.slice(i, i + 2), 16));
    return '#' + p.map((u, k) => Math.round(u + (q[k] - u) * f).toString(16).padStart(2, '0')).join('');
  }
  function colours(shapes, infos, ramps){
    const col = {}, grouped = new Set();
    infos.forEach(inf => inf.order.forEach(i => grouped.add(i)));
    const lanes = infos.map(inf => [inf.g, inf.order]);
    lanes.push([0, shapes.map((s, i) => i).filter(i => !grouped.has(i))]);
    for (const [g, order] of lanes) {
      const ramp = ramps[String(g)], n = order.length;
      order.forEach((i, k) => {
        const pos = n === 1 ? 1 : 2 * k / (n - 1), a = Math.floor(pos), b = Math.min(2, a + 1);
        col[i] = mix(ramp[a], ramp[b], pos - a);
      });
    }
    return shapes.map((s, i) => col[i]);
  }
  const mss = (s, frac) => {
    s = Math.max(0, s);
    if (frac) { const r = (s % 60).toFixed(1); return Math.floor(s / 60) + ':' + r.padStart(4, '0'); }
    s = Math.round(s);
    return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
  };
  function parseTire(s){
    const m = /(\d{3})\s*\/\s*(\d{2})\s*[a-z]*\s*R?\s*(\d{2}(?:\.\d)?)/i.exec(s || '');
    if (!m) return null;
    const w = +m[1], ar = +m[2], rim = +m[3];
    return {w, ar, rim, R: rim * 25.4 / 2 + w * ar / 100, text: `${w}/${ar} R${rim}`};
  }
  // the shape around the turn as an outline: 0 deg at the bottom, before the dip on the right
  function outline(grid, med, cx, cy, R, scale){
    let d = '', pen = false, all = true;
    for (let j = 0; j < grid.length; j++) {
      const v = med[j];
      if (v == null) { pen = false; all = false; continue; }
      const th = grid[j] * Math.PI / 180, r = R + v * scale;
      d += (pen ? 'L' : 'M') + (cx - r * Math.sin(th)).toFixed(1) + ' ' + (cy + r * Math.cos(th)).toFixed(1);
      pen = true;
    }
    return all && d ? d + 'Z' : d;
  }
  return {pct, rangeResult, parseLabel, groupInfo, colours, mss, parseTire, outline};
})();
"""


if __name__ == "__main__":
    main()
