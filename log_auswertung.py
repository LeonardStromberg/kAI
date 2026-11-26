"""Auswertung von fragen.log (eine JSON-Zeile pro Frage) nach Nutzern.

Aufruf:
    python log_auswertung.py              # Übersicht aller Nutzer + alle Fragen
    python log_auswertung.py Anna         # nur ein Nutzer
    python log_auswertung.py --md         # zusätzlich als log_auswertung.md speichern
"""
from __future__ import annotations

import json
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from collections import defaultdict
from pathlib import Path

LOG = Path(__file__).parent / "fragen.log"


def lade() -> list[dict]:
    if not LOG.exists():
        return []
    eintraege = []
    for zeile in LOG.read_text(encoding="utf-8").splitlines():
        if zeile.strip():
            e = json.loads(zeile)
            e.setdefault("nutzer", "unbekannt")   # ältere Einträge ohne Nutzername
            eintraege.append(e)
    return eintraege


def bericht(eintraege: list[dict], nur: str | None = None) -> str:
    if nur:
        eintraege = [e for e in eintraege if e["nutzer"].lower() == nur.lower()]
    je_nutzer: dict[str, list[dict]] = defaultdict(list)
    for e in eintraege:
        je_nutzer[e["nutzer"]].append(e)
    z = [f"# Kai: Fragenprotokoll ({len(eintraege)} Fragen, {len(je_nutzer)} Nutzer)", ""]
    z += ["| Nutzer | Fragen | Ø Dauer | Fehler | Erste Frage | Letzte Frage |", "|---|---|---|---|---|---|"]
    for n, es in sorted(je_nutzer.items(), key=lambda kv: -len(kv[1])):
        dauer = sum(e.get("dauer", 0) for e in es) / len(es)
        fehler = sum(1 for e in es if e.get("fehler"))
        z.append(f"| {n} | {len(es)} | {dauer:.0f} s | {fehler} | {es[0]['zeit'][:16]} | {es[-1]['zeit'][:16]} |")
    for n, es in sorted(je_nutzer.items(), key=lambda kv: -len(kv[1])):
        z += ["", f"## {n}", ""]
        for e in es:
            antwort = (e.get("antwort") or e.get("fehler") or "").strip().replace("\n", " ")
            z.append(f"- **{e['zeit'][:16]}** ({e.get('dauer', 0):.0f} s, {len(e.get('sql', []))} SQL): {e['frage']}")
            z.append(f"  → {antwort[:300]}{'…' if len(antwort) > 300 else ''}")
    return "\n".join(z) + "\n"


def main(argv: list[str]) -> None:
    md = "--md" in argv
    nur = next((a for a in argv if not a.startswith("--")), None)
    text = bericht(lade(), nur)
    print(text)
    if md:
        Path(__file__).with_name("log_auswertung.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1:])
