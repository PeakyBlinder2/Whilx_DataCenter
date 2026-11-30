"""plan_to_dc.py - the Polaris page's Test Plan (the first draft, 29.11) becomes a saved plan in the Data Center's Test
Planner (Yuval 30.11: "polaris page is the first draft for the actual test planner, but it does live in the test
planner, saving a real test plan for polaris"). One time. It writes a SQL file; nothing is sent.

    py plan_to_dc.py                      pull the live Polaris page (laptop token), write plan_polaris.sql here
    py plan_to_dc.py --html <page.html>   read a page file instead (a scratch copy, for a local test)
    then, from Whilx_DataCenter/cloud, with Yuval's go:
    npx wrangler d1 execute whilx-datacenter --remote --file ../tools/ArchRef/plan_polaris.sql

Steps keep their names, types, speeds, loads, typed seconds and notes; "33->35 PSI" in a description becomes the
step's pressures (so the planner times it on the map); an Idle step with a speed becomes Drive. The page's currents
and pack become the plan's settings; the tire volume is the system map's median tire. The page keeps its values.
"""
import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sar  # noqa: E402

PSI = re.compile(r"(\d+(?:[.,]\d+)?)\s*-+>\s*(\d+(?:[.,]\d+)?)")


def state_of(html):
    m = re.search(r'<script type="application/json" id="sar-state">(.*?)</script>', html, re.S)
    return json.loads(m.group(1))


def plan_of(v, tire_l):
    lst = lambda k: [x for x in (v.get(k) or "").split(",") if x]
    days = []
    for d in lst("plan.days.items"):
        g = lambda f: v.get(f"day.{d}.{f}", "")
        steps = []
        for s in lst(f"day.{d}.steps.items"):
            st = {f: v.get(f"step.{s}.{f}", "") for f in ("name", "desc", "type", "speed", "load", "sec", "notes")}
            st["type"] = st["type"] or "Idle"
            m = PSI.search(st["desc"])
            if m and st["type"] in ("Inflate", "Deflate"):
                st["p0"], st["p1"] = (x.replace(",", ".") for x in m.groups())
            if st["type"] == "Idle" and float((st["speed"] or "0").replace(",", ".") or 0) > 0:
                st["type"] = "Drive"
            if st["desc"]:   # the description goes into the notes (the planner has one notes column)
                st["notes"] = " · ".join(x for x in (st["desc"], st["notes"]) if x)
            st.pop("desc")
            steps.append(st)
        runs = [{f: v.get(f"run.{r}.{f}", "") for f in ("name", "t0", "t1", "soc0", "soc1")} for r in lst(f"day.{d}.runs.items")]
        days.append(dict(name=g("name"), date=g("date"), aud=g("aud"), tire=g("tire"), soc=g("soc"), events=g("events"),
                         steps=steps, runs=runs))
    try:   # the page's energy calculator: the set's volts over the cell's, rounded up = cells in series
        import math
        cv = float(v.get("calc.cell_v", "")); pack_v = round(math.ceil(float(v.get("calc.volt", "")) / cv - 1e-9) * cv, 2)
    except ValueError:
        pack_v = ""
    settings = dict(tire_l=tire_l, temp_c="", pack_ah=v.get("plan.pack_ah", ""), pack_v=pack_v, low=v.get("plan.low", "20"),
                    amp_inf=v.get("plan.amp_inf", "6"), amp_def=v.get("plan.amp_def", "0.67"),
                    amp_idle=v.get("plan.amp_idle", "0.13"), amp_drive=v.get("plan.amp_idle", "0.13"))
    return dict(settings=settings, days=days)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--html", help="a page file (default: pull the live Polaris page)")
    ap.add_argument("--out", default=str(HERE / "plan_polaris.sql"))
    ap.add_argument("--title", default="Polaris WP2 · Single Wheel Bench")
    ap.add_argument("--cloud-url", default="")
    ap.add_argument("--token", default="")
    a = ap.parse_args()
    if a.html:
        html = Path(a.html).read_text(encoding="utf-8")
    else:
        url, tok = sar.cloud_settings(a)
        st, _, body = sar.cloud(url, tok, "GET", "/api/ingest-project/polaris")
        if st != 200:
            sys.exit(f"could not pull the Polaris page: {st} {body[:200]!r}")
        html = body.decode("utf-8")
    S = state_of(html)
    system = (S.get("project") or {}).get("system") or "Polaris Stellantis"
    rates = json.loads((HERE.parents[1] / "tools" / "Perf" / "rates.json").read_text(encoding="utf-8"))
    tire_l = ((rates["systems"].get(system) or {}).get("inflate") or {}).get("tire_l_med") or ""
    plan = plan_of(S["v"], tire_l)
    n = sum(len(d["steps"]) for d in plan["days"])
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    sq = lambda x: "'" + str(x).replace("'", "''") + "'"
    sql = ("-- The Polaris page's Test Plan as the Test Planner's first saved plan (tools/ArchRef/plan_to_dc.py, "
           f"{now} UTC).\n-- Run once: npx wrangler d1 execute whilx-datacenter --remote --file ../tools/ArchRef/plan_polaris.sql\n"
           "INSERT INTO test_plans (title, system, project, by, at, edited_by, edited_at, data)\n"
           f"SELECT {sq(a.title)}, {sq(system)}, 'polaris', 'Import', {sq(now)}, 'Import', {sq(now)}, {sq(json.dumps(plan, ensure_ascii=False))}\n"
           f"WHERE NOT EXISTS (SELECT 1 FROM test_plans WHERE project = 'polaris' AND title = {sq(a.title)});\n")
    Path(a.out).write_text(sql, encoding="utf-8")
    print(f"{len(plan['days'])} days, {n} steps, tire {tire_l} L, system {system} -> {a.out}")
    for d in plan["days"]:
        for s in d["steps"]:
            print(f"  {d['name']}: {s['name']:<16} {s['type']:<8} {s.get('p0', ''):>4} -> {s.get('p1', ''):<4} {s['sec']:>4} s  {s['speed']} km/h")


if __name__ == "__main__":
    main()
