"""tools_hub.py - the Whilx tool page: every tool the team built, what it does, what it needs, and an Open button;
and every dashboard log in Software/LOGS, to look at one or compare several in each log analysis.

    TOOLS.bat                                   finds Python, installs the missing packages (--missing), runs this
    py tools\\Hub\\tools_hub.py                  the page on http://127.0.0.1:5070 (first free port, never 5000)
        --no-open                               start it without opening the browser
    py tools\\Hub\\tools_hub.py --checks         run every check in turn, then print one PASS / FAIL table

Each tool starts in its own console window (cmd /k) from the repo root, with the Python that runs this page. The
window stays open after a script ends, so its output can be read. A tool with a page of its own that is already
running is not started twice: its page opens. Closing this page or its window leaves the tools already started
running. The dashboard is not here: RUN.bat starts it.

The logs (log_library.py): one card per dashboard log, from the tools' own caches, with the logs recorded today on
top, Read for the logs not read yet, and Add a log to copy a new recording into a LOGS folder. A log opens in the log
viewer, its rates on the rate map, or its tire shapes in the tire picker; ticked logs compare in each of them.

A new tool: one entry in TOOLS below.
"""
import sys
sys.dont_write_bytecode = True      # the repo tracks some .pyc files: leave them as they are

import argparse
import datetime as dt
import html
import importlib.util
import json
import os
import re
import socket
import subprocess
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
import whilx_paths  # noqa: E402
SW = whilx_paths.SW   # the software: the bench tools, tools/Algo, WP2 run from there
PORT = 5070                          # 5070-5076; 5077 is the tire tools', 5078 the performance tool's, 5000 the dashboard's
APP = "whilx-tools"
# the packages the tools import beyond the standard library: {module: pip name} (TOOLS.bat installs the missing)
NEEDS = {"numpy": "numpy", "openpyxl": "openpyxl", "serial": "pyserial"}

GROUPS = [
    ("logs", "Log analysis", "Each one reads the dashboard logs in Software/LOGS; no hardware. Pick logs below to open "
                             "one or compare several in any of them."),
    ("bench", "Bench windows", "Live windows for boards on the bench. Each one finds its board or adapter by itself."),
    ("gen", "Generators and reports", "Each one writes its files, prints what it did, and stops."),
    ("checks", "Checks and laptop helpers", "Each check prints its results and ends with PASS or FAIL. "
                                            "Run all checks runs them one after the other."),
]

LOGS = "Software/LOGS"
TIRE_WEB = dict(port=5077, app="tire-profiles")
PERF_WEB = dict(port=5078, app="perf-tool")
DC_WEB = dict(port=5080, app="data-center")


def _t(id, group, name, what, opens, needs, writes, cmd, check=False, **kw):
    return dict(id=id, group=group, name=name, what=what, opens=opens, needs=needs, writes=writes, cmd=cmd,
                check=check, **kw)


TOOLS = [
    # ---------------------------------------------------------------- log analysis (one colour each)
    _t("log_viewer", "logs", "Log viewer",
       "What happened in a log: every unit's commands, pressure, PSI/min and temperature, and each inflate and "
       "deflate with its time. Pick logs below, or open any file on this laptop here.",
       "A file dialog, then a page in the browser", f"A log (.xlsx / .csv), from {LOGS} or anywhere",
       "'<log> view.html' next to the log (from here; the logs below write nothing)", ["log_viewer.py"],
       color="viewer", viz="viewer", button="Open a file…"),
    _t("tire_profiles", "logs", "Tire shape picker",
       "Every Load-Sense log that shows the wheel turning, by campaign and kind of test. Mark the tire's shapes, save "
       "them and compare them across logs; the predicted dip shows dashed.",
       "A page in the browser (port 5077)", LOGS, "tools/TireShape/catalog.json and shapes/", ["tire_profiles.py"],
       color="tire", viz="tire", web=TIRE_WEB),
    _t("perf_tool", "logs", "Inflate and deflate rates",
       "How fast the bus and private systems inflate and deflate at each pressure, learned from every log. Quick time "
       "from a start to a finish PSI, and an experiment program's step times and the battery left after it.",
       "A page in the browser (port 5078)", f"{LOGS} (the first start reads every log, about 15 min)",
       "tools/Perf/ (this laptop only)", ["perf_tool.py"], color="rates", viz="rates", web=PERF_WEB),
    _t("data_center", "logs", "Data Center",
       "Every log the dashboard sent and its analysis in one place: inflate and deflate rates, heat while inflating, "
       "tire shapes and their noise, pressure and temperature noise, and the IMU's speed against the speeds the log "
       "says. Upload from LOGS takes in the logs it does not have.",
       "A page in the browser (port 5080)", f"Logs sent by the dashboard when they stop, or from {LOGS}",
       "tools/DataCenter/store/ (this computer for now)", ["tools/DataCenter/data_center.py"], web=DC_WEB),
    _t("tire_predict", "logs", "Tire dip prediction",
       "The whole dip of each saved tire shape, predicted from the closest complete shape: measured against predicted "
       "for every shape, the settings to play with, the check, and the report (Write the report).",
       "The tire picker's Prediction page, in the browser", "The saved shapes (tools/TireShape/shapes)",
       "The report, on Write the report: tools/TireShape/reports/", ["tire_profiles.py", "--start", "/predict"],
       color="pred", viz="pred", web=dict(TIRE_WEB, start="/predict")),

    # ---------------------------------------------------------------- bench windows
    _t("board_io", "bench", "Board IO bench",
       "Bring-up bench for the ESP32-S3 boards: power, solenoids, compressors, I2C sensors, an ADC scope, and the CAN "
       "and BMS cards.",
       "A window", "A board flashed with PCB_Whilx_io or mitigation_io on USB; a CANable for the CAN cards",
       "board_io_cal.json", ["board_io_gui.py"]),
    _t("daly_bms", "bench", "Daly BMS on CAN",
       "A Daly BMS's live readings and settings: MOS switches, SOC, the alarms. Saves and burns defaults; every write "
       "asks first.",
       "A window", "A CANable 2.0 and a Daly BMS", "daly_bms_defaults.json (Save as defaults)", ["daly_bms_gui.py"]),
    _t("analog_monitor", "bench", "Analog monitor",
       "Live GPIO, ADC, temperature and IMU values of a test board (the older bench, March 2026).",
       "A window", "A board running src/tests/testNEW.cpp on USB", "Nothing", ["analog_monitor_gui.py"]),

    # ---------------------------------------------------------------- generators and reports
    _t("jd_demo", "gen", "John Deere demo file",
       "Builds the standalone John Deere demo page, one file to send by email.",
       "A console window", "Nothing", "dist/Whilx_JohnDeere_Demo.html and its .zip", ["tools/build_jd_demo.py"]),
    _t("wp2_programs", "gen", "WP2 bench programs",
       "Writes the WP2 Stellantis bench programs (TC-*), then runs each one offline as a self-check.",
       "A console window", "Nothing", "programs/WP2_Stellantis/WP2_TC-*.xlsx", ["tools/WP2/make_wp2_programs.py"]),
    _t("tire_standalone", "gen", "Tire shape standalone",
       "Rebuilds the one-file tire shape tool for laptops without the repo, with the shape library inside.",
       "A console window", "Nothing", "tools/TireShape/tire_shape_standalone.py",
       ["tools/TireShape/make_standalone.py"]),
    _t("algo_profiles", "gen", "Algo profiles",
       "One profile per recorded test: the input of the dummy simulator and of the algorithm runs.",
       "A console window", LOGS, "tools/Algo/profiles/<campaign>.json", ["tools/Algo/build_profiles.py"]),
    _t("algo_run", "gen", "Algo run over the recorded tests",
       "Runs the reference algorithm through every recorded test and prints what it found in each.",
       "A console window", LOGS, "tools/Algo/results/summary.csv", ["tools/Algo/run_profiles.py"]),
    _t("algo_sweep", "gen", "Profile sweep report",
       "Each recorded test's signals from start to end, and the sweep report.",
       "A console window", LOGS, f"tools/Algo/sweeps/ and {LOGS}/Profile_Sweep_Report.html",
       ["tools/Algo/sweep_profiles.py", "--report"]),
    _t("dip_shapes", "gen", "Dip shapes, 24.09",
       "The average contact-dip shape of each log in the 24.09 campaign.",
       "A console window", f"{LOGS} (24.09)", "tools/Algo/dip_shapes/ and tools/Algo/results/", ["tools/Algo/dip_shapes.py"]),
    _t("egged_report", "gen", "11.10 Egged: empty against full load",
       "The dip comparison report of the 11.10 Egged test.",
       "A console window", f"{LOGS}/11.10.26 Egged", "tools/Algo/results/11_10_egged_dip_comparison.html",
       ["tools/Algo/analyze_11_10_egged.py"]),
    _t("egged_compact", "gen", "11.10 Egged, compact",
       "The same comparison on one short page.",
       "A console window", f"{LOGS}/11.10.26 Egged", "tools/Algo/results/11_10_egged_dip_compact.html",
       ["tools/Algo/analyze_11_10_egged_compact.py"]),

    # ---------------------------------------------------------------- checks and laptop helpers
    _t("all_checks", "checks", "Run all checks",
       "Every check below, one after the other, then one PASS / FAIL table. Takes a few minutes (the Leak Mode check "
       "runs 200 noise seeds).",
       "A console window", "As each check below", "Nothing", ["tools/Hub/tools_hub.py", "--checks"]),
    _t("perf_verify", "checks", "Check: performance tool",
       "The rate map, the step times, the battery and the program runner of the performance tool.",
       "A console window", "tools/Perf/runs.json (start the performance tool once) and the 04.11 TC1 TC2 TC5 log",
       "Nothing", ["tools/Perf/perf_verify.py"], check=True),
    _t("to_software", "checks", "Check: the software's copy of the analysis",
       "The log viewer and the tire tools are edited in the Data Center; the software keeps an identical copy so the "
       "dashboard makes every page offline. Says which copies are out of date (py to_software.py copies them).",
       "A console window", "Whilx_Software beside this repo", "Nothing", ["to_software.py", "--check"], check=True),
    _t("v_inflate_safety", "checks", "Check: inflate safety",
       "The dashboard's inflate safety (max inflate time, cooldown) against a fake clock.",
       "A console window", "Nothing", "Nothing", ["tools/Algo/inflate_safety_verify.py"], check=True),
    _t("v3", "checks", "Check: temperature compensation", "The pressure's temperature compensation.",
       "A console window", "Nothing", "Nothing", ["tools/Algo/v3_temp_comp_verify.py"], check=True),
    _t("v5", "checks", "Check: dip tracker", "The DipTracker on made-up dips.",
       "A console window", "Nothing", "Nothing", ["tools/Algo/v5_dip_tracker_verify.py"], check=True),
    _t("v6", "checks", "Check: leak detection", "Leak detection on made-up pressure traces.",
       "A console window", "Nothing", "Nothing", ["tools/Algo/v6_leak_detection_verify.py"], check=True),
    _t("v7", "checks", "Check: pressure levels", "The pressure level thresholds.",
       "A console window", "Nothing", "Nothing", ["tools/Algo/v7_pressure_levels_verify.py"], check=True),
    _t("v8", "checks", "Check: IMU auto-calibration", "IMU auto-calibration on the 24.09 Egged logs.",
       "A console window", f"{LOGS} (24.09 Egged)", "Nothing", ["tools/Algo/v8_imu_auto_cal_verify.py"], check=True),
    _t("v9", "checks", "Check: Leak Mode, closed loop", "Leak Mode in a closed loop, 200 noise seeds per profile. Slow.",
       "A console window", LOGS, "Nothing", ["tools/Algo/v9_leak_mode_verify.py"], check=True),
    _t("v10", "checks", "Check: load levels", "The load levels, on the 24.09 logs.",
       "A console window", f"{LOGS} (24.09)", "Nothing", ["tools/Algo/v10_load_levels_verify.py"], check=True),
    _t("v11", "checks", "Check: Leak Mode top-up", "Leak Mode's top-up on the recorded Leak Mode tests.",
       "A console window", f"{LOGS} (14.10 LeakMode, 18.10 LeakMode LabTest)", "Nothing",
       ["tools/Algo/v11_leak_topup_verify.py"], check=True),
    _t("v12", "checks", "Check: program runner", "The dashboard's experiment program runner.",
       "A console window", "Software/Files for Code Development/Program Example.xlsx", "Nothing",
       ["tools/Algo/v12_program_verify.py"], check=True),
    _t("tpms_vendor", "checks", "Check: TPMS vendor copy",
       "The repo's copy of tpms_sensor.py is byte-identical to the original.",
       "A console window", "The original at C:\\development\\External TPMS\\Operational", "Nothing",
       ["tools/verify_tpms_vendor.py"], check=True),
    _t("tire_predict_check", "checks", "Tire dip prediction, leave-one-out",
       "How well each saved shape's dip is predicted without it. Prints the errors; no PASS or FAIL.",
       "A console window", "The saved shapes (tools/TireShape/shapes)", "Nothing", ["tire_predict.py", "--check"]),
    _t("cloud_check", "checks", "Cloud check",
       "Why does CLOUD not go online on this computer? Step by step, with a report (the same as RUN_CHECK.bat).",
       "A console window", "The network", "cloud_check_report.txt", ["RUN_CHECK.bat"]),
    _t("publish_units", "checks", "Publish units",
       "Brings this laptop's unit changes (units.local.json) into units.json on main. Shows what would change, asks "
       "Y / N, then commits and pushes (the same as PUBLISH_UNITS.bat).",
       "A console window", "The network and push rights to the repo", "dash/units.json (commit and push)",
       ["PUBLISH_UNITS.bat"]),
]
BY_ID = {t["id"]: t for t in TOOLS}

