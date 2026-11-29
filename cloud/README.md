# Online Whilx Data Center

The website version of the laptop Data Center (`tools/DataCenter/data_center.py`). It is one Cloudflare Worker
(`whilx-datacenter`) that serves both the site (`site/`) and its API (`src/index.ts`), and it is separate from the
relay Worker, so deploying it never touches the bus view.

| Part | What |
|---|---|
| `site/` | Pages: Home (Whilx animation), Logs, Log (its stored analysis page), Systems, System (customer requirements, updates, budget, its logs), Downloads (Dashboard / Full), Profile (name, group, skin, Developer's view-as-viewer) |
| `src/index.ts` | API and files; sign-in by name |
| `schema.sql` | D1 tables: people (the staff list), profiles, logs, systems, downloads |
| R2 `whilx-datacenter` | `logs/<id>/` log + view.html + record.json; `packages/*.zip` |

**Who sees what** (Yuval 26.11: "sign in is just by name for now", no mail, no verification, no Cloudflare login)
- **Sign-in**: a person picks their name from the staff list (D1 `people`) and a cookie remembers it. There's no
  password, so anyone who knows the address can pick any name.
- **Developer**: `people.developer = 1`. Sees everything, edits systems and the staff list (Profile page), gets
  both downloads, and can view the site as a viewer.
- **Viewer**: everyone else on the list, in their group. Engineering can download logs and the Full package;
  Business gets the Dashboard package only.
- **Skins**: one per person. Whilx is the default (light Halva, cyan accent); the others are Aurora, Daylight,
  Halva and Halva night.
- **Laptops**: the only ones that can add data, with the upload token.

**How logs get here**: the local Data Center sends every log it takes in (`tools/DataCenter/cloud_push.py`; it
stays off until `dash/config.yaml data_center.cloud_url` and `dash/.datacenter_token` are set). To
send the backlog, run `py tools/DataCenter/cloud_push.py`.

**Downloads**: run `py tools/Release/make_packages.py --upload`. It packages a committed version only:
- **Dashboard**: dash, tools (without analysis results), programs, the .bat files and the laptop scripts.
- **Full**: the whole repo.

**Size cap** (Yuval 26.11: "aim for up to 7GB"): developers see an alert bar on every page from `STORE_WARN_GB`
(6). Above `STORE_MAX_GB` (7), new logs and packages are refused with 507. Both are set in `wrangler.toml [vars]`.
R2 is free up to 10 GB; 112 logs take about 260 MB.

**Uploads** are raw: one `PUT /api/ingest/<id>/<file>` per file, streamed into R2, then a small `POST /api/ingest`
with the index row (the free plan's ~10 ms CPU can't decode base64). Laptop clients send a User-Agent
(Cloudflare blocks Python's default, error 1010) and use certifi (the Windows store fails the chain).

**Live** since 26.11: `https://whilx-datacenter.yuval-610.workers.dev`. D1 `64b53b4d-…` (EEUR), R2 `whilx-datacenter`.

## Systems: similar runs (29.11)

A system page asks for an inflate or a deflate between two pressures (`GET /api/systems/<id>/runs?kind=&from=&to=`)
and lists every run of that system that went through them, with the time that part took in that very run, read off
the run's curve (when it passed each 0.5 PSI: `log_viewer.run_curve`, in every record since SUMMARY_V 2). The runs are
the D1 `runs` table, written from each log's record on upload (`cloud_push.runs_of`, `upload.js runsOf`). A run that
stopped within 0.25 PSI of a level counts as going all the way; runs covering at least 1 PSI or 25 % of the range are
listed below as partial (both first guesses). Old logs: `py tools/DataCenter/data_center.py --records` remakes their
records (pages kept), then `py tools/DataCenter/cloud_push.py --force --record-only` sends them.

## Tire shapes and maps for the dashboards (29.11)

The laptop Data Center sends the shapes library and `rates.json` (`cloud_push.push_blobs`, after each change) to
`PUT /api/blob/<key>` (R2 + D1 `blobs`); every dashboard pulls the new ones at its start (`GET /api/pull`,
`GET /api/blob/<key>`, the upload token; Whilx_Software `dash/dc_pull.py` into `dash/dc_cache/`).

## Dev (no account needed)

```
cd cloud
npm install
npx wrangler d1 execute whilx-datacenter --local --persist-to .wrangler/state --file schema.sql
npx wrangler dev --local --persist-to .wrangler/state --port 8790
```
`cloud/.dev.vars` (git-ignored) holds `DEV_USER`, `DEVELOPERS` and `UPLOAD_TOKEN`. Push test logs with
`py tools/DataCenter/cloud_push.py --url http://127.0.0.1:8790 --token <UPLOAD_TOKEN>`.

## Live (26.11)

`https://whilx-datacenter.yuval-610.workers.dev`: D1 `64b53b4d-…` (EEUR), R2 `whilx-datacenter`, secret
`UPLOAD_TOKEN` (the same value as `dash/.datacenter_token`, in the repo). The laptop's `dash/config.yaml
data_center.cloud_url` points here. Deploy with `npx wrangler deploy` from `cloud/`
(Yuval's go). The first names go into the staff list with
`npx wrangler d1 execute whilx-datacenter --remote --command "INSERT INTO people ..."`;
after that a Developer edits the list on the Profile page.

Later, real sign-in: Cloudflare Access, or a password per person. The own domain is task T040.

## Next phases

- **P2**: system picker (Private/Heavy), tire list, performance PSI/min against pressure and temperature (from
  PerfStore), task list per viewer, the System Architecture page, editable window layout per person.
- **P3**: reports comparing a segment of one log with another, the simulations page, the tools on stored data.
- **P4**: AI query center (a Claude API chat on the Worker over D1/R2), GitHub center (releases, downloads).
