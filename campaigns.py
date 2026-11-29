"""campaigns.py - which campaign a log is in: its folder's, unless someone assigned it to one.

Yuval 29.11: the log viewer assigns a log to a campaign, the Data Center re-assigns one, and anyone adds a new
campaign when none fits. A log's campaign, the newest assignment first:
  - the log's Notes sheet ("Campaign", "Campaign set (UTC)"): the dashboard's pop-up and the log viewer write it;
  - dash/dc_cache/campaigns.json: this laptop's assignments, and the online Data Center's (dash/dc_pull.py, at every
    dashboard start): {"known": [names], "assigned": {rel: [campaign, set at (UTC)]}}, rel = the log's path in LOGS;
  - else its folder's (tire_profiles.campaign_of: the campaigns' folders, else the folder's own name).
A new campaign is just a new name: it exists once a log is in it. The online Data Center keeps the newer of its own
assignment and the laptop's (cloud/src/index.ts lay: campaign_at), so either side may move a log.

This file is one of the copies: the same text in both repos (to_software.py).
"""
import datetime as dt
import json
import re

from whilx_paths import CACHE

FILE = CACHE / "campaigns.json"
MAX = 80                                   # characters of a campaign's name (the online Data Center's limit too)
_memo = {"m": None, "d": None}


def now():
    """An assignment's time: UTC, as the online Data Center writes it (2026-11-29T14:02:11)."""
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def clean(name):
    """A campaign's name as kept: one line, no doubled spaces, at most MAX characters."""
    return re.sub(r"\s+", " ", str(name or "")).strip()[:MAX].strip()


def _load():
    try:
        m = FILE.stat().st_mtime
    except OSError:
        return {"known": [], "assigned": {}}
    if _memo["m"] != m:                    # read once per change: campaign_of runs for every log of a listing
        try:
            d = json.loads(FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        _memo.update(m=m, d={"known": [clean(x) for x in d.get("known") or [] if clean(x)],
                             "assigned": {str(k): list(v)[:2] for k, v in (d.get("assigned") or {}).items()
                                          if isinstance(v, (list, tuple)) and len(v) >= 2 and clean(v[0])}})
    return {"known": list(_memo["d"]["known"]), "assigned": dict(_memo["d"]["assigned"])}


def _save(d):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(known=sorted(set(d["known"]), key=str.lower), assigned=d["assigned"]),
                              ensure_ascii=False, indent=0), encoding="utf-8")
    tmp.replace(FILE)


def newer(a, b):
    """Of two (campaign, at) pairs, the later assignment (one without a time is the older); None for neither."""
    a = a if a and a[0] else None
    b = b if b and b[0] else None
    if not a or not b:
        return a or b
    return a if (a[1] or "") >= (b[1] or "") else b


def assigned(rel):
    """(campaign, at) the log at rel was assigned to, or None."""
    v = _load()["assigned"].get(str(rel or ""))
    return (v[0], v[1]) if v else None


def assign(rel, campaign, at=None):
    """The log at rel is now in campaign (kept for the pickers and campaign_of until the online Data Center says
    otherwise). -> (campaign, at)."""
    c, at = clean(campaign), at or now()
    d = _load()
    d["assigned"][str(rel)] = [c, at]
    d["known"].append(c)
    _save(d)
    return c, at


def renamed(old_rel, new_rel):
    """The pop-up renamed a log: its assignment follows it."""
    d = _load()
    if str(old_rel) in d["assigned"] and old_rel != new_rel:
        d["assigned"][str(new_rel)] = d["assigned"].pop(str(old_rel))
        _save(d)


def merge(cloud_assigned, cloud_known):
    """The online Data Center's campaigns into the cache (dc_pull): per log the newer assignment stands; every name
    either side knows stays known. -> how many logs the Data Center moved here."""
    d, moved = _load(), 0
    for rel, v in (cloud_assigned or {}).items():
        if not isinstance(v, (list, tuple)) or len(v) < 2 or not clean(v[0]):
            continue
        mine = d["assigned"].get(str(rel))
        win = newer((clean(v[0]), v[1]), tuple(mine) if mine else None)
        if list(win) != (mine or []):
            d["assigned"][str(rel)] = list(win)
            moved += 1
    d["known"] += [clean(x) for x in cloud_known or [] if clean(x)]
    _save(d)
    return moved


def known(extra=()):
    """Every campaign name for a picker: the Data Center's, this laptop's assignments, and extra; A to Z."""
    d = _load()
    names = {clean(x) for x in list(d["known"]) + [v[0] for v in d["assigned"].values()] + list(extra or []) if clean(x)}
    return sorted(names, key=str.lower)
