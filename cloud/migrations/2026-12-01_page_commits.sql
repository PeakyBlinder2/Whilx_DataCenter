-- 01.12: every page's own version control (src/history.ts): system pages and test plans. Run once on the live D1:
--   npx wrangler d1 execute whilx-datacenter --remote --file migrations/2026-12-01_page_commits.sql
CREATE TABLE IF NOT EXISTS page_commits (
  id    INTEGER PRIMARY KEY AUTOINCREMENT,
  page  TEXT NOT NULL,                            -- system:<systems.id> | plan:<test_plans.id>
  at    TEXT NOT NULL, by TEXT NOT NULL DEFAULT '',
  msg   TEXT NOT NULL DEFAULT '',                 -- written from the change
  note  TEXT NOT NULL DEFAULT '',                 -- typed with the save (optional)
  snap  TEXT NOT NULL                             -- JSON: the page as it stood after this commit
);
CREATE INDEX IF NOT EXISTS page_commits_page ON page_commits (page, id);
