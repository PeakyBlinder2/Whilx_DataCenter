"""tire_profiles.py - the tire shape profiles: every log in Software/LOGS whose distance shows the wheel turning,
by campaign and kind of test, and the shapes marked in them.

    py tire_profiles.py               the picker, a local page (http://127.0.0.1:5077, never the dashboard's 5000):
    py tire_shape.py                  pick a log by campaign / kind, mark its shapes and save them, compare
                                      saved shapes from any logs and days
    py tire_profiles.py --scan        scan Software/LOGS and print the profiles (no page)
        --rescan                      read every log again (else only new or changed logs are read)

Files (generated, nothing in Software/LOGS is written):
    tools/TireShape/catalog.json      one card per log and unit: its campaign, kinds, conditions from the name,
                                      what it holds (turns, rpm, pressure, dip depth); logs without a tire
                                      shape are kept as "left out" cards with the reason, so they are not reread
    tools/TireShape/shapes/<id>.json  the ranges marked in one log and the shapes they give (median, noise band,
                                      numbers), kept by the tool page a moment after every change (deleting
                                      every shape removes the file); the picker's log cards show them

Campaigns: the dummy simulator's (tools/Algo/build_profiles.py CAMPAIGNS: folder -> title), plus EXTRA below for
the days it does not have. A log in no campaign takes its folder's name. Conditions and kinds come from the
folder and file names (kN, PSI, km/h, kg, "TIRE SHAPE", "OFFROAD" ...): only what the names say.
"""
import argparse
import datetime as dt
import fnmatch
import html
import json
import math
import os
import re
import socket
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import tire_shape as ts  # noqa: E402  (imports log_viewer, which puts dash/ and tools/Algo on the path)
import tire_predict as tpr  # noqa: E402  (the predicted dip of every shape)
import log_viewer as lv  # noqa: E402
import log_loader  # noqa: E402
import build_profiles as bp  # noqa: E402  (the dummy's campaigns: read only)

LOGS = Path(log_loader.LOGS_ROOT)
BASE = lv.wp.data_dir("TireShape")   # the Data Center's shapes library (or the pulled copy)
CATALOG = BASE / "catalog.json"
SHAPES = BASE / "shapes"
PORT = 5077
MIN_HZ = 50.0          # a tire shape needs this many distance samples a second ...
MIN_TURNS = 5          # ... and this many turns with a dip (the 16.09 bench ran 6 rounds) ...
MIN_DEPTH_MM = 2.0     # ... at least this deep

_MW = dict(vehicle="dyno, MW TechLab", sensor="ultrasonic")
EXTRA = [               # (sources below LOGS: folders, files or patterns; title; fixed conditions)
    (("29.10 Dyno",), "29.10 Dyno", dict(vehicle="dyno")),
    (("3.11.26 MW", "03_11_2026_*"), "03.11 MW dyno", _MW),
    (("4.11.26 MW", "04_11_2026_*"), "04.11 MW dyno", _MW),
    (("05_11_2026_*",), "05.11 MW dyno", _MW),
    (("06_11_2026_*",), "06.11 MW dyno", _MW),
]
KINDS = [("Tire shape", r"TIRE SHAPE"), ("Dynamic", r"DYNAMIC"), ("Off-road", r"OFF\s*-?\s*ROAD"),
         ("Inflate", r"\bINF\b"), ("Deflate", r"\bDEF\b"), ("Leakage", r"LEAK"), ("Endurance", r"ENDURANCE"),
         ("Squish", r"SQUISH"), ("Temperature", r"TEMP"), ("Calibration", r"CALIBRATION"), ("Test case", r"\bTC\d+")]
PALETTE = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]  # validated, fixed order


# ============================================================================ campaigns, names
def _sources():
    out = [(tuple(s), title, base) for s, title, base in EXTRA]
    for src, _key, title, base, _rule in bp.CAMPAIGNS:
        out.append((tuple(src) if isinstance(src, (list, tuple)) else (src,), title, base))
    return out


def campaign_of(rel):
    """(campaign, its base conditions): the one the log was assigned to (campaigns.py), else its folder's."""
    title, base = folder_campaign(rel)
    try:
        import campaigns
        a = campaigns.assigned(rel)
    except Exception:  # noqa: BLE001  (no cache: the folder's)
        a = None
    return (a[0], base) if a else (title, base)


def folder_campaign(rel):
    """The campaign the log's folder says (and the vehicle and conditions it brings)."""
    for srcs, title, base in _sources():
        for src in srcs:
            if any(c in src for c in "*?["):
                if "/" not in rel and fnmatch.fnmatch(rel, src):
                    return title, base
            elif rel == src or rel.startswith(src + "/"):
                return title, base
    return (rel.split("/")[0] if "/" in rel else "Top of LOGS"), {}


def label_of(rel):
    base = os.path.splitext(os.path.basename(rel))[0]
    return re.sub(r"^\d{2}_\d{2}_\d{4}_\d{2}_\d{2}(?:_\d{2})?\s*-?\s*", "", base).strip()


def describe(rel, base):
    """Conditions and kinds of test, from the folder and file names (only what they say)."""
    label = label_of(rel)
    parts = rel.split("/")
    nums = " " + " ".join(parts[1:-1] + [label]).upper().replace(",", " ").replace("_", " ") + " "
    words = " " + " ".join(parts[:-1] + [label]).upper().replace("_", " ") + " "
    rest = nums

    def take(rx):
        nonlocal rest
        found = [m.group(1) for m in re.finditer(rx, rest)]
        rest = re.sub(rx, " ", rest)
        return list(dict.fromkeys(float(x) for f in found for x in f.split()))
    cond = {}
    for key, rx in (("kN", r"(\d+(?:\.\d+)?)\s*KN\b"), ("PSI", r"((?:\d+(?:\.\d+)?\s+)*\d+(?:\.\d+)?)\s*PSI\b"),
                    ("km/h", r"((?:\d+\s+)*\d+)\s*KMH\b"), ("kg", r"(\d+(?:\.\d+)?)\s*KG\b"),
                    ("people", r"(\d+)\s*(?:PEOPLE|PAX)\b")):
        v = take(rx)
        if v:
            cond[key] = v
    rest = re.sub(r"\bTC\d+\b", " ", rest)
    if "km/h" not in cond and "DYNAMIC" in words:           # "DYNAMIC 5KN 30 60 90": the bare numbers are speeds
        v = [float(x) for x in re.findall(r"\b(\d+)\b", rest) if float(x) >= 5]
        if v:
            cond["km/h"] = v
    kinds = [k for k, rx in KINDS if re.search(rx, words)]
    if "kN" in cond or "kg" in cond or "people" in cond or re.search(r"\bLOAD\b|DRIVER", words):
        kinds.append("Load")
    if "PSI" in cond:
        kinds.append("Pressure")
    if "km/h" in cond or "SPEED" in words:
        kinds.append("Speed")
    veh = (base.get("vehicle") or "").lower()
    for key, name in (("dyno", "Dyno"), ("bench", "Bench"), ("bus", "Bus"), ("car", "Car")):
        if key in veh:
            kinds.append(name)
    return label, cond, list(dict.fromkeys(kinds))


def _stamp(rel, f):
    try:
        d, t = bp._stamp(os.path.basename(rel))
        return d, f"{t[:2]}:{t[2:4]}:{t[4:6] or '00'}"
    except AttributeError:                                # no time stamp in the name: the file's own time
        m = dt.datetime.fromtimestamp(f.stat().st_mtime)
        return m.strftime("%Y-%m-%d"), m.strftime("%H:%M:%S")


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


# ============================================================================ the scan
def log_files():
    return sorted(f for f in LOGS.rglob("*") if f.is_file() and f.suffix.lower() in (".xlsx", ".csv")
                  and not f.name.startswith("~$"))


def _units(f):
    """(unit key the tool reads with, log_loader arguments) for every unit of a log."""
    if f.suffix.lower() == ".xlsx":
        return [(s, dict(sheet=s)) for s in log_loader.sheet_names(str(f))]
    try:
        devs = log_loader.device_ids(str(f))
    except Exception:  # noqa: BLE001
        devs = []
    return [(d, dict(device_id=d)) for d in devs] or [(None, {})]


