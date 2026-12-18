"""Oberflaechensprache (Deutsch/Englisch).

Die Texte der Vorlagen bleiben deutsch im Quelltext; fuer Englisch werden
fertige HTML-Seiten beim Ausliefern Satz fuer Satz anhand von
`locales/en.json` uebersetzt. Das hat zwei Folgen, die so gewollt sind:

* Eine neue Sprache oder eine bessere Uebersetzung ist eine Aenderung an
  der JSON-Datei, nicht am Code.
* Inhalte (Themen, Aufgaben, Namen, Erklaertexte der KI) stehen nicht im
  Woerterbuch und bleiben unveraendert — uebersetzt wird nur die App.

Eintraege mit `{}` sind Muster: jedes `{}` steht fuer einen beliebigen Teil
und kehrt in der Uebersetzung an derselben Stelle wieder.
"""

from __future__ import annotations

import json
import re
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

LOCALES = Path(__file__).parent / "locales"
SPRACHEN = ("de", "en")
STANDARD = "de"
COOKIE = "karo_lang"

# Tags, deren Inhalt nie uebersetzt wird.
_ROH = ("script", "style", "textarea", "code", "pre")
_TAG = re.compile(r"<[^>]*>", re.S)
_ROH_BLOCK = re.compile(
    r"<(%s)\b[^>]*>.*?</\1\s*>" % "|".join(_ROH), re.S | re.I)
_ATTR = re.compile(
    r'(\b(?:title|aria-label|placeholder|alt|data-confirm|data-label)=")([^"]*)(")')
_BUCHSTABE = re.compile(r"[A-Za-zÄÖÜäöüß]")
_LANGES_WORT = re.compile(r"[A-Za-zÄÖÜäöüß]{4,}")


_AKTUELL: ContextVar[str] = ContextVar("karo_sprache", default=STANDARD)


def aktuelle_sprache() -> str:
    """Die Sprache der laufenden Anfrage (auch in Threads, die sie startet)."""
    return _AKTUELL.get()


def sprache(request) -> str:
    """Die gewaehlte Sprache (Cookie), sonst Deutsch."""
    try:
        wert = request.cookies.get(COOKIE, STANDARD)
    except Exception:  # noqa: BLE001
        return STANDARD
    return wert if wert in SPRACHEN else STANDARD


@lru_cache(maxsize=8)
def _woerterbuch(code: str):
    datei = LOCALES / f"{code}.json"
    if not datei.exists():
        return {}, []
    roh = json.loads(datei.read_text(encoding="utf-8"))
    fest, muster = {}, []
    for de, uebersetzt in roh.items():
        if de.startswith("_"):
            continue
        if "{}" in de:
            teile = [re.escape(t) for t in de.split("{}")]
            # Ein Muster, das fast nur aus {} besteht („{} von {}“), darf keine
            # deutschen Sätze zerlegen: seine Platzhalter nehmen dann nur Zahlen
            # und Kurzwörter an.
            nur_luft = len(_BUCHSTABE.findall(de.replace("{}", ""))) <= 3
            muster.append((re.compile("^" + "(.*?)".join(teile) + "$", re.S),
                           uebersetzt, nur_luft))
        else:
            fest[de] = uebersetzt
    muster.sort(key=lambda m: -len(m[0].pattern))
    return fest, muster


def fuer_browser(code: str) -> dict:
    """Das Wörterbuch für das Skript im Browser (`static/i18n.js`): feste Einträge
    und Muster mit `{}` — damit übersetzt es, was Skripte erst nach dem
    Laden der Seite einfügen (Statusmeldungen, Fehlertexte)."""
    roh = {}
    datei = LOCALES / f"{code}.json"
    if datei.exists():
        roh = json.loads(datei.read_text(encoding="utf-8"))
    fest = {k: v for k, v in roh.items() if not k.startswith("_") and "{}" not in k}
    muster = [[k, v] for k, v in roh.items() if not k.startswith("_") and "{}" in k]
    return {"fest": fest, "muster": muster}


def neu_laden() -> None:
    _woerterbuch.cache_clear()


def _uebersetze_text(text: str, code: str) -> str:
    kern = " ".join(text.split())
    if not kern or not _BUCHSTABE.search(kern):
        return text
    fest, muster = _woerterbuch(code)
    ziel = fest.get(kern)
    if ziel is None:
        for rx, vorlage, nur_luft in muster:
            m = rx.match(kern)
            if m and nur_luft and any(_LANGES_WORT.search(g) for g in m.groups()):
                continue
            if m:
                ziel = vorlage
                for teil in m.groups():
                    ziel = ziel.replace("{}", teil, 1)
                break
    if ziel is None:
        return text
    links = text[:len(text) - len(text.lstrip())]
    rechts = text[len(text.rstrip()):]
    return links + ziel + rechts


def uebersetze_html(html: str, code: str) -> str:
    """Uebersetzt Textknoten und sichtbare Attribute einer HTML-Seite."""
    if code == STANDARD or code not in SPRACHEN:
        return html
    geschuetzt: list[str] = []

    def schuetzen(m):
        block = m.group(0)
        oeffnend = re.match(r"<[^>]*>", block).group(0)
        if oeffnend != block:     # Attribute des öffnenden Tags (z. B. placeholder) schon
            block = _ATTR.sub(lambda a: a.group(1) + _uebersetze_text(a.group(2), code) + a.group(3),
                              oeffnend) + block[len(oeffnend):]
        geschuetzt.append(block)
        return f"\x00{len(geschuetzt) - 1}\x00"

    ohne = _ROH_BLOCK.sub(schuetzen, html)

    def attribut(m):
        return m.group(1) + _uebersetze_text(m.group(2), code) + m.group(3)

    teile, pos = [], 0
    for tag in _TAG.finditer(ohne):
        teile.append(_uebersetze_text(ohne[pos:tag.start()], code))
        teile.append(_ATTR.sub(attribut, tag.group(0)))
        pos = tag.end()
    teile.append(_uebersetze_text(ohne[pos:], code))
    ergebnis = "".join(teile)
    ergebnis = re.sub(r"\x00(\d+)\x00",
                      lambda m: geschuetzt[int(m.group(1))], ergebnis)
    return re.sub(r'(<html\b[^>]*\blang=")de(")', rf"\1{code}\2", ergebnis,
                  count=1)


