# Kai (Kegel-AI)

Ein Hobbyprojekt für einen Kegelverein: Die handgeschriebenen Ergebniszettel der Kegelabende
landen mit jedem einzelnen Wurf in einer SQLite-Datenbank, und ein Sprachmodell beantwortet
Fragen dazu in natürlicher Sprache. „Wer hat am häufigsten gewonnen?“, „Was ist der Highscore?“,
„Gab es schon mal die Wurffolge 4-5-7-3-1?“, „Wie sieht das dritte Bild aus?“

Das Modell bekommt das Datenbankschema, die Kegelregeln und ein Read-only-SQL-Werkzeug. Es
übersetzt die Frage in SQL, das Programm führt die Abfrage aus, und das Modell formuliert die
Antwort. Dazu gibt es eine kleine Web-App fürs Handy.

Das Repository enthält **nur Code und erfundene Beispieldaten**. Die echten Zettel, Namen und
Fotos des Vereins liegen lokal in einem Ordner, der nicht eingecheckt wird.

## Schnellstart mit den Beispieldaten

```bash
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python import_zettel.py
```

Der Importer liest die Zettel aus `beispiel/data/` (drei erfundene Abende des „KC Beispiel
Neune“), prüft alle Summen und baut `kegel.db`. Danach fragen:

```bash
.venv\Scripts\python kegel_gpt.py "Wer hat am häufigsten gewonnen?"
.venv\Scripts\python kegel_gpt.py                       # interaktiver Chat
```

Die Befehle sind für Windows geschrieben; unter Linux und macOS heißt der Interpreter
`.venv/bin/python`.

## Modell-Backends

