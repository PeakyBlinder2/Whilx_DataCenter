"""log_library.py - the log library behind the tool page (tools_hub.py): every dashboard log in Software/LOGS with
its campaign, units, inflates and deflates and tire shapes, the logs that came in today, adding a new log, and the
pages that look at one log or compare several.

It reads what the tools already keep, so the list opens in seconds:
    tools/Perf/runs.json            every log's inflates and deflates (perf_tool.py's scan)
    tools/Perf/rates.json           each system's rate map (perf_tool.py)
    tools/TireShape/catalog.json    every log and unit that shows the wheel turning (tire_profiles.py's scan)
    tools/TireShape/shapes/         the saved tire shapes, and their predicted dips (tire_predict.py)
and, first of all, the analysis the dashboard's LOG button makes when a log stops: "<log> view.html" next to the log
(log_viewer.py) and the record inside it (log_viewer.summary: unit names, inflates and deflates, tire shape). A log
with neither is "not read yet": it is read by itself (its analysis made as the LOG button makes it, then the tools'
own scans), and new logs in LOGS are noticed by themselves (WATCH_S).

Pages (served by tools_hub.py):
    /view?rel=...                   one log: the log viewer's own page (log_viewer.page), nothing written in LOGS
    /viewcmp?rel=...&rel=...        up to 6 logs: pressure and unit temperature on one time axis, and their numbers
    /rates?rel=...&rel=...          up to 6 logs: their rate at each pressure against the system's map
"""
import sys
sys.dont_write_bytecode = True

import base64
import contextlib
import datetime as dt
import html
import importlib
import json
import re
import statistics
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
import perf_tool as pt  # noqa: E402  (imports tire_profiles and log_viewer)
import tire_profiles as tp  # noqa: E402
import log_viewer as lv  # noqa: E402

LOGS = tp.LOGS
MAX_PICK = 6
# the validated categorical order (dataviz reference, slots 1-6): one colour per log on the compare pages
COLORS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300"]
POINTS = ["circle", "triangle", "rect", "rectRot", "star", "crossRot"]      # the second cue for each log's dots
DASHES = [[], [6, 3], [2, 3], [10, 3, 2, 3]]                                # the units of one log
MAX_ADD = 300 * 1024 * 1024
EXTS = (".xlsx", ".csv")
WATCH_S = 15                 # how often LOGS is looked at for new logs


def _r(x, n=2):
    return None if x is None else round(float(x), n)


def safe_log(rel):
    """A log path from the page -> the file, only inside LOGS."""
    p = (LOGS / str(rel)).resolve()
    if LOGS.resolve() not in p.parents or not p.is_file() or p.suffix.lower() not in EXTS:
        raise ValueError(f"no such log: {rel}")
    return p


# ============================================================================ the index
def _snap(rows):
    if not rows:
        return None
    return [dict(label=r.get("label") or "", med=[_r(v, 1) for v in r["med"]],
                 pred=[_r(v, 1) for v in r["pred"]] if r.get("pred") else None,
                 depth=r.get("depth"), pdepth=r.get("pdepth")) for r in rows]


_recs = {}                                   # view page -> (mtime, its record): pages are read once per change


