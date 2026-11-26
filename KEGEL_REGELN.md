# Kegelregeln unserer Runde

Dieses Dokument beschreibt, wie bei uns gekegelt und gezählt wird. Es dient als
Wissensbasis für Kai und als Referenz beim Auslesen der Zettel. Vereinsspezifisches
(Name, Bahn, Geschichte, Namensliste, Besonderheiten einzelner Abende) steht nicht hier,
sondern in `verein.md` im Datenordner und wird beim Nachschlagen angehängt.

## Ablauf eines Spielabends

- Gekegelt wird am **vierten Freitag im Monat**. `fehlende_abende.py` listet Termine,
  zu denen kein Zettel vorliegt.
- In der Regel ein Spiel pro Abend, alle Spieler spielen dieselben drei Disziplinen.
- Ein Spiel kann abgebrochen werden. Die geworfenen Würfe stehen trotzdem in der
  Datenbank, `platz` ist NULL. Ein Zettel kann an einem späteren Abend weiterverwendet
  werden.
- Jeder Spieler hat auf dem Zettel eine Zeile. Die Zahlen links vom Namen
  haben keine Bedeutung für die Auswertung und werden nicht erfasst.
- Ergebnis eines Spielers = **Volle + Abräumen + Dortmunder Bild** (Punkte).
- **Platz 1** hat immer die höchste Gesamtpunktzahl. „Gewonnen“ heißt Platz 1.

## Die Kegel und ihre Namen

Die 9 Kegel stehen in einer Raute. Vom Spieler aus gesehen:

- **Vorderholz**: der vorderste Kegel (unten im Schaubild)
- **Hinterholz**: der hinterste Kegel (oben)
- **Bauern**: die beiden äußeren Kegel links und rechts
- **König**: der Kegel genau in der Mitte
- **Damen**: die vier Kegel direkt um den König (zwei **Vorderdamen**, zwei
  **Hinterdamen**)

## Kegelwerte eines Wurfs

- Vor jedem Wurf auf das volle Bild stehen 9 Kegel in der Raute.
- Normal zählen die gefallenen Kegel: 0 bis 9. Alle Neune = 9.
- Ein Fehlwurf in die Gosse (Gutter Ball) zählt 0.
- **Kranz**: Fallen nur die 8 äußeren Kegel und der mittlere („König“) bleibt
  stehen, gibt das **10 Punkte**. Gelingt der Kranz mit einem einzigen Wurf,
  gibt es **12 Punkte**. Im Dortmunder Bild gibt es immer zwei Würfe pro
  Durchgang, deshalb zählt ein Kranz dort 10.

## Disziplin 1: In die Vollen (12 Würfe, die besten 10 zählen)

- 12 Würfe, vor jedem Wurf stehen alle 9 Kegel.
- Nur die **besten 10 Würfe zählen**, die 2 schlechtesten werden gestrichen.
  (Sollen bei einem Zettel alle 12 Würfe zählen, wird er in der JSON-Datei mit
  `volle_alle_zaehlen` markiert.)
  Auf dem Zettel sind die gestrichenen Würfe durchgestrichen (ein X über der
  Zahl) oder es steht nur ein X bzw. „/“ für einen Fehlwurf.
- Die Summe der 10 zählenden Würfe steht in der Spalte „Holz“ (obere Zahl).
- In der Datenbank steht für jeden der 12 Würfe die tatsächliche Kegelzahl
  (`kegel`) und ob er zählt (`zaehlt`); `punkte` ist bei gestrichenen Würfen 0.

- Nur in den Vollen ist jeder einzelne Wurf erfasst. Fragen nach Gossen oder
  Fehlwürfen beziehen sich deshalb auf die Vollen; beim Abräumen und im
  Dortmunder Bild lässt sich die Zahl der Gossen aus den Zetteln nicht ablesen.

## Disziplin 2: Abräumen (10 Würfe)

- Insgesamt 10 Würfe. Zu Beginn stehen alle 9 Kegel in der Raute.
- Man wirft auf dieselben Kegel, bis alle 9 gefallen sind oder bis man
  **4 Mal hintereinander** auf dieses Bild geworfen hat. Danach werden alle
  9 Kegel neu aufgestellt (neuer „Slot“).
