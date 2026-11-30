"""The deck, as page layout: which slide becomes which page, its columns, sections and lines.

This is the hand-kept translation of `System Architecture Reference.pptx`: the shared Whilx template, the
same pages and lines for every project (Yuval, 29.11). A project's own values are its SEED below, never
in the layout: a new project starts blank. A line a project doesn't use gets `f.<fid>.na = "yes"`. When a slide gains or loses a
line, a section or a page, change it here (sar.py check lists what changed in the deck), then run
sar.py build. Ids (fid, sid) are permanent: the page's history is keyed on them, so never reuse or rename
one; add a new id for a new line.

Helpers (passed in by sar.py):
  F(fid, label, t="text"|"select"|"long"|"tw", opts=None, bind=(table, first-column text, column))
      a line, its value from the project's seed; `bind` keeps the value in an SRS table cell (the Excel view), so both show one value.
  SEC(sid, title, items=[fid...], kind="fields"|"tires"|"logs"|"files", table=None)
  LIST(sid, title, [(label, yes?), ...])     a yes / no list (Features, Brain)
  PAGE(pid, title, [(column title, [sid...]), ...], nav=[pid|None] * 3, table=show Excel icon)
  v                                          the flat value map (for file slots and the like)
"""

COMPRESSORS = ["BD07", "BD08", "ARB-single", "ARB-Dual", "New Comp"]
YN = ["Y", "N"]


# Each project's starting values, keyed by field id (a line's value) or by full key ("page.home.title",
# "f.<fid>.na"). Polaris's are exactly what the layout held before 29.11, so its imports bring no change.
SEEDS = {
    "polaris": {
        "page.home.title": "Polaris WP2 · Single Wheel Bench",
        "pr_dyn": "33–35 PSI", "pr_off": "20–35 PSI",
        "tire": "29x9-14 · 32x10-15 · 30x10-15 (configs A, B, C)", "tire_vol": "57.3–72.2", "tire_vol_t": "Tested",
        "units": "6 (3 wheel configs × 2)", "tdate": "Bench test by 27/04/2027 (mid-April proposed)",
        "f.tweight.na": "yes",          # Polaris has no target weight (Yuval, 26.11 / 29.11)
        "test_plan": "polaris",
    },
}


