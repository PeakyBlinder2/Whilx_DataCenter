"""log_viewer.py - pick a dashboard log and see what happened in it.

    py log_viewer.py                    a file dialog opens in Software/LOGS
    py log_viewer.py "<log.xlsx>"       that log
        --out <page.html>               where the page goes (default: "<log name> view.html" next to the log)
        --no-open                       write the page, don't open it

Reads a web_dashboard log (.xlsx with one sheet per unit, or the dashboard's streaming .csv) and writes
one self-contained HTML page. Chart.js is inlined from dash/vendor/, so the page works with no internet
and can be sent as one file. For every unit it shows the commands, the tire pressure, PSI/min, the unit
temperature, and every inflate and deflate with how long it took.

How the numbers are made: NOTES below (shown on the page under "For engineers").
"""
import argparse
import bisect
import csv
import datetime as dt
import html
import json
import math
import re
import statistics
import sys
import webbrowser
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True            # importing from dash/ must not touch its tracked .pyc files
sys.path.insert(0, str(HERE))
import whilx_paths as wp  # noqa: E402  (the software: dash/ + tools/Algo, here or beside)
SW = wp.SW
wp.software_path()
from replay_source import _parse_xlsx_time_ms, _safe_float  # noqa: E402
import log_loader  # noqa: E402  (its cleaning of the Load-Sense streams: torn rows, dropouts, duplicates)
from egged_algo import Config as AlgoConfig, DipTracker, ImuProcessor, LoadClassifier  # noqa: E402

LOGS = HERE.parent / "LOGS"
CHART_JS = SW / "dash" / "vendor" / "chart.umd.js"

PSI_PER_BAR = 14.5038        # the dashboard sends a target as PSI / 14.5038 + 1.0 (absolute bar)
ATM_BAR = 1.0
Q_PSI = 0.0145               # the pressure sensor's step
MOVE_PSI = 3 * Q_PSI         # an inflate / deflate has started once the pressure moved this far
RATE_WIN_S = 2.5             # PSI/min chart: straight-line fit over +-this ...
RATE_STEP_S = 0.5            # ... every this
PRE_S = 2.0                  # "from" = median pressure in this long before the command
CMD_LINK_S = 10.0            # a command up to this long before the state started belongs to it
NEAR_S = 1.5                 # a STOP / next command this close to the end ended it
SETTLE_S = 10.0              # settle: the pressure this long after the end
SAFETY_S = (300.0, 600.0)    # the dashboard's max inflate time (inflate_safety.py, 300 s before 11.2026)
GAP_S = 5.0                  # a pressure gap longer than this is a gap
PSI_OK = (-2.0, 200.0)       # as tools/Algo/log_loader.py
TEMP_OK = (-40.0, 125.0)
MAX_POINTS = 8000            # per chart line on the page; the analysis uses every sample
HIST_N = 6000                # the Load Algo page's dips: the dashboard's distance history (ls_history) ...
TRIG_MIN_DEPTH_MM = 2.0      # ... a dip at least this deep (dip_views.js) ...
TRIG_HYST_FRAC = 0.25        # ... ends this far back above the trigger level
PERIOD_TOL = 0.2             # a dip-to-dip time this far off its neighbours' is a missed dip or a stop
SNAP_S = 5.0                 # tire shape: one picture of the dips of every this long ...
SNAP_MIN_DIPS = 2            # ... with this many dips at least ...
MAX_SNAPS = 240              # ... and at most this many pictures on the page
STRETCH_GAP_S = 3.0          # dips further apart than this start a new steady stretch ...
STRETCH_MIN_DIPS = 5         # ... which needs this many dips

NOTES = [
    "Time is the laptop clock of the log (time_ms), counted from the log's first row. Commands carry only"
    " this clock, so everything uses it.",
    "A command's target is in absolute bar. The dashboard sends PSI / 14.5038 + 1.0, so the target shown is"
    " (bar − 1.0) × 14.5038 PSI. It is the target the unit was given, so any bias the dashboard adds is in it.",
    "An inflate or deflate is one run of the INF or DEF state (INFLATE / DEFLATE in Load-Sense). It belongs"
    f" to the last inflate / deflate command up to {CMD_LINK_S:g} s before the state started.",
    f"From is the median pressure in the {PRE_S:g} s before the command. The flow starts at the last sample"
    f" still at that pressure before it moved {MOVE_PSI:.3f} PSI (3 sensor steps).",
    "Its time runs from the command to where the pressure stopped moving: the first time an inflate came"
    " within half a sensor step of its highest pressure, a deflate of its lowest. PSI/min is (to − from)"
    " over the flow time.",
    f"Ended: Target reached = the unit reported 'inflate / deflate ended at'; STOP = a STOP command within"
    f" {NEAR_S:g} s of the end; Inflate safety = that STOP came after 5:00 or 10:00 of inflating (the"
    " dashboard's max inflate time); Next command = a new command took over.",
    f"Settle = how far the pressure moved in the {SETTLE_S:g} s after the end (less if the next inflate or"
    " deflate started sooner).",
    f"The PSI/min chart is a straight-line fit of the pressure over {2 * RATE_WIN_S:g} s, every"
    f" {RATE_STEP_S:g} s. The dashboard's own leak rate (leak_rate_psi_min) can be switched on next to it.",
    "In a Load-Sense log every distance row repeats the last pressure; the pressure is taken from the status"
    " rows only, as tools/Algo/log_loader.py does.",
    "Unit temperature is temp_c: the probe inside the unit, not the tire air.",
    "Tire shape (Load-Sense logs only) is the Load Algo page's dip trigger (load_algo_dash.html, dip_views.js),"
    f" run over the whole log: on each history of {HIST_N} distance samples (what the dashboard holds) the free"
    " level is the 90th percentile, and a dip triggers at half the median dip's depth below it. The samples are on"
    " the device clock, cleaned as tools/Algo/log_loader.py does, and put on the log's clock by the fastest"
    " frames' delay.",
    "Dip width = the time between the dip's two half-depth crossings, as a share of the wheel's turn (the time"
    f" from one dip to the next). A dip whose time to the last one is more than {PERIOD_TOL:.0%} off its"
    " neighbours' (a missed dip, a stop) has no width. Depth = free level − the dip's lowest sample.",
    f"The shape: the dips of every {SNAP_S:g} s overlaid at their centres, in degrees of the wheel, averaged. The"
    " closest V (dashed) is the page's V fit: depth d at the centre, straight up to the free level at ±h.",
    f"Steady stretches: dips outside every inflate and deflate, less than {STRETCH_GAP_S:g} s apart,"
    f" {STRETCH_MIN_DIPS} or more of them.",
    "Compare shapes at the same wheel speed. A faster wheel gives the distance stream fewer samples a dip and the"
    " sensor's response smears it: wider and shallower (05.11 OFFROAD, 132 rpm: 73° wide, 6 mm deep at 36 PSI;"
    " 04.11 TIRE SHAPE, 33 rpm: 35°, 19 mm at 35 PSI).",
    "With an IMU in the log, the load algo itself also runs (tools/Algo/egged_algo.py: ImuProcessor →"
    " DipTracker → LoadClassifier, fed as web_dashboard._feed_algo_ls and tools/Algo/run_profiles.py feed"
    " them, default settings). Its verdict is calibrated on the 24.09 bus front wheel (FULL = +1.0° of dip"
    " width); on another tire it reads as the change in dip width since the start, not as a load.",
]


# ============================================================================ reading
def _txt(v):
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def _state(v):
    s = (_txt(v) or "").upper()
    if s.startswith("INF"):
        return "INF"
    if s.startswith("DEF"):
        return "DEF"
    if s == "IDLE":
        return "IDLE"
    if s.startswith("KEEP"):
        return "KEEP"
    return None                     # torn lines ('ID') and empty cells


def _sheets_xlsx(path):
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:
            if ws.title in NON_UNIT_SHEETS:            # the user's notes and shapes, not a unit
                continue
            rows = ws.iter_rows(values_only=True)
            hdr = next(rows, None)
            if hdr:
                yield ws.title, [str(h) if h is not None else "" for h in hdr], rows
    finally:
        wb.close()


def _sheets_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        rd = csv.reader(f)
        hdr = next(rd)
        i = hdr.index("device_id") if "device_id" in hdr else None
        groups = {}
        for row in rd:
            key = (row[i].strip() if i is not None and i < len(row) else "") or "BROADCAST"
            groups.setdefault(key, []).append(row)
    for key, rows in groups.items():
        yield key, hdr, iter(rows)


def read_sheet(name, hdr, rows):
    """One sheet (or one unit of a CSV) -> its samples, commands and RX lines, t in epoch seconds."""
    ix = {h: i for i, h in enumerate(hdr)}

    def col(key):
        i = ix.get(key)
        return (lambda r: r[i] if i < len(r) else None) if i is not None else (lambda r: None)

    g_time, g_dev, g_ts, g_temp, g_psi = map(col, ("time_ms", "device_id", "Device ts (us)", "temp_c", "pressure_psi"))
    g_cmd, g_rx, g_st, g_leak = map(col, ("raw_commands", "rx_status", "system_status", "leak_rate_psi_min"))
    g_speed, g_load, g_dist, g_acc = map(col, ("speed [km/h]", "load [KN]", "Distance Raw (mm)", "IMU ACC X"))
    g_gz = col("IMU GYRO Z")
    g_imu = [col(c) for c in log_loader._IMU_COLS]
    sh = dict(sheet=name, devs={}, P=[], T=[], S=[], C=[], RX=[], L=[], speed=[], load=[],
              imu=[], dist=[], off=[],        # Load-Sense samples [device ms, ...] and wall - device [s]
              line=[],                        # the 20 Hz line's distance with its gyro z: (t, gz, mm)
              rows=0, stamped=0, n_dist=0, n_imu=0, bad_psi=0, bad_temp=0, t_min=math.inf, t_max=-math.inf)
    last_s, t = object(), None
    for r in rows:
        s = g_time(r)
        if s is None or s == "":
            continue
        if s != last_s:                       # Load-Sense batches share one time string
            last_s = s
            ms = _parse_xlsx_time_ms(s)
            t = None if ms is None else ms / 1000.0
        if t is None:
            continue
        sh["rows"] += 1
        sh["t_min"], sh["t_max"] = min(sh["t_min"], t), max(sh["t_max"], t)
        dev = _txt(g_dev(r))
        if dev:
            sh["devs"][dev] = sh["devs"].get(dev, 0) + 1
        stamped = g_ts(r) not in (None, "")
        sh["stamped"] += stamped
        if stamped:
            # A Load-Sense sample row (the rule of log_loader._parse_dash): IMU when all six values
            # are there and the accel is not all zero (no IMU fitted), distance when it is a number.
            ms = _safe_float(g_ts(r))
            if ms is not None:
                sh["off"].append(t - ms / 1000.0)
                v = [_safe_float(g(r)) for g in g_imu]
                if all(x is not None for x in v) and any(x != 0.0 for x in v[:3]):
                    sh["imu"].append([ms] + v)
                dd = _safe_float(g_dist(r))
                if dd is not None:
                    sh["dist"].append([ms, dd])
        else:
            # The unit's 20 Hz line: distance and IMU are one sample there, so the gyro places the
            # distance on the wheel (tire_from_line, the dashboard's live tire shape).
            dd, gz = _safe_float(g_dist(r)), _safe_float(g_gz(r))
            if dd is not None and gz is not None:
                sh["line"].append((t, gz, dd))
        psi, temp = _safe_float(g_psi(r)), _safe_float(g_temp(r))
        if temp is not None:
            if TEMP_OK[0] <= temp <= TEMP_OK[1]:
                sh["T"].append((t, temp))
            else:
                sh["bad_temp"] += 1
        if psi is not None and (temp is not None or not stamped):
            if PSI_OK[0] <= psi <= PSI_OK[1]:
                sh["P"].append((t, psi))
            else:
                sh["bad_psi"] += 1
        c = _txt(g_cmd(r))
        if c:
            sh["C"].append((t, c, dev))
        st = None if c else _state(g_st(r))   # a command row carries a stale state, not a report
        if st:
            sh["S"].append((t, st))
        x = _txt(g_rx(r))
        if x:
            sh["RX"].append((t, x))
        lk = _safe_float(g_leak(r))
        if lk is not None:
            sh["L"].append((t, lk))
        sp, ld = _safe_float(g_speed(r)), _safe_float(g_load(r))
        if sp:
            sh["speed"].append(sp)
        if ld:
            sh["load"].append(ld)
        sh["n_dist"] += g_dist(r) not in (None, "")
        sh["n_imu"] += g_acc(r) not in (None, "")
    return sh


# ============================================================================ the user's notes
# The dashboard asks, when a log stops, what the log was for (dash/log_review.py). The answers live in the log
# itself, in a last sheet named "Notes", so they travel with it; the page shows them at the top and draws the
# time marks on the timeline. Layout:  Name | ..  /  Purpose | ..  /  Important | ..  / (blank) /
# Time (m:ss from log start) | Mark  /  one row per mark.
NOTES_SHEET = "Notes"
SHAPES_SHEET = "Shapes"                # the tire shapes the user marked on the page (save_shapes)
SPEEDS_SHEET = "Speeds"                # the speeds set in the experiment and the IMU's calibration (save_shapes)
NON_UNIT_SHEETS = (NOTES_SHEET, SHAPES_SHEET, SPEEDS_SHEET)
NOTES_FIELDS = (("Name", "name"), ("Type", "type"), ("Tire size", "tire"), ("Purpose", "purpose"),
                ("Important", "important"), ("Campaign", "campaign"), ("Campaign set (UTC)", "campaign_at"),
                ("Tire set (UTC)", "tire_at"))
# Tire set: when the tire was picked (the pop-up, the log viewer: tires.py); the online Data Center keeps the newer
# Campaign: the one the log was assigned to (the pop-up, the log viewer: campaigns.py), blank = its folder's
TEST_TYPES = ("Performance", "Tire shape (Load-Sense)", "Other")   # the pop-up's "what kind of test was this?"
MARKS_HDR = ("Time (m:ss from log start)", "Mark")
UNITS_HDR = ("System ID", "Given name")   # Notes block: a row a unit, its id | the name people gave it (free text)
TIRES_HDR = ("Tire volume [L]", "System")  # ... and two more columns: its tire's volume and its system (perf maps,
                                           # a key of dash/perf_systems.json); blank = not known
UNIT_ROW = "Unit "            # the old Notes rows "Unit 654B30" | "RX-1 654B30" (read, never written again)


def parse_mss(text):
    """'m:ss', 'h:mm:ss' or plain seconds -> seconds from the log start; None when it is not a time."""
    parts = str(text if text is not None else "").strip().split(":")
    if not parts[0] or len(parts) > 3:
        return None
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return None
    if any(n < 0 for n in nums) or any(n >= 60 for n in nums[1:]):
        return None
    s = 0.0
    for n in nums:
        s = s * 60 + n
    return s


def read_log_notes(path):
    """The Notes sheet as {name, purpose, important, marks: [{t, text}]}; None when the log has none."""
    path = Path(path)
    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        return None
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        if NOTES_SHEET not in wb.sheetnames:
            return None
        rows = [tuple(r) for r in wb[NOTES_SHEET].iter_rows(values_only=True)]
    finally:
        wb.close()
    notes = {key: "" for _, key in NOTES_FIELDS}
    notes["marks"], notes["units"], notes["tires"] = [], {}, {}
    labels = dict(NOTES_FIELDS)
    in_marks = in_units = False
    for r in rows:
        a = (_txt(r[0]) if r else None) or ""
        b = (_txt(r[1]) if len(r) > 1 else None) or ""
        if a == MARKS_HDR[0]:
            in_marks, in_units = True, False
        elif a == UNITS_HDR[0]:
            in_units = True
        elif in_units:
            if not a:
                in_units = False
                continue
            if given_name(a, b):
                notes["units"][a] = given_name(a, b)
            vol = _safe_float(r[2]) if len(r) > 2 else None
            syst = (_txt(r[3]) if len(r) > 3 else None) or ""
            if vol or syst:
                notes["tires"][a] = dict(tire_l=vol if vol and vol > 0 else None, perf_system=syst or None)
        elif in_marks:
            t = parse_mss(a)
            if t is not None:
                notes["marks"].append(dict(t=t, text=b))
        elif a in labels:
            notes[labels[a]] = b
        elif a.startswith(UNIT_ROW) and a[len(UNIT_ROW):].strip() and given_name(a[len(UNIT_ROW):].strip(), b):
            notes["units"][a[len(UNIT_ROW):].strip()] = given_name(a[len(UNIT_ROW):].strip(), b)
    notes["marks"].sort(key=lambda m: m["t"])
    return notes


def given_name(dev, name):
    """The name people gave a unit, without its id: the id is a column of its own, so two engineers' names for one
    system still meet on its id. "RX-1 654B30" -> "RX-1"; "654B30" -> ""."""
    name, dev = str(name or "").strip(), str(dev or "").strip()
    if dev:
        name = re.sub(rf"(?i)(?<![0-9a-z]){re.escape(dev)}(?![0-9a-z])", " ", name)
    return re.sub(r"\s{2,}", " ", name).strip(" 	·-_|,;:/()[]")[:60]


def default_unit_name(dev, dash_name=None):
    """A unit's given name when nobody named it in the log: the dashboard's name for it (RX-1, or the name given on
    its card); "" when it has none. Shown with its id: unit_label."""
    return given_name(dev, dash_name)


def unit_label(dev, name=None):
    """How a unit is shown: its given name and its id, "RX-1 · 654B30"; the id alone when it has no name."""
    name = given_name(dev, name)
    return f"{name} · {dev}" if name else str(dev)


def set_unit_names(path, names, only_new=False):
    """Unit names into the log's Notes sheet (xlsx only). only_new: just the units the log has no name for yet
    (the dashboard's defaults at the log's stop). -> True when the sheet was written."""
    if Path(path).suffix.lower() not in (".xlsx", ".xlsm"):
        return False
    notes = read_log_notes(path) or {key: "" for _, key in NOTES_FIELDS}
    units = dict(notes.get("units") or {})
    for dev, name in (names or {}).items():
        name = given_name(dev, name)
        if name and not (only_new and units.get(str(dev))):
            units[str(dev)] = name
    if units == (notes.get("units") or {}):
        return False
    notes["units"] = units
    write_log_notes(path, notes)
    return True


def set_unit_tires(path, tires, only_new=False):
    """Tire volumes and systems into the log's Notes sheet (xlsx only). tires: {unit id: {tire_l, perf_system}}; a
    blank value clears it. only_new: just the units the log has neither for yet (the dashboard's at the log's stop).
    -> True when the sheet was written."""
    if Path(path).suffix.lower() not in (".xlsx", ".xlsm"):
        return False
    notes = read_log_notes(path) or {key: "" for _, key in NOTES_FIELDS}
    old = {k: dict(v) for k, v in (notes.get("tires") or {}).items()}
    new = {k: dict(v) for k, v in old.items()}
    for dev, v in (tires or {}).items():
        dev, v = str(dev), v or {}
        if only_new and (old.get(dev) or {}).get("tire_l"):
            continue
        cur = new.setdefault(dev, dict(tire_l=None, perf_system=None))
        for k in ("tire_l", "perf_system"):
            if k in v and not (only_new and cur.get(k)):
                cur[k] = v[k] if v[k] not in ("", 0) else None
        if not cur.get("tire_l") and not cur.get("perf_system"):
            new.pop(dev)
    if new == old:
        return False
    notes["tires"] = new
    write_log_notes(path, notes)
    return True


def write_log_notes(path, notes):
    """Write (or replace) the Notes sheet as the log's last sheet. notes without "units" / "tires" keep the log's
    unit names / tire volumes and systems."""
    import openpyxl
    if "units" not in notes or "tires" not in notes:
        have = read_log_notes(path) or {}
        notes = dict(notes, units=notes.get("units", have.get("units") or {}),
                     tires=notes.get("tires", have.get("tires") or {}))
    wb = openpyxl.load_workbook(path)
    try:
        if NOTES_SHEET in wb.sheetnames:
            del wb[NOTES_SHEET]
        ws = wb.create_sheet(NOTES_SHEET)
        for label, key in NOTES_FIELDS:
            ws.append([label, notes.get(key) or ""])
        names = {str(dev): given_name(dev, name) for dev, name in (notes.get("units") or {}).items()}
        tires = {str(dev): v or {} for dev, v in (notes.get("tires") or {}).items()}
        devs = sorted(d for d in set(names) | set(tires) if names.get(d) or tires.get(d, {}).get("tire_l")
                      or tires.get(d, {}).get("perf_system"))
        if devs:                                 # the units: id | given name | tire volume | system, a column each
            ws.append([])
            ws.append(list(UNITS_HDR + TIRES_HDR))
            for dev in devs:
                t = tires.get(dev) or {}
                ws.append([dev, names.get(dev) or "", t.get("tire_l") if t.get("tire_l") else "",
                           t.get("perf_system") or ""])
        ws.append([])
        ws.append(list(MARKS_HDR))
        for m in sorted(notes.get("marks") or [], key=lambda m: m["t"]):
            ws.append([mss(m["t"]), m.get("text") or ""])
        ws.column_dimensions["A"].width = 26
        ws.column_dimensions["B"].width = 90
        wb.save(path)
    finally:
        wb.close()


# ============================================================================ the user's tire shapes
# Ranges marked on the page's dip timeline, one tire shape each (save_shapes). The "Shapes" sheet is their one
# source: the page, the record and the tire shape library (tools/TireShape/shapes) are made from it. Per row:
# Unit | From (s) | To (s) | Label | Group, then the shape's numbers for a reader of the sheet.
SHAPES_HDR = ("Unit", "From (s from log start)", "To (s)", "Label", "Group",
              "rpm", "PSI", "Depth (mm)", "Width at half depth (deg)", "Width 10 mm down (deg)", "Turns kept",
              "Shape noise (mm, turn to turn)")


def read_log_shapes(path):
    """The Shapes sheet -> {unit id: [{a, b, label, g}]}; {} when the log has none."""
    path = Path(path)
    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        return {}
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        if SHAPES_SHEET not in wb.sheetnames:
            return {}
        rows = [tuple(r) for r in wb[SHAPES_SHEET].iter_rows(values_only=True)]
    finally:
        wb.close()
    out = {}
    for r_ in rows[1:]:
        if not r_ or r_[0] in (None, ""):
            continue
        a, b = _safe_float(r_[1]), _safe_float(r_[2])
        if a is None or b is None or b <= a:
            continue
        g = _safe_float(r_[4]) if len(r_) > 4 else None
        out.setdefault(str(r_[0]).strip(), []).append(
            dict(a=a, b=b, label=(_txt(r_[3]) if len(r_) > 3 else None) or "", g=int(g) if g in (1, 2) else 0))
    return out


def write_log_shapes(path, rows):
    """Write (or replace) the Shapes sheet. rows: [(unit, shape dict with its numbers)]; none -> the sheet goes."""
    import openpyxl
    wb = openpyxl.load_workbook(path)
    try:
        if SHAPES_SHEET in wb.sheetnames:
            del wb[SHAPES_SHEET]
        if rows:
            ws = wb.create_sheet(SHAPES_SHEET)
            ws.append(list(SHAPES_HDR))
            for unit, s in rows:
                ws.append([unit, s["a"], s["b"], s.get("label") or "", s.get("g") or 0, s.get("rpm"), s.get("psi"),
                           s.get("depth"), s.get("w50"), s.get("w10"), s.get("kept"), s.get("noise_mm")])
            for col, w in zip("ABCDEFGHIJK", (10, 22, 10, 28, 8, 8, 8, 11, 24, 22, 11)):
                ws.column_dimensions[col].width = w
        wb.save(path)
    finally:
        wb.close()


# The speeds the user set in the experiment (the page's speed schedule) and the rolling radius that makes the IMU's
# speed agree with them (the page's live calibration). Per row: Unit | From (s) | To (s) | Set (km/h) | IMU (km/h)
# | Rolling radius (m); the radius is the unit's, on every row of it (or on a row with no step when there are none).
SPEEDS_HDR = ("Unit", "From (s from log start)", "To (s)", "Set speed (km/h)", "IMU speed (km/h)", "Rolling radius (m)")


def read_log_speeds(path):
    """The Speeds sheet -> {unit id: {steps: [{a, b, kmh}], r_m}}; {} when the log has none."""
    path = Path(path)
    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        return {}
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        if SPEEDS_SHEET not in wb.sheetnames:
            return {}
        rows = [tuple(r) for r in wb[SPEEDS_SHEET].iter_rows(values_only=True)]
    finally:
        wb.close()
    out = {}
    for r_ in rows[1:]:
        if not r_ or r_[0] in (None, ""):
            continue
        u = out.setdefault(str(r_[0]).strip(), dict(steps=[], r_m=None))
        rm = _safe_float(r_[5]) if len(r_) > 5 else None
        if rm and 0.05 < rm < 2.0:
            u["r_m"] = rm
        a, b, v = (_safe_float(r_[i]) if len(r_) > i else None for i in (1, 2, 3))
        if a is not None and b is not None and v is not None and b > a:
            u["steps"].append(dict(a=a, b=b, kmh=v))
    return out


def write_log_speeds(path, speeds):
    """Write (or replace) the Speeds sheet from {unit id: {steps: [{a, b, kmh, imu}], r_m}}; empty -> it goes."""
    import openpyxl
    wb = openpyxl.load_workbook(path)
    try:
        if SPEEDS_SHEET in wb.sheetnames:
            del wb[SPEEDS_SHEET]
        rows = []
        for unit, sp in (speeds or {}).items():
            steps, rm = sp.get("steps") or [], sp.get("r_m")
            rows += [[unit, x["a"], x["b"], x["kmh"], x.get("imu"), rm] for x in steps]
            if not steps and rm:
                rows.append([unit, None, None, None, None, rm])
        if rows:
            ws = wb.create_sheet(SPEEDS_SHEET)
            ws.append(list(SPEEDS_HDR))
            for row in rows:
                ws.append(row)
            for col, w in zip("ABCDEF", (10, 22, 10, 16, 16, 18)):
                ws.column_dimensions[col].width = w
        wb.save(path)
    finally:
        wb.close()


