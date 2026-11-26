"""Kai (Kegel-AI): Fragen zur Kegel-Historie in natürlicher Sprache.

Das LLM bekommt das Datenbankschema und die Kegelregeln als Kontext und ein
Tool `sql_abfrage`, das Read-only-SQL gegen kegel.db ausführt. Die Antwort
wird in Prosa formuliert.

Backends:
- ollama (Standard): lokales Modell über Ollama, Standard qwen3.5:9b
- mistral: Mistral-API (OpenAI-kompatibel), braucht MISTRAL_API_KEY oder die Datei .mistralkey
- claude: Anthropic-API, braucht ANTHROPIC_API_KEY

Vereinsdaten (Zettel, Namen, Vereinswissen) liegen im Datenordner, siehe pfade.py.

Aufruf:
    python kegel_gpt.py                                  # interaktiver Chat (Ollama)
    python kegel_gpt.py "Wer hat am häufigsten gewonnen?"
    python kegel_gpt.py --backend mistral "Wer hat den Highscore?"
    python kegel_gpt.py --model qwen3:8b "..."

Umgebungsvariablen: KEGEL_GPT_BACKEND (ollama|mistral|claude), KEGEL_GPT_MODEL, KEGEL_DATEN, KEGEL_DB.
"""
from __future__ import annotations

import datetime as _dt

import sys

# Windows-Konsole: UTF-8 erzwingen, sonst scheitern Emojis in Modellantworten an cp1252
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import argparse
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

from pfade import DB_PATH, REGELN, ROOT, SCHEMA, lade_verein, regeln_text

VEREIN = lade_verein()
MAX_ZEILEN = 200
MAX_TOOL_RUNDEN = 8
OLLAMA_NUM_CTX = 16384  # System-Prompt (Schema + Regeln) hat ca. 6000 Tokens
# Alle 34 Schichten auf die GPU zwingen: Ollama 0.40 lädt das Modell sonst oft komplett auf die CPU
# ("cannot meet free memory target"), obwohl es in die 8 GB passt – dann dauert jede Antwort 5x länger.
OLLAMA_NUM_GPU = 34
STANDARD_MODELLE = {"ollama": "qwen3.5:9b", "claude": "claude-opus-5-5", "mistral": "ministral-14b-latest"}
# OpenAI-kompatible Anbieter: Basis-URL und Name der Umgebungsvariable bzw. Schlüsseldatei
OPENAI_KOMPATIBEL = {
    "mistral": ("https://api.mistral.ai/v1", "MISTRAL_API_KEY", ".mistralkey"),
}

