"""mw_psi_min_vs_speed.py - report: the inflate rate (PSI/min) at one tire pressure against the dyno speed, MW dyno
campaign (03.11 + 04.11.2026, unit 6553F4, 70 L tire, two BD-07 compressors), and PSI/min as a function of the pressure.

    py tools/Reports/mw_psi_min_vs_speed.py           writes tools/DataCenter/reports/<RID>/page.html + report.json
        --push                                        also sends it to the online Data Center (cloud_push.push_report)

Reads the Data Center's records (tools/DataCenter/store/<id>/record.json: each inflate's start, length and curve) and
the raw logs in Software/LOGS (pressure_psi). Method:
  * one measure point P = 34 PSI: every MW inflate passes it, at least 0.7 PSI from its start and its end;
  * Y = least-squares slope of the raw pressure over 33.5-34.5 PSI inside the run, x 60 (PSI/min), the way
    memory "dashboard-log-quirks" says to read an inflate rate (the dashboard's PSI/min column lags high);
  * X = the dyno speed in the log's name; a multi-speed log's runs are told apart by the GYRO Y / acc-z steps (the
    wheel spins about Y on these logs; log_viewer reads Z, so the Data Center shows no gyro speed for them);
  * Y(P): on the three full 20 -> 35 PSI inflates, the same fit in 1 PSI windows every 0.5 PSI (from 15 s into the
    run), then a straight line Y = a + b*P per run and pooled.
"""
import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np
import openpyxl

sys.dont_write_bytecode = True
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = Path(__file__).resolve().parent
DC = HERE.parents[1]
sys.path.insert(0, str(DC))
import whilx_paths as wp  # noqa: E402

STORE = DC / "tools" / "DataCenter" / "store"
REPORTS = DC / "tools" / "DataCenter" / "reports"
LOGS = DC.parent / "LOGS"
CHART_JS = wp.SW / "dash" / "vendor" / "chart.umd.js"
RID = "261203_mw_psi_min_vs_speed"
P, HALF, SKIP_S = 34.0, 0.5, 15.0

# (store id, inflate index, km/h, kN, group, what)
#   group: "sweep3" / "sweep5" / "sweep7" = one dynamic log's top-ups (same unit state, speed the only change)
#          "repeat" = a top-up of the same load and speed in another log; "full" = a full 20 -> 35 PSI inflate;
#          "tc" = the 04.11 test-case log (filed under Spare LOGS); "tc_low" = its half-rate runs
RUNS = [
    ("261103_150932_6553f4", 0, 30, 3, "sweep3", "Dynamic 30 60 90 km/h, 3 kN"),
    ("261103_150932_6553f4", 1, 60, 3, "sweep3", "Dynamic 30 60 90 km/h, 3 kN"),
    ("261103_150932_6553f4", 2, 90, 3, "sweep3", "Dynamic 30 60 90 km/h, 3 kN"),
    ("261103_145419_6553f4", 0, 90, 3, "repeat", "90 km/h 3 kN DEF log, the top-up after it"),
    ("261103_183400_6553f4", 0, 30, 5, "sweep5", "Dynamic 30 60 90 km/h, 5 kN"),
    ("261103_183400_6553f4", 1, 60, 5, "sweep5", "Dynamic 30 60 90 km/h, 5 kN"),
    ("261103_183400_6553f4", 2, 90, 5, "sweep5", "Dynamic 30 60 90 km/h, 5 kN"),
    ("261104_103224_6553f4", 0, 5, 7, "sweep7", "Dynamic 5 10 20 km/h, 7 kN"),
    ("261104_103224_6553f4", 1, 10, 7, "sweep7", "Dynamic 5 10 20 km/h, 7 kN"),
    ("261104_103224_6553f4", 2, 20, 7, "sweep7", "Dynamic 5 10 20 km/h, 7 kN"),
    ("261103_140545_6553f4", 0, 10, 3, "full", "10 km/h 3 kN INF, full 20 -> 35 PSI"),
    ("261104_104849_6553f4", 0, 20, 7, "full", "7 kN 20 km/h off-road, full 20 -> 35 PSI"),
    ("261104_101915_6553f4", 0, 30, 5, "full", "5 kN 30 km/h full off-road, full 20 -> 35 PSI"),
    ("261104_161200_6553f4", 0, 30, 5, "tc_low", "TC1 TC2 TC5 dynamic 5 kN (Spare LOGS)"),
    ("261104_161200_6553f4", 1, 30, 5, "tc_low", "TC1 TC2 TC5 dynamic 5 kN (Spare LOGS)"),
    ("261104_161200_6553f4", 2, 60, 5, "tc_low", "TC1 TC2 TC5 dynamic 5 kN (Spare LOGS)"),
    ("261104_161200_6553f4", 5, 60, 5, "tc", "TC1 TC2 TC5 dynamic 5 kN (Spare LOGS)"),
    ("261104_161200_6553f4", 6, 90, 5, "tc", "TC1 TC2 TC5 dynamic 5 kN (Spare LOGS)"),
    ("261104_161200_6553f4", 7, 90, 5, "tc", "TC1 TC2 TC5 dynamic 5 kN (Spare LOGS)"),
]

