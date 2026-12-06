-- The online Data Center's tables (D1). Apply: npx wrangler d1 execute whilx-datacenter -c datacenter/wrangler.toml --file datacenter/schema.sql [--local|--remote]
-- Safe to run again: every statement is IF NOT EXISTS / OR IGNORE.

-- The staff list: the sign-in drop-down (Yuval 26.11: sign in by name only, no mail, no verification).
CREATE TABLE IF NOT EXISTS people (
  name      TEXT PRIMARY KEY,
  grp       TEXT NOT NULL DEFAULT 'Engineering',  -- Engineering | Business
  developer INTEGER NOT NULL DEFAULT 0,           -- 1 = Developer mode
  added     TEXT NOT NULL
);

-- One row a person who signed in: their look and page layouts.
CREATE TABLE IF NOT EXISTS profiles (
  name     TEXT PRIMARY KEY,                      -- people.name
  skin     TEXT NOT NULL DEFAULT 'whilx',         -- whilx | dark (Aurora) | light (Daylight) | halva | halva-night
  layout   TEXT NOT NULL DEFAULT '{}',            -- JSON: per page, window positions and sizes (P2)
  view_as  TEXT NOT NULL DEFAULT '',              -- a developer previewing the viewer's site: 'viewer'
  created  TEXT NOT NULL,
  seen     TEXT NOT NULL,
  prev_seen TEXT NOT NULL DEFAULT ''              -- the visit before this one (home page: logs added since)
);
-- Added 26.11 to a live table: ALTER TABLE profiles ADD COLUMN prev_seen TEXT NOT NULL DEFAULT '';  (once, already run)

-- One row a log: the local Data Center's index row (data_center.row_of) + where its files sit in R2 (logs/<id>/).
CREATE TABLE IF NOT EXISTS logs (
  id        TEXT PRIMARY KEY,                     -- data_center.log_id: start yymmdd_HHMMSS + units
  date      TEXT, start TEXT, title TEXT, campaign TEXT, type TEXT,
  units     TEXT,                                 -- "654B30,6553F4"
  systems   TEXT,                                 -- "Stellantis BD-07x2"
  row       TEXT NOT NULL,                        -- JSON, the whole index row
  files     TEXT NOT NULL,                        -- JSON {name: bytes}
  uploaded  TEXT NOT NULL,
  by        TEXT NOT NULL DEFAULT ''              -- which laptop sent it
);
CREATE INDEX IF NOT EXISTS logs_date ON logs(id DESC);

-- One row a Whilx system: its page (customer requirements, updates, budget).
CREATE TABLE IF NOT EXISTS systems (
  id       TEXT PRIMARY KEY,                      -- the name in dash/perf_systems.json
  kind     TEXT NOT NULL DEFAULT 'Private',       -- Private | Heavy
  vehicle  TEXT NOT NULL DEFAULT '',
  reqs     TEXT NOT NULL DEFAULT '',              -- customer requirements
  updates  TEXT NOT NULL DEFAULT '[]',            -- JSON [{at, by, text}]
  budget   TEXT NOT NULL DEFAULT '',
  edited   TEXT NOT NULL DEFAULT '',
  edited_by TEXT NOT NULL DEFAULT '',
  compressor TEXT, count INTEGER                  -- 30.11: its compressor (Engineering > Compressors) x how many
);
INSERT OR IGNORE INTO systems (id, kind, vehicle) VALUES
  ('Polaris Stellantis', 'Private', 'Polaris & Stellantis'),
  ('Stellantis BD-07x3', 'Private', 'Stellantis'),
  ('Scania', 'Heavy', 'Scania & Egged');
