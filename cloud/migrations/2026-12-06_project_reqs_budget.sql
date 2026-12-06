-- 06.12: customer requirements and budget move from the system pages to the project pages (Yuval: "relevant for
-- project, not systems"). Each project takes its system's text once; the systems keep theirs (not shown any more).
-- Run once on the live D1 with Yuval's go:
--   npx wrangler d1 execute whilx-datacenter --remote --file migrations/2026-12-06_project_reqs_budget.sql
ALTER TABLE projects ADD COLUMN reqs TEXT NOT NULL DEFAULT '';
ALTER TABLE projects ADD COLUMN budget TEXT NOT NULL DEFAULT '';
UPDATE projects SET reqs = COALESCE((SELECT reqs FROM systems WHERE systems.id = projects.system), '') WHERE reqs = '';
UPDATE projects SET budget = COALESCE((SELECT budget FROM systems WHERE systems.id = projects.system), '') WHERE budget = '';
