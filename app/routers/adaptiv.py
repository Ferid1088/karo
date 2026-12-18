"""Two strictly scoped HTTP journeys using the same checked teaching engine."""
from __future__ import annotations

import json
from urllib.parse import urlencode
from itsdangerous import URLSafeTimedSerializer, BadSignature
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

from .. import config, faecher, topics, db
from ..adaptiv import (erzeugung, lektionen, protokoll,
                      sitzung as zustand, store, unterricht, wiederholung)
from ..services import learning_hub, grade_guidance
from .shared import companion_name, flash, render, zurueck

router = APIRouter(prefix="/lernen/adaptiv", tags=["adaptiv"])
exam_router = APIRouter(prefix="/klassenarbeit/{exam_id}/lernen", tags=["exam-learning"])
eltern_router = APIRouter(prefix="/eltern/lernfortschritt", tags=["adaptiv"])
STAND_LABELS = {"offen": "noch offen", "im_aufbau": "im Aufbau",
                "sicher": "verstanden", "braucht_mensch": "braucht Begleitung"}


def _aus() -> bool:
    return not getattr(config.load_safe(), "adaptive_learning_enabled", False)


def _context(request: Request) -> dict:
    raw = request.path_params.get("exam_id")
    eid = int(raw) if raw is not None and str(raw).isdigit() else None
    if raw is not None and (eid is None or not db.q1(
            f"SELECT id FROM exam WHERE id=? AND deleted_at IS NULL AND purged_at IS NULL"
            f" AND subject IN {faecher.SQL_FAECHER}", eid)):
        raise HTTPException(404, "Diese Klassenarbeit gibt es nicht.")
    return {
        "bereich_exam_id": eid,
        # Die Sitzungsbildschirme teilen sich die Templates beider Bereiche —
        # die Basis kommt von hier, nie aus dem Template selbst.
        "basis": "exam_base.html" if eid else "learning_base.html",
        "sitzung_base": f"/klassenarbeit/{eid}/lernen" if eid else "/lernen/adaptiv",
        "sitzung_zurueck": f"/klassenarbeit/{eid}" if eid else "/lernen",
        "bereich_name": "Prüfungsvorbereitung" if eid else "Meine Themen",
        "show_nav": False, "adult_page": False,
    }


def _pruefungskontext(exam_id: int | None) -> dict | None:
    """Der Terminkontext, den eine Exam-Sitzung mitfuehrt (§29).

    Datum und Tagesbudget reisen in der Sitzung, nicht in der URL — die
    Schritt-Entscheidung soll auch nach dem Resume noch wissen, wieviel
    Zeit dem Kind bleibt.
    """
    if not exam_id:
        return None
    arbeit = db.q1("SELECT exam_date FROM exam WHERE id=?", exam_id)
    if not arbeit or not arbeit["exam_date"]:
        return None
    budget = db.q1("SELECT minutes FROM exam_schedule WHERE exam_id=?",
                   exam_id)
    return {"exam_id": exam_id, "exam_date": arbeit["exam_date"],
            "minuten_tag": budget["minutes"] if budget else None}


def _topic(request: Request, raw: str) -> dict | None:
    ctx = _context(request)
    if not raw:
        if ctx["bereich_exam_id"]:
            raise HTTPException(400, "Wähle ein Prüfungsthema aus deinem Lernplan.")
        return None
    topic = learning_hub.topic_in_scope(int(raw), ctx["bereich_exam_id"]) if raw.isdigit() else None
    if topic is None:
        raise HTTPException(404, "Dieses Thema gehört nicht zu diesem Lernbereich.")
    return topic


def _owns(request: Request, session: dict) -> bool:
    entry = store.eingabe(session.get("eingabe_id")) or {}
    eid = _context(request)["bereich_exam_id"]
    tid = entry.get("topic_id")
    return (bool(learning_hub.topic_in_scope(tid, eid)) if tid else eid is None)