-- 30.11 the compressor a system is built on, and how many (Performance analysis: its current points x count).
-- Added to the live table (once): ALTER TABLE systems ADD COLUMN compressor TEXT; ALTER TABLE systems ADD COLUMN count INTEGER;
UPDATE systems SET compressor = 'BD-07', count = 2 WHERE id = 'Polaris Stellantis' AND compressor IS NULL;
UPDATE systems SET compressor = 'BD-07', count = 3 WHERE id = 'Stellantis BD-07x3' AND compressor IS NULL;
UPDATE systems SET compressor = 'ARB-Single', count = 1 WHERE id = 'Scania' AND compressor IS NULL;
-- One row a project: its System Architecture page (30.11, the arch-ref merge). The page itself is in R2 at
-- projects/<id>/page.html (its head = the last commit id inside it), with a copy a day in projects/<id>/old/.
-- Added 30.11 to the live D1: this CREATE once (migrations/2026-11-30_projects.sql).
CREATE TABLE IF NOT EXISTS projects (
  id         TEXT PRIMARY KEY,                    -- polaris
  title      TEXT NOT NULL,                       -- Polaris WP2
  system     TEXT NOT NULL DEFAULT '',            -- a systems.id: its logs are the page's Data Center logs
  created_by TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT '',
  head       TEXT NOT NULL DEFAULT '',            -- the page's last commit id: a save must start from it
  head_by    TEXT NOT NULL DEFAULT '',
  head_at    TEXT NOT NULL DEFAULT '',
  size       INTEGER NOT NULL DEFAULT 0,
  fresh      INTEGER NOT NULL DEFAULT 0,          -- made on the site, not saved yet: the page asks for its title
  head_msg   TEXT NOT NULL DEFAULT '',            -- the last commit's title (the project card shows it)
  commits    INTEGER NOT NULL DEFAULT 0,          -- how many commits the page holds
  logos      TEXT NOT NULL DEFAULT '[]',          -- [{k, name, size}]: R2 projects/<id>/logos/<k>
  files_size INTEGER NOT NULL DEFAULT 0,          -- files added with commits (projects/<id>/files/) + logos
  reqs       TEXT NOT NULL DEFAULT '',            -- 06.12: customer requirements (from the SoW), moved here from systems
  budget     TEXT NOT NULL DEFAULT ''             -- 06.12: budget lines, spent, left
);
-- 30.11 Stellantis BD-07x2 -> Hila, Egged ARB-Singlex1 -> Scania: run once on the live D1,
--   migrations/2026-11-30_hila_scania.sql (the system pages keep their text; logs, runs and edits follow);
--   then Hila -> Polaris Stellantis ("for now"), migrations/2026-11-30_polaris_stellantis.sql.
-- 29.11 Scania merged into Egged (one ARB-Single system), run once on the live D1:
--   DELETE FROM systems WHERE id = 'Scania ARB-Singlex1'; UPDATE systems SET vehicle = 'Egged & Scania' WHERE id = 'Egged ARB-Singlex1';
--   UPDATE runs SET system = 'Egged ARB-Singlex1' WHERE system = 'Scania ARB-Singlex1';
--   UPDATE log_edits SET perf_system = 'Egged ARB-Singlex1' WHERE perf_system = 'Scania ARB-Singlex1';

-- One row a download package (tools/Release/make_packages.py): dashboard | full.
CREATE TABLE IF NOT EXISTS downloads (
  id       TEXT PRIMARY KEY,                      -- <kind>-<version>
  kind     TEXT NOT NULL,                         -- dashboard | full
  version  TEXT NOT NULL,                         -- tag, else the short commit
  commit_  TEXT NOT NULL,
  made     TEXT NOT NULL,
  size     INTEGER NOT NULL,
  note     TEXT NOT NULL DEFAULT ''
);

-- One row a logged inflate or deflate with its curve (29.11): a system page's "similar runs" - which runs went
-- through a pressure range and how long that part took. From each record (cloud_push.runs_of / upload.js runsOf).
CREATE TABLE IF NOT EXISTS runs (
  log_id  TEXT NOT NULL,                          -- logs.id
  unit    TEXT NOT NULL,
  n       INTEGER NOT NULL,                       -- the run's number in its unit's log
  system  TEXT NOT NULL DEFAULT '',               -- the unit's perf_system (dash/perf_systems.json)
  kind    TEXT NOT NULL,                          -- inflate | deflate
  date    TEXT, at TEXT,                          -- dd.mm.yyyy, the time of day it began
  tire    TEXT, tire_l REAL,                      -- the log's tire (size, from the Notes) and the unit's volume [L]
  p0 REAL, p1 REAL, temp REAL, flow REAL, rate REAL,   -- PSI start / end, unit °C, flow s, PSI/min
  curve   TEXT NOT NULL,                          -- JSON [[PSI, s from the flow start], ...] every 0.5 PSI
  temp1   REAL,                                   -- unit °C at the run's end (30.11: Performance analysis)
  PRIMARY KEY (log_id, unit, n)
);
-- Added 30.11 to the live table (once): ALTER TABLE runs ADD COLUMN temp1 REAL; then POST /api/perf/backfill (src/perfmodel.ts)
CREATE INDEX IF NOT EXISTS runs_sys ON runs(system, kind);

