"""perf_tool.py - how fast each Whilx system inflates and deflates, learned from the logs, and what an
experiment program will take: the time of every step and the battery left after it.

    py perf_tool.py                 the page (http://127.0.0.1:5078, never the dashboard's 5000)
        --no-open                   start the page without opening the browser
    py perf_tool.py --scan          scan Software/LOGS and print each system's rates (no page)
        --rescan                    read every log again (else only new or changed logs are read)

One map per system of dash/perf_systems.json (Polaris Stellantis, Stellantis BD-07x3, Scania; old names read through its
"merged"), in PSI*L/min: the rate times the unit's tire volume, so one map serves any tire (PSI/min = PSI*L/min
/ the tire's L). A unit's system and tire volume are in each log's Notes sheet: the dashboards ask for them when a unit
is first put on a tire, and the Data Center (Performance) sets them on older logs. A unit with neither is left out.
Every inflate and deflate is found by log_viewer.sequences: the log viewer's own definitions.

    py perf_tool.py --add <log>     read one log into the store and rebuild the maps (the dashboard, at each log's end)

The plan is a dashboard Input Program (CSV / XLSX, read by dash/program_runner.load_program): the same file the
dashboard runs. It can be edited on the page and downloaded again as a CSV in the dashboard's format.

Files (generated; nothing in Software/LOGS is written):
    tools/Perf/runs.json       the local store: every log's inflates and deflates per unit, with its tire volume and
                               system and the rate at each pressure inside every run (only new or changed logs are
                               reread)
    tools/Perf/cloud_runs.json every laptop's store rows, as the weekly cloud sync brought them (tools/Perf/perf_sync.py)
    tools/Perf/rates.json      each system's model: the rate map per direction, response, span, errors
    tools/Perf/settings.json   the compressor W and the battery per system, as set on the page; the last cloud sync

How the numbers are made: NOTES below (shown on the page).
"""
import argparse
import base64
import contextlib
import csv
import datetime as dt
import io
import json
import math
import socket
import statistics
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import numpy as np

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True            # importing from dash/ must not touch its tracked .pyc files
sys.path.insert(0, str(HERE))
import tire_profiles as tp  # noqa: E402  (the campaigns; it imports tire_shape and log_viewer, which put dash/ on the path)
import tire_shape as ts  # noqa: E402  (the tools' look: CSS, Chart.js)
import log_viewer as lv  # noqa: E402
import program_runner as pr  # noqa: E402  (dash/: the dashboard's program files)
import perf_systems as psys  # noqa: E402  (dash/: the systems, their compressors and map steps)
from inflate_safety import InflateSafety  # noqa: E402  (dash/: the max inflate time and the cooldown)

BASE = HERE / "tools" / "Perf"
RUNS, RATES, SETTINGS = BASE / "runs.json", BASE / "rates.json", BASE / "settings.json"
CLOUD_RUNS = BASE / "cloud_runs.json"
PROGRAMS = lv.SW / "programs"
UNITS_JSON = lv.SW / "dash" / "units.json"
PORT = 5078

DIRS = ("inflate", "deflate")
KIND = lv.PERF_KIND
LEFT_OUT = {"29.10 Dyno": "29.10 Dyno is a different setup: its unit (655498) deflates about 3x slower than"
                          " 6553F4 (Yuval, 12.11)"}
MIN_MOVE = {"inflate": (0.5, 10.0), "deflate": (1.0, 1.5)}   # a run counts from this many PSI and s of flow
RATE_WIN, RATE_STEP, MIN_SAMPLES = lv.PERF_WIN, lv.PERF_STEP, lv.PERF_MIN_SAMPLES   # the rate at each pressure
SLOPE_SIGMA = 2.0      # past the measured pressures the map goes on with its slope only this many standard errors from 0
MIN_SLOPE_STEPS = 5     # ... and only from this many pressure steps (3 steps over 3 PSI is the start of the runs, not a slope)
TEMP_SIGMA = 2.0        # the temperature effect is used only this many standard errors from 0
SPAN_TOL = 0.5          # PSI: a step this far outside the measured span is marked
CACHE_V = 3             # runs.json layout: 3 = each unit carries its tire volume, system and log id; runs their pts
SYSTEMS = tuple(psys.systems())                # dash/perf_systems.json: one map per system and direction
RUN_KEYS = ("n", "kind", "t_cmd", "p0", "p1", "target", "dur", "flow", "resp", "rate", "T0", "T1", "ended")
ACTION_NAME = {"start": "Start", "log": "LOG", "speed": "Speed", "inflate": "Inflate", "deflate": "Deflate",
               "note": "Note"}
CSV_HEADER = ["Step", "Time in Experiment", "Action", "Speed [km/h]", "Active Weight [KN]", "Pressure", "Note",
              "Inflate rate [PSI/min]", "Deflate rate [PSI/min]"]

NOTES = [
    "Runs: every inflate and deflate in Software/LOGS, found by the log viewer (log_viewer.py sequences): one run"
    " of the INF or DEF state, with the command that started it. From = the median pressure in the 2 s before the"
    " command; the flow starts at the last sample still at that pressure and ends where the pressure stopped"
    " moving. Response = command to flow start.",
    "Systems: one map per vehicle system (dash/perf_systems.json: the vehicle, its compressor and how many). A unit's"
    " system and its tire volume are in the log's Notes sheet: the dashboard asks for them when a unit is first put"
    " on a tire, and the Data Center's Performance page sets them on older logs. A unit with neither is left out.",
    "PSI·L/min: every rate is multiplied by its tire's volume in litres, so one map serves any tire: the same"
    " compressor fills a tire twice the size half as fast. The page and the times divide by the tire volume you"
    " give them to get PSI/min.",
    "Left out: leak tests (the name says LEAK: the inflates there fight the leak, so they read the pump minus the"
    " leak); the 29.10 dyno (a different setup, Yuval 12.11); inflates under "
    f"{MIN_MOVE['inflate'][0]:g} PSI or {MIN_MOVE['inflate'][1]:g} s of flow; deflates under"
    f" {MIN_MOVE['deflate'][0]:g} PSI or {MIN_MOVE['deflate'][1]:g} s (the sensor's 0.0145 PSI step and the"
    " 2 Hz pressure of Load-Sense make shorter runs noise)."
    f" Inflates and deflates at about 0 PSI (under {lv.PERF_MIN_PSI:g} PSI the whole run: no tire on the"
    f" unit) are ignored, and so is every rate below {lv.PERF_MIN_PSI:g} PSI (Yuval 25.11).",
    "The rate at each pressure: inside every run, a straight-line fit of the pressure over"
    f" {RATE_WIN['inflate']:g} s (inflates) or {RATE_WIN['deflate']:g} s (deflates), every"
    f" {RATE_STEP['inflate']:g} s / {RATE_STEP['deflate']:g} s, from the flow start to its end, with the unit"
    " temperature at that moment. A fit needs"
    f" {MIN_SAMPLES} samples, so the 2 Hz Load-Sense logs give inflate rates but no deflate rates. Each run gives"
    " one point per pressure step of its system (bin_psi in dash/perf_systems.json): its median rate there.",
    "The map: per pressure step, the median of the runs' points. Between the steps the rate runs straight from one to"
    " the next (interpolation). Past the measured pressures it goes on from the edge with the slope of a straight"
    " line through the whole map, weighted by the runs in each step (extrapolation), when the map has at least"
    f" {MIN_SLOPE_STEPS} steps and that slope is at least {SLOPE_SIGMA:g} standard errors from 0, else it stays at"
    " the edge rate. A step that needs the rate where it"
    " reaches 0 PSI/min is refused, not guessed. With the unit temperature (below) the map is a surface over"
    " pressure and temperature.",
    "A step's time = the system's median response + the time the map takes from the step's start pressure to its"
    " target (∫ dP / rate: exact on each straight piece).",
    "Unit temperature (temp_c: the probe inside the unit, not the tire air): each run's mean distance from the map"
    " against its mean unit temperature, one point per run, gives the effect in PSI/min per °C. When it is at least"
    f" {TEMP_SIGMA:g} standard errors from 0 it is used: the map is redrawn at the runs' median temperature and the"
    " rate moves by the effect per °C away from it. Otherwise the temperature changes nothing.",
    "How far to trust it: each run is predicted by the map built without its own log (leave one log out), at the"
    " run's own unit temperature. The page shows the median and the worst miss of the step time, in % and in"
    " seconds.",
    "A program runs as the dashboard runs it (dash/program_runner.py): a step starts at its time; a step still"
    " running when the next inflate or deflate is due is stopped (cut) and the next one starts from where it got to;"
    " an inflate within the cooldown of the last one is held until the cooldown ends; no inflate runs past the max"
    " inflate time. Both numbers are the inflate safety's defaults (dash/inflate_safety.py). A step with no time"
    " starts when everything before it is done; the CSV download writes that time in, with no margin.",
    "Energy: the compressor runs for the whole inflate step (response included); a deflate uses no compressor. Wh ="
    " compressor W × inflate seconds / 3600. Battery Wh = V × Ah. SoC after a step = start SoC − Wh used /"
    " battery Wh. Linear: no voltage sag, no temperature, no electronics load.",
]


# ============================================================================ files
def _load(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save(path, obj, compact=False):
    BASE.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":")) if compact else json.dumps(obj, ensure_ascii=False, indent=1)
    path.write_text(text, encoding="utf-8")


def _rates_to_cloud():
    """The new maps to the online Data Center (the software pulls them at its next start): cloud_push, at once
    (perf_tool --add is its own short process), quiet when the cloud copy is off or there is no network."""
    try:
        sys.path.insert(0, str(HERE / "tools" / "DataCenter"))
        import cloud_push
        n, bad = cloud_push.push_blobs(timeout=15.0)
        if n or bad:
            print(f"maps to the online Data Center: {n} sent, {bad} failed", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"maps not sent to the online Data Center: {e}", flush=True)


def mss(s):
    if s is None:
        return ""
    s = int(round(s))
    return f"{s // 60}:{s % 60:02d}"


def _r(x, n=2):
    return None if x is None or not math.isfinite(float(x)) else round(float(x), n)


# ============================================================================ the store
def log_id_of(date, start, ids):
    """A log's id as the Data Center keeps it (data_center.log_id): its start and its units - a renamed log keeps it."""
    try:
        d = dt.datetime.strptime(f"{date} {start or '00:00:00'}", "%d.%m.%Y %H:%M:%S")
    except (TypeError, ValueError):
        return None
    units = "-".join(sorted(ids)) or "unit"
    return f"{d:%y%m%d_%H%M%S}_{''.join(ch for ch in units if ch.isalnum())[:40].lower()}"


def read_log_runs(f, rel):
    """One log -> its units' inflate and deflate runs, as log_viewer finds them (no tire shape pass), each unit with
    its tire volume and system from the log's Notes sheet."""
    e = dict(rel=rel)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            d = lv.build(f, tire=False)
    except SystemExit as x:                    # read_log / build refuse a file that is not a dashboard log
        e["error"] = str(x).split(": ", 1)[-1]
        return e
    except Exception as x:  # noqa: BLE001
        e["error"] = f"not read ({type(x).__name__}: {x})"
        return e
    e["date"], e["start"] = d["date"], d.get("start")
    e["log_id"] = log_id_of(d["date"], d.get("start"), [u["id"] for u in d["units"]])
    e["units"] = [dict(id=u["id"], tire_l=u.get("tire_l"), perf_system=u.get("perf_system"),
                       runs=[dict({k: s.get(k) for k in RUN_KEYS}, pts=s.get("pts") or []) for s in u["seqs"]])
                  for u in d["units"]]
    return e


def local_rates(tP, pP, tT, vT, s):
    """The rate at each pressure inside one run (log_viewer.local_rates: one copy of it)."""
    return lv.local_rates(tP, pP, tT, vT, s)


def _key(f):
    rel = f.relative_to(tp.LOGS).as_posix()
    st = f.stat()
    return rel, f"{rel}|{st.st_size}|{int(st.st_mtime)}"


def _save_store(logs):
    _save(RUNS, dict(made=dt.datetime.now().isoformat(timespec="seconds"), version=CACHE_V, logs_dir=str(tp.LOGS),
                     logs=logs), compact=True)


