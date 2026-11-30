"""Opens the System Architecture Reference page so Save writes straight into its own HTML file.

A browser can't write a file on disk by itself, so this tiny local server (this computer only,
127.0.0.1) shows the page and does the writing: the page sends the new version, the server checks the
file still holds the version the page opened (so a save from another window is never overwritten),
then replaces the file. The first save of each day also copies the file to 'old versions'.

Started by 'Open System Architecture Reference.bat'. Keep its window open while you edit.
"""
import datetime, json, os, re, shutil, sys, threading, time, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
PAGE = HERE / (ARGS[0] if ARGS else "System Architecture Reference.html")
NO_BROWSER = "--no-browser" in sys.argv
PORTS = range(5091, 5100)
LOCK = threading.Lock()
STATE_RE = re.compile(r'<script type="application/json" id="sar-state">(.*?)</script>', re.S)


def last_commit(text):
    m = STATE_RE.search(text)
    if not m:
        return None
    try:
        c = json.loads(m.group(1))["commits"][-1]
        return {"id": c["id"], "by": c.get("by"), "at": c.get("at")}
    except Exception:
        return None


class Server(ThreadingHTTPServer):
    # Windows: SO_REUSEADDR lets a second helper bind a port another one already holds (two pages on 5091, the
    # browser reaching either). Off, so a taken port fails and the next one is tried. Seen 29.11.
    allow_reuse_address = False


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text") else ""))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/sar/ping":
            return self.send(200, {"ok": True, "file": PAGE.name})
        if path in ("/", "/" + PAGE.name.replace(" ", "%20")):
            return self.send(200, PAGE.read_bytes(), "text/html")
        self.send(404, {"error": "not found"})

    def do_POST(self):
        if self.path.split("?")[0] != "/sar/save":
            return self.send(404, {"error": "not found"})
        try:
            n = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(n).decode("utf-8")
            if "X-SAR-Base" in self.headers:   # since 30.11: the page as it is, its base in a header (as the Data Center takes it)
                from urllib.parse import unquote
                base, html = unquote(self.headers["X-SAR-Base"]), raw
            else:                              # a tab still on the older page code
                body = json.loads(raw)
                base, html = body["base"], body["html"]
        except Exception:
            return self.send(400, {"error": "bad request"})
        if not html.startswith("<!doctype html>") or not last_commit(html):
            return self.send(400, {"error": "that is not this page"})
        with LOCK:
            now = last_commit(PAGE.read_text(encoding="utf-8"))
            if not now or now["id"] != base:
                return self.send(409, {"error": "changed", "last": now})
            day = datetime.date.today().isoformat()
            bdir = PAGE.parent / "old versions"
            bdir.mkdir(exist_ok=True)
            daily = bdir / f"{PAGE.stem} {day} (before the first save).html"
            if not daily.exists():
                shutil.copy2(PAGE, daily)
            tmp = PAGE.with_suffix(".saving")
            tmp.write_text(html, encoding="utf-8")
            os.replace(tmp, PAGE)
        print(f"  {time.strftime('%H:%M:%S')}  saved ({len(html) // 1024} KB)")
        self.send(200, {"ok": True, "file": PAGE.name})


def running(port):
    try:
        with urlopen(f"http://127.0.0.1:{port}/sar/ping", timeout=0.6) as r:
            return json.loads(r.read()).get("file") == PAGE.name
    except Exception:
        return False


def main():
    if not PAGE.exists():
        sys.exit(f"Not found: {PAGE}")
    for port in PORTS:
        if running(port):
            print(f"Already open on http://127.0.0.1:{port}/ - showing it.")
            if not NO_BROWSER:
                webbrowser.open(f"http://127.0.0.1:{port}/")
            return
    for port in PORTS:
        try:
            srv = Server(("127.0.0.1", port), H)
            break
        except OSError:
            continue
    else:
        sys.exit("No free port between 5091 and 5099.")
    url = f"http://127.0.0.1:{port}/"
    print(f"\n  System Architecture Reference: {url}")
    print(f"  Saves go into: {PAGE}")
    print("  Keep this window open while you edit. Close it when you are done.\n")
    if not NO_BROWSER:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
