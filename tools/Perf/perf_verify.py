"""perf_verify.py - checks of perf_tool.py (the inflate / deflate performance tool).

    py tools/Perf/perf_verify.py

1. the step time on a rate map (exact per straight piece) against a numeric integration of the same map (< 0.1 %),
   and its inverse, inside the map, past its ends and with a temperature
2. the battery arithmetic on a hand case (100 W for 60 s on 14.8 V x 20 Ah -> 0.563 % used)
3. WP2 TC-1&2 predicted against the measured inflates / deflates of the 04.11 "TC1 TC2 TC5 DYNAMIC" log
4. every system and direction has a model, and each run predicted without its own log (printed)
5. a made-up program: a cut step, a cooldown hold, outside the span, the max inflate time, a step with no time;
   its CSV reads back with the dashboard's program reader
6. the system rule: a unit counts only with a tire volume and a system in its log's Notes; 29.10, leak tests left out;
   the fixture (below) puts 11.10 on Egged and 03-06.11 / 11.11 / 12.11 on Stellantis
9. PSI*L/min: a map for one tire is the map divided by its volume; the Notes sheet keeps a tire and gives it back;
   the dashboard's expected rate (dash/perf_systems.expected) is the map's
The logs carry no tire volume yet, so sections 3-8 run on a FIXTURE: the old rule (a campaign's vehicle, a unit's
name) gives each log unit a system and its volume (bus 140 L, car 70 L, Yuval 25.11), in memory only. With one volume per
system the PSI/min maps for that volume are the old PSI/min maps exactly.
7. quick time: the plan's engine on two rows; the unit temperature moves only a map with a clear effect
8. the rate at each pressure: straight-line fits on made-up samples, one point per pressure step, and the maps
   from the logs (private inflates slow down as the pressure builds)
Uses tools/Perf/runs.json (a scan reads only new or changed logs).
"""
import contextlib
import io
import math
import statistics
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
import perf_tool as pt  # noqa: E402
import log_viewer as lv  # noqa: E402
import perf_systems as psys  # noqa: E402

BUS, PRV = "Scania", "Polaris Stellantis"   # 30.11 names (were Egged ARB-Singlex1, Stellantis BD-07x2; Hila for a day)
L_BUS, L_PRV = 140.0, 70.0                # the volumes Yuval gave on 25.11
OLD_VEHICLE = (("bus", BUS), ("car", PRV), ("dyno", PRV))                # the rule before 25.11, for the fixture
OLD_NAME = (("egged", BUS), ("stlntis", PRV), ("shirley", PRV))

N_OK = N_FAIL = 0