def _zeige(request: Request, sitzung: dict) -> HTMLResponse:
    ctx = _context(request)
    entry = store.eingabe(sitzung["eingabe_id"]) or {}
    concept = store.konzept(sitzung["konzept_id"]) or {}
    warning = _grade_gate(request, concept, entry.get('thema_text') or '', entry.get('topic_id'))
    if warning is not None:
        return warning
    request.session["learning_session:" + ctx["sitzung_base"]] = sitzung["id"]
    screen = unterricht.bildschirm(sitzung)
    steps = {"anker": 1, "diagnose": 1, "vorhersage": 2, "haken": 2,
             "regel": 2, "beispiel": 3, "anders": 2, "transfer": 6,
             "voraussetzung": 5, "voraussetzung_lernen": 5,
             "voraussetzung_zurueck": 5, "voraussetzung_geschafft": 6,
             "wiederholung_waehlen": 6, "geschafft": 6, "begleitung": 5}
    step = steps.get(screen["art"], 5 if sitzung.get("phase") == "INDEPENDENT_TASK" else 4)
    from ..chat import texte as chat_texte
    chat_aktiv = config.load_safe().chat_aktiv
    return render(request, "adaptiv.html", sitzung=sitzung, schirm=screen,
                  bereich_titel=entry.get("thema_text") or concept.get("label", "Dein Thema"),
                  bereich_schritt=step, chat_aktiv=chat_aktiv,
                  chat_fach=faecher.name(concept.get("fach")),
                  chat_beispiele=chat_texte.beispielfragen() if chat_aktiv else [],
                  chat_fehler=chat_texte.laden().get("FEHLER", "") if chat_aktiv else "",
                  chat_max=config.ops().chat_frage_max_zeichen, **ctx)


def _grade_signer():
    return URLSafeTimedSerializer(config.session_secret(), salt='learning-grade-confirmation-v1')


def _grade_gate(request: Request, concept: dict, thema: str, topic_id: int | None):
    ctx = _context(request)
    info = grade_guidance.guidance(concept, ctx['sitzung_base'], topic_id, thema)
    if not info['mismatch'] or info['acknowledged']:
        return None
    # `thema` kann der Titel einer Grundlage sein (Voraussetzung), das Thema
    # selbst heisst dann anders — fuer die Aenderungspruefung zaehlt dessen Name.
    thema_aktuell = _topic(request, str(topic_id or ''))
    token = _grade_signer().dumps(dict(key=info['key'], concept_id=concept['id'],
        topic_id=topic_id, thema=thema, area=ctx['sitzung_base'], csrf=request.session.get('csrf'),
        topic_label=(thema_aktuell or {}).get('label')))
    return render(request, 'learning_grade_warning.html', guidance=info, confirmation=token, **ctx)


@router.post('/klasse-bestaetigen', response_class=HTMLResponse)
@exam_router.post('/klasse-bestaetigen', response_class=HTMLResponse)
def klasse_bestaetigen(request: Request, confirmation: str = Form('')):
    ctx = _context(request)
    if _aus():
        return _auswahl(request)
    try:
        proof = _grade_signer().loads(confirmation, max_age=config.ops().hinweis_max_age_seconds)
    except BadSignature:
        raise HTTPException(400, 'Der Hinweis ist abgelaufen. Bitte öffne dein Thema erneut.')
    if proof.get('area') != ctx['sitzung_base'] or proof.get('csrf') != request.session.get('csrf'):
        raise HTTPException(403, 'Diese Bestätigung gehört nicht zu diesem Lernbereich.')
    topic = _topic(request, str(proof.get('topic_id') or ''))
    concept = store.konzept(proof['concept_id'])
    if not concept or not concept.get('aktiv') or not concept.get('geprueft_am'):
        raise HTTPException(409, 'Die Lernreihe muss erneut geprüft werden.')
    if topic and (topic['label'] != proof.get('topic_label', proof['thema'])
                  or topic['subject'] != concept['fach']):
        raise HTTPException(409, 'Das Thema wurde geändert. Bitte öffne es erneut.')
    info = grade_guidance.guidance(concept, ctx['sitzung_base'], (topic or {}).get('id'), proof['thema'])
    if proof['key'] != info['key']:
        return _grade_gate(request, concept, proof['thema'], (topic or {}).get('id')) or zurueck(ctx['sitzung_zurueck'])
    grade_guidance.acknowledge(info)
    previous = store.letzte_fuer_thema((topic or {}).get('id'), concept['id'])
    return _zeige(request, previous or unterricht.starte(
        concept['id'], proof['thema'], (topic or {}).get('id'),
        pruefung=_pruefungskontext(ctx['bereich_exam_id'])))


