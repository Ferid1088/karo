"""Bilder für den Kinder-Chat — vom Code gezeichnet, nie vom Modell.

Das Modell wählt nur eine **Art** und nennt **Zahlen** (`bild_typ`,
`bild_zahlen`). Daraus zeichnet dieser Code ein SVG: Zahlen werden auf kleine
Bereiche begrenzt, es gibt keinen frei wählbaren Text und kein Markup vom
Modell. Dadurch kann eine Antwort kein Skript, keinen fremden Link und kein
fremdes Bild in die Seite bringen. Unbrauchbare Angaben ergeben einfach kein
Bild.

Arten (Zahlen in dieser Reihenfolge):

* `balken`      — Teile, gefüllt          (Bruchstreifen)
* `kreis`       — Teile, gefüllt          (Kreisstücke)
* `raster`      — Zeilen, Spalten         (Fläche = Zeilen · Spalten)
* `quader`      — Länge, Breite, Höhe     (Volumen, Würfelschichten)
* `zahlenstrahl`— von, bis, Marken …      (Zahlenstrahl)
* `dreieck`     — Grundseite, Höhe        (Dreieck als halbes Rechteck)
"""
from __future__ import annotations

import math

ARTEN = ("keins", "balken", "kreis", "raster", "quader", "zahlenstrahl", "dreieck")

_ACHSE = 0.8660254          # cos 30°
_HALB = 0.5                 # sin 30°


def _zahl(wert, lo: float, hi: float):
    try:
        z = float(wert)
    except (TypeError, ValueError):
        return None
    if math.isnan(z) or math.isinf(z) or not lo <= z <= hi:
        return None
    return z


def _ganz(wert, lo: int, hi: int):
    z = _zahl(wert, lo, hi)
    return None if z is None or z != int(z) else int(z)


def _fmt(z: float) -> str:
    return f"{z:.1f}".rstrip("0").rstrip(".") if z != int(z) else str(int(z))


def _svg(breite: int, hoehe: int, inhalt: str, alt: str) -> tuple[str, str]:
    return (f'<svg class="kchat-bild" viewBox="0 0 {breite} {hoehe}" role="img" '
            f'aria-label="{alt}" xmlns="http://www.w3.org/2000/svg">{inhalt}</svg>', alt)


def _text(x: float, y: float, wert, anker: str = "middle") -> str:
    return (f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anker}" class="kb-t">'
            f'{_fmt(float(wert))}</text>')


def _balken(z):
    n, f = _ganz(z[0], 1, 12), _ganz(z[1], 0, 12)
    if n is None or f is None or f > n:
        return None
    w = 240 / n
    teile = "".join(
        f'<rect x="{10 + i * w:.1f}" y="10" width="{w:.1f}" height="40" '
        f'class="{"kb-f" if i < f else "kb-l"}"/>' for i in range(n))
    return _svg(260, 60, teile, f"Streifen aus {n} gleich großen Stücken, {f} davon gefüllt")


def _kreis(z):
    n, f = _ganz(z[0], 1, 12), _ganz(z[1], 0, 12)
    if n is None or f is None or f > n:
        return None
    cx, cy, r = 80, 80, 66
    teile = []
    for i in range(n):
        klasse = "kb-f" if i < f else "kb-l"
        if n == 1:
            teile.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" class="{klasse}"/>')
            continue
        a0 = -math.pi / 2 + 2 * math.pi * i / n
        a1 = -math.pi / 2 + 2 * math.pi * (i + 1) / n
        x0, y0 = cx + r * math.cos(a0), cy + r * math.sin(a0)
        x1, y1 = cx + r * math.cos(a1), cy + r * math.sin(a1)
        grosser = 1 if a1 - a0 > math.pi else 0
        teile.append(f'<path d="M{cx},{cy} L{x0:.1f},{y0:.1f} A{r},{r} 0 {grosser} 1 '
                     f'{x1:.1f},{y1:.1f} Z" class="{klasse}"/>')
    return _svg(160, 160, "".join(teile), f"Kreis in {n} gleich große Stücke, {f} davon gefüllt")


def _raster(z):
    zeilen, spalten = _ganz(z[0], 1, 12), _ganz(z[1], 1, 12)
    if zeilen is None or spalten is None:
        return None
    s = min(30, 220 / spalten, 150 / zeilen)
    x0, y0 = 30, 10
    zellen = "".join(
        f'<rect x="{x0 + c * s:.1f}" y="{y0 + r * s:.1f}" width="{s:.1f}" height="{s:.1f}" class="kb-f kb-z"/>'
        for r in range(zeilen) for c in range(spalten))
    beschriftung = (_text(x0 + spalten * s / 2, y0 + zeilen * s + 16, spalten)
                    + _text(x0 - 8, y0 + zeilen * s / 2 + 4, zeilen, "end"))
    return _svg(int(x0 + spalten * s + 20), int(y0 + zeilen * s + 24), zellen + beschriftung,
                f"Raster mit {zeilen} Zeilen und {spalten} Spalten, also {zeilen * spalten} Kästchen")