def check(name, ok, detail=""):
    global N_OK, N_FAIL
    N_OK += bool(ok)
    N_FAIL += not ok
    print(f"  {'OK  ' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail else ""))


def numeric_s(m, p0, p1, temp=None, n=20001):
    P = np.linspace(p0, p1, n)
    trap = getattr(np, "trapezoid", None) or np.trapz       # numpy 2 renamed it
    return abs(float(trap(60.0 / np.array([pt.rate_at(m, p, temp) for p in P]), P)))


def one_rate(rate, p=35.0):
    """A map of one pressure step: the same rate everywhere."""
    return dict(kp=[p], kr=[rate], kn=[1], bin=1.0, b_out=0.0, c=0.0, t_ref=None)


def p_zero(m, temp=None):
    """Where the map, extended upward, reaches 0 PSI/min (None below 200 PSI)."""
    p = m["span"][1]
    while p < 200:
        if pt.rate_at(m, p, temp) <= 0:
            return p
        p += 0.05
    return None


def plan(rows, sm, setting=None, start=None):
    steps = pt.parse_rows(rows)
    res, tot = pt.predict(steps, start, sm, setting)
    return steps, res, tot


def fixture(names):
    """The store's logs, each unit without a tire in its Notes given the old rule's system and a made-up volume."""
    logs, _ = pt.scan(quiet=True)
    for e in logs:
        if e.get("error"):
            continue
        _camp, base = pt.tp.campaign_of(e["rel"])
        veh = (base.get("vehicle") or "").lower()
        for u in e["units"]:
            if u.get("perf_system"):
                continue
            s = (next((s for w, s in OLD_VEHICLE if w in veh), None) if veh else
                 next((s for w, s in OLD_NAME if w in (names.get(u["id"]) or "").lower()), None))
            if s:
                u["perf_system"], u["tire_l"] = s, L_BUS if s == BUS else L_PRV
    used, skipped, bad, _q, need = pt.collect(logs, names)
    return used, skipped, bad, need, pt.build_model(used)


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print("1. step time on a map: exact pieces against numeric integration")
    m_inf = dict(kp=[20.0, 25.0, 30.0, 35.0], kr=[4.8, 3.6, 2.6, 2.2], kn=[4, 4, 4, 30], bin=1.0, b_out=-0.14, c=0.0,
                 t_ref=28.0)
    m_def = dict(kp=[20.0, 28.0, 36.0], kr=[24.7, 34.0, 48.0], kn=[4, 3, 30], bin=1.0, b_out=1.6, c=0.13, t_ref=28.0)
    for name, m, p0, p1, temp in (("private-like inflate 20->35, across the knots", m_inf, 20.0, 35.0, None),
                                  ("inflate 33->45, past the top knot", m_inf, 33.0, 45.0, None),
                                  ("inflate 15->22, from below the first knot", m_inf, 15.0, 22.0, None),
                                  ("private-like deflate 36->20", m_def, 36.0, 20.0, None),
                                  ("the deflate at 38 °C (+0.13 PSI/min per °C)", m_def, 36.0, 20.0, 38.0),
                                  ("deflate 24->12, below the first knot", m_def, 24.0, 12.0, None),
                                  ("one rate 33->35", one_rate(2.0), 33.0, 35.0, None)):
        t, tn = pt.flow_s(m, p0, p1, temp), numeric_s(m, p0, p1, temp)
        check(name, abs(t - tn) / tn < 1e-3, f"{t:.3f} s exact, {tn:.3f} s numeric")
        back = pt.psi_after(m, p0, p1, t, temp)
        half = pt.psi_after(m, p0, p1, t / 2, temp)
        rest = pt.flow_s(m, half, p1, temp)
        check(f"  ... its inverse reaches {p1:g} PSI, and half the time leaves half the time",
              abs(back - p1) < 1e-6 and abs(rest - t / 2) < 1e-6, f"{back:.6f} PSI; half-way {half:.3f} PSI, {rest:.3f} s left")
    hot, ref = pt.flow_s(m_def, 36.0, 20.0, 38.0), pt.flow_s(m_def, 36.0, 20.0)
    check("a hotter unit deflates faster when the effect is +", hot < ref, f"{hot:.2f} s at 38 °C, {ref:.2f} s at 28 °C")
    check("a map that reaches 0 PSI/min inside the step is refused (inflate 33->55, 0 at 50.7 PSI)",
          pt.flow_s(m_inf, 33.0, 55.0) is None)

    print("2. battery: 100 W for 60 s on 14.8 V x 20 Ah")
    sm = {"inflate": dict(one_rate(2.0), resp_s=0.0, span=[30.0, 40.0]), "deflate": None}
    _s, res, tot = plan([dict(time="0:00", action="start", psi=33), dict(time="0:00", action="inflate", psi=35)], sm,
                        dict(watt=100, volt=14.8, ah=20, soc=80), 33.0)
    check("the inflate 33->35 at 2 PSI/min takes 60 s", abs(res[1]["run"] - 60.0) < 0.05, f"{res[1]['run']} s")
    check("1.67 Wh used", abs(tot["wh"] - 100 * 60 / 3600) < 0.01, f"{tot['wh']} Wh")
    check("0.563 % of 296 Wh, SoC 80 -> 79.44 %", abs(tot["used_pct"] - 0.563) < 0.001 and abs(tot["soc"] - 79.44) < 0.01,
          f"{tot['used_pct']} %, SoC {tot['soc']} %")

    app = pt.App()
    names = pt.unit_names()
    used, skipped, bad, need, RAW = fixture(names)
    S = {"private": pt.per_tire_system(RAW[PRV], L_PRV), "bus": pt.per_tire_system(RAW[BUS], L_BUS)}

    print("3. WP2 TC-1&2 against the 04.11 TC1 TC2 TC5 DYNAMIC log")
    prog = pt.PROGRAMS / "WP2_Stellantis" / "WP2_TC-1&2_Dynamic_Inflation_Deflation.xlsx"
    j = pt.program_rows(prog.read_bytes(), prog.name)
    check("the program loads with the dashboard's reader", not j["errors"] and j["rows"], f"{len(j['rows'])} rows, start {j['start_psi']} PSI")
    steps, res, tot = plan(j["rows"], S["private"], None, j["start_psi"])
    inf = [x for s, x in zip(steps, res) if s.get("action") == "inflate" and x.get("need")]
    dfl = [x for s, x in zip(steps, res) if s.get("action") == "deflate" and x.get("need")]
    log = [r for r in used if "TC1 TC2 TC5 DYNAMIC" in r["rel"]]
    m_inf = sorted(r["dur"] for r in log if r["dir"] == "inflate" and r["p1"] - r["p0"] >= 1.8)
    m_def = sorted(r["dur"] for r in log if r["dir"] == "deflate" and r["p0"] - r["p1"] >= 1.8)
    if inf and m_inf:
        p = inf[0]
        check(f"inflate {p['frm']:g}->{p['to']:g}: {p['need']:.1f} s predicted, within the log's {m_inf[0]:.0f}-{m_inf[-1]:.0f} s",
              m_inf[0] * 0.9 <= p["need"] <= m_inf[-1] * 1.1, f"measured {', '.join(f'{x:.0f}' for x in m_inf)} s")
    else:
        check("TC-1&2 has an inflate and the log has measured ones", False)
    if dfl and m_def:
        p = dfl[0]
        print(f"     deflate {p['frm']:g}->{p['to']:g}: {p['need']:.1f} s predicted; the log's deflates"
              f" (35.1->32.4, 2.7 PSI) took {', '.join(f'{x:.1f}' for x in m_def)} s")
        check("the TC-1&2 deflate (2 PSI) is predicted shorter than the log's 2.7 PSI deflates", p["need"] <= m_def[-1] * 1.1)
    print(f"     TC-1&2 whole: {pt.mss(tot['end'])}, inflating {pt.mss(tot['inflate'])}, deflating {pt.mss(tot['deflate'])},"
          f" {tot['cut']} cut, {tot['held']} held")

    print("4. models and their error without their own log (fixture; PSI/min for its volume)")
    for s in ("bus", "private"):
        for d in pt.DIRS:
            m = S[s][d]
            check(f"{s} {d} has a model", m is not None, "" if m is None else
                  f"{m['n_runs']} runs ({m['n_map']} with rates), {m['n_logs']} logs, {m['span'][0]:.1f}-{m['span'][1]:.1f} PSI,"
                  f" {len(m['kp'])} map steps")
            if m and m["loo"]:
                e = m["loo"]
                print(f"       without its log: median {e['med_pct']} % ({e['med_s']} s), worst {e['worst_pct']} %"
                      f" ({e['worst_s']} s), bias {e['bias_pct']} %, over {e['n']} runs")
            elif m:
                print("       too few logs to test without its own log")

    print("5. a made-up program on the private map")
    pz = p_zero(S["private"]["inflate"])
    far = pz - 0.3 if pz else 95.0            # an inflate this far needs more than the max inflate time
    rows = [dict(time="0:00", action="start", psi=33), dict(time="0:00", action="inflate", psi=35),
            dict(time="0:20", action="deflate", psi=33), dict(time="0:25", action="inflate", psi=35),
            dict(time="5:00", action="inflate", psi=40), dict(time="", action="deflate", psi=33),
            dict(time="", action="note", note="end"), dict(time="", action="inflate", psi=round(far, 1)),
            dict(time="", action="deflate", psi=33), dict(time="", action="inflate", psi=round((pz or 95.0) + 5, 1))]
    steps, res, tot = plan(rows, S["private"], dict(watt=120, volt=14.8, ah=20, soc=100))
    fl = lambda i: " | ".join(res[i]["flags"])
    check("the start pressure comes from the Start row", res[1].get("frm") == 33.0, f"from {res[1].get('frm')}")
    check("the inflate at 0:00 is cut by the deflate at 0:20", any("cut at 0:20" in f for f in res[1]["flags"]), fl(1))
    check("  ... and the deflate starts from where it got to", res[2]["frm"] == res[1]["reached"] and res[1]["reached"] < 35,
          f"{res[2]['frm']} PSI")
    check("the inflate at 0:25 is held by the cooldown until 0:50", abs(res[3]["start"] - 50.0) < 0.01 and "held 25 s" in fl(3), fl(3))
    check("35 -> 40 PSI is outside the measured span", "outside the measured span" in fl(4), fl(4))
    check("a step with no time starts when the one before ends", abs(res[5]["start"] - res[4]["end"]) < 1e-6,
          f"{pt.mss(res[5]['start'])} = {pt.mss(res[4]['end'])}")
    check("an inflate past the max inflate time is stopped there", "max inflate time" in fl(7) and res[7]["run"] == 600.0, fl(7))
    if pz:
        check("an inflate past where the map reaches 0 PSI/min is refused, not guessed",
              "reaches 0 PSI/min" in (res[9].get("error") or ""), f"map 0 at {pz:.1f} PSI: {res[9].get('error')}")
    else:
        print("     the private inflate map does not reach 0 PSI/min below 200 PSI: no refusal to check")
    check("SoC falls with every inflate and never with a deflate",
          res[5]["soc"] == res[4]["soc"] and res[4]["soc"] < res[3]["soc"] < res[1]["soc"] < 100, f"end {tot['soc']} %")
    csv_text = pt.program_csv(steps, res, None)
    back, errs = pt.pr.load_program(csv_text.encode("utf-8"), "plan.csv")
    check("its CSV reads back with the dashboard's program reader", not errs and len(back) == len(rows), f"{len(back)} steps, {errs}")
    check("  ... with the computed times written in", back[5].t_s == math.ceil(res[4]["end"] - 1e-6) and back[5].action == "deflate",
          f"step 6 at {pt.mss(back[5].t_s)}")

    print("6. which log is which system")
    real = [r for r in app.skipped if r["why"].startswith("needs a tire")]
    check("in the real store a unit with no tire in its log's Notes is left out as 'needs a tire'",
          all(r["system"] is None for r in real) and all(r["system"] for r in app.used),
          f"{len(app.used)} runs used, {len(real)} need a tire, {len(app.need)} log units listed")
    check("no run from 29.10 is used", not any(r["campaign"] == "29.10 Dyno" for r in used),
          f"{sum(r['campaign'] == '29.10 Dyno' for r in skipped)} left out")
    check("no leak test is used", not any("leak" in r["rel"].lower() for r in used),
          f"{sum('leak' in r['rel'].lower() for r in skipped)} leak-test runs left out")
    jd = [r for r in skipped if "JohnDeere" in r["rel"]]
    check("John Deere has no system in the fixture: it needs a tire", jd and all(r["why"].startswith("needs a tire") for r in jd), f"{len(jd)} runs")
    check("tpms files are not dashboard logs", any(b["rel"].startswith("tpms/") for b in app.bad))
    egg = [r for r in used if r["rel"].startswith("11.10.26 Egged/")]
    check("11.10 Egged is Scania (the ARB-Single system)", egg and all(r["system"] == BUS for r in egg), f"{len(egg)} runs")
    prv = [r for r in used if any(k in r["rel"] for k in ("3.11.26 MW/", "4.11.26 MW/", "05_11_2026", "06_11_2026",
                                                          "11_11_2026", "12_11_2026", "04_11_2026"))]
    check("03-06.11, 11.11 and 12.11 are Polaris Stellantis (double BD-07)", prv and all(r["system"] == PRV for r in prv), f"{len(prv)} runs")
    check("every used run is a system of dash/perf_systems.json", all(r["system"] in pt.SYSTEMS for r in used), f"{len(used)} runs")

    print("7. quick time (the page's start / finish window)")
    go, back = pt.quick_time(S["private"], 33.0, 35.0)
    p_inf = pt.flow_s(S["private"]["inflate"], 33.0, 35.0) + S["private"]["inflate"]["resp_s"]
    p_def = pt.flow_s(S["private"]["deflate"], 35.0, 33.0) + S["private"]["deflate"]["resp_s"]
    check("private 33 -> 35: inflate = response + the map's flow", go["dir"] == "inflate" and abs(go["need"] - p_inf) < 0.1,
          f"{go['need']} s, {go['rate']} PSI/min on average")
    check("  ... and back 35 -> 33 is a deflate", back["dir"] == "deflate" and abs(back["need"] - p_def) < 0.1, f"{back['need']} s")
    go, back = pt.quick_time(S["bus"], 100.0, 110.0)
    m = S["bus"]["inflate"]
    check("bus 100 -> 110 = response + the map's flow", abs(go["need"] - (pt.flow_s(m, 100.0, 110.0) + m["resp_s"])) < 0.1,
          f"{go['need']} s; back {back['need']} s")
    go, _ = pt.quick_time(S["bus"], 110.0, 125.0)
    check("bus 110 -> 125 is marked outside the measured span", any("outside the measured span" in f for f in go["flags"]),
          " | ".join(go["flags"]))

    for s in ("bus", "private"):
        ref = pt.quick_time(S[s], *((100.0, 110.0) if s == "bus" else (33.0, 35.0)))
        hot = pt.quick_time(S[s], *((100.0, 110.0) if s == "bus" else (33.0, 35.0)), temp=60.0)
        for a, b in zip(ref, hot):
            m = S[s][a["dir"]]
            if m["c"]:
                check(f"{s} {a['dir']} at 60 °C moves by the clear effect ({m['c']:+.3f} PSI/min per °C)",
                      (b["need"] < a["need"]) == (m["c"] > 0) and b["temp"] == 60.0, f"{a['need']} -> {b['need']} s")
            else:
                check(f"{s} {a['dir']}: no clear temperature effect, 60 °C changes nothing",
                      b["need"] == a["need"] and b["temp"] is None, f"{a['need']} s")

    print("8. the rate at each pressure")
    t = np.arange(0.0, 60.0001, 0.1)
    run = dict(kind="INF", t_flow=0.0, t_end=60.0)
    pts = pt.local_rates(t, 20.0 + 3.0 * t / 60.0, [0.0, 60.0], [20.0, 30.0], run)
    check("an inflate rising 3 PSI/min at 10 Hz reads 3.000 at every pressure",
          pts and all(abs(q[2] - 3.0) < 1e-3 for q in pts) and all(b[0] > a[0] for a, b in zip(pts, pts[1:])),
          f"{len(pts)} fits, {pts[0][0]}-{pts[-1][0]} PSI")
    check("  ... with the unit temperature at the fit's middle", abs(pts[0][1] - (20.0 + 10.0 * 3.0 / 60.0)) < 0.05,
          f"{pts[0][1]} °C at {pts[0][0]} PSI")
    td = np.arange(0.0, 10.0001, 0.1)
    pdf = pt.local_rates(td, 35.0 - 45.0 * td / 60.0, [], [], dict(kind="DEF", t_flow=0.0, t_end=10.0))
    check("a deflate falling 45 PSI/min reads +45 (its own direction), no temperature",
          pdf and all(abs(q[2] - 45.0) < 1e-3 and q[1] is None for q in pdf), f"{len(pdf)} fits")
    t2 = np.arange(0.0, 10.0001, 0.5)
    check("a 2 Hz deflate gives no fits (too few samples in 1 s)",
          pt.local_rates(t2, 35.0 - 45.0 * t2 / 60.0, [], [], dict(kind="DEF", t_flow=0.0, t_end=10.0)) == [])
    q = pt.run_points(dict(pts=[[20.1, 25.0, 4.0], [20.6, 25.0, 4.2], [21.4, None, 3.8], [22.9, 26.0, 3.5]]), PRV)
    check("one point per 1 PSI step: median rate, mean pressure, mean temperature",
          [x[0] for x in q] == [20, 21, 22] and abs(q[0][1] - 20.35) < 1e-9 and abs(q[0][3] - 4.1) < 1e-9 and q[1][2] is None,
          str([(x[0], round(x[1], 2), x[2], round(x[3], 2)) for x in q]))
    for s in ("bus", "private"):
        for d in pt.DIRS:
            m = S[s][d]
            if m:
                check(f"{s} {d}: the map's steps rise in pressure", all(b > a for a, b in zip(m["kp"], m["kp"][1:])),
                      "  ".join(f"{p:.1f}:{r:.2f}" for p, r in zip(m["kp"], m["kr"])))
    mi, md = S["private"]["inflate"], S["private"]["deflate"]
    check("private inflates slow down as the pressure builds", pt.rate_at(mi, 22.0) > pt.rate_at(mi, 34.0) * 1.3,
          f"{pt.rate_at(mi, 22.0):.2f} PSI/min at 22 PSI, {pt.rate_at(mi, 34.0):.2f} at 34")
    check("private deflates are faster from a higher pressure", pt.rate_at(md, 35.0) > pt.rate_at(md, 22.0) * 1.3,
          f"{pt.rate_at(md, 22.0):.2f} PSI/min at 22 PSI, {pt.rate_at(md, 35.0):.2f} at 35")
    long_ = [r for r in used if r["system"] == PRV and r["dir"] == "inflate" and r["p1"] - r["p0"] > 10]
    for r in long_:
        meas, pred = pt.run_times(RAW[PRV]["inflate"], r)
        print(f"     long inflate {r['p0']:.1f}->{r['p1']:.1f} ({r['log']}): measured {pt.mss(meas)}, the map"
              f" {pt.mss(pred)}, without its log {pt.mss(r.get('loo'))}")

    print("9. PSI*L/min, the Notes sheet, the dashboard's expected rate")
    raw = RAW[PRV]["inflate"]
    for L in (25.0, 50.0):
        m = pt.per_tire(raw, L)
        check(f"the map for a {L:g} L tire = the PSI*L/min map / {L:g}, at every pressure and temperature",
              all(abs(pt.rate_at(m, p, T) - pt.rate_at(raw, p, T) / L) < 1e-9 for p in (15.0, 22.0, 30.0, 45.0)
                  for T in (None, 20.0, 40.0)))
    t25 = pt.flow_s(pt.per_tire(raw, 25.0), 30.0, 34.0)
    t50 = pt.flow_s(pt.per_tire(raw, 50.0), 30.0, 34.0)
    check("a tire twice the volume takes twice the flow time", abs(t50 - 2 * t25) < 1e-6, f"{t25:.1f} s at 25 L, {t50:.1f} s at 50 L")
    r0 = next(r for r in used if r["system"] == PRV and r["dir"] == "inflate" and r.get("pts"))
    q = pt.run_points(r0, PRV)
    check("a run's points are its PSI/min times its tire volume", bool(q) and abs(q[0][3] - statistics.median(
        R for P, T, R in r0["pts"] if math.floor(P / psys.bin_psi(PRV)) == q[0][0]) * L_PRV) < 1e-9)
    e = psys.expected(L_PRV, PRV, 30.0)
    rates = pt._load(pt.RATES, {}).get("systems", {}).get(PRV, {})
    if rates.get("inflate"):
        check("the dashboard's expected inflate = rates.json's map / the tire volume",
              abs(e["inflate"] - round(pt.rate_at(rates["inflate"], 30.0) / L_PRV, 2)) < 1e-9, f"{e['inflate']} PSI/min at 30 PSI")
    else:
        print(f"     rates.json has no {PRV} inflate map yet (no log unit has a tire): the expected rate is {e['inflate']}")
        check("  ... and with no map the expected rate is None", e["inflate"] is None)
    import shutil
    import tempfile
    src = next(Path(pt.tp.LOGS) / r["rel"] for r in used if r["rel"].endswith(".xlsx") and r["system"] == PRV)
    tmpd = Path(tempfile.mkdtemp(prefix="perf_verify_"))
    try:
        f = tmpd / src.name
        shutil.copyfile(src, f)
        with contextlib.redirect_stdout(io.StringIO()):
            dev = lv.build(f, tire=False)["units"][0]["id"]
        lv.set_unit_names(f, {dev: "RX-T"})
        lv.set_unit_tires(f, {dev: dict(tire_l=33.5, perf_system=PRV)})
        n = lv.read_log_notes(f)
        check("the Notes sheet keeps a unit's name, tire volume and system", n["units"].get(dev) == "RX-T"
              and n["tires"].get(dev) == dict(tire_l=33.5, perf_system=PRV), f"{n['units']} {n['tires']}")
        lv.set_unit_tires(f, {dev: dict(tire_l=40.0)}, only_new=True)
        check("  ... the dashboard's stop does not overwrite one already there", lv.read_log_notes(f)["tires"][dev]["tire_l"] == 33.5)
        e2 = pt.read_log_runs(f, f.name)
        u2 = next(u for u in e2["units"] if u["id"] == dev)
        check("  ... and the store reads them from the log, with the log's id",
              u2["tire_l"] == 33.5 and u2["perf_system"] == PRV and bool(e2["log_id"]) and dev.lower() in e2["log_id"],
              str(e2["log_id"]))
        lv.set_unit_tires(f, {dev: dict(tire_l=None, perf_system=None)})
        check("  ... a blank clears it", dev not in lv.read_log_notes(f)["tires"])
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)

    print("10. inflates and deflates at about 0 PSI are ignored (Yuval 25.11)")
    zero = dict(dir="inflate", p0=0.1, p1=1.2, rate=0.6, flow=110.0)
    check("a run under 3 PSI the whole way is left out, even when it moved", (pt.run_problem(zero) or "").startswith("around 0 PSI"),
          pt.run_problem(zero))
    check("  ... and a real one is not", pt.run_problem(dict(dir="inflate", p0=30.0, p1=33.0, rate=2.0, flow=90.0)) is None)
    t3 = np.arange(0.0, 120.0001, 0.1)
    pz = pt.local_rates(t3, 0.5 + 6.0 * t3 / 60.0, [], [], dict(kind="INF", t_flow=0.0, t_end=120.0))
    check("rates below 3 PSI are dropped from a run that starts at 0.5 PSI", pz and min(q[0] for q in pz) >= lv.PERF_MIN_PSI,
          f"{len(pz)} fits from {pz[0][0]} PSI")

    print("11. a run's curve: when it passed each pressure (the Data Center's similar runs, 29.11)")
    import random

    def seg(c, a, b):                       # the Worker's timeAt: straight between the curve's points
        def at(p):
            for (pa, ta), (pb, tb) in zip(c, c[1:]):
                if min(pa, pb) <= p <= max(pa, pb):
                    return ta if pa == pb else ta + (tb - ta) * (p - pa) / (pb - pa)
        return at(b) - at(a)
    t4 = np.arange(0.0, 60.0001, 0.05)
    cd = lv.run_curve(t4, 120.0 - 30.0 * t4 / 60.0, dict(kind="DEF", t_flow=0.0, t_end=60.0, p0=120.0, p1=90.0))
    s = seg(cd, 110.0, 100.0)
    check("a steady deflate 120 -> 90 PSI over 60 s: 110 -> 100 took 20 s", abs(s - 20.0) <= 0.2, f"{s:.2f} s, {len(cd)} points")
    ci = lv.run_curve(t4, 30.0 + 6.0 * t4 / 60.0, dict(kind="INF", t_flow=0.0, t_end=60.0, p0=30.0, p1=36.0))
    s = seg(ci, 31.0, 35.0)
    check("  ... a steady inflate 30 -> 36 PSI over 60 s: 31 -> 35 took 40 s", abs(s - 40.0) <= 0.2, f"{s:.2f} s")
    rnd = random.Random(7)
    pn = 120.0 - 30.0 * t4 / 60.0 + np.array([rnd.gauss(0.0, 0.15) for _ in t4])
    cn = lv.run_curve(t4, pn, dict(kind="DEF", t_flow=0.0, t_end=60.0, p0=120.0, p1=90.0))
    one_way = all(b[0] <= a[0] and b[1] >= a[1] for a, b in zip(cn, cn[1:]))
    s = seg(cn, 110.0, 100.0)
    check("  ... with noise (0.15 PSI) the curve stays one-way and the time stays right", one_way and abs(s - 20.0) <= 0.5,
          f"{s:.2f} s")
    check("  ... a run under 3 PSI has no curve",
          lv.run_curve(t4, 0.5 + t4 / 60.0, dict(kind="INF", t_flow=0.0, t_end=60.0, p0=0.5, p1=1.5)) == [])
    planner_engine()
    print(f"\n{N_OK} OK, {N_FAIL} FAIL")
    return 1 if N_FAIL else 0