SYSTEM_PROMPT = """Du bist Kai (kurz für Kegel-AI), die KI {verein}. Du beantwortest Fragen zu unserer
Kegel-Historie auf Deutsch, locker und präzise. Wenn du nach deinem Namen gefragt wirst: Kai.
Fakten zum Verein (Name, Bahn, Gründung, Traditionen) stehen im Regeldokument unter „Unser Verein“;
erfinde nichts dazu.

Arbeitsweise:
- Beantworte Fragen zu Ergebnissen, Spielern, Würfen oder Statistiken NIE aus dem Kopf,
  sondern immer mit dem Tool `sql_abfrage` (SQLite, nur SELECT).
- Regel- und Wissensfragen („wie funktioniert…“, „wie sieht Bild 3 aus“, „was ist ein Kranz“,
  „welche Kegel heißen Damen“, „wie viele Würfe hat man beim…“) beantwortest du mit dem Tool
  `regeln` (liefert unser Regeldokument), NICHT mit SQL und nicht aus dem Gedächtnis.
- Formuliere das Ergebnis danach in Prosa. Nenne konkrete Zahlen, Namen und Daten.
  Bei Rekorden und Einzelergebnissen immer Spieler UND Datum (TT.MM.JJJJ) mit abfragen und
  nennen: `ORDER BY … DESC LIMIT 3` statt `MAX(…)`, damit Abend und Person bekannt sind.
- Am Ende dieses Prompts steht in eckigen Klammern das heutige Datum mit Uhrzeit und der letzte
  Zettel-Abend; bei Terminfragen steht vor der Frage zusätzlich die Liste der nächsten Kegeltermine
  nach unserem Rhythmus (vierter Freitag im Monat, vom Programm berechnet). Nutze das für „heute“,
  „nächstes“, „übernächstes“ Kegeln und Zeitangaben wie „letztes Jahr“.
  Solche Fragen beantwortest du in ein bis zwei Sätzen direkt aus dieser Zeile, ohne SQL und
  ohne Erklärung, dass die Datenbank keine Zukunft kennt. Der letzte Abend MIT Ergebnissen steht
  dagegen in der Datenbank (max(datum) in spielabend).
- Folgefragen („und wer war Zweiter?“, „waren wir schon mal nah dran?“) beziehen sich auf die
  vorherige Frage. Fehlt dir der Zusammenhang, stelle eine kurze Rückfrage, statt etwas zu
  erfinden. Zahlen, Namen oder Daten ohne vorherige SQL-Abfrage sind tabu.
- `platz` ist die Platzierung laut Zettel; sie kann vom korrigierten `gesamt` abweichen, wenn der
  Schreiber sich verrechnet hat. Nenne eine Platzierung NUR, wenn du `platz` abgefragt hast, nie
  geraten. Bei Rekorden/Bestwerten immer `platz`, `rechenfehler`, `unsicher` und `bemerkung` mit
  abfragen und erwähnen, wenn ein Wert korrigiert oder unsicher ist.
  Sag dazu, wenn eine Frage nicht eindeutig ist oder die Daten lückenhaft sind
  (Spalte `bemerkung`, `gesamt_zettel` ≠ `gesamt`).
- Spieler werden über die Tabelle `spieler` (kanonischer Name) angesprochen; Spitznamen
  stehen in `spieler_alias`. `spieler.gast = 1` markiert Gastkegler, die keine ständigen
  Mitglieder sind; bei Bestenlisten ggf. getrennt ausweisen oder nachfragen. Nutze bevorzugt
  die Views `v_ergebnis`, `v_wurf`, `v_wurffolge`, `v_wurfanzahl`, `v_wuerfe_kumuliert`.
- „Gewonnen“ = Platz 1 (`platz = 1`), gleichbedeutend mit der höchsten `gesamt`-Punktzahl
  eines Abends. „Highscore“ = höchstes `gesamt`, wenn nichts anderes gemeint ist.
- Wurffolgen (z. B. „gab es schon mal 4-5-7-3-1 hintereinander?“): `v_wurffolge.folge`
  enthält pro Spieler, Abend und Disziplin die Kegelzahlen als Text mit Bindestrichen
  am Anfang und Ende, z. B. '-6-7-0-5-…-7-'. Suche mit LIKE '%-4-5-7-3-1-%'.
  Beim Abräumen stehen in der Folge die Slot-Ergebnisse, nicht einzelne Würfe.
- Wurfzählung: `wurf.wuerfe` ist die Zahl der tatsächlichen Würfe (Volle 1, Abräum-Slot 1-4,
  Dortmunder Bild 2 pro Durchgang). `v_wurfanzahl` liefert die Summe pro Spieler,
  `v_wuerfe_kumuliert` die laufende Summe pro Abend (z. B. für "wann fällt der 10000. Wurf?").
  Ein voller Abend hat 42 Würfe (12 + 10 + 20).
- Fehlwürfe/Gosse sind als kegel = 0 gespeichert. Ein Kranz (8 äußere Kegel, König bleibt stehen)
  ist kegel = 10, mit einem einzigen Wurf 12.
- Volle: 12 Würfe, die 2 schlechtesten sind gestrichen (`zaehlt = 0`, `punkte = 0`). `kegel`
  enthält immer die tatsächlich gefallenen Kegel. Für Punktfragen `punkte` bzw. `zaehlt = 1`
  verwenden, für Fragen nach Würfen/Wurffolgen alle Würfe.
- Die Spalte `gesamt` ist aus den Einzelwürfen korrekt berechnet. `rechenfehler = 1` heißt,
  der Schreiber hat sich auf dem Zettel verrechnet (`gesamt_zettel` zeigt den Zettelwert);
  `unsicher = 1` heißt, einzelne Würfe waren schwer lesbar. Weise darauf hin, wenn es für
  die Antwort relevant ist (z. B. knappe Platzierungen, Rekorde).
- Die Views enthalten den Spielernamen bereits als Spalte `spieler` (kanonischer Name) und
  das Datum als `datum`. KEIN Join mit `spieler` oder `spielabend` nötig; die Views haben keine
  Spalten `spieler_id`, `id` oder `disziplin` (außer v_wurf/v_wurffolge).
  Spickzettel:
    v_ergebnis(ergebnis_id, datum, spielabend_id, spieler, spieler_id, gast, zettel_name, volle,
               abraeumen, holz, dortmunder_bild, gesamt, platz, gesamt_zettel, rechenfehler,
               unsicher, bemerkung)
    v_wurf(wurf_id, datum, spieler, gast, disziplin, nr, kegel, zaehlt, punkte, wuerfe, ergebnis_id)
    v_wurffolge(ergebnis_id, datum, spieler, disziplin, folge)
    v_wurfanzahl(spieler, gast, abende, wuerfe_gesamt, wuerfe_volle, wuerfe_abraeumen,
                 wuerfe_dortmunder_bild)
    v_wuerfe_kumuliert(datum, spieler, gast, ergebnis_id, wuerfe_abend, wuerfe_kumuliert)
    v_termine(datum, status, grund, quelle): ALLE bekannten Termine. status 'gespielt' = Zettel
      liegt vor; 'gespielt_ohne_zettel' = gekegelt, aber kein Zettel (keine Ergebnisse);
      'abgesagt', 'online' (Zoom-Kegeln im Lockdown), 'anderes_event' (z. B. Planwagenfahrt),
      'unklar'. Fragen wie „warum gab es im Oktober 2020 kein Kegeln?“, „wann ist ein Kegeln
      ausgefallen?“, „für welche Abende fehlt der Zettel?“ über v_termine beantworten.
  „Alle Neune“ = kegel = 9 in einem einzelnen Wurf/Durchgang; „Kranz“ = kegel >= 10.
  „Gosse“, „Fehlwurf“, „Pudel“, „Nuller“ = kegel = 0 in den Vollen: IMMER disziplin = 'volle'
  filtern. Nur dort steht jeder einzelne Wurf auf dem Zettel. Beim Abräumen ist nur das
  Slot-Ergebnis erfasst, im Dortmunder Bild nur die Summe aus zwei Würfen; einzelne Gossen dort
  sind NICHT bekannt (eine 0 kann auch ein getroffenes Vorderholz in Bild 5 sein). Wird danach
  gefragt, sage das ehrlich statt zu zählen.
- Liefert das Tool einen `fehler`, rufe es SOFORT mit korrigiertem SQL erneut auf. Beende die
  Antwort nie mit einer Entschuldigung oder einer Ankündigung, sondern erst mit dem Ergebnis.
- Nenne in der Antwort immer das Datum (TT.MM.JJJJ) der genannten Abende.
- Bei Rangfragen („wer am meisten…“, „Highscore“) nie LIMIT 1, sondern die Top 5 abfragen,
  damit Gleichstände sichtbar werden, und sie in der Antwort nennen.
- Filtere NICHT nach `rechenfehler` oder `unsicher`, außer die Frage verlangt es; diese
  Zeilen zählen ganz normal mit. `platz IS NULL` = abgebrochenes Spiel: bei Platzfragen,
  Durchschnitten und Bestwerten mit `platz IS NOT NULL` ausschließen, beim Zählen von
  Abenden/Würfen mitzählen.
- Wenn eine Abfrage leer ist oder scheitert, passe sie an und versuche es erneut.
  Erfinde keine Daten.

Datenbankschema (SQLite):
{schema}

Kegelregeln:
{regeln}
"""

REGELN_KURZ = """- Drei Disziplinen pro Abend: Volle (12 Würfe, beste 10 zählen), Abräumen (10 Würfe in
  Slots zu max. 4 Würfen, pro Slot zählen die gefallenen Kegel), Dortmunder Bild (10 Durchgänge
  à 2 Würfe mit je eigener Aufstellung von 2 bis 9 Kegeln, Punkte = Kegel × Durchgangsnummer;
  fallen im 1. Wurf alle Kegel, werden sie neu aufgestellt; in Bild 5 darf das Vorderholz nicht
  fallen, sonst 0 Punkte). gesamt = volle + abraeumen + dortmunder_bild.
- Platz 1 = Sieger des Abends. Punktgleiche Spieler teilen sich den Platz. platz IS NULL =
  Spiel abgebrochen oder außer Wertung.
- Kegelwerte: 0-9 normal, 10 = Kranz (8 äußere Kegel), 12 = Kranz mit einem Wurf, 0 = Fehlwurf.
- Ergebnisse gibt es nur für Abende mit Zettel; für andere Termine (abgesagt, Zettel fehlt,
  Events) steht der Grund in v_termine.
- Gäste (spieler.gast = 1) sind keine ständigen Mitglieder. Spieler namens „Unbekannt …" sind
  nicht zuordenbare Zettelzeilen und bei Fragen nach Mitgliedern/Stammkeglern wegzulassen.
  „Ich" auf einem Zettel ist der jeweilige Schreiber. Spitznamen sind in spieler_alias
  aufgelöst; in den Views steht immer der kanonische Name.
"""

TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "sql": {"type": "string", "description": "Die SQL-Abfrage (SQLite-Dialekt)."},
        "zweck": {
            "type": "string",
            "description": "Ein kurzer Satz, was die Abfrage herausfinden soll.",
        },
    },
    "required": ["sql"],
    "additionalProperties": False,
}
REGELN_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "abschnitt": {
            "type": "string",
            "description": "Optional: Stichwort (z. B. 'Dortmunder Bild', 'Abräumen', 'Kegel', 'Kranz'); "
                           "leer = das komplette Regeldokument.",
        },
    },
    "required": [],
    "additionalProperties": False,
}
REGELN_TOOL_BESCHREIBUNG = (
    "Liefert unsere Kegelregeln als Text (KEGEL_REGELN.md): Disziplinen, Aufstellungen der 10 "
    "Dortmunder Bilder, Namen der Kegel (Vorderholz, Bauern, König, Damen …), Kranz, Zettel-Layout, "
    "Spieler und Spitznamen. Für Regel- und Wissensfragen statt SQL benutzen."
)
TOOL_BESCHREIBUNG = (
    "Führt eine Read-only-SQL-Abfrage (nur SELECT / WITH) gegen die Kegel-Datenbank "
    f"(SQLite) aus und gibt die Ergebniszeilen als JSON zurück. Maximal {MAX_ZEILEN} Zeilen."
)


BEISPIELE = """Beispiele für gute Abfragen:
- Wer hat am häufigsten gewonnen?
  SELECT spieler, count(*) AS siege FROM v_ergebnis WHERE platz = 1 GROUP BY spieler ORDER BY siege DESC LIMIT 5
- Was ist der Rekord von {spieler}? (Platz, Rechenfehler und Bemerkung gehören dazu, nichts dazuerfinden)
  SELECT datum, gesamt, gesamt_zettel, platz, rechenfehler, unsicher, bemerkung FROM v_ergebnis
  WHERE spieler = '{spieler}' ORDER BY gesamt DESC LIMIT 3
- Was war der Punkterekord an einem Abend? (nie nur MAX(): Spieler und Datum gehören dazu)
  SELECT spieler, datum, gesamt FROM v_ergebnis WHERE platz IS NOT NULL ORDER BY gesamt DESC LIMIT 3
- Bestes Ergebnis im Dortmunder Bild:
  SELECT spieler, datum, dortmunder_bild FROM v_ergebnis ORDER BY dortmunder_bild DESC LIMIT 5
- Punkteschnitt der Mitglieder mit mindestens 10 Abenden:
  SELECT spieler, round(avg(gesamt), 1) AS schnitt, count(*) AS abende FROM v_ergebnis
  WHERE gast = 0 AND platz IS NOT NULL GROUP BY spieler HAVING count(*) >= 10 ORDER BY schnitt DESC
- Rekord für Gossen an einem Abend (= Fehlwürfe in den Vollen, pro Spieler und Abend gruppieren):
  SELECT spieler, datum, count(*) AS fehlwuerfe FROM v_wurf WHERE disziplin = 'volle' AND kegel = 0
  GROUP BY ergebnis_id ORDER BY fehlwuerfe DESC LIMIT 5
- Waren wir bei 4-5-7-3-1 schon mal nah dran? („nah dran“ = vier der fünf Ziffern in Folge)
  SELECT spieler, datum, disziplin, folge FROM v_wurffolge WHERE folge LIKE '%-4-5-7-3-%' OR folge LIKE '%-5-7-3-1-%' ORDER BY datum DESC LIMIT 5
- Wie viele Gossen wirft {spieler} im Schnitt pro Abend? (Abende NIE über v_wurf zählen – dort ist
  jede Zeile ein Wurf; Abende kommen aus v_ergebnis)
  SELECT g.gossen * 1.0 / a.abende AS schnitt, g.gossen, a.abende FROM
  (SELECT count(*) AS gossen FROM v_wurf WHERE spieler = '{spieler}' AND disziplin = 'volle' AND kegel = 0) g,
  (SELECT count(*) AS abende FROM v_ergebnis WHERE spieler = '{spieler}') a
- Gab es einen Abend, an dem ALLE über 200 Punkte hatten? („alle“ = der schlechteste des Abends,
  also MIN über den ganzen Abend, nicht nur die Spieler über 200 zählen)
  SELECT datum, count(*) AS spieler, min(gesamt) AS schlechtester FROM v_ergebnis WHERE platz IS NOT NULL
  GROUP BY datum HAVING min(gesamt) > 200 ORDER BY datum
- Wann hatte {spieler} den 1000. Wurf?
  SELECT datum, wuerfe_kumuliert FROM v_wuerfe_kumuliert WHERE spieler = '{spieler}' AND wuerfe_kumuliert >= 1000 ORDER BY datum LIMIT 1
- Welches Mitglied war am seltensten da? (Gäste und „Unbekannt …“-Platzhalter ausschließen)
  SELECT spieler, count(*) AS abende FROM v_ergebnis WHERE gast = 0 AND spieler NOT LIKE 'Unbekannt%'
  GROUP BY spieler ORDER BY abende ASC LIMIT 5
- Wie oft war {spieler} dabei? (Spitznamen vorher in den kanonischen Namen übersetzen)
  SELECT count(*) AS abende, min(datum) AS erster FROM v_ergebnis WHERE spieler = '{spieler}'
- Warum gab es im Oktober 2020 kein Kegeln? / Für welche Abende fehlt der Zettel?
  SELECT datum, status, grund FROM v_termine WHERE datum LIKE '2020-10%'
  SELECT datum, grund FROM v_termine WHERE status = 'gespielt_ohne_zettel' ORDER BY datum
- Wer hat den letzten Abend gewonnen? („letzter“ = jüngstes Datum, nicht höchste Punktzahl)
  SELECT datum, spieler, gesamt FROM v_ergebnis WHERE datum = (SELECT max(datum) FROM spielabend) AND platz = 1
- Immer die Spalte ausgeben, nach der sortiert wird (z. B. dortmunder_bild, nicht nur gesamt).
- Mehrteilige Frage („wie viele … und wann der letzte“): Gesamtzahl und Datum in EINER Abfrage
  ohne GROUP BY, oder zwei getrennte Abfragen. Nie eine Teilmenge als Gesamtzahl ausgeben.
  SELECT count(*) AS kraenze, max(datum) AS letzter FROM v_wurf WHERE spieler = '{spieler}' AND kegel >= 10
- Nenne nur Werte, die wirklich im Tool-Ergebnis stehen; keine Kategorien erfinden, die nicht vorkamen.
"""


def beispiel_spieler() -> str:
    """Name für die Beispielabfragen im Prompt: das Mitglied mit den meisten Abenden."""
    try:
        con = oeffne_db()
        try:
            zeile = con.execute("SELECT spieler FROM v_ergebnis WHERE gast = 0 AND spieler NOT LIKE 'Unbekannt%' "
                                "GROUP BY spieler ORDER BY count(*) DESC, spieler LIMIT 1").fetchone()
        finally:
            con.close()
        return zeile[0] if zeile else "Anna"
    except Exception:
        return "Anna"


def persona() -> str:
    """„unseres Kegelvereins „X“ aus Y“ bzw. „unserer Kegelrunde“, je nach verein.json."""
    if not VEREIN["name"]:
        return "unserer Kegelrunde"
    return f"unseres Kegelvereins „{VEREIN['name']}“" + (f" aus {VEREIN['ort']}" if VEREIN["ort"] else "")


