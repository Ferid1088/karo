"""Was der Chat über die laufende Lernrunde weiß.

Das Kind soll über seine eigenen Aufgaben sprechen können („Warum war das
falsch?“). Dazu bekommt das Modell eine **kurze Zusammenfassung**:

* die Lernrunde: Thema, bisher beantwortete Aufgaben mit der Antwort des
  Kindes und richtig/falsch, die Aufgabe auf dem Bildschirm,
* bei einer Klassenarbeit: Fach, Datum, Themen, Einschätzung und die nächsten
  Tage des Lernplans.

Bewusst **nicht** enthalten: die Musterlösung (`loesung`) — Lösungen gibt der
Chat nie aus (Regel 5 im Prompt). Alles geht geschwärzt (`pii.scrub`) und
gekürzt an das Modell; Namen des Kindes kommen nicht vor.
"""
from __future__ import annotations

import datetime as dt
import json

from .. import db, pii
from ..prompttexte import p as _p

_D = "kinder_chat_kontext.md"

_MAX_AUFGABEN = 8
_MAX_ZEICHEN = 160


def _kurz(text, n: int = _MAX_ZEICHEN) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n - 1] + "…"


def _urteil(zeile) -> str:
    if zeile["richtig"] is None:
        return _p(_D, "URTEIL_BEWERTET", urteil=_kurz(zeile["urteil"], 60)) if zeile["urteil"] else _p(_D, "URTEIL_OFFEN")
    return _p(_D, "URTEIL_RICHTIG") if zeile["richtig"] else _p(_D, "URTEIL_FALSCH")


def lernrunde(sitzung_id: int | None) -> list[str]:
    if not sitzung_id:
        return []
    zeilen = db.q(
        """SELECT a.richtig, a.antwort, a.urteil, a.missverstaendnis, a.rolle, t.frage
             FROM lern_antwort a LEFT JOIN lern_aufgabe t ON t.id = a.aufgabe_id
            WHERE a.sitzung_id = ?
            ORDER BY a.id DESC LIMIT ?""", sitzung_id, _MAX_AUFGABEN)
    if not zeilen:
        return [_p(_D, "KEINE_AUFGABE")]
    aus = [_p(_D, "AUFGABEN_KOPF")]
    for z in zeilen:
        frage = _kurz(z["frage"]) or _p(_D, "OHNE_TEXT")
        zeile = _p(_D, "AUFGABE_ZEILE", frage=frage, antwort=_kurz(z['antwort'], 80) or _p(_D, "KEINE_ANTWORT"), urteil=_urteil(z))
        if z["missverstaendnis"]:
            zeile += _p(_D, "MISSVERSTAENDNIS", text=_kurz(z['missverstaendnis'], 100))
        aus.append(zeile)
    return aus


def klassenarbeit(exam_id: int | None, heute: dt.date | None = None) -> list[str]:
    if not exam_id:
        return []
    e = db.q1("SELECT subject, exam_date, titel, themen FROM exam WHERE id=?", exam_id)
    if not e:
        return []
    heute = heute or dt.date.today()
    aus = [_p(_D, "KLASSENARBEIT", titel=_kurz(e['titel'], 80) or _p(_D, "KLASSENARBEIT_NAME"), datum=e['exam_date'])]
    try:
        tage = (dt.date.fromisoformat(e["exam_date"]) - heute).days
        if tage >= 0:
            aus[0] += _p(_D, "NOCH_TAGE", tage=tage)
    except ValueError:
        pass
    themen = db.q("""SELECT t.label FROM exam_topic x JOIN topic t ON t.id = x.topic_id
                      WHERE x.exam_id = ? ORDER BY x.position""", exam_id)
    if themen:
        aus.append(_p(_D, "THEMEN", liste="; ".join(_kurz(t["label"], 60) for t in themen[:12])))
    plan = db.q1("SELECT einschaetzung, tagesplan FROM exam_plan WHERE exam_id=? AND state='bereit'", exam_id)
    if plan:
        if plan["einschaetzung"]:
            aus.append(_p(_D, "EINSCHAETZUNG", text=_kurz(plan["einschaetzung"], 300)))
        try:
            liste = json.loads(plan["tagesplan"] or "[]")
        except ValueError:
            liste = []
        kommende = [t for t in liste if str(t.get("tag") or "") >= heute.isoformat()][:5]
        if kommende:
            aus.append(_p(_D, "PLAN_KOPF"))
            aus += [_p(_D, "PLAN_ZEILE", tag=t.get('tag'), inhalt=_kurz(t.get('inhalt'), 120), minuten=t.get('minuten', '?'))
                    for t in kommende]
    return aus


def zusammenfassung(*, sitzung_id: int | None, exam_id: int | None,
                    bildschirm: str = "", learner_name: str = "") -> str:
    """Der Kontextblock für den Prompt — leer, wenn es nichts zu sagen gibt."""
    teile = klassenarbeit(exam_id) + lernrunde(sitzung_id)
    bildschirm = _kurz(bildschirm, 500)
    if bildschirm:
        teile.append(_p(_D, "BILDSCHIRM", text=bildschirm))
    return pii.scrub("\n".join(teile), learner_name)
