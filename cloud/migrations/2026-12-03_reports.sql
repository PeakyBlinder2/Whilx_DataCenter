-- Reports (03.12): an analysis across several logs (tools/Reports/*.py on a laptop), its page in R2 reports/<id>.html.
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
