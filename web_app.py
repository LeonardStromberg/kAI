"""Kai (Kegel-AI) als kleine Weboberfläche fürs Handy.

- Eine Chatseite (HTML, ohne externe Abhängigkeiten) + JSON-Endpunkt /frage.
- Nutzername: wird beim ersten Besuch abgefragt und im Browser gespeichert; jede Frage
  landet mit Nutzername in fragen.log (Auswertung: python log_auswertung.py).
- Installierbare Web-App (Manifest + Service Worker): die Seite bleibt auf dem Handy
  gespeichert und zeigt "Kai hat heut' frei", wenn der Server nicht erreichbar ist.
  Das geht nur über HTTPS, z. B. mit `tailscale serve` (siehe README).
- Zugangswort optional (--offen = keins; Tailscale sichert den Zugriff).
- Warteschlange: es läuft immer nur eine Frage gleichzeitig ans Modell.
- Bindet standardmäßig nur an die Tailscale-Adresse (100.x.y.z) bzw. localhost,
  nie an alle Netzwerkkarten. Ollama bleibt unberührt auf localhost.

Aufruf:
    python web_app.py --offen         # Host automatisch: 127.0.0.1 hinter `tailscale serve` (HTTPS),
                                      # sonst Tailscale-IP, sonst 127.0.0.1; Port 8000
    python web_app.py --host 127.0.0.1 --port 8000
    python web_app.py --model qwen3:8b
"""
from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import os
import re
import secrets
import socket
import sys
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
import uvicorn

import kegel_gpt

ROOT = Path(__file__).parent
TOKEN_DATEI = ROOT / ".webtoken"
FRAGEN_LOG = ROOT / "fragen.log"      # jede Frage mit Nutzer, SQL und Antwort, eine Zeile JSON
MAX_VERLAUF = 12          # Nachrichten pro Nutzer-Sitzung, die als Kontext mitgehen
MAX_KONTEXT_PAARE = 4      # Frage/Antwort-Paare, die das Gerät bei neuer Sitzung mitliefert
MAX_SITZUNGEN = 30
MAX_FRAGE_ZEICHEN = 500
NAME = "Kai"
OFFLINE_TEXT = "Kai hat heut' frei."
# Beispielfragen im Eingabefeld: aus verein.json, sonst diese neutralen
VORSCHLAEGE = kegel_gpt.VEREIN["vorschlaege"] or [
    "Wer hat die meisten Siege?", "Was war der Punkterekord an einem Abend?", "Wer hat den letzten Abend gewonnen?",
    "Wer hat die meisten Kränze geworfen?", "Gab es schon mal 4-5-7-3-1?", "Wie sieht das dritte Bild aus?",
    "Für welche Abende fehlt der Zettel?", "Wer hat den besten Schnitt im Dortmunder Bild?",
    "Wer war am seltensten da?", "Was ist ein Kranz?", "Wie oft habe ich gewonnen?"]

app = FastAPI(title=NAME)
sperre = asyncio.Lock()          # nur eine Modellanfrage gleichzeitig
sitzungen: dict[str, kegel_gpt.KegelGPTOllama] = {}
sitzung_zuletzt: dict[str, float] = {}
KONFIG = {"model": None, "token": "", "backend": "ollama"}


def lade_token() -> str:
    token = os.environ.get("KEGEL_GPT_TOKEN")
    if token:
        return token
    if TOKEN_DATEI.exists():
        return TOKEN_DATEI.read_text(encoding="utf-8").strip()
    token = secrets.token_urlsafe(9)
    TOKEN_DATEI.write_text(token, encoding="utf-8")
    return token


def tailscale_ip() -> str | None:
    """Erste eigene Adresse im Tailscale-Bereich 100.64.0.0/10."""
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except socket.gaierror:
        return None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip in ipaddress.ip_network("100.64.0.0/10"):
            return str(ip)
    return None


def saubere_nutzer(name: str) -> str:
    """Nutzername auf Buchstaben, Ziffern, Leerzeichen und Bindestrich begrenzen."""
    name = re.sub(r"[^\w \-]", "", name.strip(), flags=re.UNICODE)[:30].strip()
    return name or "anonym"


FOTOS = ROOT / "fotos"
MAX_FOTOS = 3
MONATE = {m: i + 1 for i, m in enumerate(
    ["januar", "februar", "märz", "april", "mai", "juni", "juli", "august",
     "september", "oktober", "november", "dezember"])}
RE_DATUM_ISO = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
RE_DATUM_NUM = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(20\d{2})\b")
RE_DATUM_TEXT = re.compile(r"\b(\d{1,2})\.\s*(" + "|".join(MONATE) + r")\s+(20\d{2})\b", re.I)


