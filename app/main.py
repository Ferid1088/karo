"""Karo — Web-Anwendung.

Startreihenfolge:
  1. Protokoll-Schwaerzung einschalten und selbst testen
  2. Datenbank anlegen oder oeffnen
  3. Konfiguration lesen. Fehlt sie, beantwortet die App jede Anfrage mit dem
     Einrichtungsschritt. Ist sie beschaedigt, zeigt die App das an, statt
     stillschweigend zu Standardwerten zurueckzufallen.
  4. Nach abgeschlossener Einrichtung: Job-Worker starten.
"""

from __future__ import annotations

import logging
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from starlette.status import HTTP_303_SEE_OTHER

from . import config, db, jobs, security
from .config import ConfigUnreadable
from .routers import (adaptiv, auth, eltern, kind, admin, dashboard,
                      lernmaterial, lernzyklus, themenblatt, themes,
                      vorbereitung, messung, post)
from .woche import router as woche
from .welten import router as welten
from .observability import logging as obs_logging
from .observability.middleware import RequestObservability
from .i18n import SpracheMiddleware
from .routers.sprache import router as sprache_router

obs_logging.configure(config.ops().log_level)
log = logging.getLogger("karo")

BASE = Path(__file__).parent
templates = Jinja2Templates(directory=str(BASE / "templates"))

try:
    # Alle ausgelieferten Dateien zaehlen mit, nicht eine handverlesene Liste:
    # eine Korrektur in areas.css oder plaene.css blieb sonst im Browser-Cache
    # haengen, und es sah aus, als haette die Aenderung nicht gewirkt.
    ASSET_VERSION = str(max(
        pfad.stat().st_mtime_ns
        for muster in ("*.css", "*.js")
        for pfad in (BASE / "static").glob(muster)
    ))
except OSError:
    ASSET_VERSION = "0"

PUBLIC_EXACT = frozenset({"/health", "/metrics", "/login", "/logout", "/setup",
                          "/setup/credentials", "/setup/finish", "/setup/reset"})
PUBLIC_PREFIX = ("/static/", "/sprache/")

# Jede authentifizierte Session braucht eine dieser Rollen. Fehlt sie oder
# steht dort etwas anderes, gilt die Session als ungueltig — niemals als
# "parent" (fail closed statt fail open).
VALID_ROLES = frozenset({"parent", "child"})

# Kinder duerfen ausschliesslich ihren eigenen Lernbereich verwenden — das
# wird hier zentral erzwungen, nicht nur durch ausgeblendete Menuepunkte.
CHILD_ALLOWED_EXACT = frozenset({"/", "/hilfe", "/lernstand", "/profilbild"})
CHILD_ALLOWED_PREFIXES = ("/lernen", "/lernzyklus", "/quiz", "/material",
                          "/klassenarbeit/material", "/woche", "/welten", "/post",
                          "/themes")

# Die Freigabe bleibt Elternsache, bis Eltern sie in den Einstellungen
# ausdruecklich auch fuer das Kind aktivieren. Gilt fuer beide Routenfamilien.
CHILD_FORBIDDEN_SUFFIXES = ("/freigabe",)