LEFT_OUT = ("Not here: the dashboard (RUN.bat); firmware uploads (flash_tool.py, boot_upload.py, the CP2102N tools: "
            "ask before flashing a board); the RX-only dashboard (dash/web_dev.py); the tire shape standalone itself, "
            "which is for laptops without the repo; retired scripts (cloud_dashboard, ls_replay_demo, init_config, the "
            "src/ loggers); and the libraries the tools share.")
TIRE_PATH = re.compile(r"^/(predict|shape\?id=[A-Za-z0-9_]+|compare\?ids=[A-Za-z0-9_:,]+)$")


# ============================================================================ starting a tool
def _script(t):
    return REPO / t["cmd"][0] if (REPO / t["cmd"][0]).is_file() else SW / t["cmd"][0]


def _home(t):
    """The repo the tool lives in (its working folder): this one, or the software beside it."""
    return REPO if (REPO / t["cmd"][0]).is_file() else SW


def _available(t):
    return _script(t).is_file()


def _command_text(t):
    """The command as a person would type it at the repo root."""
    s = t["cmd"][0].replace("/", "\\")
    return " ".join([s if s.lower().endswith(".bat") else f"py {s}", *t["cmd"][1:]])


def _title(t):
    return "".join(c for c in f"Whilx - {t['name']}" if c not in '&|<>^"%')


def _cmdline(t, keep="/k", args=None):
    """cmd /k "title ... & "python" "script" args": cmd drops the outer quotes and runs the rest; /k keeps the
    window open when the tool ends."""
    script = _script(t)
    args = " ".join(t["cmd"][1:] if args is None else args)
    run = f'"{script}" {args}' if script.suffix.lower() == ".bat" else f'"{sys.executable}" "{script}" {args}'
    return f'cmd.exe {keep} "title {_title(t)} & {run.strip()}"'


def _running(web):
    """The base URL of the tool's page when it is already running (it answers /api/hello with its name), else None."""
    for p in range(web["port"], web["port"] + 4):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{p}/api/hello", timeout=0.5) as r:
                if json.loads(r.read().decode("utf-8")).get("app") == web["app"]:
                    return f"http://127.0.0.1:{p}/"
        except (OSError, ValueError):
            continue
    return None


def launch(t, start=None):
    """Start the tool in its own console window, which stays open when the tool ends. A tool whose page is already
    running gets its page opened instead (at start, a path on that page)."""
    if not _available(t):
        raise FileNotFoundError(f"{t['cmd'][0]} is not in this folder")
    web = t.get("web")
    start = start or (web or {}).get("start") or "/"
    if web:
        base = _running(web)
        if base:
            webbrowser.open(base + start.lstrip("/"))
            return dict(title=_title(t), opened=True)
    args = None
    if web and start != "/":
        args = [a for a in t["cmd"][1:] if a not in ("--start", "/predict")] + ["--start", start]
    subprocess.Popen(_cmdline(t, args=args), cwd=str(_home(t)), env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
                     creationflags=subprocess.CREATE_NEW_CONSOLE)
    return dict(title=_title(t), opened=False)


def start_data_center():
    """TOOLS.bat brings the Data Center up with the tools (its own window, no browser tab), so the logs the
    dashboard sends land in it. It keeps running when the tool page is closed; already running -> nothing."""
    t = BY_ID.get("data_center")
    if t is None or not _available(t) or _running(t["web"]):
        return
    subprocess.Popen(_cmdline(t, args=["--no-open"]), cwd=str(REPO), env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
                     creationflags=subprocess.CREATE_NEW_CONSOLE)
    print("Data Center started: http://127.0.0.1:5080/ (its own window)")


