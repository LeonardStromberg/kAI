"""Liest Zettel-JSON-Dateien aus dem Datenordner (data/zettel/, sonst beispiel/data/zettel/)
ein, prüft die Arithmetik und schreibt alles in kegel.db.

Aufruf:
    python import_zettel.py                 # alle JSON-Dateien importieren
    python import_zettel.py data/zettel/2025-04-25.json
    python import_zettel.py --check         # nur prüfen, nichts schreiben

JSON-Format pro Zettel (eine Datei pro Spielabend):
{
  "datum": "2025-04-25",
  "quelle": "fotos/250425.jpeg",
  "notiz": "optional",
  "volle_alle_zaehlen": true,       # optional: alle 12 Volle-Würfe zählen, sonst beste 10
  "spieler": [
    {
      "name": "Anni",                             # Schreibweise auf dem Zettel
      "spieler": "Anna",                          # optional: kanonischer Name, wenn der Zettelname (z. B. "Ich") nicht als Alias taugt
      "volle": [6,7,4,5,7,4,0,4,7,5,4,7],         # 12 geworfene Würfe (0 = Gosse, 10/12 = Kranz); die 2 schlechtesten werden automatisch gestrichen
      "abraeumen": [[3,9],[4,8],[3,7]],           # Slots: [Anzahl Würfe, gefallene Kegel]; 10 = Kranz, 12 = Kranz mit einem Wurf
      "dortmunder_bild": [7,6,1,2,3,4,5,5,3,1],   # 10 Durchgänge à 2 Würfe, gefallene Kegel je Durchgang (10 = Kranz)
      "zettel": {"volle":56,"abraeumen":24,"holz":80,"dortmunder_bild":181,"gesamt":261,"platz":2},
      "bemerkung": "optional",
      "unsicher": true,             # optional: Lesung einzelner Würfe unsicher (auch gesetzt, wenn bemerkung "UNSICHER" enthält)
      "unvollstaendig": true        # optional: Spieler hat abgebrochen (z. B. Dortmunder Bild nicht zu Ende gespielt)
    }
  ]
}
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

from pfade import DB_PATH, SCHEMA, SPIELER_JSON, TERMINE_JSON, ZETTEL_DIR   # Datenordner: siehe pfade.py


def connect(path: Path = DB_PATH) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    return con


def sync_spieler(con: sqlite3.Connection) -> None:
    """Spieler und Aliasse aus data/spieler.json in die DB übernehmen."""
    data = json.loads(SPIELER_JSON.read_text(encoding="utf-8"))
    for name, eintrag in data.items():
        # Kurzform: "Name": ["Alias", ...]; Langform: "Name": {"aliasse": [...], "gast": true}
        if isinstance(eintrag, list):
            eintrag = {"aliasse": eintrag}
        aliasse, gast = eintrag.get("aliasse", []), int(bool(eintrag.get("gast", False)))
        con.execute("INSERT OR IGNORE INTO spieler(name, gast) VALUES (?, ?)", (name, gast))
        con.execute("UPDATE spieler SET gast = ? WHERE name = ?", (gast, name))
        (sid,) = con.execute("SELECT id FROM spieler WHERE name = ?", (name,)).fetchone()
        for alias in {name, *aliasse}:
            con.execute(
                "INSERT OR REPLACE INTO spieler_alias(alias, spieler_id) VALUES (?, ?)",
                (alias.lower(), sid),
            )


def sync_termine(con: sqlite3.Connection) -> None:
    """Termine ohne Zettel aus data/termine.json übernehmen (ersetzt den Tabelleninhalt)."""
    if not TERMINE_JSON.exists():
        return
    con.execute("DELETE FROM termin")
    for t in json.loads(TERMINE_JSON.read_text(encoding="utf-8")):
        con.execute("INSERT INTO termin(datum, status, grund, quelle) VALUES (?, ?, ?, ?)",
                    (t["datum"], t["status"], t.get("grund"), t.get("quelle")))


def resolve_spieler(con: sqlite3.Connection, zettel_name: str) -> int:
    row = con.execute(
        "SELECT spieler_id FROM spieler_alias WHERE alias = ?", (zettel_name.lower(),)
    ).fetchone()
    if row is None:
        raise KeyError(
            f"Unbekannter Spielername '{zettel_name}'. Bitte in data/spieler.json eintragen "
            "oder in der Zettel-Datei das Feld 'spieler' setzen."
        )
    return row[0]


KEGEL_WERTE = set(range(10)) | {10, 12}  # 0-9 Kegel, 10 = Kranz, 12 = Kranz mit einem Wurf


def volle_zaehlt(volle: list[int], alle: bool = False) -> list[bool]:
    """Volle: 12 Würfe, die 2 schlechtesten werden gestrichen (zählen nicht).
    alle=True: alle Würfe zählen (Regel bis 2020)."""
    if alle:
        return [True] * len(volle)
    gestrichen = sorted(range(len(volle)), key=lambda i: volle[i])[: max(0, len(volle) - 10)]
    return [i not in gestrichen for i in range(len(volle))]


def summe_volle(volle: list[int], alle: bool = False) -> int:
    return sum(k for k, z in zip(volle, volle_zaehlt(volle, alle)) if z)


def pruefe(sp: dict, datum: str, alle: bool = False) -> list[str]:
    """Arithmetik-Prüfung eines Spielers. Gibt Warnungen zurück (leer = alles stimmig)."""
    warn: list[str] = []
    name = sp["name"]
    volle, abr, db = sp["volle"], sp["abraeumen"], sp["dortmunder_bild"]
    unvollstaendig = bool(sp.get("unvollstaendig"))
    if len(volle) != 12 and not unvollstaendig:
        warn.append(f"{datum} {name}: Volle hat {len(volle)} statt 12 Würfe")
    if len(db) != 10 and not unvollstaendig:
        warn.append(f"{datum} {name}: Dortmunder Bild hat {len(db)} statt 10 Würfe")
    if any(k not in KEGEL_WERTE for k in volle + db + [k for _, k in abr]):
        warn.append(f"{datum} {name}: ungültige Kegelzahl (erlaubt 0-9, 10 und 12 für Kranz)")
    wuerfe = sum(w for w, _ in abr)
    if wuerfe != 10 and not unvollstaendig:
        warn.append(f"{datum} {name}: Abräumen hat {wuerfe} statt 10 Würfe")
    if any(not 1 <= w <= 4 for w, _ in abr):
        warn.append(f"{datum} {name}: Abräum-Slot mit mehr als 4 oder weniger als 1 Wurf")

    s_volle, s_abr = summe_volle(volle, alle), sum(k for _, k in abr)
    s_db = sum(k * (i + 1) for i, k in enumerate(db))
    holz, gesamt = s_volle + s_abr, s_volle + s_abr + s_db
    z = sp.get("zettel", {})
    for key, berechnet in (
        ("volle", s_volle), ("abraeumen", s_abr), ("holz", holz),
        ("dortmunder_bild", s_db), ("gesamt", gesamt),
    ):
        if key in z and z[key] is not None and z[key] != berechnet:
            warn.append(f"{datum} {name}: {key} berechnet {berechnet}, Zettel sagt {z[key]}")
    return warn


def importiere(con: sqlite3.Connection, pfad: Path, nur_pruefen: bool = False) -> list[str]:
    zettel = json.loads(pfad.read_text(encoding="utf-8"))
    datum = zettel["datum"]
    alle = bool(zettel.get("volle_alle_zaehlen"))  # Sonderregel: alle 12 Volle-Würfe zählen
    warnungen: list[str] = []
    for sp in zettel["spieler"]:
        warnungen += pruefe(sp, datum, alle)
    if nur_pruefen:
        return warnungen

    alt = con.execute("SELECT id FROM spielabend WHERE datum = ?", (datum,)).fetchone()
    if alt:  # Re-Import erlaubt: alten Abend samt Ergebnissen und Würfen löschen
        con.execute("DELETE FROM ergebnis WHERE spielabend_id = ?", (alt[0],))
        con.execute("DELETE FROM spielabend WHERE id = ?", (alt[0],))
    cur = con.execute(
        "INSERT INTO spielabend(datum, quelle, notiz) VALUES (?, ?, ?)",
        (datum, zettel.get("quelle"), zettel.get("notiz")),
    )
    abend_id = cur.lastrowid

    for sp in zettel["spieler"]:
        volle, abr, db = sp["volle"], sp["abraeumen"], sp["dortmunder_bild"]
        zaehlt = volle_zaehlt(volle, alle)
        s_volle, s_abr = summe_volle(volle, alle), sum(k for _, k in abr)
        s_db = sum(k * (i + 1) for i, k in enumerate(db))
        z = sp.get("zettel", {})
        berechnet = {"volle": s_volle, "abraeumen": s_abr, "holz": s_volle + s_abr,
                     "dortmunder_bild": s_db, "gesamt": s_volle + s_abr + s_db}
        rechenfehler = int(any(z.get(k) is not None and z[k] != v for k, v in berechnet.items()))
        unsicher = int(bool(sp.get("unsicher")) or "UNSICHER" in (sp.get("bemerkung") or ""))
        cur = con.execute(
            """INSERT INTO ergebnis(spielabend_id, spieler_id, zettel_name,
               volle, abraeumen, holz, dortmunder_bild, gesamt, platz, gesamt_zettel,
               rechenfehler, unsicher, bemerkung)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                abend_id, resolve_spieler(con, sp.get("spieler") or sp["name"]), sp["name"],
                s_volle, s_abr, s_volle + s_abr, s_db, s_volle + s_abr + s_db,
                z.get("platz"), z.get("gesamt"), rechenfehler, unsicher, sp.get("bemerkung"),
            ),
        )
        eid = cur.lastrowid
        rows = [(eid, "volle", i + 1, k, int(zt), k if zt else 0, 1)
                for i, (k, zt) in enumerate(zip(volle, zaehlt))]
        rows += [(eid, "abraeumen", i + 1, k, 1, k, w) for i, (w, k) in enumerate(abr)]
        rows += [(eid, "dortmunder_bild", i + 1, k, 1, k * (i + 1), 2) for i, k in enumerate(db)]
        con.executemany(
            "INSERT INTO wurf(ergebnis_id, disziplin, nr, kegel, zaehlt, punkte, wuerfe) VALUES (?,?,?,?,?,?,?)",
            rows,
        )
    return warnungen


