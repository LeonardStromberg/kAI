"""Erzeugt aus static/logo.svg die PNG-Icons für Manifest und Startbildschirm:
static/kai-512.png, static/kai-192.png (normal) und static/kai-maskable-512.png
(Android-„maskable“: Motiv auf 80 % in der sicheren Zone, Rest schwarz).

Rendert per headless Microsoft Edge über das DevTools-Protokoll (braucht `websocket-client`,
ist in der venv). Aufruf:  python icons_erzeugen.py
"""
from __future__ import annotations

import base64
import json
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import websocket
from PIL import Image

STATIC = Path(__file__).parent / "static"
LOGO = STATIC / "logo.svg"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
PORT = 9339


def rendere(svg_pfad: Path, groesse: int) -> Image.Image:
    html = (f"<!doctype html><html><body style='margin:0;background:transparent'>"
            f"<img src='{svg_pfad.as_uri()}' width='{groesse}' height='{groesse}' style='display:block'></body></html>")
    tmp = Path(tempfile.mkdtemp())
    seite = tmp / "render.html"; seite.write_text(html, encoding="utf-8")
    edge = subprocess.Popen([EDGE, "--headless=new", f"--remote-debugging-port={PORT}", "--remote-allow-origins=*",
                             f"--window-size={groesse},{groesse}", "--no-first-run", f"--user-data-dir={tmp / 'profil'}",
                             "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json")); break
            except Exception:
                time.sleep(0.5)
        else:
            raise SystemExit("Edge antwortet nicht")
        ws = websocket.create_connection([t for t in tabs if t["type"] == "page"][0]["webSocketDebuggerUrl"])
        ws.settimeout(60)
        nr = 0

        def send(method, **params):
            nonlocal nr
            nr += 1; ws.send(json.dumps({"id": nr, "method": method, "params": params}))
            while True:
                m = json.loads(ws.recv())
                if m.get("id") == nr:
                    return m
        send("Page.enable")
        send("Emulation.setDeviceMetricsOverride", width=groesse, height=groesse, deviceScaleFactor=1, mobile=False)
        send("Emulation.setDefaultBackgroundColorOverride", color={"r": 0, "g": 0, "b": 0, "a": 0})
        send("Page.navigate", url=seite.as_uri()); time.sleep(2)
        data = send("Page.captureScreenshot", format="png",
                    clip={"x": 0, "y": 0, "width": groesse, "height": groesse, "scale": 1})["result"]["data"]
    finally:
        edge.kill()
    aus = tmp / "aus.png"; aus.write_bytes(base64.b64decode(data))
    return Image.open(aus).convert("RGBA")


def main() -> None:
    if not LOGO.exists():
        raise SystemExit(f"{LOGO} fehlt")
    roh = rendere(LOGO, 1024)
    # auf den sichtbaren Inhalt zuschneiden (das Logo hat viel transparenten Rand) und quadratisch einpassen
    l, o, r, u = roh.getbbox()
    inhalt = roh.crop((l, o, r, u))
    seite = max(inhalt.size)
    quadrat = Image.new("RGBA", (seite, seite), (0, 0, 0, 0))
    quadrat.alpha_composite(inhalt, ((seite - inhalt.width) // 2, (seite - inhalt.height) // 2))

    VERSATZ_Y = 0.045   # Motiv etwas tiefer setzen: der breite Schildkopf wirkt sonst zu hoch

    def einpassen(groesse: int, anteil: float, hintergrund) -> Image.Image:
        bild = Image.new("RGBA", (groesse, groesse), hintergrund)
        motiv = quadrat.resize((int(groesse * anteil),) * 2, Image.LANCZOS)
        bild.alpha_composite(motiv, ((groesse - motiv.width) // 2, (groesse - motiv.height) // 2 + int(groesse * VERSATZ_Y)))
        return bild

    einpassen(512, 0.92, (0, 0, 0, 0)).save(STATIC / "kai-512.png")
    einpassen(192, 0.92, (0, 0, 0, 0)).save(STATIC / "kai-192.png")
    einpassen(512, 0.72, "#111111").save(STATIC / "kai-maskable-512.png")   # sichere Zone für Android-Masken
    gross = Image.open(STATIC / "kai-512.png")
    print("erzeugt: kai-512.png, kai-192.png, kai-maskable-512.png  (Eckpixel 512:", gross.getpixel((0, 0)), ")")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
