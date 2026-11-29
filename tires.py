"""tires.py - the tires listed so far: a size and its volume [L], one list for every picker.

Yuval 29.11: "a tire dropdown list of the tires listed so far, with their volume - also the software will update the
list from the data center and will be able to upload new tires." The online Data Center keeps the list (GET
/api/tires: its tires table, and every size a log carries); the dashboard pulls it at every start and the laptop Data
Center every 10 minutes (dash/dc_pull.pull_tires), and a tire added on a laptop waits here ("pending") until it is
uploaded (POST /api/tires). Developers rename, change or merge tires on the site; "merged" maps an old size to the
one it became, so a log still carrying the old size reads as the new one.

    dash/dc_cache/tires.json   {"tires": [{size, tire_l}], "merged": {old: new}, "pending": [{size, tire_l, at}]}

A tire is its size: one volume a size, sizes matched without case and spaces (norm).
This file is one of the copies: the same text in both repos (to_software.py).
"""
import datetime as dt
import json
import re

from whilx_paths import CACHE

FILE = CACHE / "tires.json"
MAX = 60                                   # characters of a size (the online Data Center's limit too)
L_MIN, L_MAX = 1.0, 2000.0                 # litres (perf_systems.clean_tire_l, the site's check)


def now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def clean(size):
    """A size as kept: one line, no doubled spaces."""
    return re.sub(r"\s+", " ", str(size or "")).strip()[:MAX].strip()


def norm(size):
    """A size as matched: no case, no spaces ("315/80 r22.5" = "315/80R22.5")."""
    return re.sub(r"\s+", "", str(size or "")).upper()


def litres(v):
    """A volume [L] as kept (one decimal), or None when it is not one."""
    try:
        L = float(v)
    except (TypeError, ValueError):
        return None
    return round(L, 1) if L_MIN <= L <= L_MAX else None


def _load():
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    tires = [dict(size=clean(t.get("size")), tire_l=litres(t.get("tire_l"))) for t in d.get("tires") or []
             if isinstance(t, dict) and clean(t.get("size")) and litres(t.get("tire_l"))]
    pend = [dict(size=clean(t.get("size")), tire_l=litres(t.get("tire_l")), at=t.get("at"))
            for t in d.get("pending") or [] if isinstance(t, dict) and clean(t.get("size")) and litres(t.get("tire_l"))]
    return {"tires": tires, "merged": {clean(k): clean(v) for k, v in (d.get("merged") or {}).items() if clean(v)},
            "pending": pend}


def _save(d):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=0), encoding="utf-8")
    tmp.replace(FILE)


def canonical(size):
    """The size as the list has it now: a merged one reads as the one it became; a listed one with the list's
    spelling; else as given (cleaned)."""
    d, s = _load(), clean(size)
    m = {norm(k): v for k, v in d["merged"].items()}
    for _ in range(5):                     # a merge of a merge
        if norm(s) in m:
            s = m[norm(s)]
    for t in d["tires"] + d["pending"]:
        if norm(t["size"]) == norm(s):
            return t["size"]
    return s


def known():
    """Every tire for a picker: [{size, tire_l}], the Data Center's and this laptop's waiting ones; A to Z."""
    d, out = _load(), {}
    for t in d["tires"] + d["pending"]:
        out.setdefault(norm(t["size"]), dict(size=t["size"], tire_l=t["tire_l"]))
    return sorted(out.values(), key=lambda t: t["size"].lower())


def volume_of(size):
    """The listed volume of a size [L], or None."""
    n = norm(canonical(size))
    return next((t["tire_l"] for t in known() if norm(t["size"]) == n), None)


def add(size, tire_l):
    """A new tire, typed on this laptop: listed here now, uploaded at the next pull (dash/dc_pull.pull_tires).
    -> (size, tire_l); ValueError when the size or volume is not one, or the size is listed with another volume."""
    s, L = clean(size), litres(tire_l)
    if not s:
        raise ValueError("a tire needs its size")
    if L is None:
        raise ValueError(f"the tire volume is in litres, {L_MIN:g} to {L_MAX:g}")
    have = volume_of(s)
    if have is not None:
        if abs(have - L) > 0.05:
            raise ValueError(f"{canonical(s)} is already listed at {have:g} L")
        return canonical(s), have
    d = _load()
    d["pending"].append(dict(size=s, tire_l=L, at=now()))
    _save(d)
    return s, L


def pending():
    return _load()["pending"]


def sent(size):
    """A pending tire was uploaded (or refused for good): no longer waiting."""
    d = _load()
    d["pending"] = [t for t in d["pending"] if norm(t["size"]) != norm(size)]
    _save(d)


def take_pulled(tires, merged):
    """The Data Center's list into the cache (dc_pull); this laptop's waiting tires stay. -> how many tires."""
    d = _load()
    d["tires"] = [dict(size=clean(t.get("size")), tire_l=litres(t.get("tire_l"))) for t in tires or []
                  if clean(t.get("size")) and litres(t.get("tire_l"))]
    d["merged"] = {clean(k): clean(v) for k, v in (merged or {}).items() if clean(v)}
    _save(d)
    return len(d["tires"])