def daten_im_text(text: str) -> list[str]:
    """Alle Datumsangaben (ISO, 25.09.2026, 25. September 2026) als ISO-Strings, in Reihenfolge
    des Auftretens, ohne Doppelte."""
    funde: list[tuple[int, str]] = []
    for m in RE_DATUM_ISO.finditer(text):
        funde.append((m.start(), f"{m[1]}-{m[2]}-{m[3]}"))
    for m in RE_DATUM_NUM.finditer(text):
        funde.append((m.start(), f"{m[3]}-{int(m[2]):02d}-{int(m[1]):02d}"))
    for m in RE_DATUM_TEXT.finditer(text):
        funde.append((m.start(), f"{m[3]}-{MONATE[m[2].lower()]:02d}-{int(m[1]):02d}"))
    gesehen: set[str] = set()
    return [d for _, d in sorted(funde) if not (d in gesehen or gesehen.add(d))]


def foto_pfad(datum: str) -> Path | None:
    """Fotodatei zum Spielabend, nur wenn sie im Fotoordner liegt und existiert."""
    if not re.fullmatch(r"20\d{2}-\d{2}-\d{2}", datum):
        return None
    con = kegel_gpt.oeffne_db()
    try:
        zeile = con.execute("SELECT quelle FROM spielabend WHERE datum = ?", (datum,)).fetchone()
    finally:
        con.close()
    if not zeile or not zeile[0]:
        return None
    pfad = (ROOT / zeile[0]).resolve()
    if FOTOS.resolve() not in pfad.parents or not pfad.is_file():
        return None
    return pfad


def zettel_hinweise(fotos: list[dict]) -> str:
    """Für jeden angehängten Zettel: Zeilen, bei denen der Zettel etwas anderes sagt als die
    nachgerechnete Datenbank (Rechenfehler des Schreibers, unsichere Lesung). Wird deterministisch
    an die Antwort gehängt, damit Bild und genannte Zahl nicht unerklärt auseinanderlaufen."""
    if not fotos:
        return ""
    con = kegel_gpt.oeffne_db()
    try:
        teile = []
        for f in fotos:
            zeilen = con.execute(
                "SELECT spieler, gesamt, gesamt_zettel, unsicher FROM v_ergebnis "
                "WHERE datum = ? AND gesamt_zettel IS NOT NULL AND gesamt != gesamt_zettel ORDER BY platz",
                (f["datum"],)).fetchall()
            if not zeilen:
                continue
            saetze = []
            for spieler, gesamt, zettel, unsicher in zeilen[:4]:
                grund = "unsichere Lesung" if unsicher else "Rechenfehler des Schreibers"
                saetze.append(f"{spieler} steht dort mit {zettel}, nachgerechnet sind es {gesamt} ({grund})")
            rest = f" und {len(zeilen) - 4} weitere Zeilen" if len(zeilen) > 4 else ""
            teile.append(f"Zum Zettel vom {f['anzeige']}: " + "; ".join(saetze) + rest + ".")
        return "\n\n".join(teile)
    finally:
        con.close()


def fotos_zur_antwort(antwort: str, sql_protokoll: list[tuple[str, str]]) -> list[dict]:
    """Zettel-Fotos zu den Abenden, die in Kais Antwort vorkommen. Steht in der Antwort kein
    Datum, zählt ein eindeutiges Datum aus den SQL-Ergebnissen. Kein Modell beteiligt."""
    daten = daten_im_text(antwort)
    if not daten:
        aus_sql = {d for _, ergebnis in sql_protokoll for d in daten_im_text(ergebnis or "")}
        if len(aus_sql) == 1:
            daten = list(aus_sql)
    fotos = []
    for d in daten:
        pfad = foto_pfad(d)
        if pfad:
            j, m, t = d.split("-")
            # ?v=<Änderungszeit>: neue Dateiversion (z. B. nach Drehen) umgeht den Browser-Cache
            fotos.append({"datum": d, "anzeige": f"{t}.{m}.{j}",
                          "url": f"/foto/{d}?v={int(pfad.stat().st_mtime)}"})
        if len(fotos) >= MAX_FOTOS:
            break
    return fotos


def tailscale_serve_aktiv(port: int) -> str | None:
    """HTTPS-Adresse, wenn `tailscale serve` auf 127.0.0.1:<port> zeigt, sonst None."""
    import subprocess
    for exe in (r"C:\Program Files\Tailscale	ailscale.exe", "tailscale"):
        try:
            out = subprocess.run([exe, "serve", "status"], capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.TimeoutExpired):
            continue
        if f"127.0.0.1:{port}" in out or f"localhost:{port}" in out:
            for zeile in out.splitlines():
                if zeile.startswith("https://"):
                    return zeile.split()[0]
            return "https://<tailscale-name>"
        return None
    return None


def hole_bot(sitzung: str) -> kegel_gpt.KegelGPTOllama:
    bot = sitzungen.get(sitzung)
    if bot is None:
        if len(sitzungen) >= MAX_SITZUNGEN:
            aelteste = min(sitzung_zuletzt, key=sitzung_zuletzt.get)
            sitzungen.pop(aelteste, None)
            sitzung_zuletzt.pop(aelteste, None)
        bot = kegel_gpt.erzeuge_bot(KONFIG["backend"], KONFIG["model"], zeige_sql=False, kurz=True)
        sitzungen[sitzung] = bot
    sitzung_zuletzt[sitzung] = time.time()
    # Verlauf kappen: System-Prompt behalten, nur die letzten Nachrichten mitschicken
    if len(bot.messages) > MAX_VERLAUF + 1:
        bot.messages = bot.messages[:1] + bot.messages[-MAX_VERLAUF:]
    return bot


