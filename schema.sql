-- Kegel-GPT Datenbankschema (SQLite)
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS spieler (
  id   INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,         -- kanonischer Name, z. B. 'Anna'
  gast INTEGER NOT NULL DEFAULT 0    -- 1 = Gastkegler (kein ständiges Mitglied der Runde)
);

CREATE TABLE IF NOT EXISTS spieler_alias (
  alias      TEXT PRIMARY KEY,       -- Schreibweise auf dem Zettel, z. B. 'Anni'
  spieler_id INTEGER NOT NULL REFERENCES spieler(id)
);

CREATE TABLE IF NOT EXISTS spielabend (
  id     INTEGER PRIMARY KEY,
  datum  TEXT NOT NULL UNIQUE,       -- ISO-Datum 'YYYY-MM-DD'
  quelle TEXT,                       -- Dateiname des Zettel-Fotos
  notiz  TEXT
);

-- Termine ohne Zettel: abgesagt, online, anderes Event, gespielt aber Zettel fehlt (aus dem WhatsApp-Abgleich)
CREATE TABLE IF NOT EXISTS termin (
  datum  TEXT PRIMARY KEY,           -- ISO-Datum
  status TEXT NOT NULL CHECK (status IN ('gespielt_ohne_zettel', 'abgesagt', 'online', 'anderes_event', 'unklar')),
  grund  TEXT,                       -- Begründung in Prosa
  quelle TEXT                        -- z. B. 'WhatsApp'
);

-- Ein Spieler an einem Abend (eine Zeile auf dem Zettel)
CREATE TABLE IF NOT EXISTS ergebnis (
  id              INTEGER PRIMARY KEY,
  spielabend_id   INTEGER NOT NULL REFERENCES spielabend(id),
  spieler_id      INTEGER NOT NULL REFERENCES spieler(id),
  zettel_name     TEXT,              -- Name, wie er auf dem Zettel steht
  volle           INTEGER NOT NULL,  -- Summe der 12 Volle-Würfe
  abraeumen       INTEGER NOT NULL,  -- Summe der Abräum-Slots
  holz            INTEGER NOT NULL,  -- volle + abraeumen
  dortmunder_bild INTEGER NOT NULL,  -- Summe Punkte Dortmunder Bild (kegel * wurfnr)
  gesamt          INTEGER NOT NULL,  -- holz + dortmunder_bild (Endergebnis)
  platz           INTEGER,           -- Platzierung laut Zettel
  gesamt_zettel   INTEGER,           -- Endergebnis, wie es auf dem Zettel steht (bei Rechenfehlern abweichend)
  rechenfehler    INTEGER NOT NULL DEFAULT 0, -- 1 = eine Summe auf dem Zettel passt nicht zu den Einzelwürfen
  unsicher        INTEGER NOT NULL DEFAULT 0, -- 1 = Lesung einzelner Würfe unsicher (Details in bemerkung)
  bemerkung       TEXT,
  UNIQUE (spielabend_id, spieler_id)
);

-- Jeder einzelne Wurf bzw. Abräum-Slot
CREATE TABLE IF NOT EXISTS wurf (
  id          INTEGER PRIMARY KEY,
  ergebnis_id INTEGER NOT NULL REFERENCES ergebnis(id) ON DELETE CASCADE,
  disziplin   TEXT NOT NULL CHECK (disziplin IN ('volle', 'abraeumen', 'dortmunder_bild')),
  nr          INTEGER NOT NULL,      -- Wurfnummer (volle 1-12, dortmunder_bild 1-10) bzw. Slot-Nummer (abraeumen)
  kegel       INTEGER NOT NULL,      -- getroffene Kegel; 0 = Fehlwurf/Gosse; 10 = Kranz, 12 = Kranz mit einem Wurf
  zaehlt      INTEGER NOT NULL DEFAULT 1, -- 1 = zählt; 0 = gestrichen (Volle: die 2 schlechtesten von 12 Würfen)
  punkte      INTEGER NOT NULL,      -- 0 wenn gestrichen; volle/abraeumen: = kegel; dortmunder_bild: kegel * nr
  wuerfe      INTEGER NOT NULL DEFAULT 1, -- tatsächliche Würfe: volle 1, abraeumen 1-4 pro Slot, dortmunder_bild 2 pro Durchgang
  UNIQUE (ergebnis_id, disziplin, nr)
);