def page_record(f):
    """The record of a log's analysis page (the LOG button's, log_viewer.py), or None when it has none."""
    import data_center_client as dcc            # dash/ is on the path through log_viewer
    v = f.with_name(f"{f.stem} view.html")
    try:
        mt = v.stat().st_mtime
    except OSError:
        return None
    hit = _recs.get(str(v))
    if hit and hit[0] == mt:
        return hit[1]
    try:
        rec = dcc.record_of(v.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        rec = None
    _recs[str(v)] = (mt, rec)
    return rec


def _from_record(rec, rel, names):
    """A log's units, tire and pressure span for its card, from its analysis record."""
    units, ps, tire = [], [], []
    for u in rec.get("units") or []:
        sys_, why = pt.system_of(rel, u["id"], names, u)
        steps = []
        for kind, sign in (("inflate", 1), ("deflate", -1)):
            for q in (u.get(kind) or {}).get("runs") or []:
                if None not in (q.get("t"), q.get("dur"), q.get("p0"), q.get("p1")):
                    steps.append([_r(q["t"], 1), _r(q["dur"], 1), _r(q["p0"]), _r(q["p1"]), sign])
                    ps += [q["p0"], q["p1"]]
        steps.sort(key=lambda x: x[0])
        units.append(dict(id=u["id"], name=lv.given_name(u["id"], u.get("name") or names.get(u["id"])), system=sys_, why=why,
                          steps=steps, n_inf=sum(1 for x in steps if x[4] > 0), n_def=sum(1 for x in steps if x[4] < 0), n_pts=0))
        ts_ = u.get("tire_shape")
        if ts_:
            tire.append(dict(id=None, unit=lv.unit_label(u["id"], u.get("name")), rpm=ts_.get("rpm"), depth=ts_.get("depth"),
                             turns=ts_.get("n"), src=ts_.get("src"), snap=None, shapes=[]))
        pr = u.get("pressure") or {}
        if not ps and pr.get("min") is not None:
            ps += [pr["min"], pr["max"]]
    return units, tire, ps


def build_index():
    """Every log in LOGS -> one record for the picker, from the tools' caches (nothing is read from the logs)."""
    cache = pt._load(pt.RUNS, {})
    runs = cache.get("logs", {}) if cache.get("version") == pt.CACHE_V else {}
    cat = tp.load_catalog().get("cards", [])
    libs = tp.libraries()
    try:
        snaps = tp.snapshots(cat)
    except Exception as e:  # noqa: BLE001   (a prediction never stops the list)
        print(f"no tire snapshots: {type(e).__name__}: {e}")
        snaps = {}
    names = pt.unit_names()
    cards_by_rel = {}
    for c in cat:
        if c.get("ok"):
            cards_by_rel.setdefault(c["rel"], []).append(c)
    shapes_by_card = {(lib.get("card") or cid): [f"{lib.get('card') or cid}:{k}" for k in range(len(lib.get("shapes") or []))]
                      for cid, lib in libs.items()}
    today = dt.date.today()
    logs, unread, bad, behind = [], [], 0, 0
    folders = {}
    for f in tp.log_files():
        rel = f.relative_to(LOGS).as_posix()
        st = f.stat()
        key = f"{rel}|{st.st_size}|{int(st.st_mtime)}"
        folder = rel.rsplit("/", 1)[0] if "/" in rel else ""
        date, clock = tp._stamp(rel, f)
        is_today = dt.date.fromtimestamp(st.st_mtime) == today or date == today.isoformat()
        e = runs.get(key)
        rec = page_record(f)
        if e is None and rec is not None:
            behind += 1                          # listed from its page; the rates and tire scans have not read it
        if e is None and rec is None:
            unread.append(dict(rel=rel, file=f.name, folder=folder, today=is_today, mb=round(st.st_size / 1e6, 1)))
            continue
        if e is not None and e.get("error") and rec is None:
            bad += 1
            continue
        folders[folder] = max(folders.get(folder, 0), st.st_mtime)
        camp, base = tp.campaign_of(rel)
        label, cond, kinds = tp.describe(rel, base)
        units, ps = [], []
        for u in ((e or {}).get("units") or []) if rec is None else []:
            sys_, why = pt.system_of(rel, u["id"], names, u)
            steps = []
            for r in u.get("runs") or []:
                d = pt.KIND.get(r.get("kind"))
                if d and None not in (r.get("t_cmd"), r.get("dur"), r.get("p0"), r.get("p1")):
                    steps.append([_r(r["t_cmd"], 1), _r(r["dur"], 1), _r(r["p0"]), _r(r["p1"]), 1 if d == "inflate" else -1])
                    ps += [r["p0"], r["p1"]]
            n_pts = sum(len(r.get("pts") or []) for r in u.get("runs") or [])
            units.append(dict(id=u["id"], name=lv.given_name(u["id"], names.get(u["id"])), system=sys_, why=why, steps=steps,
                              n_inf=sum(1 for s in steps if s[4] > 0), n_def=sum(1 for s in steps if s[4] < 0), n_pts=n_pts))
        tire = [dict(id=c["id"], unit=c.get("unit"), rpm=c.get("rpm"), depth=c.get("depth"), turns=c.get("turns"),
                     snap=_snap(snaps.get(c["id"])), shapes=shapes_by_card.get(c["id"], []))
                for c in cards_by_rel.get(rel, [])]
        if rec is not None:                      # the LOG button's analysis: units, names, runs, its tire shape
            units, rtire, ps = _from_record(rec, rel, names)
            tire = tire or rtire                 # the tire picker's cards when it has the log (its Tire shapes page)
        logs.append(dict(rel=rel, name=label or f.stem, file=f.name, folder=folder, campaign=camp, date=date, time=clock,
                         today=is_today, kinds=kinds, cond={k: v for k, v in cond.items()}, units=units, tire=tire,
                         psi=[_r(min(ps), 1), _r(max(ps), 1)] if ps else None))
    for u in unread:
        if u["folder"]:
            folders.setdefault(u["folder"], 0)
    rates = pt._load(pt.RATES, {}).get("systems") or {}
    maps = {s: {d: (dict(kp=m["kp"], kr=[_r(v) for v in m["kr"]]) if m else None) for d, m in (rates.get(s) or {}).items()}
            for s in pt.SYSTEMS}
    every_dir = sorted((p for p in LOGS.iterdir() if p.is_dir()), key=lambda p: -p.stat().st_mtime) if LOGS.is_dir() else []
    return dict(made=dt.datetime.now().isoformat(timespec="seconds"), today=today.isoformat(), logs=logs, unread=unread,
                bad=bad, behind=behind, maps=maps, snap_deg=tp.SNAP_DEG, max_pick=MAX_PICK,
                folders=[p.name for p in every_dir], logs_dir=str(LOGS))


class _Progress:
    """stdout of the tools' scans -> which log is being read."""

    def __init__(self, lib, what):
        self.lib, self.what = lib, what

    def write(self, s):
        for line in s.splitlines():
            line = line.strip()
            if line.startswith("reading "):
                with self.lib.lock:
                    self.lib.state.update(current=line[8:], done=self.lib.state["done"] + 1, what=self.what)
        return len(s)

    def flush(self):
        pass


class Library:
    def __init__(self):
        self.lock = threading.Lock()
        self.data = None
        self.want_read = False
        self.state = dict(busy=True, what="Opening the log library", current="", done=0, total=0, error=None)
        self.views = {}
        self.seen = None
        threading.Thread(target=self._refresh, daemon=True).start()
        threading.Thread(target=self._watch, daemon=True).start()

    def _watch(self):
        """New, renamed or changed logs and analysis pages in LOGS (the dashboard's LOG button) -> the list again;
        logs not read yet -> read by themselves."""
        import time
        while True:
            time.sleep(WATCH_S)
            try:
                sig = sorted((str(f), int(f.stat().st_mtime)) for f in LOGS.rglob("*")
                             if f.is_file() and (f.suffix.lower() in EXTS or f.name.endswith(" view.html"))
                             and not f.name.startswith("~$"))
            except OSError:
                continue
            with self.lock:
                busy, changed, first = self.state["busy"], sig != self.seen, self.seen is None
                if not busy:
                    self.seen = sig
            if busy or not changed:
                continue
            if first:                                    # the start's own listing is fresh: read what it left
                if (self.data or {}).get("unread") or (self.data or {}).get("behind"):
                    self.read_new()
                continue
            with self.lock:
                self.state = dict(busy=True, what="New logs: listing them", current="", done=0, total=0, error=None)
            self._refresh()
            if (self.data or {}).get("unread") or (self.data or {}).get("behind"):
                self.read_new()

    def _refresh(self, error=None):
        try:
            data = build_index()
            with self.lock:
                self.data, self.state = data, dict(busy=False, what="", current="", done=0, total=0, error=error)
        except Exception as e:  # noqa: BLE001
            with self.lock:
                self.state.update(busy=False, error=f"{type(e).__name__}: {e}")
        with self.lock:
            again = self.want_read
        if again:                                       # a read asked for while the list was busy
            self.read_new()

    def snapshot(self):
        with self.lock:
            return dict(ready=self.data is not None, state=dict(self.state), data=self.data)

    def read_new(self):
        """Read the logs not read yet, with the tools' own scans (perf_tool, then the tire picker), then list again.
        Asked while the list is busy, it runs right after."""
        with self.lock:
            self.want_read = True
            if self.state["busy"]:
                return True
            self.want_read = False
            n = len((self.data or {}).get("unread") or [])
            self.state = dict(busy=True, what="Reading the new logs", current="", done=0, total=2 * n, error=None)
        threading.Thread(target=self._read, daemon=True).start()
        return True

    def _read(self):
        error = None
        try:
            import log_review                           # the LOG button's analysis, for the logs that have none
            todo = [LOGS / u["rel"] for u in (self.data or {}).get("unread") or []]
            for k, f in enumerate(todo):
                with self.lock:
                    self.state.update(what="Their analysis (as the LOG button makes it)", current=f.name, done=k)
                if f.is_file():
                    log_review.fresh_view(f)
            with contextlib.redirect_stdout(_Progress(self, "Inflates and deflates")):
                pt.App()                                # scan + the rate maps (writes runs.json, rates.json)
            with contextlib.redirect_stdout(_Progress(self, "Tire shapes")):
                tp.scan()                               # writes catalog.json
        except Exception as e:  # noqa: BLE001
            error = f"Not every log was read: {type(e).__name__}: {e}"
        with self.lock:
            self.state.update(what="Listing the logs again", current="")
        self._refresh(error)

    # ------------------------------------------------------------------ adding a log
    def add(self, folder, new_folder, files):
        """Copy recorded logs into LOGS (an existing folder, a new one, or the top), then read them."""
        if new_folder:
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(new_folder)).strip().strip(".")
            if not name:
                raise ValueError("give the new folder a name")
            dest = LOGS / name
        elif folder:
            dest = (LOGS / str(folder)).resolve()
            if dest.parent != LOGS.resolve() or not dest.is_dir():
                raise ValueError(f"no folder {folder} in LOGS")
        else:
            dest = LOGS
        added = []
        for f in files:
            fname = Path(str(f.get("name") or "")).name
            if not fname.lower().endswith(EXTS) or fname.startswith("~$"):
                raise ValueError(f"{fname or 'that file'}: a dashboard log is an .xlsx or a .csv")
            data = base64.b64decode(f.get("b64") or "")
            if not data or len(data) > MAX_ADD:
                raise ValueError(f"{fname}: empty, or over {MAX_ADD // 2 ** 20} MB")
            dest.mkdir(parents=True, exist_ok=True)
            out = dest / fname
            if out.exists():
                if out.read_bytes() == data:
                    added.append(dict(rel=out.relative_to(LOGS).as_posix(), already=True))
                    continue
                raise ValueError(f"a different {fname} is already in {out.parent.relative_to(LOGS.parent).as_posix()}")
            tmp = out.with_name(out.name + ".part")
            tmp.write_bytes(data)
            tmp.replace(out)
            added.append(dict(rel=out.relative_to(LOGS).as_posix(), already=False))
        if any(not a["already"] for a in added):
            self.read_new()                             # the scans find the new files by themselves
        return added

    # ------------------------------------------------------------------ pages
    def view_page(self, rel):
        f = safe_log(rel)
        import data_center_client as dcc       # dash/ is on the path through log_viewer
        pv = dcc.page_version()
        if pv != getattr(self, "pv", pv):       # log_viewer.py changed while TOOLS runs: its newest looks
            importlib.reload(lv)
        self.pv = pv
        key = (rel, f.stat().st_mtime, pv)
        if key not in self.views:
            data = lv.build(f)
            data["record"] = lv.summary(data, f)   # the page's Save names the log by the record's rel
            page = lv.page(data)
            self.views = dict(list(self.views.items())[-2:] + [(key, page)])
        return self.views[key]