def analyse(f, rel, unit, kw):
    """One card: what one unit of one log holds, and whether it gives a tire shape (ok) or why not."""
    date, clock = _stamp(rel, f)
    camp, base = campaign_of(rel)
    label, cond, kinds = describe(rel, base)
    card = dict(rel=rel, unit=unit, campaign=camp, date=date, time=clock, label=label, cond=cond, kinds=kinds,
                vehicle=base.get("vehicle"), ok=False)
    stem = re.sub(r"[^0-9]", "", date)[2:] + "_" + clock.replace(":", "")
    card["id"] = _slug(f"{stem}_{unit or ''}") if unit else _slug(f"{stem}_{label}") or _slug(rel)
    try:
        s = log_loader.load(str(f), **kw)
    except Exception as e:  # noqa: BLE001
        card["why"] = f"not read as a dashboard log ({type(e).__name__})"
        return card
    dist, status = s["dist"], s["status"]
    card["device"] = s["meta"].get("device_id")
    spans = [a[-1, 0] for a in (s["imu"], dist, status) if len(a)]
    card["dur"] = round(float(max(spans)), 1) if spans else 0.0
    if len(status):
        card["psi"] = [round(float(np.min(status[:, 1])), 2), round(float(np.max(status[:, 1])), 2)]
    if len(dist) < 1000:
        card["why"] = "no Load-Sense distance" if not len(dist) else f"only {len(dist)} distance samples"
        return card
    span = float(dist[-1, 0] - dist[0, 0]) or 1.0
    hz = len(dist) / span
    card["hz"] = round(hz)
    if hz < MIN_HZ:
        card["why"] = f"distance only {hz:.0f} times a second: too few for a tire shape"
        return card
    t, d = dist[:, 0], dist[:, 1]
    try:
        R = ts.turns(t, d, lv.dips_from_distance(t, d))
    except Exception as e:  # noqa: BLE001
        card["why"] = f"no dips found ({type(e).__name__})"
        return card
    good = [r for r in R if r["prof"] is not None and r["depth"] >= MIN_DEPTH_MM]
    card["turns"] = len(good)
    if len(good) < MIN_TURNS:
        card["why"] = "the wheel did not turn under the sensor (no dips)"
        return card
    rpm = [60.0 / r["P"] for r in good]
    whole = [r["depth"] for r in good if r["whole"]]
    card.update(ok=True, rpm=round(float(np.median(rpm)), 1),
                rpm_range=[round(float(np.percentile(rpm, 10)), 1), round(float(np.percentile(rpm, 90)), 1)],
                depth=round(float(np.median(whole)), 1) if whole else None,
                depth_range=[round(float(np.percentile(whole, 10)), 1), round(float(np.percentile(whole, 90)), 1)] if whole else None,
                free=round(float(np.median([r["F"] for r in good])), 1))
    return card


