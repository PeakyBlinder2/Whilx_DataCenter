"""System Architecture Reference: check the deck + workbook against the HTML, and build a new version.

    py sar.py check                  what changed in the deck and the workbook since the HTML's last import
    py sar.py build                  write the new version (old one copied to 'old versions/' first)
    py sar.py build --project ID     one project (default polaris); --all = every project in projects.json
    py sar.py new ID --title "..." [--name "..."] [--system "..."] [--copy ID]
                                     a new project: Projects/<ID>/ with its page and launcher
    py sar.py template               write Whilx_SRS_Template.xlsx (the Polaris SRS layout, data cleared)

A project kept in the Data Center ("cloud": true in projects.json, or made on the site) is pulled from it, merged
with the deck and its SRS, and pushed back; the laptop copy is a view-only backup. --local skips the cloud;
--push-first uploads a project's laptop page to the Data Center the first time (Yuval's go: the pages are
confidential). --all also builds every project made on the site, and pushes the blank page "New project" copies.
    py sar.py build --prefer source  on a clash (changed in the workbook AND on the page) take the workbook
    py sar.py build --new            start over from the files (drops the page's history; only if asked)
    options: --html PATH --deck PATH --xlsx PATH

The HTML is the living copy: the team edits it and every save is a commit inside it. An import never
throws that away. It is a three-way merge per value: base (what the last import brought) / source (the
files now) / page (the HTML now). Changed only in the files: taken. Changed only on the page: kept.
Changed in both, differently: a clash, kept as on the page unless --prefer source, and listed.
The import itself is saved as one commit by "Import", so the page's history marks what it brought.
"""
import argparse, base64, os, datetime, hashlib, html as htmllib, json, re, shutil, sys, tempfile, zipfile
from pathlib import Path

import openpyxl

sys.stdout.reconfigure(encoding="utf-8")
TOOL = Path(__file__).parent
sys.path.insert(0, str(TOOL))
import layout  # noqa: E402

# SAR_FOLDER: a scratch copy of the folder, for tests (a build writes pages, launchers and Projects\ there)
FOLDER = Path(os.environ.get("SAR_FOLDER") or r"C:\Yuval\Me\Projects\Whilx\Live Work\System Project\System Architecture")
DECK = FOLDER / "System Architecture Reference.pptx"      # the shared template deck: every project's pages
SRS_TEMPLATE = FOLDER / "Whilx_SRS_Template.xlsx"           # a project with no SRS of its own reads this
PROJECTS_FILE = TOOL / "projects.json"                      # the laptop's projects; the Data Center adds its own
SW = Path(os.environ.get("WHILX_SOFTWARE") or TOOL.parents[2] / "Whilx_Software")  # cloud address + token (cloud_push.py)
UA = "whilx-datacenter-client/1.0"                          # Cloudflare blocks Python's default user agent
try:  # certifi, as cloud_push.py: the Windows store fails Cloudflare's chain with "certificate has expired"
    import ssl
    import certifi
    SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    SSL_CTX = None


def cloud_settings(a):
    """(url, token) of the online Data Center; ("", "") when not set up on this laptop."""
    url = a.cloud_url or ""
    if not url:
        try:
            import yaml
            cfg = yaml.safe_load((SW / "dash" / "config.yaml").read_text(encoding="utf-8")) or {}
            url = str((cfg.get("data_center") or {}).get("cloud_url") or "")
        except Exception:  # noqa: BLE001
            pass
    tf = SW / "dash" / ".datacenter_token"
    tok = a.token or (tf.read_text(encoding="utf-8").strip() if tf.is_file() else "")
    return url.strip().rstrip("/"), tok


def cloud(url, tok, method, path, body=None, headers=None):
    """(status, headers, body bytes)."""
    import urllib.error
    import urllib.request
    h = {"Authorization": f"Bearer {tok}", "User-Agent": UA} | (headers or {})
    req = urllib.request.Request(url + path, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=60, context=SSL_CTX) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def q(x):
    from urllib.parse import quote
    return quote(str(x or ""), safe="")
TEMPLATE = TOOL / "template.html"
TOOL_VERSION = 2

RESET = (':root{color-scheme:light;padding-top:env(safe-area-inset-top,0px);'
         'padding-bottom:env(safe-area-inset-bottom,0px)}'
         'body{margin:0;font:14px/1.4 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}'
         'img{max-width:100%}[hidden]{display:none!important}')
HEAD = ('<!doctype html><html><head><meta charset=utf8>'
        '<meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover">'
        '<style>' + RESET + '</style></head><body>')
TAIL = '</body></html>'

PEOPLE = ["Roi", "GuyR", "GuyDa", "Yuval", "Omry", "Ofek", "Alejandro", "Alon"]
DEFINED_BY = ["Customer", "Internal", "TBD"]
IMPORTANCE = ["Critical", "High", "Medium", "Low"]
VERIFICATION = ["Analysis", "Internal bench", "Customer test"]
STATUS = ["Approved", "Assumption", "Open"]
DONE = ["Yes", "No"]
OQ_STATUS = ["Open", "In progress", "Answered", "Resolved"]   # Resolved: the sheet's word since 26.11
YN = ["Y", "N"]
ROW_KEY_COLS = {"bench": (0, 2)}   # bench: test + speed (kmh);           # every other table: column 0 names the row


def tmp_copy(p):
    d = Path(tempfile.mkdtemp(prefix="sar_"))
    q = d / ("src" + p.suffix)
    shutil.copy2(p, q)
    return q


def mtime(p):
    return datetime.datetime.fromtimestamp(p.stat().st_mtime).strftime("%d/%m/%Y %H:%M")


def norm(x):
    return None if x is None or x == "" else str(x)


# ================================================================ deck: icons + snapshot
def icons(deck):
    z = zipfile.ZipFile(deck)
    out = {}
    for name, i in {"edit": 1, "branch": 2, "files": 3, "no": 5, "yes": 6, "home": 7, "table": 8}.items():
        s = z.read(f"ppt/media/image{i}.svg").decode("utf8")
        s = re.sub(r'<\?xml[^>]*>', '', s)
        s = re.sub(r'\s(width|height)="[^"]*"', '', s, count=2)
        s = re.sub(r'fill="#[0-9A-Fa-f]{6}"', 'fill="currentColor"', s)
        s = re.sub(r'stroke="#[0-9A-Fa-f]{6}"', 'stroke="currentColor"', s)
        if 'fill="currentColor"' not in s and 'stroke="currentColor"' not in s:
            s = s.replace("<svg ", '<svg fill="currentColor" ', 1)
        out[name] = s.replace("<svg ", '<svg aria-hidden="true" focusable="false" ', 1).strip()
    out["logo"] = "data:image/png;base64," + base64.b64encode(z.read("ppt/media/image4.png")).decode()
    return out