_raw = {}


def raw(rel):
    """(t s from the log's first row, pressure_psi) of the log's first sheet: the rows that carry a pressure."""
    if rel not in _raw:
        ws = openpyxl.load_workbook(LOGS / rel, read_only=True, data_only=True).worksheets[0]
        it = ws.iter_rows(values_only=True)
        h = list(next(it))
        it_, ip = h.index("time_ms"), h.index("pressure_psi")
        T, Pp, t0 = [], [], None
        for r in it:
            if r[ip] is None or r[it_] is None:
                continue
            t = dt.datetime.strptime(r[it_], "%m/%d/%Y %I:%M:%S.%f %p")
            t0 = t0 or t
            T.append((t - t0).total_seconds())
            Pp.append(float(r[ip]))
        _raw[rel] = (np.array(T), np.array(Pp))
    return _raw[rel]


def slope(T, Pp, m):
    return float(np.polyfit(T[m], Pp[m], 1)[0] * 60.0) if m.sum() > 5 else None


def r2(v, d=2):
    return None if v is None else round(float(v), d)


def analyse():
    runs, fulls = [], []
    for sid, ri, kmh, kn, grp, what in RUNS:
        rec = json.loads((STORE / sid / "record.json").read_text(encoding="utf-8"))
        u = rec["units"][0]
        q = u["inflate"]["runs"][ri]
        T, Pp = raw(rec["conditions"]["rel"])
        t0, t1 = q["t"], q["t"] + q["dur"]
        inrun = (T >= t0) & (T <= t1)
        win = inrun & (Pp >= P - HALF) & (Pp <= P + HALF)
        cv = np.array(q["curve"], float)
        # the pressure from the flow start, ~1 sample/s (medians), for the top-ups' chart
        tr = T[inrun] - t0
        pr = Pp[inrun]
        trace = []
        for a in np.arange(0, tr.max() if len(tr) else 0, 1.0):
            s = (tr >= a) & (tr < a + 1)
            if s.any():
                trace.append([round(a + .5, 1), round(float(np.median(pr[s])), 3)])
        runs.append(dict(id=sid, run=ri + 1, kmh=kmh, kn=kn, grp=grp, what=what, log=rec["title"], date=rec["date"],
                         start=rec["start"], y=r2(slope(T, Pp, win)), y_steady=r2(slope(T, Pp, win & (T >= t0 + SKIP_S))),
                         y_curve=r2(2 * HALF / (np.interp(P + HALF, cv[:, 0], cv[:, 1]) - np.interp(P - HALF, cv[:, 0], cv[:, 1])) * 60),
                         t_at_p=r2(np.interp(P, cv[:, 0], cv[:, 1]), 1), p0=r2(q["p0"]), p1=r2(q["p1"]), T0=q.get("T0"),
                         dur=r2(q["dur"], 1), ended=q.get("ended"), trace=trace if grp.startswith("sweep") else None))
        if grp == "full":
            pts = []
            for c in np.arange(21.0, 34.51, 0.5):
                m = inrun & (T >= t0 + SKIP_S) & (Pp >= c - HALF) & (Pp <= c + HALF)
                if m.sum() >= 20:
                    pts.append([round(float(c), 1), r2(slope(T, Pp, m), 3), r2(float(np.median(T[m] - t0)), 0)])
            a = np.array(pts, float)
            b, a0 = np.polyfit(a[:, 0], a[:, 1], 1)
            fit = a0 + b * a[:, 0]
            fulls.append(dict(kmh=kmh, kn=kn, what=what, pts=pts, a=r2(a0, 3), b=r2(b, 4),
                              r2=r2(1 - np.sum((a[:, 1] - fit) ** 2) / np.sum((a[:, 1] - a[:, 1].mean()) ** 2), 3)))
    A = np.array([p for f in fulls for p in f["pts"]], float)
    b, a0 = np.polyfit(A[:, 0], A[:, 1], 1)
    fit = a0 + b * A[:, 0]
    pooled = dict(a=r2(a0, 2), b=r2(b, 3), r2=r2(1 - np.sum((A[:, 1] - fit) ** 2) / np.sum((A[:, 1] - A[:, 1].mean()) ** 2), 3),
                  rmse=r2(np.sqrt(np.mean((A[:, 1] - fit) ** 2)), 2), lo=float(A[:, 0].min()), hi=float(A[:, 0].max()))
    sweeps = {}
    for g in ("sweep3", "sweep5", "sweep7"):
        rs = [r for r in runs if r["grp"] == g]
        base = rs[0]["y"]
        k = np.polyfit([r["kmh"] for r in rs], [100 * r["y"] / base for r in rs], 1)[0]
        sweeps[g] = dict(kn=rs[0]["kn"], pts=[[r["kmh"], r["y"]] for r in rs], drop=r2(100 * (1 - rs[-1]["y"] / base), 0),
                         per_kmh=r2(-k, 2), span=[rs[0]["kmh"], rs[-1]["kmh"]], log=rs[0]["log"])
    return runs, fulls, pooled, sweeps