def _kind_erlaubt(path: str, antworten_pruefen_kind: bool = False,
                  schulblaetter_kind: bool = False,
                  klassenarbeit_kind: bool = False) -> bool:
    if klassenarbeit_kind and (
        path in {"/klassenarbeit", "/klassenarbeit/neu",
                 "/klassenarbeit/kalender", "/klassenarbeit/themenblatt",
                 "/klassenarbeit/themenblatt/paket", "/messung/examen"}
        or re.fullmatch(r"/klassenarbeit/themenblatt/[0-9]+"
                        r"(?:/(?:stand|seiten|erneut|uebernehmen"
                        r"|seite/[0-9]+(?:/entfernen|\.jpg)?))?", path)
        or re.fullmatch(r"/klassenarbeit/[0-9]+(?:/(?:plan/(?:neu|status)|lerntag|ergebnis|kalender|themen|thema/[0-9]+/lernplan|loeschen|einstufung(?:/[0-9]+)?|lernen(?:/(?:start|status|wartet|neu|anker|diagnose|weiter|aufgabe|vorhersage|transfer|tipp|fortsetzen|pause|hilfe|klasse-bestaetigen|voraussetzung(?:/(?:lernen|weiter))?))?|simulation(?:/[0-9]+(?:/antworten)?)?))?", path)
    ):
        return True
    if schulblaetter_kind and (
        path in {"/wissen", "/wissen/upload", "/wissen/einlesen", "/blatt/text", "/blatt/serverseitig",
                 "/vorbereitung", "/vorbereitung/",
                 "/vorbereitung/schulmaterial/hochladen",
                 "/vorbereitung/schulmaterial/einlesen"}
        or re.fullmatch(r"/(?:wissen|vorbereitung/schulmaterial)/[0-9]+", path)
        or re.fullmatch(r"/blatt/[0-9]+/thema", path)
        or re.fullmatch(r"/scan/[0-9]+\.jpg", path)
    ):
        return True
    if not antworten_pruefen_kind and any(path.endswith(s) for s in CHILD_FORBIDDEN_SUFFIXES):
        return False
    if path in CHILD_ALLOWED_EXACT:
        return True
    if re.fullmatch(r"/lernstand/(?:thema|arbeit)/[0-9]+/(?:zurueck|entfernen)", path):
        return True
    return any(path == p or path.startswith(p + "/")
              for p in CHILD_ALLOWED_PREFIXES)


# Umgekehrt: Eltern duerfen den Kinderbereich ansehen, aber nichts tun, was
# als Arbeit des Kindes in dessen Lernstand landet. Jede Antwort, jede
# Selbstauskunft und jede Minute Lernzeit aus einer Eltern-Sitzung
# verfaelscht genau die Zahl, an der sich die Eltern spaeter orientieren.
# Wer wirklich mitmachen will, schaltet in den Kind-Modus
# (/eltern/kind-modus).
#
# Bewusst eng gefasst: Material erzeugen, recherchieren lassen, einen
# Papierbogen einscannen oder eine Lerneinheit abbrechen sind Vorbereitung
# und bleiben Eltern offen. Sie sagen nichts darueber aus, was das Kind kann.
CHILD_OWN_WORK_SUFFIXES = (
    "/antworten",   # Quiz, Lernrunde und Prüfungssimulation
    "/antwort",     # Emoji-Antwort auf Post von zu Hause
    # "/entwurf" steht bewusst nicht hier: derselbe Zwischenstand traegt beim
    # Bewerten die Urteile der Eltern, und quiz_drafts.py prueft die Rolle je
    # Phase schon selbst. Bindend ist ohnehin erst "/antworten".
    "/zeit",        # gemessene Lernzeit
)
CHILD_OWN_WORK_PREFIXES = (
    "/lernen/adaptiv/",     # der adaptive Dialog ist die Diagnose selbst
    "/lernstand/thema/",    # das Archiv des Kindes
    "/lernstand/arbeit/",
)
#: Die Einstufung ist eine Abfrage — was dort herauskommt, steht danach als
#: Koennen des Kindes in der Planung. Eltern sehen die Seite, antworten aber
#: nicht: sonst plant Karo die Prüfung nach dem Wissen der Erwachsenen.
CHILD_OWN_WORK_PATTERN = re.compile(
    r"^/klassenarbeit/\d+/(?:lernen(?:/|$)|einstufung/\d+$)")


def _eltern_darf_aendern(path: str) -> bool:
    """Darf eine Eltern-Sitzung mit dieser schreibenden Anfrage durch?

    "/freigabe" steht bewusst nicht in der Sperre: das Bestaetigen einer
    Antwort ist Elternarbeit und hat nur im Lernbereich einen Knopf.
    """
    if path.endswith("/freigabe"):
        return True
    if path.endswith(CHILD_OWN_WORK_SUFFIXES):
        return False
    if path.startswith(CHILD_OWN_WORK_PREFIXES):
        return False
    return not CHILD_OWN_WORK_PATTERN.match(path)


