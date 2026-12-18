"""Sprachwahl der Oberflaeche: setzt nur ein Cookie, aendert keine Daten."""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse

from .. import i18n

router = APIRouter()


def _ziel(ziel: str) -> str:
    """Nur lokale Pfade — kein Umleitungsziel nach draussen."""
    if ziel.startswith("/") and not ziel.startswith("//") and "\\" not in ziel:
        return ziel
    return "/"


@router.get("/sprache/woerterbuch.json")
def woerterbuch(request: Request):
    """Wörterbuch der gewählten Sprache für `static/i18n.js` (leer bei Deutsch)."""
    code = i18n.sprache(request)
    daten = i18n.fuer_browser(code) if code != i18n.STANDARD else {"fest": {}, "muster": []}
    return JSONResponse(daten, headers={"Cache-Control": "private, max-age=600"})


def _aufrufbar(request: Request, ziel: str) -> bool:
    """Hat das Ziel eine Seite, die man per GET öffnen kann? (Nach einem Formular
    steht oft eine Adresse in der Leiste, die nur POST kennt.)"""
    from starlette.routing import Match
    pfad = ziel.split("?", 1)[0]
    scope = {"type": "http", "method": "GET", "path": pfad, "root_path": "", "headers": []}
    return any(r.matches(scope)[0] == Match.FULL for r in request.app.router.routes)


@router.get("/sprache/{code}")
def sprache_waehlen(request: Request, code: str, ziel: str = "/"):
    ziel = _ziel(ziel)
    if not _aufrufbar(request, ziel):
        ziel = "/"
    antwort = RedirectResponse(ziel, status_code=303)
    if code in i18n.SPRACHEN:
        antwort.set_cookie(i18n.COOKIE, code, max_age=60 * 60 * 24 * 365,
                           samesite="lax", path="/")
    return antwort
