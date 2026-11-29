"""perf_sync.py - the inflate / deflate performance data to the cloud and back, once a week.

    py tools/Perf/perf_sync.py              sync now
    py tools/Perf/perf_sync.py --weekly     sync only when the last good sync is 7 days old or more (the dashboard
                                            runs this once a day)
    py tools/Perf/perf_sync.py --url http://127.0.0.1:8787   another Worker (wrangler dev)

One sync:
  1. this laptop's store rows go up: every log unit with a tire volume and a system and its inflates and deflates
     (tools/Perf/runs.json), one row per (log id, unit) - POST <worker>/api/perf/sync
  2. every laptop's rows come back into tools/Perf/cloud_runs.json
  3. the maps are rebuilt from this laptop's logs + the other laptops' rows (perf_tool.App), into rates.json
  4. the maps go up for the cloud page (Cloud/dashboard/perf.html) - PUT <worker>/api/perf/models
The Worker is the cloud relay's (dash/config.yaml cloud_relay.relay_url, wss -> https); the token is the
dashboard's device token (dash/.cloud_token, or $WHILX_CLOUD_TOKEN). The result goes to tools/Perf/sync.json.
"""
import argparse
import datetime as dt
import json
import os
import re
import socket
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(REPO))
import whilx_paths as wp  # noqa: E402
SW = wp.SW
SYNC = HERE / "sync.json"
WEEK = dt.timedelta(days=7)
TIMEOUT_S = 60


def _load(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def worker_url():
    """https://<the relay's host> from config.yaml cloud_relay.relay_url (wss://.../device)."""
    text = (SW / "dash" / "config.yaml").read_text(encoding="utf-8", errors="replace")
    m = re.search(r'relay_url:\s*"?(wss?://[^"\s/]+)', text)
    if not m:
        raise RuntimeError("no cloud_relay.relay_url in dash/config.yaml")
    return m.group(1).replace("wss://", "https://").replace("ws://", "http://")


def device_token():
    tok = os.environ.get("WHILX_CLOUD_TOKEN", "").strip()
    if tok:
        return tok
    f = SW / "dash" / ".cloud_token"
    tok = f.read_text(encoding="utf-8").strip() if f.is_file() else ""
    if not tok:
        raise RuntimeError("no device token (dash/.cloud_token)")
    return tok


def laptop_id():
    """The laptop as the cloud knows it: the cloud bridge's own id (6 hex of its host name), not the name itself."""
    import hashlib
    return hashlib.md5(socket.gethostname().encode()).hexdigest()[:6].upper()


def local_rows(pt):
    """This laptop's store -> the rows the cloud keeps: one per (log id, unit) with a tire volume and a system,
    its runs with their rate at each pressure. Leak tests and set-aside campaigns stay home."""
    cache = _load(pt.RUNS, {})
    logs = cache.get("logs", {}) if cache.get("version") == pt.CACHE_V else {}
    rows = {}
    for e in logs.values():
        if e.get("error") or not e.get("log_id"):
            continue
        for u in e.get("units") or []:
            if not u.get("runs"):
                continue
            s, why = pt.system_of(e["rel"], u["id"], None, u)
            if not s:
                continue
            runs = [dict(r, dir=pt.KIND.get(r.get("kind"))) for r in u["runs"]]
            rows[(e["log_id"], u["id"])] = dict(log_id=e["log_id"], unit=u["id"], date=e.get("date"), perf_system=s,
                                                tire_l=u.get("tire_l"), runs=runs)
    return list(rows.values())


def _call(method, url, body):
    data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json", "User-Agent": "whilx-perf-sync"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        return json.loads(r.read().decode("utf-8") or "{}")


def sync(force=True, url=None):
    """One sync (force=False: only when the last good one is a week old). -> the result written to sync.json."""
    last = _load(SYNC, {})
    if not force and last.get("ok_at"):
        try:
            if dt.datetime.now() - dt.datetime.fromisoformat(last["ok_at"]) < WEEK:
                return dict(last, skipped=True)
        except ValueError:
            pass
    import perf_tool as pt
    now = dt.datetime.now().isoformat(timespec="seconds")
    res = dict(at=now, ok=False, ok_at=last.get("ok_at"))
    try:
        base, tok = (url or worker_url()).rstrip("/"), device_token()
        mine = local_rows(pt)
        back = _call("POST", f"{base}/api/perf/sync?token={tok}", dict(laptop=laptop_id(), rows=mine))
        rows = back.get("rows") or []
        pt._save(pt.CLOUD_RUNS, dict(made=now, rows=rows), compact=True)
        app = pt.App(quiet=True)                         # the maps from this laptop's logs + the others' rows
        made = _load(pt.RATES, {})
        _call("PUT", f"{base}/api/perf/models?token={tok}",
              dict(laptop=laptop_id(), made=made.get("made"), models=made.get("systems") or {}))
        res.update(ok=True, ok_at=now, sent=len(mine), rows=len(rows),
                   laptops=len({r.get("laptop") for r in rows}), runs=len(app.used))
    except urllib.error.HTTPError as e:
        res["error"] = f"the cloud said {e.code}: {e.read()[:200].decode('utf-8', 'replace')}"
    except (urllib.error.URLError, OSError) as e:
        res["error"] = f"no cloud: {getattr(e, 'reason', e)}"
    except Exception as e:  # noqa: BLE001
        res["error"] = f"{type(e).__name__}: {e}"
    HERE.mkdir(parents=True, exist_ok=True)
    SYNC.write_text(json.dumps(res, indent=1), encoding="utf-8")
    return res


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="The performance data to the cloud and back.")
    ap.add_argument("--weekly", action="store_true", help="only when the last good sync is 7 days old or more")
    ap.add_argument("--url", help="the Worker's https address (default: from dash/config.yaml)")
    a = ap.parse_args()
    r = sync(force=not a.weekly, url=a.url)
    if r.get("skipped"):
        print(f"performance sync: not due (last {r.get('ok_at')})")
    elif r["ok"]:
        print(f"performance sync: sent {r['sent']} rows, {r['rows']} in the cloud from {r['laptops']} laptops")
    else:
        print(f"performance sync failed: {r.get('error')}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