def load_catalog():
    try:
        return json.loads(CATALOG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(cards=[])


def scan(rescan=False, quiet=False):
    """Every log and unit in LOGS -> its card. Only new or changed logs are read (keyed by size and time)."""
    old = {c["key"]: c for c in load_catalog().get("cards", [])}
    cards, n_read = [], 0
    for f in log_files():
        rel = f.relative_to(LOGS).as_posix()
        st_ = f.stat()
        fkey = f"{rel}|{st_.st_size}|{int(st_.st_mtime)}"
        mine = [c for k, c in old.items() if k.startswith(fkey + "|")]
        if mine and not rescan:
            cards += mine
            continue
        try:
            units = _units(f)
        except Exception as e:  # noqa: BLE001
            units = [(None, {})]
            if not quiet:
                print(f"  {rel}: units not listed ({e})")
        for unit, kw in units:
            if not quiet:
                print(f"  reading {rel}" + (f" [{unit}]" if unit else ""), flush=True)
            c = analyse(f, rel, unit, kw)
            c["key"] = f"{fkey}|{unit}"
            cards.append(c)
            n_read += 1
    seen = {}
    for c in cards:                                     # ids unique across the catalog
        n = seen.get(c["id"], 0)
        seen[c["id"]] = n + 1
        if n:
            c["id"] = f"{c['id']}_{n + 1}"
    BASE.mkdir(parents=True, exist_ok=True)
    CATALOG.write_text(json.dumps(dict(made=dt.datetime.now().isoformat(timespec="seconds"), logs=str(LOGS), cards=cards),
                                  ensure_ascii=False, indent=1), encoding="utf-8")
    if not quiet:
        ok = [c for c in cards if c["ok"]]
        print(f"{len(cards)} units in {len(log_files())} logs ({n_read} read now): {len(ok)} tire shape profiles,"
              f" {len(cards) - len(ok)} left out -> {CATALOG}")
    return cards


# ============================================================================ the shape library
def libraries():
    """Every saved library file, by card id (the standalone adds its built-in ones here)."""
    out = {}
    for p in sorted(SHAPES.glob("*.json")) if SHAPES.is_dir() else []:
        try:
            lib = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out[lib.get("card") or p.stem] = lib
    return out


def library(card_id):
    try:
        return json.loads((SHAPES / f"{card_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def all_shapes(cards):
    by_id = {c["id"]: c for c in cards}
    out = []
    for _cid, lib in sorted(libraries().items()):
        c = by_id.get(lib.get("card"))
        for k, s in enumerate(lib.get("shapes", [])):
            out.append(dict(id=f"{lib['card']}:{k}", card=lib["card"], campaign=(c or {}).get("campaign", lib.get("campaign")),
                            date=(c or {}).get("date", lib.get("date")), log=(c or {}).get("label", lib.get("log")),
                            label=s["label"], group=s.get("group"), rpm=s.get("rpm"), psi=s.get("psi"),
                            depth=s.get("depth"), w10=s.get("w10"), kept=s.get("kept"), n_in=s.get("n_in")))
    return out


def _to_cloud():
    """The shapes library is the Data Center's: a change goes to the online Data Center (cloud_push, in the
    background), from which every dashboard pulls it. Only where the Data Center repo is (not the software's copy
    working on its pulled shapes)."""
    if not lv.wp.have_dc():
        return
    try:
        d = str(lv.wp.DC / "tools" / "DataCenter")
        if d not in sys.path:
            sys.path.insert(0, d)
        import cloud_push
        cloud_push.push_blobs_later()
    except Exception:  # noqa: BLE001  (the shape is saved here; the cloud copy catches up on the next push)
        pass


def save_library(card, data, state):
    """The marked ranges of one log and the shapes they give -> tools/TireShape/shapes/<id>.json."""
    shapes = [dict(a=float(s["a"]), b=float(s["b"]), label=str(s.get("label", ""))[:80], g=int(s.get("g") or 0))
              for s in state.get("shapes", []) if float(s["b"]) > float(s["a"])]
    groups = [str(g)[:80] for g in (state.get("groups") or ["", ""])][:2] + [""] * 2
    ranges = dict(project=str(state.get("project") or ""), tire=str(state.get("tire") or ""), groups=groups[:2], shapes=shapes)
    r2 = lambda v: None if v is None else round(float(v), 2)  # noqa: E731
    out = []
    for s in shapes:
        r = ts.range_result(data["T"], s["a"], s["b"])
        N = r["nums"]
        out.append(dict(label=s["label"], g=s["g"], group=ranges["groups"][s["g"] - 1] if s["g"] else "", a=s["a"], b=s["b"],
                        kept=len(r["kept"]), n_in=r["n_in"], rpm=r2(N["rpm"]["m"]), psi=r2(N["psi"]["m"]), F=r2(N["F"]["m"]),
                        depth=r2(N["depth"]["m"]), depth_n=N["depth"]["n"], w50=r2(N["r50"]["m"]), w5=r2(N["a5"]["m"]),
                        w10=r2(N["a10"]["m"]), w15=r2(N["a15"]["m"]),
                        spread={k: [r2(N[k]["lo"]), r2(N[k]["hi"])] for k in ("depth", "r50", "a10")},
                        med=[r2(v) for v in r["med"]], lo=[r2(v) for v in r["lo"]], hi=[r2(v) for v in r["hi"]]))
    if not shapes:                                      # every shape deleted: the log has none kept
        (SHAPES / f"{card['id']}.json").unlink(missing_ok=True)
        _to_cloud()
        return ranges, out
    SHAPES.mkdir(parents=True, exist_ok=True)
    (SHAPES / f"{card['id']}.json").write_text(json.dumps(
        dict(card=card["id"], rel=card["rel"], unit=card["unit"], campaign=card["campaign"], date=card["date"],
             log=card["label"], **({"path": card["path"]} if card.get("path") else {}),
             saved=dt.datetime.now().isoformat(timespec="seconds"), ranges=ranges, shapes=out),
        ensure_ascii=False), encoding="utf-8")
    _to_cloud()
    return ranges, out


SNAP_DEG = 60          # the picker's snapshot of a log's shapes: the dip this far either side of its centre, 1° steps


def snapshots(cards):
    """Per log with kept shapes, each shape as the picker's card shows it: load, pressure, dip, angle, its colour
    (the tool page's, light -> dark in its group) and its median dip."""
    by_id = {c["id"]: c for c in cards}
    cols_at = [j for j, g in enumerate(ts.GRID) if abs(g) <= SNAP_DEG and float(g).is_integer()]
    out = {}
    libs = libraries()
    preds = tpr.library_predictions(libs)
    for cid, lib in sorted(libs.items()):
        S = lib.get("shapes") or []
        if not S:
            continue
        card_kn = ((by_id.get(lib.get("card")) or {}).get("cond") or {}).get("kN") or []
        res = [dict(nums=dict(depth=dict(m=s.get("depth")), a10=dict(m=s.get("w10")), r50=dict(m=s.get("w50")))) for s in S]
        infos = [ts.group_info(S, res, g) for g in (1, 2) if any(s.get("g") == g for s in S)]
        rows = []
        for k, (s, col) in enumerate(zip(S, ts.colours(S, infos))):
            kn = ts.parse_label(s.get("label") or "")[0]
            if kn is None and len(card_kn) == 1:          # one load in the log's name: every shape has it
                kn = card_kn[0]
            med = s.get("med") or []
            med = [med[j] if j < len(med) else None for j in cols_at]
            low = min((v for v in med if v is not None), default=None)
            w10 = s.get("w10")
            pr = preds.get(f"{cid}:{k}")
            rows.append(dict(label=s.get("label") or "", col=col, kn=kn, psi=s.get("psi"), depth=s.get("depth"),
                             atleast=None if s.get("depth") is not None or low is None else round(-low, 1),
                             angle=w10 if w10 is not None else s.get("w5"), at=10 if w10 is not None else 5, med=med,
                             **(_pred_view(pr, cols_at) if pr else {})))
        out[lib["card"]] = rows
    return out


def _pred_note(p):
    d = p["donor"]
    rpm = f" It turned at {d['rpm']:.0f} rpm: a faster or slower wheel smears the dip differently." if p["far_rpm"] and d["rpm"] else ""
    if p.get("whole"):
        return (f"Predicted from the closest other complete shape, {d['label']} · {d['log'] or 'unnamed'} ({d['campaign']}):"
                f" {p['depth']:.1f} mm deep against the {p['seen']:.1f} mm measured, missing the measured dip by {p['miss']:.2f} mm;"
                f" the {p['top']} closest give {p['spread'][0]:.1f}–{p['spread'][1]:.1f} mm.{rpm}")
    return (f"Predicted: the log saw the dip to {p['seen']:.1f} mm. The closest complete shape, {d['label']} · {d['log'] or 'unnamed'}"
            f" ({d['campaign']}), misses what it saw by {p['miss']:.2f} mm; the {p['top']} closest give"
            f" {p['spread'][0]:.1f}–{p['spread'][1]:.1f} mm.{rpm}")


def _pred_view(p, cols_at=None):
    """A prediction as the pages show it (the snapshot takes its dip at the snapshot's angles)."""
    return dict(pred=p["curve"] if cols_at is None else [p["curve"][j] for j in cols_at], pdepth=p["depth"],
                pw10=p["w10"], pw5=p["w5"], pw50=p["w50"], pnote=_pred_note(p))


def page_preds(cid, data, shapes):
    """The predictions for a tool page's shapes (a complete one from the other complete shapes). A prediction never
    stops the page."""
    try:
        res = [ts.range_result(data["T"], s["a"], s["b"]) for s in shapes]
        libs = libraries()
        if cid is None:          # a page made from the command line: its log's card, so a shape is never its own donor
            cid = next((c for c, lib in libs.items() if Path(lib.get("rel") or "").name == data.get("log")
                        and (lib.get("unit") or "") == (data.get("unit") or "")), None)
        out = tpr.page_predictions(libs, cid, shapes, res)
        for p in out:
            if p:
                p["note"] = _pred_note(p)
        return out
    except Exception as e:  # noqa: BLE001
        print(f"  no prediction: {type(e).__name__}: {e}")
        return []


# ============================================================================ the local server
class App:
    def __init__(self):
        self.cards = scan(quiet=False)
        self.by_id = {c["id"]: c for c in self.cards}
        self.builds = {}
        self.lock = threading.Lock()
        self.save_lock = threading.Lock()               # one save at a time: the last one written is the last one sent

    def build(self, cid):
        """The tool page's data for one card, built once; the ranges are the saved ones."""
        with self.lock:
            got = self.builds.get(cid)
        if got is None:
            c = self.by_id[cid]
            lib = library(cid)
            ranges = lib["ranges"] if lib else dict(project="", tire="", groups=["", ""], shapes=[])
            data, L, R = ts.build(self.path_of(c), ranges, None, unit=c["unit"])
            data["serve"] = dict(id=cid)
            with self.lock:
                got = self.builds.setdefault(cid, (data, L, R))
        if "pred" not in got[0]:                        # made again when the prediction's settings change
            got[0]["pred"] = page_preds(cid, got[0], got[0]["preset"]["shapes"])
        return got

    def path_of(self, c):
        return LOGS / c["rel"]

    def set_ranges(self, cid, ranges):
        data, L, R = self.build(cid)
        import hashlib
        data["preset"] = dict(stamp=hashlib.sha1(json.dumps(ranges, sort_keys=True).encode()).hexdigest()[:10],
                              project=ranges["project"], tire=ranges["tire"], groups=ranges["groups"], shapes=ranges["shapes"])


def _free_port(start):
    for p in range(start, start + 20):
        if p == 5000:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    raise SystemExit("no free port for the picker")


def serve(port=PORT, open_browser=True, app=None, routes=None, start="/"):
    """The picker. app: what it serves (default: every log in Software/LOGS); routes: extra JSON routes,
    {"POST /api/x": fn(app, query, body) -> (code, reply)}; start: the page the browser opens on."""
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if app is None:
        print("tire shape profiles: scanning Software/LOGS ...")
        app = App()
    routes = routes or {}
    port = _free_port(port)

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

        def _fail(self, e, code=500):
            self._send(f"<!DOCTYPE html><meta charset=utf-8><body style='font:16px system-ui;padding:40px'>"
                       f"<h2>That did not work</h2><p>{html.escape(str(e))}</p><p><a href='/'>← All logs</a></p>", code=code)

        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path == "/api/hello":                      # the tool page (TOOLS.bat) asks before starting a second one
                    return self._send(json.dumps(dict(app="tire-profiles")), "application/json")
                if u.path == "/":
                    return self._send(picker_page(app.cards, can_open="POST /api/open" in routes))
                if u.path in ("/shape", "/brief", "/note"):
                    cid = q.get("id")
                    if cid not in app.by_id or not app.by_id[cid]["ok"]:
                        return self._fail("No tire shape profile with that id.", 404)
                    if app.by_id[cid].get("nolog"):
                        return self._fail("The log of these shapes is not on this laptop. Open it with Open a log…,"
                                          " or start with --logs and the folder that holds it.", 404)
                    data, L, R = app.build(cid)
                    if u.path == "/shape":
                        return self._send(ts.tool_page(data))
                    res, infos, cols = ts.results(data)
                    if not res:
                        return self._fail("No shapes saved for this log yet: mark them and press Save the shapes.", 404)
                    return self._send(ts.brief_page(data, res, infos, cols) if u.path == "/brief"
                                      else ts.note_page(data, L, R, res, cols))
                if u.path == "/compare":
                    return self._send(compare_page(app.cards, [x for x in q.get("ids", "").split(",") if x]))
                if u.path == "/predict":
                    return self._send(predict_page())
                return self._fail("Not found.", 404)
            except SystemExit as e:
                return self._fail(e)
            except Exception as e:  # noqa: BLE001
                return self._fail(f"{type(e).__name__}: {e}")

        def do_POST(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path == "/api/quit":
                    self._send(json.dumps(dict(ok=True)), "application/json")
                    threading.Thread(target=httpd.shutdown, daemon=True).start()
                    return
                if u.path in ("/api/predict", "/api/predict_check", "/api/predict_save", "/api/predict_report"):
                    n = int(self.headers.get("Content-Length") or 0)
                    body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
                    prm = tpr.params(body.get("params"))
                    if u.path == "/api/predict_check":
                        return self._send(json.dumps(check_view(prm)), "application/json")
                    if u.path == "/api/predict_report":      # the internal report, with these settings, opened when written
                        out = tpr.report(libraries(), prm)
                        webbrowser.open(out.resolve().as_uri())
                        return self._send(json.dumps(dict(ok=True, path=str(out))), "application/json")
                    if u.path == "/api/predict_save":
                        prm = tpr.save_params(prm)
                        with app.lock:
                            for got in app.builds.values():
                                got[0].pop("pred", None)
                    return self._send(json.dumps(predict_view(prm)), "application/json")
                if "POST " + u.path in routes:
                    n = int(self.headers.get("Content-Length") or 0)
                    body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
                    code, reply = routes["POST " + u.path](app, q, body)
                    return self._send(json.dumps(reply), "application/json", code)
                if u.path == "/api/save":
                    cid = q.get("id")
                    if cid not in app.by_id:
                        return self._send(json.dumps(dict(ok=False, error="unknown log")), "application/json", 404)
                    n = int(self.headers.get("Content-Length") or 0)
                    state = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
                    data, _L, _R = app.build(cid)
                    with app.save_lock:
                        ranges, shapes = save_library(app.by_id[cid], data, state)
                        app.set_ranges(cid, ranges)
                        data["pred"] = pred = page_preds(cid, data, ranges["shapes"])
                    return self._send(json.dumps(dict(ok=True, n=len(shapes), pred=pred, brief=f"/brief?id={cid}",
                                                      note=f"/note?id={cid}")), "application/json")
                return self._send(json.dumps(dict(ok=False, error="not found")), "application/json", 404)
            except Exception as e:  # noqa: BLE001
                return self._send(json.dumps(dict(ok=False, error=f"{type(e).__name__}: {e}")), "application/json", 500)

    httpd = ThreadingHTTPServer(("127.0.0.1", port), H)
    url = f"http://127.0.0.1:{port}/"
    print(f"tire shape profiles at {url}  (Ctrl+C, or Quit on the page, stops it)")
    if open_browser:
        webbrowser.open(url + start.lstrip("/"))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        print("stopped")


# ============================================================================ pages
def picker_page(cards, can_open=False):
    ok = [c for c in cards if c["ok"]]
    camps = {}
    for c in ok:
        camps.setdefault(c["campaign"], c["date"])
        camps[c["campaign"]] = min(camps[c["campaign"]], c["date"])
    data = dict(cards=[{k: c.get(k) for k in ("id", "campaign", "date", "time", "label", "unit", "device", "cond", "kinds",
                                              "vehicle", "dur", "hz", "turns", "rpm", "rpm_range", "psi", "depth", "free", "rel",
                                              "nolog")}
                       for c in ok],
                campaigns=sorted(camps, key=lambda k: camps[k]),
                kinds=sorted({k for c in ok for k in c["kinds"]}),
                left=[dict(rel=c["rel"], unit=c["unit"], why=c.get("why")) for c in cards if not c["ok"]],
                shapes=all_shapes(cards), snaps=snapshots(cards), snap_deg=SNAP_DEG, palette=PALETTE, can_open=can_open)
    return PICKER_HTML.replace("__CSS__", ts.CSS).replace("__DATA__", ts._blob(data))


def compare_page(cards, ids):
    by = {}
    picked = []
    preds = tpr.library_predictions(libraries())
    for sid in ids[:len(PALETTE)]:
        cid, _, k = sid.rpartition(":")
        if cid not in by:
            by[cid] = library(cid)
        lib = by[cid]
        if not lib or not k.isdigit() or int(k) >= len(lib["shapes"]):
            continue
        s = dict(lib["shapes"][int(k)])
        s.update(id=sid, log=lib.get("log"), date=lib.get("date"), campaign=lib.get("campaign"), col=PALETTE[len(picked)])
        if preds.get(sid):
            s.update(_pred_view(preds[sid]))
        picked.append(s)
    data = dict(grid=[float(g) for g in ts.GRID], shapes=picked)
    return (COMPARE_HTML.replace("__CSS__", ts.CSS).replace("__CHARTJS__", ts._chartjs()).replace("__SHARED__", ts.SHARED_JS)
            .replace("__DATA__", ts._blob(data)))


def predict_view(prm):
    """Every shape with its prediction under these settings, for the Prediction page (whole: a complete shape,
    predicted from the others)."""
    libs = libraries()
    preds = tpr.library_predictions(libs, prm)
    shapes = []
    for cid, lib in sorted(libs.items()):
        for k, sh in enumerate(lib.get("shapes") or []):
            sid = f"{cid}:{k}"
            pr = preds.get(sid)
            shapes.append(dict(id=sid, label=sh.get("label") or "Shape", log=lib.get("log") or "unnamed", campaign=lib.get("campaign"),
                               whole=tpr.is_complete(sh.get("med") or [], sh.get("depth"), sh.get("depth_n"), prm),
                               depth=sh.get("depth"), depth_n=sh.get("depth_n"), kept=sh.get("kept"),
                               date=lib.get("date"), rpm=sh.get("rpm"), psi=sh.get("psi"), w10=sh.get("w10"), med=sh.get("med"),
                               pred=None if not pr else {x: pr[x] for x in ("curve", "depth", "w10", "w5", "w50", "miss", "spread",
                                                                            "seen", "far_rpm", "donor", "top")},
                               note=_pred_note(pr) if pr else None))
    shapes.sort(key=lambda s: s["whole"])               # the partial shapes first
    D = tpr.donors(libs, prm)
    return dict(ok=True, params=prm, saved=tpr.params(), shapes=shapes,
                donors=[dict(id=d["id"], label=d["label"], log=d["log"] or "unnamed", campaign=d["campaign"], rpm=d["rpm"],
                             depth=d["depth"], fit=round(d["fit_rms"], 2)) for d in D])


def check_view(prm):
    """The quick check under these settings: complete shapes hidden (bottom, top share) and predicted from the others."""
    D, _parts, rows = tpr.check(libraries(), prm, holes=False)
    out = []
    for key, name in [("bottom", "Bottom hidden (±12°)")] + [(f"q{q}", f"Top {round(q * 100)} % seen") for q in tpr.QS]:
        sm = tpr.summary(rows, key)
        out.append(dict(name=name, **({k: (round(v, 2) if isinstance(v, float) else v) for k, v in sm.items()} if sm else dict(n=0))))
    return dict(ok=True, params=prm, donors=len(D), rows=out)


def predict_page():
    prm = tpr.params()
    data = dict(grid=[float(g) for g in ts.GRID], meta=[dict(key=k, name=tpr.NAMES[k], default=d, lo=lo, hi=hi, step=st, what=w)
                                                         for k, d, lo, hi, st, w in tpr.PARAMS],
                defaults=tpr.DEFAULTS, start=predict_view(prm))
    return PREDICT_HTML.replace("__CSS__", ts.CSS).replace("__DATA__", ts._blob(data))


PREDICT_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Dip prediction</title>
<style>__CSS__
.knobs{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,300px),1fr));gap:18px 26px}
.knob label{display:flex;justify-content:space-between;align-items:baseline;gap:10px;font-weight:600;font-size:.92rem}
.knob input[type=number]{width:5.2em;font:inherit;font-size:.92rem;font-variant-numeric:tabular-nums;text-align:right;border:0;background:var(--fill);border-radius:9px;padding:5px 8px;color:var(--ink)}
.knob input[type=range]{width:100%;margin:8px 0 4px;accent-color:var(--accent)}
.knob p{margin:0;font-size:.8rem;color:var(--ink2);line-height:1.35}
.knob.changed label span:first-child::after{content:" ·  changed";color:var(--accent);font-weight:500}
.bar2{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-top:20px}
.bar2 .note{font-size:.85rem;color:var(--ink2)}
.sgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,300px),1fr));gap:14px}
.sc{background:var(--surface);border-radius:20px;box-shadow:var(--shadow);padding:16px 18px}
.sc h3{font-size:.98rem;margin:0}
.sc .cap{margin:2px 0 6px}
.sc svg{width:100%;height:auto;display:block}
.sc svg text{font-size:10px;fill:var(--ink2);font-variant-numeric:tabular-nums}
.sc svg .gl{stroke:var(--grid)}
.kv2{display:flex;flex-wrap:wrap;gap:3px 14px;font-size:.84rem;color:var(--ink2);font-variant-numeric:tabular-nums;margin:6px 0 4px}
.kv2 b{color:var(--ink)}
.sc .why{font-size:.8rem;color:var(--ink2);margin:4px 0 0}
.legend2{display:flex;gap:18px;font-size:.84rem;color:var(--ink2);margin:0 0 12px;flex-wrap:wrap}
.legend2 i{display:inline-block;width:22px;border-top:2.4px solid var(--accent);vertical-align:middle;margin-right:6px}
.legend2 i.p{border-top:2px dashed var(--ink)}
.ck{width:100%;border-collapse:collapse;font-size:.9rem;font-variant-numeric:tabular-nums}
.ck td,.ck th{padding:8px 10px;border-bottom:1px solid var(--grid);text-align:right}
.ck th{font-size:.75rem;color:var(--ink2);font-weight:600}
.ck td:first-child,.ck th:first-child{text-align:left}
.busy{opacity:.5;transition:opacity 150ms ease}
</style>
</head>
<body>
<nav class="top"><div class="wrap"><a href="/" style="font-weight:600">← All logs</a><b>Dip prediction</b></div></nav>
<main class="wrap">
<header class="hero" style="padding-bottom:24px"><p class="eyebrow">Tire shape · prediction</p><h1>Play with the prediction.</h1>
<p class="lead">Each partial shape is fitted by the closest complete shape, written as harmonics of the wheel turn; each complete shape is predicted from the others, to show the model against a dip seen whole. Change the settings, apply them, and see every prediction and the check move. Use as default makes the tool pages, the snapshots and the compare page predict with them.</p></header>
<section style="padding-top:0">
  <div class="card"><div class="knobs" id="knobs"></div>
    <div class="bar2"><button type="button" class="btn pri" id="apply">Apply</button><button type="button" class="btn" id="check">Run the check</button>
      <button type="button" class="btn" id="defaults">Back to the defaults</button><button type="button" class="btn" id="keep">Use as default</button>
      <button type="button" class="btn" id="report">Write the report</button>
      <span class="note" id="state"></span></div></div>
