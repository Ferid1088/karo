"""Sprachwahl der Oberflaeche: setzt nur ein Cookie, aendert keine Daten."""

from fastapi import APIRouter
from fastapi.responses import RedirectResponse

from .. import i18n

router = APIRouter()


def _ziel(ziel: str) -> str:
    """Nur lokale Pfade — kein Umleitungsziel nach draussen."""
    if ziel.startswith("/") and not ziel.startswith("//") and "\\" not in ziel:
        return ziel
    return "/"


@router.get("/sprache/{code}")
def sprache_waehlen(code: str, ziel: str = "/"):
    antwort = RedirectResponse(_ziel(ziel), status_code=303)
    if code in i18n.SPRACHEN:
        antwort.set_cookie(i18n.COOKIE, code, max_age=60 * 60 * 24 * 365,
                           samesite="lax", path="/")
    return antwort