CREATE INDEX IF NOT EXISTS idx_wurf_ergebnis ON wurf(ergebnis_id, disziplin, nr);

-- Komfort-View: alles Wichtige in einer Zeile
CREATE VIEW IF NOT EXISTS v_ergebnis AS
SELECT e.id AS ergebnis_id, a.datum, a.id AS spielabend_id, s.name AS spieler, s.id AS spieler_id, s.gast,
       e.zettel_name, e.volle, e.abraeumen, e.holz, e.dortmunder_bild, e.gesamt,
       e.platz, e.gesamt_zettel, e.rechenfehler, e.unsicher, e.bemerkung
FROM ergebnis e
JOIN spielabend a ON a.id = e.spielabend_id
JOIN spieler s    ON s.id = e.spieler_id;

-- Komfort-View: jeder Wurf mit Datum und Spieler
CREATE VIEW IF NOT EXISTS v_wurf AS
SELECT w.id AS wurf_id, a.datum, s.name AS spieler, s.gast, w.disziplin, w.nr, w.kegel, w.zaehlt, w.punkte, w.wuerfe,
       w.ergebnis_id
FROM wurf w
JOIN ergebnis e   ON e.id = w.ergebnis_id
JOIN spielabend a ON a.id = e.spielabend_id
JOIN spieler s    ON s.id = e.spieler_id;

-- Komfort-View: Wurffolge als Text (alle geworfenen Würfe, auch gestrichene), z. B. '-6-7-4-5-7-4-0-4-7-5-4-7-'
-- Für Fragen wie "gab es schon mal 4-5-7-3-1 hintereinander?": WHERE folge LIKE '%-4-5-7-3-1-%'
CREATE VIEW IF NOT EXISTS v_wurffolge AS
SELECT e.id AS ergebnis_id, a.datum, s.name AS spieler, w.disziplin,
       '-' || group_concat(w.kegel, '-' ORDER BY w.nr) || '-' AS folge
FROM wurf w
JOIN ergebnis e   ON e.id = w.ergebnis_id
JOIN spielabend a ON a.id = e.spielabend_id
JOIN spieler s    ON s.id = e.spieler_id
GROUP BY e.id, w.disziplin;

-- Wurfzählung: Würfe pro Spieler und Abend plus laufende Summe (für Jubiläen wie den 10000. Wurf)
CREATE VIEW IF NOT EXISTS v_wuerfe_kumuliert AS
SELECT a.datum, s.name AS spieler, s.gast, e.id AS ergebnis_id,
       sum(w.wuerfe) AS wuerfe_abend,
       sum(sum(w.wuerfe)) OVER (PARTITION BY s.id ORDER BY a.datum
                                ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS wuerfe_kumuliert
FROM wurf w
JOIN ergebnis e   ON e.id = w.ergebnis_id
JOIN spielabend a ON a.id = e.spielabend_id
JOIN spieler s    ON s.id = e.spieler_id
GROUP BY e.id;

-- Wurfzählung: Gesamtsumme pro Spieler
CREATE VIEW IF NOT EXISTS v_wurfanzahl AS
SELECT s.name AS spieler, s.gast, count(DISTINCT e.id) AS abende, sum(w.wuerfe) AS wuerfe_gesamt,
       sum(CASE WHEN w.disziplin = 'volle' THEN w.wuerfe END) AS wuerfe_volle,
       sum(CASE WHEN w.disziplin = 'abraeumen' THEN w.wuerfe END) AS wuerfe_abraeumen,
       sum(CASE WHEN w.disziplin = 'dortmunder_bild' THEN w.wuerfe END) AS wuerfe_dortmunder_bild
FROM wurf w
JOIN ergebnis e ON e.id = w.ergebnis_id
JOIN spieler s  ON s.id = e.spieler_id
GROUP BY s.id;

-- Alle bekannten Termine: Abende mit Zettel (status 'gespielt') plus Termine ohne Zettel mit Grund
CREATE VIEW IF NOT EXISTS v_termine AS
SELECT datum, 'gespielt' AS status, 'Zettel liegt vor (' || (SELECT count(*) FROM ergebnis e WHERE e.spielabend_id = a.id) || ' Spieler)' AS grund, quelle
FROM spielabend a
UNION ALL
SELECT datum, status, grund, quelle FROM termin
ORDER BY datum;
