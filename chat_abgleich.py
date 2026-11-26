"""Hilfsskript: WhatsApp-Export nach Kegelabenden durchsuchen."""
import re, sys, json
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
F = next(Path(".").glob("WhatsApp-Chat*.txt"))
ZEILE = re.compile(r"^(\d\d)\.(\d\d)\.(\d\d), (\d\d):(\d\d) - (.*)$")
KEY = re.compile(r"kegel|bahn|absag|verschieb|ausfall|fällt aus|faellt aus|corona|lockdown|termin|nächste|naechste|heute abend|dabei|wer kommt|reserv|zettel|ergebnis|punkte|gewonnen|kackstuhl", re.I)

msgs = []  # (datetime, sender, text)
for raw in F.read_text(encoding="utf-8").splitlines():
    m = ZEILE.match(raw)
    if m:
        d, mo, y, h, mi, rest = m.groups()
        dt = datetime(2000 + int(y), int(mo), int(d), int(h), int(mi))
        if ": " in rest:
            sender, text = rest.split(": ", 1)
        else:
            sender, text = "", rest
        msgs.append([dt, sender, text])
    elif msgs:
        msgs[-1][2] += " / " + raw.strip()

bekannt = {json.loads(p.read_text(encoding="utf-8"))["datum"] for p in Path("data/zettel").glob("*.json")}

def abend_tag(dt):
    """Nachrichten bis 4 Uhr morgens zählen zum Vorabend."""
    return (dt - timedelta(hours=4)).date()

tage = defaultdict(lambda: {"n": 0, "medien": 0, "abend_medien": 0, "keys": []})
for dt, s, t in msgs:
    tag = abend_tag(dt)
    e = tage[tag]; e["n"] += 1
    if "<Medien ausgeschlossen>" in t:
        e["medien"] += 1
        if dt.hour >= 19 or dt.hour < 4:
            e["abend_medien"] += 1
    if KEY.search(t) and "<Medien" not in t:
        e["keys"].append(f"{dt:%d.%m. %H:%M} {s}: {t[:140]}")

modus = sys.argv[1] if len(sys.argv) > 1 else "monat"
if modus == "monat":
    # pro Monat: Tage mit Aktivität (>=4 Nachrichten oder Abend-Medien oder Keywords)
    jahr, monat = int(sys.argv[2]), int(sys.argv[3])
    for tag in sorted(t for t in tage if t.year == jahr and t.month == monat):
        e = tage[tag]
        if e["n"] >= 4 or e["abend_medien"] or e["keys"]:
            mark = " [ZETTEL]" if tag.isoformat() in bekannt else ""
            print(f"\n{tag:%a %d.%m.%Y}: {e['n']} Nachr., {e['medien']} Medien ({e['abend_medien']} abends){mark}")
            for k in e["keys"][:12]:
                print("   ", k)
elif modus == "kandidaten":
    # Tage, die wie Kegelabende aussehen: Freitag/Samstag mit Abend-Medien
    for tag in sorted(tage):
        e = tage[tag]
        if e["abend_medien"] >= 1 and tag.weekday() in (4, 5):
            mark = "ZETTEL" if tag.isoformat() in bekannt else "------"
            print(f"{mark} {tag:%a %d.%m.%Y}: {e['n']} Nachr., {e['abend_medien']} Abend-Medien")
if modus == "tage":
    for arg in sys.argv[2:]:
        t = date.fromisoformat(arg)
        print(f"\n######## {t:%a %d.%m.%Y}")
        for dt, s, txt in msgs:
            if abend_tag(dt) == t:
                print(f"  {dt:%H:%M} {s}: {txt[:170]}")