_SCHALTER_STIL = (
    "<style>.sprach-schalter--frei{position:fixed;top:.6rem;right:.6rem;z-index:60;display:inline-flex;"
    "background:#fff;color:#4a2fb0;border:2px solid #6d4adf;border-radius:999px;overflow:hidden;"
    "font:700 .78rem/1 system-ui,sans-serif;letter-spacing:.04em;box-shadow:0 2px 8px rgba(0,0,0,.15)}"
    ".sprach-schalter--frei a{padding:.42rem .65rem;text-decoration:none;color:inherit;opacity:.7}"
    '.sprach-schalter--frei a[aria-current="true"]{background:#6d4adf;color:#fff;opacity:1}</style>')


def _schalter_html(pfad: str, query: str, code: str) -> str:
    from urllib.parse import quote
    ziel = quote(pfad + ("?" + query if query else ""), safe="")
    de = ' aria-current="true"' if code != "en" else ""
    en = ' aria-current="true"' if code == "en" else ""
    return (_SCHALTER_STIL + '<div class="sprach-schalter sprach-schalter--frei" role="group" '
            'aria-label="Language / Sprache">'
            f'<a href="/sprache/en?ziel={ziel}" lang="en" hreflang="en"{en}>EN</a>'
            f'<a href="/sprache/de?ziel={ziel}" lang="de" hreflang="de"{de}>DE</a></div>')


def schalter_ergaenzen(html: str, status: int, pfad: str, query: str, code: str) -> str:
    """Sperr- und Fehlerseiten ohne Vorlage bekommen den Umschalter dazu.

    Seiten aus Vorlagen haben ihn schon (`base.html`). Ganze Dokumente mit Status
    200 bleiben unberührt — auch erzeugtes Lernmaterial, das als eigene HTML-Seite
    ausgeliefert wird und byte-genau bleiben muss. Dasselbe gilt für
    Teilstücke, die ein Skript nachlädt."""
    if "sprach-schalter" in html or status < 400 or "<html" in html.lower():
        return html
    return html + _schalter_html(pfad, query, code)


def seite_fuer_scope(html: str, status: int, scope) -> str:
    """Eine ohne Vorlage gebaute Seite (z. B. die 500-Seite der äußersten
    Middleware) in die gewählte Sprache bringen und mit Umschalter versehen."""
    cookies = {}
    for name, wert in scope.get("headers", []):
        if name == b"cookie":
            for stueck in wert.decode("latin-1").split(";"):
                k, _, v = stueck.strip().partition("=")
                cookies[k] = v
    code = cookies.get(COOKIE, STANDARD)
    code = code if code in SPRACHEN else STANDARD
    html = schalter_ergaenzen(html, status, scope.get("path", "/"),
                              scope.get("query_string", b"").decode("latin-1"), code)
    return uebersetze_html(html, code)


def _ki_uebersetzung() -> bool:
    from . import config
    return config.ops().seiten_ki_uebersetzung


class SpracheMiddleware:
    """Uebersetzt ausgelieferte HTML-Seiten in die gewaehlte Sprache und ergaenzt
    auf jeder Seite den EN/DE-Umschalter, falls ihre Vorlage keinen hat."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        cookies = {}
        for name, wert in scope.get("headers", []):
            if name == b"cookie":
                for stueck in wert.decode("latin-1").split(";"):
                    k, _, v = stueck.strip().partition("=")
                    cookies[k] = v
        code = cookies.get(COOKIE, STANDARD)
        if code not in SPRACHEN:
            code = STANDARD
        _AKTUELL.set(code)
        pfad = scope.get("path", "/")
        query = scope.get("query_string", b"").decode("latin-1")

        start = None
        teile: list[bytes] = []
        uebersetzen = False

        async def abfangen(message):
            nonlocal start, uebersetzen
            if message["type"] == "http.response.start":
                headers = message.get("headers", [])
                art = next((v for k, v in headers
                            if k.lower() == b"content-type"), b"")
                kodiert = any(k.lower() == b"content-encoding" for k, _ in headers)
                uebersetzen = art.startswith(b"text/html") and not kodiert
                if uebersetzen:
                    start = message
                    return
            elif message["type"] == "http.response.body" and uebersetzen:
                teile.append(message.get("body", b""))
                if message.get("more_body"):
                    return
                text = b"".join(teile).decode("utf-8", errors="replace")
                text = schalter_ergaenzen(text, start.get("status", 200), pfad, query, code)
                text = uebersetze_html(text, code)
                if code == "en" and _ki_uebersetzung():
                    from . import uebersetzung
                    from starlette.concurrency import run_in_threadpool
                    text = await run_in_threadpool(uebersetzung.nachuebersetzen, text, code)
                body = text.encode("utf-8")
                headers = [(k, v) for k, v in start.get("headers", [])
                           if k.lower() != b"content-length"]
                headers.append((b"content-length", str(len(body)).encode()))
                await send({**start, "headers": headers})
                await send({"type": "http.response.body", "body": body})
                return
            await send(message)

        await self.app(scope, receive, abfangen)