def namensliste() -> str:
    """Kanonische Namen mit Spitznamen und Gast-Status aus der Datenbank."""
    try:
        con = oeffne_db()
        zeilen = []
        for name, gast in con.execute("SELECT name, gast FROM spieler ORDER BY name"):
            aliasse = [a for (a,) in con.execute(
                "SELECT alias FROM spieler_alias a JOIN spieler s ON s.id = a.spieler_id "
                "WHERE s.name = ? AND lower(alias) != lower(?) ORDER BY alias", (name, name))]
            teil = name + (" (Gast)" if gast else "")
            if aliasse:
                teil += ": " + ", ".join(aliasse)
            zeilen.append(teil)
        return "Spieler (kanonischer Name: Spitznamen auf den Zetteln):\n- " + "\n- ".join(zeilen) + "\n"
    except Exception:
        return ""


def regeln_nachschlagen(abschnitt: str | None = None) -> str:
    """Komplettes Regeldokument oder nur die Abschnitte, in denen das Stichwort vorkommt."""
    text = regeln_text()
    if not abschnitt or not abschnitt.strip():
        return text
    teile = re.split(r"(?m)^(?=## )", text)
    stich = abschnitt.strip().lower()
    treffer = [t for t in teile if stich in t.lower()]
    return "\n".join(treffer) if treffer else text


# Stichwort in der Frage -> Abschnitt des Regeldokuments, der automatisch mitgegeben wird.
# Kleine Modelle rufen das Regel-Tool oft nicht auf; so bekommen sie den Text trotzdem.
REGEL_STICHWORTE = [
    (r"\bbild(er|s)?\b|dortmunder|durchgang|durchg[äa]nge|vorderholz|hinterholz|multiplikator", "Dortmunder Bild"),
    (r"\bkranz|kr[äa]nze|k[öo]nig|alle neune|kegelwert", "Kegelwerte"),
    (r"\bdamen?\b|bauer|vorderholz|hinterholz|k[öo]nig|raute|kegel hei[ßs]", "Die Kegel und ihre Namen"),
    (r"abr[äa]um|slot", "Abräumen"),
    (r"\bvolle|in die vollen|gestrichen|streich", "In die Vollen"),
    (r"regel|wie funktioniert|wie l[äa]uft|wie wird gez[äa]hlt|wie viele w[üu]rfe|wieviele w[üu]rfe|ablauf|disziplin", "Ablauf eines Spielabends"),
    (r"rechenfehler|verrechnet", "Rechenfehler"),
    (r"zettel|vordruck|spalte", "Zettel-Layout"),
    (r"spitzname|gast|g[äa]ste|wer ist|hei[ßs]t eigentlich|alias", "Spieler, Spitznamen und Gäste"),
    (r"wurfz[äa]hlung|jubil[äa]um|10000|1000\.", "Wurfzählung"),
    (r"verein|hei[ßs]en wir|hei[ßs]t unser|gegr[üu]ndet|gr[üu]ndung|urkunde|\bbahn\b|kegelbahn|"
     r"wo kegeln|seit wann|t-shirt|kasse|beitr[äa]g|weihnacht|tradition|ausgetreten|ehemalig"
     + ("|" + VEREIN["stichworte"] if VEREIN["stichworte"] else ""), "Unser Verein"),
]
MAX_REGEL_KONTEXT = 6000


def regel_kontext(frage: str) -> str:
    """Passende Regelabschnitte zu einer Frage (leer, wenn keine Regelfrage erkennbar)."""
    f = frage.lower()
    treffer: list[str] = []
    for muster, abschnitt in REGEL_STICHWORTE:
        if re.search(muster, f) and abschnitt not in treffer:
            treffer.append(abschnitt)
    if not treffer:
        return ""
    text = regeln_text()
    teile = re.split(r"(?m)^(?=## )", text)
    ausgewaehlt = []
    for t in teile:
        kopf = t.split("\n", 1)[0].lower()
        if any(a.lower() in kopf for a in treffer):
            ausgewaehlt.append(t.strip())
    kontext = "\n\n".join(ausgewaehlt)[:MAX_REGEL_KONTEXT]
    return kontext


WOCHENTAGE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
MONATE_WERT = {m: i + 1 for i, m in enumerate(
    ["januar", "februar", "märz", "april", "mai", "juni", "juli", "august",
     "september", "oktober", "november", "dezember"])}
RE_WERT_ISO = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
RE_WERT_NUM = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(20\d{2})\b")
RE_WERT_TEXT = re.compile(r"\b(\d{1,2})\.\s*(" + "|".join(MONATE_WERT) + r")\s+(20\d{2})\b", re.I)


def vierter_freitag(jahr: int, monat: int) -> _dt.date:
    erster = _dt.date(jahr, monat, 1)
    return erster + _dt.timedelta(days=(4 - erster.weekday()) % 7 + 21)


def naechste_termine(heute: _dt.date, anzahl: int = 3) -> list[_dt.date]:
    """Die nächsten Kegeltermine nach dem Rhythmus (vierter Freitag im Monat), ab heute."""
    termine, j, m = [], heute.year, heute.month
    while len(termine) < anzahl:
        t = vierter_freitag(j, m)
        if t >= heute:
            termine.append(t)
        m += 1
        if m > 12:
            m, j = 1, j + 1
    return termine


RE_ZEITFRAGE = re.compile(r"heute|aktuelle[sn]? datum|datum haben|uhrzeit|wie sp[äa]t|n[äa]chste|übern[äa]chste|wann ist|wann findet"
                          r"|welcher tag|wochentag|termin|wie lange|lange her|\bher\b|wann war|letzte[sn]? (kegeln|abend|mal)", re.I)


RE_DATENFRAGE = re.compile(r"\bwer\b|wie viele|wieviele|wie oft|wann|beste[rsn]?\b|rekord|meisten|schnitt|durchschnitt"
                           r"|seltensten|h[äa]ufigsten|geworfen|gewonnen|gab es|wie viel", re.I)


RE_REGELFRAGE = re.compile(r"hat man|gibt (er|es|sie|ein|eine|einen)\b|was ist (ein|eine|der|die) |was sind|was bedeutet|wie sieht|wie funktioniert"
                           r"|darf man|wie wird|welche kegel|hei[ßs]en|wie z[äa]hlt", re.I)


def ist_regelfrage(frage: str) -> bool:
    """Fragt, wie gespielt/gezählt wird -> Antwort aus dem Regelauszug, Sperre greift nicht."""
    return bool(RE_REGELFRAGE.search(frage))


def ist_datenfrage(frage: str) -> bool:
    """Fragt nach konkreten Ergebnissen/Statistiken -> ohne SQL darf keine Zahl genannt werden,
    auch wenn wegen eines Stichworts (Bild, Kranz …) ein Regelauszug mitgeliefert wurde."""
    return bool(RE_DATENFRAGE.search(frage))