def run_checks():
    """Every check in turn, its output live, then one table. Exit 0 only when every check passed."""
    rows = []
    checks = [t for t in TOOLS if t["check"]]
    for i, t in enumerate(checks, 1):
        print(f"\n{'=' * 100}\n[{i}/{len(checks)}] {t['name']}   ({_command_text(t)})\n{'=' * 100}", flush=True)
        if not _available(t):
            rows.append((t["name"], "MISSING", 0.0))
            continue
        t0 = time.time()
        rc = subprocess.run([sys.executable, str(_script(t)), *t["cmd"][1:]], cwd=str(_home(t)),
                            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1")).returncode
        rows.append((t["name"], "PASS" if rc == 0 else f"FAIL (exit {rc})", time.time() - t0))
    w = max(len(r[0]) for r in rows)
    print(f"\n{'=' * 100}\nAll checks\n")
    for name, res, sec in rows:
        print(f"  {name:<{w}}  {res:<14} {sec:6.1f} s")
    bad = sum(1 for r in rows if r[1] != "PASS")
    print(f"\n{len(rows) - bad} of {len(rows)} passed" + (f", {bad} did not" if bad else ""))
    return 1 if bad else 0


# ============================================================================ the page
def page():
    keys = ("id", "group", "name", "what", "opens", "needs", "writes", "color", "viz", "button")
    data = dict(groups=[dict(id=g, name=n, sub=s) for g, n, s in GROUPS],
                tools=[dict({k: t.get(k) for k in keys}, cmd=_command_text(t), ok=_available(t)) for t in TOOLS],
                left_out=LEFT_OUT, date=dt.date.today().isoformat())
    return HTML.replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))


def _error_page(e):
    return (f"<!DOCTYPE html><meta charset=utf-8><title>Not opened</title><body style='font:16px system-ui;padding:40px;"
            f"background:#f5f5f7;color:#1d1d1f'><h2>That did not open</h2><p>{html.escape(str(e))}</p>"
            f"<p style='color:#6e6e73'>Close this tab and pick again on the tool page.</p>")


HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Whilx tools</title>
<style>
:root{
  color-scheme:light;
  --bg:#f5f5f7; --surface:#ffffff; --fill:#f0f0f3; --grid:#e8e8ed; --line:#d2d2d7;
  --ink:#1d1d1f; --ink2:#6e6e73; --ink3:#a1a1a6;
  --accent:#0071e3; --bad:#c9341f;
  --inf:#2a78d6; --def:#eb6834;                       /* inflate / deflate, as in every Whilx chart */
  /* one colour per log analysis (validated order: viewer, tire, rates, prediction); -ink is its text step (>= 5.6:1
     on its tint), -tint its surface */
  --viewer:#6250d6; --viewer-ink:#4433a8; --viewer-tint:#eceafa;
  --tire:#1baf7a;   --tire-ink:#0b6b49;   --tire-tint:#e4f5ef;
  --rates:#eda100;  --rates-ink:#855800;  --rates-tint:#fdf4e0;
  --pred:#e87ba4;   --pred-ink:#a5305e;   --pred-tint:#fceff4;
  --radius:22px;
  --shadow:0 1px 2px rgba(0,0,0,.04),0 8px 28px rgba(0,0,0,.06);
  --ease-out:cubic-bezier(.23,1,.32,1);
  --font:-apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI",system-ui,sans-serif;
  --mono:ui-monospace,"Cascadia Mono",Consolas,monospace;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font-family:var(--font);line-height:1.5;-webkit-font-smoothing:antialiased}