def scan(rescan=False, quiet=False):
    """Every log in LOGS -> its runs. Only new or changed logs are read (keyed by size and time); a cache of an
    older layout is read again whole."""
    cache = _load(RUNS, {})
    old = cache.get("logs", {}) if cache.get("version") == CACHE_V else {}
    logs, n_read = {}, 0
    for f in tp.log_files():
        rel, key = _key(f)
        if key in old and not rescan:
            logs[key] = old[key]
            continue
        if not quiet:
            print(f"  reading {rel}", flush=True)
        logs[key] = read_log_runs(f, rel)
        n_read += 1
    _save_store(logs)
    return list(logs.values()), n_read


def add_log(f):
    """One log (just stopped, or its tire volumes just set) into the store, the maps rebuilt. -> the log's entry."""
    f = Path(f).resolve()
    rel, key = _key(f)
    cache = _load(RUNS, {})
    logs = cache.get("logs", {}) if cache.get("version") == CACHE_V else {}
    logs = {k: v for k, v in logs.items() if v.get("rel") != rel}          # its older copy (another size or time)
    logs[key] = e = read_log_runs(f, rel)
    _save_store(logs)
    App(quiet=True)                                                         # rates.json from the store (new logs read)
    return e


def cloud_logs(local):
    """The other laptops' logs (tools/Perf/cloud_runs.json, from the weekly sync) that this laptop does not have:
    -> entries like the store's, one per (log id, unit)."""
    have = {(e.get("log_id"), u["id"]) for e in local if not e.get("error") for u in e.get("units") or []}
    out = []
    for row in _load(CLOUD_RUNS, {}).get("rows") or []:
        if (row.get("log_id"), row.get("unit")) in have:
            continue
        out.append(dict(rel=f"cloud/{row.get('laptop') or '?'}/{row.get('log_id')}", date=row.get("date"),
                        log_id=row.get("log_id"), cloud=row.get("laptop") or "?",
                        units=[dict(id=row.get("unit"), tire_l=row.get("tire_l"), perf_system=row.get("perf_system"),
                                    runs=row.get("runs") or [])]))
    return out


# ============================================================================ systems
def unit_names():
    units = _load(UNITS_JSON, {}).get("units", {})
    return {k: (v or {}).get("name") or "" for k, v in units.items()}


def system_of(rel, unit, names=None, entry=None):
    """(system, None), or (None, why it is left out). entry: the unit's store entry (or record unit), with its
    perf_system and tire_l from the log's Notes sheet."""
    if not rel.startswith("cloud/"):
        camp, base = tp.campaign_of(rel)
        _label, _cond, kinds = tp.describe(rel, base)
        if "Leakage" in kinds:
            return None, "a leak test: its inflates fight the leak (they read the pump minus the leak)"
        if camp in LEFT_OUT:
            return None, LEFT_OUT[camp]
    entry = entry or {}
    s, L = psys.canonical(entry.get("perf_system")), entry.get("tire_l")
    if not s or not L:
        miss = " and ".join(w for w, v in (("tire volume", L), ("system", s)) if not v)
        return None, f"needs a tire: no {miss} for unit {unit} in this log (set it in the Data Center, Performance)"
    if s not in psys.systems():
        return None, f"system '{s}' is not in dash/perf_systems.json"
    return s, None


def run_problem(r):
    if max(r.get("p0") or 0.0, r.get("p1") or 0.0) < lv.PERF_MIN_PSI:
        return f"around 0 PSI (under {lv.PERF_MIN_PSI:g} PSI the whole run: no tire on it): ignored"
    if r.get("rate") is None or not r.get("flow"):
        return "no flow seen (the pressure never moved)"
    moved = (r["p1"] - r["p0"]) if r["dir"] == "inflate" else (r["p0"] - r["p1"])
    psi, s = MIN_MOVE[r["dir"]]
    if moved < psi or r["flow"] < s:
        return f"too short to count: {moved:.2f} PSI in {r['flow']:.1f} s (needs {psi:g} PSI and {s:g} s)"
    return None


def collect(logs, names):
    """-> (runs used, runs left out with why, files that are not dashboard logs, logs with no runs, units that need a
    tire volume or system)."""
    used, skipped, bad, quiet, need = [], [], [], 0, {}
    for e in sorted(logs, key=lambda e: e["rel"]):
        if e.get("error"):
            bad.append(dict(rel=e["rel"], why=e["error"]))
            continue
        cloud = e.get("cloud")
        camp = None if cloud else tp.campaign_of(e["rel"])[0]
        label = f"{e.get('log_id')} (laptop {cloud})" if cloud else (tp.label_of(e["rel"]) or Path(e["rel"]).stem)
        any_run = False
        for u in e["units"]:
            if not u["runs"]:
                continue
            any_run = True
            sys_, why = system_of(e["rel"], u["id"], names, u)
            if why and why.startswith("needs a tire"):
                need[(e.get("log_id"), u["id"])] = dict(log_id=e.get("log_id"), rel=e["rel"], log=label, unit=u["id"],
                                                        name=names.get(u["id"]) or "", date=e.get("date"),
                                                        tire_l=u.get("tire_l"), perf_system=u.get("perf_system"),
                                                        runs=len(u["runs"]))
            for r in u["runs"]:
                row = dict(r, rel=e["rel"], log=label, campaign=camp, date=e.get("date"), unit=u["id"],
                           name=names.get(u["id"]) or "", system=sys_, tire_l=u.get("tire_l"), dir=KIND[r["kind"]],
                           cloud=cloud)
                w = why or run_problem(row)
                if w:
                    row["why"] = w
                    skipped.append(row)
                else:
                    used.append(row)
        quiet += not any_run
    return used, skipped, bad, quiet, list(need.values())


# ============================================================================ the rate map
def rate_at(m, p, temp=None):
    """The map's rate [PSI/min, + = the step's own direction] at pressure p and unit temperature temp (None: the
    runs' median): straight between the knots; past them, from the edge knot with the slope b_out."""
    kp, kr = m["kp"], m["kr"]
    if p < kp[0]:
        r = kr[0] + m["b_out"] * (p - kp[0])
    elif p > kp[-1]:
        r = kr[-1] + m["b_out"] * (p - kp[-1])
    else:
        r = float(np.interp(p, kp, kr))
    if temp is not None and m["c"]:
        r += m["c"] * (temp - m["t_ref"])
    return r


def _path(m, p0, p1):
    """p0 -> p1 cut at the map's knots: on each piece the rate is a straight line in pressure."""
    lo, hi = min(p0, p1), max(p0, p1)
    inner = [k for k in m["kp"] if lo < k < hi]
    ps = [p0] + (inner if p1 >= p0 else inner[::-1]) + [p1]
    return list(zip(ps[:-1], ps[1:]))


def _piece_s(ra, rb, pa, pb):
    """Seconds from pa to pb while the rate runs straight from ra to rb (both > 0)."""
    x = (rb - ra) / ra
    if abs(x) < 1e-9:
        return abs(pb - pa) / ra * 60.0
    return abs(math.log1p(x) * (pb - pa) / (rb - ra)) * 60.0


def flow_s(m, p0, p1, temp=None):
    """Seconds of flow from p0 to p1 on the map; None where the rate reaches 0 on the way."""
    total = 0.0
    for pa, pb in _path(m, p0, p1):
        ra, rb = rate_at(m, pa, temp), rate_at(m, pb, temp)
        if ra <= 0 or rb <= 0:
            return None
        total += _piece_s(ra, rb, pa, pb)
    return total


def psi_after(m, p0, p1, tau, temp=None):
    """The pressure after tau seconds of flow on the way from p0 to p1 (p1 once it is there)."""
    for pa, pb in _path(m, p0, p1):
        ra, rb = rate_at(m, pa, temp), rate_at(m, pb, temp)
        if ra <= 0 or rb <= 0:
            return pa
        dt_s = _piece_s(ra, rb, pa, pb)
        if tau >= dt_s:
            tau -= dt_s
            continue
        sgn = 1.0 if pb > pa else -1.0
        beta = (rb - ra) / (pb - pa)
        if abs(beta) * abs(pb - pa) < 1e-9 * ra:
            return pa + sgn * ra * tau / 60.0
        return pa + ra * math.expm1(sgn * beta * tau / 60.0) / beta
    return p1


def _wls(X, y, w):
    """Weighted least squares -> (coefficients, standard errors or None)."""
    sw = np.sqrt(w)
    coef = np.linalg.lstsq(X * sw[:, None], y * sw, rcond=None)[0]
    n, k = X.shape
    if n <= k:
        return coef, None
    res = y - X @ coef
    s2 = float((w * res ** 2).sum() / (n - k))
    try:
        cov = s2 * np.linalg.inv((X * w[:, None]).T @ X)
    except np.linalg.LinAlgError:
        return coef, None
    return coef, np.sqrt(np.clip(np.diag(cov), 0.0, None))


def run_points(r, s):
    """One run's rates at each pressure -> one point per pressure step of its system: (step, PSI, °C or None, rate
    [PSI*L/min] = PSI/min x the run's tire volume), the step's mean pressure and temperature and its median rate."""
    by, step, L = {}, psys.bin_psi(s), float(r.get("tire_l") or 1.0)
    for P, T, R in r.get("pts") or []:
        if P is None or R is None or P < lv.PERF_MIN_PSI:   # about 0 PSI: ignored (Yuval 25.11)
            continue
        by.setdefault(math.floor(P / step), []).append((P, T, R * L))
    out = []
    for b, xs in sorted(by.items()):
        ts_ = [T for _, T, _ in xs if T is not None]
        out.append((b, statistics.fmean(P for P, _, _ in xs), statistics.fmean(ts_) if ts_ else None,
                    statistics.median(R for _, _, R in xs)))
    return out


def _knots(pts, c=0.0, t_ref=None):
    """Points (run, step, PSI, °C, rate) -> the map: per pressure step the median pressure, the median rate (moved
    to t_ref by c per °C) and the number of runs."""
    by = {}
    for _k, b, P, T, R in pts:
        by.setdefault(b, []).append((P, R - c * (T - t_ref) if c and T is not None else R))
    kp, kr, kn = [], [], []
    for b in sorted(by):
        kp.append(float(statistics.median(P for P, _ in by[b])))
        kr.append(float(statistics.median(R for _, R in by[b])))
        kn.append(len(by[b]))
    return kp, kr, kn


def temp_effect(pts, kp, kr):
    """The unit temperature's effect [PSI/min per °C]: each run's mean distance from the map against its mean unit
    temperature, one point per run; clear when TEMP_SIGMA standard errors from 0."""
    by = {}
    for k, _b, P, T, R in pts:
        if T is not None:
            by.setdefault(k, []).append((T, R - float(np.interp(P, kp, kr))))
    out = dict(n=len(by), t_lo=None, t_hi=None, t_ref=None, c=None, se=None, clear=False)
    if not by:
        return out
    T = np.array([statistics.fmean(t for t, _ in xs) for xs in by.values()])
    E = np.array([statistics.fmean(e for _, e in xs) for xs in by.values()])
    t_ref = float(np.median(T))
    out.update(t_lo=_r(T.min(), 1), t_hi=_r(T.max(), 1), t_ref=_r(t_ref, 1))
    if len(T) < 5 or np.ptp(T) < 2.0:
        return out
    coef, se = _wls(np.column_stack([np.ones_like(T), T - t_ref]), E, np.ones_like(T))
    out["c"] = _r(coef[1], 4)
    if se is not None:
        out["se"] = _r(se[1], 4)
        out["clear"] = bool(se[1] > 0 and abs(coef[1]) >= TEMP_SIGMA * se[1])
    return out