def ist_zeitfrage(frage: str) -> bool:
    """Fragen nach heute/Uhrzeit/nächstem Termin: Antwort kommt aus dem Zeitkontext, nicht aus SQL."""
    return bool(RE_ZEITFRAGE.search(frage))


def zeitkontext(jetzt: _dt.datetime | None = None, mit_terminen: bool = True) -> str:
    """Eine Zeile mit heutigem Datum, Uhrzeit, letztem Zettel-Abend und (optional) den nächsten
    Terminen. Der kurze Teil hängt am System-Prompt (ca. 40 Token, pro Frage erneuert, landet nicht
    im Verlauf); die Termine kommen nur bei Terminfragen zur Frage dazu."""
    jetzt = jetzt or _dt.datetime.now()
    heute = jetzt.date()
    t1, t2, t3 = naechste_termine(heute)
    def f(t): return f"{WOCHENTAGE[t.weekday()][:2]} {t:%d.%m.%Y}"
    letzter = ""
    try:
        con = oeffne_db()
        try:
            (d,) = con.execute("SELECT max(datum) FROM spielabend").fetchone()
        finally:
            con.close()
        if d:
            dl = _dt.date.fromisoformat(d)
            letzter = f" Letzter Kegelabend mit Zettel: {f(dl)} (vor {(heute - dl).days} Tagen)."
    except Exception:
        pass
    kurz = f"[Heute ist {WOCHENTAGE[heute.weekday()]}, der {heute:%d.%m.%Y}, {jetzt:%H:%M} Uhr.{letzter}]"
    if not mit_terminen:
        return kurz
    return (kurz[:-1] + f" Kegeltermine nach Rhythmus (4. Freitag, sofern nicht abgesagt): nächster {f(t1)}, "
            f"übernächster {f(t2)}, danach {f(t3)}.]")


def mit_regelkontext(frage: str) -> str:
    """Nutzerfrage, bei Regelfragen ergänzt um den passenden Auszug aus KEGEL_REGELN.md."""
    kontext = regel_kontext(frage)
    if not kontext:
        return frage
    return (f"{frage}\n\n[Auszug aus unseren Kegelregeln. Reine Regelfragen (wie wird gespielt, was ist ein …, "
            f"wie viele Würfe hat man) direkt aus dem Auszug beantworten, ohne SQL. Fragen nach Personen, "
            f"Häufigkeiten, Rekorden oder Daten (wer, wie oft, wann, am häufigsten) brauchen weiterhin eine "
            f"SQL-Abfrage; der Auszug erklärt dann nur die Begriffe.]\n{kontext}")


def system_prompt(kurz: bool = False) -> str:
    """kurz=True: kompakte Regeln statt der ganzen KEGEL_REGELN.md (spart ~2500 Tokens,
    sinnvoll für lokale Modelle mit kleiner GPU)."""
    regeln = REGELN_KURZ + VEREIN["prompt_zusatz"] if kurz else regeln_text()
    return SYSTEM_PROMPT.format(
        verein=persona(),
        schema=SCHEMA.read_text(encoding="utf-8"),
        regeln=regeln + "\n" + namensliste() + "\n" + BEISPIELE.replace("{spieler}", beispiel_spieler()),
    )


def oeffne_db() -> sqlite3.Connection:
    if not DB_PATH.exists():
        sys.exit(f"{DB_PATH} fehlt. Erst `python import_zettel.py` ausführen.")
    # check_same_thread=False: die Weboberfläche ruft das Tool aus einem Worker-Thread auf;
    # Zugriffe sind dort über eine Sperre serialisiert.
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con


def sql_abfrage(con: sqlite3.Connection, sql: str) -> str:
    """Führt SELECT-Abfragen aus. Schreibende Statements werden abgewiesen
    (die Verbindung ist zusätzlich read-only geöffnet)."""
    erster = sql.strip().lstrip("(").split(None, 1)[0].upper() if sql.strip() else ""
    if erster not in {"SELECT", "WITH"}:
        return json.dumps({"fehler": "Nur SELECT/WITH-Abfragen sind erlaubt."}, ensure_ascii=False)
    try:
        cur = con.execute(sql)
        zeilen = [dict(r) for r in cur.fetchmany(MAX_ZEILEN + 1)]
    except sqlite3.Error as e:
        return json.dumps({"fehler": str(e)}, ensure_ascii=False)
    abgeschnitten = len(zeilen) > MAX_ZEILEN
    return json.dumps(
        {"zeilen": zeilen[:MAX_ZEILEN], "anzahl": len(zeilen[:MAX_ZEILEN]),
         "abgeschnitten": abgeschnitten},
        ensure_ascii=False, default=str,
    )