| Backend | Aufruf | Voraussetzung |
|---|---|---|
| Ollama, lokal (Standard) | `--backend ollama` | [Ollama](https://ollama.com) mit `qwen3.5:9b`, ca. 8 GB Grafikspeicher |
| Mistral-API | `--backend mistral` | Schlüssel in `MISTRAL_API_KEY` oder in der Datei `.mistralkey` |
| Anthropic-API | `--backend claude` | `ANTHROPIC_API_KEY` (ungetestet) |

Anderes Modell mit `--model`. Weitere OpenAI-kompatible Anbieter lassen sich in
`OPENAI_KOMPATIBEL` in `kegel_gpt.py` eintragen. Erfahrungswerte aus dem Projekt: Ein lokales
9B-Modell braucht 25 bis 30 Sekunden pro Frage und viel Absicherung, `ministral-14b-latest`
antwortet in etwa 3 Sekunden und macht deutlich weniger Fehler. Bei Cloud-Anbietern verlassen
Fragen und Abfrageergebnisse den eigenen Rechner; im Gratis-Tarif dürfen sie je nach Anbieter
zum Training verwendet werden.

Hinweis zu Ollama: Manche Versionen laden das Modell komplett auf die CPU, obwohl es in den
Grafikspeicher passt. `OLLAMA_NUM_GPU` in `kegel_gpt.py` erzwingt die GPU; `ollama ps` sollte
„100% GPU“ zeigen.

## Eigene Daten

Lege neben `beispiel/` einen Ordner `data/` an (er steht in `.gitignore`). Sobald dort
`zettel/` existiert, benutzt das Projekt ihn statt der Beispieldaten. Alternativ zeigt die
Umgebungsvariable `KEGEL_DATEN` auf den Datenordner, `KEGEL_DB` auf die Datenbankdatei.

| Datei | Inhalt |
|---|---|
| `zettel/JJJJ-MM-TT.json` | ein Spielabend pro Datei, Format im Kopf von `import_zettel.py` |
| `spieler.json` | kanonische Namen, Spitznamen auf den Zetteln, Gast-Flag |
| `termine.json` | Termine ohne Zettel mit Status und Grund (abgesagt, Zettel fehlt …), optional |
| `verein.json` | Vereinsname, Ort, Prompt-Zusätze, Beispielfragen der Web-App, optional |
| `verein.md` | Vereinswissen als zusätzliche Regelabschnitte, optional |
| `testfragen.json` | Fragen mit erwarteten Stichworten für `test_llm.py`, optional |

Zettel-Fotos liegen in `fotos/TTMMJJ.jpeg` (ebenfalls nicht eingecheckt), der Pfad steht im
Feld `quelle` der Zettel-Datei.

### Neuen Zettel aufnehmen

1. Foto als `fotos/TTMMJJ.jpeg` ablegen (Datum des Kegelabends, Querformat wie der Zettel).
2. Zettel auslesen und als `data/zettel/JJJJ-MM-TT.json` speichern: Fehlwürfe als 0, Abräumen
   als `[Würfe, Kegel]` pro Slot, Dortmunder Bild als gefallene Kegel je Durchgang, dazu die
   Summen, die auf dem Zettel stehen. Das Auslesen selbst ist Handarbeit oder Aufgabe eines
   Modells mit Bildverständnis; dieses Repository enthält dafür kein Werkzeug.
3. Neue Spieler oder Spitznamen in `data/spieler.json` ergänzen.
4. `import_zettel.py` laufen lassen und die Warnungen prüfen. Eine Warnung bedeutet: Lesefehler
   oder Rechenfehler des Schreibers. Es gilt immer der nachgerechnete Wert; der Zettelwert wird
   zusätzlich gespeichert und die Zeile als Rechenfehler markiert.

Die Regeln in `KEGEL_REGELN.md` beschreiben die Spielweise dieses Vereins (Volle, Abräumen,
Dortmunder Bild). Wer anders kegelt, passt Regeln, Importer und Schema an.

## Web-App fürs Handy

```bash
.venv\Scripts\python web_app.py --host 127.0.0.1          # lokal testen: http://127.0.0.1:8000
.venv\Scripts\python web_app.py --offen --backend mistral
```

- Chatseite ohne externe Abhängigkeiten, installierbar (Manifest und Service Worker). Ist der
  Server aus, zeigt die installierte App „Kai hat heut' frei“ und prüft alle 20 Sekunden erneut.
- Beim ersten Besuch fragt die Seite nach dem Vornamen. Er geht mit jeder Frage mit, sodass
  „Wie oft habe ich gewonnen?“ funktioniert, und landet mit Frage, SQL und Antwort in
  `fragen.log` (Auswertung: `log_auswertung.py`).
- Der Verlauf bleibt im Browser des Geräts gespeichert (`localStorage`). Der Server hält den
  Kontext der letzten Nachrichten pro Nutzer; nach einem Neustart liefert das Gerät die letzten
  Frage-Antwort-Paare mit.
- Nennt die Antwort ein Datum, hängt die App das Zettel-Foto dieses Abends an, mit Zoom-Ansicht.
  Weicht auf dem gezeigten Zettel eine Summe vom nachgerechneten Wert ab, steht das als Hinweis
  unter der Antwort.
- Während das Modell arbeitet, zeigt die Sprechblase die aktuelle Phase.
- Es läuft immer nur eine Frage gleichzeitig ans Modell.

### Zugriff absichern

Der Server bindet nie an alle Netzwerkkarten. Gedacht ist der Betrieb im eigenen
[Tailscale](https://tailscale.com)-Netz:

- Ohne weitere Einrichtung lauscht er auf der Tailscale-Adresse des Rechners, Port 8000.
- Für die installierbare App braucht der Browser HTTPS. Dazu in der Tailscale-Konsole
  HTTPS-Zertifikate aktivieren und einmalig weiterleiten:

  ```bash
  tailscale serve --bg --https=443 http://127.0.0.1:8000
  ```

  Die App ist dann unter `https://<gerät>.<tailnet>.ts.net` erreichbar, nur für Geräte im
  eigenen Netz. `web_app.py` erkennt die Weiterleitung und bindet an `127.0.0.1`.
- `--offen` verzichtet auf ein Zugangswort (Tailscale allein sichert den Zugriff). Ohne
  `--offen` erzeugt der Server ein Zugangswort in `.webtoken`.

## Wie die Antworten abgesichert sind

Kleine Modelle erfinden gern Details. Deshalb entscheidet der Code, wo immer es geht, selbst:

- **Regelwissen per Stichwort.** Fragen mit Wörtern wie „Bild“, „Kranz“ oder „Abräumen“ bekommen
  den passenden Abschnitt aus `KEGEL_REGELN.md` und `verein.md` direkt mitgeliefert.
- **Datum und Termine.** Heutiges Datum, letzter Abend und die nächsten Termine (vierter Freitag
  im Monat) rechnet das Programm aus und stellt sie in den Prompt.
- **Sperren im SQL-Werkzeug.** Abgewiesen werden unbekannte Spielernamen, Filter auf unsichere
  Zeilen, wiederholte identische Abfragen und Fehlwurf-Zählungen außerhalb der Vollen.
- **Zahlen nur mit Beleg.** Nennt eine Antwort Zahlen ohne Abfrage oder Daten und Werte, die in
  keinem Abfrageergebnis vorkommen, muss das Modell einmal nachbessern.
- **Beispielabfragen im Prompt** für typische Fallen wie „pro Abend“ oder „alle Spieler“.

`test_llm.py` stellt die Fragen aus `testfragen.json` und prüft, ob die erwarteten Stichworte
in der Antwort stehen:

```bash
.venv\Scripts\python test_llm.py --backend mistral --kurz
```

## Dateien

| Datei | Zweck |
|---|---|
| `kegel_gpt.py` | Chat: Prompt, Werkzeuge, Sperren, Backends |
| `web_app.py` | Web-App (FastAPI) |
| `import_zettel.py` | prüft die Zettel-Dateien und baut `kegel.db` |
| `schema.sql` | Tabellen und Views |
| `pfade.py` | Datenordner und Vereinseinstellungen |
| `KEGEL_REGELN.md` | Spielregeln und Lesehilfe für die Zettel |
| `test_llm.py` | Testlauf mit erwarteten Antworten |
| `fehlende_abende.py` | listet Termine ohne Zettel |
| `chat_abgleich.py` | durchsucht einen WhatsApp-Export nach Kegelabenden |
| `log_auswertung.py` | wertet `fragen.log` pro Nutzer aus |
| `icons_erzeugen.py` | rendert die App-Icons aus `static/logo.svg` (braucht Microsoft Edge) |
| `beispiel/data/` | erfundene Beispieldaten |

## Lizenz

Der Code steht unter der MIT-Lizenz, siehe [LICENSE](LICENSE). Das Logo in `static/` wurde mit
einem Bildgenerator erstellt und ist von der Lizenz ausgenommen; ersetze es für eigene Zwecke
durch ein eigenes.
