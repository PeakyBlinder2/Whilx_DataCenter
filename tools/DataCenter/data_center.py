"""data_center.py - the Whilx Data Center: every log and its analysis, with the numbers that matter, in one place.

    py tools/DataCenter/data_center.py            http://127.0.0.1:5080/ (TOOLS.bat starts it)
        --no-open                                 don't open the browser
        --scan                                    take in every log in Software/LOGS with a view page, then serve

It starts on this computer, in the tools folder; in the cloud later it is the same app (the dashboard only needs
its config.yaml data_center.url changed). What it keeps, one folder a log (store/<id>/, not in git):
    log.xlsx / log.csv    the log as it was uploaded
    view.html             its analysis page (log_viewer.py)
    record.json           its record (log_viewer.summary): system, environment, inflate and deflate rates, heat rate,
                          tire shapes and their capture noise, pressure and temperature noise, what the IMU shows and
                          its speed against the file name's, the notes' and the speeds set
and store/index.json, one row a log. A log is known by its start time and its units, so a log renamed after its
upload, or uploaded again with its shapes saved, replaces its old copy.

Uploads (POST /api/upload, JSON: {record, files: {name: base64}}) come from the dashboard after a log stops
(dash/data_center_client.py); "Upload from LOGS" (POST /api/scan) takes in the logs it missed.
"""
import argparse
import base64
import datetime as dt
import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
LOGS = REPO.parent / "LOGS"
STORE = HERE / "store"
INDEX = STORE / "index.json"
REPORTS = HERE / "reports"    # reports/<id>/page.html + report.json: an analysis across logs (tools/Reports/*.py)
PORT = 5080
APP = "data-center"
FILES = ("log.xlsx", "log.xlsm", "log.csv", "view.html")
MISMATCH_PCT = 10.0          # a speed this far from the gyro's is flagged on the logs page
sys.path.insert(0, str(REPO))
import whilx_paths as wp  # noqa: E402
SW = wp.SW
sys.path.insert(0, str(SW / "dash"))
import data_center_client as dcc  # noqa: E402  (record_of: the record inside a view page)
from log_review import given_name  # noqa: E402  (a unit's given name, its id apart)
sys.path.insert(0, str(HERE))
import cloud_push  # noqa: E402  (a copy of each log to the online Data Center, Cloud/datacenter)

_lock = threading.Lock()
_scan = dict(running=False, done=0, total=0, added=0, errors=[], last=None)


# ============================================================================ the store
def log_id(rec):
    """A log's id: its start (date, time) and its units - the same log under a new name keeps its id."""
    d = dt.datetime.strptime(f"{rec['date']} {rec.get('start') or '00:00:00'}", "%d.%m.%Y %H:%M:%S")
    units = "-".join(sorted(u["id"] for u in rec.get("units", []))) or "unit"
    return f"{d:%y%m%d_%H%M%S}_{re.sub(r'[^A-Za-z0-9]+', '', units)[:40].lower()}"