def _laufende(request: Request) -> dict | None:
    ctx = _context(request)
    selected = request.query_params.get("sitzung") or request.session.get("learning_session:" + ctx["sitzung_base"])
    if selected:
        session = store.sitzung(int(selected)) if str(selected).isdigit() else None
        if session and _owns(request, session):
            return session
        if request.query_params.get("sitzung"):
            raise HTTPException(404, "Diese Lernrunde gehört nicht zu diesem Lernbereich.")
    # Resume after login, scoped in SQL; never resume the other area's last
    # session. ESCALATED zaehlt als offen: das Thema bleibt auffindbar, Karo
    # setzt am Begleit-Schirm fort statt vorne zu beginnen.
    eid = ctx["bereich_exam_id"]
    if eid:
        row = db.q1("""SELECT s.id FROM lern_sitzung s JOIN lern_eingabe i ON i.id=s.eingabe_id
            JOIN exam_topic x ON x.topic_id=i.topic_id WHERE x.exam_id=?
            AND s.zustand != 'MASTERED' ORDER BY s.id DESC LIMIT 1""", eid)
    else:
        row = db.q1("""SELECT s.id FROM lern_sitzung s JOIN lern_eingabe i ON i.id=s.eingabe_id
            LEFT JOIN topic t ON t.id=i.topic_id WHERE (i.topic_id IS NULL OR
            (t.learning_visible=1 AND NOT EXISTS(SELECT 1 FROM exam_topic x WHERE x.topic_id=t.id)))
            AND s.zustand != 'MASTERED' ORDER BY s.id DESC LIMIT 1""")
    session = store.sitzung(row["id"]) if row else None
    return session if session and _owns(request, session) else None


def _fach(request: Request, topic: dict | None, wert: str = "") -> str:
    """Das Fach eines Lernwegs: das des Themas, sonst das aktive."""
    from .shared import aktives_fach
    return aktives_fach(request, (topic or {}).get("subject") or wert)


def _auswahl(request: Request, thema: str = "", nichts_gefunden: bool = False, fach: str = ""):
    ctx = _context(request)
    if ctx["bereich_exam_id"] or _aus():
        return render(request, "learning_unavailable.html", thema=thema,
                      disabled=_aus(), **ctx)
    fach = _fach(request, None, fach)
    # Vorschläge nur aus dem aktiven Fach — nie die Bruchlektion im Reiter Englisch.
    suggestions = (lektionen.empfehlungen(thema, fach) if nichts_gefunden
                   else lektionen.verfuegbar(fach))
    return render(request, "adaptiv_auswahl.html", lektionen=suggestions, thema=thema,
                  nichts_gefunden=nichts_gefunden, fach=fach, **ctx)


def _wartet(request: Request, thema: str, topic_id: int | None = None, fach: str = ""):
    ctx = _context(request)
    query = urlencode({"thema": thema, "topic_id": topic_id or "", "fach": fach})
    return render(request, "adaptiv_wartet.html", thema=thema, topic_id=topic_id,
                  status_url=ctx["sitzung_base"] + "/status?" + query,
                  resume_url=ctx["sitzung_base"] + "/wartet?" + query, **ctx)


@router.get("", response_class=HTMLResponse)
@exam_router.get("", response_class=HTMLResponse)
def start(request: Request):
    if _aus():
        return zurueck(_context(request)["sitzung_zurueck"])
    active = _laufende(request)
    return _zeige(request, active) if active else _auswahl(request)