def planner_engine():
    """The online Test Planner (cloud/site/js/plan_engine.js) times steps on the same maps: it must agree with
    flow_s to 0.1 s, both directions, inside and past the measured span (needs node; skipped without it)."""
    import json
    import shutil
    import subprocess
    if not shutil.which("node"):
        print("  (node not found: the Test Planner check is skipped)")
        return
    rates = json.loads((ROOT / "tools" / "Perf" / "rates.json").read_text(encoding="utf-8"))
    cases = []
    for s, v in rates["systems"].items():
        for d in ("inflate", "deflate"):
            m = v.get(d)
            if not m or not m.get("kp"):
                continue
            lo, hi = m["span"]
            L = m.get("tire_l_med") or 70.0
            for a, b in ((lo + 0.5, hi - 0.5), (lo + 2, lo + 6), (lo - 2, hi + 2)):
                p0, p1 = (a, b) if d == "inflate" else (b, a)
                for T in (None, 30.0):
                    cases.append(dict(s=s, d=d, p0=p0, p1=p1, T=T, L=L, py=pt.flow_s(pt.per_tire(m, L), p0, p1, T)))
    eng = (ROOT / "cloud" / "site" / "js" / "plan_engine.js").as_posix()
    js = (f"const E=require({json.dumps(eng)});const r={json.dumps(rates['systems'])};const c={json.dumps(cases)};"
          "console.log(JSON.stringify(c.map(x=>E.flowS(r[x.s][x.d],x.p0,x.p1,x.T,x.L))))")
    out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
    bad = [c for c, j in zip(cases, out) if not ((c["py"] is None and j is None) or
                                                (c["py"] is not None and j is not None and abs(c["py"] - j) < 0.1))]
    check("the Test Planner's engine (plan_engine.js) times steps as flow_s does", not bad,
          f"{len(cases)} cases" + (f", {len(bad)} differ" if bad else ""))


if __name__ == "__main__":
    sys.exit(main())