.wrap{max-width:1180px;margin:0 auto;padding:0 16px}
nav{position:sticky;top:0;z-index:20;background:rgba(245,245,247,.82);-webkit-backdrop-filter:saturate(180%) blur(20px);backdrop-filter:saturate(180%) blur(20px);border-bottom:1px solid rgba(0,0,0,.07)}
nav .wrap{display:flex;align-items:center;gap:20px;height:52px;overflow-x:auto;scrollbar-width:none}
nav .wrap::-webkit-scrollbar{display:none}
nav b{font-weight:600;white-space:nowrap}
nav a{color:var(--ink2);text-decoration:none;font-size:.85rem;white-space:nowrap}
nav .end{margin-left:auto;flex:none}
header{padding:52px 0 4px}
h1{font-size:clamp(2.2rem,6vw,3.4rem);line-height:1.05;letter-spacing:-.03em;margin:0 0 .3em}
.lead{font-size:clamp(1.05rem,2.2vw,1.3rem);color:var(--ink2);max-width:44em;margin:0;line-height:1.42}
section{padding-top:48px;scroll-margin-top:52px}
.eyebrow{font-size:.85rem;font-weight:600;color:var(--ink2);margin:0}
h2{font-size:clamp(1.5rem,3.5vw,2rem);letter-spacing:-.02em;margin:.1em 0 .2em}
.sub{color:var(--ink2);margin:0 0 18px;max-width:48em}
button,.btn{font:inherit;font-size:.9rem;font-weight:600;border:0;border-radius:980px;padding:8px 18px;cursor:pointer;background:var(--accent);color:#fff;text-decoration:none;display:inline-flex;align-items:center;gap:6px;transition:transform .16s var(--ease-out),background-color .16s}
button:active,.btn:active{transform:scale(.97)}
button:disabled{background:var(--fill);color:var(--ink3);cursor:default;transform:none}
button.quiet{background:var(--fill);color:var(--ink)}
button:focus-visible,.btn:focus-visible,a:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.state{font-size:.82rem;color:var(--ink2);min-width:0}
.state.bad{color:var(--bad)}
/* tool cards */
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,320px),1fr));gap:16px}
.card{background:var(--surface);border-radius:var(--radius);box-shadow:var(--shadow);padding:20px 22px;display:flex;flex-direction:column;gap:10px;min-width:0}
.card h3{font-size:1.05rem;letter-spacing:-.01em;margin:0}
.card p{margin:0;font-size:.93rem}
dl{margin:0;display:grid;grid-template-columns:auto 1fr;gap:3px 12px;font-size:.83rem}
dt{color:var(--ink2)}
dd{margin:0;min-width:0;overflow-wrap:anywhere}
code{font-family:var(--mono);font-size:.78rem;color:var(--ink2);overflow-wrap:anywhere}
.row{display:flex;align-items:center;gap:12px;margin-top:auto;padding-top:6px;flex-wrap:wrap}
.tc{padding:0;overflow:hidden}
.tc .pic{background:var(--ct);padding:16px 18px 10px;min-height:136px;display:flex;flex-direction:column;justify-content:flex-end}
.tc .pic .cap{font-size:.74rem;color:var(--ci);font-weight:600;margin:4px 0 0;opacity:.9}
.tc .body{padding:16px 22px 20px;display:flex;flex-direction:column;gap:10px;flex:1}
.tc h3{display:flex;align-items:center;gap:8px}
.tc h3 i{width:10px;height:10px;border-radius:50%;background:var(--c);flex:none}
.tc .go{background:var(--ci)}
.grid.big{grid-template-columns:repeat(auto-fill,minmax(min(100%,270px),1fr))}
svg.viz{width:100%;height:auto;display:block;overflow:visible}
svg.viz text{font-size:10px;fill:var(--ink2);font-variant-numeric:tabular-nums}
svg.viz .gl{stroke:var(--grid);stroke-width:1}
svg.viz .run{stroke-width:2.4;stroke-linecap:round;fill:none}
svg.viz .hold{stroke:var(--ink3);stroke-width:1;stroke-dasharray:1.5 3;fill:none}
svg.viz .meas{stroke:var(--tire);stroke-width:2.2;fill:none;stroke-linejoin:round;stroke-linecap:round}
svg.viz .pred{stroke:var(--pred);stroke-width:1.8;fill:none;stroke-dasharray:5 4;stroke-linejoin:round}
.tc .pic svg.viz text{fill:var(--ci)}
.tc .pic svg.viz .gl{stroke:rgba(0,0,0,.08)}
.skel{height:92px;border-radius:12px;background:rgba(255,255,255,.55)}
/* the logs */
.today{background:var(--surface);border-radius:var(--radius);box-shadow:var(--shadow);padding:16px 20px;display:flex;flex-wrap:wrap;align-items:center;gap:10px 16px;margin:0 0 18px}
.today b{font-weight:650}
.today .chips{display:flex;flex-wrap:wrap;gap:6px}
.today .chip{font-size:.8rem;background:var(--fill);border-radius:999px;padding:4px 10px;max-width:22em;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.today .grow{flex:1;min-width:12em}
.ctlrow{display:flex;flex-wrap:wrap;gap:10px 12px;align-items:center;margin:0 0 12px}
select,input.search,input.txt{font:inherit;font-size:.95rem;color:var(--ink);background:var(--surface);border:0;border-radius:11px;padding:9px 12px;box-shadow:var(--shadow);min-width:0}
input.search{flex:1;min-width:12em;max-width:26em}
.kinds{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 18px}
.kinds button{font-size:.8rem;font-weight:500;padding:6px 12px;background:var(--fill);color:var(--ink)}
.kinds button[aria-pressed="true"]{background:var(--ink);color:#fff}
.kinds .sep{width:1px;background:var(--line);margin:4px 4px}
.count{font-size:.85rem;color:var(--ink2);font-variant-numeric:tabular-nums}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,330px),1fr));gap:14px}
.lc{background:var(--surface);border-radius:20px;box-shadow:var(--shadow);padding:16px 18px 16px;display:flex;flex-direction:column;gap:8px;min-width:0;position:relative;transition:box-shadow .16s}
.lc.picked{box-shadow:0 0 0 2px var(--ink),var(--shadow)}
.lc .when{font-size:.76rem;color:var(--ink2);font-weight:600;padding-right:84px;display:flex;gap:6px;align-items:center;flex-wrap:wrap}
.lc .new{font-size:.7rem;font-weight:700;color:#fff;background:var(--ink);border-radius:6px;padding:1px 6px}
.lc h3{font-size:1.02rem;margin:0;overflow-wrap:anywhere}
.lc .pk{position:absolute;top:12px;right:14px;display:flex;align-items:center;gap:6px;font-size:.78rem;color:var(--ink2);cursor:pointer;padding:4px 2px}
.lc .pk input{width:17px;height:17px;accent-color:var(--ink);margin:0}
.tags{display:flex;flex-wrap:wrap;gap:5px}
.tags span{font-size:.72rem;background:var(--fill);border-radius:7px;padding:2px 7px;color:var(--ink2)}
.tags span.sys{background:var(--ink);color:#fff}
.facts{font-size:.83rem;color:var(--ink2);font-variant-numeric:tabular-nums;display:flex;flex-wrap:wrap;gap:2px 12px}
.mk{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:5px;vertical-align:-.5px}
.mk.inf{background:var(--inf)}.mk.def{background:var(--def)}
.pics{display:grid;gap:6px}
.pics.two{grid-template-columns:1fr 1fr}
.pics .pl{font-size:.7rem;color:var(--ink2);margin:0 0 2px;font-weight:600}
.acts{display:flex;flex-wrap:wrap;gap:6px;margin-top:auto;padding-top:4px}
.ab{font-size:.8rem;font-weight:600;padding:6px 12px;border-radius:999px;background:var(--ct);color:var(--ci);text-decoration:none;border:0;cursor:pointer;display:inline-flex;align-items:center;gap:6px;transition:transform .16s var(--ease-out),filter .16s}
.ab i{width:7px;height:7px;border-radius:50%;background:var(--c)}
.ab:active{transform:scale(.97)}
.ab.off{background:var(--fill);color:var(--ink3);cursor:default}
.ab.off i{background:var(--ink3)}
@media (hover:hover) and (pointer:fine){.ab:not(.off):hover{filter:brightness(.96)}}
.viewer{--c:var(--viewer);--ci:var(--viewer-ink);--ct:var(--viewer-tint)}
.tire{--c:var(--tire);--ci:var(--tire-ink);--ct:var(--tire-tint)}
.rates{--c:var(--rates);--ci:var(--rates-ink);--ct:var(--rates-tint)}
.pred{--c:var(--pred);--ci:var(--pred-ink);--ct:var(--pred-tint)}
.more{text-align:center;margin:16px 0 0}
.empty{color:var(--ink2)}
/* the compare bar */
.pickbar{position:fixed;left:50%;bottom:16px;transform:translateX(-50%);z-index:30;background:rgba(29,29,31,.94);color:#fff;border-radius:20px;padding:10px 12px 10px 18px;display:flex;align-items:center;gap:10px 12px;flex-wrap:wrap;max-width:calc(100vw - 32px);box-shadow:0 10px 40px rgba(0,0,0,.25);animation:rise .22s var(--ease-out)}
.pickbar[hidden]{display:none}
.pickbar .what{font-size:.88rem;font-weight:600;white-space:nowrap}
.pickbar .ab{font-size:.82rem}
.pickbar .ab.off{background:rgba(255,255,255,.12);color:rgba(255,255,255,.45)}
.pickbar .x{background:transparent;color:rgba(255,255,255,.75);font-weight:500;padding:6px 10px}
@keyframes rise{from{opacity:0;transform:translate(-50%,12px)}to{opacity:1;transform:translate(-50%,0)}}
/* adding a log */
dialog{border:0;border-radius:22px;box-shadow:0 20px 60px rgba(0,0,0,.25);padding:24px;width:min(560px,calc(100vw - 32px));color:var(--ink)}
dialog::backdrop{background:rgba(0,0,0,.28)}
dialog h2{font-size:1.4rem;margin:0 0 4px}
.drop{border:2px dashed var(--line);border-radius:16px;padding:22px;text-align:center;color:var(--ink2);margin:14px 0;cursor:pointer;transition:border-color .16s,background-color .16s}
.drop.over{border-color:var(--ink);background:var(--fill)}
.drop b{color:var(--ink)}
.flist{font-size:.85rem;margin:6px 0 0;color:var(--ink)}
.where{display:grid;gap:8px;margin:6px 0 16px}
.where label{display:flex;align-items:center;gap:8px;font-size:.9rem}
.where select,.where input.txt{flex:1;box-shadow:none;background:var(--fill)}
.dlgrow{display:flex;gap:10px;justify-content:flex-end;align-items:center;flex-wrap:wrap}
.note{color:var(--ink2);font-size:.88rem;max-width:52em;margin:40px 0 0}
footer{color:var(--ink3);font-size:.8rem;padding:40px 0 96px}
.gone{text-align:center;padding:120px 16px;color:var(--ink2)}
@media (prefers-reduced-motion:reduce){button,.btn,.ab{transition:none}.pickbar{animation:none}}
</style>
</head>
<body>
<nav><div class="wrap"><b>Whilx tools</b><a href="#logs">Log analysis</a><a href="#picker">Logs</a><span id="links"></span>
  <span class="end"><button class="quiet" id="quit">Quit</button></span></div></nav>
<main class="wrap" id="main">
  <header>
    <h1>Whilx tools</h1>
    <p class="lead">Every tool the team built, in one place. Pick one and it starts in its own window; close that
      window to stop it. Below them, every dashboard log: open one, or tick a few and compare them. The dashboard is
      not here: RUN.bat starts it.</p>
  </header>
  <section id="logs"></section>
  <section id="picker">
    <p class="eyebrow">Software/LOGS</p>
    <h2>Pick a log, or compare several.</h2>
    <p class="sub">Every dashboard log, newest first. Each card shows its inflates and deflates (<span class="mk inf"></span>inflate,
      <span class="mk def"></span>deflate) and, where the wheel turned under the sensor, the tire's dip. Tick up to six logs to compare them.</p>
    <div class="today" id="today"><span class="state">Opening the log library…</span></div>
    <div class="ctlrow"><select id="camp" aria-label="Campaign"></select>
      <input class="search" id="q" type="search" placeholder="Search names, units, folders" aria-label="Search the logs">
      <span class="count" id="count"></span></div>
    <div class="kinds" id="kinds" role="group" aria-label="Filter the logs"></div>
    <div class="cards" id="cards"></div>
    <p class="more" id="moreP" hidden><button class="quiet" id="more">Show more</button></p>
  </section>
  <div id="groups"></div>
  <p class="note" id="left"></p>
  <footer id="foot"></footer>
</main>
<div class="pickbar" id="pickbar" hidden role="region" aria-label="Compare the picked logs"></div>
<dialog id="addDlg" aria-labelledby="addH">
  <h2 id="addH">Add a log</h2>
  <p class="sub" style="margin:0">A log recorded by the dashboard (.xlsx or .csv). It is copied into Software/LOGS and read,
    so it shows here with the others. Adding it to the dummy's test campaigns stays a separate step (/add-log).</p>
  <div class="drop" id="drop" tabindex="0" role="button" aria-label="Choose the log files"><b>Drop the log here</b><br>or click to choose it
    <input type="file" id="files" accept=".xlsx,.csv" multiple hidden><div class="flist" id="flist"></div></div>
  <div class="where">
    <label><input type="radio" name="wh" value="old" checked> Into <select id="fold" aria-label="LOGS folder"></select></label>
    <label><input type="radio" name="wh" value="new"> Into a new folder <input class="txt" id="newf" aria-label="New folder name"></label>
  </div>
  <div class="dlgrow"><span class="state" id="addSt" aria-live="polite"></span>
    <button class="quiet" id="addNo" type="button">Cancel</button><button id="addGo" type="button" disabled>Add</button></div>
</dialog>
<script>
const D = __DATA__;
const $ = id => document.getElementById(id);
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fx = (v, n = 1) => v == null ? '—' : (+v).toFixed(n);
const mss = s => { s = Math.round(s || 0); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };
const dmy = d => d ? d.slice(8, 10) + '.' + d.slice(5, 7) + '.' + d.slice(0, 4) : '';
const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
const cap = s => s ? s[0].toUpperCase() + s.slice(1) : s;
const CSSV = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const INF = CSSV('--inf'), DEF = CSSV('--def');

async function post(path, body) {
  const r = await fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body || {})});
  const j = await r.json().catch(() => ({ok:false, error:'no answer'}));
  if (!r.ok || !j.ok) throw new Error(j.error || r.statusText);
  return j;
}