@router.post("/start", response_class=HTMLResponse)
@exam_router.post("/start", response_class=HTMLResponse)
def start_thema(request: Request, thema: str = Form(""),
                topic_id: str = Form(""), posted_exam_id: str = Form("", alias="exam_id"),
                fach: str = Form("")):
    ctx = _context(request)
    # A posted exam_id must never turn a personal URL into an exam journey.
    if posted_exam_id and str(ctx["bereich_exam_id"]) != str(posted_exam_id):
        raise HTTPException(404, "Bitte öffne den Lernplan deiner Klassenarbeit.")
    topic = _topic(request, str(topic_id))
    if _aus():
        return _auswahl(request, thema=(topic or {}).get("label", thema))
    if topic:
        thema = topic["label"]
    if not thema.strip() or len(thema) > 200:
        return _auswahl(request)
    fach, grade = _fach(request, topic, fach), config.load_safe().learner_grade
    if topic is None:
        # Freier Text: gehört er zum aktiven Fach? Sonst SUBJECT_MISMATCH.
        from .. import faecher
        try:
            faecher.pruefe(thema, fach)
        except faecher.SubjectMismatch as exc:
            flash(request, str(exc), "warn")
            return zurueck(f"/lernen/{fach}")
    tid = (topic or {}).get("id")
    previous = store.offene_fuer_thema(tid) if tid else None
    if previous:
        return _zeige(request, previous)
    lesson = lektionen.fuer_thema(thema, fach)
    if lesson is None:
        from ..adaptiv import curriculum_dienst
        cfg = config.load_safe()
        if curriculum_dienst.configured(cfg) or getattr(cfg, "llm_error_creation_enabled", False):
            erzeugung.anfordern(thema, fach=fach, klasse=grade)
            return _wartet(request, thema, tid, fach)
        return _auswahl(request, thema=thema, nichts_gefunden=True, fach=fach)
    previous = store.letzte_fuer_thema(tid, lesson['konzept_id'])
    if previous:
        return _zeige(request, previous)
    warning = _grade_gate(request, store.konzept(lesson['konzept_id']), thema, tid)
    if warning is not None:
        return warning
    return _zeige(request, unterricht.starte(
        lesson["konzept_id"], thema, tid,
        pruefung=_pruefungskontext(ctx['bereich_exam_id'])))


@router.get("/status")
@exam_router.get("/status")
def erzeugung_status(request: Request, thema: str = "", topic_id: str = "", fach: str = ""):
    topic = _topic(request, topic_id)
    if _aus():
        return {"fertig": False, "laeuft": False}
    thema = (topic or {}).get("label", thema)
    fach, grade = _fach(request, topic, fach), config.load_safe().learner_grade
    return {"fertig": lektionen.fuer_thema(thema, fach) is not None,
            "laeuft": erzeugung.laeuft(thema, fach=fach, klasse=grade), "thema": thema}


@router.get("/wartet", response_class=HTMLResponse)
@exam_router.get("/wartet", response_class=HTMLResponse)
def wartet(request: Request, thema: str = "", topic_id: str = "", fach: str = ""):
    topic = _topic(request, topic_id)
    if _aus():
        return _auswahl(request)
    thema = (topic or {}).get("label", thema)
    fach = _fach(request, topic, fach)
    lesson = lektionen.fuer_thema(thema, fach)
    if lesson:
        return start_thema(request, thema=thema, topic_id=topic_id, posted_exam_id="", fach=fach)
    return _wartet(request, thema, (topic or {}).get("id"), fach)


@router.post("/neu", response_class=HTMLResponse)
@exam_router.post("/neu", response_class=HTMLResponse)
def neu(request: Request):
    if _aus():
        return _auswahl(request)
    active = _laufende(request)
    if not active:
        return _auswahl(request)
    if active["zustand"] not in zustand.ENDZUSTAENDE:
        return _zeige(request, active)
    entry = store.eingabe(active["eingabe_id"]) or {}
    warning = _grade_gate(request, store.konzept(active['konzept_id']),
                          entry.get('thema_text') or '', entry.get('topic_id'))
    if warning is not None:
        return warning
    return _zeige(request, unterricht.starte(
        active["konzept_id"], entry.get("thema_text", ""),
        entry.get("topic_id"),
        pruefung=_pruefungskontext(ctx['bereich_exam_id'])))