@app.get("/", response_class=HTMLResponse)
async def seite() -> str:
    return SEITE


@app.get("/manifest.json")
async def manifest():
    return JSONResponse({
        "name": NAME, "short_name": NAME, "start_url": "/", "display": "standalone",
        "background_color": "#111111", "theme_color": "#111111", "lang": "de",
        "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"},
                  {"src": "/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
                  {"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"}],
    })


STATIC = ROOT / "static"
# Logo: static/logo.svg (Vereins-/Kai-Logo), PNG-Icons daraus mit icons_erzeugen.py
ICONS = {"icon.svg": ("logo.svg", "image/svg+xml"), "icon-192.png": ("kai-192.png", "image/png"),
         "icon-512.png": ("kai-512.png", "image/png"), "icon-maskable-512.png": ("kai-maskable-512.png", "image/png")}


def icon_antwort(name: str) -> FileResponse:
    datei, typ = ICONS[name]
    return FileResponse(STATIC / datei, media_type=typ, headers={"Cache-Control": "public, max-age=3600"})


@app.get("/icon.svg")
async def icon_svg():
    return icon_antwort("icon.svg")


@app.get("/icon-192.png")
async def icon_192():
    return icon_antwort("icon-192.png")


@app.get("/icon-512.png")
async def icon_512():
    return icon_antwort("icon-512.png")


@app.get("/icon-maskable-512.png")
async def icon_maskable():
    return icon_antwort("icon-maskable-512.png")


@app.get("/sw.js")
async def service_worker():
    # Service Worker: Seite und Icon zwischenspeichern, bei Netzproblemen aus dem Cache liefern.
    return Response(SERVICE_WORKER, media_type="application/javascript",
                    headers={"Cache-Control": "no-cache"})


@app.get("/foto/{datum}")
async def foto(datum: str):
    pfad = foto_pfad(datum)
    if not pfad:
        raise HTTPException(status_code=404, detail="Kein Zettel-Foto für diesen Abend.")
    return FileResponse(pfad, media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"})


@app.post("/frage")
async def frage(request: Request):
    try:
        daten = await request.json()
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Ungültige Anfrage (kein UTF-8-JSON).")
    eingabe = str(daten.get("token", "")).strip().lower()
    if KONFIG["token"] and not secrets.compare_digest(eingabe, KONFIG["token"].strip().lower()):
        print(f"Zugangswort falsch ({len(eingabe)} Zeichen) von {request.client.host}")
        raise HTTPException(status_code=401, detail="Zugangswort falsch.")
    text = str(daten.get("frage", "")).strip()
    if not text:
        raise HTTPException(status_code=400, detail="Leere Frage.")
    if len(text) > MAX_FRAGE_ZEICHEN:
        raise HTTPException(status_code=400, detail=f"Frage länger als {MAX_FRAGE_ZEICHEN} Zeichen.")
    nutzer = saubere_nutzer(str(daten.get("nutzer", "")))
    sitzung = nutzer.lower()          # ein Gesprächsverlauf pro Nutzer
    wartend = sperre.locked()
    async with sperre:
        bot = hole_bot(sitzung)
        bot.nutzer = nutzer
        # Neue Sitzung (z. B. nach Server-Neustart): die letzten Frage/Antwort-Paare vom Gerät als Kontext übernehmen
        if len(bot.messages) <= 1 and isinstance(daten.get("verlauf"), list):
            for paar in daten["verlauf"][-MAX_KONTEXT_PAARE:]:
                f, a = str(paar.get("frage", "")).strip(), str(paar.get("antwort", "")).strip()
                if f and a:
                    bot.messages.append({"role": "user", "content": f[:MAX_FRAGE_ZEICHEN]})
                    bot.messages.append({"role": "assistant", "content": a[:2000]})
        start = time.time()
        try:
            antwort = await asyncio.to_thread(bot.frage, text)
        except Exception as e:  # Ollama nicht erreichbar o. ä.
            protokolliere(request, nutzer, text, None, [], time.time() - start, str(e))
            return JSONResponse(status_code=503, content={"detail": f"Modell nicht erreichbar: {e}"})
        sqls = [s for s, _ in bot.sql_protokoll]
        protokolliere(request, nutzer, text, antwort, sqls, time.time() - start)
        bot.setze_phase("suche Bilder…")
        fotos = fotos_zur_antwort(antwort, bot.sql_protokoll)
        hinweis = zettel_hinweise(fotos)
        bot.setze_phase("")
        return {"antwort": antwort + ("\n\n" + hinweis if hinweis else ""), "sql": sqls,
                "dauer": round(time.time() - start, 1), "wartete": wartend, "nutzer": nutzer, "fotos": fotos}


@app.get("/aktivitaet")
async def aktivitaet(nutzer: str = ""):
    """Was Kai für diesen Nutzer gerade tut (wird während des Wartens abgefragt)."""
    bot = sitzungen.get(saubere_nutzer(nutzer).lower())
    return {"phase": bot.phase if bot else "", "beschaeftigt": sperre.locked()}


def protokolliere(request: Request, nutzer: str, frage: str, antwort: str | None,
                  sqls: list[str], dauer: float, fehler: str | None = None) -> None:
    """Konsole (kurz) + fragen.log (vollständig, JSON pro Zeile, mit Nutzername)."""
    zeit = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"\n[{zeit}] {nutzer} ({request.client.host}, {dauer:.0f}s)")
    print(f"  FRAGE:   {frage}")
    for sq in sqls:
        print(f"  SQL:     {' '.join(sq.split())}")
    if fehler:
        print(f"  FEHLER:  {fehler}")
    else:
        print(f"  ANTWORT: {(antwort or '').strip()}")
    eintrag = {"zeit": zeit, "nutzer": nutzer, "client": request.client.host, "frage": frage,
               "sql": sqls, "antwort": antwort, "dauer": round(dauer, 1), "fehler": fehler}
    with FRAGEN_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(eintrag, ensure_ascii=False) + "\n")