</section>
<section id="checkS" hidden>
  <p class="eyebrow">The check</p><h2>How far the prediction lands with these settings.</h2>
  <p class="sub">Every complete shape hidden the way the logs hide theirs, and predicted from the others (never from itself). The report's check also moves each partial shape's own holes onto them.</p>
  <div class="card"><div class="tw"><table class="ck" id="ckT"></table></div><p class="foot" id="ckF"></p></div>
</section>
<section>
  <p class="eyebrow">Partial shapes</p><h2 id="pH">Measured and predicted.</h2>
  <div class="legend2"><span><i></i>measured (the median of the kept turns)</span><span><i class="p"></i>predicted</span></div>
  <div class="sgrid" id="grid"></div>
</section>
<section>
  <p class="eyebrow">Complete shapes</p><h2 id="wH">Measured whole, and predicted from the others.</h2>
  <p class="sub">Each complete shape predicted from the other complete shapes (never from itself) with nothing hidden: how close the prediction lands on a dip the log saw whole.</p>
  <div class="sgrid" id="grid2"></div>
</section>
<section>
  <p class="eyebrow">Donors</p><h2 id="dH">The complete shapes.</h2>
  <div class="card"><div class="tw"><table class="ck" id="dT"></table></div></div>
</section>
</main>
<footer><div class="wrap">Whilx Inc. · Tire shape profiles</div></footer>
<script id="data" type="application/json">__DATA__</script>
<script>
const D = JSON.parse(document.getElementById('data').textContent), G = D.grid;
const $ = id => document.getElementById(id);
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;'}[c]));
const fx = (v, n = 1) => v == null ? '—' : (+v).toFixed(n);
const dmy = d => d ? d.slice(8, 10) + '.' + d.slice(5, 7) + '.' + d.slice(0, 4) : '';
const MEAS = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim() || '#0071e3', PRED = '#1d1d1f';
let view = D.start, cur = Object.assign({}, D.start.params);
function knobs(){
  $('knobs').innerHTML = D.meta.map(m => `<div class="knob${cur[m.key] !== view.saved[m.key] ? ' changed' : ''}" data-k="${m.key}"><label><span>${esc(m.name)}</span>
    <input type="number" min="${m.lo}" max="${m.hi}" step="${m.step}" value="${cur[m.key]}" aria-label="${esc(m.name)}"></label>
    <input type="range" min="${m.lo}" max="${m.hi}" step="${m.step}" value="${cur[m.key]}" aria-label="${esc(m.name)}"><p>${esc(m.what)} Default ${m.default}.</p></div>`).join('');
  state();
}
function state(){
  const dirty = D.meta.some(m => cur[m.key] !== view.params[m.key]), unsaved = D.meta.some(m => view.params[m.key] !== view.saved[m.key]);
  $('state').textContent = dirty ? 'Changed: press Apply to see it.' : unsaved ? 'Applied here; the other pages still predict with your default.' : 'These are the settings every page predicts with.';
}
$('knobs').addEventListener('input', e => {
  const box = e.target.closest('.knob'); if (!box) return;
  const m = D.meta.find(x => x.key === box.dataset.k), v = Math.min(m.hi, Math.max(m.lo, +e.target.value));
  if (!isFinite(v)) return;
  cur[m.key] = v; box.querySelectorAll('input').forEach(x => { if (x !== e.target) x.value = v; });
  box.classList.toggle('changed', v !== view.saved[m.key]); state();
});
function svg(s){
  const p = s.pred, w = 300, h = 140, L = 30, B = 16, T = 6, xm = 75;
  let deep = 5; [...s.med, ...(p ? p.curve : [])].forEach((v, j) => { if (v != null && Math.abs(G[j]) <= xm && -v > deep) deep = -v; });
  deep = Math.ceil(deep / 5) * 5;
  const X = a => L + (a + xm) / (2 * xm) * (w - L - 4), Y = v => T + (-v) / deep * (h - T - B);
  const line = (arr, col, wd, dash) => { let d = '', pen = false;
    arr.forEach((v, j) => { if (v == null || Math.abs(G[j]) > xm) { pen = false; return; } d += (pen ? 'L' : 'M') + X(G[j]).toFixed(1) + ' ' + Y(v).toFixed(1); pen = true; });
    return d ? `<path d="${d}" fill="none" stroke="${col}" stroke-width="${wd}"${dash ? ' stroke-dasharray="5 4"' : ''} stroke-linejoin="round" stroke-linecap="round"/>` : ''; };
  let o = `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="Measured and predicted dip">`;
  for (let mm = 0; mm <= deep; mm += deep > 25 ? 10 : 5) o += `<line x1="${L}" x2="${w - 4}" y1="${Y(-mm).toFixed(1)}" y2="${Y(-mm).toFixed(1)}" class="gl"/><text x="${L - 4}" y="${(Y(-mm) + 3).toFixed(1)}" text-anchor="end">${mm}</text>`;
  [-60, -30, 0, 30, 60].forEach(a => { o += `<text x="${X(a).toFixed(1)}" y="${h - 3}" text-anchor="middle">${a}°</text>`; });
  return o + line(s.med, MEAS, 2.4) + (p ? line(p.curve, PRED, 1.7, true) : '') + '</svg>';
}
function card(s){
  const p = s.pred;
  const kv = !p ? '' : s.whole
    ? `<span>Measured <b>${fx(s.depth)} mm</b>${s.depth_n < s.kept ? ` (bottom in ${s.depth_n} of ${s.kept} turns)` : ''}</span><span>Predicted <b>${fx(p.depth)} mm</b> (${fx(p.spread[0])}–${fx(p.spread[1])})</span><span>Angle 10 mm below <b>${fx(s.w10)}°</b>, predicted <b>${fx(p.w10)}°</b></span><span>Miss <b>${fx(p.miss, 2)} mm</b></span>`
    : `<span>Seen to <b>${fx(p.seen)} mm</b></span><span>Predicted <b>${fx(p.depth)} mm</b> (${fx(p.spread[0])}–${fx(p.spread[1])})</span><span>Angle 10 mm below <b>${fx(p.w10)}°</b></span><span>Miss <b>${fx(p.miss, 2)} mm</b></span>`;
  return `<div class="sc"><h3>${esc(s.label)} · ${esc(s.log)}</h3><p class="cap">${esc(s.campaign || '')} · ${dmy(s.date)} · ${fx(s.rpm, 0)} rpm · ${fx(s.psi, 1)} PSI</p>${svg(s)}`
    + (p ? `<div class="kv2">${kv}</div><p class="why">${esc(s.note)}</p>` : '<p class="why">Too little seen to predict with these settings.</p>') + '</div>';
}
function render(){
  const S = view.shapes.filter(s => !s.whole), W = view.shapes.filter(s => s.whole), n = S.filter(s => s.pred).length;
  $('pH').textContent = `${S.length} partial shape${S.length === 1 ? '' : 's'}, ${n} predicted.`;
  $('grid').innerHTML = S.map(card).join('') || '<p class="empty">No partial shapes with these settings.</p>';
  $('wH').textContent = `${W.length} complete shape${W.length === 1 ? '' : 's'}, measured whole and predicted from the others.`;
  $('grid2').innerHTML = W.map(card).join('') || '<p class="empty">No complete shapes with these settings.</p>';
  $('dH').textContent = `${view.donors.length} complete shape${view.donors.length === 1 ? '' : 's'} as donors.`;
  $('dT').innerHTML = '<tr><th>Shape</th><th>Campaign</th><th>rpm</th><th>Depth, mm</th><th>Harmonic fit, rms mm</th></tr>'
    + view.donors.map(d => `<tr><td>${esc(d.label)} · ${esc(d.log)}</td><td>${esc(d.campaign)}</td><td>${fx(d.rpm, 0)}</td><td>${fx(d.depth)}</td><td>${fx(d.fit, 2)}</td></tr>`).join('');
}
const post = (url, body) => fetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)}).then(r => r.json()).then(j => { if (!j.ok) throw new Error(j.error || 'failed'); return j; });
function busy(on, text){ document.querySelectorAll('.bar2 .btn').forEach(b => { b.disabled = on; }); $('grid').classList.toggle('busy', on); $('grid2').classList.toggle('busy', on); if (text) $('state').textContent = text; }
$('apply').onclick = () => { busy(true, 'Predicting…'); post('/api/predict', {params:cur}).then(j => { view = j; cur = Object.assign({}, j.params); render(); knobs(); $('checkS').hidden = true; })
  .catch(e => { $('state').textContent = 'Not applied: ' + (e.message || e); }).finally(() => busy(false)); };