# Welche Aktion ein Bildschirm jeweils hergibt. Alles andere ist ein
# veraltetes Formular und wird nur neu gerendert, nie ausgewertet.
ERWARTETE_BILDSCHIRME = {"anker": {"anker"}, "diagnose": {"diagnose", "klaerung"},
                       "vorhersage": {"vorhersage"},
                       "transfer": {"transfer", "klaerung"},
                       "aufgabe": {"aufgabe", "klaerung"}, "tipp": {"aufgabe"},
                       "wiederholung": {"wiederholung_waehlen"},
                       "voraussetzung": {"voraussetzung"},
                       "voraussetzung_lernen": {"voraussetzung_lernen"},
                       "voraussetzung_weiter": {"voraussetzung_zurueck",
                                               "voraussetzung_geschafft"},
                       "fortsetzen": {"begleitung", "inhalt_fehlt",
                                      "unbekannt"},
                       "pause": {"begleitung", "inhalt_fehlt", "unbekannt"},
                       "hilfe": {"begleitung", "inhalt_fehlt", "unbekannt"},
                       "weiter": {"haken", "regel", "beispiel", "anders"}}


def _answer(request: Request, action: str, answer="", kennung=""):
    if _aus():
        return _auswahl(request)
    active = _laufende(request)
    if active is None:
        return zurueck(_context(request)["sitzung_base"])
    entry = store.eingabe(active['eingabe_id']) or {}
    warning = _grade_gate(request, store.konzept(active['konzept_id']),
                          entry.get('thema_text') or '', entry.get('topic_id'))
    if warning is not None:
        return warning
    screen = unterricht.bildschirm(active)
    # Stale forms cannot skip phases or award additional successes.
    if screen["art"] not in ERWARTETE_BILDSCHIRME[action]:
        return _zeige(request, active)
    # Auch ein noch passender Bildschirm kann inzwischen eine andere Aufgabe
    # zeigen (Doppelklick, Browser-Zurück, zweiter Tab): geführte und
    # selbstständige Aufgabe teilen sich denselben Bildschirm. Die Antwort
    # gehört zur abgeschickten Aufgabe oder zu keiner — nicht zur nächsten.
    if kennung and screen.get("kennung") and kennung != screen["kennung"]:
        return _zeige(request, active)
    if action == "wiederholung":
        if answer not in [str(n) for n in wiederholung.ABSTAENDE]:
            return _zeige(request, active)
        result = unterricht.wiederholung_gewaehlt(active, int(answer))
    elif action == "voraussetzung_lernen":
        result = unterricht.voraussetzung_lernen_starten(active)
    elif action == "voraussetzung_weiter":
        result = (unterricht.voraussetzung_weiter_zum_thema(active)
                  if screen["art"] == "voraussetzung_geschafft"
                  else unterricht.zurueck_von_voraussetzung(active))
    elif action == "fortsetzen":
        result = unterricht.fortsetzen(active)
    elif action == "pause":
        # Pause ist eine Wahl des Kindes: die Sitzung bleibt offen, der
        # Einstiegspunkt bleibt markiert — das Resume setzt genau hier an.
        store.ereignis_schreiben(active["id"], "Pause gewaehlt",
                                 nutzdaten={"art": answer or "kurz"})
        flash(request, "Dein Platz bleibt frei — wir machen später genau "
                       "hier weiter.", "ok")
        return zurueck(_context(request)["sitzung_zurueck"])
    elif action == "hilfe":
        store.ereignis_schreiben(active["id"], "Zusatzhilfe gewaehlt")
        daten = dict(active.get("daten") or {})
        daten["eltern_gerufen"] = True
        store.sitzung_aktualisieren(active["id"], daten=daten)
        result = store.sitzung(active["id"])
    elif action == "weiter":
        result = (unterricht.weiter_nach_adaptation(active)
                  if active["phase"] == zustand.ADAPTATION else unterricht.weiter(active))
    elif action == "tipp":
        result = unterricht.tipp(active)
    else:
        result = getattr(unterricht, action + "_beantwortet")(active, answer)
    return _zeige(request, result)