- Beispiel: Wurf 1 trifft 3 Kegel, die übrigen 6 bleiben stehen; Wurf 2 trifft
  weitere 4, es bleiben 2; Wurf 3 trifft die letzten 2 → Slot abgeschlossen mit
  9 Kegeln in 3 Würfen, alle 9 werden neu aufgestellt.
- Wer in einem Slot nach weniger als 4 Würfen alles abgeräumt hat, hat die
  gesparten Würfe am Ende zusätzlich (insgesamt sind es immer 10 Würfe).
- Gezählt wird pro Slot nur, **wie viele Kegel am Ende des Slots gefallen** sind.
  Ein Kranz im Slot zählt 10, ein Kranz mit einem Wurf 12.
  Auf dem Zettel steht für jeden Wurf ohne Abschluss nur eine Markierung
  („/“ oder „X“ = „der Spieler hat geworfen“), im letzten Wurf des Slots steht
  die Kegelzahl des Slots. Die Spalten 11 und 12 sind beim Abräumen grau
  (nicht nutzbar).
- Die Summe aller Slots steht in „Holz“ (untere Zahl). Volle + Abräumen ergibt
  die erste Spalte „Gesamt“ („Holz gesamt“).

## Disziplin 3: Dortmunder Bild (10 Durchgänge à 2 Würfe)

- 10 Durchgänge („Bilder“), jedes mit einer eigenen Aufstellung (siehe Tabelle).
  In jedem Durchgang hat man **zwei Würfe**; die obere Zahl auf dem Zettel sind
  die insgesamt gefallenen Kegel beider Würfe. Fallen im ersten Wurf alle Kegel
  des Bilds, werden sie für den zweiten Wurf neu aufgestellt. Deshalb sind bis
  zu **doppelt so viele Kegel wie aufgestellt** möglich (Bild 3: 3 Kegel, bis zu
  6; Bild 4: 5 Kegel, bis zu 10). Alle Durchgänge zählen.
- Jedes Bild hat eine **eigene Aufstellung**, es stehen also nicht immer alle
  9 Kegel:

  | Bild | Aufstellung | Kegel | Max. in 2 Würfen |
  |---|---|---|---|
  | 1 | alle 9 | 9 | 18 (Kranz 10/12) |
  | 2 | alle außer Vorderholz | 8 | 16 |
  | 3 | Hinterholz, König, Vorderholz | 3 | 6 |
  | 4 | Bauern, Vorderdamen, Vorderholz | 5 | 10 |
  | 5 | Hinterholz, Hinterdamen, Bauern; Vorderholz steht, darf nicht fallen | 5 | 10 |
  | 6 | Hinterholz, rechte Hinterdame, Bauern, linke Vorderdame, Vorderholz | 6 | 12 |
  | 7 | Hinterholz, linke Hinterdame, Bauern, rechte Vorderdame, Vorderholz | 6 | 12 |
  | 8 | Damen und Bauern | 6 | 12 |
  | 9 | Damen und König | 5 | 10 |
  | 10 | nur die Bauern | 2 | 4 |

- **Bild 5 ist besonders:** Das Vorderholz darf nicht getroffen werden. Trifft
  man es, zählt der Durchgang 0 Punkte, egal wie viele Kegel im ersten Wurf
  gefallen sind. Deshalb steht bei Bild 5 besonders oft eine 0.

- Jeder Durchgang wird mit einem **fortlaufenden Multiplikator** gewertet:
  Durchgang 1 × 1, Durchgang 2 × 2, … Durchgang 10 × 10.
- Auf dem Zettel stehen zwei Zeilen: oben die getroffenen Kegel, unten die
  daraus berechneten Punkte (Kegel × Wurfnummer). Rechts steht die Summe der
  Punkte („Gesamt“ im Dortmunder-Bild-Block) sowie das Endergebnis
  (Holz gesamt + Dortmunder Bild) und der Platz.
- Rechenbeispiel: Kegel 7 6 1 2 3 4 5 5 3 1 → Punkte
  7 12 3 8 15 24 35 40 27 10 = 181. Holz 80 + 181 = 261 Gesamt.

## Wurfzählung

