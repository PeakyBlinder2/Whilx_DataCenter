-- 30.11 (Yuval): the double BD-07 system is "Hila" (Polaris; it was "Stellantis BD-07x2"), and the one ARB-Single
-- system is "Scania" (it was "Egged ARB-Singlex1", Scania merged into it on 29.11). Run ONCE on the live D1, with
-- Yuval's go:   npx wrangler d1 execute whilx-datacenter --remote --file migrations/2026-11-30_hila_scania.sql
-- A system's page (reqs, updates, budget) moves with it: the row is renamed, not made again.

UPDATE systems SET id = 'Hila', vehicle = 'Polaris & Stellantis' WHERE id = 'Stellantis BD-07x2';
UPDATE systems SET id = 'Scania', vehicle = 'Scania & Egged' WHERE id = 'Egged ARB-Singlex1';
DELETE FROM systems WHERE id IN ('Stellantis BD-07x2', 'Egged ARB-Singlex1', 'Scania ARB-Singlex1');
INSERT OR IGNORE INTO systems (id, kind, vehicle) VALUES ('Hila', 'Private', 'Polaris & Stellantis'), ('Scania', 'Heavy', 'Scania & Egged');

UPDATE runs SET system = 'Hila' WHERE system = 'Stellantis BD-07x2';
UPDATE runs SET system = 'Scania' WHERE system IN ('Egged ARB-Singlex1', 'Scania ARB-Singlex1');
UPDATE log_edits SET perf_system = 'Hila' WHERE perf_system = 'Stellantis BD-07x2';
UPDATE log_edits SET perf_system = 'Scania' WHERE perf_system IN ('Egged ARB-Singlex1', 'Scania ARB-Singlex1');

-- logs.systems is a comma list made from the row's units; the row JSON is renamed too, so an edit (which makes
-- the list again from the row) keeps the new names.
UPDATE logs SET row = REPLACE(REPLACE(REPLACE(row, '"Stellantis BD-07x2"', '"Hila"'), '"Egged ARB-Singlex1"', '"Scania"'), '"Scania ARB-Singlex1"', '"Scania"');
UPDATE logs SET systems = REPLACE(REPLACE(REPLACE(systems, 'Stellantis BD-07x2', 'Hila'), 'Egged ARB-Singlex1', 'Scania'), 'Scania ARB-Singlex1', 'Scania');
