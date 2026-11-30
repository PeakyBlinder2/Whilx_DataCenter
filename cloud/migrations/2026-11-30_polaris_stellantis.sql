-- 30.11, later the same day (Yuval): "switch hila to Polaris Stellantis for now". The double BD-07 system is named
-- "Polaris Stellantis"; "Hila" (migrations/2026-11-30_hila_scania.sql, already run) becomes it. Run ONCE on the live D1:
--   npx wrangler d1 execute whilx-datacenter --remote --file migrations/2026-11-30_polaris_stellantis.sql

UPDATE systems SET id = 'Polaris Stellantis' WHERE id = 'Hila';
INSERT OR IGNORE INTO systems (id, kind, vehicle) VALUES ('Polaris Stellantis', 'Private', 'Polaris & Stellantis');
UPDATE runs SET system = 'Polaris Stellantis' WHERE system = 'Hila';
UPDATE log_edits SET perf_system = 'Polaris Stellantis' WHERE perf_system = 'Hila';
UPDATE logs SET row = REPLACE(row, '"Hila"', '"Polaris Stellantis"') WHERE row LIKE '%"Hila"%';
UPDATE logs SET systems = REPLACE(systems, 'Hila', 'Polaris Stellantis') WHERE systems LIKE '%Hila%';