def model_of(runs, s):
    """One system and direction's runs -> its rate map, the temperature effect, the response and the span; None
    when no run has a rate at any pressure."""
    pts = [(k, *q) for k, r in enumerate(runs) for q in run_points(r, s)]
    if not pts:
        return None
    kp, kr, kn = _knots(pts)
    temp = temp_effect(pts, kp, kr)
    c = float(temp["c"]) if temp["clear"] else 0.0
    if c:
        kp, kr, kn = _knots(pts, c, temp["t_ref"])
    m = dict(kp=kp, kr=kr, kn=kn, bin=psys.bin_psi(s), c=c, t_ref=temp["t_ref"], temp=temp, b_out=0.0, b_seen=None,
             se_b=None, unit="PSI*L/min",
             tire_l_med=_r(statistics.median(r["tire_l"] for r in runs if r.get("tire_l")), 1)
             if any(r.get("tire_l") for r in runs) else None,
             tires=sorted({float(r["tire_l"]) for r in runs if r.get("tire_l")}))
    if len(kp) >= MIN_SLOPE_STEPS:       # past the map: the slope of a straight line through it, weighted by runs
        coef, se = _wls(np.column_stack([np.ones(len(kp)), kp]), np.array(kr), np.array(kn, float))
        if se is not None:
            m.update(b_seen=float(coef[1]), se_b=float(se[1]))
            if se[1] > 0 and abs(coef[1]) >= SLOPE_SIGMA * se[1]:
                m["b_out"] = float(coef[1])
    resp = [max(0.0, r["resp"]) for r in runs if r.get("resp") is not None]
    lo, hi = min(q[2] for q in pts), max(q[2] for q in pts)
    m.update(resp_s=float(statistics.median(resp)) if resp else 0.0, n_runs=len(runs),
             n_map=len({q[0] for q in pts}), n_logs=len({r["rel"] for r in runs}),
             units=sorted({r["unit"] for r in runs}), span=[_r(lo, 2), _r(hi, 2)],
             r_lo=_r(rate_at(m, lo), 3), r_hi=_r(rate_at(m, hi), 3),
             pts=[[_r(P, 2), _r(T, 1) if T is not None else None, _r(R, 3), runs[k].get("i")] for k, _b, P, T, R in pts])
    return m


def run_temp(r):
    ts_ = [r[k] for k in ("T0", "T1") if r.get(k) is not None]
    return statistics.fmean(ts_) if ts_ else None


def per_tire(m, L):
    """A map in PSI*L/min -> the same map in PSI/min for a tire of L litres (every rate divided by L): the times,
    the plan and the page work on this one."""
    if not m or not L:
        return None
    L = float(L)
    out = dict(m, kr=[v / L for v in m["kr"]], b_out=m["b_out"] / L, c=m["c"] / L, tire_l=L, unit="PSI/min",
               r_lo=_r(m["r_lo"] / L, 3) if m.get("r_lo") is not None else None,
               r_hi=_r(m["r_hi"] / L, 3) if m.get("r_hi") is not None else None,
               pts=[[q[0], q[1], _r(q[2] / L, 3), q[3]] for q in m.get("pts") or []])
    if m.get("b_seen") is not None:
        out["b_seen"] = m["b_seen"] / L
    t = dict(m.get("temp") or {})
    for k in ("c", "se"):
        if t.get(k) is not None:
            t[k] = t[k] / L
    out["temp"] = t
    return out


def per_tire_system(sm, L):
    return {d: per_tire(m, L) for d, m in (sm or {}).items()}


def run_times(m, r):
    """(measured, predicted) step time of a logged run at its own unit temperature: response + flow (flow only when
    no command was seen). m in PSI*L/min: the run's own tire volume turns it to PSI/min."""
    m = per_tire(m, r.get("tire_l")) or m
    f = flow_s(m, r["p0"], r["p1"], run_temp(r))
    if f is None:
        return None, None
    if r.get("resp") is None:
        return r["flow"], f
    return max(0.0, r["resp"]) + r["flow"], m["resp_s"] + f


def loo(runs, s):
    """Each run predicted by the map built without its own log; writes r["loo"]."""
    errs = []
    for rel in sorted({r["rel"] for r in runs}):
        rest = [r for r in runs if r["rel"] != rel]
        m = model_of(rest, s) if len(rest) >= 2 else None
        if m is None:
            continue
        for r in runs:
            if r["rel"] != rel:
                continue
            meas, pred = run_times(m, r)
            if pred is None or not meas:
                continue
            r["loo"] = _r(pred, 1)
            errs.append((pred - meas, (pred - meas) / meas * 100.0))
    if not errs:
        return None
    a_s = [abs(e) for e, _ in errs]
    a_p = [abs(p) for _, p in errs]
    return dict(n=len(errs), med_pct=_r(statistics.median(a_p), 1), worst_pct=_r(max(a_p), 1),
                med_s=_r(statistics.median(a_s), 1), worst_s=_r(max(a_s), 1),
                bias_pct=_r(statistics.median(p for _, p in errs), 1))


def build_model(used):
    for i, r in enumerate(used):
        r["i"] = i                       # the map's points name their run by this
    out = {}
    for s in SYSTEMS:
        out[s] = {}
        for d in DIRS:
            runs = [r for r in used if r["system"] == s and r["dir"] == d]
            m = model_of(runs, s) if runs else None
            if m:
                m["loo"] = loo(runs, s)
            out[s][d] = m
    return out


# ============================================================================ the plan
def parse_rows(rows):
    """The page's rows -> steps (t_s None = no time of its own); a bad row keeps its error."""
    steps = []
    for i, r in enumerate(rows or []):
        st = dict(i=i, step=r.get("step"), note=r.get("note"), speed=r.get("speed"), weight=r.get("weight"),
                  inf_rate=r.get("inf_rate"), def_rate=r.get("def_rate"), t_s=None, action=None, psi=None)
        try:
            act = str(r.get("action") or "").strip().lower()
            if act not in pr.ACTIONS:
                raise ValueError(f"unknown action '{r.get('action') or ''}'")
            t = r.get("time")
            st["t_s"] = pr._seconds(t) if t is not None and str(t).strip() else None
            st["psi"] = pr._num(r.get("psi"))
            if act in DIRS and st["psi"] is None:
                raise ValueError(f"{act} needs a pressure")
            st["action"] = act
        except ValueError as e:
            st["error"] = str(e)
        steps.append(st)
    return steps


def predict(steps, start_psi, sm, setting=None, safety=None, temp=None):
    """steps (parse_rows) on one system's maps sm, at unit temperature temp (None: each map's own median) ->
    per-row results, totals.

    Runs the program as dash/program_runner.py does: a step starts at its time (with none: when everything
    before it is done); the next inflate / deflate with a time of its own stops a step still running (cut);
    an inflate within the cooldown of the last one is held; no inflate runs past the max inflate time."""
    safety = safety or InflateSafety()
    max_s, cool_s = safety.max_inflate_s, safety.cooldown_s
    setting = setting or {}
    watt = _pos(setting.get("watt"))
    cap_wh = (_pos(setting.get("volt")) or 0) * (_pos(setting.get("ah")) or 0) or None
    soc0 = setting.get("soc")
    soc0 = float(soc0) if soc0 not in (None, "") and 0 <= float(soc0) <= 100 else None
    out = []
    if start_psi is None:                      # no start pressure given: the Start row's
        start_psi = next((s["psi"] for s in steps if s.get("action") == "start" and s["psi"] is not None), None)
    p = start_psi
    cur, busy_until, prev_sched, last_inf_end = 0.0, 0.0, 0.0, None
    wh_used, tot = 0.0, dict(inflate=0.0, deflate=0.0)
    acts = [k for k, s in enumerate(steps) if s.get("action") in DIRS]
    n = dict(cut=0, held=0, outside=0, error=0, safety=0)
    for k, s in enumerate(steps):
        res = dict(i=s["i"], flags=[])
        out.append(res)
        if s.get("error"):
            res["error"] = s["error"]
            n["error"] += 1
            continue
        sched = s["t_s"] if s["t_s"] is not None else max(cur, busy_until)
        if s["t_s"] is not None and s["t_s"] < prev_sched - 1e-6:
            res["error"] = f"its time {mss(s['t_s'])} is before the step above ({mss(prev_sched)})"
            n["error"] += 1
            sched = prev_sched
        res["sched"] = sched
        prev_sched = sched
        if s["action"] not in DIRS:
            res.update(start=sched, end=sched)
            cur = sched
            continue
        d, up = s["action"], s["action"] == "inflate"
        target = s["psi"]
        m = sm.get(d)
        if p is None:
            res["error"] = "no start pressure: set it above the table"
            n["error"] += 1
            continue
        start = sched
        if up and last_inf_end is not None and start < last_inf_end + cool_s - 1e-6:
            hold = last_inf_end + cool_s - start
            start += hold
            res["flags"].append(f"held {hold:.0f} s by the cooldown ({cool_s:g} s after the last inflate);"
                                " the dashboard asks before it goes ahead")
            n["held"] += 1
        nxt = next((steps[j] for j in acts if j > k), None)
        stop_at = nxt["t_s"] if nxt is not None and not nxt.get("error") else None
        res.update(start=start, frm=_r(p, 2), to=target, slot=_r(stop_at - start, 1) if stop_at is not None else None)
        need = (target - p) if up else (p - target)
        if need <= 0:
            res.update(need=0.0, run=0.0, end=start, reached=_r(p, 2))
            res["flags"].append("already at or past the target: the unit does nothing")
            cur = busy_until = start
            continue
        if m is None:
            res["error"] = f"no {d} runs for this system: nothing to predict with"
            n["error"] += 1
            continue
        f = flow_s(m, p, target, temp)
        if f is None:
            res["error"] = (f"the {d} rate reaches 0 PSI/min before {target:g} PSI (the map extended past the"
                            f" measured {m['span'][0]:.1f}–{m['span'][1]:.1f} PSI)")
            n["error"] += 1
            continue
        lo, hi = m["span"]
        if min(p, target) < lo - SPAN_TOL or max(p, target) > hi + SPAN_TOL:
            res["flags"].append(f"outside the measured span ({lo:.1f}–{hi:.1f} PSI): the map extended")
            n["outside"] += 1
        need_s = m["resp_s"] + f
        run, why = need_s, None
        if stop_at is not None and stop_at - start < run:
            run, why = max(0.0, stop_at - start), "next"
        if up and max_s < run:
            run, why = max_s, "max"
        reached = target
        if why:
            reached = psi_after(m, p, target, max(0.0, run - m["resp_s"]), temp)
            reached = min(reached, target) if up else max(reached, target)
            if why == "next":
                res["flags"].append(f"cut at {mss(start + run)} by the next step: reaches {reached:.1f} PSI, not"
                                    f" {target:g} (it needs {mss(need_s)})" if run > 0 else
                                    "never sent: the next step is due before it can start")
                n["cut"] += 1
            else:
                res["flags"].append(f"stopped by the max inflate time ({mss(max_s)}): reaches {reached:.1f} PSI,"
                                    f" not {target:g} (it needs {mss(need_s)})")
                n["safety"] += 1
        end = start + run
        res.update(need=_r(need_s, 1), run=_r(run, 1), end=end, reached=_r(reached, 2))
        tot[d] += run
        if up:
            last_inf_end = end
            if watt:
                res["wh"] = _r(watt * run / 3600.0, 2)
                wh_used += watt * run / 3600.0
        if cap_wh and soc0 is not None and watt:
            res["soc"] = _r(soc0 - wh_used / cap_wh * 100.0, 2)
            if res["soc"] < 0:
                res["flags"].append("the battery is empty here")
        p = reached
        cur = busy_until = end
    ends = [x["end"] for x in out if x.get("end") is not None]
    totals = dict(end=_r(max(ends), 1) if ends else None, inflate=_r(tot["inflate"], 1), deflate=_r(tot["deflate"], 1),
                  wh=_r(wh_used, 2) if watt else None, cap_wh=_r(cap_wh, 1),
                  soc=_r(soc0 - wh_used / cap_wh * 100.0, 2) if cap_wh and soc0 is not None and watt else None,
                  soc0=soc0, used_pct=_r(wh_used / cap_wh * 100.0, 3) if cap_wh and watt else None, **n)
    return out, totals