def _texts(xml):
    return [htmllib.unescape(t) for t in (''.join(re.findall(r'<a:t>([^<]*)</a:t>', p)).strip()
                        for p in re.findall(r'<a:p>.*?</a:p>', xml, re.S)) if t]


def deck_snapshot(deck):
    """Slides (by PowerPoint's slide id), their shapes' text and click links, and the comments."""
    z = zipfile.ZipFile(deck)
    names = z.namelist()
    rel = lambda path: dict((a, (b, c)) for a, b, c in re.findall(
        r'Id="(\w+)" Type="[^"]*/(\w+)" Target="([^"]+)"', z.read(path).decode("utf8")))
    authors = {}
    if "ppt/authors.xml" in names:
        authors = dict(re.findall(r'<p188:author id="([^"]+)" name="([^"]*)"', z.read("ppt/authors.xml").decode("utf8")))
    prels = rel("ppt/_rels/presentation.xml.rels")
    order = re.findall(r'<p:sldId id="(\d+)" r:id="(\w+)"', z.read("ppt/presentation.xml").decode("utf8"))
    file_to_sid = {prels[r][1].split("/")[-1]: sid for sid, r in order}
    slides = []
    for n, (sid, r) in enumerate(order, 1):
        f = prels[r][1].split("/")[-1]
        xml = z.read("ppt/slides/" + f).decode("utf8")
        rels = rel(f"ppt/slides/_rels/{f}.rels")
        shapes, title = {}, ""
        for m in re.finditer(r'<p:(sp|pic|cxnSp|graphicFrame)>.*?</p:\1>', xml, re.S):
            b = m.group(0)
            idm = re.search(r'<p:cNvPr id="(\d+)" name="([^"]*)"', b)
            if not idm:
                continue
            link = None
            h = re.search(r'<a:hlinkClick r:id="(\w*)"(?: action="([^"]*)")?', b)
            if h:
                tgt = rels.get(h.group(1), (None, ""))[1].split("/")[-1]
                link = ("slide " + file_to_sid[tgt]) if tgt in file_to_sid else (h.group(2) or tgt or "link")
            shapes[idm.group(1)] = {"name": idm.group(2), "texts": _texts(b), "link": link}
            if idm.group(2).startswith("Title") and _texts(b):
                title = _texts(b)[0]
        comments = []
        for typ, tgt in rels.values():
            if typ != "comments":
                continue
            cx = z.read("ppt/comments/" + tgt.split("/")[-1]).decode("utf8")
            for c in re.findall(r'<p188:cm .*?</p188:cm>', cx, re.S):
                head = c.split("<p188:txBody>")[0]
                anc = re.search(r'<ac:(?:spMk|picMk|grpSpMk|cxnSpMk) id="(\d+)"', head)
                body = re.search(r'<p188:txBody>.*?</p188:txBody>', c, re.S)
                replies = [{"by": authors.get(re.search(r'authorId="([^"]+)"', rp).group(1), "?"),
                            "text": " ".join(_texts(rp))}
                           for rp in re.findall(r'<p188:reply .*?</p188:reply>', c, re.S)]
                comments.append({
                    "id": re.search(r'<p188:cm id="([^"]+)"', c).group(1),
                    "at": re.search(r'created="([^"]+)"', c).group(1)[:16],
                    "by": authors.get(re.search(r'authorId="([^"]+)"', c).group(1), "?"),
                    "on": anc.group(1) if anc else None,
                    "text": " ".join(_texts(body.group(0))) if body else "",
                    "done": 'status="resolved"' in head,
                    "replies": replies})
        slides.append({"sid": sid, "n": n, "title": title, "shapes": shapes, "comments": comments})
    return {"slides": slides}


def deck_report(old, new):
    out = []
    if not old:
        out.append("No deck snapshot in the HTML yet (built before the update tool): every comment shows as new.")
        old = {"slides": []}
    os_ = {s["sid"]: s for s in old["slides"]}
    ns_ = {s["sid"]: s for s in new["slides"]}
    for sid in os_:
        if sid not in ns_:
            out.append(f"- Slide removed: \"{os_[sid]['title']}\" (was slide {os_[sid]['n']})")
    for s in new["slides"]:
        o = os_.get(s["sid"])
        lines = []
        if not o:
            lines.append(f"NEW slide {s['n']} \"{s['title']}\": " + "; ".join(
                f"{v['name']}: {' / '.join(v['texts'])}" + (f" [click -> {v['link']}]" if v["link"] else "")
                for v in s["shapes"].values() if v["texts"] or v["link"]))
            o = {"shapes": {}, "comments": [], "n": s["n"], "title": s["title"]}
        else:
            if o["n"] != s["n"]:
                lines.append(f"moved from slide {o['n']} to {s['n']}")
            for shid, v in s["shapes"].items():
                ov = o["shapes"].get(shid)
                if not ov:
                    if v["texts"] or v["link"]:
                        lines.append(f"new shape {v['name']}: {' / '.join(v['texts'])}" + (f" [click -> {v['link']}]" if v["link"] else ""))
                    else:
                        lines.append(f"new shape {v['name']} (picture or empty box)")
                    continue
                added = [t for t in v["texts"] if t not in ov["texts"]]
                gone = [t for t in ov["texts"] if t not in v["texts"]]
                if added or gone:
                    lines.append(f"{v['name']}: " + "; ".join([f"+ \"{t}\"" for t in added] + [f"- \"{t}\"" for t in gone]))
                if v["link"] != ov["link"]:
                    lines.append(f"{v['name']}: click {ov['link']} -> {v['link']}")
            for shid, ov in o["shapes"].items():
                if shid not in s["shapes"] and (ov["texts"] or ov["link"]):
                    lines.append(f"shape removed {ov['name']}: {' / '.join(ov['texts'])}")
        oc = {c["id"]: c for c in o["comments"]}
        for c in s["comments"]:
            sh = s["shapes"].get(c["on"] or "")
            anchor = (sh["name"] + (f" ({sh['texts'][0]})" if sh["texts"] else "")) if sh else "the slide"
            prev = oc.get(c["id"])
            if not prev:
                lines.append(f"NEW COMMENT ({c['by']}, {c['at']}) on {anchor}: \"{c['text']}\"" + (" [resolved]" if c["done"] else ""))
            elif prev["text"] != c["text"]:
                lines.append(f"COMMENT EDITED on {anchor}: \"{prev['text']}\" -> \"{c['text']}\"")
            elif c["done"] and not prev["done"]:
                lines.append(f"comment resolved on {anchor}: \"{c['text']}\"")
            for r in c["replies"]:
                if not prev or r not in prev["replies"]:
                    lines.append(f"  reply ({r['by']}) on \"{c['text'][:40]}\": \"{r['text']}\"")
        for cid, c in oc.items():
            if cid not in {x["id"] for x in s["comments"]}:
                lines.append(f"comment deleted: \"{c['text']}\"")
        if lines:
            out.append(f"Slide {s['n']} \"{s['title']}\":")
            out += ["  - " + l for l in lines]
    return out


