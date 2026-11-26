"""Zentrale Pfade und vereinsspezifische Einstellungen.

Alles, was zu einem konkreten Verein gehört (Zettel, Spieler, Termine, Vereinswissen,
Testfragen, Fotos), liegt außerhalb des Codes in einem Datenordner:

    data/                 eigene Daten (nicht im Repository, siehe .gitignore)
    beispiel/data/        erfundene Beispieldaten, damit das Projekt sofort läuft

Reihenfolge: Umgebungsvariable KEGEL_DATEN, sonst data/ (wenn dort Zettel liegen), sonst
beispiel/data/. Die Datenbank liegt in kegel.db bzw. unter KEGEL_DB.

Dateien im Datenordner:
    zettel/JJJJ-MM-TT.json   ein Spielabend pro Datei (Format: siehe import_zettel.py)
    spieler.json             kanonische Namen, Spitznamen, Gast-Flag
    termine.json             Termine ohne Zettel (abgesagt, Zettel fehlt, …), optional
    verein.json              Name, Ort, Prompt-Zusätze, Beispielfragen der Web-App, optional
    verein.md                Vereinswissen als zusätzliche Regelabschnitte (## Überschriften), optional
    testfragen.json          Fragen mit erwarteten Stichworten für test_llm.py, optional
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).parent
BEISPIEL_DATEN = ROOT / "beispiel" / "data"


def _daten_ordner() -> Path:
    env = os.environ.get("KEGEL_DATEN", "").strip()
    if env:
        return Path(env)
    eigene = ROOT / "data"
    return eigene if (eigene / "zettel").is_dir() else BEISPIEL_DATEN


DATEN = _daten_ordner()
ZETTEL_DIR = DATEN / "zettel"
SPIELER_JSON = DATEN / "spieler.json"
TERMINE_JSON = DATEN / "termine.json"
VEREIN_JSON = DATEN / "verein.json"
VEREIN_MD = DATEN / "verein.md"
TESTFRAGEN_JSON = DATEN / "testfragen.json"
DB_PATH = Path(os.environ.get("KEGEL_DB", "").strip() or ROOT / "kegel.db")
REGELN = ROOT / "KEGEL_REGELN.md"
SCHEMA = ROOT / "schema.sql"

VEREIN_STANDARD = {
    "name": "",            # z. B. "KC Beispiel Neune"; leer = „unsere Kegelrunde“
    "ort": "",
    "prompt_zusatz": "",   # zusätzliche Stichpunkte für die Kurzregeln im Prompt (Vereinsgeschichte, Sonderfälle)
    "stichworte": "",      # zusätzlicher regulärer Ausdruck: Fragen mit diesen Wörtern bekommen „Unser Verein“ eingeblendet
    "vorschlaege": [],     # Beispielfragen im Eingabefeld der Web-App
}


def lade_verein() -> dict:
    """Einstellungen aus verein.json, fehlende Felder mit Standardwerten."""
    verein = dict(VEREIN_STANDARD)
    if VEREIN_JSON.exists():
        verein.update(json.loads(VEREIN_JSON.read_text(encoding="utf-8")))
    return verein


def regeln_text() -> str:
    """Allgemeine Kegelregeln plus Vereinswissen (verein.md), falls vorhanden."""
    text = REGELN.read_text(encoding="utf-8")
    if VEREIN_MD.exists():
        text = text.rstrip("\n") + "\n\n" + VEREIN_MD.read_text(encoding="utf-8")
    return text