def _med(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def row_of(rec, lid):
    """One row of the logs page, from a record."""
    U = rec.get("units", [])
    notes = rec.get("notes") or {}
    cond = rec.get("conditions") or {}
    gyro = _med([(u.get("imu") or {}).get("speed_gyro_kmh") for u in U])
    said = []
    for u in U:
        imu = u.get("imu") or {}
        said += [("name", v) for v in imu.get("speed_name_kmh") or []]
        said += [("notes", v) for v in imu.get("speed_notes_kmh") or []]
        said += [("set", s["kmh"]) for s in imu.get("speed_set_steps") or []]
    flags = [f"{k} {v:g} km/h" for k, v in said
             if gyro is not None and v and abs(gyro - v) / v * 100.0 > MISMATCH_PCT and k != "set"]
    flags += [f"step {s['kmh']:g} km/h read {s['imu']:g}" for u in U for s in (u.get("imu") or {}).get("speed_set_steps") or []
              if s.get("err_pct") is not None and abs(s["err_pct"]) > MISMATCH_PCT]
    shapes = [u["tire_shape"] for u in U if u.get("tire_shape")]
    return dict(
        id=lid, date=rec.get("date"), start=rec.get("start"), file=rec.get("file"), title=rec.get("title"),
        type=notes.get("type") or "", name=notes.get("name") or "", purpose=notes.get("purpose") or "",
        important=notes.get("important") or "", tire=notes.get("tire") or "", tire_at=notes.get("tire_at") or None,
        campaign=cond.get("campaign") or "", campaign_at=cond.get("campaign_at"), rel=cond.get("rel") or rec.get("file"),
        units=[dict(id=u["id"], name=given_name(u["id"], u.get("name")), system=u.get("system"), tire_l=u.get("tire_l"),
                    perf_system=u.get("perf_system")) for u in U],
        tire_l=_med([u.get("tire_l") for u in U]),
        dur_s=max([u.get("dur_s") or 0 for u in U] or [0]),
        n_inf=sum(u["inflate"]["n"] for u in U), n_def=sum(u["deflate"]["n"] for u in U),
        inf_rate=_med([u["inflate"]["rate_med"] for u in U]), def_rate=_med([u["deflate"]["rate_med"] for u in U]),
        heat=_med([u["inflate"].get("heat_med") for u in U]),
        psi_noise=_med([u["pressure"].get("noise") for u in U]), temp_noise=_med([u["temp"].get("noise") for u in U]),
        shape=bool(shapes), shape_src=shapes[0]["src"] if shapes else None,
        shape_depth=_med([s.get("depth") for s in shapes]), shape_w=_med([s.get("w") for s in shapes]),
        # the noise of the saved shapes (their turn-to-turn spread) when there are any, else the log's pictures'
        shape_noise=_med([x.get("noise_mm") for s in shapes for x in s.get("saved") or []])
        or _med([s.get("noise_mm") if s.get("noise_mm") is not None else s.get("v_rms_mm") for s in shapes]),
        saved=sum(len(s.get("saved") or []) for s in shapes),
        speed_gyro=gyro, speed_said=[f"{k} {v:g}" for k, v in said[:6]], flags=flags,
        rec_v=rec.get("version"),               # the record's version: below 2 = no run curves (catch_up)
        uploaded=dt.datetime.now().isoformat(timespec="seconds"))


def load_index():
    try:
        return json.loads(INDEX.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(made=None, logs={})


def ingest(rec, files, push=True):
    """Keep one log: files {name: bytes} (log.xlsx|log.csv, view.html) and its record. -> its id.
    push=False: not sent to the online Data Center now (remade records go there with cloud_push --record-only)."""
    if not rec or not rec.get("units"):
        raise ValueError("no record")
    lid = log_id(rec)
    with _lock:
        d = STORE / lid
        d.mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            if name in FILES:
                (d / name).write_bytes(data)
        (d / "record.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
        idx = load_index()
        idx["logs"][lid] = row_of(rec, lid)
        idx["made"] = dt.datetime.now().isoformat(timespec="seconds")
        STORE.mkdir(parents=True, exist_ok=True)
        tmp = INDEX.with_suffix(".tmp")
        tmp.write_text(json.dumps(idx, ensure_ascii=False), encoding="utf-8")
        tmp.replace(INDEX)
    if push:
        cloud_push.push_later(lid)   # the online Data Center gets a copy (off until config.yaml cloud_url + token are set)
    return lid


def record(lid):
    p = STORE / re.sub(r"[^a-z0-9_\-]", "", lid) / "record.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


# ============================================================================ Upload from LOGS
def _record_from_viewer(log):
    """A log whose page has no record: the log viewer makes one (the page goes to a temporary folder, LOGS untouched)."""
    tmpd = Path(tempfile.mkdtemp(prefix="whilx_dc_"))
    try:
        out, rec = tmpd / "view.html", tmpd / "rec.json"
        r = subprocess.run([sys.executable, str(REPO / "log_viewer.py"), str(log), "--no-open", "--out", str(out),
                            "--summary-out", str(rec)], cwd=str(REPO), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=1800,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0 or not rec.is_file():
            lines = [x for x in (r.stderr or r.stdout or "").splitlines() if x.strip()]
            raise RuntimeError(lines[-1] if lines else f"log viewer code {r.returncode}")
        return json.loads(rec.read_text(encoding="utf-8"))["record"], out.read_bytes()
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)


def scan():
    """Every log in LOGS with a view page that the store does not have yet."""
    logs = sorted(p for p in LOGS.rglob("*") if p.suffix.lower() in (".xlsx", ".xlsm", ".csv") and not p.name.startswith("~$")
                  and p.with_name(f"{p.stem} view.html").is_file())
    have = {r.get("rel") for r in load_index()["logs"].values()}
    todo = [p for p in logs if p.relative_to(LOGS).as_posix() not in have]
    _scan.update(running=True, done=0, total=len(todo), added=0, errors=[])
    for p in todo:
        try:
            page = p.with_name(f"{p.stem} view.html").read_bytes()
            rec = dcc.record_of(page.decode("utf-8", "replace"))
            if rec is None:
                rec, page = _record_from_viewer(p)
            ingest(rec, {"log" + p.suffix.lower(): p.read_bytes(), "view.html": page})
            _scan["added"] += 1
        except (Exception, SystemExit) as e:  # noqa: BLE001
            _scan["errors"].append(f"{p.name}: {e}")
        _scan["done"] += 1
    _scan.update(running=False, last=dt.datetime.now().isoformat(timespec="seconds"))


# ============================================================================ a page for a stored log that has none
_fresh_lock = threading.Lock()


def refresh(lid):
    """A stored log with no analysis page: its page and record made (Yuval 24.11: a log already log-viewed is shown
    as it is, never made again here). From LOGS when the log is there (with its notes, shapes and speeds), else from
    the stored copy under its own name. -> True when made."""
    d = STORE / re.sub(r"[^a-z0-9_\-]", "", lid)
    if not d.is_dir() or (d / "view.html").is_file():
        return False
    with _fresh_lock:                               # one at a time; a second asker finds it done
        if (d / "view.html").is_file():
            return False
        made = _remake(lid)
        if made is None:
            return False
        rec, files = made
        new = ingest(rec, files)
        print(f"{dt.datetime.now():%H:%M:%S}  page made: {lid}" + (f" (now {new})" if new != lid else ""), flush=True)
        return True


def _remake(lid):
    """A stored log's record and page made again by the log viewer: from LOGS when the log is there (with its notes,
    shapes and speeds), else from the stored copy under its own name. -> (record, files) or None."""
    d = STORE / re.sub(r"[^a-z0-9_\-]", "", lid)
    old = record(lid) or {}
    import log_review
    try:
        src = log_review.safe_log((old.get("conditions") or {}).get("rel") or "")
    except ValueError:
        src = None
    if src is not None:
        rec, page = _record_from_viewer(src)
        return rec, {"log" + src.suffix.lower(): src.read_bytes(), "view.html": page}
    log = next((d / n for n in FILES if n != "view.html" and (d / n).is_file()), None)
    if log is None:
        return None
    tmpd = Path(tempfile.mkdtemp(prefix="whilx_dc_"))
    try:
        named = tmpd / (Path(old.get("file") or "").name or log.name)
        shutil.copyfile(log, named)
        rec, page = _record_from_viewer(named)
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)
    if old.get("conditions"):
        rec["conditions"] = old["conditions"]  # the copy is not in LOGS: keep where the log came from
    return rec, {"view.html": page}


def remake_records(only=None):
    """Every stored log's record made again by the log viewer as it is now (29.11: the runs' curves for the online
    Data Center's similar runs). Its page is kept as it is (Yuval 24.11: a stored page is shown as stored); the
    online copy gets the records with  py tools/DataCenter/cloud_push.py --force --record-only."""
    ids = sorted(only or load_index()["logs"], reverse=True)
    bad = 0
    for i, lid in enumerate(ids, 1):
        try:
            made = _remake(lid)
            if made is None:
                raise RuntimeError("no log file in the store")
            new = ingest(made[0], {}, push=False)
            print(f"[{i}/{len(ids)}] {lid}" + (f" (now {new})" if new != lid else ""), flush=True)
        except (Exception, SystemExit) as e:  # noqa: BLE001  (that one keeps its old record)
            bad += 1
            print(f"[{i}/{len(ids)}] {lid}: not remade: {e}", flush=True)
    print(f"Done: {len(ids) - bad} records remade, {bad} not")
    return bad


# ============================================================================ the online Data Center's new logs analyzed
CATCH_UP_S = 600     # how often the running Data Center looks for them


def cloud_catch_up(url=None, token=None):
    """Every log on the online Data Center without an analysis as the log viewer makes it now (uploaded on the site by
    someone whose log viewer is older, or with the log alone): its log downloaded, analyzed here, kept in this store,
    and its record, row and runs sent back (record-only: the site keeps its page). The name, purpose, type and tire
    typed on the site stay. A log this store already has at version 2 only gets its row sent again. -> (done, failed)."""
    if url is None or token is None:
        url, token = cloud_push.settings()
    if not url or not token:
        return 0, 0
    todo = json.loads(cloud_push.get(f"{url}/api/catchup", token))["logs"]
    done = bad = 0
    for it in todo:
        lid, row = it["id"], it.get("row") or {}
        try:
            mine = record(lid)
            if mine and (mine.get("version") or 0) >= 2:
                if (load_index()["logs"].get(lid) or {}).get("rec_v") is None:
                    ingest(mine, {}, push=False)            # its row made again, with rec_v (rows from before it)
                ok = cloud_push.push(lid, url, token, record_only=True)
            else:
                name = next((n for n in it.get("files") or {} if n.startswith("log.")), None)
                if name is None:
                    raise RuntimeError("no log file on the site")
                data = cloud_push.get(f"{url}/logs/{lid}/file", token, timeout=300)
                tmpd = Path(tempfile.mkdtemp(prefix="whilx_dc_"))
                try:
                    f = tmpd / (Path(row.get("file") or "").name or f"{lid}{name[3:]}")
                    f.write_bytes(data)
                    rec, page = _record_from_viewer(f)
                finally:
                    shutil.rmtree(tmpd, ignore_errors=True)
                notes = rec.setdefault("notes", {})
                for k in ("name", "purpose", "type", "tire", "important"):
                    if not notes.get(k) and row.get(k):
                        notes[k] = row[k]                       # what was typed on the site stands
                rec["conditions"] = dict(rec.get("conditions") or {}, campaign=row.get("campaign") or "Site uploads",
                                         campaign_at=row.get("campaign_at"), rel=row.get("rel") or row.get("file") or f.name)
                if log_id(rec) != lid:
                    raise RuntimeError(f"the analysis gives another id ({log_id(rec)})")
                ingest(rec, {name: data, "view.html": page}, push=False)
                ok = cloud_push.push(lid, url, token, record_only=True)
            if not ok:
                raise RuntimeError("not sent back")
            done += 1
            print(f"{dt.datetime.now():%H:%M:%S}  analyzed for the online Data Center: {lid}", flush=True)
        except (Exception, SystemExit) as e:  # noqa: BLE001  (tried again next round)
            bad += 1
            print(f"{dt.datetime.now():%H:%M:%S}  {lid}: not analyzed: {e}", flush=True)
    return done, bad


def _catch_up_loop():
    while True:
        try:
            cloud_catch_up()
        except Exception as e:  # noqa: BLE001  (no network: next round)
            print(f"online Data Center catch-up: {e}", flush=True)
        try:                                      # the site's campaigns and tires, for this laptop's pickers
            import dc_pull                        # (dash/: its new tires go up first)
            url, token = cloud_push.settings()
            dc_pull.pull_campaigns(url, token)
            dc_pull.pull_tires(url, token)
        except Exception as e:  # noqa: BLE001
            print(f"online Data Center campaigns and tires: {e}", flush=True)
        time.sleep(CATCH_UP_S)


def refresh_all():
    """At start: a page for every stored log that has none (in the background); existing pages are left as they are."""
    for lid in sorted(load_index()["logs"], reverse=True):
        try:
            refresh(lid)
        except (Exception, SystemExit) as e:  # noqa: BLE001  (that one keeps its old page)
            print(f"{lid}: page not made: {e}", flush=True)


def _fresh(lid):
    try:
        refresh(lid)
    except (Exception, SystemExit) as e:  # noqa: BLE001  (the old page is shown)
        print(f"{lid}: page not made: {e}", flush=True)


# ============================================================================ pages
def _ts_js():
    sys.path.insert(0, str(REPO))
    import log_viewer as lv                         # one copy of the shape engine (tire_shape.py's TS)
    return lv._ts_js()


CSS = r"""
:root{color-scheme:light;--bg:#f5f5f7;--surface:#fff;--fill:#f0f0f3;--grid:#e8e8ed;--line:#d2d2d7;--ink:#1d1d1f;--ink2:#6e6e73;
  --ink3:#a1a1a6;--accent:#0071e3;--inf:#2a78d6;--def:#eb6834;--flag:#c4314b;--radius:20px;
  --shadow:0 1px 2px rgba(0,0,0,.04),0 8px 28px rgba(0,0,0,.06);
  --font:-apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI Variable Text","Segoe UI",system-ui,sans-serif}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 var(--font);-webkit-font-smoothing:antialiased}
.wrap{max-width:1280px;margin:0 auto;padding:0 clamp(16px,3vw,32px)}
nav.top{position:sticky;top:0;z-index:5;background:rgba(245,245,247,.85);backdrop-filter:saturate(180%) blur(18px);border-bottom:1px solid rgba(0,0,0,.07)}
nav.top .wrap{display:flex;align-items:center;gap:22px;height:52px}
nav.top b{font-size:1rem;letter-spacing:-.01em}
nav.top a{color:var(--ink2);text-decoration:none;font-size:.9rem}
nav.top a[aria-current="page"]{color:var(--ink);font-weight:600}
h1{font-size:clamp(1.8rem,4vw,2.6rem);letter-spacing:-.025em;margin:34px 0 4px}
h2{font-size:1.3rem;letter-spacing:-.02em;margin:34px 0 10px}
.sub{color:var(--ink2);margin:0 0 20px;max-width:70ch}
.card{background:var(--surface);border-radius:var(--radius);box-shadow:var(--shadow);padding:clamp(16px,2.4vw,26px)}
.bar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:0 0 14px}
input[type=search],select{font:inherit;border:1px solid var(--line);border-radius:10px;padding:8px 12px;background:var(--surface);color:var(--ink)}
input[type=search]{flex:1 1 260px}
.btn{border:0;background:var(--fill);font:inherit;font-weight:500;padding:9px 16px;border-radius:10px;cursor:pointer;color:var(--ink)}
.btn.go{background:var(--accent);color:#fff}
.btn:active{transform:scale(.97)}
.btn:disabled{opacity:.45;cursor:default}
.tw{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:.86rem;font-variant-numeric:tabular-nums}
th{color:var(--ink2);font-weight:600;font-size:.76rem;text-align:right;padding:8px 10px;border-bottom:1px solid var(--line);white-space:nowrap;cursor:pointer;user-select:none}
th.l,td.l{text-align:left}
th[aria-sort]::after{content:" \2195";color:var(--ink3)}
th[aria-sort="ascending"]::after{content:" \2191";color:var(--ink)}
th[aria-sort="descending"]::after{content:" \2193";color:var(--ink)}
td{padding:9px 10px;border-bottom:1px solid var(--grid);text-align:right;vertical-align:top}
td a{color:var(--accent);text-decoration:none;font-weight:600}
td .s{display:block;color:var(--ink2);font-size:.78rem;font-weight:400;max-width:34ch;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sid{font:inherit;font-weight:600;font-variant-numeric:tabular-nums;color:var(--accent);background:none;border:0;padding:0;cursor:pointer}
.sid:hover{text-decoration:underline}
.tag{display:inline-block;font-size:.72rem;font-weight:600;padding:2px 8px;border-radius:999px;background:var(--fill);color:var(--ink2);white-space:nowrap}
.flag{color:var(--flag);font-weight:600}
.na{color:var(--ink3)}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr));gap:16px}
.kv{display:grid;grid-template-columns:auto 1fr;gap:6px 18px;font-size:.92rem}
.kv dt{color:var(--ink2)}.kv dd{margin:0;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.wheel svg{width:100%;height:auto;display:block}
.legend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:.84rem;color:var(--ink2);margin-top:8px}
.legend i{display:inline-block;width:18px;border-top:2.5px solid;margin-right:6px;vertical-align:middle}
footer{margin:60px 0 0;padding:20px 0 30px;border-top:1px solid var(--line);color:var(--ink2);font-size:.8rem;text-align:center}
.empty{color:var(--ink2);padding:30px 0;text-align:center}
@media (prefers-reduced-motion:reduce){*{transition:none!important}}
"""


def _shell(title, active, body, data, script):
    nav = "".join(f'<a href="{h}"{" aria-current=page" if k == active else ""}>{t}</a>'
                  for k, h, t in (("logs", "/", "Logs"), ("shapes", "/shapes", "Tire shapes"),
                                  ("perf", "/performance", "Performance")))
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{html.escape(title)}</title><link rel="icon" href="/favicon.ico?v=2" type="image/x-icon"><style>{CSS}</style></head><body>'
            f'<nav class="top"><div class="wrap"><b>Whilx Data Center</b>{nav}</div></nav><main class="wrap">{body}</main>'
            f'<footer>Whilx Inc. · Data Center · {dt.date.today():%d.%m.%Y}</footer>'
            f'<script>const D = {blob};</script><script>{_ts_js()}</script><script>{COMMON_JS}{script}</script></body></html>')


COMMON_JS = r"""
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
// a unit: its System ID and the name people gave it, apart (older records carry "RX-1 654B30": the id taken out)
const given = u => !/^[0-9a-z]+$/i.test(u.id || '') ? String(u.name || '') : String(u.name || '')
  .replace(new RegExp(`(^|[^0-9a-z])${u.id}(?![0-9a-z])`, 'ig'), '$1 ').replace(/\s{2,}/g, ' ').replace(/^[\s·\-_|,;:/()[\]]+|[\s·\-_|,;:/()[\]]+$/g, '');
const unitLab = u => given(u) ? `${given(u)} · ${u.id}` : u.id;
const fx = (v, d) => v == null ? '<span class="na">—</span>' : String((+v).toFixed(d)).replace('-', '−');
const sg = (v, d) => v == null ? '<span class="na">—</span>' : (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(d);
const mss = s => { s = Math.round(s || 0); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${x}` : `${m}:${x}`; };
const COLS = ['#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300', '#6250d6', '#e34948'];
// the bottom half of the wheel with shapes on it (TS.outline: 0 deg at the bottom); items [{grid, med, col}]
function wheelSVG(items, tireText){
  const cx = 180, cy = 14, R = 168, tire = TS.parseTire(tireText || '');
  let deep = 1;
  items.forEach(it => it.med.forEach((v, j) => { if(v != null && Math.abs(it.grid[j]) <= 92) deep = Math.max(deep, -v); }));
  const sc = 0.18 * R / deep;
  const arc = rr => { const p = []; for(let g = -92; g <= 92; g += 2){ const t = g * Math.PI / 180; p.push(`${(cx - rr * Math.sin(t)).toFixed(1)} ${(cy + rr * Math.cos(t)).toFixed(1)}`); } return p; };
  let h = `<path d="M${arc(R).join('L')}L${arc(R - 5 * sc).reverse().join('L')}Z" fill="rgba(235,104,52,.09)"/>`
        + `<path d="M${arc(R).join('L')}" fill="none" stroke="#a1a1a6" stroke-dasharray="3 4"/>`;
  items.forEach(it => { const G = [], V = []; it.grid.forEach((g, j) => { if(Math.abs(g) <= 92){ G.push(g); V.push(it.med[j]); } });
    h += `<path d="${TS.outline(G, V, cx, cy, R, sc).replace(/Z$/, '')}" fill="none" stroke="${it.col}" stroke-width="2" stroke-linejoin="round"/>`; });
  h += `<text x="${cx}" y="${cy + R + 22}" text-anchor="middle" font-size="11" fill="#6e6e73">contact patch · ${tire ? `depth drawn ×${(sc / (R / tire.R)).toFixed(0)}` : 'depth drawn larger than life'} · 5 mm squish band shaded</text>`;
  return `<svg viewBox="0 0 360 222" role="img" aria-label="The bottom half of the wheel with the tire shapes">${h}</svg>`;
}
"""


LOGS_JS = r"""
let rows = Object.values(D.logs), key = 'date', dir = -1;
const sortVal = (r, k) => k === 'date' ? r.id : r[k] ?? -Infinity;
function draw(){
  const q = $('q').value.toLowerCase(), ty = $('ty').value;
  const list = rows.filter(r => (!ty || (r.type || 'none').startsWith(ty))
      && (!q || [r.title, r.name, r.purpose, r.important, r.campaign, r.type, r.tire, ...r.units.map(u => `${u.id} ${given(u)}`)].join(' ').toLowerCase().includes(q)))
    .sort((a, b) => { const x = sortVal(a, key), y = sortVal(b, key); return (x > y ? 1 : x < y ? -1 : 0) * dir; });
  $('n').textContent = `${list.length} of ${rows.length} logs`;
  document.querySelectorAll('th[data-k]').forEach(th => th.setAttribute('aria-sort', th.dataset.k === key ? (dir > 0 ? 'ascending' : 'descending') : 'none'));
  $('rows').innerHTML = list.length ? list.map(r => `<tr>
      <td class="l">${esc(r.date)}<span class="s">${esc(r.start || '')}</span></td>
      <td class="l"><a href="/log/${r.id}">${esc(r.name || r.title)}</a><span class="s" title="${esc(r.purpose)}">${esc(r.purpose || r.campaign || r.file)}</span></td>
      <td class="l">${r.type ? `<span class="tag">${esc(r.type)}</span>` : '<span class="na">—</span>'}</td>
      <td class="l">${r.units.map(u => `<button type="button" class="sid" data-id="${esc(u.id)}" title="Every log of system ${esc(u.id)}, whatever it was named">${esc(u.id)}</button>`).join(' ')}</td>
      <td class="l">${r.units.map(u => esc(given(u)) || '<span class="na">—</span>').join(', ')}</td>
      <td>${r.units.some(u => u.tire_l) ? r.units.map(u => u.tire_l ? fx(u.tire_l, 0) : '—').join(', ') : '<a href="/performance" title="No tire volume: set it on the Performance page" class="na">—</a>'}</td>
      <td>${mss(r.dur_s)}</td>
      <td>${sg(r.inf_rate, 1)}<span class="s">${r.n_inf || ''}</span></td><td>${sg(r.def_rate, 1)}<span class="s">${r.n_def || ''}</span></td>
      <td>${sg(r.heat, 2)}</td>
      <td>${r.shape ? `${fx(r.shape_depth, 1)} mm · ${fx(r.shape_w, 0)}°` : '<span class="na">—</span>'}<span class="s">${r.saved ? `${r.saved} saved` : r.shape ? (r.shape_src === 'line' ? '20 Hz line' : 'Load-Sense') : ''}</span></td>
      <td>${fx(r.shape_noise, 2)}</td><td>${fx(r.psi_noise, 3)}</td><td>${fx(r.temp_noise, 3)}</td>
      <td>${fx(r.speed_gyro, 1)}<span class="s ${r.flags.length ? 'flag' : ''}" title="${esc(r.flags.join(' · '))}">${r.flags.length ? '≠ ' + esc(r.flags[0]) : esc(r.speed_said.join(' · '))}</span></td>
    </tr>`).join('') : `<tr><td colspan="15" class="empty">No logs yet. The dashboard sends each log when it stops; Upload from LOGS takes in the ones already there.</td></tr>`;
}
document.querySelectorAll('th[data-k]').forEach(th => th.onclick = () => { if(key === th.dataset.k) dir = -dir; else { key = th.dataset.k; dir = -1; } draw(); });
$('q').oninput = draw; $('ty').onchange = draw;
$('rows').onclick = e => { const b = e.target.closest('.sid'); if(b){ $('q').value = b.dataset.id; draw(); } };   // one system, every name
$('scan').onclick = async () => { $('scan').disabled = true; await fetch('/api/scan', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'}); poll(); };
async function poll(){
  const s = await (await fetch('/api/scan')).json();
  $('scanMsg').textContent = s.running ? `Taking in ${s.done} of ${s.total}…` : (s.last ? `Took in ${s.added} log${s.added === 1 ? '' : 's'}${s.errors.length ? `; ${s.errors.length} could not be read` : ''}.` : '');
  if(s.running) setTimeout(poll, 1500); else { $('scan').disabled = false; if(s.added){ rows = Object.values((await (await fetch('/api/logs')).json()).logs); draw(); } }
}
draw(); poll();
"""

LOG_JS = r"""
const R = D.rec, $b = $('body');
const kv = pairs => `<dl class="kv">${pairs.filter(p => p[1] != null && p[1] !== '').map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join('')}</dl>`;
let h = '';
R.units.forEach(u => {
  const imu = u.imu || {}, ts = u.tire_shape;
  h += `<h2>${esc(unitLab(u))}</h2><div class="grid2">`
    + `<div class="card"><h3>System and environment</h3>${kv([['System ID', esc(u.id)], ['Given name', esc(given(u))], ['System', esc(u.system)], ['Sensors', esc(u.sensors)],
        ['Log', `${esc(R.date)} ${esc(R.start || '')} · ${mss(u.dur_s)}`], ['Campaign', esc((R.conditions || {}).campaign)],
        ['From the name', esc(Object.entries((R.conditions || {}).cond || {}).map(([k, v]) => `${v.join(', ')} ${k}`).join(' · '))],
        ['Pressure', `${fx(u.pressure.min, 2)} – ${fx(u.pressure.max, 2)} PSI`], ['Unit temperature', `${fx(u.temp.min, 1)} – ${fx(u.temp.max, 1)} °C`],
        ['Tire', esc((R.notes || {}).tire || imu.tire)],
        ['Tire volume', u.tire_l ? `${fx(u.tire_l, 1)} L` : '<a href="/performance">not set: Performance</a>'], ['Performance system', esc(u.perf_system)]])}</div>`
    + `<div class="card"><h3>Noise</h3>${kv([['Pressure', `${fx(u.pressure.noise, 4)} PSI`], ['Unit temperature', `${fx(u.temp.noise, 4)} °C`],
        ['Tire shape capture', ts ? `${fx(ts.noise_mm ?? ts.v_rms_mm, 2)} mm ${ts.noise_mm != null ? '(spread in the angle bins)' : '(V-fit RMS)'}` : null]])}
        <p class="sub" style="margin:10px 0 0;font-size:.84rem">Sample noise outside every inflate and deflate: the RMS of the second differences / √6, as the dashboard measures it.</p></div>`
    + `</div><div class="card" style="margin-top:16px"><h3>Inflate and deflate</h3>`
    + (u.inflate.runs.length || u.deflate.runs.length ? `<div class="tw"><table><thead><tr><th class="l">What</th><th>At (s)</th><th>From → to PSI</th><th>Target</th><th>PSI/min</th><th title="The system's map before this log, for this tire">Map PSI/min</th><th>vs map</th><th>Time</th><th>Heat °C/min</th><th>Unit °C</th><th class="l">Ended</th></tr></thead><tbody>`
      + [...u.inflate.runs.map(q => ['Inflate', q]), ...u.deflate.runs.map(q => ['Deflate', q])].sort((a, b) => a[1].t - b[1].t).map(([k, q]) =>
        `<tr><td class="l">${k}</td><td>${mss(q.t)}</td><td>${fx(q.p0, 2)} → ${fx(q.p1, 2)}</td><td>${fx(q.target, 2)}</td><td>${sg(q.rate, 2)}</td><td>${q.map_rate == null ? '<span class="na">—</span>' : sg(k === 'Inflate' ? q.map_rate : -q.map_rate, 2)}</td><td>${q.vs_map == null ? '<span class="na">—</span>' : sg(q.vs_map, 0) + ' %'}</td><td>${mss(q.dur)}</td>`
        + `<td>${k === 'Inflate' ? sg(q.heat, 2) : '<span class="na">—</span>'}</td><td>${fx(q.T0, 1)} → ${fx(q.T1, 1)}</td><td class="l">${esc(q.ended)}</td></tr>`).join('')
      + `</tbody></table></div><p class="sub" style="margin:10px 0 0">Median: inflate ${sg(u.inflate.rate_med, 2)} PSI/min, heat ${sg(u.inflate.heat_med, 2)} °C/min · deflate ${sg(u.deflate.rate_med, 2)} PSI/min.</p>`
      : '<p class="sub">No inflate or deflate in this log.</p>') + `</div>`
    + `<div class="grid2" style="margin-top:16px"><div class="card"><h3>IMU and speed</h3>${kv([['IMU', imu.has_imu ? 'yes' : 'no'],
        ['Wheel turning', imu.moving_s != null ? `${mss(imu.moving_s)}` : null], ['Gyro z (median)', imu.gz_dps != null ? `${fx(imu.gz_dps, 1)} °/s` : null],
        ['Rolling radius', imu.r_roll_m ? `${fx(imu.r_roll_m * 1000, 1)} mm · ${esc(imu.r_source)}` : null],
        ['Speed from the gyro', imu.speed_gyro_kmh != null ? `<b>${fx(imu.speed_gyro_kmh, 1)} km/h</b>` : null],
        ['In the file name', (imu.speed_name_kmh || []).join(', ') ? `${imu.speed_name_kmh.join(', ')} km/h` : null],
        ['In the notes', (imu.speed_notes_kmh || []).join(', ') ? `${imu.speed_notes_kmh.join(', ')} km/h` : null],
        ['Speed column', imu.speed_col_kmh ? `${imu.speed_col_kmh.join(' – ')} km/h` : null]])}`
      + ((imu.speed_set_steps || []).length ? `<div class="tw" style="margin-top:10px"><table><thead><tr><th class="l">Set from – to</th><th>Set km/h</th><th>IMU km/h</th><th>Off by</th></tr></thead><tbody>`
        + imu.speed_set_steps.map(s => `<tr><td class="l">${mss(s.a)} – ${mss(s.b)}</td><td>${fx(s.kmh, 1)}</td><td>${fx(s.imu, 1)}</td><td class="${s.err_pct != null && Math.abs(s.err_pct) > 10 ? 'flag' : ''}">${s.err_pct == null ? '—' : sg(s.err_pct, 1) + ' %'}</td></tr>`).join('')
        + `</tbody></table></div>` : '') + `</div>`
    + `<div class="card"><h3>Tire shape</h3>` + (ts ? kv([['Found from', ts.src === 'line' ? 'the 20 Hz line (gyro-placed, folded)' : 'Load-Sense'],
        ['Depth', `${fx(ts.depth, 1)} mm`], ['Width at half depth', `${fx(ts.w, 1)}°`], ['Free level', `${fx(ts.free, 1)} mm`],
        ['Wheel', `${fx(ts.rpm, 0)} rpm${ts.speed_kmh != null ? ` · ≈${fx(ts.speed_kmh, 1)} km/h` : ''}`], ['Steady stretches', ts.stretches.length]])
        + (ts.saved.length && R.grid ? `<div class="wheel" style="margin-top:12px">${wheelSVG(ts.saved.map((s, i) => ({grid:R.grid, med:s.mean || s.med, col:COLS[i % COLS.length]})), (R.notes || {}).tire)}</div>`
          + `<div class="legend">${ts.saved.map((s, i) => `<span><i style="border-color:${COLS[i % COLS.length]}"></i>${esc(s.label)} · ${fx(s.depth, 1)} mm · ${fx(s.w50, 0)}° · ${fx(s.rpm, 0)} rpm${s.noise_mm != null ? ` · noise ±${fx(s.noise_mm, 2)} mm` : ''}</span>`).join('')}</div>`
          : '<p class="sub" style="margin-top:10px">No shapes saved yet: mark them on the analysis page (they save themselves).</p>')
      : `<p class="sub">${esc(u.tire_why || 'No tire shape in this log.')}</p>`) + `</div></div>`;
});
$b.innerHTML = h;
"""

SHAPES_JS = r"""
const all = [];
D.recs.forEach(r => r.units.forEach(u => ((u.tire_shape || {}).saved || []).forEach(s => all.push({...s, grid:r.grid, log:r.title, name:(r.notes || {}).name,
  id:r._id, sid:u.id, given:given(u), type:(r.notes || {}).type || '', tire:(r.notes || {}).tire || ''}))));
const types = [...new Set(all.map(s => s.type || 'none'))], tires = [...new Set(all.map(s => s.tire).filter(Boolean))];
$('ty').innerHTML = '<option value="">Every kind of test</option>' + types.map(t => `<option>${esc(t)}</option>`).join('');
$('ti').innerHTML = '<option value="">Every tire</option>' + tires.map(t => `<option>${esc(t)}</option>`).join('');
function draw(){
  const ty = $('ty').value, ti = $('ti').value;
  const list = all.filter(s => s.grid && (!ty || (s.type || 'none') === ty) && (!ti || s.tire === ti));
  $('n').textContent = `${list.length} saved shape${list.length === 1 ? '' : 's'}`;
  $('wheel').innerHTML = list.length ? wheelSVG(list.slice(0, 12).map((s, i) => ({grid:s.grid, med:s.mean || s.med, col:COLS[i % COLS.length]})), ti) : '<p class="empty">No saved tire shapes here yet.</p>';
  $('rows').innerHTML = list.map((s, i) => `<tr><td class="l">${i < 12 ? `<span style="display:inline-block;width:18px;border-top:2.5px solid ${COLS[i % COLS.length]};vertical-align:middle;margin-right:8px"></span>` : ''}${esc(s.label)}</td>
    <td class="l"><a href="/log/${s.id}">${esc(s.name || s.log)}</a></td><td class="l">${esc(s.sid)}</td><td class="l">${esc(s.given)}</td><td class="l">${s.type ? `<span class="tag">${esc(s.type)}</span>` : ''}</td><td class="l">${esc(s.tire)}</td>
    <td>${fx(s.depth, 2)}</td><td>${fx(s.w50, 1)}</td><td>${fx(s.w10, 1)}</td><td>${fx(s.rpm, 0)}</td><td>${fx(s.psi, 2)}</td><td>${fx(s.noise_mm, 2)}</td><td>${s.kept ?? ''}</td></tr>`).join('');
}
$('ty').onchange = draw; $('ti').onchange = draw; draw();
"""


def reports():
    """Every report (reports/<id>/report.json), newest first."""
    out = []
    for f in sorted(REPORTS.glob("*/report.json"), reverse=True):
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (f.parent / "page.html").is_file():
            out.append(dict(r, id=f.parent.name))
    return out


def reports_card():
    rs = reports()
    if not rs:
        return ""
    rows = "".join(f'<tr><td class="l">{html.escape((r.get("made") or "")[:10])}</td>'
                   f'<td class="l"><a href="/reports/{html.escape(r["id"])}" target="_blank">{html.escape(r.get("title") or r["id"])}</a>'
                   f'<span class="s" style="max-width:none;white-space:normal">{html.escape(r.get("summary") or "")}</span></td>'
                   f'<td class="l">{html.escape(r.get("campaign") or "")}</td><td>{len(r.get("logs") or [])}</td></tr>' for r in rs)
    return ('<h2 style="margin:28px 0 10px">Reports</h2><p class="sub">Analyses across several logs, with their graphs and '
            'conclusions. Click one to open it.</p><div class="card tw" style="margin-bottom:28px"><table><thead><tr>'
            '<th class="l">Made</th><th class="l">Report</th><th class="l">Campaign</th><th>Logs</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')


def logs_page():
    idx = load_index()
    body = ('<h1>Logs</h1><p class="sub">Every log the dashboard sent, with its analysis: rates, heat, tire shapes, noise, and the '
            'IMU\'s speed against the speeds the log says. Click a log for all of it.</p>' + reports_card() +
            '<div class="bar"><input type="search" id="q" placeholder="Search name, purpose, system ID or name, campaign…" aria-label="Search the logs">'
            '<select id="ty" aria-label="Kind of test"><option value="">Every kind of test</option><option>Performance</option>'
            '<option>Tire shape</option><option>Other</option><option value="none">Not given</option></select>'
            '<span id="n" class="sub" style="margin:0"></span><span style="flex:1"></span>'
            '<button type="button" class="btn" id="scan">Upload from LOGS</button><span id="scanMsg" class="sub" style="margin:0"></span></div>'
            '<div class="card tw"><table><thead><tr><th class="l" data-k="date">Date</th><th class="l" data-k="title">Log</th>'
            '<th class="l" data-k="type">Kind</th><th class="l">System ID</th><th class="l">Given name</th><th data-k="tire_l">Tire L</th><th data-k="dur_s">Long</th><th data-k="inf_rate">Inflate PSI/min</th>'
            '<th data-k="def_rate">Deflate PSI/min</th><th data-k="heat">Heat °C/min</th><th data-k="shape_depth">Tire shape</th>'
            '<th data-k="shape_noise">Shape noise mm</th><th data-k="psi_noise">PSI noise</th><th data-k="temp_noise">°C noise</th>'
            '<th data-k="speed_gyro">Gyro km/h</th></tr></thead><tbody id="rows"></tbody></table></div>')
    return _shell("Data Center", "logs", body, idx, LOGS_JS)


def log_page(lid):
    rec = record(lid)
    if rec is None:
        return None
    n = rec.get("notes") or {}
    title = n.get("name") or rec.get("title")
    files = [f for f in FILES if (STORE / lid / f).is_file()]
    links = " · ".join(f'<a href="/store/{lid}/{f}" {"target=_blank" if f.endswith(".html") else "download"}>'
                       f'{"Open the analysis page" if f.endswith(".html") else "Download the log"}</a>' for f in files)
    body = (f'<h1>{html.escape(title)}</h1><p class="sub">{html.escape(rec.get("date") or "")} {html.escape(rec.get("start") or "")}'
            f'{" · " + html.escape(n["type"]) if n.get("type") else ""} · {html.escape(rec.get("file") or "")}<br>'
            f'{html.escape(n.get("purpose") or "")}{(" · " + html.escape(n["important"])) if n.get("important") else ""}</p>'
            f'<p>{links}</p><div id="body"></div>')
    return _shell(title, "", body, dict(rec=rec), LOG_JS)


def shapes_page():
    idx = load_index()
    recs = []
    for lid, row in idx["logs"].items():
        if row.get("saved"):
            rec = record(lid)
            if rec:
                rec["_id"] = lid
                recs.append(rec)
    body = ('<h1>Tire shapes</h1><p class="sub">Every tire shape saved from a log\'s analysis page, on the bottom half of the '
            'wheel (the first 12 of the list). Filter by the kind of test and the tire.</p>'
            '<div class="bar"><select id="ty" aria-label="Kind of test"></select><select id="ti" aria-label="Tire"></select>'
            '<span id="n" class="sub" style="margin:0"></span></div>'
            '<div class="grid2"><div class="card wheel" id="wheel"></div><div class="card tw"><table><thead><tr><th class="l">Shape</th>'
            '<th class="l">Log</th><th class="l">System ID</th><th class="l">Given name</th><th class="l">Kind</th><th class="l">Tire</th><th>Depth mm</th><th>w50 °</th>'
            '<th>w10 °</th><th>rpm</th><th>PSI</th><th>Noise mm</th><th>Turns</th></tr></thead><tbody id="rows"></tbody></table></div></div>')
    return _shell("Tire shapes · Data Center", "shapes", body, dict(recs=recs), SHAPES_JS)


# ============================================================================ Performance: the tire each log unit was on
PERF_RUNS = REPO / "tools" / "Perf" / "runs.json"
PERF_V = 3                   # perf_tool.CACHE_V
_tires = dict(queue=[], running=None, done=[], errors=[])
_tires_lock = threading.Lock()


def perf_rows():
    """Every log unit in the performance store (tools/Perf/runs.json: every log in LOGS) with inflates or deflates:
    its tire volume and system as its log's Notes sheet has them; and the Data Center id when the log is here."""
    try:
        cache = json.loads(PERF_RUNS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    logs = cache.get("logs", {}) if cache.get("version") == PERF_V else {}
    have = load_index()["logs"]
    rows = []
    for e in logs.values():
        if e.get("error"):
            continue
        for u in e.get("units") or []:
            runs = u.get("runs") or []
            if not runs:
                continue
            rel = e["rel"]
            row = have.get(e.get("log_id") or "") or {}
            rows.append(dict(rel=rel, log_id=e.get("log_id"), dc=bool(row), date=e.get("date"), start=e.get("start"),
                             name=row.get("name") or Path(rel).stem, folder=rel.rsplit("/", 1)[0] if "/" in rel else "",
                             unit=u["id"], given=next((x.get("name") for x in row.get("units") or [] if x["id"] == u["id"]), ""),
                             n_inf=sum(r.get("kind") == "INF" for r in runs), n_def=sum(r.get("kind") == "DEF" for r in runs),
                             tire_l=u.get("tire_l"), perf_system=u.get("perf_system"),
                             csv=rel.lower().endswith(".csv")))
    rows.sort(key=lambda r: (r["log_id"] or "", r["unit"]), reverse=True)
    return dict(rows=rows, store=bool(logs), made=cache.get("made"))


def _tires_worker():
    """One log at a time: the Notes sheet, the page, the Data Center and the performance store (log_review.save_tires)."""
    import log_review
    while True:
        with _tires_lock:
            if not _tires["queue"]:
                _tires["running"] = None
                return
            job = _tires["queue"].pop(0)
            _tires["running"] = job["rel"]
        try:
            res = log_review.save_tires(log_review.safe_log(job["rel"]), job["units"])
            if not res.get("ok"):
                raise RuntimeError(res.get("error"))
            with _tires_lock:
                _tires["done"].append(job["rel"])
        except Exception as e:  # noqa: BLE001
            with _tires_lock:
                _tires["errors"].append(f"{Path(job['rel']).name}: {e}")
        print(f"{dt.datetime.now():%H:%M:%S}  tire set: {job['rel']}", flush=True)


def queue_tires(body):
    """{rel, units: {unit id: {tire_l, perf_system}}} (or {jobs: [...]}) -> queued; the worker saves them in turn."""
    import perf_systems as psys
    jobs = body.get("jobs") or [body]
    for j in jobs:
        for v in (j.get("units") or {}).values():       # refuse a typo before anything is queued
            psys.clean_tire_l((v or {}).get("tire_l"))
            psys.clean_system((v or {}).get("perf_system"))
    with _tires_lock:
        start = _tires["running"] is None and not _tires["queue"]
        if start:
            _tires.update(done=[], errors=[])
        for j in jobs:
            if j.get("rel"):
                _tires["queue"].append(dict(rel=str(j["rel"]), units=j.get("units") or {}))
        if start:
            _tires["running"] = "…"
            threading.Thread(target=_tires_worker, daemon=True).start()
    return tires_state()


def tires_state():
    with _tires_lock:
        return dict(ok=True, queued=len(_tires["queue"]), running=_tires["running"], done=list(_tires["done"]),
                    errors=list(_tires["errors"]))


PERF_JS = r"""
const SYS = D.systems, ROWS = D.rows;
const sysOpts = v => '<option value="">—</option>' + SYS.map(s => `<option value="${esc(s.key)}"${s.key === v ? ' selected' : ''}>${esc(s.label)}</option>`).join('');
const need = r => !(r.tire_l > 0) || !r.perf_system;
const key = r => r.rel + '|' + r.unit;
function draw(){
  const q = $('q').value.toLowerCase(), only = $('only').checked;
  const list = ROWS.filter(r => (!only || need(r)) && (!q || [r.name, r.rel, r.unit, r.given, r.perf_system, r.date].join(' ').toLowerCase().includes(q)));
  $('n').textContent = `${list.length} of ${ROWS.length} log units · ${ROWS.filter(need).length} without a tire`;
  $('rows').innerHTML = list.length ? list.map(r => `<tr data-k="${esc(key(r))}" class="${need(r) ? 'blank' : ''}">
    <td class="l">${esc(r.date || '')}<span class="s">${esc(r.start || '')}</span></td>
    <td class="l">${r.dc ? `<a href="/log/${esc(r.log_id)}">${esc(r.name)}</a>` : esc(r.name)}<span class="s" title="${esc(r.rel)}">${esc(r.folder || r.rel)}</span></td>
    <td class="l"><b>${esc(r.unit)}</b>${r.given ? `<span class="s">${esc(r.given)}</span>` : ''}</td>
    <td>${r.n_inf}</td><td>${r.n_def}</td>
    <td>${r.csv ? '<span class="na" title="A CSV log has no Notes sheet">CSV</span>' : `<input class="tl" type="number" min="1" max="2000" step="0.5" inputmode="decimal" value="${r.tire_l != null ? esc(r.tire_l) : ''}" aria-label="Tire volume of ${esc(r.unit)} in ${esc(r.name)}">`}</td>
    <td class="l">${r.csv ? '' : `<select class="ps" aria-label="System of ${esc(r.unit)} in ${esc(r.name)}">${sysOpts(r.perf_system)}</select>`}</td>
    <td class="l st"></td></tr>`).join('') : '<tr><td colspan="8" class="empty">No log units here.' + (D.store ? '' : ' The performance store is empty: open the Inflate and deflate performance tool once (it reads LOGS).') + '</td></tr>';
  mark();
}
function rowOf(tr){ return ROWS.find(r => key(r) === tr.dataset.k); }
function changed(tr){ const r = rowOf(tr), tl = tr.querySelector('.tl'), ps = tr.querySelector('.ps');
  if (!tl) return false;
  return (tl.value === '' ? null : +tl.value) !== (r.tire_l ?? null) || (ps.value || null) !== (r.perf_system || null); }
function mark(){ const n = [...document.querySelectorAll('#rows tr[data-k]')].filter(changed).length;
  $('save').disabled = !n; $('save').textContent = n ? `Save ${n} change${n > 1 ? 's' : ''}` : 'Save changes'; }
$('rows').oninput = $('rows').onchange = e => { const tr = e.target.closest('tr'); if (tr) tr.classList.toggle('edited', changed(tr)); mark(); };
$('fill').onclick = () => { const L = $('fl').value, s = $('fs').value;
  document.querySelectorAll('#rows tr.blank').forEach(tr => { const tl = tr.querySelector('.tl'), ps = tr.querySelector('.ps'); if (!tl) return;
    if (L && !tl.value) tl.value = L; if (s && !ps.value) ps.value = s; tr.classList.toggle('edited', changed(tr)); });
  mark(); };
$('save').onclick = async () => {
  const by = {};
  document.querySelectorAll('#rows tr[data-k]').forEach(tr => { if (!changed(tr)) return; const r = rowOf(tr);
    (by[r.rel] = by[r.rel] || {})[r.unit] = {tire_l: tr.querySelector('.tl').value === '' ? null : +tr.querySelector('.tl').value,
                                              perf_system: tr.querySelector('.ps').value || null};
    tr.querySelector('.st').textContent = 'queued'; });
  const jobs = Object.entries(by).map(([rel, units]) => ({rel, units}));
  if (!jobs.length) return;
  $('save').disabled = true;
  const res = await (await fetch('/api/log_tires', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({jobs})})).json();
  if (!res.ok) { $('msg').textContent = 'Not saved: ' + res.error; mark(); return; }
  jobs.forEach(j => Object.entries(j.units).forEach(([u, v]) => { const r = ROWS.find(x => x.rel === j.rel && x.unit === u); Object.assign(r, v); }));
  poll();
};
async function poll(){
  const s = await (await fetch('/api/log_tires')).json();
  const busy = s.running || s.queued;
  $('msg').textContent = busy ? `Saving into the logs: ${s.done.length} done, ${s.queued + (s.running ? 1 : 0)} to go (each log's page is made again and its runs go into the maps)…`
    : s.done.length || s.errors.length ? `Saved into ${s.done.length} log${s.done.length === 1 ? '' : 's'}${s.errors.length ? `; ${s.errors.length} not: ${s.errors.slice(0, 3).join(' · ')}` : ''}.` : '';
  document.querySelectorAll('#rows tr[data-k]').forEach(tr => { const r = rowOf(tr), st = tr.querySelector('.st');
    if (s.done.includes(r.rel)) { st.textContent = '✓ saved'; tr.classList.remove('edited'); tr.classList.toggle('blank', need(r)); }
    else if (s.running === r.rel) st.textContent = 'saving…'; });
  if (busy) setTimeout(poll, 2000); else mark();
}
$('q').oninput = draw; $('only').onchange = draw;
$('fs').innerHTML = sysOpts('');
draw(); poll();
"""


def performance_page():
    import perf_systems as psys
    data = perf_rows()
    data["systems"] = [dict(key=k, label=psys.label(k)) for k in psys.systems()]
    body = ('<h1>Performance</h1><p class="sub">The inflate and deflate maps keep every rate in PSI·L/min (the rate times the '
            'tire\'s volume), one map per system. A log unit counts once it has its tire volume and its system: the dashboard '
            'asks for them when a unit is first put on a tire; set them here for older logs. Saving writes them into the '
            'log\'s Notes sheet, makes its page again (with each run against the map) and puts its runs into the maps. '
            'A blank stays out.</p>'
            '<div class="bar"><input type="search" id="q" placeholder="Search log, folder, unit, system…" aria-label="Search">'
            '<label class="sub" style="margin:0"><input type="checkbox" id="only" checked> Only without a tire</label>'
            '<span id="n" class="sub" style="margin:0"></span><span style="flex:1"></span>'
            f'<a class="btn" href="http://127.0.0.1:5078/" target="_blank" rel="noopener">Open the performance tool</a></div>'
            '<div class="bar"><span class="sub" style="margin:0">Fill the blank rows shown with</span>'
            '<input type="number" id="fl" min="1" max="2000" step="0.5" placeholder="L" aria-label="Tire volume for the blank rows" style="width:7em">'
            '<select id="fs" aria-label="System for the blank rows"></select><button type="button" class="btn" id="fill">Fill</button>'
            '<span style="flex:1"></span><button type="button" class="btn go" id="save" disabled>Save changes</button></div>'
            '<p id="msg" class="sub" aria-live="polite"></p>'
            '<style>tr.blank td{background:#fff8e6}tr.edited td{background:#eaf3ff}td input.tl{width:6.5em;text-align:right}'
            'td input.tl,td select.ps{font:inherit;border:1px solid var(--line);border-radius:8px;padding:5px 8px;background:var(--surface)}</style>'
            '<div class="card tw"><table><thead><tr><th class="l">Date</th><th class="l">Log</th><th class="l">Unit</th>'
            '<th>Inflates</th><th>Deflates</th><th>Tire, L</th><th class="l">System</th><th class="l"></th></tr></thead>'
            '<tbody id="rows"></tbody></table></div>')
    return _shell("Performance · Data Center", "perf", body, data, PERF_JS)



# ============================================================================ the server
def serve(port=PORT, open_browser=True):
    STORE.mkdir(parents=True, exist_ok=True)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, body, ctype="text/html; charset=utf-8", code=200):
            b = body if isinstance(body, bytes) else body.encode("utf-8")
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
            try:
                if u.path == "/api/hello":
                    return self._json(dict(app=APP))
                if u.path == "/favicon.ico":              # the Whilx mark, on every page's tab
                    return self._send((HERE / "favicon.ico").read_bytes(), "image/x-icon")
                if u.path == "/api/logs":
                    return self._json(load_index())
                if u.path == "/api/scan":
                    return self._json(_scan)
                if u.path == "/api/tires":                # a stored analysis page's tire picker
                    import log_review
                    return self._json(log_review.tires())
                if u.path == "/api/campaigns":            # a stored analysis page's campaign picker
                    import log_review
                    return self._json(log_review.campaigns((parse_qs(u.query).get("rel") or [""])[0]))
                if u.path == "/":
                    return self._send(logs_page())
                if u.path == "/shapes":
                    return self._send(shapes_page())
                if u.path == "/performance":
                    return self._send(performance_page())
                if u.path == "/api/log_tires":
                    return self._json(tires_state())
                m = re.fullmatch(r"/reports/([a-z0-9_]+)", u.path)
                if m and (REPORTS / m.group(1) / "page.html").is_file():
                    return self._send((REPORTS / m.group(1) / "page.html").read_bytes())
                if u.path == "/api/reports":
                    return self._json(dict(reports=reports()))
                m = re.fullmatch(r"/log/([a-z0-9_\-]+)", u.path)
                if m:
                    _fresh(m.group(1))
                    page = log_page(m.group(1))
                    return self._send(page) if page else self._send("No such log", "text/plain", 404)
                m = re.fullmatch(r"/store/([a-z0-9_\-]+)/(log\.xlsx|log\.xlsm|log\.csv|view\.html|record\.json)", u.path)
                if m and m.group(2) in ("view.html", "record.json"):
                    _fresh(m.group(1))
                if m and (STORE / m.group(1) / m.group(2)).is_file():
                    f = STORE / m.group(1) / m.group(2)
                    ctype = {"view.html": "text/html; charset=utf-8", "record.json": "application/json"}.get(
                        f.name, "application/octet-stream")
                    return self._send(f.read_bytes(), ctype)
                return self._send("Not found", "text/plain", 404)
            except Exception as e:  # noqa: BLE001
                return self._send(f"That did not work: {type(e).__name__}: {e}", "text/plain; charset=utf-8", 500)

        def do_POST(self):
            u = urlparse(self.path)
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                return self._json(dict(ok=False, error="JSON only"), 415)
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
                if u.path == "/api/upload":
                    files = {k: base64.b64decode(v) for k, v in (body.get("files") or {}).items() if k in FILES}
                    lid = ingest(body.get("record"), files)
                    print(f"{dt.datetime.now():%H:%M:%S}  took in {lid}  ({(body.get('record') or {}).get('file')})", flush=True)
                    return self._json(dict(ok=True, id=lid))
                if u.path == "/api/log_tires":
                    # Performance: the tire volume and system of log units, saved into the logs in LOGS on this
                    # computer (dash/log_review.save_tires), one at a time in the background.
                    return self._json(queue_tires(body))
                if u.path == "/api/log_shapes":
                    # Save on a stored analysis page: on this computer the log is in LOGS - saved there the dashboard's
                    # way (dash/log_review.py), which sends it back here. In the cloud there is no LOGS to save into.
                    import log_review
                    try:
                        log = log_review.safe_log(body.get("rel") or "")
                    except ValueError:
                        return self._json(dict(ok=False, error="that log is not in LOGS on this computer: save it from the dashboard or TOOLS"), 404)
                    return self._json(log_review.save_shapes(log, body))
                if u.path == "/api/log_tire":           # a stored analysis page's tire picker (as the campaign's)
                    import log_review
                    try:
                        log = log_review.safe_log(body.get("rel") or "")
                    except ValueError:
                        return self._json(dict(ok=False, error="that log is not in LOGS on this computer: set it on the online Data Center"), 404)
                    return self._json(log_review.save_tire(log, body.get("tire") or "", body.get("tire_l"),
                                                           body.get("units") or None, bool(body.get("new"))))
                if u.path == "/api/tires":
                    import log_review
                    return self._json(log_review.add_tire(body.get("size") or "", body.get("tire_l")))
                if u.path == "/api/log_campaign":
                    # a stored analysis page's campaign picker: the log in LOGS here, moved the dashboard's way
                    import log_review
                    try:
                        log = log_review.safe_log(body.get("rel") or "")
                    except ValueError:
                        return self._json(dict(ok=False, error="that log is not in LOGS on this computer: move it on the online Data Center"), 404)
                    return self._json(log_review.save_campaign(log, body.get("campaign") or ""))
                if u.path == "/api/scan":
                    if not _scan["running"]:
                        threading.Thread(target=scan, daemon=True).start()
                    return self._json(dict(ok=True))
                return self._json(dict(ok=False, error="not found"), 404)
            except Exception as e:  # noqa: BLE001
                return self._json(dict(ok=False, error=f"{type(e).__name__}: {e}"), 400)

    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", port), H)
    except OSError:
        raise SystemExit(f"Port {port} is taken: the Data Center is probably running already (http://127.0.0.1:{port}/)")
    url = f"http://127.0.0.1:{port}/"
    print(f"Whilx Data Center: {url}   (store: {STORE})   Ctrl+C to stop", flush=True)
    threading.Thread(target=refresh_all, daemon=True).start()   # a page for a stored log that has none
    if all(cloud_push.settings()):                                # the site's new logs analyzed here, every CATCH_UP_S
        threading.Thread(target=_catch_up_loop, daemon=True, name="cloud-catch-up").start()
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="The Whilx Data Center: every log and its analysis.")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--scan", action="store_true", help="take in every log in LOGS with a view page first")
    ap.add_argument("--catch-up", action="store_true", help="analyze the online Data Center's logs that need it, then exit")
    ap.add_argument("--records", nargs="*", metavar="ID", help="remake every stored log's record (or these ids), "
                    "pages kept, then exit")
    a = ap.parse_args()
    if a.catch_up:
        n, b = cloud_catch_up()
        print(f"Done: {n} analyzed, {b} not")
        sys.exit(1 if b else 0)
    if a.records is not None:
        sys.exit(1 if remake_records(a.records or None) else 0)
    if a.scan:
        scan()
        print(f"took in {_scan['added']} of {_scan['total']}" + (f"; {len(_scan['errors'])} not read" if _scan["errors"] else ""))
    serve(a.port, not a.no_open)


if __name__ == "__main__":
    main()
