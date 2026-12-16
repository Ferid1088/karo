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
            muster.append((re.compile("^" + "(.+?)".join(teile) + "$", re.S),
                           uebersetzt))
        else:
            fest[de] = uebersetzt
    muster.sort(key=lambda m: -len(m[0].pattern))
    return fest, muster


def neu_laden() -> None:
    _woerterbuch.cache_clear()


def _uebersetze_text(text: str, code: str) -> str:
    kern = " ".join(text.split())
    if not kern or not _BUCHSTABE.search(kern):
        return text
    fest, muster = _woerterbuch(code)
    ziel = fest.get(kern)
    if ziel is None:
        for rx, vorlage in muster:
            m = rx.match(kern)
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
        geschuetzt.append(m.group(0))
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


class SpracheMiddleware:
    """Uebersetzt ausgelieferte HTML-Seiten in die gewaehlte Sprache."""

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
        if code not in SPRACHEN or code == STANDARD:
            return await self.app(scope, receive, send)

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
                body = uebersetze_html(text, code).encode("utf-8")
                headers = [(k, v) for k, v in start.get("headers", [])
                           if k.lower() != b"content-length"]
                headers.append((b"content-length", str(len(body)).encode()))
                await send({**start, "headers": headers})
                await send({"type": "http.response.body", "body": body})
                return
            await send(message)

        await self.app(scope, receive, abfangen)
