"""make_standalone.py - the tire shape tool in one file for any Whilx laptop, with the shape library inside it.

    py tools/TireShape/make_standalone.py         writes tools/TireShape/tire_shape_standalone.py

The tool's own modules go in byte for byte (compressed), so the standalone runs the repo's code. Run this again
after a change to any of them or to the library (tools/TireShape/shapes). It stops when the tools load a repo
module that is not in MODULES, so nothing is left behind.

On the other laptop the file needs Python 3.9+ with numpy and openpyxl, and nothing of the repo.
"""
import base64
import datetime as dt
import json
import os
import subprocess
import sys
import zlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
OUT = HERE / "tire_shape_standalone.py"
MODULES = {                      # module -> its path in the repo (and below the standalone's data folder)
    "tire_shape": "tire_shape.py",
    "tire_profiles": "tire_profiles.py",
    "tire_predict": "tire_predict.py",
    "log_viewer": "log_viewer.py",
    "log_loader": "tools/Algo/log_loader.py",
    "build_profiles": "tools/Algo/build_profiles.py",
    "egged_algo": "tools/Algo/egged_algo.py",
    "replay_source": "dash/replay_source.py",
    "load_detect_v3": "dash/load_detect_v3.py",
}
sys.path.insert(0, str(REPO))
import whilx_paths  # noqa: E402
SW = whilx_paths.SW
CHART_JS = SW / "dash" / "vendor" / "chart.umd.js"
src_of = lambda rel: REPO / rel if (REPO / rel).is_file() else SW / rel   # the analysis here, dash/ + tools/Algo in the software
SHAPES = HERE / "shapes"
PREDICT = HERE / "predict.json"             # Yuval's prediction settings, when he has saved some
CATALOG = HERE / "catalog.json"
CARD_KEYS = ("id", "rel", "unit", "campaign", "date", "time", "label", "cond", "kinds", "vehicle", "device", "dur",
             "hz", "turns", "rpm", "rpm_range", "psi", "depth", "depth_range", "free", "ok")


def _blob(data):
    b = base64.b64encode(zlib.compress(data if isinstance(data, bytes) else data.encode("utf-8"), 9)).decode("ascii")
    return "(\n" + "\n".join(f'"{b[i:i + 100]}"' for i in range(0, len(b), 100)) + "\n)"


def _closure():
    """The repo modules the tools load: all must be in MODULES."""
    code = ("import sys, os; sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1]); import tire_profiles; "
            "r = os.path.abspath(sys.argv[1]); "
            "print('\\n'.join(sorted(n for n, m in sys.modules.items() "
            "if os.path.abspath(getattr(m, '__file__', None) or '').startswith(r + os.sep))))")
    out = subprocess.run([sys.executable, "-B", "-c", code, str(REPO)], capture_output=True, text=True,
                         env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    if out.returncode:
        raise SystemExit(out.stderr)
    return [n for n in out.stdout.split() if n]


def _rev():
    try:
        rev = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(REPO), "status", "--porcelain", "--", *MODULES.values(), "tools/TireShape/shapes"],
                               capture_output=True, text=True).stdout.strip()
        return rev + (" + uncommitted changes" if dirty else "")
    except OSError:
        return "unknown"


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    missing = [n for n in _closure() if n not in MODULES]
    if missing:
        raise SystemExit(f"the tools load repo modules the standalone does not carry: {', '.join(missing)} - add them to MODULES")
    mods = {n: (rel, src_of(rel).read_bytes()) for n, rel in MODULES.items()}
    libs = {}
    for p in sorted(SHAPES.glob("*.json")):
        lib = json.loads(p.read_text(encoding="utf-8"))
        libs[lib.get("card") or p.stem] = lib
    cat = {c["id"]: c for c in json.loads(CATALOG.read_text(encoding="utf-8")).get("cards", [])}
    cards = []
    for cid, lib in libs.items():                # the built-in logs: their cards from the catalog, else the library's
        c = cat.get(cid) or dict(id=cid, rel=lib.get("rel"), unit=lib.get("unit"), campaign=lib.get("campaign"),
                                 date=lib.get("date"), time="", label=lib.get("log"), cond={}, kinds=[], ok=True)
        cards.append({k: c.get(k) for k in CARD_KEYS})
    n_shapes = sum(len(l.get("shapes", [])) for l in libs.values())
    text = (LAUNCHER.replace("__REV__", _rev()).replace("__DATE__", dt.date.today().strftime("%d.%m.%Y"))
            .replace("__N__", str(n_shapes)).replace("__L__", str(len(libs))))
    text += "\n\n# " + "=" * 108 + " carried inside (made by make_standalone.py)\n"
    text += "_MODULES = {\n" + "".join(f"    {n!r}: ({rel!r}, {_blob(src)}),\n" for n, (rel, src) in mods.items()) + "}\n"
    text += f"_CHARTJS = {_blob(CHART_JS.read_bytes())}\n"
    text += f"_LIBRARY = {_blob(json.dumps(libs, ensure_ascii=False))}\n"
    text += f"_CARDS = {_blob(json.dumps(cards, ensure_ascii=False))}\n"
    text += f"_PREDICT = {_blob(PREDICT.read_text(encoding='utf-8') if PREDICT.is_file() else '{}')}\n"
    text += '\n\nif __name__ == "__main__":\n    main()\n'
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"{OUT.name}: {len(mods)} modules, {n_shapes} shapes in {len(libs)} logs, {OUT.stat().st_size / 1024:.0f} KB -> {OUT}")