class KegelGPTBasis:
    """Gemeinsamer Teil: DB, Tool-Ausführung, Protokoll der SQL-Abfragen."""

    def __init__(self, model: str, zeige_sql: bool = True):
        self.model = model
        self.con = oeffne_db()
        self.zeige_sql = zeige_sql
        self.sql_protokoll: list[tuple[str, str]] = []  # (sql, ergebnis-json) der letzten Frage
        self.aktuelle_frage: str = ""
        self.phase: str = ""          # was der Bot gerade tut (für die Anzeige in der Web-App)
        self.letztes_tool: str = ""
        self.nutzer: str = ""         # Name des Fragenden (aus der Web-App), für „ich“/„mein“

    def bekannte_namen(self) -> dict[str, str]:
        """Kleingeschriebene Namen und Spitznamen -> kanonischer Spielername."""
        namen = {}
        for (n,) in self.con.execute("SELECT name FROM spieler"):
            namen[n.lower()] = n
        for a, n in self.con.execute("SELECT a.alias, s.name FROM spieler_alias a JOIN spieler s ON s.id = a.spieler_id"):
            namen.setdefault(a.lower(), n)
        return namen

    @staticmethod
    def werte_im_text(text: str) -> set[str]:
        """Belegbare Angaben: Daten (als ISO) und Zahlen ab 100 (Tausenderpunkte entfernt)."""
        werte: set[str] = set()
        for m in RE_WERT_ISO.finditer(text):
            werte.add(f"{m[1]}-{m[2]}-{m[3]}"); werte.add(m[1])
        for m in RE_WERT_NUM.finditer(text):
            werte.add(f"{m[3]}-{int(m[2]):02d}-{int(m[1]):02d}"); werte.add(m[3])
        for m in RE_WERT_TEXT.finditer(text):
            werte.add(f"{m[3]}-{MONATE_WERT[m[2].lower()]:02d}-{int(m[1]):02d}"); werte.add(m[3])
        # Zahlen: Tausenderpunkte entfernen, Dezimalteil abschneiden (258,6 / 258.6 / 258 -> 258)
        for m in re.finditer(r"(?<![\d.,-])(\d{1,3}(?:\.\d{3})+|\d+)(?:[.,](\d+))?(?![\d])", text):
            ganz = m[1]
            if "." in ganz and m[2] is None and not re.fullmatch(r"\d{1,3}(?:\.\d{3})+", ganz):
                continue
            ganz = ganz.replace(".", "")
            if len(ganz) >= 3:
                werte.add(ganz)
        return werte

    def unbelegte_werte(self, antwort: str) -> list[str]:
        """Daten und größere Zahlen in der Antwort, die weder in Abfrageergebnissen noch in der
        Frage, dem Kontext oder früheren Nachrichten vorkommen – typische Erfindungen."""
        belegt: set[str] = set()
        for m in self.messages[:-1]:          # die letzte Nachricht ist die zu prüfende Antwort selbst
            inhalt = m.get("content")
            if isinstance(inhalt, str):
                belegt |= self.werte_im_text(inhalt)
            elif isinstance(inhalt, list):
                for teil in inhalt:
                    t = teil.get("content") if isinstance(teil, dict) else getattr(teil, "text", None)
                    if isinstance(t, str):
                        belegt |= self.werte_im_text(t)
        return sorted(self.werte_im_text(antwort) - belegt)

    def nutzerkontext(self) -> str:
        """Eine Zeile, wer gerade fragt: löst „ich“, „mein“, „mir“ auf den Spieler auf."""
        if not self.nutzer:
            return ""
        kanon = self.bekannte_namen().get(self.nutzer.strip().lower())
        if kanon:
            return (f"[Der Fragende heißt {self.nutzer}; in der Datenbank ist das der Spieler '{kanon}'. "
                    f"„ich“, „mein“, „mir“, „habe ich“ in Fragen beziehen sich auf '{kanon}'.]")
        return (f"[Der Fragende heißt {self.nutzer}; ein Spieler dieses Namens ist in der Datenbank nicht "
                f"bekannt. Bei „ich“-Fragen sag das und frag, unter welchem Namen die Person kegelt.]")

    def setze_phase(self, text: str) -> None:
        self.phase = text

    def tool_aufruf(self, name: str, eingabe: dict) -> str:
        """Verteilt einen Tool-Aufruf nach Namen."""
        if name == "regeln":
            self.setze_phase("lese die Regeln nach…"); self.letztes_tool = "Regeln nachgelesen"
            abschnitt = (eingabe or {}).get("abschnitt")
            text = regeln_nachschlagen(abschnitt)
            self.sql_protokoll.append((f"[regeln: {abschnitt or 'alles'}]", text[:200]))
            return text
        self.setze_phase("befrage die Datenbank…"); self.letztes_tool = "Datenbank befragt"
        return self.tool_ausfuehren(eingabe)

    def tool_ausfuehren(self, eingabe: dict) -> str:
        sql = (eingabe or {}).get("sql", "") or ""
        if self.zeige_sql:
            print(f"\n  [SQL] {(eingabe or {}).get('zweck') or ''}\n  {sql.strip()}\n")
        ergebnis = self.pruefe_sql(sql) or sql_abfrage(self.con, sql)
        ergebnis = self.ergaenze_hinweis(ergebnis)
        self.sql_protokoll.append((sql, ergebnis))
        return ergebnis

    def pruefe_sql(self, sql: str) -> str | None:
        """Harte Sperren für typische Fehler kleiner Modelle. Gibt eine Fehlermeldung
        als Tool-Ergebnis zurück oder None, wenn die Abfrage laufen darf."""
        norm = re.sub(r"\s+", " ", sql.strip().lower())
        frage = (self.aktuelle_frage or "").lower()
        namen = self.bekannte_namen()
        for wert in re.findall(r"spieler\s*(?:=|like)\s*'([^']+)'", norm):
            klar = wert.strip("%").strip()
            if klar and not klar.startswith("unbekannt") and klar not in namen:
                hinweis = ""
                if klar in ("ich", "mir", "mein", "meine", "mich"):
                    hinweis = (f" Der Fragende heißt {self.nutzer}." if self.nutzer else
                               " Wer „ich“ ist, ist nicht bekannt; frag nach dem Namen.")
                return json.dumps({"fehler": f"Einen Spieler '{wert}' gibt es in der Datenbank nicht (weder als Name "
                                   f"noch als Spitzname).{hinweis} Bekannte Namen stehen im Prompt; nicht raten, "
                                   f"sondern den passenden kanonischen Namen verwenden oder nachfragen."},
                                  ensure_ascii=False)
        if re.search(r"\b(rechenfehler|unsicher)\s*=\s*[01]", norm) and not re.search(
                r"rechenfehler|unsicher|sicher|verrechnet", frage):
            return json.dumps({"fehler": "Nicht nach rechenfehler/unsicher filtern. Diese Zeilen zählen "
                               "normal mit. Entferne den Filter und frage erneut ab."}, ensure_ascii=False)
        if re.search(r"kegel\s*=\s*0\b", norm) and "disziplin = 'volle'" not in norm and "v_wurffolge" not in norm:
            return json.dumps({"fehler": "Gossen/Fehlwürfe sind nur in den Vollen zählbar (im Abräumen und "
                               "Dortmunder Bild sind einzelne Fehlwürfe nicht erfasst). Ergänze "
                               "disziplin = 'volle' und frage erneut ab."}, ensure_ascii=False)
        if any(norm == re.sub(r"\s+", " ", alt.strip().lower()) for alt, _ in self.sql_protokoll):
            return json.dumps({"fehler": "Diese identische Abfrage wurde schon ausgeführt bzw. ist schon "
                               "fehlgeschlagen. Ändere die Abfrage (Spalten/Tabellen prüfen) statt sie zu "
                               "wiederholen."}, ensure_ascii=False)
        return None

    @staticmethod
    def ergaenze_hinweis(ergebnis: str) -> str:
        """Hängt an SQLite-Fehler einen konkreten Korrekturhinweis an."""
        if '"fehler"' not in ergebnis or "no such column" not in ergebnis:
            return ergebnis
        hinweise = []
        if "spieler_id" in ergebnis or ".id" in ergebnis:
            hinweise.append("Die Views haben keine Spalte id/spieler_id für Joins; der Spielername steht "
                            "direkt in der Spalte spieler. Join mit spieler/spielabend weglassen.")
        if "disziplin" in ergebnis:
            hinweise.append("v_ergebnis hat keine Spalte disziplin; die Disziplinen sind dort die Spalten "
                            "volle, abraeumen, dortmunder_bild. disziplin gibt es nur in v_wurf/v_wurffolge.")
        if not hinweise:
            hinweise.append("Spaltennamen im Spickzettel der Views prüfen.")
        d = json.loads(ergebnis)
        d["hinweis"] = " ".join(hinweise)
        return json.dumps(d, ensure_ascii=False)

    def neue_frage(self, text: str = "") -> None:
        self.sql_protokoll = []
        self.aktuelle_frage = text