$('check').onclick = () => { busy(true, 'Running the check: about half a minute…');
  post('/api/predict_check', {params:cur}).then(j => {
    $('checkS').hidden = false;
    $('ckT').innerHTML = '<tr><th>Hidden</th><th>Shapes</th><th>Depth miss, median mm</th><th>Depth miss, worst mm</th><th>Angle 10 mm below, median °</th><th>Not predicted</th></tr>'
      + j.rows.map(r => `<tr><td>${esc(r.name)}</td><td>${r.n}</td><td>${fx(r.med, 2)}</td><td>${fx(r.worst, 2)}</td><td>${fx(r.wmed, 2)}</td><td>${r.none || 0}</td></tr>`).join('');
    $('ckF').textContent = `With ${D.meta.map(m => `${m.name.toLowerCase()} ${j.params[m.key]}`).join(', ')}; ${j.donors} donors.`;
    $('checkS').scrollIntoView({behavior:'smooth', block:'start'}); state();
  }).catch(e => { $('state').textContent = 'The check did not run: ' + (e.message || e); }).finally(() => busy(false)); };
$('defaults').onclick = () => { cur = Object.assign({}, D.defaults); knobs(); };
$('report').onclick = () => { busy(true, 'Writing the report: about half a minute…');
  post('/api/predict_report', {params:cur}).then(j => { $('state').textContent = 'Report written and opened: ' + j.path; })
  .catch(e => { $('state').textContent = 'No report: ' + (e.message || e); }).finally(() => busy(false)); };