-- The tire shapes library and the performance maps (29.11), kept here; every dashboard pulls the new ones at its
-- start (Whilx_Software dash/dc_pull.py). The files are in R2 under the same key.
CREATE TABLE IF NOT EXISTS blobs (
  key     TEXT PRIMARY KEY,                       -- shapes/<id>.json | perf/rates.json
  updated TEXT NOT NULL,
  size    INTEGER NOT NULL
);

-- A log's specs edited on the site (29.11): name, purpose, tire size, tire volume, system. Kept apart from logs.row so a laptop sending
-- the log again (its Notes as they were) never undoes them: every ingest lays them over the incoming row.
CREATE TABLE IF NOT EXISTS log_edits (
  id      TEXT PRIMARY KEY,                       -- logs.id
  name    TEXT, purpose TEXT, tire TEXT,          -- NULL: not edited (the log's own value stands)
  by      TEXT NOT NULL, at TEXT NOT NULL,
  tire_l  REAL, perf_system TEXT,                 -- the tire volume [L] and the system, on every unit of the log
  campaign TEXT, campaign_at TEXT,                -- moved to a campaign (UTC); a laptop's newer move replaces it
  tire_at TEXT                                    -- when the tire was set (UTC); a laptop's newer one replaces it
);
-- Added 29.11 to a live table (once): ALTER TABLE log_edits ADD COLUMN campaign TEXT; ALTER TABLE log_edits ADD COLUMN campaign_at TEXT;
-- Added 29.11 (once): ALTER TABLE log_edits ADD COLUMN tire_at TEXT;   (when the tire was set: the newer of site / laptop stands)

-- The tires listed so far (29.11): a size and its volume; with every size a log carries, the list (GET /api/tires).
CREATE TABLE IF NOT EXISTS tires (
  key     TEXT PRIMARY KEY,                       -- the size without case and spaces (tires.py norm)
  size    TEXT NOT NULL, tire_l REAL NOT NULL,    -- as shown; litres
  by      TEXT, at TEXT
);
-- A size renamed or merged into another: a log carrying the old one reads as the new one.
CREATE TABLE IF NOT EXISTS tire_merged (
  src_key TEXT PRIMARY KEY, src TEXT NOT NULL, dst TEXT NOT NULL, by TEXT, at TEXT
);
-- Added 29.11 to a live table (once, already run): ALTER TABLE log_edits ADD COLUMN tire_l REAL; ALTER TABLE log_edits ADD COLUMN perf_system TEXT;

-- The Engineering database (30.11, src/eng.ts): Electrical / Mechanical / Pneumatics > folders > pages.
CREATE TABLE IF NOT EXISTS eng_folders (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  section TEXT NOT NULL,                          -- electrical | mechanical | pneumatics
  name TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'pages',   -- compressors: its pages carry current rows
  by TEXT, at TEXT
);
CREATE TABLE IF NOT EXISTS eng_pages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  folder_id INTEGER NOT NULL, name TEXT NOT NULL,
  notes TEXT NOT NULL DEFAULT '', data TEXT,      -- data: a free page's table, JSON {cols, rows}
  by TEXT, at TEXT, edited_by TEXT, edited_at TEXT
);
CREATE TABLE IF NOT EXISTS eng_current (          -- a compressor's current at one pressure and temperature tested
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  page_id INTEGER NOT NULL,
  psi REAL NOT NULL, temp_c REAL NOT NULL,
  peak_a REAL, cont_a REAL,                       -- amps: peak and continuous (one may be missing)
  note TEXT NOT NULL DEFAULT '', by TEXT, at TEXT
);
CREATE INDEX IF NOT EXISTS eng_current_page ON eng_current (page_id);
-- Seed (once): Electrical > Compressors with ARB-Single and BD-07 (the names dash/perf_systems.json uses).
INSERT INTO eng_folders (section, name, kind, by, at)
  SELECT 'electrical', 'Compressors', 'compressors', 'seed', '2026-11-30T00:00:00' WHERE NOT EXISTS (SELECT 1 FROM eng_folders WHERE kind = 'compressors');
