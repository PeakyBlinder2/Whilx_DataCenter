-- Run once on the live D1 with Yuval's go:
--   npx wrangler d1 execute whilx-datacenter --remote --file migrations/2026-12-01_test_plans.sql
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