/* ---------------------------------------------------------------- pictures, drawn from the logs' own numbers */
function stepsSVG(units, W = 320, H = 92, label = true) {
  const st = units.flatMap(u => u.steps);
  if (!st.length) return '';
  const L = label ? 30 : 4, R = 4, T = 6, B = label ? 15 : 4;
  const t1 = Math.max(...st.map(s => s[0] + s[1])) || 1;
  let lo = Math.min(...st.flatMap(s => [s[2], s[3]])), hi = Math.max(...st.flatMap(s => [s[2], s[3]]));
  if (hi - lo < 1) { lo -= .5; hi += .5; }
  const X = t => (L + t / t1 * (W - L - R)).toFixed(1), Y = p => (T + (hi - p) / (hi - lo) * (H - T - B)).toFixed(1);
  let o = `<svg class="viz" viewBox="0 0 ${W} ${H}" role="img" aria-label="Inflates and deflates: pressure against time">`;
  if (label) o += `<line class="gl" x1="${L}" x2="${W - R}" y1="${Y(hi)}" y2="${Y(hi)}"/><line class="gl" x1="${L}" x2="${W - R}" y1="${Y(lo)}" y2="${Y(lo)}"/>`
    + `<text x="${L - 4}" y="${+Y(hi) + 3}" text-anchor="end">${fx(hi, 0)}</text><text x="${L - 4}" y="${+Y(lo) + 3}" text-anchor="end">${fx(lo, 0)}</text>`
    + `<text x="${L}" y="${H - 2}">PSI · 0:00</text><text x="${W - R}" y="${H - 2}" text-anchor="end">${mss(t1)}</text>`;
  units.forEach(u => {
    let prev = null;
    u.steps.slice().sort((a, b) => a[0] - b[0]).forEach(s => {
      if (prev) o += `<path class="hold" d="M${X(prev[0])} ${Y(prev[1])}L${X(s[0])} ${Y(s[2])}"/>`;
      o += `<path class="run" stroke="${s[4] > 0 ? INF : DEF}" d="M${X(s[0])} ${Y(s[2])}L${X(s[0] + s[1])} ${Y(s[3])}"><title>${s[4] > 0 ? 'Inflate' : 'Deflate'} ${fx(s[2])} → ${fx(s[3])} PSI in ${mss(s[1])}, at ${mss(s[0])}</title></path>`;
      prev = [s[0] + s[1], s[3]];
    });
  });
  return o + '</svg>';
}
function dipSVG(rows, deg, W = 320, H = 92, label = true) {
  if (!rows || !rows.length) return '';
  let deep = 5;
  rows.forEach(r => [...r.med, ...(r.pred || [])].forEach(v => { if (v != null && -v > deep) deep = -v; }));
  deep = Math.ceil(deep / 5) * 5;
  const n = rows[0].med.length - 1, L = label ? 30 : 4, R = 4, T = 6, B = label ? 15 : 4;
  const X = j => (L + j / n * (W - L - R)).toFixed(1), Y = v => (T + (-v) / deep * (H - T - B)).toFixed(1);
  const path = arr => { let d = '', pen = false; arr.forEach((v, j) => { if (v == null) { pen = false; return; } d += (pen ? 'L' : 'M') + X(j) + ' ' + Y(v); pen = true; }); return d; };
  let o = `<svg class="viz" viewBox="0 0 ${W} ${H}" role="img" aria-label="The tire's dip: measured, and predicted where the log missed it">`;
  if (label) o += `<line class="gl" x1="${L}" x2="${W - R}" y1="${T}" y2="${T}"/><line class="gl" x1="${L}" x2="${W - R}" y1="${Y(-deep)}" y2="${Y(-deep)}"/>`
    + `<text x="${L - 4}" y="${T + 3}" text-anchor="end">0</text><text x="${L - 4}" y="${+Y(-deep) + 3}" text-anchor="end">${deep}</text>`
    + `<text x="${L}" y="${H - 2}">mm · −${deg}°</text><text x="${(L + W - R) / 2}" y="${H - 2}" text-anchor="middle">0°</text><text x="${W - R}" y="${H - 2}" text-anchor="end">${deg}°</text>`;
  rows.forEach(r => {
    if (r.pred) o += `<path class="pred" d="${path(r.pred)}"><title>${esc(r.label)}, predicted${r.pdepth != null ? ' ' + fx(r.pdepth) + ' mm' : ''}</title></path>`;
    o += `<path class="meas" d="${path(r.med)}"><title>${esc(r.label)}${r.depth != null ? ', ' + fx(r.depth) + ' mm deep' : ''}</title></path>`;
  });
  return o + '</svg>';
}
function rateSVG(maps, W = 320, H = 92) {
  const pm = (maps || {}).private || {};
  const panel = (m, x0, w, col, name) => {
    if (!m) return '';
    const kp = m.kp, kr = m.kr, lo = Math.min(...kr), hi = Math.max(...kr), L = x0 + 4, T = 16, B = 15;
    const X = p => (L + (p - kp[0]) / (kp[kp.length - 1] - kp[0]) * (w - 10)).toFixed(1), Y = v => (T + (hi - v) / ((hi - lo) || 1) * (H - T - B)).toFixed(1);
    return `<text x="${L}" y="10" style="font-weight:600">${name}</text>`
      + `<path class="run" stroke="${col}" d="${kp.map((p, j) => (j ? 'L' : 'M') + X(p) + ' ' + Y(kr[j])).join('')}"><title>${name}: ${fx(kr[0])} PSI/min at ${fx(kp[0], 0)} PSI → ${fx(kr[kr.length - 1])} at ${fx(kp[kp.length - 1], 0)}</title></path>`
      + `<text x="${L}" y="${+Y(kr[0]) + (kr[0] > kr[kr.length - 1] ? -5 : 12)}">${fx(kr[0])}</text>`
      + `<text x="${L + w - 10}" y="${+Y(kr[kr.length - 1]) + (kr[0] > kr[kr.length - 1] ? 12 : -5)}" text-anchor="end">${fx(kr[kr.length - 1])}</text>`
      + `<text x="${L}" y="${H - 2}">${fx(kp[0], 0)} PSI</text><text x="${L + w - 10}" y="${H - 2}" text-anchor="end">${fx(kp[kp.length - 1], 0)}</text>`;
  };
  if (!pm.inflate && !pm.deflate) return '';
  return `<svg class="viz" viewBox="0 0 ${W} ${H}" role="img" aria-label="The private system's rate maps">`
    + panel(pm.inflate, 0, W / 2 - 8, INF, 'Inflate, PSI/min') + panel(pm.deflate, W / 2 + 4, W / 2 - 8, DEF, 'Deflate, PSI/min') + '</svg>';
}

/* ---------------------------------------------------------------- the tools */
const NAV = D.groups.filter(g => g.id !== 'logs');
$('links').innerHTML = NAV.map(g => `<a href="#${g.id}">${esc(g.name)}</a>`).join('&ensp;&ensp;&ensp;&ensp;');
function toolCard(t) {
  const btn = `<button class="go" data-id="${t.id}" ${t.ok ? '' : 'disabled'}>${t.ok ? esc(t.button || 'Open') : 'Not in this folder'}</button>`;
  const meta = `<dl><dt>Opens</dt><dd>${esc(t.opens)}</dd><dt>Needs</dt><dd>${esc(t.needs)}</dd><dt>Writes</dt><dd>${esc(t.writes)}</dd></dl><code>${esc(t.cmd)}</code>`;
  if (t.color) return `<article class="card tc ${t.color}"><div class="pic" id="viz_${t.viz}"><div class="skel"></div></div>
      <div class="body"><h3><i></i>${esc(t.name)}</h3><p>${esc(t.what)}</p>${meta}
      <div class="row">${btn}<span class="state" id="st_${t.id}" aria-live="polite"></span></div></div></article>`;
  return `<article class="card"><h3>${esc(t.name)}</h3><p>${esc(t.what)}</p>${meta}
      <div class="row">${btn}<span class="state" id="st_${t.id}" aria-live="polite"></span></div></article>`;
}
const logsGroup = D.groups.find(g => g.id === 'logs');
$('logs').innerHTML = `<h2>${esc(logsGroup.name)}</h2><p class="sub">${esc(logsGroup.sub)}</p>
  <div class="grid big">${D.tools.filter(t => t.group === 'logs').map(toolCard).join('')}</div>`;