def _quader(z):
    laenge, breite, hoehe = _ganz(z[0], 1, 10), _ganz(z[1], 1, 10), _ganz(z[2], 1, 10)
    if None in (laenge, breite, hoehe):
        return None
    u = min(30, 220 / ((laenge + breite) * _ACHSE), 150 / ((laenge + breite) * _HALB + hoehe))
    ox = 20 + breite * _ACHSE * u
    oy = 12 + hoehe * u

    def p(x, y, h):
        return (ox + (x - y) * _ACHSE * u, oy + (x + y) * _HALB * u - h * u)

    def poly(punkte, klasse):
        pts = " ".join(f"{a:.1f},{b:.1f}" for a, b in punkte)
        return f'<polygon points="{pts}" class="{klasse}"/>'

    def linie(a, b):
        return f'<line x1="{a[0]:.1f}" y1="{a[1]:.1f}" x2="{b[0]:.1f}" y2="{b[1]:.1f}" class="kb-g"/>'

    out = [poly([p(0, 0, hoehe), p(laenge, 0, hoehe), p(laenge, breite, hoehe), p(0, breite, hoehe)], "kb-f kb-o"),
           poly([p(0, breite, 0), p(laenge, breite, 0), p(laenge, breite, hoehe), p(0, breite, hoehe)], "kb-f kb-m"),
           poly([p(laenge, 0, 0), p(laenge, breite, 0), p(laenge, breite, hoehe), p(laenge, 0, hoehe)], "kb-f kb-d")]
    for i in range(1, laenge):                                   # Gitter: Deckfläche, Vorderseite
        out += [linie(p(i, 0, hoehe), p(i, breite, hoehe)), linie(p(i, breite, 0), p(i, breite, hoehe))]
    for i in range(1, breite):
        out += [linie(p(0, i, hoehe), p(laenge, i, hoehe)), linie(p(laenge, i, 0), p(laenge, i, hoehe))]
    for i in range(1, hoehe):
        out += [linie(p(0, breite, i), p(laenge, breite, i)), linie(p(laenge, 0, i), p(laenge, breite, i))]
    ux, uy = p(laenge / 2, breite, 0)
    rx, ry = p(laenge, breite / 2, 0)
    lx, ly = p(0, breite, hoehe / 2)
    out += [_text(ux - 4, uy + 16, laenge), _text(rx + 14, ry + 14, breite), _text(lx - 10, ly + 4, hoehe, "end")]
    return _svg(int(ox + laenge * _ACHSE * u + 36), int(oy + (laenge + breite) * _HALB * u + 24),
                "".join(out),
                f"Quader, {laenge} lang, {breite} breit, {hoehe} hoch — {laenge * breite * hoehe} Würfel")


def _zahlenstrahl(z):
    von, bis = _zahl(z[0], -1000, 1000), _zahl(z[1], -1000, 1000)
    if von is None or bis is None or bis <= von or bis - von > 100:
        return None
    marken = [m for m in (_zahl(x, von, bis) for x in z[2:6]) if m is not None]
    schritt = 1 if bis - von <= 20 else 5 if bis - von <= 50 else 10
    spanne = 230 / (bis - von)
    out = ['<line x1="15" y1="40" x2="255" y2="40" class="kb-a"/>']
    t = math.ceil(von / schritt) * schritt
    while t <= bis:
        x = 20 + (t - von) * spanne
        out += [f'<line x1="{x:.1f}" y1="34" x2="{x:.1f}" y2="46" class="kb-a"/>', _text(x, 64, t)]
        t += schritt
    for m in marken:
        x = 20 + (m - von) * spanne
        out += [f'<circle cx="{x:.1f}" cy="40" r="6" class="kb-f"/>', _text(x, 22, m)]
    return _svg(270, 76, "".join(out), f"Zahlenstrahl von {_fmt(von)} bis {_fmt(bis)}")


def _dreieck(z):
    g, h = _zahl(z[0], 1, 1000), _zahl(z[1], 1, 1000)
    if g is None or h is None:
        return None
    breite = 200
    hoch = max(40.0, min(130.0, breite * h / g))
    x0, y0 = 30, 10
    out = [f'<rect x="{x0}" y="{y0}" width="{breite}" height="{hoch:.1f}" class="kb-l kb-s"/>',
           f'<polygon points="{x0},{y0 + hoch:.1f} {x0 + breite},{y0 + hoch:.1f} {x0 + breite / 2},{y0}" class="kb-f kb-o"/>',
           f'<line x1="{x0 + breite / 2}" y1="{y0}" x2="{x0 + breite / 2}" y2="{y0 + hoch:.1f}" class="kb-g"/>',
           _text(x0 + breite / 2, y0 + hoch + 16, g), _text(x0 + breite / 2 + 10, y0 + hoch / 2 + 4, h, "start")]
    return _svg(260, int(y0 + hoch + 24), "".join(out),
                "Ein Dreieck in einem Rechteck mit derselben Grundseite und Höhe: das Dreieck ist das halbe Rechteck")


_BAUER = {"balken": (_balken, 2), "kreis": (_kreis, 2), "raster": (_raster, 2),
          "quader": (_quader, 3), "zahlenstrahl": (_zahlenstrahl, 2), "dreieck": (_dreieck, 2)}


def zeichne(art, zahlen) -> tuple[str, str] | None:
    """(svg, alt) oder None. Wirft nie."""
    try:
        bauer = _BAUER.get(str(art or ""))
        if bauer is None or not isinstance(zahlen, list) or len(zahlen) < bauer[1]:
            return None
        return bauer[0](zahlen)
    except Exception:  # noqa: BLE001 - ein Bild darf eine Antwort nie verhindern
        return None
