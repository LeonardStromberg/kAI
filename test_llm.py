"""Testlauf: stellt Kai die Fragen aus testfragen.json (Datenordner) und prüft, ob die
erwarteten Stichworte (Namen, Zahlen, Daten) in der Antwort vorkommen.

Aufruf:
    python test_llm.py                       # Ollama-Standardmodell
    python test_llm.py --model qwen3:8b
    python test_llm.py --backend mistral
    python test_llm.py --nur 1,2,5           # nur bestimmte Fragen

Ausgabe: pro Frage die Antwort, die erzeugten SQL-Abfragen und ob die
erwarteten Stichworte (Namen/Zahlen) in der Antwort vorkommen.
Ergebnis landet zusätzlich in test_llm_<modell>.md.
"""
from __future__ import annotations

import sys

# Windows-Konsole: UTF-8 erzwingen, sonst scheitern Emojis in Modellantworten an cp1252
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import argparse
import re
import time
from pathlib import Path

import kegel_gpt
from kegel_gpt import erzeuge_bot

import datetime as _dt
import json

from kegel_gpt import naechste_termine
from pfade import TESTFRAGEN_JSON

_MONATE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]


def _datumsformen(d: _dt.date) -> list[str]:
    return [d.strftime("%d.%m.%Y"), d.isoformat(), f"{d.day}. {_MONATE[d.month - 1]} {d.year}"]


def lade_fragen() -> tuple[str, list[tuple[str, list[tuple[str, ...]]]]]:
    """Fragen und erwartete Stichworte aus testfragen.json im Datenordner.

    Format: {"nutzer": "Name des Fragenden", "fragen": [{"frage": "...", "erwartet": [["A", "B"], ["C"]]}]}
    Jede innere Liste sind Alternativen, von denen mindestens eine in der Antwort vorkommen muss.
    Platzhalter: "{HEUTE}" und "{UEBERNAECHSTER}" (übernächster Kegeltermin) werden durch das Datum
    in drei Schreibweisen ersetzt. Die erwarteten Werte hängen an den Daten und müssen nach neuen
    Zetteln nachgezogen werden.
    """
    if not TESTFRAGEN_JSON.exists():
        sys.exit(f"{TESTFRAGEN_JSON} fehlt (Fragen mit erwarteten Stichworten).")
    daten = json.loads(TESTFRAGEN_JSON.read_text(encoding="utf-8"))
    heute = _dt.date.today()
    platzhalter = {"{HEUTE}": _datumsformen(heute), "{UEBERNAECHSTER}": _datumsformen(naechste_termine(heute)[1])}
    fragen = []
    for eintrag in daten["fragen"]:
        erwartet = []
        for alternativen in eintrag["erwartet"]:
            flach = []
            for a in alternativen:
                flach += platzhalter.get(a, [a])
            erwartet.append(tuple(flach))
        fragen.append((eintrag["frage"], erwartet))
    return daten.get("nutzer", ""), fragen


NUTZER, FRAGEN = lade_fragen()


def pruefe(antwort: str, erwartet: list[tuple[str, ...]]) -> tuple[bool, list[str]]:
    # Tausenderpunkte entfernen ("1.430" -> "1430"), damit Zahlen gefunden werden
    text = re.sub(r"(\d)\.(\d{3})\b", r"\1\2", antwort).lower()
    fehlend = []
    for alternativen in erwartet:
        if not any(a.lower() in text for a in alternativen):
            fehlend.append(" | ".join(alternativen))
    return not fehlend, fehlend


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="ollama")
    ap.add_argument("--model", default=None)
    ap.add_argument("--think", action="store_true", help="Ollama: Denkmodus (langsam)")
    ap.add_argument("--kurz", action="store_true", help="kompakte Regeln (Ollama)")
    ap.add_argument("--nur", default=None, help="Kommagetrennte Fragen-Nummern (1-basiert)")
    args = ap.parse_args()

    auswahl = {int(x) for x in args.nur.split(",")} if args.nur else None
    bericht = []
    treffer = 0
    gesamt_dauer = 0.0
    bot = None
    modellname = None
    for i, (frage, erwartet) in enumerate(FRAGEN, 1):
        if auswahl and i not in auswahl:
            continue
        # frische Konversation pro Frage, damit sich Fragen nicht gegenseitig beeinflussen
        bot = erzeuge_bot(args.backend, args.model, zeige_sql=False,
                          think=True if args.think else None, kurz=args.kurz)
        modellname = bot.model
        bot.nutzer = NUTZER           # wie in der Web-App: der Fragende ist bekannt
        t0 = time.time()
        try:
            antwort = bot.frage(frage)
        except Exception as e:
            antwort = f"FEHLER: {e}"
        dauer = time.time() - t0
        gesamt_dauer += dauer
        ok, fehlend = pruefe(antwort, erwartet)
        treffer += ok
        sqls = [s for s, _ in bot.sql_protokoll if not s.startswith("[regeln")]
        if kegel_gpt.regel_kontext(frage):
            sqls = sqls + ["[Regelauszug automatisch angehängt]"]
        status = "OK " if ok else "FEHLT " + "; ".join(fehlend)
        print(f"\n=== Frage {i}: {frage}\n[{status}] ({dauer:.0f}s, {len(sqls)} SQL)")
        for s in sqls:
            print("  SQL:", re.sub(r"\s+", " ", s.strip())[:300])
        print("  Antwort:", antwort.strip()[:600])
        bericht.append(f"## Frage {i}: {frage}\n\n**{status}** ({dauer:.0f}s, {len(sqls)} SQL-Abfragen)\n\n"
                       + "".join(f"```sql\n{s.strip()}\n```\n" for s in sqls)
                       + f"\n> {antwort.strip()}\n")

    n = len(auswahl) if auswahl else len(FRAGEN)
    kopf = (f"# Testlauf {args.backend} / {modellname}\n\n{treffer} von {n} Fragen korrekt, "
            f"{gesamt_dauer:.0f}s gesamt ({gesamt_dauer / max(n, 1):.0f}s pro Frage).\n\n")
    print(f"\n{treffer} von {n} korrekt, {gesamt_dauer:.0f}s gesamt.")
    name = re.sub(r"[^a-z0-9]+", "_", f"{args.backend}_{modellname}{'_kurz' if args.kurz else ''}{'_think' if args.think else ''}".lower())
    Path(f"test_llm_{name}.md").write_text(kopf + "\n".join(bericht), encoding="utf-8")


if __name__ == "__main__":
    main()