$('groups').innerHTML = NAV.map(g => `<section id="${g.id}"><h2>${esc(g.name)}</h2><p class="sub">${esc(g.sub)}</p>
    <div class="grid">${D.tools.filter(t => t.group === g.id).map(toolCard).join('')}</div></section>`).join('');
$('left').textContent = D.left_out;
$('foot').textContent = `Whilx Inc. · Whilx Software · ${D.date}`;
document.addEventListener('click', async e => {
  const b = e.target.closest('button.go[data-id]');
  if (!b) return;
  const st = $('st_' + b.dataset.id);
  b.disabled = true; st.className = 'state'; st.textContent = 'Starting…';
  try {
    const j = await post('/api/run', {id: b.dataset.id});
    st.textContent = j.opened ? 'Already running: its page is open in the browser.' : `Started: look for the window “${j.title}”.`;
  } catch (err) { st.className = 'state bad'; st.textContent = `Did not start: ${err.message}`; }
  finally { setTimeout(() => { b.disabled = false; }, 1500); }
});
function toolPictures(L) {
  const byNew = L.logs.slice().sort((a, b) => (b.date + b.time).localeCompare(a.date + a.time));
  const v = byNew.find(l => l.units.some(u => u.steps.length));
  const tl = L.logs.filter(l => l.tire.some(t => t.snap)).sort((a, b) => Math.max(...b.tire.map(t => (t.snap || []).length)) - Math.max(...a.tire.map(t => (t.snap || []).length)))[0];
  let pr = null;
  for (const l of byNew) { for (const t of l.tire) { const r = (t.snap || []).find(r => r.pred && r.med.some(x => x == null)); if (r) { pr = {l, r}; break; } } if (pr) break; }
  const put = (id, svg, caption) => { const el = $('viz_' + id); if (el) el.innerHTML = svg ? svg + `<p class="cap">${esc(caption)}</p>` : `<p class="cap">${esc(caption)}</p>`; };
  if (v) put('viewer', stepsSVG(v.units), `Newest: ${v.name}, ${dmy(v.date)}`); else put('viewer', '', 'No inflate or deflate in the logs yet');
  if (tl) { const t = tl.tire.find(t => t.snap); put('tire', dipSVG(t.snap.map(r => Object.assign({}, r, {pred:null})), L.snap_deg), `${plural(t.snap.length, 'shape')} of ${tl.name}`); }
  else put('tire', '', 'No tire shape saved yet');
  put('rates', rateSVG(L.maps), 'Private system: inflate slows as the pressure builds, deflate speeds up');
  if (pr) put('pred', dipSVG([pr.r], L.snap_deg), `${pr.r.label || 'Shape'} · ${pr.l.name}: measured, and predicted where unseen`);
  else put('pred', '', 'No partial shape to predict');
}

/* ---------------------------------------------------------------- the logs */
let LIB = null, F = {camp:'', q:'', chips:[]}, SHOW = 36;
const PICK = new Set();
try { Object.assign(F, JSON.parse(localStorage.getItem('whilx_tools:filters')) || {}); } catch (e) {}
const CHIPS = [['today', 'Today'], ['bus', 'Bus'], ['private', 'Private'], ['runs', 'With inflates'], ['tire', 'Tire shapes']];
const sysOf = l => [...new Set(l.units.map(u => u.system).filter(Boolean))];
const hasRuns = l => l.units.some(u => u.steps.length);
const hasTire = l => l.tire.length > 0;
function matches(l) {
  const q = F.q.trim().toLowerCase();
  if (F.camp && l.campaign !== F.camp) return false;
  for (const c of F.chips) {
    if (c === 'today' && !l.today) return false;
    if ((c === 'bus' || c === 'private') && !sysOf(l).includes(c)) return false;
    if (c === 'runs' && !hasRuns(l)) return false;
    if (c === 'tire' && !hasTire(l)) return false;
    if (c.startsWith('k:') && !l.kinds.includes(c.slice(2))) return false;
  }
  return !q || [l.name, l.file, l.folder, l.campaign, ...l.units.map(u => u.id + ' ' + u.name), ...l.kinds].join(' ').toLowerCase().includes(q);
}
function chipsRow() {
  const kinds = [...new Set(LIB.logs.flatMap(l => l.kinds))].sort();
  const b = (k, name) => `<button type="button" data-k="${esc(k)}" aria-pressed="${F.chips.includes(k)}">${esc(name)}</button>`;
  $('kinds').innerHTML = CHIPS.map(([k, n]) => b(k, n)).join('') + '<span class="sep" aria-hidden="true"></span>' + kinds.map(k => b('k:' + k, k)).join('');
}
function logCard(l) {
  const runs = l.units.filter(u => u.steps.length), ninf = l.units.reduce((a, u) => a + u.n_inf, 0), ndef = l.units.reduce((a, u) => a + u.n_def, 0);
  const snapT = l.tire.find(t => t.snap);
  const pics = [runs.length ? `<div><p class="pl">Inflates and deflates</p>${stepsSVG(l.units, 320, 84)}</div>` : '',
                snapT ? `<div><p class="pl">The tire's dip</p>${dipSVG(snapT.snap, LIB.snap_deg, 320, 84)}</div>` : ''].filter(Boolean);
  const rel = encodeURIComponent(l.rel);
  const tireBtns = l.tire.slice(0, 3).map(t => t.id
      ? `<button type="button" class="ab tire" data-tire="/shape?id=${esc(t.id)}"><i></i>Tire shapes${l.tire.length > 1 ? ' · ' + esc(t.unit) : ''}</button>`
      : `<a class="ab tire" href="/view?rel=${rel}#tire" target="_blank" rel="noopener"><i></i>Tire shape${l.tire.length > 1 ? ' · ' + esc(t.unit) : ''}</a>`).join('')
    || '<span class="ab tire off" title="The wheel did not turn under the sensor in this log"><i></i>Tire shapes</span>';
  const sys = sysOf(l);
  return `<article class="lc${PICK.has(l.rel) ? ' picked' : ''}" data-rel="${esc(l.rel)}">
    <label class="pk"><input type="checkbox" data-pick="${esc(l.rel)}" ${PICK.has(l.rel) ? 'checked' : ''}> Compare</label>
    <div class="when">${l.today ? '<span class="new">Today</span>' : ''}${esc(l.campaign)} · ${dmy(l.date)} ${esc(l.time.slice(0, 5))}</div>
    <h3 title="${esc(l.rel)}">${esc(l.name || l.file)}</h3>
    <div class="tags">${sys.map(s => `<span class="sys">${cap(s)}</span>`).join('')}${l.kinds.map(k => `<span>${esc(k)}</span>`).join('')}</div>
    <div class="facts"><span>${l.units.map(u => esc(u.name ? `${u.name} · ${u.id}` : u.id)).join(', ')}</span>
      ${ninf ? `<span><i class="mk inf"></i>${plural(ninf, 'inflate')}</span>` : ''}${ndef ? `<span><i class="mk def"></i>${plural(ndef, 'deflate')}</span>` : ''}
      ${!ninf && !ndef ? '<span>No inflate or deflate</span>' : ''}${l.psi ? `<span>${fx(l.psi[0])}–${fx(l.psi[1])} PSI</span>` : ''}
      ${l.tire.length ? `<span>${l.tire.map(t => `${t.turns ?? '?'} ${t.id ? 'turns' : t.src === 'line' ? 'pictures' : 'dips'} at ${fx(t.rpm, 0)} rpm`).join(' · ')}</span>` : ''}</div>
    ${pics.length ? `<div class="pics${pics.length > 1 ? ' two' : ''}">${pics.join('')}</div>` : ''}
    <div class="acts"><a class="ab viewer" href="/view?rel=${rel}" target="_blank" rel="noopener"><i></i>Log viewer</a>
      ${runs.length ? `<a class="ab rates" href="/rates?rel=${rel}" target="_blank" rel="noopener"><i></i>Rates</a>` : '<span class="ab rates off" title="No inflate or deflate in this log"><i></i>Rates</span>'}
      ${tireBtns}</div>
  </article>`;
}
function renderLogs() {
  try { localStorage.setItem('whilx_tools:filters', JSON.stringify(F)); } catch (e) {}
  const list = LIB.logs.filter(matches).sort((a, b) => (b.date + b.time).localeCompare(a.date + a.time));
  $('count').textContent = `${list.length} of ${LIB.logs.length} logs`;
  $('cards').innerHTML = list.slice(0, SHOW).map(logCard).join('') || '<p class="empty">No log matches. Clear a filter.</p>';
  $('moreP').hidden = list.length <= SHOW;
  $('more').textContent = `Show ${Math.min(36, list.length - SHOW)} more`;
}
function renderToday(S) {
  const t = LIB ? LIB.logs.filter(l => l.today) : [], un = LIB ? LIB.unread : [], unT = un.filter(u => u.today);
  let h = `<div class="grow"><b>Today, ${dmy(LIB ? LIB.today : '')}:</b> `;
  h += t.length || unT.length ? `${plural(t.length + unT.length, 'log')} recorded` : 'no new log yet';
  if (t.length) h += `<div class="chips" style="margin-top:6px">${t.slice(0, 6).map(l => `<span class="chip" title="${esc(l.rel)}">${esc(l.name || l.file)}</span>`).join('')}</div>`;
  if (un.length) h += `<div style="margin-top:6px">${plural(un.length, 'log')} not read yet${unT.length ? ` (${unT.length} from today)` : ''}: ${un.slice(0, 4).map(u => esc(u.file)).join(', ')}${un.length > 4 ? '…' : ''}</div>`;
  if (S && S.busy) h += `<div class="state" style="margin-top:6px">${esc(S.what || 'Working')}… ${S.current ? esc(S.current) : ''}${S.total ? ` (${Math.min(S.done, S.total)} of ${S.total})` : ''}</div>`;
  if (S && S.error) h += `<div class="state bad" style="margin-top:6px">${esc(S.error)}</div>`;
  h += '</div>';
  if (t.length) h += `<button type="button" class="quiet" id="showToday">${F.chips.includes('today') ? 'Show every log' : "Show today's logs"}</button>`;
  if (un.length) h += `<button type="button" id="readNew" ${S && S.busy ? 'disabled' : ''}>Read ${un.length === 1 ? 'it' : 'them'}</button>`;
  h += `<button type="button" class="quiet" id="addBtn">Add a log…</button>`;
  $('today').innerHTML = h;
}
function renderPickbar() {
  const bar = $('pickbar');
  if (!PICK.size || !LIB) { bar.hidden = true; return; }
  const picked = LIB.logs.filter(l => PICK.has(l.rel));
  const qs = picked.map(l => 'rel=' + encodeURIComponent(l.rel)).join('&');
  const shapes = picked.flatMap(l => l.tire.flatMap(t => t.shapes)).slice(0, 8);
  const anyRuns = picked.some(hasRuns);
  bar.innerHTML = `<span class="what">${plural(PICK.size, 'log')} picked</span>
    <a class="ab viewer" href="/viewcmp?${qs}" target="_blank" rel="noopener"><i></i>Compare in the log viewer</a>
    ${anyRuns ? `<a class="ab rates" href="/rates?${qs}" target="_blank" rel="noopener"><i></i>Compare the rates</a>` : '<span class="ab rates off" title="No inflate or deflate in the picked logs"><i></i>Compare the rates</span>'}
    ${shapes.length ? `<button type="button" class="ab tire" data-tire="/compare?ids=${esc(shapes.join(','))}"><i></i>Compare the tire shapes</button>`
                    : '<span class="ab tire off" title="No saved tire shape in the picked logs"><i></i>Compare the tire shapes</span>'}
    <button type="button" class="x" id="clearPick">Clear</button><span class="state" id="pickSt" style="color:rgba(255,255,255,.75)"></span>`;
  bar.hidden = false;
}
function renderAll(S) {
  if (!LIB) return;
  const camps = [...new Set(LIB.logs.map(l => l.campaign))].sort();
  if (F.camp && !camps.includes(F.camp)) F.camp = '';
  $('camp').innerHTML = '<option value="">Every campaign</option>' + camps.map(c => `<option${c === F.camp ? ' selected' : ''}>${esc(c)}</option>`).join('');
  $('q').value = F.q;
  [...PICK].forEach(r => { if (!LIB.logs.some(l => l.rel === r)) PICK.delete(r); });
  chipsRow(); renderToday(S); renderLogs(); renderPickbar(); toolPictures(LIB);
}
let polling = null;
async function load() {
  try {
    const j = await (await fetch('/api/library')).json();
    if (j.data) { const first = !LIB; LIB = j.data; if (first || !j.state.busy) renderAll(j.state); else renderToday(j.state); }
    else if (j.error) { $('today').innerHTML = `<span class="state bad">The log library did not open: ${esc(j.error)}</span>`; }
    else $('today').innerHTML = `<span class="state">${esc(j.state.what || 'Opening the log library')}…</span>`;
    if (j.state && j.state.error && !j.data) $('today').innerHTML = `<span class="state bad">The log library did not open: ${esc(j.state.error)}</span>`;
    clearTimeout(polling);
    if (!j.data || j.state.busy) polling = setTimeout(load, 1500);
  } catch (e) { $('today').innerHTML = '<span class="state bad">The tool page is not answering.</span>'; }
}
$('camp').onchange = e => { F.camp = e.target.value; SHOW = 36; renderLogs(); };
$('q').oninput = e => { F.q = e.target.value; SHOW = 36; renderLogs(); };
$('more').onclick = () => { SHOW += 36; renderLogs(); };
$('kinds').onclick = e => { const b = e.target.closest('button[data-k]'); if (!b) return; const k = b.dataset.k;
  F.chips = F.chips.includes(k) ? F.chips.filter(x => x !== k) : [...F.chips, k]; SHOW = 36; chipsRow(); renderLogs(); renderToday(); };