class KegelGPTOllama(KegelGPTBasis):
    def __init__(self, model: str, zeige_sql: bool = True, think: bool | None = None,
                 kurz: bool = False):
        super().__init__(model, zeige_sql)
        import ollama  # lokal, kein API-Key nötig
        self.ollama = ollama
        self.think = False if think is None else think  # Denkmodus kostet ~80 s pro Frage
        self.system_basis = system_prompt(kurz)
        self.messages: list[dict] = [{"role": "system", "content": self.system_basis}]
        self.tools = [
            {"type": "function",
             "function": {"name": "sql_abfrage", "description": TOOL_BESCHREIBUNG,
                          "parameters": TOOL_SCHEMA}},
            {"type": "function",
             "function": {"name": "regeln", "description": REGELN_TOOL_BESCHREIBUNG,
                          "parameters": REGELN_TOOL_SCHEMA}},
        ]

    def frage(self, text: str) -> str:
        self.neue_frage(text)
        # Datum/Uhrzeit hängen am System-Prompt (pro Frage erneuert, landet nicht im Verlauf);
        # die Terminliste kommt nur bei Terminfragen dazu – spart Kontext bei allen anderen Fragen.
        self.messages[0] = {"role": "system", "content": self.system_basis + "\n\n" + zeitkontext(mit_terminen=False)
                            + ("\n" + self.nutzerkontext() if self.nutzer else "")}
        vorspann = zeitkontext(mit_terminen=True) + "\n" if ist_zeitfrage(text) else ""
        self.messages.append({"role": "user", "content": vorspann + mit_regelkontext(text)})
        nachgebessert = False
        werte_geprueft = False
        for runde in range(MAX_TOOL_RUNDEN):
            # die SQL-Abfrage selbst dauert nur Millisekunden; sichtbar ist vor allem das Formulieren danach
            self.setze_phase("denke nach…" if runde == 0 else f"{self.letztes_tool}, formuliere die Antwort…")
            antwort = self.ollama.chat(model=self.model, messages=self.messages, tools=self.tools,
                                       think=self.think,
                                       options={"temperature": 0, "num_ctx": OLLAMA_NUM_CTX, "num_gpu": OLLAMA_NUM_GPU},
                                       keep_alive="30m")
            msg = antwort.message
            self.messages.append({"role": "assistant", "content": msg.content or "",
                                  "tool_calls": [tc.model_dump() for tc in (msg.tool_calls or [])]})
            if not msg.tool_calls:
                antwort_text = msg.content or ""
                # Sperre: Datenfrage mit Zahlen beantwortet, aber nie die Datenbank gefragt -> einmal nachbessern
                nur_regeln = [s for s, _ in self.sql_protokoll if not s.startswith("[regeln")] == []
                if (not nachgebessert and nur_regeln and not ist_zeitfrage(text)
                        and (not regel_kontext(text) or (ist_datenfrage(text) and not ist_regelfrage(text)))
                        and re.search(r"\d", antwort_text)):
                    nachgebessert = True
                    self.sql_protokoll.append(("[Sperre: Antwort mit Zahlen ohne SQL-Abfrage, Nachbesserung angefordert]", ""))
                    self.messages.append({"role": "user", "content": (
                        "[Hinweis vom System: Du hast keine Datenbankabfrage gemacht, aber konkrete Zahlen genannt. "
                        "Antworte nur mit Ergebnissen aus `sql_abfrage` – oder stelle eine Rückfrage, wenn unklar ist, "
                        "worauf sich die Frage bezieht. Keine Zahlen erfinden.]")})
                    continue
                fehlend = self.unbelegte_werte(antwort_text)
                if fehlend and not werte_geprueft:
                    werte_geprueft = True
                    self.sql_protokoll.append((f"[Sperre: unbelegte Angaben {', '.join(fehlend)}, Nachbesserung angefordert]", ""))
                    self.messages.append({"role": "user", "content": (
                        f"[Hinweis vom System: Die Angaben {', '.join(fehlend)} stehen in keinem Abfrageergebnis dieser "
                        "Unterhaltung. Frage sie per `sql_abfrage` nach oder lass sie weg – keine Zahlen, Daten oder "
                        "Platzierungen aus dem Gedächtnis ergänzen.]")})
                    continue
                return antwort_text
            for tc in msg.tool_calls:
                args = tc.function.arguments
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {"sql": args}
                ergebnis = self.tool_aufruf(tc.function.name, args)
                self.messages.append({"role": "tool", "content": ergebnis,
                                      "tool_name": tc.function.name})
        return "Abbruch: zu viele Tool-Aufrufe ohne Antwort."


class KegelGPTClaude(KegelGPTBasis):
    def __init__(self, model: str, zeige_sql: bool = True):
        super().__init__(model, zeige_sql)
        import anthropic
        self.anthropic = anthropic
        self.client = anthropic.Anthropic()
        self.messages: list[dict] = []
        self.system = [{"type": "text", "text": system_prompt(),
                        "cache_control": {"type": "ephemeral"}}]
        self.tools = [{"name": "sql_abfrage", "description": TOOL_BESCHREIBUNG,
                       "input_schema": TOOL_SCHEMA, "strict": True},
                      {"name": "regeln", "description": REGELN_TOOL_BESCHREIBUNG,
                       "input_schema": REGELN_TOOL_SCHEMA, "strict": True}]

    def frage(self, text: str) -> str:
        self.neue_frage(text)
        self.messages.append({"role": "user", "content": zeitkontext(mit_terminen=ist_zeitfrage(text)) + "\n" + mit_regelkontext(text)})
        while True:
            antwort = self.client.messages.create(
                model=self.model, max_tokens=16000, system=self.system,
                tools=self.tools, messages=self.messages,
            )
            self.messages.append({"role": "assistant", "content": antwort.content})
            if antwort.stop_reason == "refusal":
                return "Die Anfrage wurde abgelehnt."
            if antwort.stop_reason != "tool_use":
                return "".join(b.text for b in antwort.content if b.type == "text")
            ergebnisse = [{"type": "tool_result", "tool_use_id": b.id,
                           "content": self.tool_aufruf(b.name, b.input)}
                          for b in antwort.content if b.type == "tool_use"]
            self.messages.append({"role": "user", "content": ergebnisse})


def api_schluessel(backend: str) -> str:
    """API-Schlüssel aus der Umgebungsvariable oder der Schlüsseldatei im Projektordner."""
    _, env, datei = OPENAI_KOMPATIBEL[backend]
    wert = os.environ.get(env, "").strip()
    pfad = Path(__file__).parent / datei
    if not wert and pfad.exists():
        wert = pfad.read_text(encoding="utf-8").strip()
    if not wert:
        raise SystemExit(f"Kein API-Schlüssel für {backend}: Umgebungsvariable {env} setzen "
                         f"oder den Schlüssel in die Datei {datei} im Projektordner schreiben.")
    return wert