# ================================================================ workbook -> tables
def fmt(v):
    if v is None:
        return ""
    if isinstance(v, datetime.datetime):
        # The sheet reads dates month-first; the team types day-first. Show what was typed.
        return f"{v.month:02d}/{v.day:02d}/{v.year % 100:02d}"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def sheet_rows(ws):
    rows = [[fmt(c) for c in r] for r in ws.iter_rows(values_only=True)]
    return [r for r in rows if any(r)]


def col(h, t="text", opts=None, wide=False):
    d = {"h": h, "type": t}
    if opts:
        d["opts"] = opts
    if wide:
        d["wide"] = True
    return d


REQ_COLS = [col("REQ-ID"), col("Requirement", wide=True), col("KPI", wide=True),
            col("Defined By", "select", DEFINED_BY), col("Derived From"),
            col("Owner", "select", PEOPLE), col("Importance", "select", IMPORTANCE),
            col("Verification", "select", VERIFICATION), col("Status", "select", STATUS),
            col("Done", "select", DONE)]
KNOWN_SHEETS = {"Cover", "TESTPLAN", "1. Platform", "2. Customer Reqs", "3.1 Mechanical", "3.2 Pneumatic",
                "3.3 Electrical", "3.4 Sw & Control", "3.5 Safety", "4. Bench Tests", "5. Open Questions",
                "4. Bench Tests - Hide",  # the old Bench Tests layout, left out on purpose (Yuval, 26.11)
                "6. Tested Performance"}


def load_projects():
    return json.loads(PROJECTS_FILE.read_text(encoding="utf8"))


def project_paths(pid, P):
    d = FOLDER / P.get("dir", "")
    return d / P["html"], d / P["xlsx"]


def make_srs_template(src, out):
    """The Whilx SRS template: the Polaris workbook's tabs, headers, intros and parameter names, data cleared."""
    wb = openpyxl.load_workbook(src)
    for name in ("TESTPLAN", "4. Bench Tests - Hide"):
        if name in wb.sheetnames:
            del wb[name]
    heads = {"REQ-ID", "Parameter", "Test", "#", "Vehicle Model", "Config"}

    def clear(row, keep=()):
        for c in row:
            if c.column - 1 not in keep and not isinstance(c, openpyxl.cell.cell.MergedCell):
                c.value = None
                c.hyperlink = None        # else openpyxl writes the link back as the cell's text

    def first(r):
        return str(r[0].value or "").strip()
    for ws in wb.worksheets:
        if ws.title == "Cover":
            for r in ws.iter_rows():
                if first(r).startswith("Progress summary"):
                    break
                if r[0].row > 1 and first(r) not in ("Document", "Confidential"):
                    clear(r, keep=(0,))
            continue
        if ws.title == "3.5 Safety":      # Whilx's own safety requirements: kept as the template's
            continue
        seen = False
        for r in ws.iter_rows():
            f = first(r)
            if f in heads or f.startswith("Hardware supplied"):
                seen = True
                continue
            if not seen:
                continue                  # title and note lines above the first header
            if ws.title == "2. Customer Reqs":
                clear(r, keep=(0, 2))     # parameter + unit
            elif ws.title == "3.3 Electrical" and f.startswith("#PWR"):
                clear(r, keep=(0, 1))     # the power parameters
            else:
                clear(r)
    wb.save(out)


def slug(s):
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")[:28] or "row"


