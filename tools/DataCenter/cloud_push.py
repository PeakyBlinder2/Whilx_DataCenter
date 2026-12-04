"""cloud_push.py - send the local Data Center's logs to the online Whilx Data Center (Cloud/datacenter).

    py tools/DataCenter/cloud_push.py            every stored log the cloud doesn't have as it is now
    py tools/DataCenter/cloud_push.py --id ID    one log
    py tools/DataCenter/cloud_push.py --force    all of them again

The local Data Center (data_center.py) calls push() after each log it takes in, so logs reach the cloud by
themselves. Off until both are set: dash/config.yaml `data_center.cloud_url` (the site's address) and the upload
token in dash/.datacenter_token (in the repo, like the relay's dash/.cloud_token, so every laptop that pulls can
upload; the same value as the Worker's UPLOAD_TOKEN secret).
What was sent is kept in store/cloud_sent.json (site -> id -> the row's 'uploaded' stamp), so nothing goes twice.
"""
from __future__ import annotations

import argparse
import json
import logging
import socket
import ssl
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
STORE = HERE / "store"
INDEX = STORE / "index.json"
SENT = STORE / "cloud_sent.json"
sys.path.insert(0, str(REPO))
import whilx_paths as wp  # noqa: E402
SW = wp.SW
TOKEN = SW / "dash" / ".datacenter_token"   # ships with the repo, like the relay's dash/.cloud_token
FILES = ("log.xlsx", "log.xlsm", "log.csv", "view.html")
LOG = logging.getLogger("cloud_push")
UA = "whilx-datacenter-client/1.0"   # Cloudflare blocks Python's default user agent (error 1010)
_lock = threading.Lock()
try:  # certifi, as dash/cloud_bridge: the Windows store fails Cloudflare's chain with "certificate has expired"
    import certifi
    SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:  # pragma: no cover
    SSL_CTX = ssl.create_default_context()


def settings():
    """(url, token), either empty when the cloud copy is off."""
    url = ""
    try:
        import yaml
        cfg = yaml.safe_load((SW / "dash" / "config.yaml").read_text(encoding="utf-8")) or {}
        url = str((cfg.get("data_center") or {}).get("cloud_url") or "").strip().rstrip("/")
    except Exception:  # noqa: BLE001
        pass
    tok = TOKEN.read_text(encoding="utf-8").strip() if TOKEN.is_file() else ""
    return url, tok


def _load(p, empty):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty


def _send(url, token, method, data, ctype, timeout):
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": ctype, "Authorization": f"Bearer {token}", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as r:
        return r.status == 200


def get(url, token, timeout=60.0):
    """GET with the laptop's token -> the body."""
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as r:
        return r.read()


def _t_of(start, t):
    """The time of day a run began: the log's start + the run's own t [s]."""
    try:
        h, m, s = (int(x) for x in str(start).split(":")[:3])
        x = int(round(h * 3600 + m * 60 + s + float(t or 0))) % 86400
        return f"{x // 3600:02d}:{x // 60 % 60:02d}:{x % 60:02d}"
    except (TypeError, ValueError):
        return ""


def runs_of(rec):
    """Every inflate and deflate of a record that has its curve: the online Data Center's runs table (a system's
    "similar runs": which runs went through a given pressure range, and how long that part took). The site's
    upload page builds the same rows (site/js/upload.js runsOf)."""
    out = []
    tire = ((rec.get("notes") or {}).get("tire") or "").strip()
    for u in rec.get("units") or []:
        for kind in ("inflate", "deflate"):
            for q in (u.get(kind) or {}).get("runs") or []:
                c = q.get("curve")
                if not c or len(c) < 2 or q.get("n") is None:
                    continue
                out.append(dict(unit=u["id"], n=q["n"], system=u.get("perf_system") or "", kind=kind,
                                date=rec.get("date") or "", at=_t_of(rec.get("start"), q.get("t")), tire=tire[:60],
                                tire_l=u.get("tire_l"), p0=q.get("p0"), p1=q.get("p1"), temp=q.get("T0"), temp1=q.get("T1"),
                                flow=q.get("flow"), rate=q.get("rate"), curve=c))
    return out


def push(lid, url=None, token=None, timeout=120.0, record_only=False):
    """Send one stored log: each file raw (PUT /api/ingest/<id>/<name>, the Worker streams it into R2), then the
    index row, the file sizes and its runs (POST /api/ingest). True when the cloud took all of it.
    record_only: the record and the row only (a remade record; the log and its page are there already)."""
    if url is None or token is None:
        url, token = settings()
    if not url or not token:
        return False
    row = _load(INDEX, {"logs": {}})["logs"].get(lid)
    d = STORE / lid
    if not row or not (d / "record.json").is_file():
        LOG.info("[cloud] %s: not in the store", lid)
        return False
    sizes = {}
    try:
        for n in (() if record_only else FILES) + ("record.json",):
            if (d / n).is_file():
                data = (d / n).read_bytes()
                if not _send(f"{url}/api/ingest/{lid}/{n}", token, "PUT", data, "application/octet-stream", timeout):
                    return False
                sizes[n] = len(data)
        rec = json.loads((d / "record.json").read_text(encoding="utf-8"))
        body = json.dumps({"id": lid, "row": row, "files": sizes, "runs": runs_of(rec), "by": socket.gethostname()}).encode()
        ok = _send(f"{url}/api/ingest", token, "POST", body, "application/json", timeout)
    except (urllib.error.URLError, OSError) as e:
        LOG.info("[cloud] %s: not sent (%s)", lid, e)
        return False
    if ok:
        with _lock:
            sent = _load(SENT, {})
            sent.setdefault(url, {})[lid] = row.get("uploaded")   # per site: a test copy never counts for the live one
            SENT.write_text(json.dumps(sent, indent=0), encoding="utf-8")
    return ok