def build_pages(F, SEC, LIST, PAGE, v, seed):
    # Slide 1: System Name (home); the title is the project's (seed page.home.title)
    PAGE("home", seed.get("page.home.title", "System Name"), [
        ("Performance to test", [
            SEC("dyn", "Dynamic", [F("pr_dyn", "Pressure range"),
                                   F("inf_dyn", "Inflate time", t="tw"),
                                   F("def_dyn", "Deflate time", t="tw")]),
            SEC("off", "Offroad", [F("pr_off", "Pressure range"),
                                   F("inf_off", "Inflate time", t="tw"),
                                   F("def_off", "Deflate time", t="tw")]),
            SEC("up", "Uptime", []),
            SEC("end", "Endurance", [
                F("max_speed", "Max speed (mph)", bind=("cust", "Design speed (endurance)", 1)),
                F("max_time", "Max time (hours)")]),
        ]),
        ("Parameters & Features", [
            SEC("pv", "Pressure & Volume", [
                F("tire", "Tire"),
                F("tire_vol", "Tire volume (L)"),
                F("tire_vol_t", "Volume", "select", ["Tested", "Not tested"])]),
            SEC("tb", "Test Bounds", [
                F("tb_p", "Pressure range (PSI)"),
                F("tb_load", "Load range (kN)", bind=("cust", "Testing loads", 1)),
                F("tb_speed", "Speed range (mph)", bind=("cust", "Testing speeds", 1))]),
            LIST("feat", "Features", [("Distance: Tire Shape & Load Detection", True),
                                      ("Leak = Leak Detection + Mechanism", True),
                                      ("External TPMS", False),
                                      ("Cellular / Cloud Support", False)]),
        ]),
        ("Project", [
            SEC("gen", "General", [
                F("units", "Units to build"),
                F("tdate", "Target date"),
                F("cost", "Target cost per system")]),
            SEC("key", "Key Points", [
                F("design_to", "Design to", "select", ["Performance", "Weight", "Demo"]),
                F("must", "Client must see", t="long"),
                F("wants", "Client wants to see", t="long")]),
            SEC("files", "Files", ["sow", "plan"], kind="files"),
        ]),
    ], nav=["engineering", "calculators", "product", "testplan"])   # Test Plan button added 24.11
    v["file.sow.label"] = "SOW"
    v["file.plan.label"] = "Test Plan"

    # Slide 2: Engineering
    PAGE("engineering", "Engineering", [
        ("Mechanical & Pneumatics", [
            SEC("mg", "General", [
                F("wlimit", "Weight limit?", "select", YN),
                F("tweight", "Target weight (kg)")]),   # back 29.11: a template line; Polaris marks it not used
            SEC("tire_s", "Tire", kind="tires", table="hw"),
            SEC("lock", "Locking Mechanism", [F("lock_kmh", "Max km/h"), F("lock_type", "Type")]),   # 29.11: was Inflate / Deflate
        ]),
        ("Electrical", [
            SEC("bat", "Battery Pack", [
                F("bat_v", "Voltage", bind=("elec", "#PWR-1", 2)),
                F("bat_c", "Capacity", bind=("elec", "#PWR-6", 2)),
                F("bat_tech", "Technology", bind=("elec", "#PWR-11", 2)),
                F("bat_cell", "Cell"), F("bat_struct", "Structure")]),
            LIST("brain", "Brain", [("Pressure 30bar", True), ("IMU", True),
                                    ("Batteries Monitor", True), ("Current Sense", True),
                                    ("Distance Sense", True), ("CANBUS", True)]),
            SEC("power", "Power", []),
        ]),
        ("System", [
            SEC("sg", "General", [
                F("comp", "Type of compressor", "select", COMPRESSORS),
                F("n_comp", "Number of compressors", bind=("elec", "#PWR-21", 2)),
                F("n_bat", "Number of batteries", bind=("elec", "#PWR-18", 2))]),
            SEC("sup", "Uptime", []),
            SEC("res", "Resolution", [F("res_p", "Pressure (PSI)")]),
        ]),
    ], nav=[None, "testplan", "logs"], table=True)

    # Slide 3: Logs
    PAGE("logs", "Logs", [("", [SEC("last", "Last Logs", kind="logs", table="tp"),
                                LIST("todo", "To add", [("Snapshot of what happened in the log", False),
                                                        ("Filter – tire shape, performance, pressure ranges, systems", False),
                                                        ("Performance indicator – compared to last, compared to SOW", False)])])],
         nav=[None, None, None], table=True)

    # Slide 4: Product & Project (lines shared with Engineering are the same field ids: one value)
    # 29.11 (deck 24.11): three headings; client / RnD sections start empty, the team adds lines
    PAGE("product", "Product & Project", [
        ("User Requirements", [SEC("kpi", "Requirement · KPI", [
            F("kpi_acc", "Pressure accuracy (PSI)", bind=("cust", "Pressure accuracy", 1)),
            F("kpi_step", "Pressure step per command (PSI)", bind=("cust", "Pressure delta (command)", 1)),
            F("kpi_rep", "Repetitions per test", bind=("cust", "Repetitions per test", 1)),
            F("kpi_rep2", "Bench test report", bind=("cust", "Bench test report", 1))])]),
        ("Client inputs to check", [SEC("cin", "", [])]),
        ("RnD inputs to verify", [SEC("rnd", "", [])]),
    ], nav=[None, None, "testplan"], table=True)   # the third button reads "Test Plan" since 24.11 (was a blank jump to Logs)

    # The Calculators button on slide 1 has no slide: the page draws it itself.
    PAGE("calculators", "Calculators", [], nav=[None, None, None])
    seed_calc(v)   # the Energy calculator's inputs (29.11), saved on the page with history; keys calc.*

    # Slide 5: Test Plan (new 24.11). Days, steps and measured logs live on the page (Yuval, 29.11); the
    # first version is seeded from the slide. Keys: plan.*, day.<d>.*, step.<s>.*, run.<r>.*
    PAGE("testplan", "Test Plan", [], nav=[None, None, None])
    seed_test_plan(v, seed.get("test_plan"))


def seed_calc(v):
    # Energy calculator (slide 3). calc.cell_a blank = the cell's max current is not checked.
    v.update({"calc.amp": "6", "calc.volt": "12", "calc.n": "1", "calc.sec": "240", "calc.inflates": "10",
              "calc.cell_v": "3.2", "calc.cell_ah": "3.2", "calc.cell_a": "", "calc.dod": "80"})


def seed_test_plan(v, which=None):
    v.update({"plan.location": "", "plan.amp_inf": "6", "plan.amp_def": "0.67", "plan.amp_idle": "0.13",
              "plan.pack_ah": "3.2", "plan.low": "20", "plan.days.items": "d1,d2,d3"})
    if which != "polaris":   # a new project: one empty day
        v.update({"plan.days.items": "d1", "day.d1.name": "Day 1", "day.d1.events": ""})
        return
    steps = [("Speed Up", "30 km/h", "Idle", 30, 0, 120), ("Inflate", "33->35 PSI", "Inflate", 30, 0, 60),
             ("Deflate", "35->33 PSI", "Deflate", 30, 0, 5), ("Tire Shape", "Algo test", "Idle", 30, 0, 60),
             ("Load Up", "", "Idle", 30, 3, 120), ("Deflate Offroad", "35->20 PSI", "Deflate", 30, 3, 30),
             ("Inflate Offroad", "20->35 PSI", "Inflate", 30, 3, 240)]
    for d, name, events in (("d1", "Day 1", "30 KM/H Dynamic + Offroad + Tire shape\n60 KM/H Offroad"),
                            ("d2", "Day 2", ""), ("d3", "Day 3", "")):
        v[f"day.{d}.name"] = name
        v[f"day.{d}.events"] = events
    ids = []
    for i, (n, desc, typ, sp, ld, sec) in enumerate(steps, 1):
        sid = f"d1s{i}"
        ids.append(sid)
        v.update({f"step.{sid}.name": n, f"step.{sid}.desc": desc, f"step.{sid}.type": typ,
                  f"step.{sid}.speed": str(sp), f"step.{sid}.load": str(ld), f"step.{sid}.sec": str(sec)})
    v["day.d1.steps.items"] = ",".join(ids)
