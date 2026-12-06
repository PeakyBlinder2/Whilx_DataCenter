-- 06.12: the home page assistant keeps each person's chats (src/ask.ts); the page shows their last ones folded.
-- Run once on the live D1 with Yuval's go:
--   npx wrangler d1 execute whilx-datacenter --remote --file migrations/2026-12-06_chats.sql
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