def _thin(pts, n=1500):
    step = max(1, len(pts) // n)
    return pts[::step]


def _names(rels):
    rels = [r for r in dict.fromkeys(rels) if r][:MAX_PICK]
    if not rels:
        raise ValueError("pick at least one log")
    for r in rels:
        safe_log(r)                                     # every one a log in LOGS
    return rels


def _label(rel):
    return tp.label_of(rel) or Path(rel).stem


# ============================================================================ compare: the log viewer's numbers
def viewer_compare_page(rels):
    rels = _names(rels)
    series, rows, logs = [], [], []
    for i, rel in enumerate(rels):
        d = lv.build(safe_log(rel), tire=False)
        col = COLORS[i]
        logs.append(dict(rel=rel, name=_label(rel), date=d["date"], col=col, n=len(d["units"])))
        for k, u in enumerate(d["units"]):
            name = _label(rel) + (f" · {u['id']}" if len(d["units"]) > 1 else "")
            dash = DASHES[k % len(DASHES)]
            series.append(dict(name=name, col=col, dash=dash,
                               P=[[_r(t / 60, 3), _r(p, 2)] for t, p in _thin(u["P"])],
                               T=[[_r(t / 60, 3), _r(v, 1)] for t, v in _thin(u["T"])]))
            sm = u["sum"]
            rows.append(dict(log=i, name=name, unit=u["id"], dur=u["dur"], n_inf=sm["n_inf"], n_def=sm["n_def"],
                             inf_dur=sm["inf_dur_med"], inf_rate=sm["inf_rate"], def_dur=sm["def_dur_med"], def_rate=sm["def_rate"],
                             p=[sm["p_first"], sm["p_last"], sm["p_min"], sm["p_max"]],
                             T=[sm["T_min"], sm["T_max"]], headline=u["headline"]))
    data = dict(logs=logs, series=series, rows=rows, made=dt.date.today().isoformat())
    return _page(VIEWCMP_HTML, data, f"Compare {len(rels)} logs")


# ============================================================================ compare: the rates against the map
def rates_compare_page(rels):
    rels = _names(rels)
    cache = pt._load(pt.RUNS, {}).get("logs", {})
    by_rel = {}
    for e in cache.values():
        if not e.get("error"):
            by_rel[e["rel"]] = e                       # the newest key of a log wins (keys are rel|size|mtime)
    systems = pt._load(pt.RATES, {}).get("systems") or {}
    names = pt.unit_names()
    groups, rows, logs = {}, [], []
    for i, rel in enumerate(rels):
        e = by_rel.get(rel)
        logs.append(dict(rel=rel, name=_label(rel), col=COLORS[i], shape=POINTS[i], read=e is not None))
        if e is None:
            continue
        for u in e.get("units") or []:
            sys_, why = pt.system_of(rel, u["id"], names, u)
            L = float(u.get("tire_l") or 1.0)          # the maps are PSI*L/min: the points too, by their tire
            for d in ("inflate", "deflate"):
                pts = [[p[0], p[1], p[2] * L] for r in u.get("runs") or [] if pt.KIND.get(r.get("kind")) == d
                       for p in (r.get("pts") or []) if p[0] is not None and p[2] is not None]
                n_runs = sum(1 for r in u.get("runs") or [] if pt.KIND.get(r.get("kind")) == d)
                if not n_runs:
                    continue
                m = (systems.get(sys_) or {}).get(d) if sys_ else None
                vs = []
                if m and pts:
                    lo, hi = m["kp"][0], m["kp"][-1]
                    for p, _t, rate in pts:
                        if lo <= p <= hi:
                            base = pt.rate_at(m, p)
                            if base > 0:
                                vs.append((rate - base) / base * 100.0)
                gk = f"{sys_ or 'none'}|{d}"
                g = groups.setdefault(gk, dict(system=sys_, dir=d, why=why if not sys_ else None, map=None, sets=[]))
                if m and g["map"] is None:
                    g["map"] = dict(kp=m["kp"], kr=[_r(v, 3) for v in m["kr"]], b_out=m["b_out"])
                g["sets"].append(dict(log=i, unit=u["id"], pts=[[_r(p, 2), _r(rate, 2)] for p, _t, rate in _thin(pts, 400)]))
                rates = [p[2] for p in pts]
                rows.append(dict(log=i, name=_label(rel), unit=u["id"], system=sys_, why=why, dir=d, runs=n_runs, n=len(pts),
                                 med=_r(statistics.median(rates) / L, 2) if rates else None,
                                 vs=_r(statistics.median(vs), 1) if vs else None, n_vs=len(vs),
                                 psi=[_r(min(p[0] for p in pts), 1), _r(max(p[0] for p in pts), 1)] if pts else None))
    data = dict(logs=logs, groups=sorted(groups.values(), key=lambda g: (g["system"] is None, g["system"] or "", g["dir"])), rows=rows,
                made=dt.date.today().isoformat())
    return _page(RATES_HTML, data, f"Rates of {len(rels)} log" + ("s" if len(rels) > 1 else ""))


def _page(template, data, title):
    chart_js = lv.CHART_JS.read_text(encoding="utf-8").replace("</script", "<\\/script")
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return (template.replace("__CSS__", PAGE_CSS).replace("__CHARTJS__", chart_js)
            .replace("__TITLE__", html.escape(title)).replace("__DATA__", blob))


PAGE_CSS = r"""
:root{
  color-scheme:light;
  --bg:#f5f5f7; --surface:#ffffff; --fill:#f0f0f3; --grid:#e8e8ed; --line:#d2d2d7;
  --ink:#1d1d1f; --ink2:#6e6e73; --ink3:#a1a1a6;
  --viewer:#6250d6; --viewer-ink:#4433a8; --viewer-tint:#eceafa;
  --rates:#eda100; --rates-ink:#855800; --rates-tint:#fdf4e0;
  --radius:20px; --shadow:0 1px 2px rgba(0,0,0,.04),0 8px 28px rgba(0,0,0,.06);
  --font:-apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI",system-ui,sans-serif;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font-family:var(--font);line-height:1.5;-webkit-font-smoothing:antialiased}
.wrap{max-width:1180px;margin:0 auto;padding:0 16px}
nav{position:sticky;top:0;z-index:10;background:rgba(245,245,247,.82);-webkit-backdrop-filter:saturate(180%) blur(20px);backdrop-filter:saturate(180%) blur(20px);border-bottom:1px solid rgba(0,0,0,.07)}
nav .wrap{display:flex;align-items:center;gap:16px;height:52px}
nav b{font-weight:600}
nav .tag{font-size:.78rem;font-weight:600;padding:3px 10px;border-radius:999px}
header{padding:40px 0 4px}
.eyebrow{font-size:.85rem;font-weight:600;margin:0}
h1{font-size:clamp(1.9rem,5vw,2.8rem);letter-spacing:-.025em;line-height:1.08;margin:.15em 0 .3em}
.lead{color:var(--ink2);font-size:1.05rem;max-width:62ch;margin:0}
section{padding-top:32px}
h2{font-size:1.35rem;letter-spacing:-.015em;margin:0 0 4px}
.sub{color:var(--ink2);margin:0 0 14px;max-width:70ch;font-size:.95rem}
.card{background:var(--surface);border-radius:var(--radius);box-shadow:var(--shadow);padding:18px 20px}
.card + .card{margin-top:14px}
.chart{position:relative;height:clamp(240px,34vw,360px)}
.legend{display:flex;flex-wrap:wrap;gap:6px 18px;font-size:.85rem;margin:0 0 12px}
.legend span{display:inline-flex;align-items:center;gap:7px;min-width:0}
.legend i{flex:none;width:20px;height:0;border-top:2.5px solid var(--c)}
.legend i.dot{width:10px;height:10px;border:0;border-radius:50%;background:var(--c)}
.legend i.map{border-top:2.5px solid var(--ink)}
.legend i.ext{border-top:2px dashed var(--ink)}
.tw{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:.88rem;font-variant-numeric:tabular-nums}
th,td{padding:8px 10px;border-bottom:1px solid var(--grid);text-align:right;vertical-align:top;white-space:nowrap}
th{font-size:.74rem;color:var(--ink2);font-weight:600;vertical-align:bottom}
th:first-child,td:first-child{text-align:left;white-space:normal}
td small{display:block;color:var(--ink2);font-size:.76rem;white-space:normal}
.sw{display:inline-block;width:10px;height:10px;border-radius:50%;background:var(--c);margin-right:8px;vertical-align:-1px}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,520px),1fr));gap:14px}
.note{color:var(--ink2);font-size:.85rem;margin:10px 0 0}
a{color:inherit}
footer{color:var(--ink3);font-size:.8rem;padding:36px 0 44px}
"""

VIEWCMP_HTML = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__ · Log viewer</title><script>__CHARTJS__</script><style>__CSS__
nav .tag{background:var(--viewer-tint);color:var(--viewer-ink)}
.eyebrow{color:var(--viewer-ink)}
</style></head>
<body>
<nav><div class="wrap"><span class="tag">Log viewer</span><b>__TITLE__</b></div></nav>
<main class="wrap">
<header><p class="eyebrow">Log viewer · compare</p><h1 id="h1"></h1><p class="lead">Each log on its own clock, from its start. Each
  log has one colour; the units of one log share it, drawn solid, dashed and dotted.</p></header>
<section><h2>Pressure</h2><div class="card"><div class="legend" id="lg1"></div><div class="chart"><canvas id="cP"></canvas></div></div></section>
<section><h2>Unit temperature</h2><div class="card"><div class="legend" id="lg2"></div><div class="chart"><canvas id="cT"></canvas></div></div></section>
<section><h2>The numbers</h2><div class="card"><div class="tw"><table id="tb"></table></div>
  <p class="note">Inflate and deflate times are medians; rates are the means of the runs, as each log's own view shows them.</p></div></section>
</main>
<footer><div class="wrap" id="foot"></div></footer>
<script id="data" type="application/json">__DATA__</script>
<script>
const D = JSON.parse(document.getElementById('data').textContent);
const $ = id => document.getElementById(id);
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fx = (v, n = 1) => v == null ? '—' : (+v).toFixed(n);
const mss = s => { if (s == null) return '—'; s = Math.round(s); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };
$('h1').textContent = `${D.logs.length} logs side by side.`;
$('foot').textContent = `Whilx Inc. · Whilx Software · ${D.made}`;
const leg = D.series.map(s => `<span><i style="--c:${s.col};${s.dash.length ? `border-top-style:${s.dash[0] > 4 ? 'dashed' : 'dotted'}` : ''}"></i>${esc(s.name)}</span>`).join('');
$('lg1').innerHTML = leg; $('lg2').innerHTML = leg;
Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
Chart.defaults.color = '#6e6e73';
function chart(id, key, unit, n){
  new Chart($(id), {type:'line',
    data:{datasets:D.series.filter(s => s[key].length).map(s => ({label:s.name, data:s[key].map(([x, y]) => ({x, y})), borderColor:s.col,
      backgroundColor:s.col, borderWidth:2, borderDash:s.dash, pointRadius:0, pointHitRadius:6, tension:0}))},
    options:{animation:false, maintainAspectRatio:false, parsing:false, normalized:true,
      interaction:{mode:'nearest', axis:'x', intersect:false},
      plugins:{legend:{display:false}, tooltip:{callbacks:{title:it => it.length ? `${mss(it[0].parsed.x * 60)} from the start` : '',
        label:c => `${c.dataset.label}: ${c.parsed.y.toFixed(n)} ${unit}`}}},
      scales:{x:{type:'linear', title:{display:true, text:'minutes from the log start'}, grid:{color:'#e8e8ed'}, border:{display:false}},
              y:{title:{display:true, text:unit}, grid:{color:'#e8e8ed'}, border:{display:false}}}}});
}
chart('cP', 'P', 'PSI', 2); chart('cT', 'T', '°C', 1);
$('tb').innerHTML = '<tr><th>Log</th><th>Length</th><th>Inflates</th><th>Inflate time</th><th>Inflate rate<br>PSI/min</th><th>Deflates</th><th>Deflate time</th><th>Deflate rate<br>PSI/min</th><th>Pressure, PSI<br>start → end</th><th>Low – high</th><th>Unit °C</th></tr>'
  + D.rows.map(r => `<tr><td><i class="sw" style="--c:${D.logs[r.log].col}"></i><b>${esc(r.name)}</b><small>${esc(r.headline)}</small>
    <small><a href="/view?rel=${encodeURIComponent(D.logs[r.log].rel)}" target="_blank" rel="noopener">Its own view →</a></small></td>
    <td>${mss(r.dur)}</td><td>${r.n_inf}</td><td>${mss(r.inf_dur)}</td><td>${r.inf_rate == null ? '—' : (r.inf_rate > 0 ? '+' : '') + fx(r.inf_rate)}</td>
    <td>${r.n_def}</td><td>${mss(r.def_dur)}</td><td>${r.def_rate == null ? '—' : fx(r.def_rate)}</td>
    <td>${fx(r.p[0])} → ${fx(r.p[1])}</td><td>${fx(r.p[2])} – ${fx(r.p[3])}</td><td>${r.T[0] == null ? '—' : fx(r.T[0]) + ' – ' + fx(r.T[1])}</td></tr>`).join('');
</script>
</body></html>
"""

RATES_HTML = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__ · Rates</title><script>__CHARTJS__</script><style>__CSS__
nav .tag{background:var(--rates-tint);color:var(--rates-ink)}
.eyebrow{color:var(--rates-ink)}
.vs{font-weight:650}
</style></head>
<body>
<nav><div class="wrap"><span class="tag">Rates</span><b>__TITLE__</b></div></nav>
<main class="wrap">
<header><p class="eyebrow">Inflate and deflate rates · compare</p><h1 id="h1"></h1><p class="lead">The rate at each pressure inside
  every inflate and deflate of these logs (a straight line fitted over 6 s for an inflate, 1 s for a deflate), on the
  system's rate map from every log: the black line, dashed where the map is extended past the pressures it saw.</p></header>
<section><div class="legend" id="lg"></div><div class="grid2" id="charts"></div></section>
<section><h2>Faster or slower than the map</h2><p class="sub">The median of each point's rate against the map at the same pressure,
  inside the pressures the map saw. A log in no system (left out of the maps) has no map to compare with.</p>
  <div class="card"><div class="tw"><table id="tb"></table></div></div></section>
</main>
<footer><div class="wrap" id="foot"></div></footer>
<script id="data" type="application/json">__DATA__</script>
<script>
const D = JSON.parse(document.getElementById('data').textContent);
const $ = id => document.getElementById(id);
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fx = (v, n = 1) => v == null ? '—' : (+v).toFixed(n);
const cap = s => s ? s[0].toUpperCase() + s.slice(1) : s;
$('h1').textContent = D.logs.length === 1 ? `${D.logs[0].name}: its rates.` : `${D.logs.length} logs on the rate maps.`;
$('foot').textContent = `Whilx Inc. · Whilx Software · ${D.made}`;
$('lg').innerHTML = D.logs.map(l => `<span><i class="dot" style="--c:${l.col}"></i>${esc(l.name)}${l.read ? '' : ' (not read yet)'}</span>`).join('')
  + '<span><i class="map"></i>the map</span><span><i class="ext"></i>the map extended</span>';
Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
Chart.defaults.color = '#6e6e73';
const rateAt = (m, p) => p < m.kp[0] ? m.kr[0] + m.b_out * (p - m.kp[0]) : p > m.kp[m.kp.length - 1]
  ? m.kr[m.kr.length - 1] + m.b_out * (p - m.kp[m.kp.length - 1])
  : (() => { for (let i = 1; i < m.kp.length; i++) if (p <= m.kp[i]) { const a = m.kp[i - 1], b = m.kp[i]; return m.kr[i - 1] + (m.kr[i] - m.kr[i - 1]) * (b > a ? (p - a) / (b - a) : 0); } return m.kr[m.kr.length - 1]; })();
$('charts').innerHTML = D.groups.length ? D.groups.map((g, i) => `<div class="card"><h2>${g.system ? cap(g.system) : 'In no system'} · ${g.dir}</h2>
  <p class="sub">${g.system ? 'PSI·L/min (PSI/min × the tire volume) against PSI.' : esc(g.why || 'left out of the maps')}</p><div class="chart"><canvas id="c${i}"></canvas></div></div>`).join('')
  : '<div class="card"><p class="sub">No inflate or deflate in these logs.</p></div>';
D.groups.forEach((g, i) => {
  const xs = g.sets.flatMap(s => s.pts.map(p => p[0]));
  let lo = Math.min(...xs), hi = Math.max(...xs);
  const sets = g.sets.map(s => { const l = D.logs[s.log];
    return {type:'scatter', label:`${l.name} · ${s.unit}`, data:s.pts.map(([x, y]) => ({x, y})), backgroundColor:l.col, borderColor:'#fff',
      borderWidth:1, pointStyle:l.shape, pointRadius:4, pointHoverRadius:6}; });
  if (g.map) {
    const k0 = g.map.kp[0], k1 = g.map.kp[g.map.kp.length - 1];
    lo = Math.min(lo, k0); hi = Math.max(hi, k1);
    const line = (a, b) => { const out = []; for (let j = 0; j <= 40; j++) { const p = a + (b - a) * j / 40; out.push({x:p, y:rateAt(g.map, p)}); } return out; };
    sets.push({type:'line', label:'the map', data:g.map.kp.map((p, j) => ({x:p, y:g.map.kr[j]})), borderColor:'#1d1d1f', borderWidth:2, pointRadius:0, order:-1});
    if (lo < k0) sets.push({type:'line', label:'the map, extended', data:line(lo, k0), borderColor:'#1d1d1f', borderWidth:1.5, borderDash:[5, 4], pointRadius:0});
    if (hi > k1) sets.push({type:'line', label:'the map, extended', data:line(k1, hi), borderColor:'#1d1d1f', borderWidth:1.5, borderDash:[5, 4], pointRadius:0});
  }
  new Chart($('c' + i), {data:{datasets:sets}, options:{animation:false, maintainAspectRatio:false, parsing:false,
    plugins:{legend:{display:false}, tooltip:{callbacks:{label:c => `${c.dataset.label}: ${c.parsed.y.toFixed(1)} PSI·L/min at ${c.parsed.x.toFixed(1)} PSI`}}},
    scales:{x:{type:'linear', title:{display:true, text:'PSI'}, grid:{color:'#e8e8ed'}, border:{display:false}},
            y:{beginAtZero:true, title:{display:true, text:'PSI·L/min'}, grid:{color:'#e8e8ed'}, border:{display:false}}}}});
});
const vs = r => r.vs == null ? '—' : `<span class="vs">${r.vs > 0 ? '+' : ''}${fx(r.vs, 0)} %</span><small>${r.vs > 0 ? 'faster' : r.vs < 0 ? 'slower' : 'as the map'}, ${r.n_vs} points</small>`;
$('tb').innerHTML = '<tr><th>Log · unit</th><th>System</th><th>Direction</th><th>Runs</th><th>Points</th><th>Pressures, PSI</th><th>Median rate<br>PSI/min</th><th>Against the map</th></tr>'
  + (D.rows.length ? D.rows.map(r => `<tr><td><i class="sw" style="--c:${D.logs[r.log].col}"></i><b>${esc(r.name)}</b> · ${esc(r.unit)}</td>
    <td>${r.system ? cap(r.system) : '—'}${r.system ? '' : `<small>${esc(r.why || '')}</small>`}</td><td>${cap(r.dir)}</td><td>${r.runs}</td><td>${r.n}</td>
    <td>${r.psi ? fx(r.psi[0]) + ' – ' + fx(r.psi[1]) : '—'}</td><td>${fx(r.med, 2)}</td><td>${vs(r)}</td></tr>`).join('')
    : '<tr><td colspan="8">No inflate or deflate in these logs.</td></tr>');
</script>
</body></html>
"""