@router.post("/anker")
@exam_router.post("/anker")
def anker(request: Request, antwort: str = Form(""), kennung: str = Form("")):
    return _answer(request, "anker", antwort, kennung)


@router.post("/diagnose")
@exam_router.post("/diagnose")
def diagnose(request: Request, antwort: str = Form(""), kennung: str = Form("")):
    return _answer(request, "diagnose", antwort, kennung)


@router.post("/weiter")
@exam_router.post("/weiter")
def weiter(request: Request, kennung: str = Form("")):
    return _answer(request, "weiter", kennung=kennung)


@router.post("/aufgabe")
@exam_router.post("/aufgabe")
def aufgabe(request: Request, antwort: str = Form(""), kennung: str = Form("")):
    return _answer(request, "aufgabe", antwort, kennung)


@router.post("/vorhersage")
@exam_router.post("/vorhersage")
def vorhersage(request: Request, antwort: str = Form(""), kennung: str = Form("")):
    return _answer(request, "vorhersage", antwort, kennung)


@router.post("/transfer")
@exam_router.post("/transfer")
def transfer(request: Request, antwort: str = Form(""), kennung: str = Form("")):
    return _answer(request, "transfer", antwort, kennung)


@router.post("/tipp")
@exam_router.post("/tipp")
def tipp(request: Request, kennung: str = Form("")):
    return _answer(request, "tipp", kennung=kennung)


@router.post("/wiederholung")
@exam_router.post("/wiederholung")
def wiederholung_waehlen(request: Request, tage: str = Form(""),
                          kennung: str = Form("")):
    """Das Kind waehlt, wann es das noch einmal anschaut (Schritt 4a)."""
    return _answer(request, "wiederholung", tage, kennung)


@router.post("/voraussetzung")
@exam_router.post("/voraussetzung")
def voraussetzung_antworten(request: Request,
                            antwort: list[str] = Form(default=[]),
                            kennung: str = Form("")):
    """Die kurze Diagnose zur Grundlage — jede Aufgabe eine Antwort (Z3)."""
    return _answer(request, "voraussetzung", antwort, kennung)


@router.post("/fortsetzen")
@exam_router.post("/fortsetzen")
def fortsetzen(request: Request, kennung: str = Form("")):
    """„Mit Karo weitermachen" — die Begleitung geht weiter, nie von vorn."""
    return _answer(request, "fortsetzen", kennung=kennung)


@router.post("/pause")
@exam_router.post("/pause")
def pause(request: Request, wert: str = Form(""), kennung: str = Form("")):
    """Kurze Pause oder „das reicht fuer heute" — beides laesst die Sitzung
    offen und fortsetzbar."""
    return _answer(request, "pause", wert, kennung)


@router.post("/hilfe")
@exam_router.post("/hilfe")
def hilfe_holen(request: Request, kennung: str = Form("")):
    """Zusaetzliche menschliche Hilfe markieren — der Lernweg bleibt offen."""
    return _answer(request, "hilfe", kennung=kennung)


@router.post("/voraussetzung/lernen")
@exam_router.post("/voraussetzung/lernen")
def voraussetzung_lernen(request: Request, kennung: str = Form("")):
    """Die Grundlage sitzt nicht: erst sie lernen, dann zurueck (Z3)."""
    return _answer(request, "voraussetzung_lernen", kennung=kennung)


@router.post("/voraussetzung/weiter")
@exam_router.post("/voraussetzung/weiter")
def voraussetzung_weiter(request: Request, kennung: str = Form("")):
    """Geschaffte Grundlage: zurueck an die Stelle, an der es hakte (Z3)."""
    return _answer(request, "voraussetzung_weiter", kennung=kennung)