#: Obergrenze für einen Request-Rumpf: groß genug für ein volles
#: Material-Paket (ops.paket_max_bytes) samt Formularrahmen, klein genug,
#: dass ein Upload den Speicher nicht aushebelt — der Rumpf wird für die
#: CSRF-Prüfung einmal gelesen.
MAX_BODY_BYTES = config.ops().max_body_bytes


@asynccontextmanager
async def lifespan(app: FastAPI):
    obs_logging.configure(config.ops().log_level)
    if not security.selftest_redaction():
        raise RuntimeError("Schwärzung der Protokolle funktioniert nicht — Abbruch.")
    db.init()
    zurueck = jobs.recover_stuck()
    if zurueck:
        log.info("%s unterbrochene Vorgänge zurückgesetzt", zurueck)
    if config.load_safe().setup_complete:
        jobs.start()
    yield
    jobs.stop()


app = FastAPI(title="Karo", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)

app.include_router(auth.router)
app.include_router(dashboard.router)
app.include_router(lernmaterial.router)
app.include_router(themenblatt.router)
app.include_router(lernzyklus.router)
app.include_router(adaptiv.router)
app.include_router(adaptiv.exam_router)
app.include_router(adaptiv.eltern_router)
app.include_router(eltern.router)
app.include_router(kind.router)
app.include_router(admin.router)
app.include_router(vorbereitung.router)
app.include_router(messung.router)
app.include_router(post.router)
app.include_router(themes.router)
app.include_router(sprache_router)
# „Meine Woche“ verwendet die bestehende Anmeldung; Schema in db.init().
app.include_router(woche.router)
app.include_router(welten.router)