@app.get("/status")
async def status():
    return {"name": NAME, "model": KONFIG["model"], "backend": KONFIG["backend"], "beschaeftigt": sperre.locked(),
            "sitzungen": len(sitzungen), "zugangswort": bool(KONFIG["token"])}


SERVICE_WORKER = r"""
const CACHE = 'kai-v11';
const DATEIEN = ['/', '/manifest.json', '/icon.svg', '/icon-192.png'];
self.addEventListener('install', e => { e.waitUntil(caches.open(CACHE).then(c => c.addAll(DATEIEN))); self.skipWaiting(); });
self.addEventListener('activate', e => { e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k))))); self.clients.claim(); });
self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || !DATEIEN.includes(url.pathname)) return;
  // Netz zuerst (frische Seite); bei Netzfehler ODER Fehlerstatus (z. B. 502 von Tailscale Serve,
  // wenn der Server aus ist) aus dem Cache liefern.
  e.respondWith((async () => {
    let r = null;
    try {
      r = await fetch(e.request);
      if (r.ok) { const c = await caches.open(CACHE); c.put(e.request, r.clone()); return r; }
    } catch (err) { /* offline */ }
    return (await caches.match(e.request)) || r || Response.error();
  })());
});
"""

SEITE = r"""<!doctype html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#111111">
<link rel="manifest" href="/manifest.json">
<link rel="icon" href="/icon.svg">
<link rel="apple-touch-icon" href="/icon-192.png">
<title>Kai</title>
<style>
  :root { color-scheme: dark; --gold: #f7ab2e; --schwarz: #111; --fläche: #1c1c1c; --rand: #2c2c2c; --text: #f2f2f2; --gedämpft: #a9a9a9; }
  body { font-family: system-ui, sans-serif; margin: 0; background: var(--schwarz); color: var(--text); }
  header { padding: 8px 14px; background: #000; color: var(--gold); display: flex; justify-content: space-between; align-items: center;
           border-bottom: 2px solid var(--gold); position: sticky; top: 0; z-index: 2; }
  header .marke { display: flex; align-items: center; gap: 10px; font-size: 19px; font-weight: 800; letter-spacing: .3px; }
  header img { width: 36px; height: 36px; }
  header small { font-weight: 400; font-size: 12px; color: var(--gedämpft); }
  #status { color: var(--gedämpft); }
  #chat { padding: 12px; display: flex; flex-direction: column; gap: 10px; padding-bottom: 90px; }
  .msg { max-width: 92%; padding: 10px 12px; border-radius: 14px; white-space: pre-wrap; line-height: 1.45; }
  .ich { align-self: flex-end; background: var(--gold); color: #111; border-bottom-right-radius: 4px; }
  .bot { align-self: flex-start; background: var(--fläche); border: 1px solid var(--rand); border-bottom-left-radius: 4px; }
  .bot b { color: var(--gold); }
  .msg.wartet { color: var(--gedämpft); font-style: italic; }
  .punkte i { display: inline-block; width: 5px; height: 5px; margin-left: 4px; border-radius: 50%; background: var(--gold);
              opacity: 0; animation: punkt 1.6s infinite; vertical-align: middle; }
  .punkte i:nth-child(1) { margin-left: 6px; } .punkte i:nth-child(2) { animation-delay: .25s; } .punkte i:nth-child(3) { animation-delay: .5s; }
  @keyframes punkt { 0% { opacity: 0; } 20%, 65% { opacity: 1; } 85%, 100% { opacity: 0; } }
  .frei { align-self: center; text-align: center; color: var(--gold); font-size: 18px; padding: 24px; }
  .sql { font-family: monospace; font-size: 11px; color: var(--gedämpft); margin-top: 8px; white-space: pre-wrap; }
  form { position: fixed; bottom: 0; left: 0; right: 0; display: flex; gap: 8px; padding: 10px; background: #000; border-top: 1px solid var(--rand); }
  input, button { font-size: 16px; padding: 10px; border-radius: 10px; border: 1px solid var(--rand); }
  input { flex: 1; background: var(--fläche); color: var(--text); }
  input:focus { outline: none; border-color: var(--gold); }
  button { background: var(--gold); color: #111; border: 0; width: 44px; height: 44px; padding: 0; border-radius: 50%;
           display: flex; align-items: center; justify-content: center; flex: none; cursor: pointer; }
  button:disabled { opacity: .5; }
  details summary { cursor: pointer; font-size: 11px; color: var(--gedämpft); margin-top: 6px; }
  .fotos { display: flex; gap: 10px; margin-top: 10px; flex-wrap: wrap; }
  .fotos a { display: flex; flex-direction: column; align-items: center; gap: 3px; font-size: 11px; color: var(--gedämpft); text-decoration: none; }
  .fotos img { height: 150px; width: auto; border-radius: 8px; border: 1px solid var(--rand); background: #000; }
  header .marke { cursor: pointer; }
  #einst { position: fixed; inset: 0; background: #000b; display: none; align-items: flex-start; justify-content: center; z-index: 9; padding: 70px 16px; }
  #einst.offen { display: flex; }
  #einst .karte { background: var(--fläche); border: 1px solid var(--rand); border-radius: 14px; padding: 16px; width: 100%; max-width: 360px; display: flex; flex-direction: column; gap: 12px; }
  #einst h2 { margin: 0; font-size: 16px; color: var(--gold); }
  #einst label { font-size: 12px; color: var(--gedämpft); display: flex; flex-direction: column; gap: 4px; }
  #einst .knopf { width: auto; height: auto; border-radius: 10px; padding: 10px 14px; font-size: 14px; }
  #einst .knopf.leise { background: none; border: 1px solid var(--rand); color: var(--text); }
  #einst .knopf.rot { background: none; border: 1px solid #a33; color: #e66; }
  #einst .reihe { display: flex; gap: 8px; justify-content: flex-end; }
  #einst small { color: var(--gedämpft); font-size: 11px; }
  /* Foto-Ansicht: eigenes Zoomen/Verschieben, Seite bleibt unberührt */
  #lb { position: fixed; inset: 0; background: #000; display: none; z-index: 10; overflow: hidden; touch-action: none; user-select: none; }
  #lb.offen { display: block; }
  #lb img { position: absolute; left: 0; top: 0; max-width: 100vw; max-height: 100vh; transform-origin: 0 0; will-change: transform; -webkit-user-drag: none; }
  #lb .leiste { position: absolute; top: 0; left: 0; right: 0; display: flex; justify-content: space-between; align-items: center;
                padding: 8px 8px 8px 14px; background: #000c; color: var(--gold); font-size: 14px; z-index: 1; }
  #lb .leiste small { color: var(--gedämpft); margin-left: 8px; }
  #lbzu { width: 40px; height: 40px; font-size: 22px; line-height: 1; }
</style></head>
<body>
<header><span class="marke"><img src="/icon-192.png" alt="">Kai <small>Kegel-AI</small></span><small id="status"></small></header>
<div id="einst"><div class="karte"><h2>Einstellungen</h2><label>Dein Name (für die Statistik)<input id="einstName" autocomplete="off"></label><button id="einstLeeren" type="button" class="knopf rot">Verlauf auf diesem Gerät löschen</button><small id="einstInfo"></small><div class="reihe"><button id="einstZu" type="button" class="knopf leise">Schließen</button><button id="einstOk" type="button" class="knopf">Speichern</button></div></div></div>
<div id="chat"></div>
<div id="lb"><div class="leiste"><span class="titel"></span><button id="lbzu" type="button" aria-label="Schließen">×</button></div><img alt=""></div>
<form id="f"><input id="q" placeholder="Wer hat die meisten Siege?" autocomplete="off"><button id="b" aria-label="Senden" title="Senden"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 19V5"/><path d="M5 12l7-7 7 7"/></svg></button></form>
<script>
const OFFLINE = "__OFFLINE__";
const chat = document.getElementById('chat'), q = document.getElementById('q'), b = document.getElementById('b'), st = document.getElementById('status');
let token = localStorage.getItem('kegel_token') || '';
let nutzer = localStorage.getItem('kegel_nutzer') || '';
let brauchtToken = true;
// Gesprächsverlauf bleibt auf dem Gerät (localStorage), damit nach Schließen der App nichts weg ist
const VERLAUF_KEY = 'kegel_verlauf', MAX_VERLAUF = 60;
let verlauf = [];
try { verlauf = JSON.parse(localStorage.getItem(VERLAUF_KEY) || '[]'); if (!Array.isArray(verlauf)) verlauf = []; } catch (e) { verlauf = []; }
function speichere() { try { verlauf = verlauf.slice(-MAX_VERLAUF); localStorage.setItem(VERLAUF_KEY, JSON.stringify(verlauf)); } catch (e) {} }
const lb = document.getElementById('lb'), lbImg = lb.querySelector('img');
let z = { s: 1, x: 0, y: 0 };            // Zoomfaktor und Verschiebung des Bilds (Bildmitte relativ zur Bildschirmmitte)
function wende() {
  lbImg.style.transform = 'translate(' + (lb.clientWidth / 2 + z.x) + 'px,' + (lb.clientHeight / 2 + z.y) + 'px) scale(' + z.s + ') translate(-50%, -50%)';
}
function zeigeFoto(f) {
  lbImg.src = f.url; lb.querySelector('.titel').textContent = 'Zettel vom ' + f.anzeige;
  lb.classList.add('offen'); z = { s: 1, x: 0, y: 0 }; wende();   // erst sichtbar machen, sonst sind Breite/Höhe noch 0
  history.pushState({ foto: 1 }, '');    // Zurück-Taste schließt nur das Foto, nicht die App
}
function schliesseFoto(ausHistory) {
  if (!lb.classList.contains('offen')) return;
  lb.classList.remove('offen'); lbImg.src = '';
  if (!ausHistory && history.state && history.state.foto) history.back();
}
window.addEventListener('popstate', () => { schliesseFoto(true); schliesseEinst(true); });
document.getElementById('lbzu').addEventListener('click', () => schliesseFoto(false));
// Zoomen (zwei Finger) und Verschieben (ein Finger) nur im Overlay; die Seite selbst wird nicht gezoomt
const zeiger = new Map(); let start = null, letzterTipp = 0;
function schnapp() { start = { s: z.s, x: z.x, y: z.y, p: [...zeiger.values()] }; }
lb.addEventListener('pointerdown', e => {
  if (e.target.id === 'lbzu') return;
  zeiger.set(e.pointerId, { x: e.clientX, y: e.clientY }); lb.setPointerCapture(e.pointerId); schnapp();
});
lb.addEventListener('pointermove', e => {
  if (!zeiger.has(e.pointerId) || !start) return;
  zeiger.set(e.pointerId, { x: e.clientX, y: e.clientY });
  const p = [...zeiger.values()];
  if (p.length === 1 && start.p.length === 1) {
    z.x = start.x + p[0].x - start.p[0].x; z.y = start.y + p[0].y - start.p[0].y;
  } else if (p.length >= 2 && start.p.length >= 2) {
    const d0 = Math.hypot(start.p[0].x - start.p[1].x, start.p[0].y - start.p[1].y) || 1;
    const d1 = Math.hypot(p[0].x - p[1].x, p[0].y - p[1].y);
    const f = Math.min(8, Math.max(1, start.s * d1 / d0)) / start.s;
    const m0 = { x: (start.p[0].x + start.p[1].x) / 2, y: (start.p[0].y + start.p[1].y) / 2 };
    const m1 = { x: (p[0].x + p[1].x) / 2, y: (p[0].y + p[1].y) / 2 };
    const cx = lb.clientWidth / 2, cy = lb.clientHeight / 2;
    z.s = start.s * f;
    z.x = m1.x - cx - (m0.x - cx - start.x) * f; z.y = m1.y - cy - (m0.y - cy - start.y) * f;
  }
  wende();
});
function hoch(e) {
  if (!zeiger.has(e.pointerId)) return;
  const bewegt = start && start.p.length === 1 && Math.hypot(e.clientX - start.p[0].x, e.clientY - start.p[0].y) > 8;
  zeiger.delete(e.pointerId); schnapp();
  if (z.s < 1.02) { z = { s: 1, x: 0, y: 0 }; wende(); }
  if (e.type === 'pointerup' && !bewegt && zeiger.size === 0) {   // Doppeltipp: 2,5-fach an der Stelle / zurück
    const jetzt = Date.now();
    if (jetzt - letzterTipp < 300) {
      const cx = lb.clientWidth / 2, cy = lb.clientHeight / 2;
      z = z.s > 1 ? { s: 1, x: 0, y: 0 } : { s: 2.5, x: (cx - e.clientX) * 1.5, y: (cy - e.clientY) * 1.5 };
      wende(); letzterTipp = 0;
    } else letzterTipp = jetzt;
  }
}
lb.addEventListener('pointerup', hoch); lb.addEventListener('pointercancel', hoch);
window.addEventListener('resize', wende);
function zeigeAntwort(d, j) {
  d.innerHTML = formatiere(j.antwort);
  if (j.fotos && j.fotos.length) {
    const reihe = document.createElement('div'); reihe.className = 'fotos';
    for (const f of j.fotos) {
      const a = document.createElement('a'); a.href = f.url;
      a.addEventListener('click', ev => { ev.preventDefault(); zeigeFoto(f); });   // im Overlay statt neuem Tab (PWA!)
      const img = document.createElement('img'); img.src = f.url; img.alt = 'Zettel vom ' + f.anzeige; img.loading = 'lazy';
      const cap = document.createElement('span'); cap.textContent = 'Zettel ' + f.anzeige;
      a.append(img, cap); reihe.appendChild(a);
    }
    d.appendChild(reihe);
  }
  const det = document.createElement('details'); const s = document.createElement('summary');
  s.textContent = (j.sql.length) + ' SQL · ' + j.dauer + ' s' + (j.wartete ? ' (gewartet)' : ''); det.appendChild(s);
  const pre = document.createElement('div'); pre.className = 'sql'; pre.textContent = j.sql.join('\n\n'); det.appendChild(pre);
  d.appendChild(det);
}
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
function formatiere(t) {
  const esc = t.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  return esc.replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/(^|\n)[-•] /g, '$1• ');
}
function add(cls, text, extra) {
  const d = document.createElement('div'); d.className = 'msg ' + cls; d.textContent = text;
  if (extra) d.appendChild(extra); chat.appendChild(d); window.scrollTo(0, document.body.scrollHeight); return d;
}
function frageNutzer() {
  // Abbruch/leer -> 'Unbekannt' (keine Endlosschleife, falls die Abfrage weggeklickt wird)
  if (!nutzer) nutzer = (prompt('Wie heißt du? (für die Statistik)') || '').trim() || 'Unbekannt';
  localStorage.setItem('kegel_nutzer', nutzer); st.textContent = nutzer;
}
// Gespeicherten Verlauf wiederherstellen
verlauf.forEach((e, i) => {
  if (e.typ === 'ich') { add('ich', e.text); if (!(verlauf[i + 1] && verlauf[i + 1].typ === 'bot')) add('bot', 'keine Antwort erhalten (App wurde zwischendurch geschlossen)').classList.add('wartet'); }
  else zeigeAntwort(add('bot', ''), e);
});
// Einstellungen (Tipp aufs Logo): Name ändern, Verlauf löschen
const einst = document.getElementById('einst'), einstName = document.getElementById('einstName');
function zeigeEinst() {
  einstName.value = nutzer; document.getElementById('einstInfo').textContent = verlauf.length + ' Nachrichten auf diesem Gerät gespeichert';
  einst.classList.add('offen'); history.pushState({ einst: 1 }, '');
}
function schliesseEinst(ausHistory) {
  if (!einst.classList.contains('offen')) return;
  einst.classList.remove('offen');
  if (!ausHistory && history.state && history.state.einst) history.back();
}
document.querySelector('header .marke').addEventListener('click', zeigeEinst);
document.getElementById('einstZu').addEventListener('click', () => schliesseEinst(false));
document.getElementById('einstOk').addEventListener('click', () => {
  const n = einstName.value.trim(); if (n) { nutzer = n; localStorage.setItem('kegel_nutzer', nutzer); st.textContent = nutzer; }
  schliesseEinst(false);
});
document.getElementById('einstLeeren').addEventListener('click', () => {
  if (!verlauf.length || confirm('Verlauf auf diesem Gerät löschen?')) { verlauf = []; speichere(); chat.innerHTML = ''; schliesseEinst(false); }
});
// Wechselnde Beispielfragen im Eingabefeld
const VORSCHLAEGE = __VORSCHLAEGE__;
let vorschlag = Math.floor(Math.random() * VORSCHLAEGE.length);
q.placeholder = VORSCHLAEGE[vorschlag];
// Letzte Frage/Antwort-Paare fürs Mitschicken (Kontext nach Server-Neustart oder Gerätewechsel)
function letztePaare() {
  const paare = [];
  for (let i = 0; i < verlauf.length - 1; i++)
    if (verlauf[i].typ === 'ich' && verlauf[i + 1].typ === 'bot') paare.push({ frage: verlauf[i].text, antwort: verlauf[i + 1].antwort });
  return paare.slice(-4);
}
function naechsterVorschlag() { vorschlag = (vorschlag + 1) % VORSCHLAEGE.length; q.placeholder = VORSCHLAEGE[vorschlag]; }
// Beim Laden prüfen, ob der Server da ist (3 s Zeitlimit) – sonst Pause-Hinweis.
// Im Offline-Zustand wird alle 20 s und beim Zurückkehren in die App erneut geprüft,
// damit die Anzeige von selbst wieder verschwindet, sobald Server oder Tailscale da sind.
let freiHinweis = null, online = false;
async function pruefeServer() {
  try {
    const c = new AbortController(); setTimeout(() => c.abort(), 3000);
    const j = await (await fetch('/status', { signal: c.signal, cache: 'no-store' })).json();
    brauchtToken = j.zugangswort; online = true;
    if (freiHinweis) { freiHinweis.remove(); freiHinweis = null; }
    b.disabled = false; frageNutzer();
  } catch (e) {
    online = false;
    if (!freiHinweis) freiHinweis = add('frei', OFFLINE);
    b.disabled = true; st.textContent = 'offline';
    setTimeout(pruefeServer, 20000);
  }
}
pruefeServer();
document.addEventListener('visibilitychange', () => { if (!document.hidden && !online) pruefeServer(); });
async function frag(text) {
  if (!nutzer) frageNutzer();
  if (brauchtToken && !token) { token = prompt('Zugangswort:') || ''; localStorage.setItem('kegel_token', token); }
  add('ich', text); q.value = ''; b.disabled = true;
  verlauf.push({ typ: 'ich', text, zeit: Date.now() }); speichere();
  const warte = add('bot', ''); warte.classList.add('wartet');
  warte.innerHTML = '<span class="ph">denke nach</span><span class="punkte"><i></i><i></i><i></i></span>';
  // Während Kai arbeitet: echte Phase aus dem Server in die Blase („befrage die Datenbank…“)
  const ticker = setInterval(async () => {
    try {
      const a = await (await fetch('/aktivitaet?nutzer=' + encodeURIComponent(nutzer), { cache: 'no-store' })).json();
      const ph = warte.querySelector('.ph'); if (!warte.classList.contains('wartet') || !ph) return;
      ph.textContent = (a.phase || (a.beschaeftigt ? 'warte, bis Kai frei ist' : 'denke nach')).replace(/…$/, '');
    } catch (e) {}
  }, 700);
  try {
    const r = await fetch('/frage', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ frage: text, token, nutzer, verlauf: letztePaare() }) });
    const j = await r.json();
    if (r.status === 401) { localStorage.removeItem('kegel_token'); token = ''; warte.classList.remove('wartet'); warte.textContent = 'Zugangswort falsch. Nochmal fragen.'; verlauf.pop(); speichere(); return; }
    if (!r.ok) { warte.classList.remove('wartet'); warte.textContent = 'Fehler: ' + (j.detail || r.status); verlauf.pop(); speichere(); return; }
    warte.classList.remove('wartet');
    const eintrag = { typ: 'bot', antwort: j.antwort, sql: j.sql, dauer: j.dauer, wartete: j.wartete, fotos: j.fotos || [], zeit: Date.now() };
    zeigeAntwort(warte, eintrag);
    verlauf.push(eintrag); speichere();
  } catch (e) { warte.textContent = OFFLINE; warte.className = 'msg frei'; verlauf.pop(); speichere(); }
  finally { clearInterval(ticker); warte.classList.remove('wartet'); b.disabled = false; st.textContent = nutzer; naechsterVorschlag(); window.scrollTo(0, document.body.scrollHeight); }
}
document.getElementById('f').addEventListener('submit', e => { e.preventDefault(); const t = q.value.trim(); if (t) frag(t); });
</script></body></html>""".replace("__OFFLINE__", OFFLINE_TEXT).replace("__VORSCHLAEGE__", json.dumps(VORSCHLAEGE, ensure_ascii=False))


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(description=f"{NAME} Weboberfläche")
    ap.add_argument("--host", default="auto", help="auto = Tailscale-IP, sonst 127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--backend", choices=["ollama", "claude", "mistral"],
                    default=os.environ.get("KEGEL_GPT_BACKEND", "ollama"))
    ap.add_argument("--model", default=os.environ.get("KEGEL_GPT_MODEL"))
    ap.add_argument("--offen", action="store_true",
                    help="kein Zugangswort (sinnvoll, wenn nur eigene Tailscale-Geräte zugreifen)")
    args = ap.parse_args(argv)

    KONFIG["backend"] = args.backend
    KONFIG["model"] = args.model or kegel_gpt.STANDARD_MODELLE[args.backend]
    if args.backend in kegel_gpt.OPENAI_KOMPATIBEL:
        kegel_gpt.api_schluessel(args.backend)   # früh scheitern, wenn der Schlüssel fehlt
    KONFIG["token"] = "" if args.offen else lade_token()
    host = args.host
    https = tailscale_serve_aktiv(args.port)
    if host == "auto":
        if https:
            host = "127.0.0.1"   # Tailscale Serve reicht HTTPS an localhost weiter
        else:
            host = tailscale_ip() or "127.0.0.1"
            if host == "127.0.0.1":
                print("Keine Tailscale-Adresse gefunden, lausche nur lokal auf 127.0.0.1.")
    if https:
        print(f"{NAME} Web: {https}  (über Tailscale Serve, lokal http://{host}:{args.port}; Modell {args.model})")
    else:
        print(f"{NAME} Web: http://{host}:{args.port}  (Modell {args.model})")
    if KONFIG["token"]:
        print(f"Zugangswort: {KONFIG['token']}   (Datei {TOKEN_DATEI.name})")
    else:
        print("Kein Zugangswort (--offen): Zugriff nur über das Tailscale-Netz abgesichert.")
    # Modell vorwärmen, damit die erste Frage vom Handy nicht 100 s dauert
    try:
        args.backend == "ollama" and kegel_gpt.KegelGPTOllama(KONFIG["model"], zeige_sql=False, kurz=True).ollama.chat(
            model=args.model, messages=[{"role": "user", "content": "ok"}], think=False,
            options={"num_ctx": kegel_gpt.OLLAMA_NUM_CTX, "num_gpu": kegel_gpt.OLLAMA_NUM_GPU}, keep_alive="30m")
        print("Modell geladen.")
    except Exception as e:
        print(f"Warnung: Modell konnte nicht vorgeladen werden: {e}")
    uvicorn.run(app, host=host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main(sys.argv[1:])