$('keep').onclick = () => { if (!confirm('Predict with these settings on every page from now on?')) return;
  busy(true, 'Saving…'); post('/api/predict_save', {params:cur}).then(j => { view = j; cur = Object.assign({}, j.params); render(); knobs(); $('state').textContent = 'Saved: every page predicts with these settings now.'; })
  .catch(e => { $('state').textContent = 'Not saved: ' + (e.message || e); }).finally(() => busy(false)); };
knobs(); render();
</script>
</body>
</html>
"""


PICKER_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Tire shape profiles</title>
<style>__CSS__
.ctlrow{display:flex;flex-wrap:wrap;gap:10px 14px;align-items:center;margin:0 0 14px}
select,input.search{font:inherit;font-size:.95rem;color:var(--ink);background:var(--surface);border:0;border-radius:11px;padding:9px 12px;box-shadow:var(--shadow)}
input.search{min-width:14em}
.kinds{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 18px}
.kinds button{border:0;font:inherit;font-size:.82rem;padding:6px 11px;border-radius:999px;background:var(--fill);color:var(--ink);cursor:pointer}
.kinds button[aria-pressed="true"]{background:var(--ink);color:#fff}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,320px),1fr));gap:14px}
.lc{background:var(--surface);border-radius:20px;box-shadow:var(--shadow);padding:18px 20px;display:flex;flex-direction:column;gap:8px}
.lc .when{font-size:.78rem;color:var(--ink2);font-weight:600}
.lc h3{font-size:1.08rem;margin:0}
.tags{display:flex;flex-wrap:wrap;gap:5px}
.tags span{font-size:.74rem;background:var(--fill);border-radius:7px;padding:3px 7px;color:var(--ink2)}
.tags span.c{background:#e8f1fc;color:#1c5cab}
.facts{font-size:.85rem;color:var(--ink2);font-variant-numeric:tabular-nums}
.lc .go{margin-top:auto;display:flex;gap:10px;align-items:center;justify-content:space-between}
.lc a.btn{text-decoration:none}
.saved{font-size:.8rem;color:var(--ink2)}
.snap{width:100%;height:auto;display:block;margin:6px 0 2px}
.snap path{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
.snap line{stroke:var(--grid);stroke-width:1}
.snap text{font-size:10px;fill:var(--ink2);font-variant-numeric:tabular-nums}
.snapT{width:100%;border-collapse:collapse;font-size:.78rem;font-variant-numeric:tabular-nums}
.snapT th{font-size:.7rem;line-height:1.2;color:var(--ink2);font-weight:600;text-align:right;padding:0 0 4px 8px;vertical-align:bottom}
.snapT th small{font-weight:500}
.snapT td{padding:4px 0 4px 8px;text-align:right;border-top:1px solid var(--grid);white-space:nowrap}
.snapT th:first-child,.snapT td:first-child{text-align:left;padding-left:0}
.snapT td:first-child{max-width:8.5em;overflow:hidden;text-overflow:ellipsis}
.snapT .dot{width:9px;height:9px;margin-right:6px;vertical-align:-1px}
.snapT td small{color:var(--ink2)}
.sh{width:100%;border-collapse:collapse;font-size:.9rem}
.sh td,.sh th{padding:8px 10px;border-bottom:1px solid var(--grid);text-align:left;font-variant-numeric:tabular-nums}
.sh th{font-size:.75rem;color:var(--ink2)}
.sh td.r,.sh th.r{text-align:right}
.busy{opacity:.55;pointer-events:none}
</style>
</head>
<body>
<nav class="top"><div class="wrap"><b>Tire shape profiles</b><a href="#logs">Logs</a><a href="#saved">Saved shapes</a><a href="#left">Left out</a><a href="/predict">Prediction</a>
  <span class="ctl"><button type="button" class="btn pri" id="openLog" hidden>Open a log…</button><button type="button" class="btn" id="quit">Quit</button></span></div></nav>
<main class="wrap">
<header class="hero" style="padding-bottom:28px"><p class="eyebrow" id="eyebrow">Software/LOGS</p><h1>Tire shape profiles.</h1><p class="lead" id="lead"></p></header>
<section id="logs" style="padding-top:8px">
  <div class="ctlrow"><select id="camp" aria-label="Campaign"></select><input class="search" id="q" type="search" placeholder="Search names, units, conditions" aria-label="Search"><span class="facts" id="count"></span></div>
  <div class="kinds" id="kinds" role="group" aria-label="Kind of test"></div>
  <p class="facts" style="margin:0 0 14px">A log with kept shapes shows them: the dip of each shape, its load, its pressure (measured), how deep the dip is and its angle (how wide the dip is 10 mm below the rest of the tire). Where the log did not see the whole dip, a dashed line and ≈ show the prediction from the closest complete shape.</p>
  <div class="cards" id="cards"></div>
</section>
<section id="saved">
  <p class="eyebrow">Saved shapes</p><h2>Compare shapes from any log.</h2>
  <p class="sub">Every shape marked and saved in a log. Tick up to eight and compare them on one scale. Compare shapes at about the same rpm: a faster wheel smears the dip.</p>
  <div class="card"><div class="tw"><table class="sh" id="shT"></table></div>
    <p style="margin:14px 0 0"><button type="button" class="btn pri" id="cmp" disabled>Compare</button></p></div>
</section>
<section id="left">
  <p class="eyebrow">Left out</p><h2>Logs without a tire shape.</h2>
  <details><summary id="leftS"></summary><div class="dc"><ul id="leftL"></ul></div></details>
</section>
</main>
<footer><div class="wrap">Whilx Inc. · Tire shape profiles</div></footer>
<script id="data" type="application/json">__DATA__</script>
<script>
const D = JSON.parse(document.getElementById('data').textContent);
const $ = id => document.getElementById(id);
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;'}[c]));
const fx = (v, n = 1) => v == null ? '—' : (+v).toFixed(n);
const mss = s => { s = Math.round(s || 0); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };
const dmy = d => d ? d.slice(8, 10) + '.' + d.slice(5, 7) + '.' + d.slice(0, 4) : '';
const savedBy = {};
D.shapes.forEach(s => { savedBy[s.card] = (savedBy[s.card] || 0) + 1; });
const KEY = 'tire_profiles:filters';
let F = {camp:'', kinds:[], q:''};
try { Object.assign(F, JSON.parse(localStorage.getItem(KEY)) || {}); } catch (e) {}
$('lead').textContent = `${D.cards.length} logs where the distance shows the wheel turning, in ${D.campaigns.length} campaigns. Pick one to mark its shapes, or compare the shapes you have saved.`;
$('camp').innerHTML = '<option value="">Every campaign</option>' + D.campaigns.map(c => `<option${c === F.camp ? ' selected' : ''}>${esc(c)}</option>`).join('');
$('q').value = F.q;
function kindsRow(){
  $('kinds').innerHTML = D.kinds.map(k => `<button type="button" data-k="${esc(k)}" aria-pressed="${F.kinds.includes(k)}">${esc(k)}</button>`).join('');
}
const condTxt = c => Object.entries(c || {}).map(([k, v]) => `${v.join(' · ')} ${k}`);
// the snapshot of a log's kept shapes: their median dips on one scale, and a row of numbers each
const SW = 288, SH = 86, ST = 5, SB = 15;
function snapSVG(rows){
  let deep = 5; rows.forEach(r => [...r.med, ...(r.pred || [])].forEach(v => { if (v != null && -v > deep) deep = -v; }));
  deep = Math.ceil(deep / 5) * 5;
  const n = rows[0].med.length - 1, yb = SH - SB;
  const X = j => (j / n * SW).toFixed(1), Y = v => (ST + (-v) / deep * (yb - ST)).toFixed(1);
  const path = med => { let d = '', pen = false; med.forEach((v, j) => { if (v == null) { pen = false; return; } d += (pen ? 'L' : 'M') + X(j) + ' ' + Y(v); pen = true; }); return d; };
  return `<svg class="snap" viewBox="0 0 ${SW} ${SH}" role="img" aria-label="The dip of each kept shape">`
    + `<line x1="0" x2="${SW}" y1="${ST}" y2="${ST}"/><line x1="0" x2="${SW}" y1="${yb}" y2="${yb}" stroke-dasharray="2 3"/>`
    + rows.map(r => (r.pred ? `<path d="${path(r.pred)}" stroke="${r.col}" stroke-width="1.5" stroke-dasharray="4 3"><title>${esc(r.label)}, predicted</title></path>` : '')
      + `<path d="${path(r.med)}" stroke="${r.col}"><title>${esc(r.label)}</title></path>`).join('')
    + `<text x="0" y="${yb - 4}">${deep} mm</text><text x="0" y="${SH - 2}">−${D.snap_deg}°</text>`
    + `<text x="${SW / 2}" y="${SH - 2}" text-anchor="middle">0°</text><text x="${SW}" y="${SH - 2}" text-anchor="end">${D.snap_deg}°</text></svg>`;
}
function snapTable(rows){
  const dip = r => r.depth != null ? fx(r.depth, 1) : r.pdepth != null ? '≈ ' + fx(r.pdepth, 1) : r.atleast != null ? '≥ ' + fx(r.atleast, 1) : '—';
  const pang = r => r.at === 5 ? r.pw5 : r.pw10;
  return '<table class="snapT"><tr><th>Shape</th><th>Load<br><small>kN</small></th><th>Pressure<br><small>PSI</small></th><th>Dip<br><small>mm</small></th><th>Angle<br><small>°</small></th></tr>'
    + rows.map(r => `<tr><td title="${esc(r.label)}"><i class="dot" style="--c:${r.col}"></i>${esc(r.label)}</td><td>${r.kn == null ? '—' : fx(r.kn, r.kn % 1 ? 1 : 0)}</td>`
      + `<td${r.depth == null && r.pdepth != null ? ` title="${esc(r.pnote)}"` : r.depth == null && r.atleast != null ? ' title="The bottom of the dip was not seen: at least this deep"' : r.pnote ? ` title="${esc(r.pnote)}"` : ''}>${dip(r)}</td>`
      + `<td${r.angle == null && pang(r) != null ? ` title="${esc(r.pnote)}"` : r.at === 5 ? ' title="5 mm below the rest of the tire: the dip is not 10 mm deep"' : ''}>${r.angle != null ? fx(r.angle, 1) : pang(r) != null ? '≈ ' + fx(pang(r), 1) : '—'}${r.at === 5 && (r.angle != null || pang(r) != null) ? '<small> 5 mm</small>' : ''}</td></tr>`).join('')
    + '</table>';
}
const snapOf = c => { const rows = D.snaps[c.id]; return rows && rows.length ? snapSVG(rows) + snapTable(rows) : ''; };
function render(){
  try { localStorage.setItem(KEY, JSON.stringify(F)); } catch (e) {}
  const q = F.q.trim().toLowerCase();
  const list = D.cards.filter(c => (!F.camp || c.campaign === F.camp) && F.kinds.every(k => c.kinds.includes(k))
    && (!q || [c.label, c.unit, c.device, c.campaign, c.rel, ...condTxt(c.cond)].join(' ').toLowerCase().includes(q)))
    .sort((a, b) => (a.date + a.time).localeCompare(b.date + b.time));
  $('count').textContent = `${list.length} of ${D.cards.length}`;
  $('cards').innerHTML = list.map(c => `<div class="lc"><div class="when">${esc(c.campaign)} · ${dmy(c.date)} ${esc(c.time)}</div>
      <h3>${esc(c.label || 'Unnamed run')}</h3>
      <div class="tags">${condTxt(c.cond).map(t => `<span class="c">${esc(t)}</span>`).join('')}${c.kinds.map(k => `<span>${esc(k)}</span>`).join('')}</div>
      <div class="facts">Unit ${esc(c.device || c.unit || '—')} · ${mss(c.dur)} · ${c.turns} turns at ${fx(c.rpm, 0)} rpm<br>
        ${c.psi ? `${fx(c.psi[0], 1)}–${fx(c.psi[1], 1)} PSI · ` : ''}dip ${c.depth == null ? '—' : fx(c.depth, 1) + ' mm'} · free ${fx(c.free, 1)} mm</div>
      ${snapOf(c)}
      <div class="go"><span class="saved">${savedBy[c.id] ? `${savedBy[c.id]} shape${savedBy[c.id] === 1 ? '' : 's'} kept` : ''}</span>
        ${c.nolog ? '<span class="saved" title="Open the log with Open a log…">Log not on this laptop</span>'
                  : `<a class="btn pri" href="/shape?id=${encodeURIComponent(c.id)}">${savedBy[c.id] ? 'Open the shapes →' : 'Mark shapes →'}</a>`}</div></div>`).join('')
    || '<p class="empty">No log matches. Clear a filter.</p>';
}
$('cards').addEventListener('click', e => { const a = e.target.closest('a.btn'); if (!a) return; a.textContent = 'Reading the log…'; a.closest('.lc').classList.add('busy'); });
$('camp').onchange = e => { F.camp = e.target.value; render(); };
$('q').oninput = e => { F.q = e.target.value; render(); };
$('kinds').onclick = e => { const b = e.target.closest('button'); if (!b) return; const k = b.dataset.k;
  F.kinds = F.kinds.includes(k) ? F.kinds.filter(x => x !== k) : [...F.kinds, k]; kindsRow(); render(); };
kindsRow(); render();
// saved shapes
const pick = new Set();
$('shT').innerHTML = D.shapes.length ? '<tr><th></th><th>Shape</th><th>Log</th><th>Campaign</th><th class="r">rpm</th><th class="r">PSI</th><th class="r">Depth, mm</th><th class="r">Width 10 mm, °</th><th class="r">Turns</th></tr>'
  + D.shapes.map(s => `<tr><td><input type="checkbox" data-id="${esc(s.id)}" aria-label="Compare ${esc(s.label)}"></td><td><b>${esc(s.label)}</b>${s.group ? `<br><small style="color:var(--ink2)">${esc(s.group)}</small>` : ''}</td>
      <td>${esc(s.log || 'Unnamed run')}<br><small style="color:var(--ink2)">${dmy(s.date)}</small></td><td>${esc(s.campaign)}</td>
      <td class="r">${fx(s.rpm, 0)}</td><td class="r">${fx(s.psi, 1)}</td><td class="r">${fx(s.depth, 2)}</td><td class="r">${fx(s.w10, 1)}</td><td class="r">${s.kept}/${s.n_in}</td></tr>`).join('')
  : '<tr><td class="empty">No shapes saved yet. Open a log, mark its shapes and press Save the shapes.</td></tr>';
$('shT').addEventListener('change', e => { const b = e.target; if (!b.dataset.id) return;
  if (b.checked) { if (pick.size >= 8) { b.checked = false; return; } pick.add(b.dataset.id); } else pick.delete(b.dataset.id);
  $('cmp').disabled = pick.size < 1; $('cmp').textContent = pick.size ? `Compare ${pick.size}` : 'Compare'; });
$('cmp').onclick = () => { location.href = '/compare?ids=' + [...pick].map(encodeURIComponent).join(','); };
$('leftS').textContent = `${D.left.length} logs or units left out, and why`;
$('leftL').innerHTML = D.left.map(l => `<li>${esc(l.rel)}${l.unit ? ` [${esc(l.unit)}]` : ''}: ${esc(l.why)}</li>`).join('');
if (D.can_open) {                                     // the standalone: logs from anywhere on this laptop
  $('eyebrow').textContent = 'Tire shape';
  const ob = $('openLog'); ob.hidden = false;
  ob.onclick = () => { ob.disabled = true; ob.textContent = 'Pick the log in the window…';
    fetch('/api/open', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'}).then(r => r.json()).then(j => {
      if (j.ids && j.ids.length === 1) { location.href = '/shape?id=' + encodeURIComponent(j.ids[0]); return; }
      if (j.ids && j.ids.length) { F = {camp:'', kinds:[], q:''}; try { localStorage.setItem(KEY, JSON.stringify(F)); } catch (e) {} location.reload(); return; }
      if (!j.cancelled) alert(j.why && j.why.length ? 'No tire shape in that log: ' + j.why.join('; ') : 'Not opened: ' + (j.error || 'unknown'));
    }).catch(e => alert('Not opened: ' + (e.message || e))).finally(() => { ob.disabled = false; ob.textContent = 'Open a log…'; }); };
}
$('quit').onclick = () => { fetch('/api/quit', {method:'POST'}).finally(() => { document.body.innerHTML = '<p style="font:18px system-ui;padding:60px;text-align:center">The picker has stopped. Close this tab.</p>'; }); };
</script>
</body>
</html>
"""