def conclusions(runs, fulls, pooled, sweeps):
    s3, s5, s7 = sweeps["sweep3"], sweeps["sweep5"], sweeps["sweep7"]
    rate = [s["per_kmh"] for s in sweeps.values()]
    line34 = pooled["a"] + pooled["b"] * P
    tops = [r["y"] for r in runs if r["grp"].startswith("sweep") or r["grp"] == "repeat"]
    rep = next(r for r in runs if r["grp"] == "repeat")
    s3_90 = next(r for r in runs if r["grp"] == "sweep3" and r["kmh"] == 90)
    low = [r["y"] for r in runs if r["grp"] == "tc_low"]
    tc = [r["y"] for r in runs if r["grp"] == "tc"]
    steady_d = max(abs(r["y"] - r["y_steady"]) for r in runs if r["y_steady"] is not None)
    T0s = {g: [r["T0"] for r in runs if r["grp"] == g] for g in ("sweep3", "sweep5")}
    return [
        ("The inflate rate falls as the wheel turns faster",
         f"In every speed sweep the PSI/min at 34 PSI goes down with speed: 3 kN {s3['pts'][0][1]:.2f} → {s3['pts'][-1][1]:.2f} "
         f"from 30 to 90 km/h (−{s3['drop']:.0f} %), 5 kN {s5['pts'][0][1]:.2f} → {s5['pts'][-1][1]:.2f} (−{s5['drop']:.0f} %), "
         f"7 kN {s7['pts'][0][1]:.2f} → {s7['pts'][-1][1]:.2f} from 5 to 20 km/h (−{s7['drop']:.0f} %)."),
        ("About the same slope everywhere",
         f"Each sweep loses {min(rate):.2f}–{max(rate):.2f} % of its first value per km/h. The 7 kN sweep only looks flat because "
         f"it covers 15 km/h. Working number: −0.4 % per km/h; from 30 to 90 km/h a quarter of the rate is gone."),
        ("Not heat, not the battery running down",
         f"The unit temperature did not rise along a sweep (3 kN: {', '.join(f'{t:.1f}' for t in T0s['sweep3'])} °C; 5 kN: "
         f"{', '.join(f'{t:.1f}' for t in T0s['sweep5'])} °C). The 90 km/h, 3 kN top-up repeated 15 min before that sweep "
         f"read {rep['y']:.2f} (sweep: {s3_90['y']:.2f}), so the later point is not low because it came last. Leading "
         f"hypothesis, not proven: the spinning wheel loads the compressor (centrifugal force on the piston and the reed "
         f"valves grows with speed)."),
        ("PSI/min against the tire pressure is a straight line",
         f"On the three full 20 → 35 PSI inflates the rate falls {abs(pooled['b']):.3f} PSI/min for every PSI gained: "
         f"Y = {pooled['a']:.2f} − {abs(pooled['b']):.3f}·P (R² {pooled['r2']:.2f}, ±{pooled['rmse']:.2f} PSI/min, "
         f"{pooled['lo']:.0f}–{pooled['hi']:.0f} PSI). Each run alone fits with R² {min(f['r2'] for f in fulls):.2f}–"
         f"{max(f['r2'] for f in fulls):.2f}."),
        ("A short top-up beats the line",
         f"The line gives {line34:.2f} PSI/min at 34 PSI, after 4–5 min of non-stop running. Top-ups that start near 33 PSI read "
         f"{min(tops):.2f}–{max(tops):.2f} there: the compressor is 15–40 s into its run, not hot yet. In a full inflate, the "
         f"pressure and the running time climb together, so the line holds both effects (back pressure and heat). Use it for "
         f"full inflates; use the sweep table for top-ups."),
        ("Load: don't read it from these logs",
         f"5 kN reads 0.6–0.9 PSI/min above 3 kN at the same speed. The tire's volume changes a few percent with load, not "
         f"30 %. The two sweeps ran 3.5 h apart and the battery state is not logged, so this gap is open."),
        ("Left out, and why",
         f"The 04.11 test-case log's first three runs read {min(low):.2f}–{max(low):.2f} PSI/min, about 58 % of its later runs "
         f"({', '.join(f'{y:.2f}' for y in tc)}): it looks like one of the two compressors ran (probably the test case itself; "
         f"not checked). The 3 kN '30kmh INF' and '90kmh INF' logs hold no inflate (the pressure stays at 34.0–34.8 PSI). "
         f"Dropping each run's first {SKIP_S:.0f} s (the start spike) moves Y by {steady_d:.2f} at most."),
    ]


HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="whilx-report" content="__RID__">
<title>__TITLE__ · Report</title>
<script>__CHARTJS__</script>
<style>
:root{
  color-scheme:light;
  --bg:#f5f5f7; --surface:#ffffff; --fill:#f0f0f3; --grid:#e8e8ed; --line:#d2d2d7;
  --ink:#1d1d1f; --ink2:#6e6e73; --ink3:#a1a1a6; --accent:#0071e3; --inf:#2a78d6;
  --radius:24px; --shadow:0 1px 2px rgba(0,0,0,.04),0 8px 28px rgba(0,0,0,.06);
  --font:-apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI",system-ui,sans-serif;
  --mono:ui-monospace,"SF Mono",Consolas,monospace; font-size:112.5%;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font-family:var(--font);line-height:1.5;-webkit-font-smoothing:antialiased}
.wrap{max-width:1100px;margin:0 auto;padding:0 20px}
nav.top{position:sticky;top:0;z-index:10;background:rgba(245,245,247,.78);-webkit-backdrop-filter:saturate(180%) blur(20px);backdrop-filter:saturate(180%) blur(20px);border-bottom:1px solid rgba(0,0,0,.07)}
nav.top .wrap{display:flex;align-items:center;gap:22px;height:52px;overflow-x:auto;scrollbar-width:none}
nav.top b{font-size:1rem;font-weight:600;white-space:nowrap;margin-right:auto}
nav.top a{color:var(--ink2);text-decoration:none;font-size:.8rem;white-space:nowrap}
nav.top a:hover{color:var(--ink)}
header.hero{text-align:center;padding:clamp(48px,9vw,96px) 0 clamp(24px,4vw,44px)}
.eyebrow{font-size:.9rem;font-weight:600;color:var(--inf);margin:0}
h1{font-size:clamp(2rem,5vw,3.1rem);line-height:1.08;letter-spacing:-.025em;margin:.25em auto .3em;max-width:22ch}
.lede{font-size:1.15rem;color:var(--ink2);max-width:60ch;margin:0 auto}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:16px;margin:28px 0 8px}
.stat{background:var(--surface);border-radius:var(--radius);box-shadow:var(--shadow);padding:22px 24px}
.stat .k{font-size:.78rem;font-weight:600;color:var(--ink2);text-transform:uppercase;letter-spacing:.05em}
.stat .big{font-size:2rem;font-weight:700;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
.stat .s{color:var(--ink2);font-size:.85rem}
section{margin:56px 0 0}
section>h2{font-size:1.7rem;letter-spacing:-.02em;margin:0 0 6px}
section>p.sub{color:var(--ink2);margin:0 0 18px;max-width:72ch}
.card{background:var(--surface);border-radius:var(--radius);box-shadow:var(--shadow);padding:24px}
.cv{position:relative;height:380px}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,460px),1fr));gap:16px}
.eq{font-family:var(--mono);font-size:clamp(1.1rem,2.6vw,1.6rem);text-align:center;padding:18px 10px 6px;letter-spacing:-.01em}
.eq small{display:block;font-family:var(--font);font-size:.85rem;color:var(--ink2);margin-top:6px}
table{border-collapse:collapse;width:100%;font-size:.86rem;font-variant-numeric:tabular-nums}
th{color:var(--ink2);font-weight:600;font-size:.76rem;text-align:right;padding:8px 10px;border-bottom:1px solid var(--line);white-space:nowrap}
td{padding:8px 10px;border-bottom:1px solid var(--grid);text-align:right;vertical-align:top}
th.l,td.l{text-align:left}
td a{color:var(--accent);text-decoration:none;font-weight:600}
.tw{overflow-x:auto}
.tag{display:inline-block;font-size:.72rem;font-weight:600;padding:2px 8px;border-radius:999px;background:var(--fill);color:var(--ink2);white-space:nowrap}
.dim td{color:var(--ink3)}
ol.cc{list-style:none;padding:0;margin:0;display:grid;gap:14px;counter-reset:c}
ol.cc li{background:var(--surface);border-radius:20px;box-shadow:var(--shadow);padding:18px 22px 18px 64px;position:relative;counter-increment:c}
ol.cc li::before{content:counter(c);position:absolute;left:22px;top:18px;width:28px;height:28px;border-radius:50%;background:var(--inf);color:#fff;font-weight:700;font-size:.85rem;display:grid;place-items:center}
ol.cc b{display:block;margin-bottom:2px}
ol.cc span{color:var(--ink2)}
.method{color:var(--ink2);font-size:.92rem}
.method li{margin:4px 0}
footer{margin:64px 0 0;padding:20px 0 30px;border-top:1px solid var(--line);color:var(--ink2);font-size:.8rem;text-align:center}
</style>
</head>
<body>
<nav class="top"><div class="wrap"><b>__TITLE__</b><a href="#speed">Speed</a><a href="#pressure">Pressure</a><a href="#topups">Top-ups</a><a href="#runs">Runs</a><a href="#conclusions">Conclusions</a><a href="#method">Method</a></div></nav>
<main class="wrap">
<header class="hero">
  <p class="eyebrow">Report · MW dyno campaign · 03–04.11.2026</p>
  <h1>Inflate rate against wheel speed and tire pressure</h1>
  <p class="lede">PSI/min measured at one tire pressure, P = 34 PSI, on every inflate of the MW dyno logs (unit 6553F4,
    70 L tire, two BD-07 compressors), and how PSI/min follows the pressure on a full inflate.</p>
  <div class="stats" id="stats"></div>
</header>

<section id="speed">
  <h2>PSI/min at 34 PSI, by speed</h2>
  <p class="sub">Each line is one dynamic log: the dyno speed stepped, the unit topped the tire up from ~33 to 35.2 PSI at every
    step, nothing else changed. Hollow points: full 20 → 35 PSI inflates (they reach 34 PSI after 4–5 min of running)
    and the 04.11 test-case log.</p>
  <div class="grid2">
    <div class="card"><div class="cv"><canvas id="cSpeed" aria-label="PSI/min at 34 PSI against speed"></canvas></div></div>
    <div class="card"><div class="cv"><canvas id="cNorm" aria-label="Each sweep as a percent of its first speed"></canvas></div></div>
  </div>
  <div class="card tw" style="margin-top:16px"><table id="tSpeed"></table></div>
</section>

<section id="pressure">
  <h2>PSI/min as a function of tire pressure</h2>
  <p class="sub">On a full inflate from 20 to 35 PSI, the rate read in 1 PSI windows every 0.5 PSI. It falls on a straight line.</p>
  <div class="card"><div class="eq" id="eq"></div><div class="cv" style="height:420px"><canvas id="cPress" aria-label="PSI/min against tire pressure"></canvas></div></div>
  <div class="card tw" style="margin-top:16px"><table id="tFit"></table></div>
</section>

<section id="topups">
  <h2>The top-ups, pressure against time</h2>
  <p class="sub">The sweeps' inflates from their flow start. The dashed line is P = 34 PSI; the steeper the curve where it crosses it,
    the higher the PSI/min.</p>
  <div class="grid2">
    <div class="card"><div class="cv"><canvas id="cTop3" aria-label="3 kN top-ups"></canvas></div></div>
    <div class="card"><div class="cv"><canvas id="cTop5" aria-label="5 kN top-ups"></canvas></div></div>
  </div>
</section>

<section id="runs">
  <h2>Every run</h2>
  <p class="sub">Y three ways: the centred fit on the raw pressure (the one used), the same without the run's first 15 s, and
    from the Data Center's stored run curve. Greyed rows are left out of the conclusions.</p>
  <div class="card tw"><table id="tRuns"></table></div>
</section>

<section id="conclusions">
  <h2>Conclusions</h2>
  <ol class="cc" id="cc"></ol>
</section>

<section id="method">
  <h2>Method</h2>
  <ul class="method">
    <li><b>P = 34 PSI.</b> Every MW inflate passes it, at least 0.7 PSI from where it starts and where it ends.</li>
    <li><b>Y</b> = the least-squares slope of the raw <code>pressure_psi</code> between 33.5 and 34.5 PSI inside the run, × 60.
      Not the dashboard's PSI/min column: it is a trailing 10 s slope and reads high during an inflate.</li>
    <li><b>X</b> = the dyno speed in the log's name. In a dynamic log the inflates are matched to the speed steps by the gyro:
      the wheel spins about GYRO Y on these logs (the steps also show in acc z and gyro x/z). The log viewer reads GYRO Z, so
      the Data Center shows no gyro speed for these logs.</li>
    <li><b>Y(P)</b>: the same fit in 1 PSI windows every 0.5 PSI on the three full inflates (from 15 s into the run), then a
      straight line per run and one through all their points.</li>
    <li>Tire 70 L; unit temperature = the logged <code>temp_c</code> (the unit's own). Generated by
      <code>tools/Reports/mw_psi_min_vs_speed.py</code>.</li>
  </ul>
</section>
<footer>Whilx Inc. · Data Center · MW dyno campaign · __DATE__</footer>
</main>
<script>
const D = __DATA__;
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fx = (v, d = 2) => v == null ? '—' : (+v).toFixed(d).replace('-', '−');
const C = {sweep3:'#2a78d6', sweep5:'#eb6834', sweep7:'#1baf7a', full:'#6250d6', tc:'#a1a1a6', repeat:'#2a78d6'};
const KN = {sweep3:'3 kN', sweep5:'5 kN', sweep7:'7 kN'};
const local = /^(127\.|localhost)/.test(location.hostname);
const logLink = id => location.protocol === 'file:' ? null : local ? `/log/${id}` : `/log.html?id=${encodeURIComponent(id)}`;
Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
Chart.defaults.color = '#6e6e73';
Chart.defaults.borderColor = '#e8e8ed';
const ax = (title, extra = {}) => ({title:{display:true, text:title, color:'#6e6e73'}, grid:{color:'#e8e8ed'}, ...extra});
const tip = {callbacks:{label: c => `${c.dataset.label}: ${fx(c.parsed.y)} at ${c.parsed.x}`}};

// ---- the stat cards
const s3 = D.sweeps.sweep3, s5 = D.sweeps.sweep5, s7 = D.sweeps.sweep7;
$('stats').innerHTML = [
  ['Measure point', `${D.P} PSI`, 'every MW inflate passes it'],
  ['3 kN, 30 → 90 km/h', `−${s3.drop} %`, `${fx(s3.pts[0][1])} → ${fx(s3.pts[2][1])} PSI/min`],
  ['5 kN, 30 → 90 km/h', `−${s5.drop} %`, `${fx(s5.pts[0][1])} → ${fx(s5.pts[2][1])} PSI/min`],
  ['PSI/min per PSI', fx(D.pooled.b, 3), `Y = ${fx(D.pooled.a)} − ${fx(-D.pooled.b, 3)}·P, R² ${fx(D.pooled.r2)}`],
].map(([k, b, s]) => `<div class="stat"><div class="k">${k}</div><div class="big">${b}</div><div class="s">${s}</div></div>`).join('');

// ---- speed
const byGrp = g => D.runs.filter(r => r.grp === g);
const sets = ['sweep3', 'sweep5', 'sweep7'].map(g => ({label: KN[g] + ' sweep', data: byGrp(g).map(r => ({x:r.kmh, y:r.y})),
  borderColor:C[g], backgroundColor:C[g], pointRadius:6, pointHoverRadius:8, borderWidth:2.5, showLine:true, tension:0}));
sets.push({label:'3 kN repeat (14:54)', data: byGrp('repeat').map(r => ({x:r.kmh, y:r.y})), borderColor:C.sweep3, backgroundColor:'#fff', pointStyle:'rectRot', pointRadius:7, borderWidth:2, showLine:false});
sets.push({label:'Full 20 → 35 PSI inflate', data: byGrp('full').map(r => ({x:r.kmh, y:r.y})), borderColor:C.full, backgroundColor:'#fff', pointStyle:'triangle', pointRadius:7, borderWidth:2, showLine:false});
sets.push({label:'04.11 test-case log, 5 kN', data: byGrp('tc').map(r => ({x:r.kmh, y:r.y})), borderColor:C.tc, backgroundColor:'#fff', pointRadius:5, borderWidth:2, showLine:false});
sets.push({label:'… its half-rate runs', data: byGrp('tc_low').map(r => ({x:r.kmh, y:r.y})), borderColor:C.tc, backgroundColor:C.tc, pointStyle:'crossRot', pointRadius:7, borderWidth:2, showLine:false});
new Chart($('cSpeed'), {type:'scatter', data:{datasets:sets}, options:{maintainAspectRatio:false,
  plugins:{title:{display:true, text:`PSI/min at ${D.P} PSI against dyno speed`, color:'#1d1d1f', font:{size:14, weight:'600'}}, legend:{position:'bottom', labels:{usePointStyle:true, boxWidth:8}}, tooltip:tip},
  scales:{x:ax('Speed, km/h', {min:0, max:100}), y:ax('PSI/min at 34 PSI', {min:1, max:4})}}});
const norm = ['sweep3', 'sweep5', 'sweep7'].map(g => { const p = D.sweeps[g].pts; return {label:`${KN[g]} (−${fx(D.sweeps[g].per_kmh)} %/km/h)`,
  data:p.map(([x, y]) => ({x, y:100 * y / p[0][1]})), borderColor:C[g], backgroundColor:C[g], pointRadius:5, borderWidth:2.5, showLine:true}; });
norm.push({label:'−0.4 % per km/h from 5 km/h', data:[{x:5, y:100}, {x:90, y:100 - 0.4 * 85}], borderColor:'#a1a1a6', borderDash:[6, 4], pointRadius:0, borderWidth:1.5, showLine:true});
new Chart($('cNorm'), {type:'scatter', data:{datasets:norm}, options:{maintainAspectRatio:false,
  plugins:{title:{display:true, text:'Each sweep as % of its first speed', color:'#1d1d1f', font:{size:14, weight:'600'}}, legend:{position:'bottom', labels:{usePointStyle:true, boxWidth:8}},
    tooltip:{callbacks:{label:c => `${c.dataset.label}: ${fx(c.parsed.y, 0)} % at ${c.parsed.x} km/h`}}},
  scales:{x:ax('Speed, km/h', {min:0, max:100}), y:ax('% of the sweep\'s first value', {min:60, max:105})}}});
const speeds = [...new Set(D.runs.map(r => r.kmh))].sort((a, b) => a - b);
const cell = (g, v) => { const r = D.runs.filter(x => x.grp === g && x.kmh === v); return r.length ? r.map(x => fx(x.y)).join(' · ') : ''; };
$('tSpeed').innerHTML = `<thead><tr><th class="l">Speed, km/h</th><th>3 kN sweep</th><th>5 kN sweep</th><th>7 kN sweep</th><th>3 kN repeat</th><th>Full 20 → 35 PSI</th><th>Test-case log 5 kN</th></tr></thead><tbody>`
  + speeds.map(v => `<tr><td class="l"><b>${v}</b></td><td>${cell('sweep3', v)}</td><td>${cell('sweep5', v)}</td><td>${cell('sweep7', v)}</td><td>${cell('repeat', v)}</td>`
    + `<td>${D.runs.filter(x => x.grp === 'full' && x.kmh === v).map(x => `${fx(x.y)} <span class="tag">${x.kn} kN</span>`).join('')}</td>`
    + `<td>${[...D.runs.filter(x => x.grp === 'tc' && x.kmh === v).map(x => fx(x.y)), ...D.runs.filter(x => x.grp === 'tc_low' && x.kmh === v).map(x => `<span style="color:#a1a1a6">${fx(x.y)}</span>`)].join(' · ')}</td></tr>`).join('')
  + '</tbody>';

// ---- pressure
const pc = ['#2a78d6', '#1baf7a', '#eb6834'];
$('eq').innerHTML = `Y = ${fx(D.pooled.a)} − ${fx(-D.pooled.b, 3)} · P<small>Y in PSI/min, P = tire pressure in PSI (gauge), ${fx(D.pooled.lo, 0)}–${fx(D.pooled.hi, 0)} PSI · R² ${fx(D.pooled.r2)} · ±${fx(D.pooled.rmse)} PSI/min · full inflates of the 70 L tire</small>`;
const ps = D.fulls.map((f, i) => ({label:`${f.kmh} km/h, ${f.kn} kN`, data:f.pts.map(p => ({x:p[0], y:p[1]})), borderColor:pc[i], backgroundColor:pc[i], pointRadius:3.5, showLine:false}));
D.fulls.forEach((f, i) => ps.push({label:`fit ${f.kmh} km/h: ${fx(f.a)} − ${fx(-f.b, 3)}·P`, data:[{x:20, y:f.a + f.b * 20}, {x:35.5, y:f.a + f.b * 35.5}], borderColor:pc[i], borderWidth:1, pointRadius:0, showLine:true}));
ps.push({label:'All three: Y = ' + fx(D.pooled.a) + ' − ' + fx(-D.pooled.b, 3) + '·P', data:[{x:20, y:D.pooled.a + D.pooled.b * 20}, {x:35.5, y:D.pooled.a + D.pooled.b * 35.5}], borderColor:'#1d1d1f', borderDash:[7, 5], borderWidth:2, pointRadius:0, showLine:true});
ps.push({label:'Top-ups at 34 PSI (sweeps)', data:D.runs.filter(r => r.grp.startsWith('sweep')).map(r => ({x:34, y:r.y})), borderColor:'#6250d6', backgroundColor:'#fff', pointStyle:'rectRot', pointRadius:6, borderWidth:2, showLine:false});
new Chart($('cPress'), {type:'scatter', data:{datasets:ps}, options:{maintainAspectRatio:false,
  plugins:{legend:{position:'bottom', labels:{usePointStyle:true, boxWidth:8}}, tooltip:{callbacks:{label:c => `${c.dataset.label}: ${fx(c.parsed.y)} PSI/min at ${fx(c.parsed.x, 1)} PSI`}}},
  scales:{x:ax('Tire pressure P, PSI', {min:20, max:36}), y:ax('Y, PSI/min', {min:1, max:5})}}});
$('tFit').innerHTML = '<thead><tr><th class="l">Full inflate</th><th>a</th><th>b, PSI/min per PSI</th><th>R²</th><th>Y at 25 PSI</th><th>Y at 30 PSI</th><th>Y at 34 PSI</th><th class="l">Log</th></tr></thead><tbody>'
  + D.fulls.map(f => `<tr><td class="l"><b>${f.kmh} km/h, ${f.kn} kN</b></td><td>${fx(f.a)}</td><td>${fx(f.b, 4)}</td><td>${fx(f.r2, 3)}</td><td>${fx(f.a + f.b * 25)}</td><td>${fx(f.a + f.b * 30)}</td><td>${fx(f.a + f.b * 34)}</td><td class="l">${esc(f.what)}</td></tr>`).join('')
  + `<tr><td class="l"><b>All three</b></td><td>${fx(D.pooled.a)}</td><td>${fx(D.pooled.b, 3)}</td><td>${fx(D.pooled.r2, 3)}</td><td>${fx(D.pooled.a + D.pooled.b * 25)}</td><td>${fx(D.pooled.a + D.pooled.b * 30)}</td><td>${fx(D.pooled.a + D.pooled.b * 34)}</td><td class="l">pooled</td></tr></tbody>`;

// ---- top-ups
const tsh = ['#2a78d6', '#eda100', '#e34948'];
function topChart(el, g){
  const rs = byGrp(g);
  const ds = rs.map((r, i) => ({label:`${r.kmh} km/h · ${fx(r.y)} PSI/min`, data:r.trace.map(([x, y]) => ({x, y})), borderColor:tsh[i], backgroundColor:tsh[i], pointRadius:0, borderWidth:2, showLine:true}));
  ds.push({label:'34 PSI', data:[{x:0, y:34}, {x:80, y:34}], borderColor:'#a1a1a6', borderDash:[6, 4], borderWidth:1, pointRadius:0, showLine:true});
  new Chart(el, {type:'scatter', data:{datasets:ds}, options:{maintainAspectRatio:false,
    plugins:{title:{display:true, text:`${KN[g]} sweep · ${rs[0].log}`, color:'#1d1d1f', font:{size:14, weight:'600'}}, legend:{position:'bottom', labels:{usePointStyle:true, boxWidth:8}},
      tooltip:{callbacks:{label:c => `${c.dataset.label}: ${fx(c.parsed.y)} PSI at ${fx(c.parsed.x, 0)} s`}}},
    scales:{x:ax('s from the flow start', {min:0, max:80}), y:ax('PSI', {min:32, max:35.6})}}});
}
topChart($('cTop3'), 'sweep3'); topChart($('cTop5'), 'sweep5');

// ---- runs
const GN = {sweep3:'3 kN sweep', sweep5:'5 kN sweep', sweep7:'7 kN sweep', repeat:'repeat', full:'full inflate', tc:'test case', tc_low:'test case, half rate'};
$('tRuns').innerHTML = '<thead><tr><th class="l">Log</th><th>Run</th><th>km/h</th><th>kN</th><th class="l">Group</th><th>Y at 34</th><th>Y, from 15 s</th><th>Y, curve</th><th>PSI start → end</th><th>34 PSI after</th><th>Unit °C</th><th class="l">Ended</th></tr></thead><tbody>'
  + D.runs.map(r => { const h = logLink(r.id); return `<tr class="${r.grp === 'tc_low' ? 'dim' : ''}"><td class="l">${h ? `<a href="${h}">${esc(r.log)}</a>` : esc(r.log)}<div style="color:#6e6e73;font-size:.78rem">${esc(r.date)} ${esc(r.start)}</div></td>
    <td>${r.run}</td><td>${r.kmh}</td><td>${r.kn}</td><td class="l"><span class="tag">${GN[r.grp]}</span></td><td><b>${fx(r.y)}</b></td><td>${fx(r.y_steady)}</td><td>${fx(r.y_curve)}</td>
    <td>${fx(r.p0)} → ${fx(r.p1)}</td><td>${fx(r.t_at_p, 0)} s</td><td>${fx(r.T0, 1)}</td><td class="l">${esc(r.ended)}</td></tr>`; }).join('') + '</tbody>';

$('cc').innerHTML = D.conclusions.map(([b, t]) => `<li><b>${esc(b)}</b><span>${esc(t)}</span></li>`).join('');
</script>
</body>
</html>
"""


def build():
    runs, fulls, pooled, sweeps = analyse()
    cc = conclusions(runs, fulls, pooled, sweeps)
    title = "MW dyno: PSI/min vs speed and tire pressure"
    data = dict(P=P, runs=runs, fulls=fulls, pooled=pooled, sweeps=sweeps, conclusions=cc)
    page = (HTML.replace("__CHARTJS__", CHART_JS.read_text(encoding="utf-8"))
            .replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
            .replace("__TITLE__", title).replace("__RID__", RID).replace("__DATE__", f"{dt.date.today():%d.%m.%Y}"))
    meta = dict(id=RID, title=title, made=dt.datetime.now().isoformat(timespec="seconds"),
                campaign="03.11 MW dyno, 04.11 MW dyno", system="Stellantis BD-07x2",
                summary=(f"PSI/min at 34 PSI falls ~0.4 % per km/h: 3 kN {sweeps['sweep3']['pts'][0][1]:.2f} → "
                         f"{sweeps['sweep3']['pts'][-1][1]:.2f}, 5 kN {sweeps['sweep5']['pts'][0][1]:.2f} → "
                         f"{sweeps['sweep5']['pts'][-1][1]:.2f} (30 → 90 km/h). Full inflates: Y = {pooled['a']:.2f} − "
                         f"{abs(pooled['b']):.3f}·P."),
                logs=sorted({r["id"] for r in runs}))
    d = REPORTS / RID
    d.mkdir(parents=True, exist_ok=True)
    (d / "page.html").write_text(page, encoding="utf-8")
    (d / "report.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return d, meta


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--push", action="store_true", help="also send it to the online Data Center")
    a = ap.parse_args()
    d, meta = build()
    print(f"{d / 'page.html'}\n{meta['summary']}")
    if a.push:
        sys.path.insert(0, str(DC / "tools" / "DataCenter"))
        import cloud_push
        print("online Data Center:", "sent" if cloud_push.push_report(RID) else "NOT sent (off, or refused: see above)")
