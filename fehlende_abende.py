"""Listet Kegelabende, zu denen kein Zettel vorliegt.

Rhythmus:
- bis Ende des Jahres vor RASTER_AB: etwa ein Abend pro Monat ohne festes Raster.
  Gelistet werden Monate ohne Zettel.
- ab RASTER_AB: vierter Freitag im Monat. Ein Termin gilt als belegt, wenn ein
  Zettel im Umkreis von 10 Tagen existiert.

Aufruf:
    python fehlende_abende.py            # schreibt FEHLENDE_ABENDE.md und gibt sie aus
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from pfade import ROOT, TERMINE_JSON, ZETTEL_DIR   # Datenordner: siehe pfade.py

AUSGABE = ROOT / "FEHLENDE_ABENDE.md"
TOLERANZ = timedelta(days=10)
RASTER_AB = 2025  # ab diesem Jahr gilt der vierte Freitag
WOCHENTAGE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
MONATE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
          "September", "Oktober", "November", "Dezember"]


def vierter_freitag(jahr: int, monat: int) -> date:
    erster = date(jahr, monat, 1)
    erster_freitag = erster + timedelta(days=(4 - erster.weekday()) % 7)
    return erster_freitag + timedelta(weeks=3)


def erwartete_termine(von: date, bis: date) -> list[date]:
    termine = []
    j, m = RASTER_AB, 1
    while (j, m) <= (bis.year, bis.month):
        t = vierter_freitag(j, m)
        if von <= t <= bis:
            termine.append(t)
        m += 1
        if m > 12:
            j, m = j + 1, 1
    return termine


def monate_ohne_zettel(daten: list[date], bis_jahr: int) -> list[date]:
    monate = {(d.year, d.month) for d in daten}
    fehlend = []
    j, m = daten[0].year, daten[0].month
    while j <= bis_jahr:
        if (j, m) not in monate:
            fehlend.append(date(j, m, 1))
        m += 1
        if m > 12:
            j, m = j + 1, 1
    return fehlend


STATUS_TEXT = {"gespielt_ohne_zettel": "Gekegelt, Zettel fehlt", "abgesagt": "Abgesagt",
               "online": "Online-Kegeln", "anderes_event": "Anderes Event", "unklar": "Unklar"}


def lade_befunde() -> dict[str, str]:
    """Monat -> Befund-Text aus data/termine.json."""
    if not TERMINE_JSON.exists():
        return {}
    befund: dict[str, list[str]] = {}
    for t in json.loads(TERMINE_JSON.read_text(encoding="utf-8")):
        d = date.fromisoformat(t["datum"])
        text = f"{d:%d.%m.}: {STATUS_TEXT.get(t['status'], t['status'])} – {t.get('grund', '')}"
        befund.setdefault(f"{d.year}-{d.month:02d}", []).append(text)
    return {k: " | ".join(v) for k, v in befund.items()}


CHAT_BEFUND = lade_befunde()


def bekannte_daten() -> list[date]:
    return sorted(
        date.fromisoformat(json.loads(p.read_text(encoding="utf-8"))["datum"])
        for p in ZETTEL_DIR.glob("*.json")
    )


def fmt(d: date) -> str:
    return f"{d:%d.%m.%Y} ({WOCHENTAGE[d.weekday()]})"


def main() -> None:
    daten = bekannte_daten()
    if not daten:
        print("Keine Zettel gefunden.")
        return
    heute = date.today()
    termine = erwartete_termine(daten[0] - TOLERANZ, heute)
    fehlend = [t for t in termine if not any(abs(d - t) <= TOLERANZ for d in daten)]
    unerwartet = [d for d in daten if d.year >= RASTER_AB
                  and not any(abs(d - t) <= TOLERANZ for t in termine)]
    alte = [d for d in daten if d.year < RASTER_AB]
    alt = monate_ohne_zettel(alte, RASTER_AB - 1) if alte else []

    zeilen = ["# Fehlende Kegelabende", "",
              f"Stand: {heute:%d.%m.%Y}. Bekannte Zettel: {len(daten)} "
              f"({daten[0]:%d.%m.%Y} bis {daten[-1]:%d.%m.%Y}).", "",
              f"## Ab {RASTER_AB}: vierte Freitage ohne Zettel", ""]
    def befund(d: date) -> str:
        b = CHAT_BEFUND.get(f"{d.year}-{d.month:02d}")
        return f" – {b}" if b else ""

    zeilen += [f"- {fmt(t)}, {MONATE[t.month - 1]} {t.year}{befund(t)}" for t in fehlend] or ["- keine"]
    zeilen += ["", f"## Ab {RASTER_AB}: Zettel außerhalb des Rhythmus", ""]
    zeilen += [f"- {fmt(d)}" for d in unerwartet] or ["- keine"]
    zeilen += ["", f"## Bis {RASTER_AB - 1}: Monate ohne Zettel (kein festes Raster)", ""]
    zeilen += [f"- {MONATE[m.month - 1]} {m.year}{befund(m)}" for m in alt] or ["- keine"]
    ohne = [t for t in json.loads(TERMINE_JSON.read_text(encoding="utf-8"))
            if t["status"] == "gespielt_ohne_zettel"] if TERMINE_JSON.exists() else []
    zeilen += ["", f"## Gekegelt, aber Zettel fehlt: {len(ohne)} Abende (Quelle: WhatsApp-Abgleich)", ""]
    zeilen += [f"- {date.fromisoformat(t['datum']):%d.%m.%Y}: {t.get('grund', '')}" for t in ohne]
    zeilen += ["", "## Vorhandene Zettel", ""]
    zeilen += [f"- {fmt(d)}" for d in daten]
    text = "\n".join(zeilen) + "\n"
    AUSGABE.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