INSERT INTO eng_pages (folder_id, name, by, at, edited_by, edited_at)
  SELECT f.id, c.name, 'seed', '2026-11-30T00:00:00', 'seed', '2026-11-30T00:00:00'
  FROM eng_folders f, (SELECT 'ARB-Single' AS name UNION ALL SELECT 'BD-07') c
  WHERE f.kind = 'compressors' AND NOT EXISTS (SELECT 1 FROM eng_pages p WHERE p.folder_id = f.id AND p.name = c.name);

-- The Test Planner's library (30.11, src/plans.ts): one row a saved plan. data = {settings, days: [{..., steps, runs}]}.
-- Added to the live D1 once: migrations/2026-12-01_test_plans.sql.
CREATE TABLE IF NOT EXISTS test_plans (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  title      TEXT NOT NULL,
  system     TEXT NOT NULL DEFAULT '',            -- systems.id: its maps give the times
  project    TEXT NOT NULL DEFAULT '',            -- projects.id, or none
  by         TEXT NOT NULL DEFAULT '', at TEXT NOT NULL DEFAULT '',
  edited_by  TEXT NOT NULL DEFAULT '', edited_at TEXT NOT NULL DEFAULT '',   -- a save must start from edited_at
  data       TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS test_plans_sys ON test_plans (system);

-- Every page's own version control (01.12, src/history.ts): a system page's and a test plan's commits, each with the
-- page as it stood after it. Added to the live D1 once: migrations/2026-12-01_page_commits.sql.
CREATE TABLE IF NOT EXISTS page_commits (
  id    INTEGER PRIMARY KEY AUTOINCREMENT,
  page  TEXT NOT NULL,                            -- system:<systems.id> | plan:<test_plans.id>
  at    TEXT NOT NULL, by TEXT NOT NULL DEFAULT '',
  msg   TEXT NOT NULL DEFAULT '',                 -- written from the change
  note  TEXT NOT NULL DEFAULT '',                 -- typed with the save (optional)
  snap  TEXT NOT NULL                             -- JSON: the page as it stood after this commit
);
CREATE INDEX IF NOT EXISTS page_commits_page ON page_commits (page, id);

-- Reports (03.12): an analysis across several logs, its page in R2 reports/<id>.html.
-- Added to the live D1 once: migrations/2026-12-03_reports.sql.
CREATE TABLE IF NOT EXISTS reports (
  id       TEXT PRIMARY KEY,                     -- yymmdd_<words>, as the laptop names it
  title    TEXT NOT NULL,
  campaign TEXT NOT NULL DEFAULT '',
  system   TEXT NOT NULL DEFAULT '',
  summary  TEXT NOT NULL DEFAULT '',
  logs     TEXT NOT NULL DEFAULT '[]',           -- JSON: the log ids it read
  made     TEXT NOT NULL DEFAULT '',             -- when the laptop made it
  uploaded TEXT NOT NULL,
  size     INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS chats (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  name     TEXT NOT NULL,                        -- who asked (people.name); each person sees only their own
  title    TEXT NOT NULL DEFAULT '',             -- the first question
  mode     TEXT NOT NULL DEFAULT 'chat',         -- chat (Haiku, low) | report (Sonnet 5.5, medium; guided questions first)
  turns    TEXT NOT NULL DEFAULT '[]',           -- JSON [{q, a, mode, at}], the last 40
  created  TEXT NOT NULL,
  updated  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chats_name ON chats (name, updated);