class Gate:
    """Einrichtungsweiche, Anmeldung und CSRF-Abwehr."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        request = Request(scope, receive)
        root = scope.get("root_path", "")
        path = scope.get("path", "")
        if root and path.startswith(root):
            path = path[len(root):] or "/"

        if any(path.startswith(p) for p in PUBLIC_PREFIX):
            return await self.app(scope, receive, send)

        try:
            cfg = config.load()
        except ConfigUnreadable as exc:
            return await self._send(send, scope, HTMLResponse(
                f"<h1>Karo kann nicht starten</h1><p>{exc}</p>", status_code=500))

        authed = bool(request.session.get("auth"))
        oeffentlich = path in PUBLIC_EXACT

        if not cfg.setup_complete:
            if not path.startswith("/setup") and path not in ("/health", "/metrics"):
                return await self._send(send, scope, RedirectResponse(
                    "/setup", HTTP_303_SEE_OTHER))
        else:
            if path.startswith("/setup"):
                oeffentlich = False
            if not oeffentlich and not authed:
                return await self._send(send, scope, RedirectResponse(
                    "/login", HTTP_303_SEE_OTHER))
            if not oeffentlich and authed:
                role = request.session.get("role")
                if role not in VALID_ROLES:
                    request.session.clear()
                    return await self._send(send, scope, RedirectResponse(
                        "/login", HTTP_303_SEE_OTHER))
                if role == "child" and not _kind_erlaubt(
                        path, cfg.antworten_pruefen_kind, cfg.schulblaetter_kind,
                        cfg.klassenarbeit_kind):
                    return await self._send(send, scope, self._kind_gesperrt())
                if (role == "parent" and request.method not in security.SAFE_METHODS
                        and not _eltern_darf_aendern(path)):
                    return await self._send(send, scope, self._eltern_nur_ansehen())

        if authed and not oeffentlich and cfg.setup_complete:
            from .services.learning_scope import exam_resource_on_personal_path
            if exam_resource_on_personal_path(path):
                return await self._send(send, scope, HTMLResponse(
                    '<h1>Nicht in diesem Lernbereich</h1><p>Dieses Material gehört '
                    'zu einer Prüfung und kann hier nicht geöffnet werden.</p>', status_code=404))

        if request.method in security.SAFE_METHODS:
            return await self.app(scope, receive, send)

        if not security.same_origin(request.headers,
                                    request.headers.get("host", "")):
            return await self._send(send, scope, HTMLResponse(
                "<h1>Abgelehnt</h1><p>Diese Anfrage kam von einer fremden "
                "Seite.</p>", status_code=403))

        try:
            angekuendigt = int(request.headers.get("content-length") or 0)
        except ValueError:
            angekuendigt = 0
        if angekuendigt > MAX_BODY_BYTES:
            return await self._send(send, scope, self._zu_gross())

        body = bytearray()
        weiter = True
        while weiter:
            nachricht = await receive()
            if nachricht["type"] == "http.disconnect":
                return await self._send(send, scope, HTMLResponse(
                    "Verbindung abgebrochen.", status_code=400))
            body.extend(nachricht.get("body", b""))
            weiter = nachricht.get("more_body", False)
            if len(body) > MAX_BODY_BYTES:
                return await self._send(send, scope, self._zu_gross())
        body = bytes(body)

        probe = Request(scope, self._replay(body))
        try:
            formular = await probe.form()
            gesendet = formular.get(security.CSRF_FIELD)
        except Exception:
            gesendet = None
        finally:
            try:
                await probe.close()
            except Exception:
                pass

        if not security.csrf_ok(request.session.get("csrf"), gesendet):
            return await self._send(send, scope, HTMLResponse(
                "<h1>Abgelehnt</h1><p>Das Formular ist abgelaufen oder stammt "
                "nicht von dieser Seite.</p>", status_code=403))

        await self.app(scope, self._replay(body), send)

    @staticmethod
    async def _send(send, scope, response) -> None:
        await response(scope, Gate._replay(b""), send)

    @staticmethod
    def _zu_gross() -> HTMLResponse:
        return HTMLResponse(
            "<h1>Zu groß</h1><p>Die gesendeten Daten überschreiten "
            f"{MAX_BODY_BYTES // 1_048_576} MB.</p>", status_code=413)

    @staticmethod
    def _eltern_nur_ansehen() -> HTMLResponse:
        return HTMLResponse(
            "<h1>Nur ansehen</h1><p>Der Lernbereich gehört Ihrem Kind. Sie "
            "können alles sehen, aber nichts darin ändern — sonst stünde im "
            "Lernstand Ihre Arbeit statt seiner.</p><p>Wenn Sie gemeinsam "
            "lernen möchten, schalten Sie die Sitzung im Elternbereich in den "
            "Kind-Modus.</p><p><a href=\"/eltern\">Zurück zum "
            "Elternbereich</a></p>",
            status_code=403)

    @staticmethod
    def _kind_gesperrt() -> HTMLResponse:
        return HTMLResponse(
            "<h1>Das ist ein Eltern-Bereich</h1><p>Bitte einen Erwachsenen "
            "holen oder mit dem Eltern-Passwort neu anmelden.</p>",
            status_code=403)

    @staticmethod
    def _replay(body: bytes):
        gesendet = False
        async def receive():
            nonlocal gesendet
            if not gesendet:
                gesendet = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}
        return receive


app.add_middleware(Gate)
app.add_middleware(
    SessionMiddleware,
    secret_key=config.session_secret().hex(),
    session_cookie="karo_session",
    max_age=config.ops().session_max_age_seconds,
    same_site="strict",
    https_only=config.ops().https_only,
)
class SecurityHeaders:
    """Baseline browser hardening.

    A strict CSP is added by the Meine-Welt renderer because legacy learning
    pages still contain integrations that need a separate CSP migration.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        async def secured(message):
            if message["type"] == "http.response.start":
                existing = {k.lower() for k, _ in message.get("headers", [])}
                headers = list(message.get("headers", []))
                defaults = [
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"permissions-policy",
                     b"geolocation=(), camera=(self), microphone=(self), payment=(), usb=()"),
                ]
                for key, value in defaults:
                    if key not in existing:
                        headers.append((key, value))
                if (config.ops().https_only
                        and b"strict-transport-security" not in existing):
                    headers.append((b"strict-transport-security",
                                    f"max-age={config.ops().hsts_seconds}; "
                                    "includeSubDomains".encode()))
                message["headers"] = headers
            await send(message)
        await self.app(scope, receive, secured)


app.add_middleware(SecurityHeaders)
app.add_middleware(SpracheMiddleware)
# Zuletzt registriert liegt sie aussen: jede Antwort — auch die der
# Gate-Middleware — traegt dann ihre request_id.
app.add_middleware(RequestObservability)
app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")