$('cards').addEventListener('change', e => {
  const c = e.target.closest('input[data-pick]'); if (!c) return;
  if (c.checked && PICK.size >= LIB.max_pick) { c.checked = false; alert(`Compare up to ${LIB.max_pick} logs at a time.`); return; }
  c.checked ? PICK.add(c.dataset.pick) : PICK.delete(c.dataset.pick);
  c.closest('.lc').classList.toggle('picked', c.checked); renderPickbar();
});
async function openTire(b, st) {
  const old = b.innerHTML; b.disabled = true;
  try {
    const j = await post('/api/tire', {path: b.dataset.tire});
    if (st) st.textContent = j.opened ? 'Opened in the tire picker.' : 'Starting the tire picker: it opens the page itself.';
  } catch (err) { if (st) st.textContent = 'Not opened: ' + err.message; else alert('Not opened: ' + err.message); }
  finally { setTimeout(() => { b.disabled = false; b.innerHTML = old; }, 1500); }
}
document.addEventListener('click', e => {
  const b = e.target.closest('button[data-tire]');
  if (b) { openTire(b, b.closest('#pickbar') ? $('pickSt') : null); return; }
  if (e.target.id === 'clearPick') { PICK.clear(); document.querySelectorAll('input[data-pick]').forEach(c => { c.checked = false; c.closest('.lc').classList.remove('picked'); }); renderPickbar(); }
  if (e.target.id === 'showToday') { F.chips = F.chips.includes('today') ? F.chips.filter(x => x !== 'today') : [...F.chips, 'today']; SHOW = 36; chipsRow(); renderLogs(); renderToday(); }
  if (e.target.id === 'readNew') { e.target.disabled = true; post('/api/read').then(load).catch(err => alert('Not read: ' + err.message)); }
  if (e.target.id === 'addBtn') openAdd();
});

/* ---------------------------------------------------------------- adding a log */
let FILES = [];
function openAdd() {
  if (!LIB) return;
  const d = new Date(), two = n => String(n).padStart(2, '0');
  $('fold').innerHTML = '<option value="">Software/LOGS (the top)</option>' + LIB.folders.map(f => `<option>${esc(f)}</option>`).join('');
  $('newf').value = `${two(d.getDate())}.${two(d.getMonth() + 1)}.${String(d.getFullYear()).slice(2)} `;
  FILES = []; $('flist').textContent = ''; $('addSt').textContent = ''; $('addGo').disabled = true;
  $('addDlg').showModal();
}
function setFiles(list) {
  FILES = [...list].filter(f => /\.(xlsx|csv)$/i.test(f.name) && !f.name.startsWith('~$'));
  $('flist').textContent = FILES.length ? FILES.map(f => `${f.name} (${(f.size / 1e6).toFixed(1)} MB)`).join(', ') : 'No .xlsx or .csv in what was dropped.';
  $('addGo').disabled = !FILES.length;
}
$('drop').onclick = () => $('files').click();
$('drop').onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('files').click(); } };
$('files').onchange = e => setFiles(e.target.files);
['dragenter', 'dragover'].forEach(ev => $('drop').addEventListener(ev, e => { e.preventDefault(); $('drop').classList.add('over'); }));
['dragleave', 'drop'].forEach(ev => $('drop').addEventListener(ev, e => { e.preventDefault(); $('drop').classList.remove('over'); }));
$('drop').addEventListener('drop', e => setFiles(e.dataTransfer.files));
$('newf').onfocus = () => { document.querySelector('input[name=wh][value=new]').checked = true; };
$('fold').onfocus = () => { document.querySelector('input[name=wh][value=old]').checked = true; };
$('addNo').onclick = () => $('addDlg').close();
const b64 = f => new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(',')[1] || ''); r.onerror = () => no(r.error); r.readAsDataURL(f); });
$('addGo').onclick = async () => {
  const neu = document.querySelector('input[name=wh]:checked').value === 'new';
  $('addGo').disabled = true; $('addSt').className = 'state'; $('addSt').textContent = 'Copying…';
  try {
    const files = await Promise.all(FILES.map(async f => ({name: f.name, b64: await b64(f)})));
    const j = await post('/api/add', {folder: neu ? '' : $('fold').value, new_folder: neu ? $('newf').value.trim() : '', files});
    const fresh = j.added.filter(a => !a.already).length;
    $('addSt').textContent = fresh ? `Added ${plural(fresh, 'log')}: reading ${fresh === 1 ? 'it' : 'them'} now.` : 'Already in LOGS: nothing copied.';
    setTimeout(() => { $('addDlg').close(); load(); }, 900);
  } catch (err) { $('addSt').className = 'state bad'; $('addSt').textContent = 'Not added: ' + err.message; $('addGo').disabled = false; }
};