LAUNCHER = r'''#!/usr/bin/env python3
"""Tire shape, standalone: mark and compare the shape of a tire in Load-Sense logs, on any Whilx laptop.

    py tire_shape_standalone.py                 the shapes inside this file, and "Open a log..." for any log
    py tire_shape_standalone.py <log>           ... with that log open
        --logs <folder>                         also every log in that folder (a copy of Software/LOGS)
        --port <n>                              the first port to try (default 5077; never 5000)
        --no-open                               don't open the browser

Needs Python 3.9+ with numpy and openpyxl (py -m pip install numpy openpyxl). It writes only beside this file:
    tire_shapes/        the shapes you mark and save (the built-in ones stay inside this file; yours win)
    tire_shape_data/    the logs' read cache, the logs you opened, the catalog of a --logs folder, and the
                        prediction settings you save on the Prediction page

Made by tools/TireShape/make_standalone.py from Whilx_Software __REV__ on __DATE__, with __N__ shapes in __L__ logs.
Do not edit: change the repo's code and make it again.
"""
import argparse
import base64
import importlib.abc
import importlib.util
import json
import linecache
import os
import subprocess
import sys
import threading
import zlib
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
DATA = HERE / "tire_shape_data"
SAVES = HERE / "tire_shapes"
sys.dont_write_bytecode = True


def _unpack(blob):
    return zlib.decompress(base64.b64decode(blob)).decode("utf-8")


class _Embedded(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """The tool's modules, from this file; they win over any file of the same name on the path."""

    def find_spec(self, name, path=None, target=None):
        if name in _MODULES:
            return importlib.util.spec_from_loader(name, self, origin=str(DATA / _MODULES[name][0]))
        return None

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        rel, blob = _MODULES[module.__name__]
        src, fn = _unpack(blob), str(DATA / _MODULES[module.__name__][0])
        module.__file__ = fn
        linecache.cache[fn] = (len(src), None, src.splitlines(True), fn)      # tracebacks show the lines
        exec(compile(src, fn, "exec"), module.__dict__)


def _setup():
    sys.meta_path.insert(0, _Embedded())
    import log_loader
    import tire_profiles as tp
    import tire_shape as ts
    chart = _unpack(_CHARTJS)
    ts._chartjs = lambda: chart.replace("</script", "<\\/script")
    tp.BASE, tp.CATALOG, tp.SHAPES = DATA, DATA / "catalog.json", SAVES
    log_loader.CACHE_DIR = str(DATA / "cache")
    import tire_predict as tpr                # the prediction's defaults: the repo's when it was made
    tpr.DEFAULTS.update(json.loads(_unpack(_PREDICT)))
    builtin = json.loads(_unpack(_LIBRARY))
    own = tp.libraries

    def libraries():                      # the built-in shapes, and yours (yours win)
        libs = dict(builtin)
        libs.update(own())
        return libs
    tp.libraries = libraries
    tp.library = lambda cid: libraries().get(cid)
    return tp


def _app(tp, logs):
    class App(tp.App):
        """The built-in logs (view and compare; open the log to mark more), the logs opened on this laptop,
        and every log of a --logs folder."""

        def __init__(self):
            self.builds, self.lock, self.save_lock = {}, threading.Lock(), threading.Lock()
            self.opened = DATA / "opened.json"
            self.builtin = {c["id"]: c for c in json.loads(_unpack(_CARDS))}
            cards = {cid: dict(c, nolog=True) for cid, c in self.builtin.items()}
            for c in self._opened():
                cards[c["id"]] = dict(c, nolog=not Path(c["path"]).is_file())
            left = []
            if logs:
                tp.LOGS = Path(logs).resolve()
                print(f"tire shape: reading the logs in {tp.LOGS} ...")
                for c in tp.scan():
                    if c["ok"]:
                        cards[c["id"]] = c
                    else:
                        left.append(c)
            self._set(list(cards.values()) + left)

        def _set(self, cards):
            self.cards = cards
            self.by_id = {c["id"]: c for c in cards}

        def _opened(self):
            try:
                return json.loads(self.opened.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return []

        def path_of(self, c):
            return Path(c["path"]) if c.get("path") else tp.LOGS / c["rel"]

        def open(self, f):
            """A log from anywhere: one card for each of its units that shows a tire shape."""
            f = Path(f).resolve()
            rel, got, why = f"{f.parent.name}/{f.name}", [], []
            for unit, kw in tp._units(f):
                print(f"tire shape: reading {f.name}" + (f" [{unit}]" if unit else ""), flush=True)
                c = tp.analyse(f, rel, unit, kw)
                c["path"] = str(f)
                b = self.builtin.get(c["id"])          # a built-in log: keep its campaign and conditions
                if b and c["ok"]:
                    c.update({k: b[k] for k in ("campaign", "cond", "kinds", "label", "vehicle") if b.get(k) is not None})
                (got if c["ok"] else why).append(c)
            with self.lock:
                for c in got:
                    self.builds.pop(c["id"], None)
                keep = [c for c in self.cards if c["id"] not in {g["id"] for g in got}]
                self._set(got + keep)
                mine = {c["id"]: c for c in self._opened()}
                mine.update({c["id"]: c for c in got})
                DATA.mkdir(parents=True, exist_ok=True)
                self.opened.write_text(json.dumps(list(mine.values()), ensure_ascii=False), encoding="utf-8")
            return [c["id"] for c in got], [f"{c['unit'] or f.name}: {c.get('why')}" for c in why]
    return App()


def _dialog():
    code = ("import tkinter as t, tkinter.filedialog as f; r = t.Tk(); r.withdraw(); r.attributes('-topmost', True); "
            "print(f.askopenfilename(title='Open a Load-Sense log', "
            "filetypes=[('Dashboard logs', '*.xlsx *.csv'), ('All files', '*.*')]))")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    return r.stdout.decode("utf-8", "replace").strip()


def _api_open(app, q, body):
    path = body.get("path") or _dialog()
    if not path:
        return 200, dict(ok=False, cancelled=True)
    if not Path(path).is_file():
        return 404, dict(ok=False, why=[f"{path}: no such file"])
    ids, why = app.open(path)
    return 200, dict(ok=bool(ids), ids=ids, why=why)


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Tire shape, standalone: the shapes inside this file, and any log.")
    ap.add_argument("log", nargs="?", help="a log to open (.xlsx / .csv)")
    ap.add_argument("--logs", help="also every log in this folder (a copy of Software/LOGS)")
    ap.add_argument("--port", type=int, default=5077, help="the first port to try (never 5000)")
    ap.add_argument("--no-open", action="store_true", help="don't open the browser")
    a = ap.parse_args()
    try:
        import numpy  # noqa: F401
    except ImportError:
        raise SystemExit("numpy is missing: py -m pip install numpy openpyxl")
    try:
        import openpyxl  # noqa: F401
    except ImportError:
        print("openpyxl is missing, so .xlsx logs will not open: py -m pip install openpyxl")
    tp = _setup()
    app = _app(tp, a.logs)
    start = "/"
    if a.log:
        ids, why = app.open(a.log)
        if not ids:
            raise SystemExit(f"{Path(a.log).name}: no tire shape in it ({'; '.join(why)})")
        if len(ids) == 1:
            start = "/shape?id=" + quote(ids[0])
    tp.serve(a.port, open_browser=not a.no_open, app=app, routes={"POST /api/open": _api_open}, start=start)
'''


if __name__ == "__main__":
    main()