- Ein kompletter Abend hat pro Spieler **42 Würfe**: 12 Volle + 10 Abräumen +
  20 im Dortmunder Bild (10 Durchgänge à 2 Würfe).
- In der Datenbank steht die Zahl der tatsächlichen Würfe in `wurf.wuerfe`;
  die Views `v_wurfanzahl` (Summe pro Spieler) und `v_wuerfe_kumuliert`
  (laufende Summe pro Abend) dienen für Fragen wie „wann fiel der 1000. Wurf
  eines Spielers?“.

## Rechenfehler auf dem Zettel

- Rechenfehler kommen vor (z. B. ein Durchgang im Dortmunder Bild mit dem
  falschen Multiplikator gerechnet oder eine falsch addierte Endsumme).
- Es gilt der **richtige, aus den Einzelwürfen berechnete Wert**. Der auf dem
  Zettel notierte Wert wird zusätzlich gespeichert (`gesamt_zettel`), die Zeile
  bekommt `rechenfehler = 1`, und bei Antworten wird auf die Abweichung
  hingewiesen. Der notierte Platz bleibt.
- Zeilen, bei denen einzelne Würfe nicht sicher lesbar waren, haben
  `unsicher = 1` und eine Erklärung in `bemerkung`.

## Lesehilfe für die Zettel

- Die meisten Schreiber streichen in den Vollen die beiden Würfe, die nicht zählen
  (die niedrigsten). Eine gestrichene 3 sieht wie eine 8 aus, eine gestrichene 2 wie eine 7.
  Gestrichene Ziffern sind also fast immer niedrig; ein „gestrichener Achter“ ist ein Lesefehler.
- „X“ ist je nach Schreiber ein Fehlwurf (0) oder die Markierung eines gestrichenen Wurfs,
  „/“ meist ein Fehlwurf. Fett nachgezogene Ziffern sind Korrekturen, nicht Streichungen.
- Schreiber verrechnen sich regelmäßig: falsche Multiplikation im Dortmunder Bild (z. B. 4 Kegel
  × 8 = 28), drei statt zwei gestrichene Würfe, Additionsfehler. Dann gilt der nachgerechnete
  Wert, `platz` bleibt wie auf dem Zettel.
- Ein schwungvoll geschriebenes X sieht aus wie eine 8. Die Summenprüfung (Holz, Gesamt)
  entscheidet. Je nach Schreiber bedeutet „/“ Fehlwurf (Volle, Dortmunder Bild) oder nur
  „hat geworfen“ (Abräumen); manche Schreiber streichen mit einem senkrechten Strich
  (gestrichene 3 sieht aus wie „B“) oder notieren beim Abräumen Zwischenstände
  (z. B. „4'“ vor der 8).

## Zettel-Layout

- Vordruck mit Spalten: Name | Volle & Abräumen 1–12 | Holz | Gesamt |
  Dortmunder Bild 1–10 | Gesamt | Platz.
- Zeile 1 eines Spielers: Volle (12 Zahlen), Zeile 2: Abräumen (10 Würfe).
- Fotos liegen in `fotos/`, Dateiname = Datum des Kegelabends im Format TTMMJJ
  (z. B. `250425.jpeg` = 25.04.2025).
- Wer das Dortmunder Bild abbricht, bekommt keinen Platz; in der Datenbank steht
  `ergebnis.bemerkung` dazu und `platz` ist NULL.
- Punktgleichheit kommt vor; beide Spieler bekommen denselben Platz.

## Spieler, Spitznamen und Gäste

Namen werden in `spieler.json` im Datenordner gepflegt (kanonischer Name, Spitznamen,
Gast-Flag) und landen in den Tabellen `spieler` und `spieler_alias`.
`gast = 1` kennzeichnet Gastkegler, die keine ständigen Mitglieder der Runde
sind; sie können bei Auswertungen getrennt betrachtet werden.

- „Ich“ auf einem Zettel ist der jeweilige Schreiber und kein fester Spitzname.
  Die Zuordnung steht pro Zettel in der JSON-Datei (Feld `spieler`).
- Zettelzeilen, die sich keinem Spieler zuordnen lassen, werden als
  „Unbekannt <Datum>“ gespeichert und zählen nicht als Mitglieder.