COMPARE_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Compare tire shapes</title>
<script>__CHARTJS__</script>
<style>__CSS__</style>
</head>
<body>
<nav class="top"><div class="wrap"><a href="/" style="font-weight:600">← All logs</a><b>Compare tire shapes</b>
  <span class="ctl"><button type="button" class="tog" id="predBtn" aria-pressed="true"><i></i>Predicted dip</button><button type="button" class="tog" id="noiseBtn" aria-pressed="false"><i></i>Show the noise</button>
  <span class="seg" id="viewSeg" role="group" aria-label="Dip view"><button type="button" data-v="rel" aria-pressed="true">Dip</button><button type="button" data-v="abs" aria-pressed="false">From the sensor</button></span></span></div></nav>
<main class="wrap">
<header class="hero" style="padding-bottom:24px"><p class="eyebrow">Saved shapes</p><h1 id="h1"></h1><p class="lead" id="lead"></p></header>
<div class="card"><div class="legend" id="L"></div>
  <div class="pair big"><svg class="round" id="Rv" viewBox="0 0 240 240" role="img" aria-label="Round view of the shapes"></svg><div class="chart"><canvas id="Cv" aria-label="Dip profiles"></canvas></div></div>
  <p class="foot" id="warn"></p></div>
<div class="card"><div class="tw"><table class="nums" id="T"></table></div></div>
</main>
<footer><div class="wrap">Whilx Inc. · Tire shape profiles</div></footer>
<script id="data" type="application/json">__DATA__</script>
<script>__SHARED__</script>
<script>
const D = JSON.parse(document.getElementById('data').textContent), S = D.shapes, G = D.grid;
const $ = id => document.getElementById(id);
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const C = {ink:css('--ink'), ink2:css('--ink2'), ink3:css('--ink3'), grid:css('--grid'), fill:css('--fill')};
const fx = (v, n = 1) => v == null ? '—' : (+v).toFixed(n);
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;'}[c]));
const alpha = (hex, a) => { const p = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16)); return `rgba(${p[0]},${p[1]},${p[2]},${a})`; };
const dmy = d => d ? d.slice(8, 10) + '.' + d.slice(5, 7) : '';
const name = s => `${s.label} · ${s.log || 'unnamed'} ${dmy(s.date)}`;
let noise = false, view = 'rel', pred = true;
const hide = new Set();
Chart.defaults.font.family = css('--font'); Chart.defaults.font.size = 12; Chart.defaults.color = C.ink2; Chart.defaults.borderColor = C.grid;
Object.assign(Chart.defaults.plugins.tooltip, {backgroundColor:'rgba(255,255,255,0.97)', titleColor:C.ink, bodyColor:C.ink, borderColor:'rgba(0,0,0,0.1)', borderWidth:1, displayColors:false});
$('h1').textContent = S.length ? `${S.length} shape${S.length === 1 ? '' : 's'}, one scale.` : 'No shapes picked.';
const rpms = S.map(s => s.rpm).filter(Boolean);
$('lead').textContent = S.length ? 'Each shape is the median of its kept turns, as saved in its log. Tap a name to hide it.'
  + (S.some(s => s.pred) ? ' Dashed: the dip predicted from the closest other complete shape (never from itself): for a partial shape, what the log did not see.' : '') : 'Go back and tick the shapes to compare.';
