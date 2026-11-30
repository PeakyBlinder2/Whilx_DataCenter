-- 30.11: the System Architecture pages move into the Data Center (one row a project, the page in R2). Run once on the
-- live D1 with Yuval's go:  npx wrangler d1 execute whilx-datacenter --remote --file migrations/2026-11-30_projects.sql
CREATE TABLE IF NOT EXISTS projects (
  id         TEXT PRIMARY KEY,
  title      TEXT NOT NULL,
  system     TEXT NOT NULL DEFAULT '',
  created_by TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT '',
  head       TEXT NOT NULL DEFAULT '',
  head_by    TEXT NOT NULL DEFAULT '',
  head_at    TEXT NOT NULL DEFAULT '',
  size       INTEGER NOT NULL DEFAULT 0,
  fresh      INTEGER NOT NULL DEFAULT 0,
  head_msg   TEXT NOT NULL DEFAULT '',
  commits    INTEGER NOT NULL DEFAULT 0,
  logos      TEXT NOT NULL DEFAULT '[]',
  files_size INTEGER NOT NULL DEFAULT 0
);