def quick_time(sm, p_from, p_to, temp=None):
    """The time from p_from to p_to and back on one system: the plan's own engine on a two-row plan."""
    out = []
    for a, b in ((p_from, p_to), (p_to, p_from)):
        d = "inflate" if b > a else "deflate"
        steps = parse_rows([dict(time="0:00", action="start", psi=a), dict(time="0:00", action=d, psi=b)])
        x = predict(steps, a, sm, temp=temp)[0][1]
        m = sm.get(d)
        flow = x["need"] - m["resp_s"] if x.get("need") and m else None
        out.append(dict(dir=d, frm=a, to=b, need=x.get("need"), resp=_r(m["resp_s"], 1) if m else None,
                        rate=_r(abs(b - a) / flow * 60.0, 2) if flow else None, error=x.get("error"),
                        flags=x["flags"], n_runs=m["n_runs"] if m else 0, n_logs=m["n_logs"] if m else 0,
                        span=m["span"] if m else None,
                        temp=(temp if temp is not None else m["t_ref"]) if m and m["c"] else None))
    return out


def _pos(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def program_rows(data, name):
    """A dashboard program file -> the page's rows, the Start row's pressure, errors."""
    steps, errors = pr.load_program(data, name)
    rows = [dict(step=s.step, time=mss(s.t_s), action=s.action, psi=s.psi, note=s.note, speed=s.speed_kmh,
                 weight=s.weight_kn, inf_rate=s.inf_rate, def_rate=s.def_rate) for s in steps]
    start = next((s.psi for s in steps if s.action == "start" and s.psi is not None), None)
    return dict(name=name, rows=rows, start_psi=start, errors=errors)


def program_csv(steps, res, start_psi):
    """The plan as a dashboard program (CSV): every row with its time (a computed one rounded up), the Start
    row carrying the start pressure (added at 0:00 when the plan has none)."""
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(CSV_HEADER)
    num = lambda v: "" if v in (None, "") else f"{float(v):g}"
    k = 0
    if not any(s.get("action") == "start" for s in steps) and start_psi is not None:
        k += 1
        w.writerow([k, "0:00", "Start", "", "", num(start_psi), "", "", ""])
    first_start = True
    for s, x in zip(steps, res):
        if s.get("error"):
            continue
        k += 1
        t = s["t_s"] if s["t_s"] is not None else (math.ceil(x["sched"] - 1e-6) if x.get("sched") is not None else None)
        psi = s["psi"]
        if s["action"] == "start" and first_start:
            psi, first_start = (start_psi if start_psi is not None else psi), False
        w.writerow([k, mss(t), ACTION_NAME[s["action"]], num(s.get("speed")), num(s.get("weight")), num(psi),
                    s.get("note") or "", num(s.get("inf_rate")), num(s.get("def_rate"))])
    return out.getvalue()


def default_programs():
    if not PROGRAMS.is_dir():
        return []
    fs = [f for f in PROGRAMS.rglob("*") if f.is_file() and f.suffix.lower() in (".xlsx", ".xlsm", ".csv")
          and not f.name.startswith("~$")]
    rel = [f.relative_to(PROGRAMS).as_posix() for f in fs]
    return sorted(rel, key=lambda r: (not r.startswith("WP2"), r.lower()))


# ============================================================================ settings
def load_settings():
    s = _load(SETTINGS, {})
    return {k: dict(s.get(k) or {}) for k in SYSTEMS}


def save_settings(system, values):
    if system not in SYSTEMS:
        raise ValueError("unknown system")
    s = load_settings()
    clean = {}
    for key in ("watt", "volt", "ah", "soc"):
        v = values.get(key)
        if v in (None, ""):
            continue
        v = float(v)
        if v < 0 or (key == "soc" and v > 100):
            raise ValueError(f"{key} out of range")
        clean[key] = v
    s[system] = clean
    _save(SETTINGS, s)
    return s


# ============================================================================ the app
class App:
    def __init__(self, rescan=False, quiet=False):
        self.lock = threading.Lock()
        self.refresh(rescan, quiet)

    def refresh(self, rescan=False, quiet=False):
        logs, n_read = scan(rescan, quiet)
        n_files = len(logs)
        logs = logs + cloud_logs(logs)               # the other laptops' logs, from the weekly cloud sync
        names = unit_names()
        used, skipped, bad, quiet_n, need = collect(logs, names)
        systems = build_model(used)
        with self.lock:
            self.used, self.skipped, self.bad, self.quiet, self.n_files = used, skipped, bad, quiet_n, n_files
            self.systems, self.n_read, self.need = systems, n_read, need
            self.n_cloud = len(logs) - n_files
        _save(RATES, dict(made=dt.datetime.now().isoformat(timespec="seconds"),
                          note="rate map [PSI*L/min: PSI/min x the tire volume] kr at kp [PSI gauge], straight between;"
                               " past the ends slope b_out [PSI*L/min per PSI]; + c [PSI*L/min per °C] x (unit °C -"
                               " t_ref). For a tire of L litres divide every rate by L (PSI/min); step time = resp_s +"
                               " integral dP / rate. pts = [PSI, °C, PSI*L/min, run] per run per pressure step",
                          systems=systems, labels={k: psys.label(k) for k in SYSTEMS},
                          sets={k: {"compressor": (psys.systems().get(k) or {}).get("compressor", ""),   # the Test Planner's Ah
                                    "count": int((psys.systems().get(k) or {}).get("count", 1) or 1)} for k in SYSTEMS},
                          runs=len(used), logs=len({r["rel"] for r in used})))
        _rates_to_cloud()

    def page_data(self):
        keys = ("rel", "log", "campaign", "date", "unit", "name", "system", "tire_l", "dir", "p0", "p1", "target", "dur",
                "flow", "resp", "rate", "T0", "T1", "ended", "loo", "why", "cloud")
        sa = InflateSafety()
        with self.lock:
            return dict(made=dt.date.today().strftime("%d.%m.%Y"), n_files=self.n_files, quiet=self.quiet,
                        n_cloud=self.n_cloud, bad=self.bad, systems=self.systems,
                        labels={k: psys.label(k) for k in SYSTEMS}, need=self.need, sync=load_sync(),
                        settings=load_settings(), programs=default_programs(),
                        runs=[{k: r.get(k) for k in keys} for r in self.used],
                        skipped=[{k: r.get(k) for k in keys} for r in self.skipped],
                        safety=dict(max_s=sa.max_inflate_s, cool_s=sa.cooldown_s), notes=NOTES)


def load_sync():
    """The weekly cloud sync's last result (tools/Perf/perf_sync.py writes it)."""
    return _load(BASE / "sync.json", {})


def console(app):
    print(f"{app.n_files} files in {tp.LOGS} ({app.n_read} read now), {app.n_cloud} from other laptops:"
          f" {len(app.used)} runs used, {len(app.skipped)} left out, {len(app.bad)} files not dashboard logs,"
          f" {app.quiet} logs with no inflate or deflate, {len(app.need)} log units need a tire volume or system")
    for s in SYSTEMS:
        for d in DIRS:
            m = app.systems[s][d]
            if m is None:
                print(f"  {s:20} {d:7}: no runs")
                continue
            lo, hi = m["span"]
            fit = (f"map {m['r_lo']:.0f} PSI*L/min at {lo:.1f} -> {m['r_hi']:.0f} at {hi:.1f} PSI in {len(m['kp'])} steps"
                   f" of {m['bin']:g} PSI; past it "
                   + (f"{m['b_out']:+.3f} PSI*L/min per PSI" if m["b_out"] else
                      f"the edge rate (slope {m['b_seen'] or 0:+.3f} not clear)"))
            e = m["loo"]
            err = (f"without its log: median {e['med_pct']:.0f} % ({e['med_s']:.1f} s), worst {e['worst_pct']:.0f} %"
                   f" ({e['worst_s']:.1f} s)" if e else "too few logs to test")
            t = m["temp"]
            temp = (f"temp {t['c']:+.3f} PSI*L/min/°C ({'clear: used, at ' + str(t['t_ref']) + ' °C' if t['clear'] else 'not clear: not used'},"
                    f" {t['t_lo']}-{t['t_hi']} °C)" if t["c"] is not None else "temp: too little change")
            print(f"  {s:20} {d:7}: {m['n_runs']} runs ({m['n_map']} with rates), {m['n_logs']} logs, units"
                  f" {', '.join(m['units'])}, tires {', '.join(f'{x:g}' for x in m['tires'])} L")
            print(f"      {fit}; response {m['resp_s']:.1f} s; {err}; {temp}")
            print("      map: " + "  ".join(f"{p:.1f}:{r:.0f}" for p, r in zip(m["kp"], m["kr"])))


# ============================================================================ the server
def _free_port(start):
    for p in range(start, start + 20):
        if p == 5000:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    raise SystemExit("no free port for the performance tool")


def serve(app, port=PORT, open_browser=True):
    port = _free_port(port)

    def api_load(body):
        if body.get("default"):
            f = (PROGRAMS / body["default"]).resolve()
            if PROGRAMS.resolve() not in f.parents or not f.is_file():
                raise ValueError("no such program")
            return program_rows(f.read_bytes(), f.name)
        return program_rows(base64.b64decode(body.get("b64") or ""), body.get("name") or "program.csv")

    def api_predict(body):
        system = body.get("system")
        if system not in SYSTEMS:
            raise ValueError("pick a system")
        steps = parse_rows(body.get("rows"))
        start = body.get("start_psi")
        start = float(start) if start not in (None, "") else None     # None: predict takes the Start row's
        with app.lock:
            sm = per_tire_system(app.systems[system], _tire(body, system))
        res, totals = predict(steps, start, sm, body.get("settings"), temp=_temp(body))
        return dict(ok=True, rows=res, totals=totals, csv=program_csv(steps, res, start))

    def api_time(body):
        system = body.get("system")
        if system not in SYSTEMS:
            raise ValueError("pick a system")
        a, b = float(body["from"]), float(body["to"])
        if a == b:
            raise ValueError("from and to are the same pressure")
        with app.lock:
            sm = per_tire_system(app.systems[system], _tire(body, system))
        go, back = quick_time(sm, a, b, _temp(body))
        return dict(ok=True, go=go, back=back)

    def _temp(body):
        t = body.get("temp")
        return float(t) if t not in (None, "") else None              # None: each map at its own median

    def _tire(body, system):
        """The tire volume [L] the times are for: the page's, else the median of the system's tires."""
        L = psys.clean_tire_l(body.get("tire_l"))
        if L:
            return L
        with app.lock:
            ms = [m for m in app.systems[system].values() if m and m.get("tire_l_med")]
        if not ms:
            raise ValueError("no tire volume: type one")
        return ms[0]["tire_l_med"]

    def api_sync(_body):
        import importlib
        sys.path.insert(0, str(BASE))
        ps = importlib.import_module("perf_sync")
        res = ps.sync(force=True)
        app.refresh()
        return dict(ok=True, sync=res)

    routes = {"/api/load": api_load, "/api/predict": api_predict, "/api/time": api_time,
              "/api/settings": lambda b: dict(ok=True, settings=save_settings(b.get("system"), b.get("values") or {})),
              "/api/sync": api_sync}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, body, ctype="text/html; charset=utf-8", code=200):
            b = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b)

        def _json(self, obj, code=200):
            self._send(json.dumps(obj, ensure_ascii=False), "application/json", code)

        def do_GET(self):
            if urlparse(self.path).path == "/api/hello":       # the tool page (TOOLS.bat) asks before starting a second one
                return self._json(dict(app="perf-tool"))
            if urlparse(self.path).path != "/":
                return self._send("Not found", "text/plain", 404)
            try:
                self._send(page(app.page_data()))
            except Exception as e:  # noqa: BLE001
                self._send(f"That did not work: {type(e).__name__}: {e}", "text/plain; charset=utf-8", 500)

        def do_POST(self):
            path = urlparse(self.path).path
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
                if path == "/api/quit":
                    self._json(dict(ok=True))
                    threading.Thread(target=httpd.shutdown, daemon=True).start()
                    return
                if path == "/api/rescan":
                    app.refresh()
                    return self._json(dict(ok=True))
                if path in routes:
                    return self._json(routes[path](body))
                return self._json(dict(ok=False, error="not found"), 404)
            except Exception as e:  # noqa: BLE001
                return self._json(dict(ok=False, error=f"{e}"), 400)

    httpd = ThreadingHTTPServer(("127.0.0.1", port), H)
    url = f"http://127.0.0.1:{port}/"
    print(f"performance tool at {url}  (Ctrl+C, or Quit on the page, stops it)")
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        print("stopped")