def build_tables(xlsx, v):
    wb = openpyxl.load_workbook(xlsx, data_only=True)
    tdef, order = {}, []

    def add(tid, sheet, title, cols, rows, intro="", note=""):
        rids, used = [], set()
        for r in rows:
            r = (r + [""] * len(cols))[:len(cols)]
            key = " ".join(r[c] for c in ROW_KEY_COLS.get(tid, (0,)))
            rid = "k_" + slug(key)
            while rid in used:
                rid += "_"
            used.add(rid)
            rids.append(rid)
            for c, val in enumerate(r):
                if val:
                    v[f"cell.{tid}.{rid}.{c}"] = val
        v[f"tbl.{tid}.rows"] = ",".join(rids)
        tdef[tid] = {"title": title, "sheet": sheet, "cols": cols, "intro": intro, "note": note}
        order.append(tid)

    r = sheet_rows(wb["Cover"])
    facts = []
    for row in r[1:]:
        if row[0] == "Progress summary (auto-calculated)":
            break
        facts.append([row[0], row[1]])
    add("cover", "Cover", "Cover", [col("Field"), col("Value", wide=True)], facts, intro=r[0][0])

    r = sheet_rows(wb["1. Platform"])
    hw_at = next(i for i, x in enumerate(r) if x[0].startswith("Hardware supplied"))
    add("platform", "1. Platform", "1. Platform (SoW)",
        [col("Vehicle Model"), col("Tire Front"), col("Tire Rear"), col("Wheel Front"),
         col("Wheel Rear"), col("Bolt Pattern")], [x[:6] for x in r[2:hw_at]], intro=r[0][0])
    hw_rows = [x for x in r[hw_at + 2:] if not x[0].startswith("⚠")]
    note = next((x[0] for x in r[hw_at + 2:] if x[0].startswith("⚠")), "")
    add("hw", "1. Platform", "1. Platform (supplied)",
        [col("Config"), col("Tire"), col("Wheel"), col("Qty"), col("Vehicle / Position"),
         col("Source", wide=True), col("Name"), col("CAD", "select", YN),
         col("Dyno Comp", "select", YN), col("Volume (L)"), col("Bolt Pattern")],
        [x[:6] for x in hw_rows], intro=r[hw_at][0],
        note=(note + "  " if note else "") + "The last five columns exist only on the page: "
        "they hold the Tire cards of the Engineering page.")

    r = sheet_rows(wb["2. Customer Reqs"])
    hdr = next(i for i, x in enumerate(r) if x[0] == "Parameter")
    add("cust", "2. Customer Reqs", "2. Customer Reqs",
        [col("Parameter"), col("Value", wide=True), col("Unit"), col("Notes", wide=True),
         col("SoW Reference"), col("Status", "select", STATUS)],
        [x[:6] for x in r[hdr + 1:]], intro=r[0][0], note=" ".join(x[0] for x in r[1:hdr]))

    for tid, sheet in (("mech", "3.1 Mechanical"), ("pneu", "3.2 Pneumatic"),
                       ("elec", "3.3 Electrical"), ("sw", "3.4 Sw & Control")):
        r = sheet_rows(wb[sheet])
        add(tid, sheet, sheet, REQ_COLS, [x[:10] for x in r[2:]], intro=r[0][0])

    # 3.5 Safety (new 26.11): the requirement columns plus an Explanation column; empty SF rows left out.
    r = sheet_rows(wb["3.5 Safety"])
    h = next(i for i, x in enumerate(r) if x[0] == "REQ-ID")
    add("safety", "3.5 Safety", "3.5 Safety",
        REQ_COLS[:2] + [col("Explanation", wide=True)] + REQ_COLS[2:],
        [x[:11] for x in r[h + 1:] if x[1]], intro=r[0][0] if h else "")

    # 4. Bench Tests, new layout 26.11: wheel configs on top, then the test table (Load before Speed, km/h).
    # The side cells (Amp / Minutes / Ah, columns 8-11) are the sheet's energy calculation: not imported.
    r = sheet_rows(wb["4. Bench Tests"])
    t_at = next(i for i, x in enumerate(r) if x[0] == "Test")
    add("bench_cfg", "4. Bench Tests", "4. Bench Tests (wheel configs)",
        [col("Config"), col("Wheel type", wide=True), col("Tire"), col("Wheel"), col("Qty"),
         col("Vehicle"), col("Max load (lbs - kN)"), col("Source")],
        [x[:8] for x in r[1:t_at] if x[0]])
    add("bench", "4. Bench Tests", "4. Bench Tests",
        [col("Test"), col("Load (kN)"), col("Speed (kmh)"), col("Command", wide=True),
         col("Expected Output", wide=True), col("Pass Criterion", wide=True), col("Reps"),
         col("Configuration"), col("Duration per rep [min]"), col("Duration total [min]")],
        [x[:10] for x in r[t_at + 1:] if x[0]])

    r = sheet_rows(wb["5. Open Questions"])
    # 26.11 layout (seen 29.11): Based On + RnD Offer added, Date Asked / Target Date gone. Columns 8-9 have no
    # heading in the sheet (links): not imported.
    add("oq", "5. Open Questions", "5. Open Questions",
        [col("#"), col("Question", wide=True), col("Based On", wide=True), col("RnD Offer", wide=True),
         col("Blocking"), col("Owner", "select", PEOPLE), col("Status", "select", OQ_STATUS),
         col("Date Answered")], [x[:8] for x in r[2:]], intro=r[0][0])

    r = sheet_rows(wb["6. Tested Performance"])
    add("tp", "6. Tested Performance", "6. Tested Performance",
        [col("REQ-ID"), col("Date"), col("What was tested", wide=True),
         col("Result summary", wide=True), col("Link to logs", wide=True)],
        [x[:5] for x in r[2:]], intro=r[0][0])
    sheets = wb.sheetnames
    return tdef, order, sheets


BROKEN = []   # (field id, label, why): layout bindings whose workbook row is gone (filled by import_state)
UNBOUND = []  # (field id, label): bindings to a row this project's SRS doesn't have (never had): own value


def cell_key(v, tid, first, c):
    for rid in v[f"tbl.{tid}.rows"].split(","):
        if v.get(f"cell.{tid}.{rid}.0", "").strip().lower() == first.lower():
            return f"cell.{tid}.{rid}.{c}"
    raise KeyError(f"layout binds to {tid} row {first!r}, which the workbook no longer has")


# ================================================================ import state from the files
def import_state(deck, xlsx, seed, old_fdef=None):
    v = {}
    tdef, order, sheets = build_tables(xlsx, v)
    fdef, secs, pages = {}, {}, {}

    def F(fid, label, t="text", opts=None, bind=None):
        value = seed.get(fid, "")
        d = {"type": t}
        if opts:
            d["opts"] = opts
        if bind:
            try:
                d["bind"] = cell_key(v, *bind)
            except KeyError as e:  # no such row: report it, keep the field unbound
                # Only a row that was bound before is "broken" (it is gone from the workbook). A project
                # whose SRS never had the row (a new project) keeps the line as its own value.
                if old_fdef is None or "bind" in (old_fdef.get(fid) or {}):
                    BROKEN.append((fid, label, e.args[0]))
                else:
                    UNBOUND.append((fid, label))
                bind = None
        fdef[fid] = d
        v[f"f.{fid}.label"] = label
        if t != "tw" and not bind and value:
            v[f"f.{fid}.value"] = value
        return fid

    def SEC(sid, title, items=(), kind="fields", table=None):
        secs[sid] = {"kind": kind} | ({"table": table} if table else {})
        v[f"sec.{sid}.title"] = title
        v[f"sec.{sid}.items"] = ",".join(items)
        return sid

    def LIST(sid, title, entries):
        ids = []
        for i, (label, on) in enumerate(entries, 1):
            iid = f"{sid}_{i}"
            ids.append(iid)
            v[f"li.{iid}.label"] = label
            v[f"li.{iid}.on"] = "yes" if on else "no"
        return SEC(sid, title, ids, kind="list")

    def PAGE(pid, title, cols, nav, table=False):
        v[f"page.{pid}.title"] = title
        for i, (ct, _) in enumerate(cols):
            v[f"col.{pid}.{i}"] = ct
        pages[pid] = {"cols": [s for _, s in cols], "nav": nav, "table": table}

    layout.build_pages(F, SEC, LIST, PAGE, v, seed)
    v.update({k: x for k, x in seed.items() if "." in k})   # full keys: page.home.title, f.<fid>.na
    v = {k: x for k, x in v.items() if norm(x) is not None}
    schema = {"pages": pages, "secs": secs, "fdef": fdef, "tdef": tdef, "tabs": order}
    return v, schema, sheets


