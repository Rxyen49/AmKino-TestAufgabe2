-- Im Projektordner ausführen: sqlite3 titel.db ".read titel_import.sql"
.bail on
PRAGMA foreign_keys = ON;
BEGIN TRANSACTION;

-- Die Datei einmal lesen und jedes JSON-Objekt als eigene Zeile bereitstellen.
CREATE TEMP TABLE quelle AS
SELECT value AS eintrag
FROM json_each(CAST(readfile('titel.json') AS TEXT));

-- Die ID aus der Quelle unterscheidet auch gleichnamige Filme und Serien.
CREATE TABLE IF NOT EXISTS titel (
    id        INTEGER PRIMARY KEY,
    name      TEXT NOT NULL,
    jahr      INTEGER,
    art       TEXT NOT NULL,
    laufzeit  INTEGER,
    bewertung REAL
) STRICT;

-- Jedes Genre gibt es nur einmal. Die Zwischentabelle verbindet es mit Titeln.
CREATE TABLE IF NOT EXISTS genres (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
) STRICT;

CREATE TABLE IF NOT EXISTS titel_genres (
    titel_id INTEGER NOT NULL REFERENCES titel(id),
    genre_id INTEGER NOT NULL REFERENCES genres(id),
    PRIMARY KEY (titel_id, genre_id)
) STRICT;

-- Leerzeichen am Rand entfernen und Dezimalkommas für REAL ersetzen.
-- Fehlende Werte bleiben NULL. Bekannte IDs werden beim erneuten Import aktualisiert.
INSERT INTO titel (id, name, jahr, art, laufzeit, bewertung)
SELECT eintrag ->> 'id', trim(eintrag ->> 'name'), eintrag ->> 'year',
       eintrag ->> 'kind', eintrag ->> 'runtime', replace(eintrag ->> 'rating', ',', '.')
FROM quelle
WHERE true
ON CONFLICT(id) DO UPDATE SET
    name = excluded.name, jahr = excluded.jahr, art = excluded.art,
    laufzeit = excluded.laufzeit, bewertung = excluded.bewertung;

-- Die Genrelisten auflösen und bisher unbekannte Genres ergänzen.
INSERT INTO genres (name)
SELECT DISTINCT genre.value
FROM quelle CROSS JOIN json_each(eintrag, '$.genres') AS genre
WHERE true
ON CONFLICT(name) DO NOTHING;

-- Nur die Zuordnungen der eingelesenen Titel ersetzen, auch bei leeren Listen.
DELETE FROM titel_genres WHERE titel_id IN (SELECT eintrag ->> 'id' FROM quelle);
INSERT INTO titel_genres (titel_id, genre_id)
SELECT eintrag ->> 'id', genres.id
FROM quelle CROSS JOIN json_each(eintrag, '$.genres') AS genre
JOIN genres ON genres.name = genre.value;

-- Erst nach erfolgreichem Import alle Änderungen gemeinsam speichern.
DROP TABLE temp.quelle;
COMMIT;