def _wiederholung_eintrag(wid: int) -> dict | None:
    eintrag = wiederholung.eintrag(wid)
    if eintrag is None:
        raise HTTPException(404, "Diese Wiederholung gibt es nicht.")
    return eintrag


@router.get("/wiederholung/{wid}", response_class=HTMLResponse)
def wiederholung_check(request: Request, wid: int):
    """Der kurze Check am faelligen Tag (Schritt 4a)."""
    if _aus():
        return zurueck("/")
    eintrag = _wiederholung_eintrag(wid)
    if eintrag["status"] != wiederholung.OFFEN:
        return zurueck("/")
    eintrag = wiederholung.check_beginnen(wid)
    return render(request, "adaptiv_wiederholung.html", eintrag=eintrag,
                  konzept=store.konzept(eintrag["konzept_id"]) or {},
                  schirm={"art": "check",
                          "aufgaben": eintrag["ergebnis"].get("aufgaben", [])},
                  **_context(request))


@router.post("/wiederholung/{wid}", response_class=HTMLResponse)
def wiederholung_pruefen(request: Request, wid: int,
                         antwort: list[str] = Form(default=[])):
    """Die Antworten des Checks auswerten.

    Bestanden festigt das Konzept. Nicht bestanden ist kein Minus: kurze
    Auffrischung, dann waehlt das Kind wieder seinen Tag.
    """
    if _aus():
        return zurueck("/")
    eintrag = _wiederholung_eintrag(wid)
    if eintrag["status"] != wiederholung.OFFEN:
        return zurueck("/")
    aufgaben = (eintrag["ergebnis"].get("aufgaben")
                or wiederholung.check_aufgaben(wid))
    ergebnis = wiederholung.auswerten(aufgaben, antwort)
    eintrag = wiederholung.abschliessen(
        wid, bestanden_=ergebnis["bestanden"],
        ergebnis_daten={"richtig": ergebnis["richtig"],
                        "gesamt": ergebnis["gesamt"],
                        "antworten": ergebnis["aufgaben"]})
    if ergebnis["bestanden"]:
        schirm = {"art": "gefestigt", "richtig": ergebnis["richtig"],
                  "gesamt": ergebnis["gesamt"]}
    else:
        schirm = {"art": "auffrischung", "ergebnis": ergebnis,
                  "auffrischung": wiederholung.auffrischung(
                      eintrag["konzept_id"], child_key=eintrag["child_key"]),
                  "auswahl": wiederholung.auswahl(eintrag["konzept_id"])}
    return render(request, "adaptiv_wiederholung.html", eintrag=eintrag,
                  konzept=store.konzept(eintrag["konzept_id"]) or {},
                  schirm=schirm, **_context(request))


@router.post("/wiederholung/{wid}/auffrischung", response_class=HTMLResponse)
def wiederholung_auffrischung(request: Request, wid: int,
                              antwort: str = Form("")):
    """Die gefuehrte Aufgabe der Auffrischung — danach waehlt das Kind neu."""
    if _aus():
        return zurueck("/")
    eintrag = _wiederholung_eintrag(wid)
    if eintrag["status"] != wiederholung.NICHT_BESTANDEN:
        return zurueck("/")
    auffrischung = wiederholung.auffrischung(eintrag["konzept_id"],
                                             child_key=eintrag["child_key"])
    aufgabe = auffrischung.get("aufgabe") or {}
    schirm = {"art": "neuer_termin", "hat_aufgabe": bool(aufgabe),
              "aufgabe_richtig": (unterricht.ist_richtig(
                  antwort, aufgabe.get("loesung", ""),
                  aufgabe.get("antwort_art")) if aufgabe else None),
              "aufgabe_loesung": aufgabe.get("loesung", ""),
              "auswahl": wiederholung.auswahl(eintrag["konzept_id"])}
    return render(request, "adaptiv_wiederholung.html", eintrag=eintrag,
                  konzept=store.konzept(eintrag["konzept_id"]) or {},
                  schirm=schirm, **_context(request))