# ================================================================ merge
def read_state(html_path):
    h = html_path.read_text(encoding="utf8")
    m = re.search(r'<script type="application/json" id="sar-state">(.*?)</script>', h, re.S)
    if not m:
        raise SystemExit(f"{html_path} is not a System Architecture Reference page (no sar-state).")
    return json.loads(m.group(1))


def base_of(S):
    if "base" in S:
        return dict(S["base"])
    v = dict(S["v"])           # older page: undo every save after the last import
    for c in reversed(S["commits"]):
        if c["by"] == "Import":
            break
        for k, f, t in c["ch"]:
            if f is None:
                v.pop(k, None)
            else:
                v[k] = f
    return v


def row_key(v, t, r):
    return "|".join((v.get(f"cell.{t}.{r}.{c}") or "").strip().lower() for c in ROW_KEY_COLS.get(t, (0,)))


def map_rows(vi, schema_i, vh, base):
    """Import row ids -> the page's row ids, matched by the row's key cells (page rows, then base rows)."""
    ren = {}
    for t in schema_i["tabs"]:
        cand, taken = {}, set()
        for src in (vh, base):
            for r in (src.get(f"tbl.{t}.rows") or "").split(","):
                if r:
                    cand.setdefault(row_key(src, t, r), r)
        known = set(cand.values())
        for ri in (vi.get(f"tbl.{t}.rows") or "").split(","):
            if not ri:
                continue
            k = row_key(vi, t, ri)
            rh = cand.get(k)
            if k.strip("|") and rh and rh not in taken:
                ren[(t, ri)] = rh
                taken.add(rh)
            else:
                new = ri
                while new in known or new in taken:
                    new += "_"
                ren[(t, ri)] = new
                taken.add(new)
    return ren


def rename_import(vi, schema_i, ren):
    out = {}
    for k, x in vi.items():
        m = re.match(r"^cell\.([^.]+)\.([^.]+)\.(\d+)$", k)
        if m:
            k = f"cell.{m[1]}.{ren.get((m[1], m[2]), m[2])}.{m[3]}"
        else:
            m = re.match(r"^tbl\.([^.]+)\.rows$", k)
            if m:
                x = ",".join(ren.get((m[1], r), r) for r in x.split(",") if r)
        out[k] = x
    for d in schema_i["fdef"].values():
        if "bind" in d:
            m = re.match(r"^cell\.([^.]+)\.([^.]+)\.(\d+)$", d["bind"])
            d["bind"] = f"cell.{m[1]}.{ren.get((m[1], m[2]), m[2])}.{m[3]}"
    return out


def merge_list(b, i, h):
    B, I, H = [x for x in (b or "").split(",") if x], [x for x in (i or "").split(",") if x], [x for x in (h or "").split(",") if x]
    if H == B:
        return ",".join(I)
    removed = {x for x in B if x not in I}
    res = [x for x in H if x not in removed]
    for n, x in enumerate(I):
        if x in B or x in res:
            continue
        prev = next((I[j] for j in range(n - 1, -1, -1) if I[j] in res), None)
        res.insert(res.index(prev) + 1 if prev else 0, x)
    return ",".join(res)


def merge(S, vi, schema_i, prefer):
    vh, base = dict(S["v"]), base_of(S)
    ren = map_rows(vi, schema_i, vh, base)
    vi = rename_import(vi, schema_i, ren)
    m, clashes, kept = {}, [], []
    for k in sorted(set(base) | set(vi) | set(vh)):
        b, i, h = norm(base.get(k)), norm(vi.get(k)), norm(vh.get(k))
        if k.endswith(".items") or k.endswith(".rows"):
            x = norm(merge_list(b, i, h))
        elif i == b:
            x = h
            if h != b:
                kept.append((k, b, h))
        elif h == b or h == i:
            x = i
        else:
            x = h if prefer == "html" else i
            clashes.append((k, b, i, h))
        if x is not None:
            m[k] = x
    # a row the workbook dropped but the page edited stays, so the edit is not lost
    for k, b, i, h in clashes:
        c = re.match(r"^cell\.([^.]+)\.([^.]+)\.\d+$", k)
        if c and i is None and prefer == "html":
            rk = f"tbl.{c[1]}.rows"
            rows = [r for r in (m.get(rk) or "").split(",") if r]
            if c[2] not in rows:
                m[rk] = ",".join(rows + [c[2]])
    # drop cells of rows no longer in their table
    live = {t: set((m.get(f"tbl.{t}.rows") or "").split(",")) for t in schema_i["tabs"]}
    for k in list(m):
        c = re.match(r"^cell\.([^.]+)\.([^.]+)\.\d+$", k)
        if c and c[1] in live and c[2] not in live[c[1]]:
            del m[k]
    schema = schema_i
    used = {x for k, s in m.items() if k.endswith(".items") for x in s.split(",")}
    for fid, d in S["schema"]["fdef"].items():          # lines the team added on the page
        if fid not in schema["fdef"] and fid in used:
            schema["fdef"][fid] = d
    ch = [[k, norm(vh.get(k)), norm(m.get(k))] for k in sorted(set(vh) | set(m)) if norm(vh.get(k)) != norm(m.get(k))]
    return m, schema, vi, ch, clashes, kept