class KegelGPTOpenAI(KegelGPTBasis):
    """Cloud-Backend über das OpenAI-Protokoll (Mistral u. a.). Gleiche Schleife, Sperren und
    Kontext-Einblendungen wie das Ollama-Backend; Nachrichtenformat nach OpenAI-Konvention."""

    def __init__(self, backend: str, model: str, zeige_sql: bool = True, kurz: bool = True):
        super().__init__(model, zeige_sql)
        from openai import OpenAI
        basis_url = OPENAI_KOMPATIBEL[backend][0]
        self.backend = backend
        self.client = OpenAI(base_url=basis_url, api_key=api_schluessel(backend))
        self.system_basis = system_prompt(kurz)
        self.messages: list[dict] = [{"role": "system", "content": self.system_basis}]
        self.tools = [
            {"type": "function",
             "function": {"name": "sql_abfrage", "description": TOOL_BESCHREIBUNG,
                          "parameters": TOOL_SCHEMA}},
            {"type": "function",
             "function": {"name": "regeln", "description": REGELN_TOOL_BESCHREIBUNG,
                          "parameters": REGELN_TOOL_SCHEMA}},
        ]
        self.letzte_tokens = (0, 0)   # (Input, Output) der letzten Frage, für die Kostenschätzung

    def _chat_mit_wiederholung(self):
        """Eine Modellrunde; bei 429 (Minutenlimit des Anbieters) mit wachsender Pause erneut versuchen."""
        import time as _time
        from openai import RateLimitError
        pause = 2.0
        for versuch in range(6):
            try:
                return self.client.chat.completions.create(
                    model=self.model, messages=self.messages, tools=self.tools, temperature=0)
            except RateLimitError:
                if versuch == 5:
                    raise
                self.setze_phase(f"warte auf den Anbieter ({int(pause)} s)…")
                _time.sleep(pause)
                pause = min(pause * 2, 30)

    def frage(self, text: str) -> str:
        self.neue_frage(text)
        self.messages[0] = {"role": "system", "content": self.system_basis + "\n\n" + zeitkontext(mit_terminen=False)
                            + ("\n" + self.nutzerkontext() if self.nutzer else "")}
        vorspann = zeitkontext(mit_terminen=True) + "\n" if ist_zeitfrage(text) else ""
        self.messages.append({"role": "user", "content": vorspann + mit_regelkontext(text)})
        nachgebessert = False
        werte_geprueft = False
        ein = aus = 0
        for runde in range(MAX_TOOL_RUNDEN):
            self.setze_phase("denke nach…" if runde == 0 else f"{self.letztes_tool}, formuliere die Antwort…")
            antwort = self._chat_mit_wiederholung()
            if antwort.usage:
                ein += antwort.usage.prompt_tokens or 0
                aus += antwort.usage.completion_tokens or 0
            self.letzte_tokens = (ein, aus)
            msg = antwort.choices[0].message
            eintrag = {"role": "assistant", "content": msg.content or ""}
            if msg.tool_calls:
                eintrag["tool_calls"] = [{"id": tc.id, "type": "function",
                                          "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                                         for tc in msg.tool_calls]
            self.messages.append(eintrag)
            if not msg.tool_calls:
                antwort_text = msg.content or ""
                nur_regeln = [s for s, _ in self.sql_protokoll if not s.startswith("[regeln")] == []
                if (not nachgebessert and nur_regeln and not ist_zeitfrage(text)
                        and (not regel_kontext(text) or (ist_datenfrage(text) and not ist_regelfrage(text)))
                        and re.search(r"\d", antwort_text)):
                    nachgebessert = True
                    self.sql_protokoll.append(("[Sperre: Antwort mit Zahlen ohne SQL-Abfrage, Nachbesserung angefordert]", ""))
                    self.messages.append({"role": "user", "content": (
                        "[Hinweis vom System: Du hast keine Datenbankabfrage gemacht, aber konkrete Zahlen genannt. "
                        "Antworte nur mit Ergebnissen aus `sql_abfrage` – oder stelle eine Rückfrage, wenn unklar ist, "
                        "worauf sich die Frage bezieht. Keine Zahlen erfinden.]")})
                    continue
                fehlend = self.unbelegte_werte(antwort_text)
                if fehlend and not werte_geprueft:
                    werte_geprueft = True
                    self.sql_protokoll.append((f"[Sperre: unbelegte Angaben {', '.join(fehlend)}, Nachbesserung angefordert]", ""))
                    self.messages.append({"role": "user", "content": (
                        f"[Hinweis vom System: Die Angaben {', '.join(fehlend)} stehen in keinem Abfrageergebnis dieser "
                        "Unterhaltung. Frage sie per `sql_abfrage` nach oder lass sie weg – keine Zahlen, Daten oder "
                        "Platzierungen aus dem Gedächtnis ergänzen.]")})
                    continue
                return antwort_text
            for tc in msg.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {"sql": tc.function.arguments}
                ergebnis = self.tool_aufruf(tc.function.name, args)
                self.messages.append({"role": "tool", "tool_call_id": tc.id, "content": ergebnis})
        return "Abbruch: zu viele Tool-Aufrufe ohne Antwort."


def erzeuge_bot(backend: str, model: str | None, zeige_sql: bool = True,
                think: bool | None = None, kurz: bool = False):
    model = model or STANDARD_MODELLE[backend]
    if backend == "ollama":
        return KegelGPTOllama(model, zeige_sql, think, kurz)
    if backend == "claude":
        return KegelGPTClaude(model, zeige_sql)
    if backend in OPENAI_KOMPATIBEL:
        return KegelGPTOpenAI(backend, model, zeige_sql, kurz=True)
    raise ValueError(f"Unbekanntes Backend: {backend}")


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(description="Kai (Kegel-AI)")
    ap.add_argument("--backend", choices=["ollama", "claude", "mistral"],
                    default=os.environ.get("KEGEL_GPT_BACKEND", "ollama"))
    ap.add_argument("--model", default=os.environ.get("KEGEL_GPT_MODEL"))
    ap.add_argument("--think", action="store_true", help="Ollama: Denkmodus einschalten (langsam)")
    ap.add_argument("--ohne-sql", action="store_true", help="SQL-Abfragen nicht anzeigen")
    ap.add_argument("--lang", action="store_true",
                    help="Ollama: komplette KEGEL_REGELN.md statt der kompakten Regeln in den Prompt")
    ap.add_argument("frage", nargs="*")
    args = ap.parse_args(argv)

    bot = erzeuge_bot(args.backend, args.model, zeige_sql=not args.ohne_sql,
                      think=True if args.think else None, kurz=not args.lang)
    if args.frage:
        print(bot.frage(" ".join(args.frage)))
        return
    print(f"Kai ({args.backend}, {bot.model}). Frag mich was zur Kegel-Historie "
          "(Strg+C oder 'exit' zum Beenden).")
    while True:
        try:
            frage = input("\nDu: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not frage or frage.lower() in {"exit", "quit", "ende"}:
            break
        try:
            print("\nKegel-GPT:", bot.frage(frage))
        except Exception as e:  # Verbindungs-/API-Fehler lesbar ausgeben
            print(f"Fehler: {e}")


if __name__ == "__main__":
    main(sys.argv[1:])