$('warn').textContent = rpms.length > 1 && Math.max(...rpms) > 1.2 * Math.min(...rpms)
  ? `These shapes were taken at different wheel speeds (${fx(Math.min(...rpms), 0)}–${fx(Math.max(...rpms), 0)} rpm). A faster wheel smears the dip wider and shallower, so part of the difference is the speed.` : '';
const ch = new Chart($('Cv'), {type:'line', data:{datasets:[]}, options:{responsive:true, maintainAspectRatio:false, animation:false, parsing:false, spanGaps:false,
  interaction:{mode:'nearest', axis:'x', intersect:false}, elements:{point:{radius:0, hitRadius:6}, line:{tension:0}},
  scales:{x:{type:'linear', min:-75, max:75, grid:{display:false}, ticks:{stepSize:25, callback:v => v + '°'}},
          y:{grid:{color:C.grid}, border:{display:false}, ticks:{callback:v => v + ' mm'}}},
  plugins:{legend:{display:false}, tooltip:{filter:it => !!it.dataset._main, callbacks:{title:() => '', label:it => `${it.dataset._name} · ${fx(it.parsed.x)}° · ${fx(it.parsed.y)} mm`}}}}});
function draw(){
  const vis = S.filter(s => !hide.has(s.id));
  $('L').innerHTML = S.map(s => `<button type="button" data-id="${esc(s.id)}" aria-pressed="${!hide.has(s.id)}"><i style="--c:${s.col}"></i>${esc(name(s))}</button>`).join('');
  let deep = 1; S.forEach(s => [...s.med, ...(pred && s.pred ? s.pred : [])].forEach(v => { if (v != null && -v > deep) deep = -v; }));
  const c = 120, Rr = 86, sc = 0.16 * Rr / deep;
  let o = `<circle cx="${c}" cy="${c}" r="${Rr}" fill="none" stroke="${C.grid}" stroke-dasharray="3 4"/><circle cx="${c}" cy="${c}" r="${Rr / 2}" fill="${C.fill}"/>`;
  vis.forEach(s => { const d = TS.outline(G, s.med, c, c, Rr, sc); if (d) o += `<path d="${d}" fill="none" stroke="${s.col}" stroke-width="2.2"/>`;
    const dp = pred && s.pred ? TS.outline(G, s.pred, c, c, Rr, sc) : null; if (dp) o += `<path d="${dp}" fill="none" stroke="${s.col}" stroke-width="1.6" stroke-dasharray="5 4"/>`; });
  $('Rv').innerHTML = o;
  const sets = [];
  let lo = 0, hi = 0;
  S.forEach(s => { const off = view === 'abs' ? (s.F || 0) : 0, h = hide.has(s.id), pts = a => G.map((x, j) => ({x, y:a[j] == null ? null : a[j] + off}));
    sets.push({data:pts(s.lo), borderWidth:0, borderColor:'transparent', pointRadius:0, fill:false, hidden:!noise || h});
    sets.push({data:pts(s.hi), borderWidth:0, borderColor:'transparent', pointRadius:0, fill:'-1', backgroundColor:alpha(s.col, .2), hidden:!noise || h});
    sets.push({data:pts(s.med), borderColor:s.col, borderWidth:2.2, pointRadius:0, hidden:h, _main:1, _name:name(s)});
    if (s.pred) sets.push({data:pts(s.pred), borderColor:s.col, borderWidth:1.6, borderDash:[5, 4], pointRadius:0, hidden:h || !pred, _main:1, _name:name(s) + ' · predicted'});
    if (!h && pred && s.pred) s.pred.forEach(v => { if (v != null) lo = Math.min(lo, v + off); });
    if (!h) (noise ? s.lo : s.med).forEach(v => { if (v != null) lo = Math.min(lo, v + off); });
    if (!h) (noise ? s.hi : s.med).forEach(v => { if (v != null) hi = Math.max(hi, v + off); }); });
  ch.data.datasets = sets;
  Object.assign(ch.options.scales.y, {min:Math.floor(lo - 2), max:Math.ceil(hi + (view === 'abs' ? 2 : 1))});
  ch.options.scales.y.title = {display:true, text:view === 'abs' ? 'mm from the sensor' : 'mm, below the rest of the tire', color:C.ink2};
  ch.update('none');
  const pv = (v, p, n, s) => v != null ? fx(v, n) : pred && p != null ? `<span title="${esc(s.pnote)}">≈ ${fx(p, n)}</span><small style="display:block;color:var(--ink2)">predicted</small>` : '—';
  const sp = (s, k) => noise && s.spread && s.spread[k] && s.spread[k][0] != null ? `<small style="display:block;color:var(--ink2)">${fx(s.spread[k][0])}–${fx(s.spread[k][1])}</small>` : '';
  $('T').innerHTML = '<thead><tr><th></th><th>Shape</th><th>Log</th><th>rpm</th><th>PSI</th><th>Turns kept</th><th>Free level, mm</th><th>Depth, mm</th><th>Width at<br>half depth, °</th><th>5 mm<br>below, °</th><th>10 mm<br>below, °</th><th>15 mm<br>below, °</th></tr></thead><tbody>'
    + S.map(s => `<tr><td><i class="dot" style="--c:${s.col}"></i></td><td>${esc(s.label)}</td><td>${esc(s.log || 'Unnamed run')} · ${dmy(s.date)}</td><td>${fx(s.rpm, 0)}</td><td>${fx(s.psi, 2)}</td><td>${s.kept} / ${s.n_in}</td><td>${fx(s.F, 2)}</td>
      <td class="big">${pv(s.depth, s.pdepth, 2, s)}${sp(s, 'depth')}</td><td class="big">${pv(s.w50, s.pw50, 1, s)}${sp(s, 'r50')}</td><td>${pv(s.w5, s.pw5, 1, s)}</td><td class="big">${pv(s.w10, s.pw10, 1, s)}${sp(s, 'a10')}</td><td>${fx(s.w15)}</td></tr>`).join('') + '</tbody>';
}
$('L').onclick = e => { const b = e.target.closest('button'); if (!b) return; const id = b.dataset.id; hide.has(id) ? hide.delete(id) : hide.add(id); draw(); };
$('noiseBtn').onclick = () => { noise = !noise; $('noiseBtn').setAttribute('aria-pressed', noise); draw(); };
$('predBtn').onclick = () => { pred = !pred; $('predBtn').setAttribute('aria-pressed', pred); draw(); };
$('predBtn').hidden = !S.some(s => s.pred);
$('viewSeg').onclick = e => { const b = e.target.closest('button'); if (!b) return; view = b.dataset.v; document.querySelectorAll('#viewSeg button').forEach(x => x.setAttribute('aria-pressed', x === b)); draw(); };
draw();
</script>
</body>
</html>
"""


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="The tire shape profiles: pick a log by campaign / kind, mark and compare shapes.")
    ap.add_argument("--scan", action="store_true", help="scan Software/LOGS and print the profiles, no page")
    ap.add_argument("--rescan", action="store_true", help="read every log again")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--no-open", action="store_true", help="don't open the browser")
    ap.add_argument("--start", default="/", help="the page the browser opens on: / (default), /predict, /shape?id=...")
    a = ap.parse_args()
    if a.scan or a.rescan:
        cards = scan(rescan=a.rescan)
        for c in sorted((c for c in cards if c["ok"]), key=lambda c: (c["date"], c["time"])):
            print(f"  {c['campaign']:24} {c['date']} {c['time']}  {(c['label'] or 'unnamed')[:44]:44} {str(c['unit'] or ''):8}"
                  f" {c['turns']:4d} turns {c['rpm']:6.1f} rpm  dip {c['depth']}  [{', '.join(c['kinds'])}]")
        return
    serve(a.port, open_browser=not a.no_open, start=a.start if a.start.startswith("/") else "/" + a.start)


if __name__ == "__main__":
    main()