$('quit').addEventListener('click', async () => {
  try { await post('/api/quit'); } catch (err) { /* already closed */ }
  $('main').innerHTML = '<p class="gone">Closed. Tools already started keep running. Start TOOLS.bat to come back.</p>';
  $('links').innerHTML = ''; $('quit').remove(); $('pickbar').hidden = true;
});
load();
</script>
</body>
</html>
"""


# ============================================================================ the server
def _running_hub(port):
    """True when a tool page already answers on this port."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/hello", timeout=0.6) as r:
            return json.loads(r.read().decode("utf-8")).get("app") == APP
    except (OSError, ValueError):
        return False


def _free_port(start):
    for p in range(start, start + 7):
        if p == 5000:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    raise SystemExit(f"no free port for the tool page ({start}-{start + 6})")


def serve(port=PORT, open_browser=True):
    for p in range(port, port + 7):
        if _running_hub(p):
            url = f"http://127.0.0.1:{p}/"
            print(f"the tool page is already running at {url}")
            if open_browser:
                webbrowser.open(url)
            return
    port = _free_port(port)
    mine = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
    lib, lib_error = None, None
    try:
        import log_library                      # needs numpy / openpyxl: TOOLS.bat installs them
        lib = log_library.Library()
    except Exception as e:  # noqa: BLE001   (the tools still start without the log list)
        lib_error = f"{type(e).__name__}: {e}"
        print(f"no log library: {lib_error}")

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
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/":
                return self._send(page())
            if u.path == "/api/hello":
                return self._json(dict(app=APP))
            if u.path == "/api/tires":                # a log's analysis page (/view): its tire picker
                import log_review
                return self._json(log_review.tires())
            if u.path == "/api/campaigns":            # a log's analysis page (/view): its campaign picker
                import log_review
                return self._json(log_review.campaigns((q.get("rel") or [""])[0]))
            if u.path == "/api/library":
                if lib is None:
                    return self._json(dict(data=None, state=dict(busy=False), error=lib_error))
                return self._json(lib.snapshot())
            if u.path in ("/view", "/viewcmp", "/rates"):
                try:
                    if lib is None:
                        raise RuntimeError(f"the log library did not open ({lib_error})")
                    rels = q.get("rel") or []
                    if u.path == "/view":
                        return self._send(lib.view_page(rels[0] if rels else ""))
                    import log_library
                    fn = log_library.viewer_compare_page if u.path == "/viewcmp" else log_library.rates_compare_page
                    return self._send(fn(rels))
                except (Exception, SystemExit) as e:  # noqa: BLE001  (log_viewer refuses a log with SystemExit)
                    return self._send(_error_page(e), code=400)
            return self._send("Not found", "text/plain", 404)

        def do_POST(self):
            # only this page may start a tool: a JSON post from its own origin (another site's page cannot send one)
            origin = self.headers.get("Origin")
            if (origin and origin not in mine) or "application/json" not in (self.headers.get("Content-Type") or ""):
                return self._json(dict(ok=False, error="not from the tool page"), 403)
            path = urlparse(self.path).path
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
                if path == "/api/quit":
                    self._json(dict(ok=True))
                    threading.Thread(target=httpd.shutdown, daemon=True).start()
                    return
                if path == "/api/run":
                    t = BY_ID.get(body.get("id"))
                    if t is None:
                        return self._json(dict(ok=False, error="no such tool"), 404)
                    r = launch(t)
                    print(f"{time.strftime('%H:%M:%S')}  {'opened' if r['opened'] else 'started'} {t['name']}  ({_command_text(t)})")
                    return self._json(dict(ok=True, **r))
                if path == "/api/tire":
                    p = str(body.get("path") or "")
                    if not TIRE_PATH.match(p):
                        return self._json(dict(ok=False, error="not a tire picker page"), 400)
                    r = launch(BY_ID["tire_profiles"], start=p)
                    print(f"{time.strftime('%H:%M:%S')}  tire picker {p}  ({'opened' if r['opened'] else 'started'})")
                    return self._json(dict(ok=True, **r))
                if path == "/api/log_shapes":     # a log's analysis page (/view): its Save (dash/log_review.py)
                    import log_review                  # dash/ is on the path through log_viewer
                    r = log_review.save_shapes(log_review.safe_log(body.get("rel") or ""), body)
                    print(f"{time.strftime('%H:%M:%S')}  shapes and speeds saved: {body.get('rel')}  ({'ok' if r['ok'] else r['error']})")
                    return self._json(r, 200 if r["ok"] else 400)
                if path == "/api/log_tire":       # a log's analysis page (/view): its tire
                    import log_review
                    r = log_review.save_tire(log_review.safe_log(body.get("rel") or ""), body.get("tire") or "",
                                             body.get("tire_l"), body.get("units") or None, bool(body.get("new")))
                    print(f"{time.strftime('%H:%M:%S')}  tire: {body.get('rel')} -> {body.get('tire')} {body.get('tire_l')} L  ({'ok' if r['ok'] else r['error']})")
                    return self._json(r, 200 if r["ok"] else 400)
                if path == "/api/tires":
                    import log_review
                    r = log_review.add_tire(body.get("size") or "", body.get("tire_l"))
                    return self._json(r, 200 if r["ok"] else 400)
                if path == "/api/log_campaign":   # a log's analysis page (/view): moved to another campaign
                    import log_review
                    r = log_review.save_campaign(log_review.safe_log(body.get("rel") or ""), body.get("campaign") or "")
                    print(f"{time.strftime('%H:%M:%S')}  campaign: {body.get('rel')} -> {body.get('campaign')}  ({'ok' if r['ok'] else r['error']})")
                    return self._json(r, 200 if r["ok"] else 400)
                if lib is None and path in ("/api/read", "/api/add"):
                    return self._json(dict(ok=False, error=f"the log library did not open ({lib_error})"), 503)
                if path == "/api/read":
                    return self._json(dict(ok=True, started=lib.read_new()))
                if path == "/api/add":
                    added = lib.add(body.get("folder"), body.get("new_folder"), body.get("files") or [])
                    print(f"{time.strftime('%H:%M:%S')}  added " + ", ".join(a["rel"] for a in added))
                    return self._json(dict(ok=True, added=added))
                return self._json(dict(ok=False, error="not found"), 404)
            except Exception as e:  # noqa: BLE001
                return self._json(dict(ok=False, error=f"{e}"), 400)

    httpd = ThreadingHTTPServer(("127.0.0.1", port), H)
    url = f"http://127.0.0.1:{port}/"
    missing = [t["cmd"][0] for t in TOOLS if not _available(t)]
    print(f"Whilx tools at {url}  ({len(TOOLS)} tools; Quit on the page, or Ctrl+C here, stops the page)")
    if missing:
        print("not in this folder: " + ", ".join(missing))
    start_data_center()
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        print("stopped")


def main():
    ap = argparse.ArgumentParser(description="The Whilx tool page.")
    ap.add_argument("--checks", action="store_true", help="run every check in turn and print a PASS / FAIL table")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--no-open", action="store_true", help="do not open the browser")
    ap.add_argument("--missing", action="store_true", help="print the pip names of the packages not installed")
    a = ap.parse_args()
    if a.missing:
        print(" ".join(p for m, p in NEEDS.items() if importlib.util.find_spec(m) is None))
        return
    if a.checks:
        sys.exit(run_checks())
    serve(a.port, not a.no_open)


if __name__ == "__main__":
    main()