def speed_steps(V, steps, r_m, settle_s=3.0):
    """Each set speed against the IMU's: the median |gyro z| over the step (its first settle_s left out: the wheel is
    still getting there) as km/h at r_m. V: [(t, |gz| deg/s)]."""
    out = []
    for x in steps:
        g = [w for t, w in V if x["a"] + settle_s <= t <= x["b"]]
        imu = kmh(float(np.median(g)), r_m) if g else None
        out.append(dict(a=x["a"], b=x["b"], kmh=x["kmh"], imu=r(imu, 2),
                        err_pct=r((imu - x["kmh"]) / x["kmh"] * 100.0, 1) if (imu is not None and x["kmh"]) else None))
    return out


def _tool_shape():
    """tire_shape.py at the repo root (the tire shape tool: turns, turn_table, range_result, GRID, the TS engine).
    dash/ is first on the path here and has a tire_shape.py of its own (_live_shape), so the root is asked for."""
    mod = sys.modules.get("tire_shape")
    if mod is None or not hasattr(mod, "turn_table"):
        sys.modules.pop("tire_shape", None)
        sys.path.insert(0, str(HERE))
        try:
            import tire_shape as mod
        finally:
            sys.path.remove(str(HERE))
    return mod


def shape_numbers(T, s):
    """One marked range's shape over a turn table, the tire shape tool's way (range_result); the library's fields."""
    ts = _tool_shape()
    res = ts.range_result(T, s["a"], s["b"])
    N = res["nums"]
    r2 = lambda v: None if v is None else round(float(v), 2)  # noqa: E731
    mean, sd = mean_shape(T, res["kept"])
    sds = [v for v in sd if v is not None]
    return dict(a=s["a"], b=s["b"], label=s.get("label") or "", g=s.get("g") or 0, kept=len(res["kept"]),
                n_in=res["n_in"], rpm=r2(N["rpm"]["m"]), psi=r2(N["psi"]["m"]), depth=r2(N["depth"]["m"]),
                w50=r2(N["r50"]["m"]), w5=r2(N["a5"]["m"]), w10=r2(N["a10"]["m"]), w15=r2(N["a15"]["m"]),
                noise_mm=r2(math.sqrt(sum(v * v for v in sds) / len(sds))) if sds else None,
                mean=[r2(v) for v in mean], sd=[r2(v) for v in sd], med=[r2(v) for v in res["med"]])


def shape_predictions(units, first_t):
    """Each saved shape's whole dip as the Tire dip prediction (tire_predict.py) writes it: the closest complete
    shape of the tire shape library, its K wheel-turn harmonics (sines), fitted on the angles this shape saw -
    never this log's own copy in the library. Adds "pred" (curve on GRID, mm from the free level; depth, widths,
    miss, the donor) to each saved shape, None when the shape was seen too little."""
    if not any(u["tire"].get("saved") for u in units):
        return
    try:
        ts = _tool_shape()                       # the root tire_shape first: tire_predict imports it by name
        import tire_profiles as tp
        import tire_predict as tpr
        libs, prm = tp.libraries(), tpr.params()
    except Exception as e:  # noqa: BLE001  (the shapes go on without a prediction)
        print(f"no tire dip prediction: {type(e).__name__}: {e}", file=sys.stderr)
        return
    first = dt.datetime.fromtimestamp(first_t)
    for u in units:
        S, T = u["tire"].get("saved") or [], u["tire"].get("T")
        if not S or not T:
            continue
        cid = f"{first:%y%m%d_%H%M%S}_{u['id'].lower()}"          # this log's card in the library (save_shapes)
        try:
            res = [ts.range_result(T, x["a"], x["b"]) for x in S]
            preds = tpr.page_predictions(libs, cid, S, res, prm)
        except Exception as e:  # noqa: BLE001
            print(f"no tire dip prediction for {u['id']}: {type(e).__name__}: {e}", file=sys.stderr)
            continue
        for x, p_ in zip(S, preds):
            x["pred"] = None if not p_ else dict(
                {k: p_.get(k) for k in ("curve", "depth", "w50", "w10", "miss", "spread", "whole", "far_rpm")},
                donor={k: p_["donor"].get(k) for k in ("label", "log", "campaign", "rpm")}, K=prm["K"])


def mean_shape(T, kept):
    """A marked range's average shape: per angle of GRID the mean of its kept turns (mm below the free level) and
    their spread (SD), where enough turns reach that angle (the tool's rule: 3, and MIN_SHARE of the kept turns).
    The page draws the same (meanShape). The noise of the shape = the RMS of the SD over the angles."""
    ts = _tool_shape()
    need = max(3, math.ceil(ts.MIN_SHARE * len(kept)))
    mean, sd = [], []
    for j in range(len(ts.GRID)):
        v = [T["prof"][k][j] / 100.0 for k in kept if T["prof"][k][j] is not None]
        if len(v) < need:
            mean.append(None); sd.append(None)
            continue
        m = sum(v) / len(v)
        mean.append(m)
        sd.append(math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1)))
    return mean, sd


def read_log(path):
    path = Path(path)
    sheets = _sheets_xlsx(path) if path.suffix.lower() in (".xlsx", ".xlsm") else _sheets_csv(path)
    out = []
    for name, hdr, rows in sheets:
        if "time_ms" not in hdr or "pressure_psi" not in hdr:
            raise SystemExit(f"{path.name}: sheet '{name}' is not a dashboard log (no time_ms / pressure_psi column)")
        print(f"  reading {name} ...", flush=True)
        out.append(read_sheet(name, hdr, rows))
    return out