# ============================================================================ reports
REPORTS = HERE / "reports"     # reports/<id>/page.html + report.json (tools/Reports/*.py)


def push_report(rid, url=None, token=None, timeout=120.0):
    """Send one report: its page raw (PUT /api/ingest-report/<id>), its row in the X-Report header. True when taken."""
    if url is None or token is None:
        url, token = settings()
    if not url or not token:
        LOG.info("[cloud] report %s: the cloud copy is off (no cloud_url or token)", rid)
        return False
    d = REPORTS / rid
    if not (d / "page.html").is_file() or not (d / "report.json").is_file():
        LOG.info("[cloud] report %s: not in %s", rid, REPORTS)
        return False
    meta = json.loads((d / "report.json").read_text(encoding="utf-8"))
    req = urllib.request.Request(f"{url}/api/ingest-report/{rid}", data=(d / "page.html").read_bytes(), method="PUT",
                                 headers={"Content-Type": "text/html; charset=utf-8", "Authorization": f"Bearer {token}",
                                          "User-Agent": UA, "X-Report": urllib.parse.quote(json.dumps(meta, ensure_ascii=False))})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError) as e:
        LOG.info("[cloud] report %s: not sent (%s)", rid, e)
        return False


# ============================================================================ tire shapes and performance maps
# Kept in the Data Center; the software pulls the new ones at every start (Whilx_Software dash/dc_pull.py).
BLOBS_SENT = STORE / "cloud_blobs_sent.json"     # per site: {key: "mtime size"} as last sent


def blobs():
    """{key: file}: the tire shapes library and the performance maps, as the online Data Center keeps them."""
    out = {f"shapes/{f.name}": f for f in sorted((wp.DC / "tools" / "TireShape" / "shapes").glob("*.json"))}
    rates = wp.DC / "tools" / "Perf" / "rates.json"
    if rates.is_file():
        out["perf/rates.json"] = rates
    return out


def push_blobs(url=None, token=None, timeout=60.0, force=False):
    """Every shape / the maps changed since last sent to this site (PUT /api/blob/<key>), and the shapes deleted here
    taken off it (DELETE). -> (sent, failed)."""
    if url is None or token is None:
        url, token = settings()
    if not url or not token:
        return 0, 0
    with _lock:
        allsent = _load(BLOBS_SENT, {})
    sent, now, ok_n, bad = allsent.get(url, {}), {}, 0, 0
    for key, f in blobs().items():
        st = f.stat()
        now[key] = stamp = f"{st.st_mtime:.0f} {st.st_size}"
        if not force and sent.get(key) == stamp:
            continue
        try:
            if _send(f"{url}/api/blob/{key}", token, "PUT", f.read_bytes(), "application/json", timeout):
                ok_n += 1
                continue
        except (urllib.error.URLError, OSError) as e:
            LOG.info("[cloud] %s: not sent (%s)", key, e)
        bad += 1
        now.pop(key)                                  # not there yet: try again next time
    for key in set(sent) - set(blobs()):
        try:
            if not _send(f"{url}/api/blob/{key}", token, "DELETE", None, "application/json", timeout):
                now[key] = sent[key]
        except (urllib.error.URLError, OSError):
            now[key] = sent[key]
    with _lock:
        allsent = _load(BLOBS_SENT, {})
        allsent[url] = now
        STORE.mkdir(parents=True, exist_ok=True)
        BLOBS_SENT.write_text(json.dumps(allsent, indent=0), encoding="utf-8")
    return ok_n, bad


def push_blobs_later():
    """push_blobs() in the background (after a shape is saved, after the maps are rebuilt)."""
    if all(settings()):
        threading.Thread(target=push_blobs, daemon=True, name="cloud-blobs").start()


def push_later(lid):
    """push() in the background (the Data Center's upload thread never waits for the cloud)."""
    if all(settings()):
        threading.Thread(target=push, args=(lid,), daemon=True, name=f"cloud-{lid}").start()


def todo(force=False, url=None):
    """Stored logs this site (default: config.yaml cloud_url) doesn't have as they are now."""
    url = (url or settings()[0]).rstrip("/")
    sent = {} if force else _load(SENT, {}).get(url, {})
    return [lid for lid, row in _load(INDEX, {"logs": {}})["logs"].items() if sent.get(lid) != row.get("uploaded")]


def main():
    ap = argparse.ArgumentParser(description="Send the local Data Center's logs to the online Data Center.")
    ap.add_argument("--id", help="one log id")
    ap.add_argument("--force", action="store_true", help="send every log again")
    ap.add_argument("--record-only", action="store_true", help="the records, rows and runs only (not the logs and pages)")
    ap.add_argument("--url", help="the site (else config.yaml data_center.cloud_url)")
    ap.add_argument("--token", help="the upload token (else dash/.datacenter_token)")
    a = ap.parse_args()
    url, tok = settings()
    url, tok = (a.url or url).rstrip("/"), a.token or tok
    if not url or not tok:
        sys.exit("Off: set dash/config.yaml data_center.cloud_url and the token in dash/.datacenter_token")
    ids = [a.id] if a.id else todo(a.force, url)
    print(f"{len(ids)} log(s) to send to {url}")
    bad = 0
    for i, lid in enumerate(ids, 1):
        ok = push(lid, url, tok, record_only=a.record_only)
        bad += not ok
        print(f"[{i}/{len(ids)}] {'ok' if ok else 'FAILED'} {lid}", flush=True)
    print(f"Done: {len(ids) - bad} sent, {bad} failed")
    if not a.id:
        n, b = push_blobs(url, tok, force=a.force)
        print(f"Tire shapes and maps: {n} sent, {b} failed")
        bad += b
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