def describe_key(k, vs, schema, f=None, t=None):
    """A change in words: 'Sheet · row · column: old -> new'."""
    look = lambda key: next((x[key] for x in vs if x.get(key)), None)
    c = re.match(r"^cell\.([^.]+)\.([^.]+)\.(\d+)$", k)
    if c:
        td = schema["tdef"].get(c[1], {})
        cols = td.get("cols", [])
        head = cols[int(c[3])]["h"] if int(c[3]) < len(cols) else f"col {int(c[3]) + 1}"
        return f"{td.get('sheet', c[1])} · {look(f'cell.{c[1]}.{c[2]}.0') or c[2]} · {head}: {f!r} -> {t!r}"
    r = re.match(r"^tbl\.([^.]+)\.rows$", k)
    if r:
        a, b = (f or "").split(","), (t or "").split(",")
        name = lambda x: look(f"cell.{r[1]}.{x}.0") or x
        parts = [f"+ {name(x)}" for x in b if x and x not in a] + [f"- {name(x)}" for x in a if x and x not in b]
        return f"{schema['tdef'].get(r[1], {}).get('sheet', r[1])} rows: " + (", ".join(parts) or "order changed")
    fm = re.match(r"^f\.(\w+)\.(\w+)$", k)
    if fm:
        return f"line \"{look(f'f.{fm[1]}.label') or fm[1]}\" ({fm[2]}): {f!r} -> {t!r}"
    return f"{k}: {f!r} -> {t!r}"


# ================================================================ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "build", "new", "template"])
    ap.add_argument("id", nargs="?", help="new: the new project's id (lower case, no spaces)")
    ap.add_argument("--project", default="polaris")
    ap.add_argument("--all", action="store_true", help="every project in projects.json")
    ap.add_argument("--title", help="new: the home page title")
    ap.add_argument("--name", help="new: the short name in the footer (default: the title)")
    ap.add_argument("--system", default="", help="new: the Data Center system (logs filter)")
    ap.add_argument("--copy", help="new: start from this project's current values (not its history)")
    ap.add_argument("--root", type=Path, default=None, help="new: make the project folder here and leave "
                    "projects.json alone (tests)")
    ap.add_argument("--local", action="store_true", help="leave the Data Center out (build the laptop copy only)")
    ap.add_argument("--push-first", action="store_true", help="upload a project to the Data Center the first time")
    ap.add_argument("--cloud-url", default="", help="another Data Center (a local test: http://127.0.0.1:8790)")
    ap.add_argument("--token", default="", help="its token")
    ap.add_argument("--html", type=Path, default=None)
    ap.add_argument("--deck", type=Path, default=DECK)
    ap.add_argument("--xlsx", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--prefer", choices=["html", "source"], default="html")
    ap.add_argument("--new", action="store_true", help="start over from the files: drops the page's history")
    ap.add_argument("--unbind", action="store_true", help="build even when a layout binding lost its workbook row "
                    "(the field stays on the page with its last value, unbound)")
    a = ap.parse_args()
    projects = load_projects()
    if a.cmd == "template":
        if SRS_TEMPLATE.exists():
            sys.exit(f"Already there: {SRS_TEMPLATE} (delete it first to make it again)")
        make_srs_template(tmp_copy(project_paths("polaris", projects["polaris"])[1]), SRS_TEMPLATE)
        print(f"Written: {SRS_TEMPLATE}")
        return
    if a.cmd == "new":
        return new_project(a, projects)
    url, tok = ("", "") if a.local else cloud_settings(a)
    if url and tok and a.all and a.cmd == "build":      # projects made on the site build here too
        st, _, body = cloud(url, tok, "GET", "/api/ingest-projects")
        for x in (json.loads(body).get("projects") or []) if st == 200 else []:
            projects.setdefault(x["id"], {"name": x["title"], "system": x.get("system", ""), "dir": f"Projects/{x['id']}",
                                          "html": f"{x['id']}.html", "xlsx": f"{x['id']} SRS.xlsx", "cloud": True})
    for pid in (list(projects) if a.all else [a.project]):
        if pid not in projects:
            sys.exit(f"No project {pid!r} in {PROJECTS_FILE.name}: {', '.join(projects)}")
        if a.all:
            print(f"\n################ {pid}: {projects[pid]['name']}")
        P = projects[pid]
        if (P.get("cloud") or a.push_first) and url and tok and a.cmd == "build":
            (FOLDER / P.get("dir", "")).mkdir(parents=True, exist_ok=True)
            run_cloud(a, pid, P, url, tok)
        else:
            if P.get("cloud") and a.cmd == "build" and not a.local:
                sys.exit(f"{pid} is kept in the Data Center, but this laptop has no cloud address or token. --local builds the backup only.")
            run(a, pid, P)
    if url and tok and a.cmd == "build" and (a.all or a.push_first or any(projects[x].get("cloud") for x in projects)):
        push_blank(a, url, tok)


def new_project(a, projects):
    pid = (a.id or "").strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,30}", pid) or not a.title:
        sys.exit('new needs an id (lower case letters, digits, _) and --title "..."')
    if pid in projects:
        sys.exit(f"Project {pid!r} exists already.")
    src = None
    if a.copy:
        if a.copy not in projects:
            sys.exit(f"No project {a.copy!r} to copy.")
        src = read_state(project_paths(a.copy, projects[a.copy])[0])
    root = a.root or FOLDER
    d = root / "Projects" / pid
    d.mkdir(parents=True, exist_ok=False)
    # plain ASCII file names: the launcher .bat garbles anything else (the title on the page keeps its own text)
    stem = re.sub(r"\s+", " ", re.sub(r"[^A-Za-z0-9 _.-]+", " ", a.title)).strip(" .") or pid
    P = {"name": a.name or a.title, "system": a.system, "dir": str(d.relative_to(FOLDER)) if not a.root else str(d),
         "html": f"{stem}.html", "xlsx": f"{stem} SRS.xlsx", "seed": {"page.home.title": a.title}}
    projects[pid] = P
    if not a.root:
        PROJECTS_FILE.write_text(json.dumps(projects, ensure_ascii=False, indent=1), encoding="utf8")
    print(f"Project {pid}: {d}")
    a.cmd = "build"
    run(a, pid, P, copy_from=(a.copy, projects[a.copy], src) if src else None)
    print(f"For its Excel view: copy {SRS_TEMPLATE.name} to \"{d / P['xlsx']}\", fill it in, then build --project {pid}.")