def main(argv: list[str]) -> int:
    nur_pruefen = "--check" in argv
    pfade = [Path(a) for a in argv if not a.startswith("--")]
    if not pfade:
        pfade = sorted(ZETTEL_DIR.glob("*.json"))
    con = connect()
    sync_spieler(con)
    if not nur_pruefen:
        sync_termine(con)
    alle_warnungen: list[str] = []
    for pfad in pfade:
        w = importiere(con, pfad, nur_pruefen)
        alle_warnungen += w
        status = "geprüft" if nur_pruefen else "importiert"
        print(f"{pfad.name}: {status}, {len(w)} Warnung(en)")
    if not nur_pruefen:
        con.commit()
    for w in alle_warnungen:
        print("  WARNUNG:", w)
    if not nur_pruefen:
        (n_abende,) = con.execute("SELECT count(*) FROM spielabend").fetchone()
        (n_erg,) = con.execute("SELECT count(*) FROM ergebnis").fetchone()
        (n_wurf,) = con.execute("SELECT count(*) FROM wurf").fetchone()
        (n_termine,) = con.execute("SELECT count(*) FROM termin").fetchone()
        print(f"Datenbank: {n_abende} Abende, {n_erg} Ergebnisse, {n_wurf} Würfe/Slots, "
              f"{n_termine} Termine ohne Zettel")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
