# Whilx Data Center

The data and the tools working on it: every log with its analysis, the inflate / deflate performance maps, the tire
shapes library, and the online Data Center. Split out of Whilx_Software on 2026-11-29 (from its commit `1e2a323`;
the earlier history of these files is there).

| Part | What |
|---|---|
| `cloud/` | The online Data Center: one Cloudflare Worker (site + API, D1 + R2). See `cloud/README.md` |
| `tools/DataCenter/` | The laptop Data Center (port 5080): the store of logs, pages and records; sends them to the cloud |
| `tools/Hub/` + `TOOLS.bat` | The tool page (port 5070): every tool, a log picker, the checks |
| `perf_tool.py`, `tools/Perf/` | Inflate / deflate performance: maps in PSI*L/min per system, step times, weekly sync |
| `tools/TireShape/` | The tire shapes library, its catalog and reports |
| `tools/ArchRef/` | The System Architecture pages, one a project (Polaris WP2 first): `sar.py` merges the shared deck and each project's SRS into its page; the page lives in the online Data Center (`/projects/<id>/`), saved as commits (title, details, owner, files). Skill `arch-ref` |
| `log_viewer.py`, `tire_shape.py`, `tire_profiles.py`, `tire_predict.py` | The analysis (log pages, tire shapes, predictions) |
| `whilx_paths.py` | Where the two repos are (side by side in `Software/`, beside `LOGS/`) |
| `to_software.py` | Copies the analysis to Whilx_Software |

## With Whilx_Software

Both repos sit side by side (`Software/Whilx_Software`, `Software/Whilx_DataCenter`); RUN.bat clones this one when it
is missing and pulls it at every start. `WHILX_SOFTWARE` / `WHILX_DC` point elsewhere when needed.

- **The analysis is edited here.** Whilx_Software keeps an identical copy of `log_viewer.py`, the three tire tools and
  `whilx_paths.py`, so the dashboard makes every log's page offline. After a change: `py to_software.py`, then commit
  the copies there. `py to_software.py --check` (one of the TOOLS.bat checks) says when they differ.
- **The tools here use the software's** `dash/` (config, units, systems) and `tools/Algo` (log reading, the algorithms).
- **The dashboard draws on the Data Center:** each log goes to the laptop Data Center after its pop-up; its runs go
  into the performance store (`perf_tool.py --add`); at every start it pulls the new tire shapes and performance maps
  from the online Data Center (`dash/dc_pull.py`), which it uses when this repo is not on the laptop.