def run(a, pid, P, copy_from=None, pulled=None, push=None):
    """pulled: the page as the Data Center has it (a local file); push: (url, token, base head, create?) to send it back.
    Returns the push's HTTP status (None when nothing was sent)."""
    BROKEN.clear()
    UNBOUND.clear()
    html_p, xlsx_p = project_paths(pid, P)
    html_p, xlsx_p = a.html or html_p, a.xlsx or xlsx_p
    if not xlsx_p.exists():
        if not SRS_TEMPLATE.exists():
            sys.exit(f"{pid} has no SRS ({xlsx_p.name}) and the template is missing: run sar.py template first.")
        print(f"No SRS of its own yet ({xlsx_p.name}): empty tables from {SRS_TEMPLATE.name}.")
        xlsx_p = SRS_TEMPLATE
    seed = P.get("seed") or layout.SEEDS.get(pid, {})
    src_p = pulled or html_p
    old = read_state(src_p) if src_p.exists() and not a.new else None
    deck, xlsx = tmp_copy(a.deck), tmp_copy(xlsx_p)
    vi, schema_i, sheets = import_state(deck, xlsx, seed, old["schema"]["fdef"] if old else {})
    project = {"id": pid, "name": P["name"], "system": P.get("system", "")}
    if push:
        project["cloud"] = f"{push[0]}/projects/{pid}/"
    if old and (old.get("project") or {}).get("id") != pid:
        # a page copied from another project (or the blank page) on the site: everything on it counts as this
        # project's own values, so the import doesn't take the other project's seeds back out
        old["base"] = dict(vi)
    snap = deck_snapshot(deck)
    code = hashlib.sha1(TEMPLATE.read_bytes() + (TOOL / "serve.py").read_bytes()).hexdigest()[:12]
    src = {"deck": snap, "sheets": sheets, "tool": TOOL_VERSION, "code": code,
           "files": {a.deck.name: mtime(a.deck), xlsx_p.name: mtime(xlsx_p)}}
    now = datetime.datetime.now().replace(microsecond=0).isoformat()
    files_txt = f"{a.deck.name} (saved {mtime(a.deck)}); {xlsx_p.name} (saved {mtime(xlsx_p)})"

    if not old:
        S = {"ver": 1, "project": project, "people": PEOPLE, "schema": schema_i, "v": vi, "base": dict(vi), "src": src,
             "commits": [{"id": "c0", "at": now, "by": "Import",
                          "msg": "First version: the slides and their comments, filled from the SRS workbook.",
                          "src": files_txt, "ch": []}]}
        print("Fresh build from the files (no page history).")
        if UNBOUND:
            print("Lines kept as their own value (no such row in this project's SRS yet): "
                  + ", ".join(f'"{l}"' for _, l in UNBOUND))
        if copy_from:   # the source project's page values (not its SRS tables, not its history)
            cid, cP, cS = copy_from
            took = {k: x for k, x in cS["v"].items() if not k.startswith(("cell.", "tbl.")) and k != "page.home.title"}
            v2 = {k: x for k, x in vi.items() if k.startswith(("cell.", "tbl.")) or k == "page.home.title"}
            v2.update(took)
            for fid, d in cS["schema"]["fdef"].items():      # lines the team added on that page
                S["schema"]["fdef"].setdefault(fid, {k: x for k, x in d.items() if k != "bind"})
            ch = [[k, norm(vi.get(k)), norm(v2.get(k))] for k in sorted(set(vi) | set(v2)) if norm(vi.get(k)) != norm(v2.get(k))]
            S["v"] = v2
            S["commits"].append({"id": "c1", "at": now, "by": "Import", "msg": f"Started from {cP['name']}: its page "
                                 "values, not its SRS tables or its history.", "src": f"{cP['name']} page", "ch": ch})
            print(f"Copied {len(ch)} value(s) from {cP['name']}.")
    else:
        S = old
        old_src = S.get("src") or {}
        print(f"Page: {html_p.name}: {len(S['commits'])} saves, last {S['commits'][-1]['at'][:16]} by {S['commits'][-1]['by']}")
        print(f"Files: {files_txt}\n")
        print("== Deck: what changed since the last import ==")
        rep = deck_report(old_src.get("deck"), snap)
        print("\n".join(rep) if rep else "Nothing.")
        new_sheets = [s for s in sheets if s not in KNOWN_SHEETS]
        gone = [s for s in KNOWN_SHEETS if s not in sheets]
        if new_sheets or gone:
            print("\n== Workbook tabs ==")
            for s in new_sheets:
                print(f"- NEW tab \"{s}\": not on the page yet (add it in sar.py build_tables)")
            for s in gone:
                print(f"- tab \"{s}\" is gone from the workbook")
        if UNBOUND:
            print("\n(Lines kept as their own value, no such row in this project's SRS: "
                  + ", ".join(f'"{l}"' for _, l in UNBOUND) + ")")
        if BROKEN:
            print("\n== Broken bindings (layout.py binds to a workbook row that is gone) ==")
            for fid, label, why in BROKEN:
                print(f"- field {fid} \"{label}\": {why}. Ask Yuval: which row now, or drop the field?")
        m, schema, vi_r, ch, clashes, kept = merge(S, vi, schema_i, a.prefer)
        print(f"\n== Values: {len(ch)} change(s) this import brings to the page ==")
        for k, f, t in ch[:200]:
            print("- " + describe_key(k, [m, S["v"]], schema, f, t))
        if len(ch) > 200:
            print(f"  ... and {len(ch) - 200} more")
        print(f"\n== Clashes (changed in the files AND on the page): {len(clashes)} ==")
        for k, b, i, h in clashes:
            print("- " + describe_key(k, [S["v"], m], schema).split(":")[0] + f": was {b!r}; files say {i!r}; page says {h!r} -> keeping {'page' if a.prefer == 'html' else 'files'}")
        print(f"\n(Page edits the files don't touch, kept as they are: {len(kept)})")
        # Any new version is a commit, even with no value changes: a tab still open on the old version is
        # then refused on save (the helper sees a newer file) instead of writing old code / names back.
        what = [w for w, changed in (("page code", old_src.get("code") != code),
                                     ("layout", S["schema"] != schema),
                                     ("names list", S.get("people") != PEOPLE),
                                     ("project", S.get("project") != project)) if changed]
        if ch or what:
            msg = (f"Updated from the deck and the workbook: {len(ch)} change(s)" if ch else "New page version: no value changes")
            msg += (f", {len(clashes)} clash(es) kept as on the page" if clashes and a.prefer == "html" else "")
            msg += (f"; {', '.join(what)} updated" if what else "")
            S["commits"].append({"id": "c" + datetime.datetime.now().strftime("%Y%m%d%H%M%S"), "at": now, "by": "Import",
                                 "msg": msg, "src": files_txt, "ch": ch})
            print(f"\nSaved in the page's history as: {msg}")
        S.update({"v": m, "schema": schema, "base": vi_r, "src": src, "people": PEOPLE, "project": project})

    if a.cmd == "check":
        print("\n(check only: nothing written)")
        return
    if BROKEN and not a.unbind:
        print("\nNot built: fix the broken bindings in layout.py first, or build with --unbind.")
        sys.exit(2)
    out = a.out or html_p
    if out.exists() and not a.new and out == html_p:
        bdir = out.parent / "old versions"
        bdir.mkdir(exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H%M")
        shutil.copy2(out, bdir / f"{out.stem} {stamp}.html")
        print(f"\nOld version kept: old versions/{out.stem} {stamp}.html")
    tpl = TEMPLATE.read_text(encoding="utf8")
    sj = lambda o: json.dumps(o, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    page = HEAD + tpl.replace("@@ICONS@@", sj(icons(deck))).replace("@@STATE@@", sj(S)) + TAIL
    out.write_text(page, encoding="utf8")
    print(f"Written: {out} ({len(page) // 1024} KB, {len(S['commits'])} saves in its history)")
    status = None
    if push:
        url, tok, base, create = push
        head = S["commits"][-1]["id"]
        if head == base and not create:
            print("Data Center: nothing new to send.")
        else:
            h = {"Content-Type": "text/html; charset=utf-8", "X-SAR-Base": q("" if create else base), "X-SAR-Head": q(head),
                 "X-SAR-Msg": q(S["commits"][-1].get("msg", "")[:200]), "X-SAR-Commits": str(len(S["commits"]))}
            if create:
                h |= {"X-SAR-Title": q(P["name"]), "X-SAR-System": q(P.get("system", ""))}
            status, _, body = cloud(url, tok, "PUT", f"/api/ingest-project/{pid}", page.encode("utf8"), h)
            print(f"Data Center: {'sent' if status == 200 else 'NOT sent'} ({status}) {url}/projects/{pid}/"
                  + ("" if status == 200 else f": {body[:200].decode('utf8', 'replace')}"))
    # The launcher: opens the page through a local helper, so Save writes into this same file (no file window)
    shutil.copy2(TOOL / "serve.py", out.parent / "sar_server.py")
    bat = (TOOL / "open.bat").read_text(encoding="utf8").replace("System Architecture Reference.html", out.name) \
        .replace("title System Architecture Reference", "title " + out.stem)
    if push:   # kept in the Data Center (30.11): the launcher opens it there; the file here is a backup to read
        bat = (f'@echo off\nrem Opens {P["name"]} in the online Data Center, where the page is kept and saved.\n'
               f'rem The HTML beside this file is a backup to read. Made by the arch-ref build: do not edit here.\n'
               f'start "" "{project["cloud"]}"\n')
    (out.parent / f"Open {out.stem}.bat").write_bytes(bat.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf8"))
    print(f"Launcher: {out.parent / ('Open ' + out.stem + '.bat')} (+ sar_server.py)")
    return status


def run_cloud(a, pid, P, url, tok):
    """Pull, merge, push; once more when someone saved in between (409)."""
    for attempt in (1, 2):
        st, h, body = cloud(url, tok, "GET", f"/api/ingest-project/{pid}")
        if st == 404 and a.push_first:
            print(f"{pid}: first upload to the Data Center.")
            st = run(a, pid, P, push=(url, tok, "", True))
            if st == 200 and not a.cloud_url:   # from now on the Data Center's copy is the master
                projects = load_projects()
                if pid in projects:
                    projects[pid]["cloud"] = True
                    PROJECTS_FILE.write_text(json.dumps(projects, ensure_ascii=False, indent=1), encoding="utf8")
                    print(f"projects.json: {pid} is kept in the Data Center now.")
            return st
        if st != 200:
            sys.exit(f"{pid}: the Data Center answered {st} ({body[:200].decode('utf8', 'replace')}). "
                     + ("Not there yet: --push-first uploads it (Yuval's go)." if st == 404 else ""))
        hl = {k.lower(): v for k, v in h.items()}
        from urllib.parse import unquote
        title, system = unquote(hl.get("x-sar-title", "")), unquote(hl.get("x-sar-system", ""))
        if title:
            P = P | {"name": title, "system": system}      # the Data Center's title and system stand
        tmp = Path(tempfile.mkdtemp()) / "pulled.html"
        tmp.write_bytes(body)
        print(f"{pid}: pulled from the Data Center (head {hl.get('x-sar-head', '?')})")
        st = run(a, pid, P, pulled=tmp, push=(url, tok, unquote(hl.get("x-sar-head", "")), False))
        if st != 409:
            return st
        print("Someone saved in the Data Center meanwhile: once more from their version.")
    sys.exit(f"{pid}: not sent, the Data Center page keeps changing. Try again.")


def push_blank(a, url, tok):
    """The blank page the site's "New project" copies: the template, no values, the SRS template's empty tables."""
    deck, xlsx = tmp_copy(a.deck), tmp_copy(SRS_TEMPLATE)
    BROKEN.clear()
    UNBOUND.clear()
    vi, schema_i, sheets = import_state(deck, xlsx, {}, {})
    now = datetime.datetime.now().replace(microsecond=0).isoformat()
    S = {"ver": 1, "project": {"id": "", "name": "", "system": ""}, "people": PEOPLE, "schema": schema_i, "v": vi,
         "base": dict(vi), "src": {"deck": deck_snapshot(deck), "sheets": sheets, "tool": TOOL_VERSION},
         "commits": [{"id": "c0", "at": now, "by": "Import", "msg": "First version: a blank page from the Whilx template.",
                      "src": a.deck.name, "ch": []}]}
    sj = lambda o: json.dumps(o, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    page = HEAD + TEMPLATE.read_text(encoding="utf8").replace("@@ICONS@@", sj(icons(deck))).replace("@@STATE@@", sj(S)) + TAIL
    st, _, body = cloud(url, tok, "PUT", "/api/ingest-template", page.encode("utf8"),
                        {"Content-Type": "text/html; charset=utf-8", "X-SAR-Head": "c0", "X-SAR-Commits": "1"})
    print(f"Data Center: blank page {'sent' if st == 200 else 'NOT sent (' + str(st) + ')'}")


if __name__ == "__main__":
    main()