@router.post("/wiederholung/{wid}/termin")
def wiederholung_termin(request: Request, wid: int, tage: str = Form("")):
    """Nach der Auffrischung waehlt das Kind wieder zwei bis fuenf Tage."""
    if _aus():
        return zurueck("/")
    eintrag = _wiederholung_eintrag(wid)
    # Nur die nicht bestandene Wiederholung braucht einen neuen Termin —
    # ein veraltetes Formular plant fuer eine geschaffte sonst nach.
    if eintrag["status"] != wiederholung.NICHT_BESTANDEN:
        return zurueck("/")
    if tage in [str(n) for n in wiederholung.ABSTAENDE]:
        wiederholung.planen(eintrag["konzept_id"], int(tage),
                            child_key=eintrag["child_key"])
        flash(request, "Der Termin steht in deinem Tag.")
    return zurueck("/")


@router.post("/frage")
@exam_router.post("/frage")
def kinder_chat(request: Request, frage: str = Form(""), verlauf: str = Form(""),
                bildschirm: str = Form("")):
    """„Ich habe eine andere Frage“: der Chat der Lernseite.

    Fach, Klasse und Thema stammen aus der laufenden Lernrunde — das Kind kann
    sie nicht ändern. Antwort immer als JSON, auch bei Fehlern: die Seite zeigt
    dann einen freundlichen Text und bleibt benutzbar.
    """
    from ..chat import kinderchat, kontext, texte
    if not config.load_safe().chat_aktiv:
        return JSONResponse({"art": "fehler", "text": texte.laden().get("FEHLER", "")})
    sitzung = _laufende(request)
    if sitzung is None:
        raise HTTPException(404, "Es läuft gerade keine Lernrunde.")
    konzept = store.konzept(sitzung["konzept_id"]) or {}
    eingabe = store.eingabe(sitzung.get("eingabe_id")) or {}
    try:
        gespraech = json.loads(verlauf) if verlauf else []
    except ValueError:
        gespraech = []
    cfg = config.load_safe()
    antwort = kinderchat.frage_beantworten(
        frage, klasse=config.load_safe().learner_grade,
        fach=faecher.name(konzept.get("fach")), fach_schluessel=konzept.get("fach") or "",
        thema=eingabe.get("thema_text") or konzept.get("label") or "dein Thema",
        verlauf=gespraech, begleiter=companion_name(request),
        kontext=kontext.zusammenfassung(
            sitzung_id=sitzung["id"], exam_id=_context(request)["bereich_exam_id"],
            bildschirm=bildschirm, learner_name=cfg.learner_name))
    return antwort.als_dict()


@router.post("/puls")
@exam_router.post("/puls")
def puls(request: Request):
    """Die Lernseite meldet eine Eingabe — Tippen, Auswaehlen, Tipp oeffnen.

    Leichtgewichtig mit Absicht: kein Rendern, kein Bildschirm, nur die Uhr.
    Bleibt die Meldung aus, weil die Seite im Hintergrund liegt oder niemand
    davor sitzt, steht die Uhr nach `adaptiv_pause_sekunden` von selbst
    (Schritt 4a). Ohne laufende Sitzung passiert gar nichts.
    """
    active = _laufende(request)
    if active is None:
        return {"aktiv": 0}
    return {"aktiv": protokoll.puls(active["id"])}


@eltern_router.get("", response_class=HTMLResponse)
def eltern_lernfortschritt(request: Request):
    if _aus():
        return zurueck("/eltern")
    from ..services import exam_effort
    entries = store.fortschritt_uebersicht()
    return render(request, "adaptiv_eltern.html", eintraege=entries,
                  nachher=[e for e in entries if e.get("braucht_mensch")],
                  vorbereitung=exam_effort.vorbereitung_uebersicht(),
                  budget=exam_effort.budget_stand(),
                  stand_labels=STAND_LABELS)