# ============================================================================ commands
def parse_cmd(text):
    """'CMD: @6553F4:INF(0,3.424)' -> kind, device, plain words, short chart label, target PSI."""
    s = text[4:].strip() if text.upper().startswith("CMD:") else text.strip()
    if s.upper().startswith("PROGRAM:"):
        return dict(kind="PROGRAM", dev=None, words="Program: " + s[8:].strip(), short=None, target=None, raw=s)
    m = re.match(r"^@([^:()]+):(.*)$", s)
    dev, body = (m.group(1).strip(), m.group(2).strip()) if m else (None, s)
    name = body.split("(", 1)[0].strip().upper()
    args = []
    if "(" in body:
        args = [float(a) for a in re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", body.split("(", 1)[1])]
    to_psi = lambda bar: (bar - ATM_BAR) * PSI_PER_BAR
    out = dict(kind="OTHER", dev=dev, words=body, short=body[:14], target=None, raw=s)
    if name in ("INF", "DEF"):
        verb = "Inflate" if name == "INF" else "Deflate"
        ms, bar = (args + [0.0, 0.0])[:2] if len(args) != 1 else ((0.0, args[0]) if args[0] < 20 else (args[0], 0.0))
        out.update(kind=name, short=name)
        if bar > 0:
            out.update(target=round(to_psi(bar), 2), words=f"{verb} to {to_psi(bar):.1f} PSI",
                       short=f"{name} {to_psi(bar):.1f}")
        elif ms > 0:
            out.update(words=f"{verb} for {ms / 1000:g} s", short=f"{name} {ms / 1000:g}s")
        else:
            out["words"] = verb
    elif name == "STOP":
        out.update(kind="STOP", words="Stop", short="STOP")
    elif name == "KEEP" and args:
        out.update(kind="KEEP", target=round(to_psi(args[0]), 2), words=f"Keep at {to_psi(args[0]):.1f} PSI",
                   short=f"KEEP {to_psi(args[0]):.1f}")
    return out


# ============================================================================ analysis
def r(x, d=2):
    return None if x is None or not math.isfinite(float(x)) else round(float(x), d)


def mss(s):
    s = int(round(s))
    h, m, sec = s // 3600, s % 3600 // 60, s % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def rate_series(t, p):
    """[(t, PSI/min)]: a straight-line fit of the pressure over +-RATE_WIN_S, every RATE_STEP_S."""
    out = []
    if len(t) < 4:
        return out
    for g in np.arange(math.ceil(t[0] / RATE_STEP_S) * RATE_STEP_S, t[-1] + 1e-9, RATE_STEP_S):
        lo, hi = np.searchsorted(t, g - RATE_WIN_S, "left"), np.searchsorted(t, g + RATE_WIN_S, "right")
        if hi - lo < 4 or t[hi - 1] - t[lo] < RATE_WIN_S:
            continue
        st, sp = t[lo:hi] - t[lo:hi].mean(), p[lo:hi]
        den = (st * st).sum()
        if den > 0:
            out.append((float(g), float((st * (sp - sp.mean())).sum() / den * 60.0)))
    return out


# ============================================================================ the rate at each pressure (performance)
# perf_tool.py builds each system's map from these; the page compares every run with that map (perf_compare).
PERF_KIND = {"INF": "inflate", "DEF": "deflate"}
PERF_WIN = {"inflate": 6.0, "deflate": 1.0}    # s: the rate at a pressure = a straight-line fit over this long ...
PERF_STEP = {"inflate": 1.0, "deflate": 0.25}  # ... every this long, inside the run's flow
PERF_MIN_SAMPLES = 5                           # pressure samples a fit needs (2 Hz Load-Sense: no deflate rates)
PERF_MIN_PSI = 3.0           # PSI gauge: an inflate / deflate at about 0 PSI (no tire on the unit, open air) is ignored
                             # by the performance maps (Yuval 25.11), and so is any rate below this pressure
RATES_JSON = wp.data_dir("Perf") / "rates.json"   # the Data Center's maps (or the pulled copy)


def local_rates(tP, pP, tT, vT, s):
    """The rate at each pressure inside one run: [[PSI, unit °C, PSI/min]], a straight-line fit of the pressure over
    PERF_WIN s every PERF_STEP s between the flow start and its end; + is the run's own direction."""
    d = PERF_KIND.get(s.get("kind"))
    if d is None or s.get("t_flow") is None or s.get("t_end") is None:
        return []
    win, step, sgn = PERF_WIN[d], PERF_STEP[d], 1.0 if d == "inflate" else -1.0
    i0, i1 = np.searchsorted(tP, s["t_flow"], "left"), np.searchsorted(tP, s["t_end"], "right")
    t, p = tP[i0:i1], pP[i0:i1]
    out = []
    for g in np.arange(s["t_flow"] + win / 2, s["t_end"] - win / 2 + 1e-9, step):
        lo, hi = np.searchsorted(t, g - win / 2, "left"), np.searchsorted(t, g + win / 2, "right")
        if hi - lo < PERF_MIN_SAMPLES:
            continue
        st, sp = t[lo:hi] - t[lo:hi].mean(), p[lo:hi]
        den = float((st * st).sum())
        if den <= 0:
            continue
        if sp.mean() < PERF_MIN_PSI:              # about 0 PSI: not a tire's rate
            continue
        temp = r(np.interp(g, tT, vT), 1) if len(tT) else None
        out.append([r(sp.mean(), 3), temp, r(sgn * float((st * (sp - sp.mean())).sum()) / den * 60.0, 3)])
    return out


CURVE_STEP = 0.5             # PSI: a run's curve says when it passed every this many PSI ...
CURVE_SMOOTH_S = 1.0         # ... from its pressure smoothed over this long (a rolling median), made one-way;
                             # a short run over an eighth of its flow (a 3 s deflate at 2 Hz keeps both its ends)


def run_curve(tP, pP, s):
    """When one run passed each pressure: [[PSI, s from the flow start], ...] at every CURVE_STEP PSI level, plus its
    first and last point. The pressure from the flow start to its end is smoothed (rolling median, CURVE_SMOOTH_S)
    and made one-way (an inflate's running max, a deflate's running min), so noise never puts a level back. The
    Data Center reads any part of the run off it (e.g. 110 -> 100 PSI inside a 120 -> 90 PSI deflate)."""
    d = PERF_KIND.get(s.get("kind"))
    if d is None or s.get("t_flow") is None or s.get("t_end") is None or s["t_end"] - s["t_flow"] <= 0:
        return []
    if max(s.get("p0") or 0.0, s.get("p1") or 0.0) < PERF_MIN_PSI:
        return []
    i0, i1 = np.searchsorted(tP, s["t_flow"], "left"), np.searchsorted(tP, s["t_end"], "right")
    t, p = tP[i0:i1], pP[i0:i1]
    if len(t) < 2:
        return []
    h = min(CURVE_SMOOTH_S, (s["t_end"] - s["t_flow"]) / 8.0) / 2
    lo, hi = np.searchsorted(t, t - h, "left"), np.searchsorted(t, t + h, "right")
    sm = np.array([np.median(p[a:b]) for a, b in zip(lo, hi)])
    up = d == "inflate"
    env = np.maximum.accumulate(sm) if up else np.minimum.accumulate(sm)
    t_rel = t - s["t_flow"]
    out = [[r(env[0], 2), 0.0]]
    if up:
        levels = np.arange(math.floor(env[0] / CURVE_STEP) * CURVE_STEP + CURVE_STEP, env[-1] + 1e-9, CURVE_STEP)
    else:
        levels = np.arange(math.ceil(env[0] / CURVE_STEP) * CURVE_STEP - CURVE_STEP, env[-1] - 1e-9, -CURVE_STEP)
    for L in levels:
        i = int(np.argmax(env >= L - 1e-9)) if up else int(np.argmax(env <= L + 1e-9))
        if i == 0:
            tc = 0.0
        else:
            a, b = env[i - 1], env[i]
            tc = t_rel[i - 1] + (t_rel[i] - t_rel[i - 1]) * ((L - a) / (b - a) if b != a else 1.0)
        out.append([r(float(L), 2), r(float(tc), 1)])
    if out[-1][0] != r(env[-1], 2):
        out.append([r(env[-1], 2), r(float(t_rel[-1]), 1)])
    return out


def rate_at(m, p, temp=None):
    """A map's rate (+ = its own direction) at pressure p and unit temperature temp (None: the runs' median):
    straight between the knots; past them, from the edge knot with the slope b_out. In the map's own unit
    (perf_tool: PSI*L/min; divide by the tire volume for PSI/min)."""
    kp, kr = m["kp"], m["kr"]
    if p < kp[0]:
        v = kr[0] + m["b_out"] * (p - kp[0])
    elif p > kp[-1]:
        v = kr[-1] + m["b_out"] * (p - kp[-1])
    else:
        v = float(np.interp(p, kp, kr))
    if temp is not None and m["c"]:
        v += m["c"] * (temp - m["t_ref"])
    return v


def _perf_maps():
    try:
        return json.loads(RATES_JSON.read_text(encoding="utf-8")).get("systems") or {}
    except (OSError, ValueError):
        return {}


def perf_compare(u, maps=None):
    """Each run of a unit against its system's map as perf_tool has it now (built before this log is added):
    q["map"] = {exp: the map's PSI/min for this tire over the run's pressures, vs: the run's median % off it}, or
    {why}. Needs the unit's tire volume and system (the log's Notes)."""
    maps = _perf_maps() if maps is None else maps
    L, key = u.get("tire_l"), u.get("perf_system")
    for q in u["seqs"]:
        d = PERF_KIND.get(q["kind"])
        if d is None:
            continue
        m = ((maps.get(key) or {}).get(d)) if key else None
        if max(q.get("p0") or 0.0, q.get("p1") or 0.0) < PERF_MIN_PSI:
            q["map"] = dict(why=f"around 0 PSI: ignored by the performance maps")
        elif not L or not key:
            q["map"] = dict(why="no tire volume or system for this unit")
        elif not m:
            q["map"] = dict(why=f"no {d} map for this system yet")
        else:
            lo, hi = m["span"]
            exp, vs = [], []
            for P, T, R in q.get("pts") or []:
                e = rate_at(m, P, T) / L
                if e > 0:
                    exp.append(e)
                    if lo - 0.5 <= P <= hi + 0.5:
                        vs.append((R - e) / e * 100.0)
            q["map"] = (dict(exp=r(statistics.median(exp), 2), vs=r(statistics.median(vs), 1) if vs else None,
                             outside=not vs) if exp else dict(why="no rate inside this run"))


def thin(pts, step):
    """Every step seconds one point, and a break (None) across a gap - for the page only."""
    out, last = [], None
    for t, v in pts:
        if last is not None and t - last < step - 1e-6:
            continue
        if last is not None and t - last > max(GAP_S, 4 * step):
            out.append([r((t + last) / 2, 2), None])
        out.append([r(t, 2), r(v, 3)])
        last = t
    return out


def sequences(tP, pP, S, cmds, rx, tT, vT):
    runs = []
    for t, st in S:
        if runs and runs[-1]["st"] == st:
            runs[-1]["t1"] = t
            runs[-1]["n"] += 1
        else:
            runs.append(dict(st=st, t0=t, t1=t, n=1))
    for i, run in enumerate(runs):
        run["te"] = runs[i + 1]["t0"] if i + 1 < len(runs) else run["t1"]
    act = [c for c in cmds if c["kind"] in ("INF", "DEF")]
    stops = [c["t"] for c in cmds if c["kind"] == "STOP"]
    ended_rx = [(t, x.lower()) for t, x in rx if "ended at" in x.lower()]

    def temp_at(t):
        if not tT:
            return None
        i = bisect.bisect_right(tT, t) - 1
        return vT[max(i, 0)]

    active = [run for run in runs if run["st"] in ("INF", "DEF")]
    used, out = set(), []
    for k, run in enumerate(active):
        up = run["st"] == "INF"
        cand = [j for j, c in enumerate(act) if c["kind"] == run["st"] and j not in used
                and run["t0"] - CMD_LINK_S <= c["t"] <= run["t0"] + 1.0]
        cmd = act[cand[-1]] if cand else None
        if cmd is None and run["n"] < 2 and run["te"] - run["t0"] < 0.5:
            continue                                       # a single stray state row
        begin = min(cmd["t"], run["t0"]) if cmd else run["t0"]
        sel = (tP >= begin) & (tP <= run["te"])
        ts, ps = tP[sel], pP[sel]
        pre = pP[(tP >= begin - PRE_S) & (tP < begin)]
        if len(ts) < 2:
            continue
        if cmd:
            used.update(cand)
        p0 = float(np.median(pre)) if len(pre) else float(np.median(ps[:5]))
        d = (ps - p0) if up else (p0 - ps)
        moved = np.nonzero(d >= MOVE_PSI)[0]
        t_flow = None
        if len(moved):
            calm = np.nonzero(d[:moved[0]] <= 0.5 * Q_PSI)[0]
            i_flow = int(calm[-1]) if len(calm) else 0
            i_end = i_flow + int(np.nonzero(d[i_flow:] >= d.max() - 0.5 * Q_PSI)[0][0])
            t_flow, t_end, p1 = float(ts[i_flow]), float(ts[i_end]), float(ps[i_end])
        else:
            t_end, p1 = float(ts[-1]), float(ps[-1])
        flow = t_end - t_flow if t_flow is not None else None
        state_s = run["te"] - run["t0"]

        # how it ended
        if any(begin <= t <= run["te"] + 3.0 and ("inflate" if up else "deflate") in x for t, x in ended_rx):
            ended = "Target reached"
        elif any(t_end - NEAR_S <= t <= run["te"] + NEAR_S for t in stops):
            ended = (f"Inflate safety ({mss(next(s for s in SAFETY_S if abs(state_s - s) < 3))})"
                     if up and any(abs(state_s - s) < 3 for s in SAFETY_S) else "STOP")
        elif any(t_end - NEAR_S <= c["t"] <= run["te"] + NEAR_S and c is not cmd for c in act):
            ended = "Next command"
        else:
            ended = "State ended"

        # settle: the pressure after the end, until the next inflate / deflate
        nxt = active[k + 1]["t0"] if k + 1 < len(active) else math.inf
        nxt_cmd = [c["t"] for c in act if run["te"] < c["t"] < nxt]
        w_end = min(run["te"] + SETTLE_S, nxt, *(nxt_cmd or [math.inf]))
        post = (tP > run["te"]) & (tP <= w_end)
        settle = None
        if w_end - run["te"] >= 3.0 and post.sum() >= 3:
            last = pP[post & (tP >= w_end - 1.0)]
            last = last if len(last) else pP[post][-2:]
            settle = [r(float(np.median(last)) - p1, 3), r(w_end - run["te"], 1)]

        target = cmd["target"] if cmd else None
        out.append(dict(
            kind=run["st"], band0=r(begin), ts=r(run["t0"]), te=r(run["te"]), t_cmd=r(cmd["t"]) if cmd else None,
            t_flow=r(t_flow), t_end=r(t_end), p0=r(p0, 3), p1=r(p1, 3), target=target,
            err=r(p1 - target, 3) if target is not None else None,
            dur=r(t_end - begin, 1), flow=r(flow, 1), state_s=r(state_s, 1),
            resp=r(t_flow - cmd["t"], 2) if cmd and t_flow is not None else None,
            rate=r((p1 - p0) / flow * 60.0, 2) if flow and flow > 0 else None,
            settle=settle, T0=r(temp_at(begin), 1), T1=r(temp_at(t_end), 1), ended=ended,
            cmd=cmd["words"] if cmd else None,
            resent=sum(1 for c in act if c["kind"] == run["st"] and begin + 0.5 < c["t"] < run["te"])))
    for i, s in enumerate(out):
        s["n"] = i + 1
    return out


def _scan(t, d, thr, free):
    """load_algo_dash.html / dip_views.js scan(): a dip falls through thr and ends once the signal
    is back above thr + 2 * TRIG_HYST_FRAC * (free - thr); only dips with a rising crossing count.
    -> [(t_fall, t_rise, min, t_min, i_in, i_out)]"""
    ex = thr + TRIG_HYST_FRAC * (free - thr) * 2
    falls = np.nonzero((d[:-1] >= thr) & (d[1:] < thr))[0] + 1
    rises = np.nonzero((d[:-1] < thr) & (d[1:] >= thr))[0] + 1
    exits = np.nonzero(d > ex)[0]

    def cross(a, b):
        return t[b] if d[a] == d[b] else t[a] + (thr - d[a]) / (d[b] - d[a]) * (t[b] - t[a])
    out, nxt = [], 0
    for i in falls:
        if i < nxt:
            continue
        k = np.searchsorted(exits, i, "right")
        if k >= len(exits):
            break                                   # the last dip is not complete
        io = int(exits[k])
        nxt = io + 1
        kr = np.searchsorted(rises, io, "right") - 1
        if kr < 0 or rises[kr] <= i:
            continue
        j = i + int(np.argmin(d[i:io]))
        out.append((cross(i - 1, i), cross(rises[kr] - 1, rises[kr]), float(d[j]), float(t[j]), int(i), io))
    return out


def _find_dips(t, d):
    """load_algo_dash.html findDips() on one history: free = 90th percentile, trigger halfway to
    the 2nd; then again at half the median dip's depth, so the widths are true half-depth widths."""
    if len(d) < 20:
        return None, None, []
    srt = np.sort(d)
    free, low = float(srt[int(len(srt) * 0.90)]), float(srt[int(len(srt) * 0.02)])
    if free - low < TRIG_MIN_DEPTH_MM:
        return free, None, []
    thr = free - 0.5 * (free - low)
    dips = _scan(t, d, thr, free)
    if dips:
        bottom = sorted(x[2] for x in dips)[len(dips) // 2]
        if free - bottom >= TRIG_MIN_DEPTH_MM:
            thr = free - 0.5 * (free - bottom)
            dips = _scan(t, d, thr, free)
    return free, thr, dips


def _closest_v(x, y, w):
    """dip_views.js closestV() on a dip shape: depth d at the centre c, straight down from the free
    level at c +- h, least squares. x [deg from the dip's centre], y [mm below the free level]."""
    if len(x) < 5 or w <= 0:
        return None
    c = (np.arange(-40, 41) * w / 40.0)[:, None, None]            # centre within +-1 width
    h = (3.0 * w * np.arange(1, 61) / 60.0)[None, :, None]
    v = np.maximum(0.0, 1.0 - np.abs(x[None, None, :] - c) / h)
    vv = (v * v).sum(-1)
    dd = np.where(vv > 0, (v * y).sum(-1) / np.where(vv > 0, vv, 1.0), 0.0)
    rms = np.sqrt(((y - dd[..., None] * v) ** 2).mean(-1))
    rms[vv <= 0] = np.inf
    ic, ih = np.unravel_index(np.argmin(rms), rms.shape)
    return dict(c=r(c[ic, 0, 0], 2), h=r(h[0, ih, 0], 2), d=r(dd[ic, ih], 2), rms=r(rms[ic, ih], 2))


def dips_from_distance(t, d):
    """Every dip of the log, as the Load Algo page finds them live: on the history it holds (the
    dashboard's ls_history, the last HIST_N distance samples). Windows of HIST_N samples, half a
    window apart; each keeps the dips that fall in its middle half."""
    n, H = len(d), HIST_N // 2
    found, s = [], 0
    while True:
        e = min(n, s + HIST_N)
        free, thr, dips = _find_dips(t[s:e], d[s:e])
        lo = 0 if s == 0 else s + H // 2
        hi = n if e >= n else s + H + H // 2
        for tf, tr, mn, tm, i, io in dips:
            if lo <= s + i < hi:
                found.append(dict(tf=tf, tr=tr, min=mn, tmin=tm, free=free, thr=thr))
        if e >= n:
            break
        s += H
    # The wheel's period from one dip to the next; a missed or extra dip (or a stop) is not a period.
    tf = np.array([x["tf"] for x in found])
    per = np.diff(tf, prepend=np.nan)
    for k, x in enumerate(found):
        near = per[max(1, k - 5):k + 6]
        near = near[np.isfinite(near)]
        p = per[k]
        ok = len(near) >= 3 and np.isfinite(p) and abs(p - np.median(near)) <= PERIOD_TOL * np.median(near)
        x["period"] = float(p) if ok else None
        x["w_s"] = x["tr"] - x["tf"]
        x["w_deg"] = x["w_s"] / p * 360.0 if ok else None
        x["depth"] = x["free"] - x["min"]
        x["t"] = 0.5 * (x["tf"] + x["tr"])          # the dip's centre between its two crossings
    return found


def _shape(dips, t, d):
    """One picture of the tire's shape: the dips overlaid at their centres, in degrees of the wheel
    (each by its own period), averaged per bin; the closest V fitted to it."""
    wm = float(np.median([x["w_deg"] for x in dips]))
    span = 1.5 * wm
    xs, ys = [], []
    for x in dips:
        half = span / 360.0 * x["period"]
        a, b = np.searchsorted(t, x["t"] - half), np.searchsorted(t, x["t"] + half, "right")
        xs.append((t[a:b] - x["t"]) / x["period"] * 360.0)
        ys.append(d[a:b])
    xs, ys = np.concatenate(xs), np.concatenate(ys)
    step = max(0.25, 2 * span / 80)
    nb = int(math.ceil(2 * span / step))
    b = np.floor((xs + span) / step).astype(int)
    ok = (b >= 0) & (b < nb)
    cnt = np.bincount(b[ok], minlength=nb)
    sm = np.bincount(b[ok], ys[ok], nb)
    used = cnt > 0
    centre = -span + (np.arange(nb) + 0.5) * step
    free = float(np.median([x["free"] for x in dips]))
    mean = sm[used] / cnt[used]
    return dict(x=[r(v, 2) for v in centre[used]], mm=[r(v, 2) for v in mean], free=r(free, 2), n=len(dips),
                w=r(wm, 2), depth=r(float(np.median([x["depth"] for x in dips])), 2),
                rpm=r(60.0 / float(np.median([x["period"] for x in dips])), 0),
                v=_closest_v(centre[used], free - mean, wm))


def imu_load_algo(imu, dist, psi, temp):
    """With an IMU: the dashboard's load algo blocks (tools/Algo/egged_algo.py), fed as
    web_dashboard._feed_algo_ls feeds them live and tools/Algo/run_profiles.py a recorded log."""
    cfg = AlgoConfig()
    imu_p, dips, clf = ImuProcessor(cfg), DipTracker(cfg), LoadClassifier(cfg)
    t = np.concatenate([imu[:, 0], dist[:, 0]])
    kind = np.concatenate([np.zeros(len(imu), int), np.ones(len(dist), int)])
    idx = np.concatenate([np.arange(len(imu)), np.arange(len(dist))])
    for j in np.lexsort((kind, t)):                 # time order, IMU first at equal times
        tj, i = float(t[j]), idx[j]
        if kind[j] == 0:
            imu_p.update(tj, *imu[i, 1:])
            continue
        if imu_p.t is None:
            continue
        lag = tj - imu_p.t
        theta = math.degrees(imu_p.theta + math.radians(imu_p.omega_dps) * lag)
        ctx = dict(yaw_dps=imu_p.yaw_dps if imu_p.yaw_valid else math.nan, a_long_g=imu_p.a_long_g,
                   v_kmh=imu_p.v_kmh, psi=float(psi[i]), temp=float(temp[i]))
        rev = dips.update(tj, float(dist[i, 1]), theta, imu_p.omega_dps,
                          imu_p.angle_valid and lag <= cfg.imu_gap_s, ctx)
        if rev is not None:
            clf.update(rev)
    revs = dips.revs
    use = [x for x in revs if x["usable"]]
    rejects = {}
    for x in revs:
        for why in (x.get("reject_reason") or "").split(","):
            if why:
                rejects[why] = rejects.get(why, 0) + 1

    def med(k):
        v = [x[k] for x in use if math.isfinite(x[k])]
        return r(float(np.median(v)), 2) if v else None
    return dict(revs=len(revs), usable=len(use), accepted=sum(bool(x.get("accepted")) for x in revs),
                levels=[int(L) for L in cfg.levels_mm], w=[med(f"w{int(L)}") for L in cfg.levels_mm],
                state=clf.state, level=clf.level, delta=r(clf.delta, 2), confidence=clf.confidence,
                pct=clf.confidence_pct, full=cfg.full_delta_deg,
                rejects=sorted(([k, n] for k, n in rejects.items()), key=lambda x: -x[1]))


def tire_analysis(sh, t0, tP, pP, tT, vT, seqs):
    """The tire's shape from whatever distance the log has: the Load-Sense stream first (the Load Algo
    page's way, with the load algo's verdict when there is an IMU); when that gives no dip, the unit's
    20 Hz line, the way the dashboard's live tire shape builds it (tire_from_line). Not bound to a
    mode: a shape is found wherever the distance shows one. {ok: False, why} when neither can."""
    ls = _tire_ls(sh, t0, tP, pP, tT, vT, seqs)
    if ls["ok"] and ls["good"]:
        return ls
    line = tire_from_line(sh, t0, tP, pP, tT, vT, seqs)
    if line["ok"]:
        return line
    return ls if ls["ok"] else line


# The 20 Hz line's shape (tire_from_line): a picture every SNAP_S, once the live shape is this far built
LINE_MIN_PROGRESS = 0.5
LINE_MIN_PICS = 3            # a steady stretch on the 20 Hz line: this many pictures at least
LINE_TURN_S = 2.0            # the 20 Hz line's turn table (the marked shapes' engine): one folded turn this often


def _half_width(x, mm, free, depth):
    """Width at half the dip's depth [deg] on one revolution of a folded shape: from its deepest
    point out to where it comes back up past free - depth / 2 on each side (interpolated)."""
    if depth is None or depth < TRIG_MIN_DEPTH_MM or len(x) < 3:
        return None
    lvl = free - depth / 2.0
    i0 = int(np.argmin(mm))
    ends = []
    for step in (-1, 1):
        i = i0
        while 0 <= i + step < len(x) and mm[i + step] < lvl:
            i += step
        if not 0 <= i + step < len(x):
            return None
        a, b = mm[i], mm[i + step]
        ends.append(x[i] + (x[i + step] - x[i]) * (lvl - a) / (b - a) if b != a else x[i])
    return abs(ends[1] - ends[0])


def _line_turn(x, y, t, P):
    """One turn of the 20 Hz line's turn table: the folded revolution (x deg from the dip, y mm) measured and put on
    GRID the way tire_shape.turns() does a Load-Sense turn, so range_result works on either."""
    ts = _tool_shape()
    x, y = np.asarray(x, float), np.asarray(y, float)
    m = ts._measure(x, y)
    if m is None:
        return None
    mid = m["w"]["a5"] or m["w"]["a10"] or m["w"]["r50"]
    if mid is None:
        return dict(t=t, P=P, prof=None, **m)
    x = x - 0.5 * (mid[0] + mid[1])            # 0 deg = the middle of the dip 5 mm down, as for a Load-Sense turn
    m = ts._measure(x, y)
    if m is None:
        return None
    G = ts.GRID
    i1 = np.clip(np.searchsorted(x, G), 1, len(x) - 1)
    i0 = i1 - 1
    gap = x[i1] - x[i0]
    ok = (G >= x[0]) & (G <= x[-1]) & (gap <= ts._gap(x, ts.PROFILE_GAP_DEG))
    f = (G - x[i0]) / np.where(gap > 0, gap, 1.0)
    prof = np.where(ok, y[i0] + f * (y[i1] - y[i0]) - m["F"], np.nan)
    return dict(t=t, P=P, prof=prof, **m)


def _live_shape():
    """dash/tire_shape.py (the dashboard's live tire shape) under its own module name: the repo root has a
    tire_shape.py too (the tire shape tool), and a plain `import tire_shape` would take whichever came first."""
    mod = sys.modules.get("dash_tire_shape")
    if mod is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("dash_tire_shape", SW / "dash" / "tire_shape.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["dash_tire_shape"] = mod
        spec.loader.exec_module(mod)
    return mod


def tire_from_line(sh, t0, tP, pP, tT, vT, seqs):
    """The tire's shape from the unit's 20 Hz line, in any mode: dash/tire_shape.py (the dashboard's
    live tire shape) fed the log's rows in order - each distance placed on the wheel by its gyro z,
    folded over the last revolutions - and a picture of it every SNAP_S. Times are the log's arrival
    times: on the 20 Hz line they sit within ~10 ms of the unit's own (a few degrees at 10 km/h)."""
    line = sorted(sh["line"])
    if len(line) < 100:
        return dict(ok=False, why="No distance in this log that a tire shape can come from: no Load-Sense samples,"
                                  " and no 20 Hz line with its distance and gyro.")
    TireShape = _live_shape().TireShape
    T = np.array([x[0] for x in line])
    G = np.abs(np.array([x[1] for x in line]))
    ts, nxt, pics = TireShape(), None, []
    psi_at = lambda tt: float(np.interp(tt, tP, pP)) if len(tP) else None
    temp_at = lambda tt: vT[max(0, bisect.bisect_right(tT, tt) - 1)] if tT else None
    turns, nxt_turn = [], None
    for i, (t, gz, d) in enumerate(line):
        ts.add_gz(t, gz, d)
        if nxt is None:
            nxt = nxt_turn = t + LINE_TURN_S
        if t < nxt_turn:
            continue
        nxt_turn = t + LINE_TURN_S
        if abs(gz) < TireShape.MIN_RATE_DPS:   # the wheel stands: the last shape is not this moment's
            continue
        picture = t >= nxt                     # a picture every SNAP_S; a turn of the turn table every LINE_TURN_S
        if picture:
            nxt = t + SNAP_S
        out = ts.shape()
        if not out or out["progress"] < LINE_MIN_PROGRESS:
            continue
        dips = [(-1.0 if v is None else v) for v in out["dip"]]
        j = int(np.argmax(dips))
        depth = out["dip"][j]
        if depth is None or depth < TRIG_MIN_DEPTH_MM:
            continue
        deg, mm = np.array(out["deg"]), np.array(out["mm"])
        seg = (deg >= 360.0 * j) & (deg < 360.0 * (j + 1))
        x, y = deg[seg] - (360.0 * j + 180.0), mm[seg]
        sdv = np.array(out["sd"])[seg]
        sdv = sdv[sdv > 0]                     # the capture noise: the samples' spread in their angle bins
        free = out["free"]
        w = _half_width(x, y, free, depth)
        a = np.searchsorted(T, t - SNAP_S)
        g = G[a:i + 1]
        g = g[g >= TireShape.MIN_RATE_DPS]
        rpm = float(np.median(g)) / 6.0 if len(g) else None
        tr = t - t0
        if rpm:
            tu = _line_turn(x, y, tr, 60.0 / rpm)
            if tu is not None:
                turns.append(tu)
        if not picture:
            continue
        span = max(1.5 * w, 20.0) if w else 60.0
        keep = np.abs(x) <= span
        pics.append(dict(t=r(tr, 1), psi=r(psi_at(tr), 2), temp=r(temp_at(tr), 1), x=[r(v, 2) for v in x[keep]],
                         mm=[r(v, 2) for v in y[keep]], free=r(free, 2), n=out["revs"], k=out["k"],
                         w=r(w, 2), depth=r(depth, 2), rpm=r(rpm, 0),
                         w_ms=r(1000.0 * w / 360.0 * 60.0 / rpm, 1) if (w and rpm) else None,
                         noise=r(float(np.median(sdv)), 2) if len(sdv) else None,
                         v=_closest_v(x[keep], free - y[keep], w) if w else None))
    good = [p for p in pics if p["w"] is not None and p["rpm"]]
    if not good:
        return dict(ok=False, why="The log has the unit's 20 Hz distance, but no dip in it: the wheel did not turn"
                                  " under the sensor (or the unit has no gyro to place the distance on the wheel).")

    def summary(g):
        m = lambda k, nd=2: r(float(np.median([p[k] for p in g])), nd)
        return dict(n=len(g), w=m("w"), depth=m("depth"), free=m("free", 1), rpm=m("rpm", 0), w_ms=m("w_ms", 1))

    busy = lambda tt: any(q["band0"] <= tt <= q["te"] for q in seqs)
    groups, cur = [], None
    for p in good:
        if busy(p["t"]):
            cur = None
            continue
        if cur is not None and p["t"] - cur[-1]["t"] <= 1.5 * SNAP_S:
            cur.append(p)
        else:
            cur = [p]
            groups.append(cur)
    stretches = []
    for g in groups:
        if len(g) >= LINE_MIN_PICS:
            a0, a1 = g[0]["t"] - SNAP_S, g[-1]["t"]
            tm = 0.5 * (a0 + a1)
            s = summary(g)
            s["n"] = int(round((a1 - a0) * s["rpm"] / 60.0))          # revolutions in the stretch
            stretches.append(dict(t0=r(a0, 1), t1=r(a1, 1), psi=r(psi_at(tm), 2), temp=r(temp_at(tm), 1), **s))
    snaps = good if len(good) <= MAX_SNAPS else good[::math.ceil(len(good) / MAX_SNAPS)]
    span = (T[-1] - T[0]) or 1.0
    return dict(ok=True, src="line", n_dist=len(line), dist_hz=r(len(line) / span, 0), n_imu=0,
                T=_tool_shape().turn_table(turns, tP, pP) if turns else None,
                dips=len(pics), good=len(good), all=summary(good),
                dip=[[p["t"], p["w"], p["depth"]] for p in good],
                stretches=stretches, snaps=snaps, imu=None)


def _tire_ls(sh, t0, tP, pP, tT, vT, seqs):
    """The tire's shape from the Load-Sense distance stream, the Load Algo page's way; and, when the
    log has an IMU, the load algo's own verdict. {ok: False, why} when the log cannot give it."""
    if not sh["stamped"]:
        return dict(ok=False, why="This is not a Load-Sense log. The tire shape needs the distance samples that"
                                  " Load-Sense records on the device clock (hundreds a second).")
    if len(sh["dist"]) < 100:
        return dict(ok=False, why="This Load-Sense log has no distance samples.")
    dev0 = min(x[0] for x in sh["dist"] + sh["imu"])
    s = log_loader._build(dict(imu=sh["imu"], dist=sh["dist"], status=[], states=[], t0=dev0, rows=sh["rows"],
                               device_id=None, timebase="device"), "dash_xlsx")
    imu, dist = s["imu"], s["dist"]
    if len(dist) < 100:
        return dict(ok=False, why="Too few clean distance samples for a tire shape.")
    # The device clock on the log's: a frame is logged when it arrives, so the smallest delay
    # (wall - device) is the closest to none; a low percentile, not the minimum: a torn stamp.
    shift = dev0 / 1000.0 + float(np.percentile(sh["off"], 2)) - t0
    imu[:, 0] += shift
    dist[:, 0] += shift
    t, d = dist[:, 0], dist[:, 1]

    dips = dips_from_distance(t, d)
    good = [x for x in dips if x["w_deg"] is not None]
    psi_at = lambda tt: float(np.interp(tt, tP, pP)) if len(tP) else None
    temp_at = lambda tt: vT[max(0, bisect.bisect_right(tT, tt) - 1)] if tT else None

    def summary(g):
        m = lambda k, nd=2: r(float(np.median([x[k] for x in g])), nd)
        return dict(n=len(g), w=m("w_deg"), depth=m("depth"), free=m("free", 1),
                    rpm=r(60.0 / float(np.median([x["period"] for x in g])), 0),
                    w_ms=r(1000.0 * float(np.median([x["w_s"] for x in g])), 1))

    # steady stretches: the wheel turning, outside every inflate / deflate
    busy = lambda tt: any(q["band0"] <= tt <= q["te"] for q in seqs)
    groups, cur = [], None
    for x in good:
        if busy(x["t"]):
            cur = None
            continue
        if cur is not None and x["t"] - cur[-1]["t"] <= STRETCH_GAP_S:
            cur.append(x)
        else:
            cur = [x]
            groups.append(cur)
    stretches = []
    for g in groups:
        if len(g) >= STRETCH_MIN_DIPS:
            tm = 0.5 * (g[0]["t"] + g[-1]["t"])
            stretches.append(dict(t0=r(g[0]["t"], 1), t1=r(g[-1]["t"], 1), psi=r(psi_at(tm), 2),
                                  temp=r(temp_at(tm), 1), **summary(g)))

    # pictures of the shape: the dips of each SNAP_S
    snaps = []
    if good:
        tg = np.array([x["t"] for x in good])
        for a in np.arange(math.floor(tg[0] / SNAP_S) * SNAP_S, tg[-1] + SNAP_S, SNAP_S):
            g = good[np.searchsorted(tg, a):np.searchsorted(tg, a + SNAP_S)]
            if len(g) >= SNAP_MIN_DIPS:
                sn = _shape(g, t, d)
                sn.update(t=r(a + SNAP_S / 2, 1), psi=r(psi_at(a + SNAP_S / 2), 2))
                snaps.append(sn)
        if len(snaps) > MAX_SNAPS:
            snaps = snaps[::math.ceil(len(snaps) / MAX_SNAPS)]

    imu_algo = None
    if len(imu) >= 100:
        psi_d = np.interp(t, tP, pP) if len(tP) else np.full(len(t), math.nan)
        temp_d = (np.asarray(vT)[np.clip(np.searchsorted(tT, t, "right") - 1, 0, len(vT) - 1)]
                  if tT else np.full(len(t), math.nan))
        imu_algo = imu_load_algo(imu, dist, psi_d, temp_d)
    span = (t[-1] - t[0]) or 1.0
    ts = _tool_shape()                          # the marked shapes' engine: the tire shape tool's turns
    turns = ts.turns(t, d, dips) if good else []
    return dict(ok=True, src="ls", n_dist=len(dist), dist_hz=r(len(dist) / span, 0), n_imu=len(imu),
                T=ts.turn_table(turns, tP, pP) if turns else None,
                dips=len(dips), good=len(good), all=summary(good) if good else None,
                dip=[[r(x["t"], 2), r(x["w_deg"], 2), r(x["depth"], 2)] for x in good],
                stretches=stretches, snaps=snaps, imu=imu_algo)


# ============================================================================ measures for the log's record
R_ROLL_M = 0.52              # the wheel's rolling radius with no tire size given: bus 295/80R22.5 (egged_algo's r_roll_m)
MOVING_DPS = 30.0            # the wheel turns: |gyro z| above this (dash/tire_shape.py MIN_RATE_DPS)
NOISE_MIN_N = 20             # a noise needs this many quiet samples


def parse_tire(s):
    """'295/80 R22.5' -> {w, ar, rim, R (unloaded radius, mm), text}; tire_shape.py's TS.parseTire, in Python."""
    m = re.search(r"(\d{3})\s*/\s*(\d{2})\s*[a-z]*\s*R?\s*(\d{2}(?:\.\d)?)", s or "", re.I)
    if not m:
        return None
    w, ar, rim = int(m.group(1)), int(m.group(2)), float(m.group(3))
    return dict(w=w, ar=ar, rim=rim, R=rim * 25.4 / 2 + w * ar / 100, text=f"{w}/{ar} R{rim:g}")


def kmh(dps, r_m):
    """Wheel turn rate [deg/s] -> road speed [km/h] for a rolling radius r_m."""
    return None if dps is None or r_m is None else math.radians(dps) * r_m * 3.6


def noise_of(t, v, seqs):
    """A signal's sample noise, the dashboard's way (web_dashboard._noise_psi): the RMS of its second differences
    / sqrt(6), on the samples outside every inflate and deflate, steps above 5x the median (real changes) left out.
    0 when the signal sits still within its resolution."""
    t, v = np.asarray(t, float), np.asarray(v, float)
    if len(v) < NOISE_MIN_N:
        return None
    busy = np.zeros(len(t), bool)
    for q in seqs:
        busy |= (t >= q["band0"]) & (t <= q["te"])
    d2 = np.abs(v[2:] - 2 * v[1:-1] + v[:-2])[~(busy[2:] | busy[1:-1] | busy[:-2])]
    if len(d2) < NOISE_MIN_N:
        return None
    d2 = d2[d2 <= 5 * np.median(d2)]
    return float(np.sqrt(np.mean(d2 ** 2) / 6.0)) if len(d2) else None


def _gyro_series(sh, t0):
    """[(t from the log start, |gyro z| deg/s)]: the 20 Hz line's and the Load-Sense IMU stream's, in time order."""
    pts = [(t - t0, abs(gz)) for t, gz, _ in sh["line"]]
    if sh["imu"]:
        off = float(np.percentile(sh["off"], 2)) if sh["off"] else 0.0
        pts += [(x[0] / 1000.0 + off - t0, abs(x[6])) for x in sh["imu"]]
    if not any(g > 0 for _, g in pts):
        return []
    return sorted(pts)


def imu_info(sh, t0):
    """What the IMU shows: there or not, how long the wheel turned and how fast (|gyro z|), on the 20 Hz line and
    the Load-Sense IMU stream alike."""
    pts = _gyro_series(sh, t0)
    has = sh["n_imu"] > 0 and bool(pts)
    mov = [(t, g) for t, g in pts if g >= MOVING_DPS]
    moving_s = 0.0
    for (ta, ga), (tb, gb) in zip(pts, pts[1:]):
        if ga >= MOVING_DPS and gb >= MOVING_DPS and tb - ta <= 1.0:
            moving_s += tb - ta
    return dict(has_imu=bool(has), moving_s=r(moving_s, 1), gz_dps=r(float(np.median([g for _, g in mov])), 1) if mov else None,
                gz_max=r(max(g for _, g in mov), 1) if mov else None)


def build_unit(sh, cmds, t0, t_last, tire=True):
    rel = lambda pts: sorted(((t - t0, *rest) for t, *rest in pts), key=lambda x: x[0])
    P, T, S, L, RX = rel(sh["P"]), rel(sh["T"]), rel(sh["S"]), rel(sh["L"]), rel(sh["RX"])
    tP, pP = np.array([x[0] for x in P]), np.array([x[1] for x in P])
    tT, vT = [x[0] for x in T], [x[1] for x in T]
    dur = t_last - t0
    seqs = sequences(tP, pP, S, cmds, RX, tT, vT)
    for q in seqs:                              # heat rate: the unit temperature's rise over the run [deg C/min]
        span = (q.get("t_end") or q["te"]) - q["band0"]
        q["heat"] = (r((q["T1"] - q["T0"]) / span * 60.0, 2)
                     if q.get("T0") is not None and q.get("T1") is not None and span >= 5.0 else None)
        q["pts"] = local_rates(tP, pP, tT, vT, q)  # the rate at each pressure inside it (performance maps)
        q["curve"] = run_curve(tP, pP, q)           # when it passed each pressure (the Data Center's similar runs)
    # tire=False (perf_tool.py): the inflates and deflates only, without the heavy tire shape pass, and the raw
    # samples with them (perf_tool reads the rate at each pressure inside every run from them)
    raw = None if tire else (tP, pP, tT, vT)
    tire = tire_analysis(sh, t0, tP, pP, tT, vT, seqs) if tire else dict(ok=False, why="not asked for")
    step = max(0.1, dur / MAX_POINTS)

    infs = [s for s in seqs if s["kind"] == "INF" and s["rate"] is not None]
    defs = [s for s in seqs if s["kind"] == "DEF" and s["rate"] is not None]
    avg = lambda xs, k: r(statistics.mean(s[k] for s in xs), 2) if xs else None
    med = lambda xs, k: r(statistics.median(s[k] for s in xs), 2) if xs else None
    gaps = [(float(a), float(b - a)) for a, b in zip(tP[:-1], tP[1:]) if b - a > GAP_S]
    sm = dict(n_inf=len([s for s in seqs if s["kind"] == "INF"]), n_def=len([s for s in seqs if s["kind"] == "DEF"]),
              inf_dur=avg(infs, "dur"), inf_rate=avg(infs, "rate"), inf_dur_med=med(infs, "dur"),
              def_dur=avg(defs, "dur"), def_rate=avg(defs, "rate"), def_dur_med=med(defs, "dur"),
              p_min=r(pP.min(), 2), p_max=r(pP.max(), 2), p_first=r(pP[0], 2), p_last=r(pP[-1], 2),
              T_first=r(vT[0], 1) if vT else None, T_last=r(vT[-1], 1) if vT else None,
              T_min=r(min(vT), 1) if vT else None, T_max=r(max(vT), 1) if vT else None,
              n_cmd=len([c for c in cmds if c["kind"] != "PROGRAM"]), n_prog=len([c for c in cmds if c["kind"] == "PROGRAM"]))

    # headline and summary, in plain words
    pl = lambda n, w: f"{n} {w}{'' if n == 1 else 's'}"
    bits = [pl(sm["n_inf"], "inflate")] * bool(sm["n_inf"]) + [pl(sm["n_def"], "deflate")] * bool(sm["n_def"])
    headline = (", ".join(bits) + f" in {mss(dur)}.") if bits else f"No inflate or deflate in {mss(dur)}."
    lead = [f"The pressure moved between {sm['p_min']:.1f} and {sm['p_max']:.1f} PSI, from {sm['p_first']:.1f}"
            f" at the start to {sm['p_last']:.1f} at the end."]
    for name, xs, k in (("Inflates", infs, "inf"), ("Deflates", defs, "def")):
        if xs:
            one = len(xs) == 1
            lead.append(f"{'The ' + name[:-1].lower() if one else name} took {mss(sm[k + '_dur'])}"
                        f"{'' if one else ' on average'}, at {sm[k + '_rate']:+.1f} PSI/min.")
    if vT:
        lead.append(f"The unit temperature went from {sm['T_first']:.1f} to {sm['T_last']:.1f} °C.")
    if sh["speed"]:
        lead.append(f"Speed in the log: {min(sh['speed']):g}–{max(sh['speed']):g} km/h.")
    if sh["load"]:
        lead.append(f"Load in the log: {min(sh['load']):g}–{max(sh['load']):g} kN.")
    if tire["ok"] and tire["all"]:
        a = tire["all"]
        lead.append((f"The tire shape, from the 20 Hz line, at about {a['rpm']:g} rpm: " if tire.get("src") == "line"
                     else f"The Load Algo found {a['n']} tire dips at about {a['rpm']:g} rpm: ")
                    + f"{a['w']:.1f}° wide at half depth and {a['depth']:.1f} mm deep.")

    hz = len(P) / dur if dur > 0 else 0
    notes = [f"Sheet '{sh['sheet']}': {sh['rows']} rows.",
             f"Pressure: {len(P)} samples, {hz:.1f} per second on average; "
             + (f"{len(gaps)} gap{'s' * (len(gaps) != 1)} longer than {GAP_S:g} s, the longest {mss(max(g[1] for g in gaps))}."
                if gaps else f"no gap longer than {GAP_S:g} s."),
             f"Unit temperature: {len(T)} samples." if T else "No unit temperature in this log."]
    if sh["bad_psi"] or sh["bad_temp"]:
        notes.append(f"Left out as out of range: {sh['bad_psi']} pressure and {sh['bad_temp']} temperature values.")
    if sh["stamped"]:
        notes.append(f"Load-Sense log ({sh['stamped']} sample rows): the pressure comes from the status rows only.")
    if sh["n_dist"] or sh["n_imu"]:
        notes.append(f"Also in the log, not shown here: {sh['n_dist']} distance and {sh['n_imu']} IMU rows.")
    if not any(v for _, v in L):
        L = []
    if L:
        notes.append("The dashboard's leak rate (leak_rate_psi_min) is on the PSI/min chart, off until switched on.")
    if tire["ok"]:
        notes.append(f"Load-Sense distance after cleaning: {tire['n_dist']} samples ({tire['dist_hz']:g}/s);"
                     f" {tire['dips']} dips found, {tire['good']} with a width. IMU: "
                     + (f"{tire['n_imu']} samples." if tire["n_imu"] else "none in this log."))
    rx_counts = {}
    for _, x in RX:
        key = re.sub(r"[-+]?\d+(\.\d+)?", "#", x)[:70]
        rx_counts[key] = rx_counts.get(key, 0) + 1
    quiet = ("SYS status", "Compressor")
    rx_events = [[r(t), x[:160]] for t, x in RX if not x.startswith(quiet)][:400]

    dev = max(sh["devs"], key=sh["devs"].get) if sh["devs"] else sh["sheet"]
    periph = next((x for _, x in reversed(RX) if "PERIPH" in x), None)
    V = _gyro_series(sh, t0)
    meas = dict(noise_psi=r(noise_of(tP, pP, seqs), 4), noise_temp=r(noise_of(tT, vT, seqs), 4),
                imu=imu_info(sh, t0), sensors=periph,
                speed_col=[min(sh["speed"]), max(sh["speed"])] if sh["speed"] else None,
                load_col=[min(sh["load"]), max(sh["load"])] if sh["load"] else None)
    return dict(
        id=dev, label=dev if dev == sh["sheet"] else f"{dev} · {sh['sheet']}", dur=r(dur, 2),
        P=thin(P, step), R=thin(rate_series(tP, pP), max(step, RATE_STEP_S)),
        T=thin(T, step), L=thin(L, step) if L else [],
        seqs=seqs, cmds=[dict(t=r(c["t"]), kind=c["kind"], words=c["words"], short=c["short"],
                              target=c["target"], raw=c["raw"]) for c in cmds],
        sum=sm, headline=headline, lead=" ".join(lead), notes=notes,
        gaps=[[r(a, 1), r(g, 1)] for a, g in gaps[:20]],
        rx_counts=sorted(([k, n] for k, n in rx_counts.items()), key=lambda x: -x[1])[:40], rx_events=rx_events,
        tire=tire, meas=meas, V=thin(V, max(step, 0.2)) if V else [], **({} if raw is None else dict(raw=raw)))


def build(path, tire=True):
    sheets = read_log(path)
    with_p = [sh for sh in sheets if sh["P"]]
    if not with_p:
        raise SystemExit(f"{Path(path).name}: no pressure in this log")
    t0, t_last = min(sh["t_min"] for sh in sheets), max(sh["t_max"] for sh in sheets)
    main_dev = lambda sh: max(sh["devs"], key=sh["devs"].get) if sh["devs"] else sh["sheet"]
    unit_devs = {main_dev(sh) for sh in with_p}

    every = []                                             # every command, once, with the unit it is for
    seen = set()
    for sh in sheets:
        for t, text, row_dev in sh["C"]:
            if (t, text) in seen:
                continue
            seen.add((t, text))
            c = parse_cmd(text)
            c["t"], c["sheet"] = t - t0, sh["sheet"]
            c["for"] = c["dev"] or (row_dev if row_dev in unit_devs else None)
            every.append(c)
    every.sort(key=lambda c: c["t"])

    units = []
    for sh in with_p:
        dev = main_dev(sh)
        mine = [c for c in every if c["for"] is None or c["for"] == dev
                or (c["for"] not in unit_devs and c["sheet"] == sh["sheet"])]
        units.append(build_unit(sh, mine, t0, t_last, tire))

    speeds = read_log_speeds(path)               # the speeds set in the experiment and the calibrated radius
    for u in units:
        sp = speeds.get(u["id"]) or {}
        u["speeds"] = dict(steps=sp.get("steps") or [], r_m=sp.get("r_m"))
        rr = sp.get("r_m") or _radius(read_log_notes(path) or {}, path)[0]
        u["speeds"]["cmp"] = speed_steps(u["V"], u["speeds"]["steps"], rr)
    saved = read_log_shapes(path)                # the user's marked shapes, with their numbers on this log's turns
    for u in units:
        T = u["tire"].get("T") if u["tire"].get("ok") else None
        mine = saved.get(u["id"]) or []
        u["tire"]["saved"] = [shape_numbers(T, s_) for s_ in mine] if (T and mine) else []

    shape_predictions(units, first_t=t0)         # each saved shape's whole dip, as tire_predict.py predicts it
    log_notes = read_log_notes(path)
    named, dash = (log_notes or {}).get("units") or {}, _unit_names()
    for u in units:                              # the log's own name for the unit, else the dashboard's + its id
        sheet = u["label"].split(" · ", 1)[1] if " · " in u["label"] else None
        u["name"] = given_name(u["id"], named.get(u["id"])) or default_unit_name(u["id"], dash.get(u["id"], {}).get("name"))
        u["sheet"] = sheet
        u["label"] = unit_label(u["id"], u["name"]) + (f" · {sheet}" if sheet else "")
        t = ((log_notes or {}).get("tires") or {}).get(u["id"]) or {}
        reg = dash.get(u["id"], {})              # the log's Notes first; else the unit's tire and system in the registry
        u["tire_l"] = t.get("tire_l") or reg.get("tire_l")
        u["perf_system"] = _system_now(t.get("perf_system") or reg.get("perf_system"))
    maps = _perf_maps()
    for u in units:                              # every run against its system's map as it stands before this log
        perf_compare(u, maps)
        if tire:                                 # the page does not carry the points (perf_tool builds with tire=False)
            for q in u["seqs"]:
                q.pop("pts", None)

    first = dt.datetime.fromtimestamp(t0)
    day0 = (first - first.replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds()
    return dict(title=Path(path).stem, file=Path(path).name, date=first.strftime("%d.%m.%Y"), start=first.strftime("%H:%M:%S"),
                day0=round(day0, 3), made=dt.date.today().strftime("%d.%m.%Y"), units=units, notes=NOTES,
                log_notes=log_notes, engine=_engine())


def _engine():
    """What the page's shape engine (tire_shape.py's TS, embedded) needs: the grid, the keep rules, colours."""
    ts = _tool_shape()
    return dict(grid=[float(g) for g in ts.GRID], keep=dict(depth=ts.KEEP_DEPTH_MM, width=ts.KEEP_WIDTH_DEG,
                share=ts.MIN_SHARE), ramps={str(k): v for k, v in ts.RAMPS.items()})


def _ts_js():
    """tire_shape.py's own TS engine (rangeResult, outline, parseTire ...), read out of it: one copy of the engine."""
    src = (HERE / "tire_shape.py").read_text(encoding="utf-8")
    a = src.index("const TS = (() => {")
    b = src.index("})();", a) + len("})();")
    return src[a:b]


def save_shapes(path, shapes, speeds=None, unit_names=None):
    """What the user did on the page -> the log: the marked ranges (Shapes sheet; and the tire shape library,
    tools/TireShape/shapes/<card>.json, tire_profiles.save_library) and the speed schedule with its calibrated
    rolling radius (Speeds sheet). shapes: {unit id: [{a, b, label, g}]}; speeds: {unit id: {steps: [{a, b, kmh}],
    r_m}}. -> the data built again with them (the page and the record are made from it)."""
    path = Path(path)
    if unit_names:
        set_unit_names(path, unit_names)
    if speeds is not None:
        sp = {}
        for u, v in (speeds or {}).items():
            steps = [dict(a=float(x["a"]), b=float(x["b"]), kmh=float(x["kmh"])) for x in (v or {}).get("steps") or []
                     if x.get("kmh") is not None and float(x["b"]) > float(x["a"])]
            rm = (v or {}).get("r_m")
            rm = float(rm) if rm and 0.05 < float(rm) < 2.0 else None
            if steps or rm:
                sp[str(u)] = dict(steps=steps, r_m=rm)
        write_log_speeds(path, sp)
    clean = {str(u): [dict(a=float(x["a"]), b=float(x["b"]), label=str(x.get("label") or "")[:80],
                          g=int(x.get("g") or 0)) for x in (lst or []) if float(x["b"]) > float(x["a"])]
             for u, lst in (shapes or {}).items()}
    write_log_shapes(path, [(u, x) for u, lst in clean.items() for x in lst])
    data = build(path)
    rows = [(u["id"], x) for u in data["units"] for x in u["tire"].get("saved") or []]
    write_log_shapes(path, rows)               # again, now with each shape's numbers for a reader of the sheet
    if speeds is not None:                     # and the speeds with the IMU's speed over each step
        write_log_speeds(path, {u["id"]: dict(steps=u["speeds"]["cmp"], r_m=u["speeds"]["r_m"]) for u in data["units"]
                                if u["speeds"]["steps"] or u["speeds"]["r_m"]})
    try:
        import tire_profiles as tp
        notes = data.get("log_notes") or {}
        cond = _conditions(path, notes)
        first = dt.datetime.strptime(f"{data['date']} {data['start']}", "%d.%m.%Y %H:%M:%S")
        for u in data["units"]:
            T = u["tire"].get("T")
            if not T:
                continue
            card = dict(id=f"{first:%y%m%d_%H%M%S}_{u['id'].lower()}", rel=cond["rel"], unit=u["id"],
                        campaign=cond.get("campaign") or "", date=first.strftime("%Y-%m-%d"),
                        label=cond.get("label") or path.stem, path=str(path.resolve()))
            state = dict(project="", tire=notes.get("tire") or "", groups=["", ""], shapes=clean.get(u["id"], []))
            tp.save_library(card, {"T": T}, state)
    except Exception as e:  # noqa: BLE001  (the sheet and the page keep the shapes without the library)
        print(f"tire shape library not written: {e}", file=sys.stderr)
    return data


# ============================================================================ the log's record (pop-up, page, Data Center)
SUMMARY_V = 2              # 2 (29.11): every run has n, flow and its curve (when it passed each pressure)
SPEED_TEXT = re.compile(r"(\d+(?:\.\d+)?)\s*km\s*/?\s*h\b", re.I)


def _system_now(key):
    """A system's key as dash/perf_systems.json has it now (Scania merged into Egged, 29.11)."""
    try:
        import perf_systems
        return perf_systems.canonical(key)
    except Exception:  # noqa: BLE001  (an older software folder: the key as it is)
        return key


def _unit_names():
    """device id -> {name, system, tire_l, perf_system}: dash/units.json, this laptop's dash/units.local.json over it."""
    out = {}
    for f in ("units.json", "units.local.json"):
        try:
            u = json.loads((SW / "dash" / f).read_text(encoding="utf-8")).get("units", {})
        except (OSError, ValueError):
            continue
        for k, v in u.items():
            if isinstance(v, dict):
                out.setdefault(k, {}).update({x: v[x] for x in ("name", "system", "tire_l", "perf_system") if x in v})
    return out


def _conditions(path, notes=None):
    """The campaign and the conditions the folder and file names give (tire_profiles.describe). The campaign: the
    newest assignment (the log's Notes sheet, this laptop's campaigns.json), else the folder's; campaign_at = when
    it was assigned (None: the folder's)."""
    p = Path(path).resolve()
    try:
        rel = p.relative_to(LOGS.resolve()).as_posix()
    except ValueError:
        rel = p.name
    if notes is None:
        try:
            notes = read_log_notes(path) or {}
        except Exception:  # noqa: BLE001
            notes = {}
    try:
        import campaigns as cp
        import tire_profiles as tp
        folder, base = tp.folder_campaign(rel)
        a = cp.newer((cp.clean(notes.get("campaign")), notes.get("campaign_at") or None), cp.assigned(rel))
        label, cond, kinds = tp.describe(rel, base)
        return dict(rel=rel, campaign=a[0] if a else folder, campaign_at=a[1] if a else None, folder_campaign=folder,
                    label=label, cond=cond, kinds=kinds)
    except Exception as e:  # noqa: BLE001  (the record goes on without the names' conditions)
        return dict(rel=rel, campaign=None, label=p.stem, cond={}, kinds=[], error=str(e))


def summary(data, path):
    """One JSON record of the log: system, environment, performance, heat rate, noise, IMU and speed, tire shapes.
    The pop-up's sentence, the page and the Data Center all read it."""
    notes = data.get("log_notes") or {}
    cond = _conditions(path, notes)
    r_m, tire, r_src = _radius(notes, path)
    said = {"name": [float(x) for x in cond["cond"].get("km/h", [])],
            "notes": [float(m.group(1)) for k in ("purpose", "important", "name")
                      for m in SPEED_TEXT.finditer(notes.get(k) or "")]
            + [float(m.group(1)) for mk in notes.get("marks") or [] for m in SPEED_TEXT.finditer(mk.get("text") or "")]}
    names = _unit_names()
    units = []
    for u in data["units"]:
        S, M, T = u["sum"], u["meas"], u["tire"]
        runs = lambda kind: [dict(n=q["n"], t=q["ts"], p0=q["p0"], p1=q["p1"], target=q.get("target"), rate=q["rate"],
                                  dur=q["dur"], flow=q.get("flow"), T0=q.get("T0"), T1=q.get("T1"), heat=q.get("heat"),
                                  ended=q.get("ended"), map_rate=(q.get("map") or {}).get("exp"),
                                  vs_map=(q.get("map") or {}).get("vs"), curve=q.get("curve") or None)
                             for q in u["seqs"] if q["kind"] == kind]
        med = lambda xs: r(float(np.median(xs)), 2) if xs else None
        inf, dfl = runs("INF"), runs("DEF")
        heats = [q["heat"] for q in inf if q["heat"] is not None]
        imu = dict(M["imu"])
        ru = (u.get("speeds") or {}).get("r_m") or r_m          # the radius the user calibrated, else the tire's
        imu.update(r_roll_m=r(ru, 4), r_source="calibrated on the set speeds" if (u.get("speeds") or {}).get("r_m") else r_src,
                   tire=tire["text"] if tire else None,
                   speed_gyro_kmh=r(kmh(imu["gz_dps"], ru), 1),
                   speed_set_steps=speed_steps(u["V"], (u.get("speeds") or {}).get("steps") or [], ru) or None,
                   speed_name_kmh=said["name"] or None, speed_notes_kmh=said["notes"] or None,
                   speed_col_kmh=M["speed_col"])
        shape = None
        if T.get("ok") and T.get("all"):
            noise = [p.get("noise") for p in T["snaps"] if p.get("noise") is not None]
            vrms = [p["v"]["rms"] for p in T["snaps"] if p.get("v") and p["v"].get("rms") is not None]
            shape = dict(src=T.get("src", "ls"), **{k: T["all"].get(k) for k in ("n", "w", "depth", "free", "rpm", "w_ms")},
                         speed_kmh=r(kmh(T["all"]["rpm"] * 6.0, ru), 1) if T["all"].get("rpm") else None,
                         noise_mm=med(noise), v_rms_mm=med(vrms),
                         stretches=[{k: s.get(k) for k in ("t0", "t1", "n", "psi", "temp", "rpm", "w", "depth", "free")}
                                    for s in T["stretches"]],
                         saved=T.get("saved") or [])
        units.append(dict(
            id=u["id"], name=given_name(u["id"], u.get("name") or names.get(u["id"], {}).get("name")),
            system=names.get(u["id"], {}).get("system"),
            tire_l=u.get("tire_l"), perf_system=u.get("perf_system"),
            sensors=M["sensors"], dur_s=u["dur"],
            pressure=dict(min=S["p_min"], max=S["p_max"], first=S["p_first"], last=S["p_last"], noise=M["noise_psi"]),
            temp=dict(min=S["T_min"], max=S["T_max"], first=S["T_first"], last=S["T_last"], noise=M["noise_temp"]),
            inflate=dict(n=len(inf), rate_med=med([q["rate"] for q in inf if q["rate"] is not None]),
                         dur_med=med([q["dur"] for q in inf if q["dur"] is not None]), heat_med=med(heats), runs=inf),
            deflate=dict(n=len(dfl), rate_med=med([q["rate"] for q in dfl if q["rate"] is not None]),
                         dur_med=med([q["dur"] for q in dfl if q["dur"] is not None]), runs=dfl),
            load_col_kn=M["load_col"], imu=imu, tire_shape=shape,
            tire_why=None if shape else T.get("why")))
    saved_any = any(u["tire_shape"] and u["tire_shape"]["saved"] for u in units)
    return dict(version=SUMMARY_V, file=data["file"], title=data["title"], date=data["date"], start=data.get("start"),
                made=dt.datetime.now().isoformat(timespec="seconds"), notes=notes, conditions=cond, units=units,
                **({"grid": (data.get("engine") or _engine())["grid"]} if saved_any else {}))


def _radius(notes, path):
    """The rolling radius to turn the gyro into km/h: the tire size in the notes (or the name), else the bus's.
    -> (r_m, parsed tire or None, where it came from)."""
    tire = parse_tire(notes.get("tire") or "") or parse_tire(Path(path).stem)
    if tire:
        return tire["R"] / 1000.0, tire, f"tire size {tire['text']}"
    return R_ROLL_M, None, f"no tire size: the bus's {R_ROLL_M} m (295/80 R22.5)"


def guess_type(rec):
    """The pop-up's first choice: a tire shape found -> Tire shape; inflates or deflates -> Performance."""
    if any(u["tire_shape"] for u in rec["units"]):
        return TEST_TYPES[1]
    if any(u["inflate"]["n"] or u["deflate"]["n"] for u in rec["units"]):
        return TEST_TYPES[0]
    return TEST_TYPES[2]


def sentence(rec):
    """One sentence that says what the log is, made from its record."""
    out = []
    for u in rec["units"]:
        who = unit_label(u["id"], u.get("name"))   # "RX-1 · 654B30"
        bits = []
        for kind, word in (("inflate", "inflate"), ("deflate", "deflate")):
            k = u[kind]
            if k["n"]:
                rate = f"{k['rate_med']:+.1f} PSI/min" if k["rate_med"] is not None else "no rate"
                heat = (f", {k['heat_med']:+.2f} °C/min" if kind == "inflate" and k.get("heat_med") is not None else "")
                bits.append(f"{k['n']} {word}{'s' * (k['n'] != 1)} ({rate}{heat})")
        ts = u["tire_shape"]
        if ts:
            sp = f", ≈{ts['speed_kmh']:.0f} km/h from the {'gyro' if ts['src'] == 'line' else 'wheel turn'}" if ts.get("speed_kmh") else ""
            bits.append(f"a tire shape at {ts['rpm']:.0f} rpm{sp}, {ts['w']:.0f}° wide, {ts['depth']:.1f} mm deep")
        p = u["pressure"]
        head = f"{who}, {mss(u['dur_s'])} at {p['min']:.1f}–{p['max']:.1f} PSI"
        out.append(head + (": " + "; ".join(bits) if bits else ", no inflate, deflate or tire shape") + ".")
    return " ".join(out)


# ============================================================================ output
def page(data):
    chart_js = CHART_JS.read_text(encoding="utf-8").replace("</script", "<\\/script")
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    import data_center_client as dcc       # the page's stamp: which log viewer made it (remade when that changes)
    return (HTML.replace("__PAGEV__", dcc.page_version())
                .replace("__TITLE__", html.escape(data["title"]))
                .replace("__CHARTJS__", chart_js)
                .replace("__TSJS__", _ts_js().replace("</script", "<\\/script"))
                .replace("__DATA__", blob))


def console(data):
    print(f"{data['file']}: {len(data['units'])} unit(s), log {mss(data['units'][0]['dur'])}")
    for u in data["units"]:
        s = u["sum"]
        print(f"  {u['label']}: {u['headline']}  {s['n_cmd']} commands, pressure {s['p_min']}-{s['p_max']} PSI,"
              f" unit {s['T_min']}-{s['T_max']} °C")
        if u["seqs"]:
            print("     #  what   cmd at     from -> to        target   time    flow   PSI/min  ended")
        for q in u["seqs"]:
            c = int(data["day0"] + (q["t_cmd"] if q["t_cmd"] is not None else q["ts"])) % 86400
            clock = f"{c // 3600:02d}:{c % 3600 // 60:02d}:{c % 60:02d}"
            tgt = f"{q['target']:7.2f}" if q["target"] is not None else "      -"
            rate = f"{q['rate']:+8.2f}" if q["rate"] is not None else "       -"
            flow = f"{q['flow']:6.1f}" if q["flow"] is not None else "     -"
            print(f"    {q['n']:2d}  {q['kind']}    {clock}   {q['p0']:6.2f} -> {q['p1']:6.2f}   {tgt}  {mss(q['dur']):>6} {flow}"
                  f"  {rate}  {q['ended']}")
        tr = u["tire"]
        if not tr["ok"]:
            print(f"  tire shape: {tr['why']}")
            continue
        a = tr["all"] or {}
        if tr.get("src") == "line":
            print(f"  tire shape (20 Hz line, live tire shape engine): {tr['good']} pictures ({tr['dist_hz']:g} distance/s);"
                  f" median {a.get('w')}° wide, {a.get('depth')} mm deep, free level {a.get('free')} mm, {a.get('rpm')} rpm")
            for st in tr["stretches"]:
                t0s, t1s = (int(data["day0"] + st[k]) % 86400 for k in ("t0", "t1"))
                print(f"    stretch {t0s // 3600:02d}:{t0s % 3600 // 60:02d}:{t0s % 60:02d}-{t1s // 3600:02d}:{t1s % 3600 // 60:02d}:{t1s % 60:02d}"
                      f"  ~{st['n']} revolutions  {st['psi']} PSI  {st['rpm']} rpm  {st['w']}° ({st['w_ms']} ms)  {st['depth']} mm deep")
            continue
        print(f"  tire shape: {tr['dips']} dips, {tr['good']} with a width ({tr['dist_hz']:g} distance/s, {tr['n_imu']} IMU);"
              f" median {a.get('w')}° wide, {a.get('depth')} mm deep, free level {a.get('free')} mm, {a.get('rpm')} rpm;"
              f" {len(tr['snaps'])} shape pictures")
        hm = lambda c: f"{c // 3600:02d}:{c % 3600 // 60:02d}:{c % 60:02d}"
        for st in tr["stretches"]:
            t0s, t1s = (int(data["day0"] + st[k]) % 86400 for k in ("t0", "t1"))
            print(f"    stretch {hm(t0s)}-{hm(t1s)}  {st['n']:4d} dips  {st['psi']} PSI  {st['rpm']} rpm"
                  f"  {st['w']}° ({st['w_ms']} ms)  {st['depth']} mm deep")
        if tr["imu"]:
            m = tr["imu"]
            print(f"    load algo (IMU): {m['usable']}/{m['revs']} revolutions, widths {m['w']},"
                  f" {m['state']} / {m['level']}, change {m['delta']}° ({m['confidence']}, {m['pct']} %)")


def pick_log():
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    p = filedialog.askopenfilename(title="Pick a log", initialdir=str(LOGS if LOGS.is_dir() else HERE),
                                   filetypes=[("Dashboard logs", "*.xlsx *.csv"), ("All files", "*.*")])
    root.destroy()
    return p


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Pick a dashboard log and see what happened in it.")
    ap.add_argument("log", nargs="?", help="the log (.xlsx / .csv); a file dialog opens when left out")
    ap.add_argument("--out", help='the page (default: "<log name> view.html" next to the log)')
    ap.add_argument("--no-open", action="store_true", help="write the page, don't open it")
    ap.add_argument("--summary-out", help="also write the log's record (summary()) and its sentence here, as JSON")
    ap.add_argument("--units", help="a JSON file {unit id: name}: the dashboard's names for the log's units, written"
                                    " into its Notes sheet for the units it has no name for yet; a value may be"
                                    " {name, tire_l, perf_system}")
    ap.add_argument("--tires", help="a JSON file {unit id: {tire_l, perf_system}}: the units' tire volume [L] and system,"
                                    " written into the Notes sheet as given (blank clears)")
    ap.add_argument("--shapes", help="a JSON file {unit id: [{a, b, label, g}]}: the user's marked tire shapes, saved"
                                     " into the log (Shapes sheet) and the tire shape library before the page is made")
    a = ap.parse_args()
    log = a.log or pick_log()
    if not log:
        return
    log = Path(log)
    if log.name.startswith("~$"):
        raise SystemExit(f"{log.name} is Excel's lock file - pick the log itself")
    print(f"log {log}")
    if a.units:                  # {id: name} or {id: {name, tire_l, perf_system}}: only what the log has not got yet
        given = json.loads(Path(a.units).read_text(encoding="utf-8"))
        set_unit_names(log, {k: (v.get("name") if isinstance(v, dict) else v) for k, v in given.items()}, only_new=True)
        set_unit_tires(log, {k: {x: v.get(x) for x in ("tire_l", "perf_system") if v.get(x)}
                             for k, v in given.items() if isinstance(v, dict)}, only_new=True)
        sizes = [v.get("tire") for v in given.values() if isinstance(v, dict) and v.get("tire")]
        if sizes and log.suffix.lower() in (".xlsx", ".xlsm"):   # the units' tire size, when the log has none yet
            notes = read_log_notes(log) or {key: "" for _, key in NOTES_FIELDS}
            if not notes.get("tire"):
                notes["tire"] = str(sizes[0])[:60]
                write_log_notes(log, notes)
    if a.tires:                  # {id: {tire_l, perf_system}}: set as given (the Data Center)
        set_unit_tires(log, json.loads(Path(a.tires).read_text(encoding="utf-8")))
    if a.shapes:
        body = json.loads(Path(a.shapes).read_text(encoding="utf-8"))
        data = save_shapes(log, body.get("shapes") or {}, body.get("speeds"), body.get("unit_names"))
    else:
        data = build(log)
    rec = summary(data, log)
    data["record"] = rec                      # the page carries its record (the Data Center reads it from there too)
    try:                                      # the campaign picker's names (a served page asks for the newest)
        import campaigns as cp
        data["campaigns"] = cp.known([rec["conditions"].get("campaign"), rec["conditions"].get("folder_campaign")])
    except Exception:  # noqa: BLE001
        data["campaigns"] = [c for c in [rec["conditions"].get("campaign")] if c]
    try:                                      # the tire picker's list (tires.py; a served page asks for the newest)
        import tires
        data["tires"] = tires.known()
    except Exception:  # noqa: BLE001
        data["tires"] = []
    out = Path(a.out) if a.out else log.with_name(f"{log.stem} view.html")
    out.write_text(page(data), encoding="utf-8")
    console(data)
    print(f"wrote {out}")
    if a.summary_out:
        Path(a.summary_out).write_text(json.dumps(dict(record=rec, sentence=sentence(rec), guess=guess_type(rec)),
                                                  ensure_ascii=False), encoding="utf-8")
        print(f"record {a.summary_out}")
    if not a.no_open:
        webbrowser.open(out.resolve().as_uri())


HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="whilx-page" content="__PAGEV__">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>__TITLE__ · Log view</title>
<script>__CHARTJS__</script>
<script>__TSJS__</script>
<style>
:root{
  color-scheme:light;
  --bg:#f5f5f7; --surface:#ffffff; --fill:#f0f0f3; --grid:#e8e8ed; --line:#d2d2d7;
  --ink:#1d1d1f; --ink2:#6e6e73; --ink3:#a1a1a6; --cur:#58585d;
  --accent:#0071e3;                       /* controls and links only, never data */
  --inf:#2a78d6; --def:#eb6834;           /* inflate / deflate, in every chart (validated pair) */
  --leak:#1baf7a;                         /* the dashboard's leak rate: dashed + labelled (below 3:1) */
  --mark:#6250d6;                         /* the user's time marks (the Notes sheet): numbered lines */
  --radius:24px;
  --shadow:0 1px 2px rgba(0,0,0,.04),0 8px 28px rgba(0,0,0,.06);
  --ease-out:cubic-bezier(.23,1,.32,1);
  --font:-apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI",system-ui,sans-serif;
  --mono:ui-monospace,"SF Mono",Consolas,monospace;
  font-size:112.5%;
}
*{box-sizing:border-box}
html{scroll-behavior:smooth;-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font-family:var(--font);line-height:1.5;-webkit-font-smoothing:antialiased}
.wrap{max-width:1100px;margin:0 auto;padding:0 max(20px,env(safe-area-inset-left)) 0 max(20px,env(safe-area-inset-right))}
[hidden]{display:none!important}

nav.top{position:sticky;top:0;z-index:10;background:rgba(245,245,247,.78);
  -webkit-backdrop-filter:saturate(180%) blur(20px);backdrop-filter:saturate(180%) blur(20px);border-bottom:1px solid rgba(0,0,0,.07)}
nav.top .wrap{display:flex;align-items:center;gap:22px;height:52px;overflow-x:auto;scrollbar-width:none}
nav.top .wrap::-webkit-scrollbar{display:none}
nav.top b{font-size:1rem;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:6em;max-width:34ch;margin-right:auto;letter-spacing:-.01em}
nav.top a{color:var(--ink2);text-decoration:none;font-size:.8rem;white-space:nowrap}
@media (hover:hover) and (pointer:fine){nav.top a:hover{color:var(--ink)}}
@media (prefers-reduced-transparency:reduce){nav.top{background:var(--bg);-webkit-backdrop-filter:none;backdrop-filter:none}}

header.hero{text-align:center;padding:clamp(48px,9vw,104px) 0 clamp(28px,5vw,52px)}
.eyebrow{font-size:.9rem;font-weight:600;color:var(--inf);letter-spacing:.01em;margin:0}
.eyebrow .uren{font-size:.8rem;font-weight:500;margin-left:8px;color:var(--ink2)}
.eyebrow .uren:hover{color:var(--accent)}
.eyebrow .uin{font:inherit;color:var(--ink);border:1px solid var(--line);border-radius:6px;padding:1px 6px;width:16em;max-width:60vw}
.camp{margin:22px auto 0;display:flex;flex-wrap:wrap;justify-content:center;align-items:center;gap:8px 10px}
.camp-pill{display:inline-flex;align-items:center;gap:8px;background:var(--surface);border:1px solid var(--line);border-radius:999px;
  padding:4px 6px 4px 14px;box-shadow:0 1px 2px rgba(0,0,0,.04);transition:border-color .15s ease}
.camp-pill:focus-within{border-color:var(--accent)}
.camp-k{font-size:.72rem;font-weight:600;letter-spacing:.06em;text-transform:uppercase;color:var(--ink2)}
.camp-pill select{font:inherit;font-size:.95rem;font-weight:600;color:var(--ink);border:0;background:transparent;padding:4px 22px 4px 2px;
  max-width:min(26ch,60vw);cursor:pointer;appearance:none;-webkit-appearance:none;outline:none;
  background-image:linear-gradient(45deg,transparent 50%,var(--ink2) 50%),linear-gradient(135deg,var(--ink2) 50%,transparent 50%);
  background-position:calc(100% - 11px) 55%,calc(100% - 6px) 55%;background-size:5px 5px;background-repeat:no-repeat}
.camp-pill select:disabled{cursor:default;background-image:none;padding-right:8px}
.camp-pill.miss{border-color:#d13b52}.camp-pill.miss select{color:#d13b52}
.camp-new{display:inline-flex;align-items:center;gap:8px}
.camp-new input{font:inherit;font-size:.95rem;color:var(--ink);border:1px solid var(--accent);border-radius:999px;padding:6px 14px;width:16em;max-width:60vw;outline:none}
.camp-st{flex-basis:100%;margin:0;font-size:.8rem;color:var(--ink2);min-height:1.2em}
h1{font-size:clamp(2.5rem,7vw,4.6rem);line-height:1.04;letter-spacing:-.03em;font-weight:700;margin:.2em auto .3em;max-width:14em}
.lead{font-size:clamp(1.15rem,2.4vw,1.5rem);line-height:1.4;color:var(--ink2);max-width:34em;margin:0 auto;letter-spacing:-.01em}

section{padding-top:clamp(60px,9vw,110px);scroll-margin-top:52px}
h2{font-size:clamp(2rem,5vw,3.3rem);line-height:1.06;letter-spacing:-.028em;font-weight:700;margin:.15em 0 .3em;max-width:17em}
.sub{font-size:clamp(1.05rem,2vw,1.3rem);color:var(--ink2);max-width:36em;margin:0 0 30px;line-height:1.42}
h3{font-size:1.05rem;font-weight:600;margin:0 0 2px;letter-spacing:-.01em}
.cap{font-size:.85rem;color:var(--ink2);margin:0 0 10px}

.card{background:var(--surface);border-radius:var(--radius);box-shadow:var(--shadow);padding:clamp(20px,3.4vw,36px)}
.card + .card{margin-top:16px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,235px),1fr));gap:16px;margin-top:8px}
.n{font-size:clamp(2.4rem,5.4vw,3.4rem);font-weight:700;letter-spacing:-.035em;line-height:1;font-variant-numeric:tabular-nums}
.u{font-size:1.05rem;color:var(--ink2);font-weight:500;letter-spacing:0;margin-left:6px}
.stat .t{font-size:1.1rem;font-weight:600;margin-top:16px;letter-spacing:-.01em}
.stat .d{font-size:.95rem;color:var(--ink2);margin-top:6px;line-height:1.4}
.na{color:var(--ink3)}

.bar{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px 16px;margin-bottom:6px}
.chart{position:relative;height:clamp(240px,34vw,380px)}
.chart.md{height:clamp(160px,20vw,220px)}
.chart canvas{touch-action:pan-y;cursor:crosshair}
.chart .sel{position:absolute;background:rgba(0,113,227,.10);border-left:1px solid rgba(0,113,227,.5);border-right:1px solid rgba(0,113,227,.5);pointer-events:none}
.chart .xh{position:absolute;width:1px;background:rgba(29,29,31,.28);pointer-events:none}
.gap{height:22px}
.empty{font-size:.95rem;color:var(--ink3);padding:18px 0}
.readout{font-size:.95rem;color:var(--ink2);margin:-10px 0 10px;font-variant-numeric:tabular-nums;min-height:1.5em}
.readout b{color:var(--ink);font-weight:600}
input[type=range]{-webkit-appearance:none;appearance:none;width:100%;height:36px;margin:8px 0 18px;background:transparent;cursor:pointer;touch-action:pan-y}
input[type=range]:focus-visible{outline:2px solid var(--accent);outline-offset:4px;border-radius:8px}
input[type=range]::-webkit-slider-runnable-track{height:6px;border-radius:3px;background:var(--segs,linear-gradient(transparent,transparent)),linear-gradient(to right,var(--trackfill,var(--accent)) var(--pct,0%),var(--grid) var(--pct,0%))}
input[type=range]::-moz-range-track{height:6px;border-radius:3px;background:var(--segs,linear-gradient(transparent,transparent)),var(--grid)}
/* the shape slider: each marked shape's stretch in its colour, its name above it (bold while the slider is in it) */
.snapwrap{position:relative}
.snapwrap.has{padding-top:16px}
.snaplabs{position:absolute;left:0;right:0;top:0;height:16px;pointer-events:none}
.snaplabs span{position:absolute;top:0;transform:translateX(-50%);font-size:.74rem;font-weight:600;line-height:16px;white-space:nowrap;opacity:.6}
.snaplabs span.on{opacity:1;font-weight:700}
input[type=range]::-moz-range-progress{height:6px;border-radius:3px;background:var(--accent)}
input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:30px;height:30px;margin-top:-12px;border-radius:50%;background:#fff;box-shadow:0 .5px 4px rgba(0,0,0,.14),0 6px 14px rgba(0,0,0,.12)}
input[type=range]::-moz-range-thumb{width:30px;height:30px;border:0;border-radius:50%;background:#fff;box-shadow:0 .5px 4px rgba(0,0,0,.14),0 6px 14px rgba(0,0,0,.12)}
#shapeLegend button .x{color:var(--ink3);font-size:.8rem;margin-left:2px}

.legend{display:flex;flex-wrap:wrap;align-items:center;gap:4px 18px;margin:0 0 10px;font-size:.88rem;color:var(--ink2)}
.legend span,.legend button{display:inline-flex;align-items:center;gap:8px}
.legend button{border:0;background:none;font:inherit;color:var(--ink);cursor:pointer;padding:6px 0}
.legend button[aria-pressed="false"]{color:var(--ink3)}
.legend button[aria-pressed="false"] i{opacity:.3}
.legend button:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:6px}
.legend i{flex:none;display:inline-block}
.legend .sw{width:14px;height:10px;border-radius:3px}
.legend .ln{width:20px;border-top:2px solid var(--cur)}
.legend .dsh{width:20px;border-top:2px dashed var(--ink3)}

.btn{border:0;background:var(--fill);font:inherit;font-size:.9rem;font-weight:500;color:var(--ink);padding:9px 16px;border-radius:10px;cursor:pointer;
  transition:background-color 200ms ease,transform 120ms var(--ease-out)}
.btn:active{transform:scale(.97)}
.tgs{display:flex;gap:8px;flex-wrap:wrap;align-items:flex-start}
.btn.tg{color:var(--ink2)}
.btn.tg[aria-pressed="true"]{background:var(--ink);color:var(--bg,#fff)}
.btn:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
@media (hover:hover) and (pointer:fine){.btn:hover{background:var(--grid)}}
.seg{display:inline-flex;background:var(--fill);border-radius:10px;padding:3px;gap:2px;flex:none}
.seg button{border:0;background:transparent;font:inherit;font-size:.8rem;font-weight:500;color:var(--ink);padding:6px 12px;border-radius:8px;cursor:pointer;white-space:nowrap;
  transition:background-color 200ms ease,box-shadow 200ms ease,transform 120ms var(--ease-out)}
.seg button[aria-pressed="true"]{background:#fff;box-shadow:0 1px 3px rgba(0,0,0,.12),0 1px 1px rgba(0,0,0,.04)}
.seg button:active{transform:scale(.97)}
.seg button:focus-visible{outline:2px solid var(--accent);outline-offset:2px}

.tw{overflow-x:auto;margin-top:22px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
.seqs th{font-size:.8rem;font-weight:600;color:var(--ink2);text-align:right;padding:0 10px 10px;white-space:nowrap}
.seqs td{padding:12px 10px;border-top:1px solid var(--grid);text-align:right;white-space:nowrap;font-size:.95rem}
.seqs th:nth-child(-n+3),.seqs td:nth-child(-n+3){text-align:left}
.seqs td.big{font-size:1.15rem;font-weight:600;letter-spacing:-.01em}
.seqs td.end{color:var(--ink2);font-size:.88rem}
.seqs button{border:0;background:var(--fill);font:inherit;font-size:.85rem;font-weight:600;min-width:34px;height:30px;border-radius:15px;cursor:pointer;color:var(--ink);
  transition:transform 120ms var(--ease-out)}
.seqs button:active{transform:scale(.95)}
.seqs button:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.kd{display:inline-flex;align-items:center;gap:8px;font-weight:500}
.kd i{width:10px;height:10px;border-radius:50%;display:inline-block}

ol.cmds{margin:0;padding:0;list-style:none}
ol.cmds li{display:grid;grid-template-columns:auto auto 1fr;align-items:baseline;gap:4px 18px;padding:13px 0;border-top:1px solid var(--grid)}
ol.cmds li:first-child{border-top:0;padding-top:2px}
ol.cmds .tm{font-variant-numeric:tabular-nums;font-weight:600}
ol.cmds .rel{font-variant-numeric:tabular-nums;color:var(--ink3);font-size:.85rem;min-width:4.2em}
ol.cmds .w{display:flex;align-items:baseline;gap:10px;font-size:1.02rem;min-width:0;overflow-wrap:anywhere}
ol.cmds .w i{flex:none;width:9px;height:9px;border-radius:50%;display:inline-block;transform:translateY(-1px)}
ol.cmds li.prog .w{color:var(--ink2);font-size:.95rem}
ol.cmds button{all:unset;cursor:pointer}
ol.cmds button:focus-visible{outline:2px solid var(--accent);outline-offset:3px;border-radius:4px}

/* the user's notes on this log (the Notes sheet): purpose, what mattered, numbered time marks */
.ln-card{margin-top:28px}
.ln-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:18px 36px}
.ln-grid p{margin:4px 0 0;font-size:1.02rem;line-height:1.5;white-space:pre-wrap;overflow-wrap:anywhere}
.ln-marks{margin-top:22px}
/* wheel speed: the IMU's against the speeds set, with the rolling radius calibrated live */
.sp{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:16px 32px;margin-top:14px}
@media (max-width:760px){.sp{grid-template-columns:1fr}}
.sp-l{display:block;font-weight:600;font-size:.95rem}
.sp-l b{font-variant-numeric:tabular-nums}
.sp textarea{width:100%;box-sizing:border-box;border:1px solid var(--line);border-radius:12px;padding:9px 11px;font:13px/1.5 var(--mono);
  color:var(--ink);background:var(--surface);resize:vertical}
.sp textarea:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
.sp code{font-family:var(--mono);font-size:.85em;background:var(--fill);padding:1px 5px;border-radius:5px}
.sp-row{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-top:6px}
#spR{margin:2px 0 4px}
#tSpeed{margin-top:12px}
#tSpeed td.bad{color:var(--def);font-weight:600}
/* marked tire shapes on the dip timeline, and the bottom half of the wheel */
.dip-ctl{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.btn.mk-btn[aria-pressed="true"]{background:var(--mark);color:#fff}
.chart.marking canvas{cursor:crosshair;touch-action:none}
.chart.marking .sel{background:rgba(98,80,214,.12);border-color:rgba(98,80,214,.6)}
.mk{margin-top:12px}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin:6px 0 10px}
.chip{display:inline-flex;align-items:center;gap:4px;border:1px solid var(--line);border-radius:999px;padding:3px 4px 3px 4px;background:var(--surface);font-size:.85rem;max-width:100%}
.chip[aria-current="true"]{border-color:var(--ink);box-shadow:inset 0 0 0 1px var(--ink)}
.chip .pick{display:inline-flex;align-items:center;gap:8px;border:0;background:none;font:inherit;color:var(--ink2);cursor:pointer;padding:4px 6px 4px 8px;font-variant-numeric:tabular-nums;white-space:nowrap}
.chip .pick i{width:10px;height:10px;border-radius:50%;flex:none}
.chip input{border:0;background:var(--fill);border-radius:8px;font:inherit;font-weight:600;color:var(--ink);padding:4px 8px;width:9.5em;min-width:0}
.chip input:focus-visible,.chip button:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
.chip .x{border:0;background:none;width:26px;height:26px;border-radius:50%;cursor:pointer;color:var(--ink3);font-size:.9rem;flex:none}
.chip .x:hover{background:var(--fill);color:var(--ink)}
.mk-act{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.mk-st{font-size:.85rem;color:var(--ink2)}
.btn:disabled{opacity:.45;cursor:default}
.shape-row{display:grid;grid-template-columns:minmax(0,1.45fr) minmax(0,1fr);gap:24px;align-items:center}
@media (max-width:760px){.shape-row{grid-template-columns:1fr}}
.wheel{margin:0}
.wheel svg{display:block;width:100%;height:auto}
.wheel figcaption{display:flex;justify-content:space-between;align-items:baseline;gap:10px;font-size:.8rem;color:var(--ink2);margin-top:2px}
.link{border:0;background:none;font:inherit;color:var(--accent);cursor:pointer;padding:2px 0}
.link:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:4px}
ol.cmds .mk{flex:none;display:inline-grid;place-items:center;width:20px;height:20px;border-radius:50%;background:var(--mark);color:#fff;
  font-size:.72rem;font-weight:700;transform:translateY(-1px)}

details{background:var(--surface);border-radius:18px;box-shadow:var(--shadow);margin-top:12px}
summary{list-style:none;cursor:pointer;padding:20px 24px;font-weight:600;font-size:1.05rem;display:flex;align-items:center;justify-content:space-between;gap:16px}
summary::-webkit-details-marker{display:none}
summary::after{content:"";flex:none;width:9px;height:9px;border-right:2px solid var(--ink3);border-bottom:2px solid var(--ink3);
  transform:translateY(-3px) rotate(45deg);transition:transform 200ms var(--ease-out)}
details[open] summary::after{transform:translateY(2px) rotate(-135deg)}
summary:focus-visible{outline:2px solid var(--accent);outline-offset:-2px;border-radius:18px}
.dc{padding:0 24px 24px;overflow-x:auto}
.dc table{font-size:.82rem}
.dc th,.dc td{padding:7px 10px;text-align:right;border-bottom:1px solid var(--grid);white-space:nowrap}
.dc th:first-child,.dc td:first-child,.dc td.l,.dc th.l{text-align:left}
.dc th{color:var(--ink2);font-weight:600;font-size:.76rem}
.dc td.mono{font-family:var(--mono);font-size:.78rem;text-align:left;white-space:pre-wrap;overflow-wrap:anywhere}
.dc ul{margin:0;padding-left:20px}.dc li{margin:8px 0;font-size:.92rem;line-height:1.5;max-width:70ch}
.dc h4{font-size:.95rem;margin:22px 0 8px}

footer{margin:clamp(60px,9vw,100px) 0 0;padding:22px 0 calc(28px + env(safe-area-inset-bottom));border-top:1px solid var(--line);color:var(--ink2);font-size:.8rem;text-align:center}

@media (max-width:600px){:root{font-size:106.25%} ol.cmds li{grid-template-columns:auto 1fr} ol.cmds .rel{display:none}}
@media (prefers-reduced-motion:reduce){html{scroll-behavior:auto} *{transition:none!important}}
@media print{nav.top,.btn{display:none} body{background:#fff} .card,details{box-shadow:none;border:1px solid var(--line);break-inside:avoid} section{padding-top:36px}}
</style>
</head>
<body>
<nav class="top"><div class="wrap">
  <b id="navTitle"></b>
  <div class="seg" id="unitSeg" role="group" aria-label="Unit" hidden></div>
  <a href="#timeline">Timeline</a><a href="#tire">Tire shape</a><a href="#seqs">Inflates &amp; deflates</a><a href="#commands">Commands</a><a href="#details">Details</a>
</div></nav>

<main class="wrap">
<header class="hero">
  <p class="eyebrow"><span id="eyebrow"></span> · unit <span id="uName"></span><button type="button" class="link uren" id="uRen" aria-label="Rename this unit (its ID stays)">Rename</button><input id="uIn" class="uin" maxlength="60" aria-label="The unit's given name (its ID stays)" hidden></p>
  <h1 id="headline"></h1>
  <p class="lead" id="lead"></p>
  <div class="camp" id="camp">
    <label class="camp-pill" id="campPill"><span class="camp-k">Campaign</span><select id="campSel" aria-label="The log's campaign"></select></label>
    <span class="camp-new" id="campNew" hidden><input id="campIn" maxlength="80" placeholder="New campaign's name" aria-label="New campaign's name"><button type="button" class="btn" id="campAdd">Add</button><button type="button" class="link" id="campNo">Cancel</button></span>
    <label class="camp-pill" id="tirePill"><span class="camp-k">Tire</span><select id="tireSel" aria-label="The log's tire: size and volume"></select></label>
    <span class="camp-new" id="tireNew" hidden><input id="tireSzIn" maxlength="60" placeholder="Size, e.g. 315/80 R22.5" aria-label="New tire's size"><input id="tireLIn" type="number" min="1" max="2000" step="0.5" inputmode="decimal" placeholder="L" aria-label="New tire's volume in litres" style="width:5.5em"><button type="button" class="btn" id="tireAdd">Add</button><button type="button" class="link" id="tireNo">Cancel</button></span>
    <p class="camp-st" id="campSt" role="status" aria-live="polite"></p>
  </div>
</header>
<div class="stats" id="stats"></div>
<div class="card ln-card" id="lnCard" hidden>
  <div class="ln-grid">
    <div id="lnPurpose"><h3>Purpose of this log</h3><p></p></div>
    <div id="lnImportant"><h3>What was important</h3><p></p></div>
  </div>
  <div class="ln-marks" id="lnMarks"><h3>Time marks</h3><p class="cap">Numbered on the timeline · click one to see it</p><ol class="cmds" id="lnList"></ol></div>
</div>

<section id="timeline">
  <p class="eyebrow">Timeline</p>
  <h2>What happened, minute by minute.</h2>
  <p class="sub">Drag across a chart to zoom in on a stretch of time; double-click it to zoom back out.</p>
  <div class="card">
    <div class="bar">
      <div class="legend" aria-label="Key">
        <span><i class="sw" style="background:rgba(42,120,214,.18)"></i>Inflate</span>
        <span><i class="sw" style="background:rgba(235,104,52,.2)"></i>Deflate</span>
        <span><i class="dsh"></i>Command</span>
        <span><i class="dsh" style="border-top-color:var(--ink)"></i>Target</span>
      </div>
      <button type="button" class="btn" id="reset" hidden>Show the whole log</button>
    </div>
    <h3>Tire pressure</h3><p class="cap">PSI</p>
    <div class="chart" id="boxP"><canvas id="cP" aria-label="Tire pressure over the log"></canvas><div class="sel" hidden></div><div class="xh" hidden></div></div>
    <div class="gap"></div>
    <h3>Rate of change</h3><p class="cap">PSI/min: up while inflating, down while deflating</p>
    <div class="legend" id="rateLegend" hidden>
      <span><i class="ln"></i>From the pressure</span>
      <button type="button" id="leakBtn" aria-pressed="false"><i class="dsh" style="border-top-color:var(--leak)"></i>Dashboard leak rate</button>
    </div>
    <div class="chart md" id="boxR"><canvas id="cR" aria-label="Pressure rate of change over the log"></canvas><div class="sel" hidden></div><div class="xh" hidden></div></div>
    <p class="empty" id="noR" hidden>Too few pressure samples for a rate.</p>
    <div class="gap"></div>
    <h3>Unit temperature</h3><p class="cap">°C, the probe inside the unit</p>
    <div class="chart md" id="boxT"><canvas id="cT" aria-label="Unit temperature over the log"></canvas><div class="sel" hidden></div><div class="xh" hidden></div></div>
    <p class="empty" id="noT" hidden>No unit temperature in this log.</p>
    <div id="spWrap" hidden>
      <div class="gap"></div>
      <h3>Wheel speed</h3><p class="cap" id="spCap">km/h · solid: from the IMU's gyro, |gyro z| × the rolling radius · dashed: the speeds set in the experiment</p>
      <div class="chart md" id="boxV"><canvas id="cV" aria-label="Wheel speed from the IMU, and the speeds set in the experiment"></canvas><div class="sel" hidden></div><div class="xh" hidden></div></div>
      <div class="sp">
        <div>
          <label class="sp-l" for="spText">Speeds set in the experiment</label>
          <p class="cap">One a line, times from the log start: <code>0:21 10</code> (held until the next line) or <code>0:21-1:40 10 km/h</code></p>
          <textarea id="spText" rows="4" spellcheck="false" placeholder="0:21 10&#10;1:40 20"></textarea>
          <div class="sp-row"><button type="button" class="btn" id="spFile">Load a file…</button><input type="file" id="spFileIn" accept=".txt,.csv,text/plain" hidden><span class="mk-st" id="spMsg" aria-live="polite"></span></div>
        </div>
        <div>
          <label class="sp-l" for="spR">Rolling radius <b id="spRv"></b></label>
          <p class="cap" id="spRsrc"></p>
          <input type="range" id="spR" min="150" max="700" step="0.5" aria-describedby="spRsrc">
          <div class="sp-row"><button type="button" class="btn" id="spFit" disabled>Fit to the set speeds</button><button type="button" class="link" id="spReset">Back to the tire's</button></div>
          <p class="cap" id="spFitMsg" aria-live="polite"></p>
        </div>
      </div>
      <div class="tw"><table class="seqs" id="tSpeed"></table></div>
      <div class="mk-act"><button type="button" class="btn" id="spSave" disabled>Save speeds</button><span class="mk-st" id="spStatus" aria-live="polite"></span></div>
    </div>
    <div id="dipWrap" hidden>
      <div class="gap"></div>
      <div class="bar">
        <div><h3>Tire dip</h3><p class="cap" id="dipCap"></p></div>
        <div class="dip-ctl">
          <button type="button" class="btn mk-btn" id="markBtn" aria-pressed="false" hidden>Mark shapes</button>
          <div class="seg" id="dipSeg" role="group" aria-label="Dip measure">
            <button type="button" data-m="w" aria-pressed="true">Width</button><button type="button" data-m="d" aria-pressed="false">Depth</button>
          </div>
        </div>
      </div>
      <div class="chart md" id="boxW"><canvas id="cW" aria-label="Tire dip width or depth over the log"></canvas><div class="sel" hidden></div><div class="xh" hidden></div></div>
      <div class="mk" id="mkBar" hidden>
        <p class="cap" id="mkHint"></p>
        <div class="chips" id="mkChips"></div>
        <div class="mk-act"><button type="button" class="btn" id="mkSave" disabled>Save shapes</button><span class="mk-st" id="mkStatus" aria-live="polite"></span></div>
      </div>
    </div>
  </div>
</section>

<section id="tire">
  <p class="eyebrow">Tire shape</p>
  <h2 id="tireH"></h2>
  <p class="sub" id="tireSub"></p>
  <div id="tireBody">
    <div class="stats" id="tireStats"></div>
    <div class="card" style="margin-top:16px">
      <div class="bar">
        <div><h3>The shape at a moment</h3><p class="cap">The dips of 5 s, overlaid at their centres and averaged (grey) · each marked shape: the average of every turn measured in its range; the noise, its turn-to-turn spread (±1 SD); dashed, the algorithm's sinusoidal prediction of its whole dip · drag the slider, or click a timeline chart</p></div>
        <div class="tgs"><button type="button" class="btn tg" id="noiseTg" aria-pressed="false">Noise</button>
        <button type="button" class="btn tg" id="predTg" aria-pressed="true">Prediction</button>
        <button type="button" class="btn" id="pinBtn">Keep for comparison</button></div>
      </div>
      <div class="snapwrap" id="snapWrap"><div class="snaplabs" id="snapLabs" aria-hidden="true"></div>
        <input type="range" id="snapRange" min="0" max="0" step="1" value="0" aria-label="Moment of the log"></div>
      <p class="readout" id="snapRead"></p>
      <div class="legend" id="shapeLegend"></div>
      <div class="shape-row">
        <div class="chart"><canvas id="cShape" aria-label="Tire dip shape: distance against the wheel's angle"></canvas></div>
        <figure class="wheel">
          <svg id="wheel" viewBox="0 0 360 222" role="img" aria-label="The bottom half of the wheel, with the shape measured at the contact patch"></svg>
          <figcaption><span id="wheelNote"></span><button type="button" class="link" id="wheelScale" hidden>True scale</button></figcaption>
        </figure>
      </div>
    </div>
    <div class="card" id="stretchCard">
      <h3>Steady stretches</h3><p class="cap">The wheel turning, outside every inflate and deflate · click a row to see it</p>
      <div class="tw"><table class="seqs" id="tStretch"></table></div>
    </div>
  </div>
</section>

<section id="seqs">
  <p class="eyebrow">Inflates &amp; deflates</p>
  <h2 id="seqH"></h2>
  <p class="sub" id="seqSub"></p>
  <div class="card" id="seqCard">
    <div class="legend">
      <span><i class="sw" style="background:var(--inf)"></i>Inflate</span>
      <span><i class="sw" style="background:var(--def)"></i>Deflate</span>
    </div>
    <h3>How long each one took</h3><p class="cap">From the command to where the pressure stopped moving</p>
    <div class="chart md"><canvas id="cS" aria-label="Duration of each inflate and deflate"></canvas></div>
    <div class="tw"><table class="seqs" id="tSeq"></table></div>
  </div>
</section>

<section id="commands">
  <p class="eyebrow">Commands</p>
  <h2 id="cmdH"></h2>
  <p class="sub" id="cmdSub"></p>
  <div class="card" id="cmdCard"><ol class="cmds" id="cmdList"></ol></div>
</section>

<section id="details">
  <p class="eyebrow">For engineers</p>
  <h2>The numbers behind it.</h2>
  <details><summary>Every inflate and deflate</summary><div class="dc"><table id="tFull"></table></div></details>
  <details><summary>Commands as logged</summary><div class="dc"><table id="tCmd"></table></div></details>
  <details><summary>Load algo with the IMU</summary><div class="dc" id="imuBody"></div></details>
  <details><summary>Messages from the unit</summary><div class="dc"><h4>How often</h4><table id="tRxN"></table><h4>Events</h4><table id="tRx"></table></div></details>
  <details><summary>About this log</summary><div class="dc"><ul id="dataNotes"></ul></div></details>
  <details><summary>How the numbers were made</summary><div class="dc"><ul id="notes"></ul></div></details>
</section>
</main>

<footer><div class="wrap" id="foot"></div></footer>

<script>
const D = __DATA__;
const $ = id => document.getElementById(id);
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const C = {inf:css('--inf'), def:css('--def'), leak:css('--leak'), mark:css('--mark'), ink:css('--ink'), ink2:css('--ink2'), ink3:css('--ink3'), grid:css('--grid'), cur:css('--cur')};
const LN = D.log_notes || null, MK = LN ? LN.marks || [] : [];
const RM = matchMedia('(prefers-reduced-motion: reduce)').matches;
const KIND = {INF:'Inflate', DEF:'Deflate'};
const KCOL = {INF:C.inf, DEF:C.def, STOP:C.ink, KEEP:C.ink2};
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const pad = n => String(n).padStart(2,'0');
const mss = s => { s = Math.round(Math.abs(s)); const h = Math.floor(s/3600), m = Math.floor(s%3600/60);
  return h ? `${h}:${pad(m)}:${pad(s%60)}` : `${m}:${pad(s%60)}`; };
const dur = s => s == null ? '—' : (s < 60 ? `${s.toFixed(s < 10 ? 1 : 0)} s` : mss(s));
const clock = t => { const s = Math.floor(D.day0 + t) % 86400; return `${pad(Math.floor(s/3600))}:${pad(Math.floor(s%3600/60))}:${pad(s%60)}`; };
const sgn = (v,d) => v == null ? '—' : (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(d);
const fx = (v,d) => v == null ? '—' : String(v.toFixed(d)).replace('-', '−');
const alpha = (hex, a) => { const n = parseInt(hex.slice(1), 16); return `rgba(${n>>16&255},${n>>8&255},${n&255},${a})`; };

// ---- charts: quiet axes, horizontal grid only, no animation on data ----
Chart.defaults.font.family = css('--font');
Chart.defaults.font.size = innerWidth < 640 ? 12 : 13;
Chart.defaults.color = C.ink2;
Chart.defaults.borderColor = C.grid;
Object.assign(Chart.defaults.plugins.tooltip, {backgroundColor:'rgba(255,255,255,0.97)', titleColor:C.ink, bodyColor:C.ink,
  borderColor:'rgba(0,0,0,0.1)', borderWidth:1, padding:10, cornerRadius:10, displayColors:false, caretSize:0});
Chart.defaults.plugins.tooltip.bodyFont = {size:13, weight:'500'};

let U, charts = [], lines = [], X = {min:0, max:1};
const pts = a => a.map(p => ({x:p[0], y:p[1]}));
function tick(v){ const span = X.max - X.min;
  if(span >= 20) return mss(v);
  const s = Math.max(0, v), m = Math.floor(s/60); return `${m}:${(s%60).toFixed(1).padStart(4,'0')}`; }
function lineOpts(unit, d, top){
  return {responsive:true, maintainAspectRatio:false, animation:false, parsing:false, normalized:true,
    layout:{padding:{top:top||0}}, interaction:{mode:'nearest', axis:'x', intersect:false},
    elements:{point:{radius:0, hitRadius:6, hoverRadius:4, hoverBorderWidth:2, hoverBackgroundColor:'#fff'}, line:{borderWidth:2}},
    scales:{x:{type:'linear', min:X.min, max:X.max, grid:{display:false}, border:{color:C.grid}, ticks:{maxTicksLimit:8, maxRotation:0, callback:tick}},
            y:{grid:{color:C.grid}, border:{display:false}, ticks:{maxTicksLimit:5}, afterFit:sc => { sc.width = 58; }}},
    plugins:{legend:{display:false}, tooltip:{callbacks:{title:()=>'', label:it=>`${clock(it.parsed.x)} · ${mss(it.parsed.x)} in · ${fx(it.parsed.y,d)} ${typeof unit === 'function' ? unit() : unit}`}}}};
}
const ds = (data, color, extra) => Object.assign({data, borderColor:color, backgroundColor:color, showLine:true, spanGaps:false}, extra||{});

// inflate / deflate shading, on every timeline chart
const bands = {id:'bands', beforeDatasetsDraw(ch){
  const {ctx, chartArea:a, scales:{x}} = ch; ctx.save();
  for(const s of U.seqs){
    const x1 = Math.max(x.getPixelForValue(s.band0), a.left), x2 = Math.min(x.getPixelForValue(s.te), a.right);
    if(x2 <= x1) continue;
    ctx.fillStyle = alpha(s.kind === 'INF' ? C.inf : C.def, s.kind === 'INF' ? .09 : .11);
    ctx.fillRect(x1, a.top, Math.max(1, x2-x1), a.bottom-a.top);
  }
  ctx.restore(); }};
// commands (dashed, labelled above the plot) and targets, on the pressure chart
const marks = {id:'marks', afterDatasetsDraw(ch){
  const {ctx, chartArea:a, scales:{x,y}} = ch; ctx.save();
  ctx.lineWidth = 1.5; ctx.setLineDash([5,4]);
  for(const s of U.seqs){
    if(s.target == null) continue;
    const yy = y.getPixelForValue(s.target), x1 = Math.max(x.getPixelForValue(s.band0), a.left), x2 = Math.min(x.getPixelForValue(s.te), a.right);
    if(x2 <= x1 || yy < a.top || yy > a.bottom) continue;
    ctx.strokeStyle = C.ink; ctx.beginPath(); ctx.moveTo(x1, yy); ctx.lineTo(x2, yy); ctx.stroke();
  }
  ctx.font = `600 11px ${css('--font')}`; ctx.textAlign = 'center'; ctx.textBaseline = 'bottom';
  let lastRight = -1e9;
  for(const c of U.cmds){
    const px = x.getPixelForValue(c.t);
    if(px < a.left || px > a.right) continue;
    const prog = c.kind === 'PROGRAM';
    ctx.setLineDash(prog ? [1,3] : [4,4]); ctx.lineWidth = prog ? 1 : 1.25;
    ctx.strokeStyle = prog ? C.ink3 : alpha(KCOL[c.kind] || C.ink3, .85);
    ctx.beginPath(); ctx.moveTo(px, a.top); ctx.lineTo(px, a.bottom); ctx.stroke();
    if(prog || !c.short) continue;
    const w = ctx.measureText(c.short).width;
    if(px - w/2 < lastRight + 6 || px - w/2 < 0 || px + w/2 > ch.width) continue;
    ctx.fillStyle = C.ink2; ctx.fillText(c.short, px, a.top - 4); lastRight = px + w/2;
  }
  ctx.restore(); }};
// the user's time marks: a numbered line on every timeline chart (the numbers of the Notes card's list)
const userMarks = {id:'userMarks', afterDatasetsDraw(ch){
  if(!MK.length) return;
  const {ctx, chartArea:a, scales:{x}} = ch; ctx.save();
  ctx.font = `700 10px ${css('--font')}`; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  MK.forEach((m, k) => {
    const px = x.getPixelForValue(m.t);
    if(px < a.left || px > a.right) return;
    ctx.strokeStyle = C.mark; ctx.lineWidth = 1.5; ctx.setLineDash([]);
    ctx.beginPath(); ctx.moveTo(px, a.top + 9); ctx.lineTo(px, a.bottom); ctx.stroke();
    ctx.fillStyle = C.mark; ctx.beginPath(); ctx.arc(px, a.top + 9, 9, 0, Math.PI*2); ctx.fill();
    ctx.fillStyle = '#fff'; ctx.fillText(String(k + 1), px, a.top + 9.5);
  });
  ctx.restore(); }};
const zero = {id:'zero', beforeDatasetsDraw(ch){
  const {ctx, chartArea:a, scales:{y}} = ch, yy = y.getPixelForValue(0);
  if(yy < a.top || yy > a.bottom) return;
  ctx.save(); ctx.strokeStyle = C.ink3; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(a.left, yy); ctx.lineTo(a.right, yy); ctx.stroke(); ctx.restore(); }};

// ---- zoom: one x range for the three timeline charts; y follows what is visible ----
function lower(arr, v){ let lo = 0, hi = arr.length; while(lo < hi){ const m = (lo+hi) >> 1; if(arr[m].x < v) lo = m+1; else hi = m; } return lo; }
function visible(data, a, b, out){ for(let i = lower(data, a); i < data.length && data[i].x <= b; i++) if(data[i].y != null) out.push(data[i].y); return out; }
function fitY(L, a, b){
  const v = [];
  L.ch.data.datasets.forEach((d, i) => { if(L.ch.isDatasetVisible(i)) visible(d.data, a, b, v); });
  if(L.extra) v.push(...L.extra(a, b));
  const sc = L.ch.options.scales.y;
  if(!v.length){ sc.min = sc.max = undefined; return; }
  v.sort((p, q) => p - q);
  let lo = L.robust ? v[Math.floor(v.length*.005)] : v[0], hi = L.robust ? v[Math.ceil(v.length*.995) - 1] : v[v.length-1];
  if(L.zero){ lo = Math.min(lo, 0); hi = Math.max(hi, 0); }
  if(hi - lo < L.minSpan){ const m = (hi + lo)/2; lo = m - L.minSpan/2; hi = m + L.minSpan/2; }
  const pad = (hi - lo) * .08; sc.min = lo - pad; sc.max = hi + pad;
}
function setRange(a, b){
  const T = U.dur;
  if(b - a < 2){ const m = (a+b)/2; a = m - 1; b = m + 1; }
  a = Math.max(0, a); b = Math.min(T, b);
  X = {min:a, max:b};
  for(const L of lines){ const sx = L.ch.options.scales.x; sx.min = a; sx.max = b; fitY(L, a, b); L.ch.update('none'); }
  $('reset').hidden = a <= 0.001 && b >= T - 0.001;
}
function hover(v){
  for(const L of lines){
    const xh = L.box.querySelector('.xh'), ch = L.ch, a = ch.chartArea;
    const px = v == null ? -1 : ch.scales.x.getPixelForValue(v);
    if(v == null || px < a.left || px > a.right){ xh.hidden = true; continue; }
    Object.assign(xh.style, {left:px + 'px', top:a.top + 'px', height:(a.bottom - a.top) + 'px'}); xh.hidden = false;
  }
}
function dragZoom(L){
  const ch = L.ch, cv = ch.canvas, sel = L.box.querySelector('.sel');
  let x0 = null, drag = false, pid = null;
  const cx = e => e.clientX - cv.getBoundingClientRect().left;
  const clampA = px => Math.min(Math.max(px, ch.chartArea.left), ch.chartArea.right);
  cv.onpointerdown = e => { if(e.button !== 0) return; const px = cx(e);
    if(px < ch.chartArea.left || px > ch.chartArea.right) return; x0 = px; drag = false; pid = e.pointerId; };
  cv.onpointermove = e => {
    const px = cx(e); hover(ch.scales.x.getValueForPixel(px));
    if(x0 === null) return;
    if(!drag && Math.abs(px - x0) > 10){ drag = true; cv.setPointerCapture(pid); }
    if(!drag) return;
    const a = clampA(Math.min(px, x0)), b = clampA(Math.max(px, x0));
    Object.assign(sel.style, {left:a + 'px', width:(b - a) + 'px', top:ch.chartArea.top + 'px', height:(ch.chartArea.bottom - ch.chartArea.top) + 'px'});
    sel.hidden = false;
  };
  cv.onpointerup = e => {
    const marks_ = marking && ch === wCh;                                    // Mark shapes: the dip chart marks
    if(x0 !== null && drag){ const px = cx(e), xs = ch.scales.x;
      const a = xs.getValueForPixel(clampA(Math.min(px, x0))), b = xs.getValueForPixel(clampA(Math.max(px, x0)));
      if(marks_) addShape(a, b); else setRange(a, b); }
    else if(x0 !== null){ const t = ch.scales.x.getValueForPixel(cx(e));
      if(!(marks_ && selectShapeAt(t))) pickAt(t); }                         // a click: that moment's tire shape
    x0 = null; drag = false; sel.hidden = true;
  };
  cv.onpointercancel = () => { x0 = null; drag = false; sel.hidden = true; };
  cv.onpointerleave = () => { if(x0 === null) hover(null); };
  cv.ondblclick = () => setRange(0, U.dur);
}
function zoomTo(a, b){ setRange(a, b); $('timeline').scrollIntoView({behavior: RM ? 'auto' : 'smooth', block:'start'}); }

// ---- tire shape: the Load Algo page's dips over the whole log ----
// Pinned shapes: violet / aqua / magenta (validated as a set), each with its own dash as the second encoding.
const PIN = [{c:'#6250d6', dash:[], css:'solid'}, {c:'#1baf7a', dash:[8,4], css:'dashed'}, {c:'#e87ba4', dash:[2,3], css:'dotted'}];
let snapI = 0, pins = [], shapeCh = null, wCh = null, wMode = 'w';
const snaps = () => (U.tire && U.tire.ok && U.tire.snaps) || [];
function nearestSnap(t){ const S = snaps(); let best = 0;
  S.forEach((s, i) => { if(Math.abs(s.t - t) < Math.abs(S[best].t - t)) best = i; }); return best; }
function pickAt(t){ if(snaps().length) setSnap(nearestSnap(t)); }
const pickMark = {id:'pick', afterDatasetsDraw(ch){
  const S = snaps(); if(!S.length) return;
  const {ctx, chartArea:a, scales:{x}} = ch, px = x.getPixelForValue(S[snapI].t);
  if(px < a.left || px > a.right) return;
  ctx.save(); ctx.strokeStyle = C.ink2; ctx.lineWidth = 1.25; ctx.beginPath(); ctx.moveTo(px, a.top); ctx.lineTo(px, a.bottom); ctx.stroke(); ctx.restore(); }};
function rollMed(p, n){
  const out = [], h = n >> 1;
  for(let i = 0; i < p.length; i++){
    if(i && p[i].x - p[i-1].x > 5) out.push({x:(p[i].x + p[i-1].x)/2, y:null});
    const w = p.slice(Math.max(0, i-h), i+h+1).map(q => q.y).sort((a, b) => a - b);
    out.push({x:p[i].x, y:w[w.length >> 1]});
  }
  return out;
}
function dipSets(){
  const k = wMode === 'w' ? 1 : 2, p = U.tire.dip.map(x => ({x:x[0], y:x[k]}));
  return [ds(p, alpha(C.ink, .3), {showLine:false, pointRadius:2, pointHoverRadius:4}), ds(rollMed(p, 9), C.ink, {borderWidth:2})];
}
function setDipMode(m){
  wMode = m;
  document.querySelectorAll('#dipSeg button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.m === m)));
  $('dipCap').textContent = m === 'w' ? 'Width at half depth, in degrees of the wheel · one dot per dip, the line their running median'
                                      : 'Depth below the free level, mm · one dot per dip, the line their running median';
  if(wCh){ wCh.data.datasets = dipSets(); setRange(X.min, X.max); }
}
document.querySelectorAll('#dipSeg button').forEach(b => b.onclick = () => setDipMode(b.dataset.m));
const shapePts = s => s.x.map((x, j) => ({x, y:s.mm[j]}));
function shapeSets(){
  const S = snaps(), cur = S[snapI];
  const sets = pins.map(p => ds(shapePts(S[p.i]), PIN[p.slot].c, {borderDash:PIN[p.slot].dash, borderWidth:2}));
  if(cur.v){ const v = cur.v, e = Math.max(...cur.x.map(Math.abs));
    sets.push(ds([{x:-e, y:cur.free}, {x:v.c - v.h, y:cur.free}, {x:v.c, y:cur.free - v.d}, {x:v.c + v.h, y:cur.free}, {x:e, y:cur.free}],
                 C.ink3, {borderDash:[4,3], borderWidth:1.5})); }
  const e = Math.max(...cur.x.map(Math.abs));
  mine().forEach((sh, i) => { const R = mkResult(sh); if(!R || R.nums.F.m == null) return;
    const F = R.nums.F.m, pts = [], lo = [], hi = [], at = (g, v) => ({x:g, y:v});
    SE.grid.forEach((g, j) => { if(Math.abs(g) > e) return; const m = R.mean[j], d = R.sd[j];
      pts.push(at(g, m == null ? null : F + m)); lo.push(at(g, m == null ? null : F + m - d)); hi.push(at(g, m == null ? null : F + m + d)); });
    if(SHOW.noise) sets.push(ds(lo, 'transparent', {borderWidth:0, _band:1}),
              ds(hi, 'transparent', {borderWidth:0, fill:'-1', backgroundColor:alpha(mkCol(i), .16), _band:1}));
    const P = SHOW.pred && predOf(sh);
    if(P) sets.push(ds(SE.grid.map((g, j) => Math.abs(g) > e || P.curve[j] == null ? null : at(g, F + P.curve[j])).filter(Boolean),
                       mkCol(i), {borderWidth:1.75, borderDash:[6,4], _pred:1}));
    sets.push(ds(pts, mkCol(i), {borderWidth:i === mkSel ? 2.75 : 2})); });
  sets.push(ds(shapePts(cur), C.cur, {borderWidth:1.75}));
  return sets;
}

// ---- the tire shapes the user marks: ranges on the dip timeline, one shape each, the tire shape tool's engine
// (TS.rangeResult over this log's turns, U.tire.T). Saved: the log's Shapes sheet (and the library, this page).
const SE = D.engine, MKC = ['#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300'];   // validated order
const SERVED = location.protocol.startsWith('http'), MKEY = 'logview_shapes:' + D.file;
const SHP = {}, UN = {}, PRED = {}, SHOW = {noise:false, pred:true};
const pkey = (id, a, b) => `${id}|${(+a).toFixed(1)}|${(+b).toFixed(1)}`;
function takePred(saved){ Object.entries(saved || {}).forEach(([id, L]) => (L || []).forEach(x => { PRED[pkey(id, x.a, x.b)] = x.pred || null; })); }
D.units.forEach(u => takePred({[u.id]: (u.tire && u.tire.saved) || []}));
const predOf = sh => PRED[pkey(U.id, sh.a, sh.b)] || null;
D.units.forEach(u => { SHP[u.id] = ((u.tire && u.tire.saved) || []).map(x => ({a:x.a, b:x.b, label:x.label, g:x.g || 0})); });
let marking = false, mkSel = -1, mkDirty = false, LOCAL_SP = null;
let saveT = 0, saving = false, again = false, ver = 0;                 // the saving by itself (autoSave)
if(!SERVED){ try { const st = JSON.parse(localStorage.getItem(MKEY) || 'null');       // kept in this browser
  if(st && st.shapes){ Object.assign(SHP, st.shapes); mkDirty = !!st.dirty; }
  if(st && st.speeds) LOCAL_SP = st.speeds;
  if(st && st.units) Object.assign(UN, st.units); } catch(e){} }
const mine = () => (U && (SHP[U.id] || (SHP[U.id] = []))) || [];
const mkCol = i => MKC[i % MKC.length];
const mkCache = new Map();
function mkResult(sh){
  const T = U.tire && U.tire.T; if(!T) return null;
  const k = `${U.id}|${sh.a}|${sh.b}`;
  if(!mkCache.has(k)){ const R = TS.rangeResult(T, sh.a, sh.b, SE.keep, SE.grid.length); mkCache.set(k, Object.assign(R, meanShape(T, R.kept))); }
  return mkCache.get(k);
}
// As log_viewer.mean_shape (the saved shape): per angle the mean of the kept turns where enough reach it (3, and
// the tool's share of them), their spread (SD), and the shape's noise = the RMS of that SD over the angles.
function meanShape(T, kept){
  const need = Math.max(3, Math.ceil(SE.keep.share * kept.length)), mean = [], sd = [];
  for(let j = 0; j < SE.grid.length; j++){
    const v = []; for(const k of kept){ const x = T.prof[k][j]; if(x != null) v.push(x / 100); }
    if(v.length < need){ mean.push(null); sd.push(null); continue; }
    const m = v.reduce((a, b) => a + b, 0) / v.length;
    mean.push(m); sd.push(Math.sqrt(v.reduce((a, b) => a + (b - m) ** 2, 0) / (v.length - 1)));
  }
  const q = sd.filter(x => x != null);
  return {mean, sd, noise:q.length ? Math.sqrt(q.reduce((a, b) => a + b * b, 0) / q.length) : null};
}
const shapeBands = {id:'shapeBands', beforeDatasetsDraw(ch){
  const L = mine(); if(!L.length) return;
  const {ctx, chartArea:a, scales:{x}} = ch; ctx.save();
  ctx.font = `600 11px ${css('--font')}`; ctx.textBaseline = 'top';
  L.forEach((sh, i) => {
    const x1 = Math.max(x.getPixelForValue(sh.a), a.left), x2 = Math.min(x.getPixelForValue(sh.b), a.right);
    if(x2 <= x1) return;
    ctx.fillStyle = alpha(mkCol(i), i === mkSel ? .2 : .1); ctx.fillRect(x1, a.top, x2 - x1, a.bottom - a.top);
    ctx.fillStyle = mkCol(i); ctx.fillRect(x1, a.top, x2 - x1, 3);
    const lab = sh.label || `Shape ${i + 1}`;
    if(ctx.measureText(lab).width < x2 - x1 - 8) ctx.fillText(lab, x1 + 5, a.top + 7);
  });
  ctx.restore(); }};
function keepLocal(){ if(!SERVED){ try { localStorage.setItem(MKEY, JSON.stringify({shapes:SHP, speeds:SP, units:UN, dirty:true})); } catch(e){} } }
function mkChanged(){
  mkDirty = true; keepLocal(); autoSave();
  renderMk(); lines.forEach(L => L.ch.draw());
  if(snaps().length) setSnap(snapI);              // the shape chart, its legend, the wheel and the slider
}
function addShape(a, b){
  if(b - a < 2) return;                                   // a few seconds at least: a shape needs its turns
  const L = mine(); L.push({a:+a.toFixed(1), b:+b.toFixed(1), label:`Shape ${L.length + 1}`, g:0});
  mkSel = L.length - 1; setSnap(nearestSnap((a + b) / 2)); mkChanged();
}
function selectShapeAt(t){
  const k = mine().findIndex(sh => t >= sh.a && t <= sh.b);
  if(k < 0) return false;
  mkSel = k; setSnap(nearestSnap((mine()[k].a + mine()[k].b) / 2)); renderMk(); lines.forEach(L => L.ch.draw());
  return true;
}
function renderMk(){
  const has = !!(U.tire && U.tire.ok && U.tire.T && U.tire.dip.length > 1);
  $('markBtn').hidden = !has; $('mkBar').hidden = !has;
  $('boxW').classList.toggle('marking', has && marking);
  if(!has) return;
  $('markBtn').setAttribute('aria-pressed', String(marking));
  $('markBtn').textContent = marking ? 'Done marking' : 'Mark shapes';
  const L = mine();
  $('mkHint').textContent = marking ? 'Drag across the dip chart to mark a tire shape. Click a marked range to select it.'
    : L.length ? 'Your marked tire shapes. Click one to see it in the tire shape below.'
    : 'Mark shapes, then drag across the dip chart: each range you mark becomes one tire shape, measured over its turns.';
  $('mkChips').innerHTML = L.map((sh, i) => {
    const R = mkResult(sh), N = R && R.nums;
    const nums = N && N.depth.m != null ? `${fx(N.depth.m,1)} mm · ${fx(N.r50.m,0)}° · ${fx(N.rpm.m,0)} rpm${R.noise != null ? ` · ±${fx(R.noise,2)} mm` : ''}` : 'too few turns';
    return `<div class="chip" aria-current="${i === mkSel}"><button type="button" class="pick" data-k="${i}"><i style="background:${mkCol(i)}"></i>${clock(sh.a)}–${clock(sh.b)} · ${nums}</button>`
      + `<input data-k="${i}" value="${esc(sh.label)}" maxlength="80" aria-label="Name of shape ${i + 1}">`
      + `<button type="button" class="x" data-k="${i}" aria-label="Delete ${esc(sh.label || 'this shape')}">✕</button></div>`;
  }).join('');
  $('mkChips').querySelectorAll('.pick').forEach(b => b.onclick = () => { const sh = L[+b.dataset.k];
    mkSel = +b.dataset.k; setSnap(nearestSnap((sh.a + sh.b) / 2)); renderMk(); lines.forEach(x => x.ch.draw()); });
  $('mkChips').querySelectorAll('input').forEach(inp => inp.oninput = () => {
    L[+inp.dataset.k].label = inp.value; mkDirty = true; keepLocal(); $('mkSave').disabled = false;
    lines.forEach(x => x.ch.draw()); setSnap(snapI); setStatus(); autoSave(); });
  $('mkChips').querySelectorAll('.x').forEach(b => b.onclick = () => { L.splice(+b.dataset.k, 1); mkSel = -1; mkChanged(); });
  $('mkSave').textContent = 'Download shapes'; $('mkSave').hidden = SERVED;   // served: saved by themselves
  $('mkSave').disabled = false;
  setStatus();
}
function setStatus(){
  if(saving || saveT) saveState('Saving…');
  else if(mkDirty || spDirty) saveState(SERVED ? 'Not saved yet.'
    : 'Kept in this browser. Opened from the dashboard or TOOLS, they save by themselves into the log, the tire shape library and the Data Center.');
}

// ---- wheel speed: the IMU's (|gyro z| x the rolling radius) against the speeds set in the experiment; the radius is
// calibrated live (the slider, or a least-squares fit to the set speeds). Saved: the log's Speeds sheet.
const SP = {};
D.units.forEach(u => { const x = u.speeds || {};
  SP[u.id] = {steps:(x.steps || []).map(q => ({a:q.a, b:q.b, kmh:q.kmh})), r_m:x.r_m || null}; });
if(LOCAL_SP) Object.assign(SP, LOCAL_SP);
let spDirty = !!LOCAL_SP, vCh = null;
const SETTLE_S = 3;                               // a step's first seconds left out: the wheel is still getting there
const spU = () => SP[U.id] || (SP[U.id] = {steps:[], r_m:null});
const tireR = () => { const t = TS.parseTire((D.log_notes && D.log_notes.tire) || D.title); return t ? {r:t.R / 1000, txt:t.text} : null; };
const rNow = () => spU().r_m || (tireR() ? tireR().r : 0.52);
const kmhOf = (dps, r) => dps * Math.PI / 180 * r * 3.6;
function parseSchedule(txt){
  const steps = [], bad = [];
  const tm = x => x.split(':').map(Number).reduce((a, b) => a * 60 + b, 0);
  for(const line of txt.split(/\r?\n/)){
    const l = line.replace(/#.*/, '').trim();
    if(!l) continue;
    const m = /^(\d+(?::\d{1,2}){0,2}(?:\.\d+)?)\s*(?:[-–]\s*(\d+(?::\d{1,2}){0,2}(?:\.\d+)?))?[\s,;\t]+(\d+(?:\.\d+)?)\s*(?:km\s*\/?\s*h)?\s*$/i.exec(l);
    if(!m){ bad.push(l); continue; }
    steps.push({a:tm(m[1]), b:m[2] ? tm(m[2]) : null, kmh:+m[3]});
  }
  steps.sort((p, q) => p.a - q.a);
  steps.forEach((x, i) => { if(x.b == null) x.b = i + 1 < steps.length ? steps[i + 1].a : U.dur; });
  return {steps:steps.filter(x => x.b > x.a), bad};
}
const schedText = steps => steps.map(x => `${mss(x.a)}-${mss(x.b)} ${x.kmh}`).join('\n');
function inStep(x){ return U.V.filter(p => p[0] >= x.a + Math.min(SETTLE_S, (x.b - x.a) / 3) && p[0] <= x.b); }
function stepRows(r){
  return spU().steps.map(x => { const g = inStep(x).map(p => p[1]).sort((a, b) => a - b);
    const imu = g.length ? kmhOf(g[g.length >> 1], r) : null;
    return {...x, imu, err:imu != null && x.kmh ? (imu - x.kmh) / x.kmh * 100 : null}; });
}
function fitR(){                                  // least squares: v = omega * r over every sample in every step
  let sv = 0, ss = 0;
  for(const x of spU().steps){ if(!(x.kmh > 0)) continue;
    for(const p of inStep(x)){ const w = p[1] * Math.PI / 180; sv += w * x.kmh / 3.6; ss += w * w; } }
  return ss > 0 ? sv / ss : null;
}
function speedSets(){
  const r = rNow(), sets = [ds(U.V.map(p => ({x:p[0], y:kmhOf(p[1], r)})), C.ink, {borderWidth:1.75})];
  const st = []; spU().steps.forEach(x => { st.push({x:x.a, y:x.kmh}, {x:x.b, y:x.kmh}, {x:x.b, y:null}); });
  if(st.length) sets.push(ds(st, C.mark, {borderDash:[6,4], borderWidth:2}));
  return sets;
}
function renderSpeedInfo(){
  const r = rNow(), t = tireR(), rows = stepRows(r);
  $('spR').value = (r * 1000).toFixed(1);
  $('spRv').textContent = `${(r * 1000).toFixed(1)} mm`;
  $('spRsrc').textContent = spU().r_m ? `Calibrated here${t ? ` (the tire ${t.txt} says ${(t.r * 1000).toFixed(1)} mm)` : ''}.`
    : t ? `From the tire size, ${t.txt}.` : 'No tire size in the notes: the bus wheel, 295/80 R22.5.';
  $('spReset').hidden = !spU().r_m;
  $('spFit').disabled = !rows.some(x => x.imu != null);
  $('tSpeed').innerHTML = rows.length ? '<thead><tr><th>#</th><th>From – to</th><th>Set km/h</th><th>IMU km/h</th><th>IMU off by</th></tr></thead><tbody>'
    + rows.map((x, k) => `<tr><td>${k + 1}</td><td>${clock(x.a)} – ${clock(x.b)}</td><td class="big">${fx(x.kmh,1)}</td><td class="big">${fx(x.imu,1)}</td>`
      + `<td class="${x.err != null && Math.abs(x.err) > 5 ? 'bad' : ''}">${x.err == null ? '—' : sgn(x.err,1) + ' %'}</td></tr>`).join('') + '</tbody>' : '';
  if(vCh){ vCh.data.datasets = speedSets(); setRange(X.min, X.max); }
}
function spChanged(){ spDirty = true; keepLocal(); autoSave(); $('mkSave').disabled = $('spSave').disabled = false; setStatus(); renderSpeedInfo(); }
function renderSpeed(mk){
  const has = !!(U.V && U.V.length > 10);
  $('spWrap').hidden = !has; vCh = null;
  if(!has) return;
  vCh = mk('cV', {type:'scatter', plugins:[bands, userMarks], data:{datasets:speedSets()}, options:lineOpts('km/h', 1)}, {box:$('boxV'), minSpan:2});
  $('spText').value = schedText(spU().steps); $('spMsg').textContent = '';
  $('spFitMsg').textContent = '';
  $('spSave').textContent = 'Download'; $('spSave').hidden = SERVED; $('spSave').disabled = false;
  renderSpeedInfo();
}
let spT = 0;
$('spText').oninput = () => { clearTimeout(spT); spT = setTimeout(() => {
  const {steps, bad} = parseSchedule($('spText').value);
  spU().steps = steps;
  $('spMsg').textContent = bad.length ? `Not understood, left out: ${bad.slice(0, 3).join(' · ')}${bad.length > 3 ? ' …' : ''}` : (steps.length ? `${steps.length} speed${steps.length === 1 ? '' : 's'}` : '');
  spChanged(); }, 250); };
$('spFile').onclick = () => $('spFileIn').click();
$('spFileIn').onchange = async e => { const f = e.target.files[0]; if(!f) return;
  $('spText').value = await f.text(); e.target.value = ''; $('spText').oninput(); };
$('spR').oninput = () => { spU().r_m = +$('spR').value / 1000; spChanged(); };       // live: the chart follows the slider
$('spFit').onclick = () => { const r = fitR(); if(!r) return;
  const before = rNow(); spU().r_m = r;
  $('spFitMsg').textContent = `Fitted: ${(r * 1000).toFixed(1)} mm makes the IMU agree with the set speeds (it read ${sgn((before / r - 1) * 100, 1)} % before).`;
  spChanged(); };
$('spReset').onclick = () => { spU().r_m = null; $('spFitMsg').textContent = ''; spChanged(); };
$('markBtn').onclick = () => { marking = !marking; renderMk(); };
function saveBody(){ return {rel:(D.record && D.record.conditions && D.record.conditions.rel) || D.file, file:D.file,
                             shapes:SHP, speeds:SP, unit_names:UN}; }
// ---- the unit's given name (free text, the log's Notes sheet; by default the dashboard's, RX-1) and its id, apart:
// shown "RX-1 · 654B30". Rename changes the given name only; it saves with the shapes (the log, then the Data Center).
const reId = id => /^[0-9a-z]+$/i.test(id) ? new RegExp(`(^|[^0-9a-z])${id}(?![0-9a-z])`, 'ig') : /$^/;   // ids: hex
const givenName = (id, n) => String(n || '').replace(reId(id), '$1 ').replace(/\s{2,}/g, ' ').replace(/^[\s·\-_|,;:/()[\]]+|[\s·\-_|,;:/()[\]]+$/g, '');
function unitName(u){ return givenName(u.id, UN[u.id] || u.name); }
function unitLabel(u){ const n = unitName(u); return (n ? `${n} · ${u.id}` : u.id) + (u.sheet ? ` · ${u.sheet}` : ''); }
function showUnitName(){
  $('uName').textContent = unitLabel(U);
  document.querySelectorAll('#unitSeg button').forEach(b => { b.textContent = unitLabel(D.units[+b.dataset.i]); });
}
function doneRen(save){
  const i = $('uIn'); if(i.hidden) return;
  i.hidden = true; $('uName').hidden = $('uRen').hidden = false;
  const v = givenName(U.id, i.value).slice(0, 60);
  if(save && v && v !== unitName(U)){ UN[U.id] = v; showUnitName(); keepLocal(); autoSave(); setStatus(); }
}
$('uRen').onclick = () => { const i = $('uIn'); i.value = unitName(U); $('uName').hidden = $('uRen').hidden = true; i.hidden = false; i.focus(); i.select(); };
$('uIn').onkeydown = e => { if(e.key === 'Enter'){ e.preventDefault(); doneRen(true); } else if(e.key === 'Escape') doneRen(false); };
$('uIn').onblur = () => doneRen(true);
// ---- the campaign (campaigns.py): its folder's, or the one it was assigned to. Served by the dashboard, TOOLS or a
// laptop Data Center: saved into the log (POST /api/log_campaign); on the online Data Center: PUT /api/logs/<id>/specs.
const CLOUD_ID = (location.pathname.match(/^\/logs\/([^/]+)\/view$/) || [])[1];
const COND = (D.record && D.record.conditions) || {}, NEWC = '__new_campaign__';
let campNow = COND.campaign || '', campList = (D.campaigns || []).slice();
function campDraw(){
  const names = [...new Set([...campList, campNow].filter(Boolean))].sort((a, b) => a.localeCompare(b));
  $('campSel').innerHTML = (campNow ? '' : '<option value="">None</option>')
    + names.map(c => `<option${c === campNow ? ' selected' : ''}>${esc(c)}</option>`).join('')
    + (SERVED ? `<option value="${NEWC}">New campaign…</option>` : '');
  $('campSel').disabled = !SERVED;
  $('campPill').title = SERVED ? '' : 'Open this page from the dashboard, TOOLS or the Data Center to move it to another campaign';
}
function campSay(t){ $('campSt').textContent = t; }
async function campLoad(){
  if(!SERVED) return;
  try {
    const r = await fetch(CLOUD_ID ? `/api/campaigns?log=${encodeURIComponent(CLOUD_ID)}` : `/api/campaigns?rel=${encodeURIComponent(COND.rel || D.file)}`, {cache:'no-store'});
    if(!r.ok) return;
    const j = await r.json();
    campList = (j.campaigns || []).map(c => typeof c === 'string' ? c : c.name).filter(Boolean);
    if(j.current && j.current.campaign) campNow = j.current.campaign;
    campDraw();
  } catch(e){ /* the names the page was made with */ }
}
async function campSave(name){
  name = String(name || '').replace(/\s+/g, ' ').trim().slice(0, 80);
  if(!name || name === campNow){ campDraw(); return; }
  campSay('Saving…'); $('campSel').disabled = true;
  try {
    const r = CLOUD_ID
      ? await fetch(`/api/logs/${encodeURIComponent(CLOUD_ID)}/specs`, {method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify({campaign:name})})
      : await fetch('/api/log_campaign', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({rel:COND.rel || D.file, campaign:name})});
    const j = await r.json().catch(() => ({}));
    if(!r.ok || j.ok === false) throw new Error(j.error || `refused (${r.status})`);
    campNow = name; if(!campList.includes(name)) campList.push(name);
    campSay(CLOUD_ID ? `Moved to ${name}.` : `Moved to ${name}: saved in the log, on its way to the Data Center.`);
  } catch(e){ campSay(`Not moved: ${e.message || e}`); }
  campDraw();
}
function campNewOpen(on){
  $('campNew').hidden = !on; $('campPill').hidden = on;
  if(on){ $('campIn').value = ''; $('campIn').focus(); } else campDraw();
}
$('campSel').onchange = () => { const v = $('campSel').value; if(v === NEWC) campNewOpen(true); else campSave(v); };
$('campAdd').onclick = () => { const v = $('campIn').value; campNewOpen(false); campSave(v); };
$('campNo').onclick = () => campNewOpen(false);
$('campIn').onkeydown = e => { if(e.key === 'Enter'){ e.preventDefault(); $('campAdd').click(); } else if(e.key === 'Escape') campNewOpen(false); };
campDraw(); campLoad();

// ---- the tire (tires.py): a size and its volume from the list, or a new one. Saved the campaign's way: into the log
// (POST /api/log_tire, every unit's volume) or on the online Data Center (PUT /api/logs/<id>/specs).
const NEWT = '__new_tire__', tKey = s => String(s || '').replace(/\s+/g, '').toUpperCase();
let tireNow = {size:(D.log_notes && D.log_notes.tire) || '', L:(D.units.find(u => u.tire_l) || {}).tire_l || null};
let tireList = (D.tires || []).slice();
const tireTxt = t => `${t.size}${t.tire_l || t.L ? ` · ${+(t.tire_l || t.L)} L` : ''}`;
function tireDraw(){
  const list = tireList.slice();
  if(tireNow.size && !list.some(t => tKey(t.size) === tKey(tireNow.size))) list.push({size:tireNow.size, tire_l:tireNow.L});
  list.sort((a, b) => a.size.localeCompare(b.size));
  const miss = !tireNow.size || !tireNow.L;
  $('tireSel').innerHTML = (tireNow.size ? '' : `<option value="">${tireNow.L ? `Size missing · ${+tireNow.L} L` : 'Missing'}</option>`)
    + list.map(t => `<option value="${esc(t.size)}"${tKey(t.size) === tKey(tireNow.size) ? ' selected' : ''}>${esc(tireTxt(t))}</option>`).join('')
    + (SERVED ? `<option value="${NEWT}">New tire…</option>` : '');
  $('tireSel').disabled = !SERVED;
  $('tirePill').classList.toggle('miss', miss);
  $('tirePill').title = SERVED ? '' : 'Open this page from the dashboard, TOOLS or the Data Center to change its tire';
}
async function tireLoad(){
  if(!SERVED) return;
  try {
    const r = await fetch('/api/tires', {cache:'no-store'});
    if(!r.ok) return;
    tireList = ((await r.json()).tires || []).map(t => ({size:t.size, tire_l:t.tire_l}));
    tireDraw();
  } catch(e){ /* the list the page was made with */ }
}
async function tireSave(size, L, isNew){
  size = String(size || '').replace(/\s+/g, ' ').trim().slice(0, 60); L = Number(L);
  if(!size || !(L >= 1 && L <= 2000)){ campSay('A tire needs its size and its volume (1 to 2000 L).'); tireDraw(); return; }
  if(tKey(size) === tKey(tireNow.size) && L === +tireNow.L){ tireDraw(); return; }
  campSay('Saving the tire…'); $('tireSel').disabled = true;
  try {
    let r;
    if(CLOUD_ID){
      if(isNew){ r = await fetch('/api/tires', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({size, tire_l:L})});
                 if(!r.ok && r.status !== 409) throw new Error((await r.json().catch(() => ({}))).error || `refused (${r.status})`); }
      r = await fetch(`/api/logs/${encodeURIComponent(CLOUD_ID)}/specs`, {method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify({tire:size, tire_l:L})});
    } else r = await fetch('/api/log_tire', {method:'POST', headers:{'Content-Type':'application/json'},
                 body:JSON.stringify({rel:COND.rel || D.file, tire:size, tire_l:L, units:D.units.map(u => u.id), new:!!isNew})});
    const j = await r.json().catch(() => ({}));
    if(!r.ok || j.ok === false) throw new Error(j.error || `refused (${r.status})`);
    tireNow = {size, L};
    if(!tireList.some(t => tKey(t.size) === tKey(size))) tireList.push({size, tire_l:L});
    D.units.forEach(u => { u.tire_l = L; });
    campSay(CLOUD_ID ? `Tire set: ${size} · ${L} L.` : `Tire set: ${size} · ${L} L, saved in the log, on its way to the Data Center.`);
  } catch(e){ campSay(`Tire not set: ${e.message || e}`); }
  tireDraw();
}
function tireNewOpen(on){
  $('tireNew').hidden = !on; $('tirePill').hidden = on;
  if(on){ $('tireSzIn').value = ''; $('tireLIn').value = ''; $('tireSzIn').focus(); } else tireDraw();
}
$('tireSel').onchange = () => { const v = $('tireSel').value; if(v === NEWT) return tireNewOpen(true);
  const t = tireList.find(x => x.size === v); if(t) tireSave(t.size, t.tire_l, false); };
$('tireAdd').onclick = () => { const s = $('tireSzIn').value, L = $('tireLIn').value; tireNewOpen(false); tireSave(s, L, true); };
$('tireNo').onclick = () => tireNewOpen(false);
[$('tireSzIn'), $('tireLIn')].forEach(i => i.onkeydown = e => { if(e.key === 'Enter'){ e.preventDefault(); $('tireAdd').click(); } else if(e.key === 'Escape') tireNewOpen(false); });
tireDraw(); tireLoad();
$('mkSave').onclick = () => saveAll();
$('spSave').onclick = () => saveAll();
function saveState(t){ $('mkStatus').textContent = t; $('spStatus').textContent = t; }
// Served (dashboard / TOOLS / Data Center): each change is saved a second after the last one; one save at a time,
// a change during a save saves again after it. Opened as a file: kept in this browser, Download for the file.
function autoSave(){
  if(!SERVED) return;
  ver++; clearTimeout(saveT); saveState('Saving…');
  saveT = setTimeout(() => { saveT = 0; saveAll(); }, 1000);
}
addEventListener('beforeunload', e => { if(saving || saveT){ e.preventDefault(); e.returnValue = ''; } });
async function saveAll(){
  if(!SERVED){
    const blob = new Blob([JSON.stringify(saveBody(), null, 1)], {type:'application/json'});
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = `${D.title} shapes.json`;
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    return;
  }
  if(saving){ again = true; return; }
  saving = true; const v = ver; saveState('Saving…');
  try {
    const r = await fetch('/api/log_shapes', {method:'POST', headers:{'Content-Type':'application/json'},
                                              body:JSON.stringify(saveBody())});
    const j = await r.json();
    if(!j.ok) throw new Error(j.error || 'not saved');
    if(v === ver){ mkDirty = false; spDirty = false; }
    if(j.saved){ takePred(j.saved); if(snaps().length) setSnap(snapI); }     // the new shapes' predictions
    const at = new Date().toLocaleTimeString([], {hour:'2-digit', minute:'2-digit', second:'2-digit'});
    saveState(`Saved ${at}: the log, the tire shape library and this page${j.uploaded ? ', and the Data Center' : ''}.`);
  } catch(e){ saveState(`Not saved: ${e.message || e}`); }
  saving = false;
  if(again){ again = false; saveAll(); }
}

// ---- the bottom half of the wheel: the shape at the contact patch, around the wheel (TS.outline, 0 deg at the bottom)
// TS.outline closes a whole turn (Z): on half a wheel that would draw a chord across it, so it stays open here
let trueScale = false;
function drawWheel(){
  const svg = $('wheel'), S = snaps(), cur = S[snapI];
  if(!svg) return;
  if(!cur){ svg.innerHTML = ''; return; }
  const tire = TS.parseTire((D.log_notes && D.log_notes.tire) || D.title);
  const cx = 180, cy = 14, R = 168;
  const half = (g, v) => { const G = [], V = []; g.forEach((x, j) => { if(Math.abs(x) <= 92){ G.push(x); V.push(v[j]); } }); return [G, V]; };
  const items = [];
  pins.forEach(p => { const q = S[p.i]; items.push({c:PIN[p.slot].c, dash:PIN[p.slot].dash, w:1.75, gv:half(q.x, q.mm.map(m => m - q.free))}); });
  mine().forEach((sh, i) => { const Rr = mkResult(sh); if(!Rr || Rr.nums.F.m == null) return;
    const P = SHOW.pred && predOf(sh);
    if(P) items.push({c:mkCol(i), dash:[6, 4], w:1.5, gv:half(SE.grid, P.curve)});
    items.push({c:mkCol(i), dash:[], w:i === mkSel ? 2.75 : 2, gv:half(SE.grid, Rr.mean)}); });
  items.push({c:C.cur, dash:[], w:1.75, gv:half(cur.x, cur.mm.map(m => m - cur.free))});
  items.unshift(items.pop());                                 // the moment underneath, the marked shapes over it
  let deep = 1;
  items.forEach(it => it.gv[1].forEach(v => { if(v != null) deep = Math.max(deep, -v); }));
  const real = tire ? R / tire.R : null;                      // px per mm at true scale
  const sc = trueScale && real ? real : 0.18 * R / deep;
  $('wheelScale').hidden = !real; $('wheelScale').textContent = trueScale ? 'Exaggerated' : 'True scale';
  $('wheelNote').textContent = real ? (trueScale ? `True scale, ${tire.text}` : `Depth drawn ×${(sc / real).toFixed(0)}, ${tire.text}`)
                                    : 'Depth drawn larger than life (no tire size in the notes)';
  const arc = (rr, a0, a1) => { const pts = []; for(let g = a0; g <= a1; g += 2){ const th = g * Math.PI / 180;
    pts.push(`${(cx - rr * Math.sin(th)).toFixed(1)} ${(cy + rr * Math.cos(th)).toFixed(1)}`); } return pts; };
  const outer = arc(R, -92, 92), inner = arc(R - 5 * sc, -92, 92).reverse();
  const curV = items[0].gv;
  const near = curV[1].filter((v, j) => v != null && Math.abs(curV[0][j]) <= 25);
  const yG = cy + R + Math.min(0, ...near) * sc;
  let h = `<path d="M${outer.join('L')}L${inner.join('L')}Z" fill="${alpha(C.def, .09)}"/>`
        + `<path d="M${outer.join('L')}" fill="none" stroke="${C.ink3}" stroke-dasharray="3 4" stroke-width="1"/>`;
  items.forEach(it => { h += `<path d="${TS.outline(it.gv[0], it.gv[1], cx, cy, R, sc).replace(/Z$/, '')}" fill="none" stroke="${it.c}" stroke-width="${it.w}"`
    + ` stroke-linejoin="round"${it.dash.length ? ` stroke-dasharray="${it.dash.join(' ')}"` : ''}/>`; });
  h += `<text x="${cx}" y="${(Math.max(yG, cy + R) + 18).toFixed(1)}" text-anchor="middle" font-size="11" fill="${C.ink2}">contact patch</text>`
     + `<text x="${(cx + R * Math.sin(78 * Math.PI / 180) - 6).toFixed(1)}" y="${(cy + R * Math.cos(78 * Math.PI / 180) - 6).toFixed(1)}" text-anchor="end" font-size="10.5" fill="${C.ink3}">5 mm squish band</text>`;
  svg.innerHTML = h;
}
$('wheelScale').onclick = () => { trueScale = !trueScale; drawWheel(); };
function setSnap(i){
  const S = snaps(); if(!S.length) return;
  snapI = Math.max(0, Math.min(S.length - 1, i));
  const cur = S[snapI], rg = $('snapRange');
  rg.value = snapI; rg.style.setProperty('--pct', (S.length > 1 ? snapI / (S.length - 1) * 100 : 0) + '%');
  $('snapRead').innerHTML = `<b>${clock(cur.t)}</b> · ${mss(cur.t)} in · ${fx(cur.psi,1)} PSI · ${fx(cur.rpm,0)} rpm — ${U.tire.src === 'line' ? `${fx(cur.n,0)} revolutions folded` : `${cur.n} dips`}: `
    + `<b>${fx(cur.w,1)}°</b> wide at half depth, <b>${fx(cur.depth,1)} mm</b> deep`
    + (cur.v ? ` · closest V ${fx(cur.v.d,1)} mm × ±${fx(cur.v.h,1)}°` : '')
    + mine().map((sh, i) => cur.t >= sh.a && cur.t <= sh.b ? ` · <b style="color:${mkCol(i)}">in ${esc(sh.label || `Shape ${i + 1}`)}</b>` : '').join('');
  const lab = s => `${clock(s.t)} · ${fx(s.psi,1)} PSI`;
  $('shapeLegend').innerHTML = `<span><i class="ln"></i>${lab(cur)}</span><span><i class="dsh"></i>Closest V</span>`
    + mine().map((sh, i) => { const P = predOf(sh);
        return `<span><i class="ln" style="border-top:2.5px solid ${mkCol(i)}"></i>${esc(sh.label || `Shape ${i + 1}`)}, average${SHOW.noise ? ' ±1 SD' : ''}</span>`
          + (SHOW.pred && P ? `<span title="${esc(`From ${P.donor.label || 'a complete shape'} · ${P.donor.log || ''}, its ${P.K} harmonics of the wheel turn; misses the measured angles by ${fx(P.miss, 2)} mm`)}"><i class="ln" style="border-top:2px dashed ${mkCol(i)}"></i>predicted ${fx(P.depth, 1)} mm${P.whole ? ' (measured whole too)' : ''}</span>` : ''); }).join('')
    + (SHOW.pred && mine().length && !mine().some(predOf) ? `<span class="na">${SERVED ? 'Prediction: saving the shapes first…' : 'Prediction: open this page from the dashboard or TOOLS'}</span>` : '')
    + pins.map((p, k) => `<button type="button" data-k="${k}" aria-label="Remove ${lab(S[p.i])}"><i class="ln" style="border-top:2px ${PIN[p.slot].css} ${PIN[p.slot].c}"></i>${lab(S[p.i])}<span class="x">✕</span></button>`).join('');
  $('shapeLegend').querySelectorAll('button').forEach(b => b.onclick = () => { pins.splice(+b.dataset.k, 1); setSnap(snapI); });
  if(shapeCh){ shapeCh.data.datasets = shapeSets(); shapeCh.update('none'); }
  if(wCh) wCh.draw();
  drawWheel();
  snapSegs();
}
// The marked shapes on the shape slider: a shape's pictures (the slider's steps inside its range) in its colour on
// the track, its name above them. Thumb centre = 15 px + (width - 30 px) x the step's share, as the track is drawn.
function snapSegs(){
  const S = snaps(), n = S.length, rg = $('snapRange');
  if(!rg || !$('snapWrap')) return;
  const pos = f => `calc(15px + (100% - 30px) * ${f.toFixed(4)})`, segs = [], labs = [];
  if(n > 1) mine().forEach((sh, i) => {
    let i0 = S.findIndex(q => q.t >= sh.a), i1 = -1;
    S.forEach((q, k) => { if(q.t <= sh.b) i1 = k; });
    if(i0 < 0 || i1 < 0 || i1 < i0){ i0 = i1 = nearestSnap((sh.a + sh.b) / 2); }  // a range between two pictures
    const h = 0.5 / (n - 1), f0 = Math.max(0, i0 / (n - 1) - h), f1 = Math.min(1, i1 / (n - 1) + h), c = mkCol(i);
    segs.push([f0, `transparent ${pos(f0)}, ${c} ${pos(f0)}, ${c} ${pos(f1)}, transparent ${pos(f1)}`]);
    labs.push(`<span class="${snapI >= i0 && snapI <= i1 ? 'on' : ''}" style="left:${pos((f0 + f1) / 2)};color:${c}">${esc(sh.label || `Shape ${i + 1}`)}</span>`);
  });
  segs.sort((p, q) => p[0] - q[0]);
  rg.style.setProperty('--segs', segs.length ? `linear-gradient(to right, ${segs.map(x => x[1]).join(', ')})` : 'linear-gradient(transparent,transparent)');
  rg.style.setProperty('--trackfill', segs.length ? 'var(--line)' : 'var(--accent)');   // only the shapes in colour
  $('snapLabs').innerHTML = labs.join('');
  $('snapWrap').classList.toggle('has', labs.length > 0);
}
$('snapRange').oninput = e => setSnap(+e.target.value);
['noise', 'pred'].forEach(k => { const b = $(k + 'Tg');                 // the shape card's toggles
  b.onclick = () => { SHOW[k] = !SHOW[k]; b.setAttribute('aria-pressed', String(SHOW[k])); if(snaps().length) setSnap(snapI); }; });
$('pinBtn').onclick = () => {
  if(!snaps().length || pins.some(p => p.i === snapI)) return;
  if(pins.length === PIN.length) pins.shift();
  const free = [0, 1, 2].find(k => !pins.some(p => p.slot === k));
  pins.push({i:snapI, slot:free}); setSnap(snapI);
};
function renderTire(mk){
  const T = U.tire, A = T.ok ? T.all : null;
  pins = []; wCh = null; shapeCh = null;
  const hasDip = !!(A && T.dip.length > 1);
  $('dipWrap').hidden = !hasDip;
  if(hasDip){ wCh = mk('cW', {type:'scatter', plugins:[bands, pickMark, userMarks, shapeBands], data:{datasets:[]}, options:lineOpts(() => wMode === 'w' ? '° wide' : 'mm deep', 1)},
                       {box:$('boxW'), minSpan:2, robust:true}); setDipMode(wMode); }
  $('tireBody').hidden = !A;
  if(!A){
    $('tireH').textContent = 'No tire shape in this log.';
    $('tireSub').textContent = T.ok ? 'There is Load-Sense distance, but no dips: the wheel did not turn under the sensor.' : T.why;
  } else {
    const LINE = T.src === 'line';
    $('tireH').textContent = `${A.w.toFixed(1)}° of contact, ${A.depth.toFixed(1)} mm deep.`;
    $('tireSub').textContent = (LINE
      ? `The dashboard's live tire shape, run over the log: the unit's 20 Hz distance, each sample placed on the wheel by its gyro and folded over the last revolutions, one picture every 5 s: ${A.n} pictures at about ${fx(A.rpm,0)} rpm. `
      : `The Load Algo's dip trigger, as the dashboard runs it live, over the whole log: ${A.n} dips at about ${fx(A.rpm,0)} rpm. `)
      + 'The width is at half the dip\'s depth, in degrees of the wheel\'s turn, so a faster or slower wheel reads the same.';
    const st = (n, u, t, d) => `<div class="card stat"><div class="n">${n}<span class="u">${u}</span></div><div class="t">${t}</div><div class="d">${d}</div></div>`;
    $('tireStats').innerHTML = [
      LINE ? st(A.n, 'pictures', 'Built', `At about ${fx(A.rpm,0)} rpm, from the 20 Hz line (${fx(T.dist_hz,0)} distance samples a second); no Load-Sense needed.`)
           : st(A.n, 'dips', 'Measured', `At about ${fx(A.rpm,0)} rpm, from ${fx(T.dist_hz,0)} distance samples a second.`),
      st(A.w.toFixed(1), '°', 'Width at half depth', `${fx(A.w_ms,0)} ms of each turn; the median dip.`),
      st(A.depth.toFixed(1), 'mm', 'Depth', 'From the free level down to the dip\'s lowest point.'),
      st(A.free.toFixed(1), 'mm', 'Free level', 'Sensor to the tire where it is not squeezed.'),
    ].join('');
    const S = snaps();
    $('snapRange').max = Math.max(0, S.length - 1);
    $('pinBtn').hidden = !S.length;
    if(S.length){
      shapeCh = mk('cShape', {type:'scatter', data:{datasets:[]}, options:{responsive:true, maintainAspectRatio:false, animation:false, parsing:false,
        interaction:{mode:'nearest', axis:'x', intersect:false},
        elements:{point:{radius:0, hitRadius:6, hoverRadius:4, hoverBorderWidth:2, hoverBackgroundColor:'#fff'}, line:{borderWidth:2}},
        scales:{x:{type:'linear', grid:{display:false}, border:{color:C.grid}, ticks:{maxTicksLimit:9, maxRotation:0, callback:v => `${v}°`}},
                y:{grid:{color:C.grid}, border:{display:false}, ticks:{maxTicksLimit:5, callback:v => `${v} mm`}}},
        plugins:{legend:{display:false}, tooltip:{filter:it => !it.dataset._band, callbacks:{title:() => '', label:it => `${fx(it.parsed.x,1)}° from the centre · ${fx(it.parsed.y,1)} mm`}}}}});
      const first = T.stretches.length ? nearestSnap((T.stretches[0].t0 + T.stretches[0].t1) / 2) : 0;
      setSnap(first);
    } else $('snapRead').textContent = 'Too few dips in any 5 s for a picture.';
    $('stretchCard').hidden = !T.stretches.length;
    $('tStretch').innerHTML = '<thead><tr><th>#</th><th>From – to</th><th>Long</th><th>Dips</th><th>PSI</th><th>Unit °C</th><th>rpm</th><th>Width °</th><th>Width ms</th><th>Depth mm</th><th>Free mm</th></tr></thead><tbody>'
      + T.stretches.map((s, k) => `<tr><td><button type="button" data-k="${k}" aria-label="Show stretch ${k + 1}">${k + 1}</button></td>
          <td>${clock(s.t0)} – ${clock(s.t1)}</td><td>${dur(s.t1 - s.t0)}</td><td>${s.n}</td><td>${fx(s.psi,2)}</td><td>${fx(s.temp,1)}</td><td>${fx(s.rpm,0)}</td>
          <td class="big">${fx(s.w,1)}</td><td>${fx(s.w_ms,0)}</td><td class="big">${fx(s.depth,1)}</td><td>${fx(s.free,1)}</td></tr>`).join('') + '</tbody>';
    $('tStretch').querySelectorAll('button').forEach(b => b.onclick = () => { const s = T.stretches[+b.dataset.k];
      setSnap(nearestSnap((s.t0 + s.t1) / 2)); zoomTo(s.t0 - 5, s.t1 + 5); });
  }
  renderMk();                                    // the marked shapes of this unit (and the Mark button)
  const M = T.ok ? T.imu : null;
  $('imuBody').innerHTML = !M ? `<ul><li>${T.src === 'line' ? 'The tire shape above is from the 20 Hz line; the load algo needs the Load-Sense IMU stream.' : T.ok ? 'No IMU in this log.' : 'No Load-Sense data in this log.'} The load algo's own verdict (tools/Algo/egged_algo.py: ImuProcessor → DipTracker → LoadClassifier) needs the wheel angle from the IMU; the tire shape above uses the distance alone.</li></ul>`
    : `<table><tbody>
        <tr><td>Revolutions with a dip</td><td>${M.revs}</td></tr><tr><td>With a width</td><td>${M.usable}</td></tr><tr><td>Taken by the verdict</td><td>${M.accepted}</td></tr>
        ${M.levels.map((L, k) => `<tr><td>Dip width ${L} mm below the free level</td><td>${fx(M.w[k],2)}°</td></tr>`).join('')}
        <tr><td>Verdict</td><td>${esc(M.state)} · ${esc(M.level ?? '—')}</td></tr><tr><td>Change since the start</td><td>${M.delta == null ? '—' : sgn(M.delta,2) + '°'}</td></tr>
        <tr><td>Confidence</td><td>${esc(M.confidence ?? '—')}${M.pct == null ? '' : ` · ${M.pct} %`}</td></tr>
        <tr><td>Not taken, why</td><td class="mono">${esc(M.rejects.map(([k, n]) => `${k} ${n}`).join(' · ') || '—')}</td></tr></tbody></table>
       <ul><li>The levels are calibrated on the 24.09 bus front wheel: FULL = +${M.full}° of dip width. On another tire the change reads as dip width since the start of the log, not as a load.</li></ul>`;
}
const zoomSeq = s => { const p = Math.max(5, (s.te - s.band0) * .3); zoomTo(s.band0 - p, Math.max(s.te, s.t_end ?? s.te) + p); };
$('reset').onclick = () => setRange(0, U.dur);

// ---- one unit on the page ----
function render(i){
  U = D.units[i];
  marking = false; mkSel = -1;                  // a unit of its own: its own marked shapes and speeds
  document.querySelectorAll('#unitSeg button').forEach((b, k) => b.setAttribute('aria-pressed', String(k === i)));
  const S = U.sum;
  $('eyebrow').textContent = `Log · ${D.date} · ${clock(0)}`;
  doneRen(false); showUnitName();
  $('headline').textContent = U.headline;
  $('lead').textContent = U.lead;

  const stat = (n, u, t, d) => `<div class="card stat"><div class="n">${n}${u ? `<span class="u">${u}</span>` : ''}</div><div class="t">${t}</div><div class="d">${d}</div></div>`;
  const timeN = s => s == null ? ['<span class="na">—</span>', ''] : s < 60 ? [s.toFixed(s < 10 ? 1 : 0), 's'] : [mss(s), 'min'];
  const one = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
  const [iN, iU] = timeN(S.inf_dur), [dN, dU] = timeN(S.def_dur);
  $('stats').innerHTML = [
    stat(iN, iU, S.n_inf === 1 ? 'Inflate' : 'Average inflate', S.inf_dur == null ? 'No inflate in this log.' : `${one(S.n_inf, 'inflate')} · ${sgn(S.inf_rate,1)} PSI/min${S.n_inf > 1 ? ' on average' : ''}.`),
    stat(dN, dU, S.n_def === 1 ? 'Deflate' : 'Average deflate', S.def_dur == null ? 'No deflate in this log.' : `${one(S.n_def, 'deflate')} · ${sgn(S.def_rate,1)} PSI/min${S.n_def > 1 ? ' on average' : ''}.`),
    stat(`${S.p_min.toFixed(1)}–${S.p_max.toFixed(1)}`, 'PSI', 'Pressure', `Started at ${S.p_first.toFixed(1)}, ended at ${S.p_last.toFixed(1)} PSI.`),
    S.T_first == null ? stat('<span class="na">—</span>', '', 'Unit temperature', 'No temperature in this log.')
      : stat(sgn(S.T_last - S.T_first, 1), '°C', 'Unit temperature', `${S.T_first.toFixed(1)} → ${S.T_last.toFixed(1)} °C · low ${S.T_min.toFixed(1)}, high ${S.T_max.toFixed(1)}.`),
  ].join('');

  // timeline
  charts.forEach(c => c.destroy()); charts = []; lines = [];
  X = {min:0, max:U.dur};
  const mk = (id, cfg, L) => { const ch = new Chart($(id), cfg); charts.push(ch); if(L){ L.ch = ch; lines.push(L); dragZoom(L); } return ch; };
  mk('cP', {type:'scatter', plugins:[bands, marks, userMarks, shapeBands], data:{datasets:[ds(pts(U.P), C.ink)]}, options:lineOpts('PSI', 2, 18)},
     {box:$('boxP'), minSpan:.2, extra:(a, b) => U.seqs.filter(s => s.target != null && s.te >= a && s.band0 <= b).map(s => s.target)});
  const hasR = U.R.length > 1;
  $('boxR').hidden = !hasR; $('noR').hidden = hasR; $('rateLegend').hidden = !(hasR && U.L.length);
  if(hasR){
    const sets = [ds(pts(U.R), C.ink, {borderWidth:1.75})];
    if(U.L.length) sets.push(ds(pts(U.L), C.leak, {borderDash:[6,4], hidden:true}));
    const rc = mk('cR', {type:'scatter', plugins:[bands, zero, userMarks], data:{datasets:sets}, options:lineOpts('PSI/min', 2)}, {box:$('boxR'), minSpan:1, robust:true, zero:true});
    const lb = $('leakBtn'); lb.setAttribute('aria-pressed', 'false');
    lb.onclick = () => { const on = lb.getAttribute('aria-pressed') !== 'true'; lb.setAttribute('aria-pressed', String(on));
      rc.setDatasetVisibility(1, on); setRange(X.min, X.max); };
  }
  const hasT = U.T.length > 0;
  $('boxT').hidden = !hasT; $('noT').hidden = hasT;
  if(hasT) mk('cT', {type:'scatter', plugins:[bands, userMarks], data:{datasets:[ds(pts(U.T), C.ink, {borderWidth:2})]}, options:lineOpts('°C', 1)}, {box:$('boxT'), minSpan:1});
  renderSpeed(mk);
  renderTire(mk);
  setRange(0, U.dur);

  // inflates & deflates
  const sq = U.seqs;
  $('seqCard').hidden = !sq.length;
  const part = (n, d, k) => n ? `${n === 1 ? (k === 'INF' ? 'The inflate' : 'The deflate') : (k === 'INF' ? 'Inflates' : 'Deflates')} in ${d == null ? '—' : dur(d)}` : '';
  $('seqH').textContent = sq.length ? [part(S.n_inf, S.inf_dur, 'INF'), part(S.n_def, S.def_dur, 'DEF')].filter(Boolean).join(', ') + '.' : 'No inflate or deflate.';
  $('seqSub').textContent = sq.length ? 'Each bar is one inflate or deflate, from the command to where the pressure stopped moving. Click a bar or a number to see it on the timeline.'
    : 'The unit stayed out of the inflate and deflate states for the whole log.';
  if(sq.length){
    mk('cS', {type:'bar', data:{labels:sq.map(s => s.n), datasets:[{data:sq.map(s => s.dur ?? 0),
        backgroundColor:sq.map(s => s.kind === 'INF' ? C.inf : C.def), borderRadius:4, borderSkipped:'start', maxBarThickness:44}]},
      options:{responsive:true, maintainAspectRatio:false, animation:false, interaction:{mode:'index', intersect:false},
        scales:{x:{grid:{display:false}, border:{color:C.grid}, ticks:{maxRotation:0, autoSkip:true}},
                y:{beginAtZero:true, grid:{color:C.grid}, border:{display:false}, ticks:{maxTicksLimit:5, callback:v => mss(v)}}},
        plugins:{legend:{display:false}, tooltip:{callbacks:{
          title:it => { const s = sq[it[0].dataIndex]; return `${KIND[s.kind]} ${s.n} · ${clock(s.t_cmd ?? s.ts)}`; },
          label:it => { const s = sq[it.dataIndex];
            return [`${fx(s.p0,2)} → ${fx(s.p1,2)} PSI${s.target != null ? ` (target ${fx(s.target,2)})` : ''}`,
                    `${dur(s.dur)} · ${sgn(s.rate,2)} PSI/min`, s.ended]; }}}},
        onHover:(e, els) => { e.native.target.style.cursor = els.length ? 'pointer' : 'default'; },
        onClick:(e, els) => { if(els.length) zoomSeq(sq[els[0].index]); }}});
    const hasMap = sq.some(s => s.map && s.map.exp != null);
    const mapTd = s => { const m = s.map || {};
      if (m.exp == null) return `<td title="${esc(m.why || '')}">—</td><td>—</td>`;
      const v = m.vs == null ? '<span title="outside the pressures the map was measured at">outside</span>' : `${m.vs > 0 ? '+' : ''}${m.vs.toFixed(0)} %`;
      return `<td>${(s.kind === 'DEF' ? -m.exp : m.exp).toFixed(2)}</td><td>${v}</td>`; };
    $('tSeq').innerHTML = '<thead><tr><th>#</th><th>What</th><th>At</th><th>From → to</th><th>Target</th><th>Time</th><th>PSI/min</th><th title="The system\'s map so far (Inflate and deflate performance), for this tire\'s volume">Map PSI/min</th><th title="This run\'s rate against the map, the median over its pressures">vs map</th><th>Ended</th></tr></thead><tbody>'
      + sq.map((s, k) => `<tr><td><button type="button" data-k="${k}" aria-label="Show ${KIND[s.kind].toLowerCase()} ${s.n} on the timeline">${s.n}</button></td>
        <td><span class="kd"><i style="background:${s.kind === 'INF' ? C.inf : C.def}"></i>${KIND[s.kind]}</span></td><td>${clock(s.t_cmd ?? s.ts)}</td>
        <td>${fx(s.p0,2)} → ${fx(s.p1,2)}</td><td>${fx(s.target,2)}</td><td class="big">${dur(s.dur)}</td><td>${sgn(s.rate,2)}</td>${mapTd(s)}<td class="end">${esc(s.ended)}</td></tr>`).join('') + '</tbody>'
      + `<caption style="caption-side:bottom;text-align:left;font-size:.82rem;color:var(--ink2);padding-top:8px">${U.tire_l && U.perf_system
          ? `Map: ${esc(U.perf_system)} for a ${U.tire_l} L tire, from the logs before this one.${hasMap ? '' : ' No map for this system yet.'}`
          : 'No tire volume or system for this unit: set them in the Data Center (Performance) to compare with the map.'}</caption>`;
    $('tSeq').querySelectorAll('button').forEach(b => b.onclick = () => zoomSeq(sq[+b.dataset.k]));
  } else $('tSeq').innerHTML = '';

  // commands
  const cm = U.cmds, nCmd = S.n_cmd, nProg = S.n_prog;
  $('cmdH').textContent = nCmd ? `${one(nCmd, 'command')} sent.` : (nProg ? 'Program marks only.' : 'No commands in this log.');
  $('cmdSub').textContent = cm.length ? `In the order they were sent${nProg ? `, with ${one(nProg, 'program mark')}` : ''}. Click one to see it on the timeline.` : 'Nothing was sent to this unit while the log was on.';
  $('cmdCard').hidden = !cm.length;
  $('cmdList').innerHTML = cm.map((c, k) => `<li class="${c.kind === 'PROGRAM' ? 'prog' : ''}"><span class="tm">${clock(c.t)}</span><span class="rel">${mss(c.t)} in</span>
      <button type="button" class="w" data-k="${k}"><i style="background:${c.kind === 'PROGRAM' ? C.ink3 : (KCOL[c.kind] || C.ink3)}"></i><span>${esc(c.words)}</span></button></li>`).join('');
  $('cmdList').querySelectorAll('button').forEach(b => b.onclick = () => { const t = cm[+b.dataset.k].t; zoomTo(t - 30, t + 60); });

  // for engineers
  const row = cells => `<tr>${cells.map(c => `<td>${c}</td>`).join('')}</tr>`;
  $('tFull').innerHTML = '<thead><tr><th class="l">#</th><th class="l">What</th><th>Command</th><th>State</th><th>Flow start</th><th>Response</th><th>End</th><th>Time</th><th>Flow</th><th>State time</th><th>From</th><th>To</th><th>Target</th><th>To − target</th><th>PSI/min</th><th>Settle</th><th>Unit °C</th><th class="l">Ended</th><th>Re-sent</th><th class="l">Command</th></tr></thead><tbody>'
    + sq.map(s => `<tr><td>${s.n}</td><td class="l">${KIND[s.kind]}</td><td>${s.t_cmd == null ? '—' : clock(s.t_cmd)}</td><td>${clock(s.ts)}</td>
        <td>${s.t_flow == null ? '—' : clock(s.t_flow)}</td><td>${s.resp == null ? '—' : s.resp.toFixed(2) + ' s'}</td><td>${clock(s.t_end)}</td>
        <td>${dur(s.dur)}</td><td>${dur(s.flow)}</td><td>${dur(s.state_s)}</td><td>${fx(s.p0,3)}</td><td>${fx(s.p1,3)}</td><td>${fx(s.target,2)}</td>
        <td>${s.err == null ? '—' : sgn(s.err,3)}</td><td>${sgn(s.rate,2)}</td><td>${s.settle ? `${sgn(s.settle[0],3)} in ${s.settle[1]} s` : '—'}</td>
        <td>${s.T0 == null ? '—' : `${fx(s.T0,1)} → ${fx(s.T1,1)}`}</td><td class="l">${esc(s.ended)}</td><td>${s.resent || ''}</td><td class="l">${esc(s.cmd || '—')}</td></tr>`).join('') + '</tbody>';
  $('tCmd').innerHTML = '<thead><tr><th class="l">Time</th><th>In</th><th class="l">As logged</th></tr></thead><tbody>'
    + (cm.length ? cm.map(c => `<tr><td>${clock(c.t)}</td><td>${mss(c.t)}</td><td class="mono">${esc(c.raw)}</td></tr>`).join('') : row(['—','','No commands'])) + '</tbody>';
  $('tRxN').innerHTML = '<thead><tr><th class="l">Message (numbers as #)</th><th>Times</th></tr></thead><tbody>'
    + (U.rx_counts.length ? U.rx_counts.map(([m, n]) => `<tr><td class="mono">${esc(m)}</td><td>${n}</td></tr>`).join('') : row(['No messages', ''])) + '</tbody>';
  $('tRx').innerHTML = '<thead><tr><th class="l">Time</th><th>In</th><th class="l">Message (not the status / compressor lines)</th></tr></thead><tbody>'
    + (U.rx_events.length ? U.rx_events.map(([t, m]) => `<tr><td>${clock(t)}</td><td>${mss(t)}</td><td class="mono">${esc(m)}</td></tr>`).join('') : row(['—','','None'])) + '</tbody>';
  $('dataNotes').innerHTML = [`File: ${esc(D.file)}. Log from ${clock(0)} to ${clock(U.dur)} (${mss(U.dur)}).`, ...U.notes.map(esc),
    ...U.gaps.map(([t, g]) => `Pressure gap at ${clock(t)}: ${dur(g)}.`)].map(x => `<li>${x}</li>`).join('');
}

// ---- page ----
document.title = `${D.title} · Log view`;
$('navTitle').textContent = D.title;
$('navTitle').title = D.file;
$('notes').innerHTML = D.notes.map(n => `<li>${esc(n)}</li>`).join('');
// the user's notes (the log's Notes sheet), the same for every unit: they share one time axis
if(LN && (LN.purpose || LN.important || MK.length)){
  $('lnCard').hidden = false;
  const put = (id, v) => { $(id).hidden = !v; $(id).querySelector('p').textContent = v || ''; };
  put('lnPurpose', LN.purpose); put('lnImportant', LN.important);
  $('lnMarks').hidden = !MK.length;
  $('lnList').innerHTML = MK.map((m, k) => `<li><span class="tm">${clock(m.t)}</span><span class="rel">${mss(m.t)} in</span>
      <button type="button" class="w" data-k="${k}"><span class="mk">${k + 1}</span><span>${esc(m.text)}</span></button></li>`).join('');
  $('lnList').querySelectorAll('button').forEach(b => b.onclick = () => { const t = MK[+b.dataset.k].t; zoomTo(t - 30, t + 60); });
}
$('foot').textContent = `Whilx Inc. · Log view · ${D.date} · made ${D.made}`;
if(D.units.length > 1){
  const seg = $('unitSeg'); seg.hidden = false;
  seg.innerHTML = D.units.map((u, i) => `<button type="button" data-i="${i}">${esc(unitLabel(u))}</button>`).join('');
  seg.querySelectorAll('button').forEach(b => b.onclick = () => render(+b.dataset.i));
}
render(0);
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
