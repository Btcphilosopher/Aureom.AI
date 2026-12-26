.bail on
.read sql/schema.sql
INSERT INTO item (name) VALUES ('first'), ('second');
SELECT '1..2';
SELECT CASE WHEN count(*) = 2 THEN 'ok' ELSE 'not ok' END || ' 1 - rows are stored' FROM item;
INSERT OR IGNORE INTO item (name) VALUES ('first');
SELECT CASE WHEN count(*) = 2 THEN 'ok' ELSE 'not ok' END || ' 2 - names are unique' FROM item;