def page(data):
    return (HTML.replace("__CSS__", ts.CSS).replace("__CHARTJS__", ts._chartjs())
            .replace("__DATA__", ts._blob(data)).replace("__MADE__", data["made"]))


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Inflate / deflate rates per system from the logs; a program's times and battery.")
    ap.add_argument("--scan", action="store_true", help="scan the logs and print the rates, no page")
    ap.add_argument("--rescan", action="store_true", help="read every log again")
    ap.add_argument("--no-open", action="store_true", help="don't open the browser")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--add", help="read this one log into the store and rebuild the maps, no page (the dashboard at a"
                                  " log's end, the Data Center after a tire volume is set)")
    a = ap.parse_args()
    if a.add:
        e = add_log(a.add)
        n = sum(len(u["runs"]) for u in e.get("units") or [])
        print(f"performance store: {e['rel']}: " + (e["error"] if e.get("error") else
              f"{n} runs, " + ", ".join(f"{u['id']} {u.get('tire_l') or '?'} L {u.get('perf_system') or 'no system'}"
                                        for u in e["units"])))
        return
    print("performance tool: reading Software/LOGS ...")
    app = App(a.rescan)
    console(app)
    if not a.scan:
        serve(app, a.port, not a.no_open)


HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Inflate and deflate performance</title>
<style>__CSS__
.sys{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,480px),1fr));gap:16px}
.dirs{display:grid;grid-template-columns:1fr;gap:18px;margin-top:14px}
.dir h3{display:flex;justify-content:space-between;gap:10px;align-items:baseline}
.dir h3 small{font-size:.8rem;color:var(--ink2);font-weight:500}
.facts{font-size:.88rem;color:var(--ink2);margin:4px 0 0;line-height:1.45;font-variant-numeric:tabular-nums}
.facts b{color:var(--ink);font-weight:600}
.leg{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:.8rem;color:var(--ink2);margin:8px 0 4px;align-items:center}
.leg .ramp{display:inline-block;width:64px;height:9px;border-radius:5px;background:linear-gradient(90deg,#86b6ef,#3987e5,#104281);vertical-align:-1px;margin:0 4px}
.leg .ln{display:inline-block;width:18px;height:2px;background:var(--ink);vertical-align:3px;margin-right:6px}
.leg .ln.ext{background:repeating-linear-gradient(90deg,var(--ink) 0 5px,transparent 5px 9px)}
.leg .ln.th{height:1.5px;background:linear-gradient(90deg,#86b6ef 0 50%,#104281 50% 100%)}
.in{display:flex;flex-wrap:wrap;gap:12px 18px;align-items:flex-end;margin-top:12px}
.in label{display:flex;flex-direction:column;gap:5px;font-size:.8rem;color:var(--ink2);font-weight:500}
.in input,.plan input,.plan select,select.pick{font:inherit;font-size:.95rem;color:var(--ink);background:var(--fill);border:0;border-radius:10px;padding:8px 10px;min-width:0}
.in input{width:8.5em}
.in .out{font-size:.92rem;color:var(--ink2);padding-bottom:9px}
.ctlrow{display:flex;flex-wrap:wrap;gap:10px 12px;align-items:center;margin:0 0 14px}
select.pick{max-width:100%;background:var(--surface);box-shadow:var(--shadow)}
label.btn input{display:none}
.plan{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
.plan th{font-size:.72rem;color:var(--ink2);font-weight:600;text-align:left;padding:6px 6px;border-bottom:1px solid var(--grid);white-space:nowrap;vertical-align:bottom}
.plan td{padding:6px;border-bottom:1px solid var(--grid);font-size:.9rem;vertical-align:middle;white-space:nowrap}
.plan td.r,.plan th.r{text-align:right}
.plan input.t{width:5.2em}.plan input.p{width:5.6em}.plan input.nt{width:11em}
.plan tr.quiet td{color:var(--ink3)}
.plan tr.fl td{border-bottom:1px solid var(--grid);padding:0 6px 10px;white-space:normal;font-size:.82rem;color:var(--ink2)}
.plan tr.has-fl td{border-bottom:0}
.plan .x{border:0;background:none;color:var(--ink3);font-size:1rem;cursor:pointer;padding:4px 6px}
.flag{display:inline-block;margin:2px 10px 2px 0}
.flag::before{content:"⚠";margin-right:5px;color:#b26b00}
.flag.err::before{content:"✕";color:#d03b3b}
.flag.inf::before{content:"ℹ";color:var(--ink2)}
.state{font-size:.85rem;color:var(--ink2);margin:10px 0 0}
.errs{color:#b3261e;font-size:.88rem;margin:8px 0 0}
.runs th,.runs td{text-align:left}
.runs td.r,.runs th.r{text-align:right}
.lim li{margin:6px 0;font-size:.95rem;color:var(--ink2);max-width:62em}
.qres{margin-top:18px;min-height:7.5em}
.qres .t{font-size:1.05rem;font-weight:600;margin-top:10px;letter-spacing:-.01em}
.qres .back{margin-top:14px;padding-top:12px;border-top:1px solid var(--grid);font-size:.95rem}
.qres .back b{font-variant-numeric:tabular-nums}
.qres .fls{margin-top:8px;font-size:.82rem;color:var(--ink2)}
</style>
</head>
<body>
<nav class="top"><div class="wrap"><b>Inflate and deflate performance</b><a href="#quick">Quick time</a><a href="#systems">Systems</a><a href="#plan">Experiment plan</a><a href="#runs">Measured runs</a><a href="#need">Needs a tire</a><a href="#how">How</a>
  <span class="ctl"><button type="button" class="btn" id="sync">Sync now</button><button type="button" class="btn" id="rescan">Rescan logs</button><button type="button" class="btn" id="quit">Quit</button></span></div></nav>
<main class="wrap">
<header class="hero" style="padding-bottom:20px"><p class="eyebrow">Software/LOGS</p><h1>How fast each system inflates and deflates.</h1><p class="lead" id="lead"></p><p class="facts" id="syncS"></p></header>

<section id="quick" style="padding-top:8px">
  <p class="eyebrow">Quick time</p><h2>From one pressure to another.</h2>
  <p class="sub">Type a start and a finish pressure: the time it takes, from the logs so far, and the time back. Above the start it is an inflate, below it a deflate.</p>
  <div class="sys" id="quickCards"></div>
</section>

<section id="systems">
  <p class="eyebrow">The systems</p><h2>Rate against pressure and temperature.</h2>
  <p class="sub">The rate falls or rises with the pressure inside every run. Each dot is one run's rate at one pressure step, coloured by the unit temperature. The line is the map the times use: straight between the measured steps, dashed where it is extended past them.</p>
  <div class="sys" id="sysCards"></div>
</section>

<section id="plan">
  <p class="eyebrow">Experiment plan</p><h2>What a program will take.</h2>
  <p class="sub">Load a dashboard program, or type the steps. A step with no time starts when everything before it is done. The times and the battery follow as you edit.</p>
  <div class="card">
    <h3>System and battery</h3>
    <div class="seg" id="sysSeg" role="group" aria-label="System" style="margin-top:8px;flex-wrap:wrap"></div>
    <div class="in">
      <label>Compressor, W<input id="watt" type="number" min="0" step="1" inputmode="decimal"></label>
      <label>Battery, V<input id="volt" type="number" min="0" step="0.1" inputmode="decimal"></label>
      <label>Battery, Ah<input id="ah" type="number" min="0" step="0.1" inputmode="decimal"></label>
      <label>Start SoC, %<input id="soc" type="number" min="0" max="100" step="1" inputmode="decimal"></label>
      <span class="out" id="capOut"></span>
    </div>
    <p class="state" id="setState">Saved for each system on this laptop (tools/Perf/settings.json).</p>
  </div>
  <div class="card">
    <div class="ctlrow">
      <select class="pick" id="prog" aria-label="Default programs"></select>
      <label class="btn">Open a program…<input type="file" id="file" accept=".xlsx,.xlsm,.csv"></label>
      <button type="button" class="btn" id="add">Add a step</button>
      <button type="button" class="btn" id="clear">New plan</button>
      <button type="button" class="btn pri" id="csv" disabled>Download as CSV</button>
    </div>
    <div class="in" style="margin:0 0 4px"><label>Start pressure, PSI<input id="start" type="number" step="0.1" inputmode="decimal"></label><label>Unit temp, °C<input id="ptemp" type="number" step="1" inputmode="decimal"></label><label>Tire volume, L<input id="ptire" type="number" min="1" step="1" inputmode="decimal"></label><span class="out" id="progName"></span></div>
    <p class="facts" id="ptHint" style="margin:0 0 12px"></p>
    <div class="tw"><table class="plan" id="planT"></table></div>
    <p class="errs" id="planErr"></p>
  </div>
  <div class="card"><h3>The whole program</h3><div class="stats" id="tot"></div><p class="state" id="totNote"></p></div>
</section>

<section id="runs">
  <p class="eyebrow">Measured runs</p><h2>What the numbers stand on.</h2>
  <details><summary id="runsS"></summary><div class="dc"><div class="tw"><table class="nums runs" id="runsT"></table></div></div></details>
  <details><summary id="skipS"></summary><div class="dc"><div class="tw"><table class="nums runs" id="skipT"></table></div><ul id="badL"></ul></div></details>
</section>

<section id="need">
  <p class="eyebrow">Needs a tire</p><h2>Logs left out for want of a tire volume.</h2>
  <p class="sub">A unit's tire volume and system come from its log. Set them for these in the Data Center (Performance, on port 5080): the maps take them in at once.</p>
  <details><summary id="needS"></summary><div class="dc"><div class="tw"><table class="nums runs" id="needT"></table></div></div></details>
</section>

<section id="how">
  <p class="eyebrow">How</p><h2>How the numbers are made.</h2>
  <details open><summary>Method</summary><div class="dc"><ul id="notesL"></ul></div></details>
  <details open><summary>Known limits</summary><div class="dc"><ul class="lim" id="limL"></ul></div></details>
</section>
</main>
<footer><div class="wrap">Whilx Inc. · Inflate and deflate performance · __MADE__</div></footer>
<script>__CHARTJS__</script>
<script id="data" type="application/json">__DATA__</script>
<script>
const D = JSON.parse(document.getElementById('data').textContent);
const $ = id => document.getElementById(id);
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;'}[c]));
const fx = (v, n = 1) => v == null || v === '' || !isFinite(v) ? '—' : (+v).toFixed(n);
const mss = s => { if (s == null) return '—'; s = Math.round(s); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };
const SYSN = D.labels || {}, DIRN = {inflate: 'Inflate', deflate: 'Deflate'};
const RAMP = ['#86b6ef', '#6da7ec', '#5598e7', '#3987e5', '#2a78d6', '#256abf', '#1c5cab', '#184f95', '#104281'];
const post = (url, body) => fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)})
  .then(r => r.json()).then(j => { if (j.ok === false) throw new Error(j.error || 'failed'); return j; });

// ---------------------------------------------------------------- the systems
// D.systems holds every map in PSI·L/min (rate × tire volume). TL[s] is the tire each system is drawn and timed for:
// the page divides by it (perTire) and shows PSI/min. RAW keeps the PSI·L/min maps (the heat maps draw those).
const SK = Object.keys(D.systems), SID = s => SK.indexOf(s), RAW = D.systems;
const HAS = s => ['inflate', 'deflate'].some(d => RAW[s][d]);
const tlMed = s => { const m = ['inflate', 'deflate'].map(d => RAW[s][d]).find(m => m && m.tire_l_med); return m ? m.tire_l_med : null; };
let TL = {};
try { TL = JSON.parse(localStorage.getItem('perf_tool:tire')) || {}; } catch (e) {}
SK.forEach(s => { if (!(+TL[s] > 0)) TL[s] = tlMed(s); });
function perTire(m, L) {             // the server's per_tire: every rate divided by the tire volume -> PSI/min
  if (!m || !(L > 0)) return null;
  const t = Object.assign({}, m.temp || {});
  if (t.c != null) t.c /= L;
  return Object.assign({}, m, {kr: m.kr.map(v => v / L), b_out: m.b_out / L, c: m.c / L, r_lo: m.r_lo / L, r_hi: m.r_hi / L,
    pts: m.pts.map(q => [q[0], q[1], q[2] / L, q[3]]), temp: t, tire_l: L});
}
const SYS_PSI = {};                  // D.systems as the rest of the page reads it: PSI/min for TL[s]
function applyTires() { SK.forEach(s => { SYS_PSI[s] = {inflate: perTire(RAW[s].inflate, TL[s]), deflate: perTire(RAW[s].deflate, TL[s])}; });
  try { localStorage.setItem('perf_tool:tire', JSON.stringify(TL)); } catch (e) {} }
applyTires();
const MS = (s, d) => SYS_PSI[s][d];
const nUsed = D.runs.length, nLogs = new Set(D.runs.map(r => r.rel)).size, nSys = SK.filter(HAS).length;
$('lead').textContent = `${nUsed} inflates and deflates from ${nLogs} logs${D.n_cloud ? ` (${D.n_cloud} of them from other laptops, through the cloud)` : ''}, on ${nSys} of the ${SK.length} systems. Every rate is kept in PSI·L/min (times its tire's volume), so one map per system and direction serves any tire: type the tire volume and it shows PSI/min. Load an experiment program to get the time of every step and the battery left after it.`;
function rateAt(m, p, T) {           // the server's rate_at, for drawing only (the times come from the server)
  const kp = m.kp, kr = m.kr, n = kp.length;
  let r;
  if (p < kp[0]) r = kr[0] + m.b_out * (p - kp[0]);
  else if (p > kp[n - 1]) r = kr[n - 1] + m.b_out * (p - kp[n - 1]);
  else { let i = 0; while (i < n - 2 && kp[i + 1] < p) i++;
    r = n === 1 ? kr[0] : kr[i] + (kr[i + 1] - kr[i]) * (p - kp[i]) / (kp[i + 1] - kp[i]); }
  if (T != null && m.c) r += m.c * (T - m.t_ref);
  return r;
}
function dirFacts(m, d, raw) {
  if (!m) return `<p class="facts">No ${d} runs with a rate at any pressure for this system yet: no prediction.</p>`;
  const rate = m.kp.length > 1
    ? `<b>${fx(m.r_lo, 2)}</b> PSI/min at ${fx(m.span[0], 1)} PSI → <b>${fx(m.r_hi, 2)}</b> at ${fx(m.span[1], 1)} PSI (${fx(raw.r_lo, 0)} → ${fx(raw.r_hi, 0)} PSI·L/min), measured in ${m.kp.length} steps of ${fx(m.bin, 0)} PSI`
    : `<b>${fx(m.kr[0], 2)}</b> PSI/min at ${fx(m.kp[0], 1)} PSI (${fx(raw.kr[0], 0)} PSI·L/min), one pressure step`;
  const ext = m.b_out ? `Past that it is extended at ${m.b_out > 0 ? '+' : ''}${fx(m.b_out, 3)} PSI/min per PSI`
    : 'Past that it stays at the edge rate (the map shows no clear slope)';
  const e = m.loo;
  const err = e ? `Each run predicted without its own log: median miss <b>${fx(e.med_pct, 0)} %</b> (${fx(e.med_s, 1)} s), worst ${fx(e.worst_pct, 0)} % (${fx(e.worst_s, 1)} s).`
    : 'Too few logs to test it without its own log.';
  const t = m.temp;
  const temp = t.t_lo == null ? ' No unit temperature in these logs.' : t.c == null ? ` Unit temperature ${fx(t.t_lo, 0)}–${fx(t.t_hi, 0)} °C: too little change to tell its effect.`
    : ` Unit temperature ${fx(t.t_lo, 0)}–${fx(t.t_hi, 0)} °C: ${t.c > 0 ? '+' : ''}${fx(t.c, 3)} PSI/min per °C, ${t.clear ? `a clear effect: <b>used</b> (the map is drawn at ${fx(t.t_ref, 0)} °C)` : 'not clear (within the scatter): not used'}.`;
  return `<p class="facts">${rate}. ${ext}. The pressure starts moving <b>${fx(m.resp_s, 1)} s</b> after the command.</p>
    <p class="facts">${m.n_runs} runs in ${m.n_logs} logs${m.n_map < m.n_runs ? ` (${m.n_map} with rates: the 2 Hz Load-Sense logs give none)` : ''} · ${m.units.map(esc).join(', ')} · tires ${(raw.tires || []).map(x => fx(x, 0)).join(', ')} L. ${err}${temp}</p>`;
}
// the 3D map: rate (colour, PSI·L/min) over pressure (x) and unit temperature (y), with the runs' points on it
function heat(cv, m) {
  const ctx = cv.getContext('2d'), W = cv.width = cv.clientWidth * devicePixelRatio, H = cv.height = cv.clientHeight * devicePixelRatio;
  const ml = 46 * devicePixelRatio, mb = 30 * devicePixelRatio, mt = 8 * devicePixelRatio, mr = 10 * devicePixelRatio;
  const [lo, hi] = m.span, pad = Math.max(1, 0.15 * (hi - lo));
  const ts = m.pts.map(q => q[1]).filter(t => t != null);
  let t0 = ts.length ? Math.min(...ts) : (m.t_ref || 20) - 5, t1 = ts.length ? Math.max(...ts) : (m.t_ref || 20) + 5;
  if (t1 - t0 < 4) { const c = (t0 + t1) / 2; t0 = c - 2; t1 = c + 2; }
  const p0 = lo - pad, p1 = hi + pad, NX = 60, NY = 24, vals = [];
  for (let j = 0; j < NY; j++) for (let i = 0; i < NX; i++) vals.push(rateAt(m, p0 + (p1 - p0) * (i + .5) / NX, m.c ? t0 + (t1 - t0) * (j + .5) / NY : null));
  const v0 = Math.min(...vals, ...m.pts.map(q => q[2])), v1 = Math.max(...vals, ...m.pts.map(q => q[2]));
  const col = v => RAMP[Math.max(0, Math.min(RAMP.length - 1, Math.round((v1 > v0 ? (v - v0) / (v1 - v0) : .5) * (RAMP.length - 1))))];
  const X = p => ml + (p - p0) / (p1 - p0) * (W - ml - mr), Y = t => H - mb - (t - t0) / (t1 - t0) * (H - mb - mt);
  ctx.clearRect(0, 0, W, H);
  for (let j = 0; j < NY; j++) for (let i = 0; i < NX; i++) {
    const v = vals[j * NX + i]; ctx.fillStyle = v > 0 ? col(v) : '#e8e8ed'; ctx.globalAlpha = 0.85;
    ctx.fillRect(X(p0 + (p1 - p0) * i / NX), Y(t0 + (t1 - t0) * (j + 1) / NY), (W - ml - mr) / NX + 1, (H - mb - mt) / NY + 1); }
  ctx.globalAlpha = 1;
  for (const q of m.pts) { if (q[1] == null) continue; ctx.beginPath(); ctx.arc(X(q[0]), Y(q[1]), 3.2 * devicePixelRatio, 0, 7);
    ctx.fillStyle = col(q[2]); ctx.fill(); ctx.lineWidth = 1.2 * devicePixelRatio; ctx.strokeStyle = '#fff'; ctx.stroke(); }
  ctx.fillStyle = '#6e6e73'; ctx.font = `${11 * devicePixelRatio}px system-ui`; ctx.textAlign = 'center';
  for (let k = 0; k <= 4; k++) { const p = p0 + (p1 - p0) * k / 4; ctx.fillText(p.toFixed(0), X(p), H - mb + 14 * devicePixelRatio); }
  ctx.fillText('Pressure, PSI', (ml + W - mr) / 2, H - 3 * devicePixelRatio);
  ctx.textAlign = 'right';
  for (let k = 0; k <= 2; k++) { const t = t0 + (t1 - t0) * k / 2; ctx.fillText(t.toFixed(0) + ' °C', ml - 5 * devicePixelRatio, Y(t) + 4 * devicePixelRatio); }
  return [v0, v1];
}
let charts = [];
function sysCards() {
  charts.forEach(c => c.destroy()); charts = [];
  const shown = SK.filter(HAS).concat(SK.filter(s => !HAS(s)));
  $('sysCards').innerHTML = shown.map(s => { const k = SID(s); return `<div class="card"><h3 style="font-size:1.35rem">${esc(SYSN[s] || s)}</h3>
    ${HAS(s) ? `<div class="in" style="margin-top:6px"><label>Tire volume, L<input id="tl_${k}" type="number" min="1" step="1" inputmode="decimal" value="${TL[s] != null ? esc(TL[s]) : ''}" placeholder="${fx(tlMed(s), 0)}"></label><span class="out">The rates below are for this tire (PSI/min = PSI·L/min ÷ L).</span></div>` : ''}
    <div class="dirs">${['inflate', 'deflate'].map(d => `<div class="dir"><h3>${DIRN[d]}</h3>${dirFacts(MS(s, d), d, RAW[s][d])}
      ${RAW[s][d] ? `<div class="leg" id="lg_${k}_${d}"></div><div class="chart sm"><canvas id="c_${k}_${d}" role="img" aria-label="${esc(SYSN[s])} ${d} rate against pressure"></canvas></div>
      <p class="facts" style="margin-top:10px">The map over pressure and unit temperature, in PSI·L/min<span id="hl_${k}_${d}"></span></p><div class="chart sm"><canvas id="h_${k}_${d}" style="width:100%;height:100%" role="img" aria-label="${esc(SYSN[s])} ${d} rate over pressure and temperature"></canvas></div>` : ''}</div>`).join('')}</div></div>`; }).join('');
  for (const s of SK) {
    const k = SID(s);
    const el = $('tl_' + k);
    if (el) el.onchange = () => { const v = +el.value; TL[s] = v > 0 ? v : tlMed(s); applyTires(); sysCards(); quickAll(); run(); };
    const ms = ['inflate', 'deflate'].map(d => MS(s, d)).filter(Boolean);
    const ts = ms.flatMap(m => m.pts.map(q => q[1])).filter(t => t != null);
    const t0 = ts.length ? Math.min(...ts) : 0, t1 = ts.length ? Math.max(...ts) : 1;
    const col = t => { if (t == null) return '#a1a1a6'; const k = t1 > t0 ? (t - t0) / (t1 - t0) : 0.5; return RAMP[Math.round(k * (RAMP.length - 1))]; };
    for (const d of ['inflate', 'deflate']) {
      const m = MS(s, d);
      if (!m) continue;
      const vr = heat($(`h_${k}_${d}`), RAW[s][d]);
      $(`hl_${k}_${d}`).textContent = `: colour ${fx(vr[0], 0)} (light) → ${fx(vr[1], 0)} (dark); dots = the runs.${RAW[s][d].c ? '' : ' No clear temperature effect, so the colour changes only with the pressure.'}`;
      const [lo, hi] = m.span, w = Math.max(0.5 * (hi - lo), 3 * m.bin);
      const inner = [lo, ...m.kp.filter(p => p > lo && p < hi), hi].map(p => ({x: p, y: rateAt(m, p)}));
      const ext = (a, b) => { const out = []; for (let k = 0; k <= 24; k++) { const p = a + (b - a) * k / 24, y = rateAt(m, p); if (y <= 0) break; out.push({x: p, y}); } return out; };
      const left = ext(lo, Math.max(0, lo - w)), right = ext(hi, hi + w);
      const tl = m.c ? [m.temp.t_lo, m.temp.t_hi] : [];
      $(`lg_${k}_${d}`).innerHTML = `<span>● One run at one pressure step, as this tire would read it; colour = unit temperature, ${fx(t0, 0)} °C<span class="ramp"></span>${fx(t1, 0)} °C</span><span><span class="ln"></span>The map (the times use it)</span><span><span class="ln ext"></span>Extended past the measured pressures</span>`
        + (tl.length ? `<span><span class="ln th"></span>The map at ${fx(tl[0], 0)} and ${fx(tl[1], 0)} °C</span>` : '');
      const line = (data, extra) => Object.assign({type: 'line', data, borderColor: '#1d1d1f', borderWidth: 2, pointRadius: 0, pointHitRadius: 6, tension: 0}, extra);
      charts.push(new Chart($(`c_${k}_${d}`), {type: 'scatter',
        data: {datasets: [
          {label: 'Runs', data: m.pts.map(q => ({x: q[0], y: q[2], q})), pointBackgroundColor: m.pts.map(q => col(q[1])),
           pointBorderColor: '#ffffff', pointBorderWidth: 1.5, pointRadius: 4.5, pointHoverRadius: 7, pointHitRadius: 8},
          ...tl.map(T => line([lo, ...m.kp.filter(p => p > lo && p < hi), hi].map(p => ({x: p, y: rateAt(m, p, T)})), {label: `at ${fx(T, 0)} °C`, borderColor: col(T), borderWidth: 1.5})),
          line(inner, {label: 'Map'}), line(left, {label: 'Extended', borderDash: [6, 5]}), line(right, {label: 'Extended', borderDash: [6, 5]})]},
        options: {responsive: true, maintainAspectRatio: false, animation: false,
          plugins: {legend: {display: false}, tooltip: {callbacks: {label: c => c.datasetIndex === 0 ? ptTip(c.raw.q, m.tire_l)
            : `${c.dataset.label === 'Map' ? 'Map' : c.dataset.label === 'Extended' ? 'Map, extended' : 'Map ' + c.dataset.label}: ${fx(c.parsed.y, 2)} PSI/min at ${fx(c.parsed.x, 1)} PSI`}}},
          scales: {x: {type: 'linear', title: {display: true, text: 'Pressure, PSI', color: '#6e6e73'}, grid: {color: '#e8e8ed'}, ticks: {color: '#6e6e73'}},
                   y: {beginAtZero: true, title: {display: true, text: `${d === 'inflate' ? 'PSI/min rising' : 'PSI/min falling'} · ${fx(m.tire_l, 0)} L tire`, color: '#6e6e73'}, grid: {color: '#e8e8ed'}, ticks: {color: '#6e6e73'}}}}}));
    }
  }
}
function ptTip(q, L) { const r = D.runs[q[3]] || {};
  return [`${fx(q[2], 2)} PSI/min at ${fx(q[0], 1)} PSI for a ${fx(L, 0)} L tire (${fx(q[2] * L, 0)} PSI·L/min) · unit ${fx(q[1], 1)} °C`, `${r.log || ''} · ${r.unit || ''} · its tire ${fx(r.tire_l, 0)} L`, r.p0 != null ? `The run: ${fx(r.p0, 1)} → ${fx(r.p1, 1)} PSI in ${mss(r.dur)}` : '']; }
function tOf(r) { return r.T0 != null && r.T1 != null ? (r.T0 + r.T1) / 2 : (r.T0 != null ? r.T0 : null); }
function tHint(s) {                  // which of the system's maps the unit temperature moves
  const ds = ['inflate', 'deflate'], used = ds.filter(d => MS(s, d) && MS(s, d).c);
  if (!used.length) return 'Unit temperature: no clear effect in this system\'s logs, so it changes nothing.';
  return 'Unit temperature: ' + used.map(d => { const m = MS(s, d);
    return `${DIRN[d].toLowerCase()}s ${m.c > 0 ? '+' : ''}${fx(m.c, 2)} PSI/min per °C, blank = ${fx(m.t_ref, 0)} °C (their median)`; }).join('; ')
    + (used.length < 2 ? `; ${ds.find(d => !used.includes(d))}s: no clear effect.` : '.');
}
const tPh = s => { const d = ['inflate', 'deflate'].find(d => MS(s, d) && MS(s, d).c); return d ? fx(MS(s, d).t_ref, 0) : ''; };
sysCards();

// ---------------------------------------------------------------- needs a tire, the cloud
$('needS').textContent = D.need.length ? `${D.need.length} log unit${D.need.length > 1 ? 's' : ''} with inflates or deflates but no tire volume or system: left out of the maps` : 'Every log unit with inflates or deflates has its tire volume and system.';
$('needT').innerHTML = D.need.length ? '<tr><th>Log</th><th>Unit</th><th class="r">Runs</th><th class="r">Tire, L</th><th>System</th></tr>' + D.need.map(n => `<tr><td>${esc(n.log)}<br><small style="color:var(--ink2)">${esc(n.date || '')}</small></td><td>${esc(n.unit)}${n.name ? '<br><small style="color:var(--ink2)">' + esc(n.name) + '</small>' : ''}</td><td class="r">${n.runs}</td><td class="r">${n.tire_l != null ? fx(n.tire_l, 0) : '—'}</td><td>${esc(n.perf_system || '—')}</td></tr>`).join('') : '';
function syncLine() { const y = D.sync || {};
  $('syncS').textContent = y.at ? `Cloud: last synced ${y.at.replace('T', ' ')}${y.ok === false ? ` (failed: ${y.error || '?'})` : ` · sent ${y.sent ?? '?'}, ${y.rows ?? '?'} rows in the cloud from ${y.laptops ?? '?'} laptops`}. It syncs once a week by itself.` : 'Cloud: not synced yet. It syncs once a week by itself.'; }
syncLine();
$('sync').onclick = () => { $('sync').disabled = true; $('sync').textContent = 'Syncing…';
  post('/api/sync', {}).then(() => location.reload()).catch(x => { $('syncS').textContent = 'Sync failed: ' + x.message; $('sync').disabled = false; $('sync').textContent = 'Sync now'; }); };

// ---------------------------------------------------------------- quick time
const qtimer = {}, QS = SK.filter(HAS);
let Q = {};
try { Q = JSON.parse(localStorage.getItem('perf_tool:quick2')) || {}; } catch (e) {}
QS.forEach(s => { if (!Q[s]) { const m = RAW[s].inflate || RAW[s].deflate; Q[s] = [m.span[0], m.span[1], '']; } });
const took = s => s == null ? '—' : s < 60 ? fx(s, 1) + ' s' : mss(s);
$('quickCards').innerHTML = QS.length ? QS.map(s => { const k = SID(s); return `<div class="card"><h3 style="font-size:1.35rem">${esc(SYSN[s] || s)}</h3>
  <div class="in"><label>Start, PSI<input id="qf_${k}" type="number" step="0.1" inputmode="decimal" value="${esc(Q[s][0])}"></label>
  <label>Finish, PSI<input id="qt_${k}" type="number" step="0.1" inputmode="decimal" value="${esc(Q[s][1])}"></label>
  <label>Unit temp, °C<input id="qT_${k}" type="number" step="1" inputmode="decimal" value="${esc(Q[s][2] == null ? '' : Q[s][2])}" placeholder="${tPh(s)}"></label></div>
  <p class="facts" id="qh_${k}"></p>
  <div class="qres" id="qr_${k}" aria-live="polite"></div></div>`; }).join('') : '<p class="facts">No system has a map yet: give the logs their tire volume and system (Data Center, Performance).</p>';
function quick(s) {
  const k = SID(s), a = $('qf_' + k).value, b = $('qt_' + k).value, T = $('qT_' + k).value, out = $('qr_' + k);
  Q[s] = [a, b, T];
  try { localStorage.setItem('perf_tool:quick2', JSON.stringify(Q)); } catch (e) {}
  $('qh_' + k).textContent = `For a ${fx(TL[s], 0)} L tire (the volume on the system's card below). ` + tHint(s);
  if (a === '' || b === '') { out.innerHTML = '<p class="facts">Type both pressures.</p>'; return; }
  if (+a === +b) { out.innerHTML = '<p class="facts">Start and finish are the same pressure.</p>'; return; }
  post('/api/time', {system: s, from: +a, to: +b, temp: T === '' ? null : +T, tire_l: TL[s]}).then(j => {
    const g = j.go, k2 = j.back;
    const fl = x => (x.error ? [`<span class="flag err">${esc(x.error)}</span>`] : []).concat(x.flags.map(f => `<span class="flag">${esc(f)}</span>`)).join('');
    const big = g.need == null ? '<div class="n">—</div>'
      : `<div class="n">${g.need < 60 ? fx(g.need, 1) : mss(g.need)}<span class="u">${g.need < 60 ? 's' : 'm:s'}</span></div>`;
    out.innerHTML = `${big}<div class="t">${DIRN[g.dir]} ${fx(g.frm, 1)} → ${fx(g.to, 1)} PSI${g.temp != null ? ` at ${fx(g.temp, 0)} °C` : ''}</div>
      <p class="facts">${g.rate != null ? `On average ${fx(g.rate, 2)} PSI/min, plus ${fx(g.resp, 1)} s before the pressure starts to move. ` : ''}From ${g.n_runs} runs in ${g.n_logs} logs${g.span ? `, measured ${fx(g.span[0], 1)}–${fx(g.span[1], 1)} PSI` : ''}.</p>
      <div class="fls">${fl(g)}</div>
      <div class="back">Back: ${DIRN[k2.dir].toLowerCase()} ${fx(k2.frm, 1)} → ${fx(k2.to, 1)} PSI${k2.need != null ? ` takes <b>${took(k2.need)}</b>` : ''}${k2.rate != null ? ` (${fx(k2.rate, 2)} PSI/min on average)` : ''}<div class="fls">${fl(k2)}</div></div>`;
  }).catch(x => { out.innerHTML = `<p class="errs">${esc(x.message)}</p>`; });
}
function quickAll() { QS.forEach(quick); }
for (const s of QS) {
  const k = SID(s);
  for (const p of ['qf_', 'qt_', 'qT_']) $(p + k).oninput = () => { clearTimeout(qtimer[s]); qtimer[s] = setTimeout(() => quick(s), 200); };
}
quickAll();

// ---------------------------------------------------------------- the plan
const SET = D.settings;
let SYS = SK.find(HAS) || SK[0], ROWS = [], START = null, NAME = '', RES = null, timer = null, stimer = null;
try { const v = localStorage.getItem('perf_tool:system'); if (SK.includes(v)) SYS = v; } catch (e) {}
$('sysSeg').innerHTML = SK.map(s => `<button type="button" data-s="${esc(s)}">${esc(SYSN[s] || s)}</button>`).join('');
const ACTS = ['start', 'log', 'speed', 'inflate', 'deflate', 'note'], ANAME = {start: 'Start', log: 'LOG', speed: 'Speed', inflate: 'Inflate', deflate: 'Deflate', note: 'Note'};
$('prog').innerHTML = '<option value="">Default programs…</option>' + D.programs.map(p => `<option>${esc(p)}</option>`).join('');
function sysSeg() {
  document.querySelectorAll('#sysSeg button').forEach(b => b.setAttribute('aria-pressed', b.dataset.s === SYS));
  const v = SET[SYS] || {};
  for (const k of ['watt', 'volt', 'ah', 'soc']) $(k).value = v[k] != null ? v[k] : '';
  $('ptemp').placeholder = tPh(SYS); $('ptHint').textContent = tHint(SYS);
  $('ptire').value = TL[SYS] != null ? TL[SYS] : ''; $('ptire').placeholder = fx(tlMed(SYS), 0);
  capOut();
}
function capOut() {
  const v = SET[SYS] || {}, wh = (+v.volt || 0) * (+v.ah || 0);
  $('capOut').textContent = wh > 0 ? `= ${fx(wh, 0)} Wh` : 'Enter the compressor and the battery for the energy and SoC.';
}
$('sysSeg').onclick = e => { const b = e.target.closest('button'); if (!b) return; SYS = b.dataset.s;
  try { localStorage.setItem('perf_tool:system', SYS); } catch (x) {} sysSeg(); run(); };
for (const k of ['watt', 'volt', 'ah', 'soc']) $(k).oninput = () => {
  SET[SYS] = Object.assign({}, SET[SYS]); const v = $(k).value; if (v === '') delete SET[SYS][k]; else SET[SYS][k] = +v;
  capOut(); run(); clearTimeout(stimer);
  stimer = setTimeout(() => post('/api/settings', {system: SYS, values: SET[SYS]}).then(() => { $('setState').textContent = `Saved for ${SYSN[SYS]}.`; })
    .catch(x => { $('setState').textContent = 'Not saved: ' + x.message; }), 600);
};
function loaded(j) {
  ROWS = j.rows; START = j.start_psi; NAME = j.name || '';
  $('start').value = START != null ? START : '';
  $('progName').textContent = NAME || '';
  $('planErr').textContent = (j.errors || []).join(' · ');
  table(); run();
}
$('prog').onchange = () => { const p = $('prog').value; if (!p) return;
  post('/api/load', {default: p}).then(loaded).catch(x => { $('planErr').textContent = 'Not loaded: ' + x.message; }); };
$('file').onchange = () => { const f = $('file').files[0]; if (!f) return; const rd = new FileReader();
  rd.onload = () => post('/api/load', {name: f.name, b64: rd.result.split(',')[1]}).then(loaded).catch(x => { $('planErr').textContent = 'Not loaded: ' + x.message; });
  rd.readAsDataURL(f); $('file').value = ''; $('prog').value = ''; };
const startRow = () => ROWS.findIndex(r => r.action === 'start');
$('start').oninput = () => { START = $('start').value === '' ? null : +$('start').value;
  const k = startRow(); if (k >= 0) { ROWS[k].psi = START; const el = document.querySelector(`#r${k} input[data-k="psi"]`); if (el) el.value = START != null ? START : ''; }
  run(); };
$('ptemp').oninput = run;
$('ptire').onchange = () => { const v = +$('ptire').value; TL[SYS] = v > 0 ? v : tlMed(SYS); applyTires(); sysCards(); quickAll(); run(); };
$('add').onclick = () => { const last = [...ROWS].reverse().find(r => r.action === 'inflate' || r.action === 'deflate');
  ROWS.push({time: '', action: last && last.action === 'inflate' ? 'deflate' : 'inflate', psi: last ? last.psi : START, note: ''}); table(); run(); };
$('clear').onclick = () => { if (ROWS.length && !confirm('Start a new, empty plan?')) return;
  ROWS = [{time: '0:00', action: 'start', psi: START, note: ''}]; NAME = ''; $('progName').textContent = ''; $('planErr').textContent = ''; $('prog').value = ''; table(); run(); };
$('csv').onclick = () => { if (!RES) return; const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([RES.csv], {type: 'text/csv'}));
  a.download = (NAME ? NAME.replace(/\.(xlsx|xlsm|csv)$/i, '') : 'Experiment plan') + ' (timed).csv'; a.click(); URL.revokeObjectURL(a.href); };

function table() {
  const head = '<tr><th>#</th><th>Time</th><th>Action</th><th>Pressure, PSI</th><th>Note</th><th>From → to, PSI</th><th class="r">Takes</th><th class="r">Slot</th><th class="r">Starts</th><th class="r">Compressor, Wh</th><th class="r">SoC after</th><th></th></tr>';
  $('planT').innerHTML = head + ROWS.map((r, i) => {
    const act = r.action === 'inflate' || r.action === 'deflate';
    return `<tr id="r${i}" class="${act ? '' : 'quiet'}"><td>${i + 1}</td>
      <td><input class="t" data-i="${i}" data-k="time" value="${esc(r.time)}" placeholder="after" aria-label="Time, m:ss"></td>
      <td><select data-i="${i}" data-k="action" aria-label="Action">${ACTS.map(a => `<option value="${a}"${a === r.action ? ' selected' : ''}>${ANAME[a]}</option>`).join('')}</select></td>
      <td><input class="p" type="number" step="0.1" data-i="${i}" data-k="psi" value="${r.psi != null ? r.psi : ''}" aria-label="Pressure"></td>
      <td><input class="nt" data-i="${i}" data-k="note" value="${esc(r.note || '')}" aria-label="Note"></td>
      <td id="ft${i}"></td><td class="r" id="tk${i}"></td><td class="r" id="sl${i}"></td><td class="r" id="st${i}"></td><td class="r" id="wh${i}"></td><td class="r" id="sc${i}"></td>
      <td><button type="button" class="x" data-del="${i}" aria-label="Delete step ${i + 1}">✕</button></td></tr>
      <tr class="fl" id="fl${i}" hidden><td></td><td colspan="11" id="flt${i}"></td></tr>`;
  }).join('');
}
$('planT').oninput = e => { const el = e.target, i = +el.dataset.i, k = el.dataset.k; if (!k) return;
  ROWS[i][k] = k === 'psi' ? (el.value === '' ? null : +el.value) : el.value;
  if (k === 'action') $('r' + i).className = (el.value === 'inflate' || el.value === 'deflate') ? '' : 'quiet';
  if (k === 'psi' && i === startRow()) { START = ROWS[i].psi; $('start').value = START != null ? START : ''; }
  run(); };
$('planT').onclick = e => { const b = e.target.closest('[data-del]'); if (!b) return; ROWS.splice(+b.dataset.del, 1); table(); run(); };

function run() { clearTimeout(timer); timer = setTimeout(predict, 250); }
function predict() {
  if (!ROWS.length) { RES = null; paint(); return; }
  const T = $('ptemp').value;
  post('/api/predict', {system: SYS, start_psi: START, rows: ROWS, settings: SET[SYS] || {}, temp: T === '' ? null : +T, tire_l: TL[SYS]})
    .then(j => { RES = j; paint(); }).catch(x => { $('planErr').textContent = 'No prediction: ' + x.message; });
}
function paint() {
  $('csv').disabled = !RES;
  const T = RES ? RES.totals : null;
  if (RES) RES.rows.forEach(x => {
    const i = x.i, act = x.frm != null || x.to != null;
    $('ft' + i).textContent = act ? `${fx(x.frm, 1)} → ${fx(x.reached != null ? x.reached : x.to, 1)}` : '';
    $('tk' + i).textContent = x.run != null ? mss(x.run) : '';
    $('sl' + i).textContent = act ? (x.slot != null ? mss(x.slot) : 'to the end') : '';
    $('st' + i).textContent = x.start != null ? mss(x.start) : (x.sched != null ? mss(x.sched) : '');
    $('wh' + i).textContent = x.wh != null ? fx(x.wh, 2) : '';
    $('sc' + i).textContent = x.soc != null ? fx(x.soc, 1) + ' %' : '';
    const fl = (x.error ? [`<span class="flag err">${esc(x.error)}</span>`] : []).concat(x.flags.map(f => `<span class="flag${/^already/.test(f) ? ' inf' : ''}">${esc(f)}</span>`));
    $('fl' + i).hidden = !fl.length; $('flt' + i).innerHTML = fl.join('');
    $('r' + i).classList.toggle('has-fl', fl.length > 0);
  });
  const stat = (n, u, t, d) => `<div class="stat"><div class="n">${n}<span class="u">${u}</span></div><div class="t">${t}</div><div class="d">${d}</div></div>`;
  if (!T) { $('tot').innerHTML = ''; $('totNote').textContent = 'Load a program or add steps.'; return; }
  const bat = T.soc != null ? stat(fx(T.soc, 1), '%', 'Battery at the end', `From ${fx(T.soc0, 0)} %: ${fx(T.used_pct, 2)} % of ${fx(T.cap_wh, 0)} Wh used.`)
    : stat('—', '', 'Battery at the end', 'Enter the compressor W, the battery V and Ah and the start SoC.');
  $('tot').innerHTML = stat(mss(T.end), 'm:s', 'Program time', 'Until the last step ends.')
    + stat(mss(T.inflate), 'm:s', 'Inflating', 'The compressor runs this long.')
    + stat(mss(T.deflate), 'm:s', 'Deflating', 'No compressor.')
    + stat(T.wh != null ? fx(T.wh, 1) : '—', 'Wh', 'Compressor energy', T.wh != null ? `${fx((SET[SYS] || {}).watt, 0)} W × the inflating time.` : 'Enter the compressor W.')
    + bat;
  const bits = [];
  if (T.cut) bits.push(`${T.cut} step${T.cut > 1 ? 's' : ''} cut by the next step`);
  if (T.held) bits.push(`${T.held} held by the cooldown`);
  if (T.safety) bits.push(`${T.safety} stopped by the max inflate time`);
  if (T.outside) bits.push(`${T.outside} outside the measured span`);
  if (T.error) bits.push(`${T.error} with an error`);
  $('totNote').textContent = `${SYSN[SYS] || SYS}, ${fx(TL[SYS], 0)} L tire. ` + (bits.length ? bits.join(' · ') + ': see the flags under the steps.' : 'Every step fits its slot.')
    + ` Inflate safety: max inflate ${mss(D.safety.max_s)}, cooldown ${D.safety.cool_s} s.`;
}
sysSeg();
ROWS = [{time: '0:00', action: 'start', psi: null, note: ''}]; table(); paint();

// ---------------------------------------------------------------- runs, notes
const runRow = r => `<tr><td>${esc(SYSN[r.system] || '—')}<br><small style="color:var(--ink2)">${r.tire_l ? fx(r.tire_l, 0) + ' L' : ''}${r.cloud ? ' · cloud' : ''}</small></td><td>${esc(r.log)}<br><small style="color:var(--ink2)">${esc(r.campaign)}${r.date ? ' · ' + esc(r.date) : ''}</small></td><td>${esc(r.unit)}${r.name ? '<br><small style="color:var(--ink2)">' + esc(r.name) + '</small>' : ''}</td>
  <td>${DIRN[r.dir]}</td><td class="r">${fx(r.p0, 1)} → ${fx(r.p1, 1)}</td><td class="r">${mss(r.dur)}</td><td class="r">${fx(r.flow, 1)} s</td><td class="r">${fx(r.rate == null ? null : Math.abs(r.rate), 2)}</td>
  <td class="r">${fx(tOf(r), 1)}</td><td>${esc(r.ended)}</td>`;
$('runsS').textContent = `${D.runs.length} runs used`;
$('runsT').innerHTML = '<tr><th>System</th><th>Log</th><th>Unit</th><th>What</th><th class="r">From → to, PSI</th><th class="r">Took</th><th class="r">Flow</th><th class="r">PSI/min</th><th class="r">Unit °C</th><th>Ended</th><th class="r">Predicted without its log</th></tr>'
  + D.runs.map(r => runRow(r) + `<td class="r">${r.loo != null ? mss(r.loo) : '—'}</td></tr>`).join('');
$('skipS').textContent = `${D.skipped.length} runs left out · ${D.bad.length} files that are not dashboard logs · ${D.quiet} logs with no inflate or deflate`;
$('skipT').innerHTML = '<tr><th>System</th><th>Log</th><th>Unit</th><th>What</th><th class="r">From → to, PSI</th><th class="r">Took</th><th class="r">Flow</th><th class="r">PSI/min</th><th class="r">Unit °C</th><th>Ended</th><th>Why left out</th></tr>'
  + D.skipped.map(r => runRow(r) + `<td style="white-space:normal;min-width:16em">${esc(r.why)}</td></tr>`).join('');
$('badL').innerHTML = D.bad.map(b => `<li>${esc(b.rel)}: ${esc(b.why)}</li>`).join('');
$('notesL').innerHTML = D.notes.map(n => `<li>${esc(n)}</li>`).join('');
const lim = [];
for (const s of SK) for (const d of ['inflate', 'deflate']) {
  const m = RAW[s][d];
  if (!m) lim.push(`${SYSN[s]} ${d}: no runs in the logs, so no prediction.`);
  else if (m.n_runs < 10 || m.n_logs < 3) lim.push(`${SYSN[s]} ${d} stands on ${m.n_runs} runs in ${m.n_logs} logs (${fx(m.span[0], 0)}–${fx(m.span[1], 0)} PSI): more logs will tighten it.`);
}
lim.push('Outside the measured pressures the map is extended: a step there is marked, and its time is a guess.');
lim.push('Rates at one pressure spread from unit to unit and run to run (the tyre, the wheel, how long the compressor has run): the map takes the median, and the leave-one-log-out miss says how much it can be off.');
$('limL').innerHTML = lim.map(x => `<li>${esc(x)}</li>`).join('');

$('quit').onclick = () => post('/api/quit', {}).then(() => { document.body.innerHTML = '<p style="font:18px system-ui;padding:60px;text-align:center">Stopped. You can close this tab.</p>'; });
$('rescan').onclick = () => { $('rescan').disabled = true; $('rescan').textContent = 'Reading logs…';
  post('/api/rescan', {}).then(() => location.reload()).catch(x => { alert('Rescan failed: ' + x.message); $('rescan').disabled = false; $('rescan').textContent = 'Rescan logs'; }); };
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
