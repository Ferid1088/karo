"""Prompts und Antwortschemata.

Zwei Regeln gelten fuer jeden Prompt in dieser Datei:

  1. Kein Name, keine Schule, kein Geburtsdatum, keine Lehrkraft. Das Modell
     erfaehrt nur Klassenstufe, Fach und Thema. Die Zuordnung zu einer Person
     existiert ausschliesslich in der lokalen Datenbank.
  2. Jede Ausgabe hat ein geschlossenes Schema. Freitextfelder sind erlaubt,
     Freitext-Kategorien nicht.
"""

from __future__ import annotations

import datetime as _dt
import json

from . import config
from .domain import ErrorType, Flag, Stufe
from karo_contract.faecher import FAECHER as _FAECHER
from .prompttexte import p as _p

ERROR_ENUM = [e.value for e in ErrorType]
FLAG_ENUM = [f.value for f in Flag]

def __getattr__(name: str):
    """`prompts.SYSTEM` und `prompts.WELTEN_SYSTEM` werden bei jedem Zugriff aus der
    Prompt-Datei gelesen — eine geänderte Fassung gilt ohne Neustart."""
    if name in ("SYSTEM", "WELTEN_SYSTEM"):
        return _p("prompts.md", name)
    raise AttributeError(name)


# ==========================================================================
# 1. Blatt lesen und in die Wissensbasis zerlegen
# ==========================================================================

KB_SCHEMA = {
    "type": "object",
    "properties": {
        "fach": {
            "type": "string", "enum": list(_FAECHER) + ["andere"],
            "description": "Zu welchem Schulfach das Blatt tatsächlich gehört — "
                           "unabhängig vom angegebenen Fach",
        },
        "lesbarkeit": {"type": "string", "enum": ["gut", "teilweise", "schlecht"]},
        "dokumenttyp": {
            "type": "string",
            "enum": ["AB", "HA", "Test", "KA", "Buch", "Loesung", "unklar"],
        },
        "themen": {
            "type": "array", "maxItems": 12,
            "description": "Welche Themen auf diesem Blatt vorkommen, kurz benannt",
            "items": {"type": "string"},
        },
        "abschnitte": {
            "type": "array", "maxItems": 40,
            "items": {
                "type": "object",
                "properties": {
                    "position": {"type": "integer"},
                    "art": {
                        "type": "string",
                        "enum": ["erklaerung", "regel", "beispiel", "aufgabe",
                                 "loesung"],
                    },
                    "titel": {"type": ["string", "null"]},
                    "text": {
                        "type": "string",
                        "description": "Der Inhalt, wörtlich übernommen und "
                                       "auf Fließtext normalisiert",
                    },
                    "thema": {"type": ["string", "null"]},
                    "sicher_gelesen": {"type": "boolean"},
                },
                "required": ["position", "art", "titel", "text", "thema",
                             "sicher_gelesen"],
            },
        },
    },
    "required": ["lesbarkeit", "dokumenttyp", "themen", "abschnitte"],
}


def kb_prompt(grade: int, subject: str, themenname: str | None = None) -> str:
    rahmen = ""
    if themenname:
        rahmen = '\n\n' + _p("prompts.md", "KB_PROMPT_RAHMEN", themenname=themenname)

    return _p("prompts.md", "KB_PROMPT", subject=subject, grade=grade, rahmen=rahmen)


# ==========================================================================
# 2. Themen vorschlagen
# ==========================================================================

TOPIC_SCHEMA = {
    "type": "object",
    "properties": {
        "themen": {
            "type": "array", "maxItems": 25,
            "items": {
                "type": "object",
                "properties": {
                    "code": {
                        "type": "string",
                        "description": "Kurzcode in GROSSBUCHSTABEN mit Punkten, "
                                       "z. B. BR.ADD.UNGLEICH",
                    },
                    "fach": {
                        "type": "string",
                        "enum": list(_FAECHER) + ["andere"],
                        "description": "Schulfach dieses Themas",
                    },
                    "label": {
                        "type": "string",
                        "description": "Wie es im Unterricht heißt, kurz",
                    },
                    "beschreibung": {
                        "type": "string",
                        "description": "Ein Satz: was das Kind können muss",
                    },
                    "reihenfolge": {
                        "type": "integer",
                        "description": "Didaktische Reihenfolge, 1 = zuerst lernen",
                    },
                },
                "required": ["code", "label", "beschreibung", "reihenfolge"],
            },
        }
    },
    "required": ["themen"],
}


def topic_prompt(grade: int, subject: str, quellen: list[dict],
                 vorhanden: list[dict], themenname: str | None = None) -> str:
    text = "\n\n".join(
        f"[{q['art']}] {q.get('titel') or ''}\n{q['text'][:600]}" for q in quellen)
    bekannt = "\n".join(f"  {t['code']} — {t['label']}" for t in vorhanden) \
        or "  (noch keine)"
    rahmen = ""
    if themenname:
        rahmen = '\n\n' + _p("prompts.md", "TOPIC_PROMPT_RAHMEN", themenname=themenname)

    return _p("prompts.md", "TOPIC_PROMPT", subject=subject, grade=grade, bekannt=bekannt, text=text, rahmen=rahmen)


# ==========================================================================
# 3. Fragen für die Evaluation
# ==========================================================================

QUIZ_SCHEMA = {
    "type": "object",
    "properties": {
        "hinweis": {
            "type": "string",
            "description": "Ein Satz an das Kind, was jetzt kommt. Ohne Lösungen.",
        },
        "fragen": {
            "type": "array", "minItems": 3, "maxItems": 8,
            "items": {
                "type": "object",
                "properties": {
                    "position": {"type": "integer"},
                    "frage": {"type": "string"},
                    "erwartet": {
                        "type": "string",
                        "description": "Die richtige Antwort — nur für die "
                                       "Lernbegleitung, nie für das Kind",
                    },
                    "stufe": {"type": "string",
                              "enum": ["leicht", "mittel", "schwer"]},
                },
                "required": ["position", "frage", "erwartet", "stufe"],
            },
        },
    },
    "required": ["hinweis", "fragen"],
}


def quiz_prompt(grade: int, subject: str, thema: str, beschreibung: str,
                quellen: list[dict], anlass: str, anzahl: int = 5,
                bekannte_fehler: str | None = None) -> str:
    material = "\n\n".join(
        f"[{q['art']}] {q['text'][:500]}" for q in quellen) or "(kein Material)"
    fokus = ""
    if anlass == "lernrunde":
        fokus = (_p("prompts.md", "QUIZ_PROMPT_FOKUS"))
    elif bekannte_fehler:
        fokus = (f"Aus früheren Versuchen ist bekannt: {bekannte_fehler}. "
                 "Baue eine Frage ein, die genau das prüft.")
    return _p("prompts.md", "QUIZ_PROMPT", subject=subject, grade=grade, thema=thema, beschreibung=beschreibung, material=material, fokus=fokus, anzahl=anzahl)


# ==========================================================================
# 4. Antworten auswerten
# ==========================================================================

CHECK_SCHEMA = {
    "type": "object",
    "properties": {
        "ergebnisse": {
            "type": "array", "maxItems": 40,
            "items": {
                "type": "object",
                "properties": {
                    "position": {"type": "integer"},
                    "richtig": {"type": "boolean"},
                    "fehlertyp": {"type": ["string", "null"],
                                  "enum": ERROR_ENUM + [None]},
                    "begruendung": {
                        "type": "string",
                        "description": "Ein bis zwei Sätze an die "
                                       "Lernbegleitung, ohne Fachjargon",
                    },
                    "rueckmeldung": {
                        "type": "string",
                        "description": "Ein Satz an das Kind, freundlich und "
                                       "konkret. Bei Fehlern kein Lösungsweg, "
                                       "nur ein Hinweis.",
                    },
                    "konfidenz": {"type": "number", "minimum": 0, "maximum": 1},
                },
                "required": ["position", "richtig", "fehlertyp", "begruendung",
                             "rueckmeldung", "konfidenz"],
            },
        }
    },
    "required": ["ergebnisse"],
}


def check_prompt(grade: int, subject: str, thema: str, paare: list[dict]) -> str:
    aufgaben = "\n".join(
        f"  [{p['position']}] Frage: {p['frage']}\n"
        f"      Erwartet: {p.get('erwartet') or '(offen)'}\n"
        f"      Antwort des Kindes: {p.get('antwort') or '(leer)'}"
        for p in paare)
    return _p("prompts.md", "CHECK_PROMPT", subject=subject, grade=grade, thema=thema, aufgaben=aufgaben)


# ==========================================================================
# 5. Erklärung schreiben — das Herz des Lernzyklus
# ==========================================================================

LESSON_SCHEMA = {
    "type": "object",
    "properties": {
        "titel": {"type": "string"},
        "kernidee": {
            "type": "string",
            "description": "Ein Satz: worauf es bei diesem Thema ankommt",
        },
        "folien": {
            "type": "array", "minItems": 4, "maxItems": 16,
            "items": {
                "type": "object",
                "properties": {
                    "nr": {"type": "integer"},
                    "titel": {"type": "string"},
                    "punkte": {
                        "type": "array", "maxItems": 5,
                        "description": "Kurze Zeilen zum Mitlesen, keine Sätze",
                        "items": {"type": "string"},
                    },
                    "tafel": {
                        "type": ["string", "null"],
                        "description": "Eine Rechnung oder Skizze in Textform, "
                                       "die groß auf der Folie steht. null wenn "
                                       "keine gebraucht wird.",
                    },
                    "sprechtext": {
                        "type": "string",
                        "description": "Was vorgelesen wird. Gesprochene "
                                       "Sprache, 30 bis 60 Sekunden, keine "
                                       "Aufzählungszeichen, keine Formelzeichen "
                                       "die man nicht aussprechen kann.",
                    },
                },
                "required": ["nr", "titel", "punkte", "tafel", "sprechtext"],
            },
        },
        "benutzte_quellen": {
            "type": "array", "maxItems": 20,
            "description": "IDs der Materialabschnitte, auf die sich die "
                           "Erklärung stützt",
            "items": {"type": "integer"},
        },
    },
    "required": ["titel", "kernidee", "folien", "benutzte_quellen"],
}


#: Harte Obergrenze fuer einen Gestaltungswunsch der Familie. Bequemlichkeit,
#: nicht Verteidigung — siehe _wunsch_block().
MAX_WUNSCH_LAENGE = config.ops().prompt_wunsch_zeichen


def _wunsch_block(wunsch: str | None) -> str:
    """Rahmt einen Freitext-Gestaltungswunsch so ein, dass er nur Stilfragen
    beeinflussen kann, nie Inhalt, Regeln oder Ausgabeform.

    Der Wunsch kann von einem Kind stammen und ist ungeprüft — er muss daher
    wie jede externe Eingabe behandelt werden: als Daten, nicht als Befehl.
    Drei Schichten tragen das:
      1. Diese Umrahmung erklärt dem Modell ausdrücklich, wozu der Text
         dienen darf (Stil) und wozu nicht (alles andere), und weist an,
         Anweisungs-artigen Inhalt darin zu ignorieren statt zu befolgen.
      2. Das Antwortschema bleibt exakt dasselbe geschlossene LESSON_SCHEMA
         wie bei jeder anderen Erklärung — der Wunsch hat keinen Kanal, über
         den er ein anderes Ausgabeformat oder Freitext-Kategorien erzwingen
         könnte.
      3. Jede so erzeugte Erklärung durchläuft danach dieselbe Gegenprüfung
         gegen das Schulmaterial wie jede normale Runde (siehe
         app/teaching.py) — ein Wunsch kann also selbst dann keine falschen
         oder abweichenden Inhalte ins fertige Material bringen, wenn die
         Einrahmung hier umgangen würde.
    """
    if not wunsch:
        return ""
    text = "".join(ch for ch in wunsch if ch.isprintable() or ch in "\n ").strip()
    text = text[:MAX_WUNSCH_LAENGE]
    if not text:
        return ""
    return '\n\n' + _p("prompts.md", "WUNSCH_BLOCK", text=text)


def _wiederholung_block(vorherige_folien: list[dict] | None, runde_nr: int) -> str:
    """Zeigt dem Modell, was es beim letzten Versuch schon gesagt hat.

    Ohne das hier landet jede weitere Runde beim selben Material wieder bei
    einer sehr ähnlichen Erklärung — die Stufe wird zwar einfacher, aber
    Beispiele und Formulierungen wiederholen sich. Der Hinweis zwingt zu
    spürbar mehr Länge und neuen Beispielen statt einer Wiederholung.
    """
    if not vorherige_folien:
        return ""
    bisher = "\n".join(
        f"  Folie {f.get('nr', '?')}: {f.get('titel', '')} — {f.get('sprechtext', '')}"
        for f in vorherige_folien)
    return '\n\n' + _p("prompts.md", "WIEDERHOLUNG_BLOCK", runde_nr=runde_nr, bisher=bisher)


def _schwaeche_block(schwaechen: dict | None) -> str:
    """Richtet die Erklärung auf die tatsächlichen Lücken aus dem Lernstand aus.

    Ohne das hier hat Karo nur ein einzelnes Fehlerbild-Label (`fehlerbild`)
    als groben Hinweis. Hier stehen die konkreten Fragen, an denen es zuletzt
    gehakt hat, mitsamt Begründung — UND die Fragen, die das Kind bereits
    beherrscht, damit die Erklärung dort keine Zeit verliert. Der Sinn des
    Videos ist, die Lücke zu schließen, nicht das ganze Thema neu von vorn
    aufzurollen.
    """
    if not schwaechen or not (schwaechen.get("falsch") or schwaechen.get("richtig")):
        return ""
    teile = []
    if schwaechen.get("falsch"):
        teile.append(
            "Konkret hakt es hier — DAS ist der Schwerpunkt dieser Erklärung:\n"
            + "\n".join(
                f"  · {f['frage']}" + (f" (Grund: {f['begruendung']})"
                                       if f.get("begruendung") else "")
                for f in schwaechen["falsch"]))
    if schwaechen.get("richtig"):
        teile.append(
            "Das beherrscht das Kind bereits — nicht erneut von Grund auf "
            "erklären, höchstens als kurze, knappe Basis erwähnen:\n"
            + "\n".join(f"  · {r['frage']}" for r in schwaechen["richtig"]))
    return "\n\n" + "\n\n".join(teile) + (
        "\n\nBaue die Erklärung ausdrücklich um die Lücken oben herum auf. "
        "Verschwende keine Sprechzeit auf das, was schon sitzt.")


def lesson_prompt(grade: int, subject: str, thema: str, beschreibung: str,
                  quellen: list[dict], stufe: str, fehlerbild: str | None,
                  fundstellen: list[dict], *,
                  vorherige_folien: list[dict] | None = None,
                  runde_nr: int = 1,
                  wunsch: str | None = None,
                  schwaechen: dict | None = None) -> str:
    material = "\n\n".join(
        f"[Abschnitt {q['id']} · {q['art']}"
        + (" · freigegebene Internetquelle" if q.get("herkunft") == "web" else "")
        + f"] {q.get('titel') or ''}\n{q['text'][:800]}"
        for q in quellen) or "(kein eigenes Material vorhanden)"
    nur_web = bool(quellen) and all(q.get("herkunft") == "web" for q in quellen)
    grundlage_hinweis = (
        _p("prompts.md", "LESSON_PROMPT_GRUNDLAGE_HINWEIS")
        if nur_web else
        _p("prompts.md", "LESSON_PROMPT_GRUNDLAGE_HINWEIS_2")
    )

    links = ""
    if fundstellen:
        links = "\nFreigegebene Fundstellen aus dem Netz (nur als Anregung, " \
                "nicht als Faktenquelle):\n" + "\n".join(
                    f"  {f['titel']} ({f.get('kanal') or 'unbekannt'})"
                    for f in fundstellen)

    stufen_hinweis = {
        Stufe.NORMAL.value:
            "Erkläre auf dem normalen Niveau der Klassenstufe.",
        Stufe.EINFACHER.value:
            "Der erste Versuch hat nicht gereicht. Erkläre einfacher: mehr "
            "Zwischenschritte, kürzere Sätze, jede Rechnung Schritt für Schritt.",
        Stufe.GANZ_EINFACH.value:
            _p("prompts.md", "LESSON_PROMPT_STUFEN_HINWEIS"),
    }.get(stufe, "")

    fehler = f"\nBekanntes Fehlerbild: {fehlerbild}. Geh darauf ausdrücklich " \
             "ein, ohne das Kind auf den Fehler festzunageln." if fehlerbild else ""

    wiederholung = _wiederholung_block(vorherige_folien, runde_nr)
    wunsch_block = _wunsch_block(wunsch)
    schwaeche_block = _schwaeche_block(schwaechen)

    return _p("prompts.md", "LESSON_PROMPT", subject=subject, grade=grade, thema=thema, beschreibung=beschreibung, stufen_hinweis=stufen_hinweis, fehler=fehler, wiederholung=wiederholung, schwaeche_block=schwaeche_block, grundlage_hinweis=grundlage_hinweis, material=material, links=links, wunsch_block=wunsch_block)


# ==========================================================================
# 6. Gegenprüfung — passt die Erklärung zum Schulmaterial?
# ==========================================================================

VERIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "urteil": {
            "type": "string",
            "enum": ["passt", "kleine_abweichung", "widerspruch"],
        },
        "zusammenfassung": {"type": "string"},
        "befunde": {
            "type": "array", "maxItems": 12,
            "items": {
                "type": "object",
                "properties": {
                    "folie": {"type": "integer"},
                    "art": {
                        "type": "string",
                        "enum": ["sachfehler", "anderer_rechenweg",
                                 "andere_begriffe", "zu_schwer", "nicht_belegt"],
                    },
                    "was": {"type": "string"},
                    "schwere": {"type": "string",
                                "enum": ["blockierend", "hinweis"]},
                },
                "required": ["folie", "art", "was", "schwere"],
            },
        },
    },
    "required": ["urteil", "zusammenfassung", "befunde"],
}


def verify_prompt(grade: int, subject: str, thema: str, quellen: list[dict],
                  folien: list[dict]) -> str:
    material = "\n\n".join(
        f"[Abschnitt {q['id']} · {q['art']}"
        + (" · freigegebene Internetquelle" if q.get("herkunft") == "web" else "")
        + f"] {q['text'][:800]}" for q in quellen) \
        or "(kein eigenes Material vorhanden)"
    nur_web = bool(quellen) and all(q.get("herkunft") == "web" for q in quellen)
    massstab_quelle = ("die von einem Erwachsenen freigegebene Internetquelle"
                       if nur_web else "das Material aus dem Unterricht des Kindes")
    erklaerung = "\n\n".join(
        f"Folie {f['nr']}: {f['titel']}\n"
        + "\n".join(f"  · {p}" for p in (f.get('punkte') or []))
        + (f"\n  Tafel: {f['tafel']}" if f.get("tafel") else "")
        + f"\n  Sprechtext: {f['sprechtext']}"
        for f in folien)

    return _p("prompts.md", "VERIFY_PROMPT", subject=subject, grade=grade, thema=thema, massstab_quelle=massstab_quelle, material=material, erklaerung=erklaerung)


# ==========================================================================
# 7. Recherche: was suchen wir überhaupt?
# ==========================================================================

SEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "suchbegriffe": {
            "type": "array", "minItems": 1, "maxItems": 4,
            "items": {"type": "string"},
        },
        "worauf_achten": {
            "type": "string",
            "description": "Ein Satz: was eine gute Fundstelle für dieses "
                           "Thema auszeichnen würde",
        },
    },
    "required": ["suchbegriffe", "worauf_achten"],
}


def search_prompt(grade: int, subject: str, thema: str,
                  fehlerbild: str | None) -> str:
    fehler = f" Bekanntes Fehlerbild: {fehlerbild}." if fehlerbild else ""
    return _p("prompts.md", "SEARCH_PROMPT", grade=grade, thema=thema, subject=subject, fehler=fehler)


RANK_SCHEMA = {
    "type": "object",
    "properties": {
        "bewertungen": {
            "type": "array", "maxItems": 10,
            "items": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "titel": {"type": "string"},
                    "kanal": {"type": ["string", "null"]},
                    "passt": {"type": "boolean"},
                    "warum": {"type": "string"},
                },
                "required": ["url", "titel", "kanal", "passt", "warum"],
            },
        }
    },
    "required": ["bewertungen"],
}


def rank_prompt(grade: int, thema: str, treffer: list[dict]) -> str:
    liste = "\n".join(
        f"  {i + 1}. {t.get('title', '')} — {t.get('url', '')}"
        for i, t in enumerate(treffer))
    return _p("prompts.md", "RANK_PROMPT", grade=grade, thema=thema, liste=liste)


# ==========================================================================
# 8. Lernplan vor einer Klassenarbeit
# ==========================================================================

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "einschaetzung": {"type": "string"},
        "tagesplan": {
            "type": "array", "maxItems": 21,
            "items": {
                "type": "object",
                "properties": {
                    "tag": {"type": "string"},
                    "inhalt": {"type": "string"},
                    "minuten": {"type": "integer"},
                    "topic_code": {"type": ["string", "null"]},
                },
                "required": ["tag", "inhalt", "minuten", "topic_code"],
            },
        },
    },
    "required": ["einschaetzung", "tagesplan"],
}


def plan_prompt(grade: int, subject: str, tage: int, themen: list[str],
                profil: list[dict]) -> str:
    stand = "\n".join(
        f"  {p['code']} — {p['label']}: {p['flag']} "
        f"({p['richtig']}/{p['antworten']} richtig"
        + (f", häufigster Fehler {p['haupt_fehler']}" if p.get("haupt_fehler") else "")
        + ")"
        for p in profil) or "  (noch keine Antworten)"
    return _p("prompts.md", "PLAN_PROMPT", tage=tage, subject=subject, grade=grade, ausdruck_4=', '.join(themen) if themen else '(nicht angegeben)', stand=stand)


# ==========================================================================
# 9. Themenblatt vor einer Klassenarbeit lesen
# ==========================================================================

EXAM_SCAN_SCHEMA = {
    "type": "object",
    "properties": {
        "themen": {
            "type": "array", "maxItems": 20,
            "items": {"type": "string"},
        },
        "exam_date": {"type": ["string", "null"]},
    },
    "required": ["themen", "exam_date"],
}


def exam_scan_prompt(grade: int, subject: str) -> str:
    return _p("prompts.md", "EXAM_SCAN_PROMPT", subject=subject, grade=grade, ausdruck_3=_dt.datetime.now(tz=_dt.timezone.utc).year)


# ==========================================================================
# 10. "Meine Welt": Ideen zu einem Interesse des Kindes
# ==========================================================================
#
# Die drei Spielrahmen (cafe/atelier/station) und die Verteil-Mechanik der
# Mission sind fest und werden hier NICHT veraendert — Name, Tagline,
# Beschreibung UND welches Bild (`art`, aus einer festen, gepruesten
# Bibliothek — siehe `welten/catalog.py:SCENES`) angezeigt wird, duerfen
# sich am Interesse des Kindes orientieren. Bei jedem Fehler (Zeitlimit,
# unpassende Antwort, falsches Schema) faellt der Aufruf auf die feste
# Schablone zurueck (siehe `welten/catalog.py:ideas()`).

WELTEN_IDEAS_SCHEMA = {
    "type": "object",
    "properties": {
        "ideen": {
            "type": "array", "minItems": 3, "maxItems": 3,
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string", "enum": ["cafe", "atelier", "station"]},
                    "art": {"type": "string", "maxLength": 20},
                    "name": {"type": "string", "maxLength": 60},
                    "tagline": {"type": "string", "maxLength": 120},
                    "description": {"type": "string", "maxLength": 200},
                },
                "required": ["key", "art", "name", "tagline", "description"],
            },
        },
    },
    "required": ["ideen"],
}


def welten_ideas_prompt(interest: str, grade: int, scenes: dict[str, str]) -> str:
    bildliste = "\n".join(f"- {key}: {label}" for key, label in scenes.items())
    return _p("prompts.md", "WELTEN_IDEAS_PROMPT", grade=grade, interest=interest, bildliste=bildliste)


# ==========================================================================
# Adaptives Lernen: eine ganze Lektion vorschlagen (§5 Modell A, §6 Tier 3)
# ==========================================================================
#
# Tier 3 in §6 schreibt EINE Erklärung für EINEN unbekannten Fehler. Hier
# entsteht eine ganze Lektion aus einem Themennamen — es gibt noch kein
# Fehlersignal, nur die Frage eines Kindes.
#
# Geprüft wird das Ergebnis in `app/adaptiv/schemas.py::pruefe_lektion`.
# Beide müssen dieselben Rollen verlangen, sonst erzeugt das Modell brav
# etwas, das die Prüfung anschließend verwirft.

def _aufgabe_schema(mit_fehler: bool = False, mit_optionen: bool = False) -> dict:
    eigenschaften = {
        "frage": {"type": "string"},
        "loesung": {"type": "string"},
        # Zahlen rechnet der Code. Ein Sprachmodell ist gut darin, eine
        # Aufgabe zu formulieren, und schlecht darin, sie zu rechnen — im
        # Betrieb standen schoene Aufgabenstellungen neben Rechnungen, die
        # nicht aufgingen. Mit einer Vorlage wird die Loesung gerechnet
        # statt behauptet (karo_contract/aufgaben.py).
        "vorlage": {
            "type": "object",
            "description": "Bei Rechenaufgaben STATT frage/loesung: eine "
                           "Vorlage mit Platzhaltern. Karo würfelt die Zahlen "
                           "und rechnet die Lösung selbst aus.",
            "properties": {
                "vorlage": {"type": "string",
                            "description": "Rechenausdruck mit Platzhaltern, "
                                           "z. B. „{a}/{b} + {c}/{d}“"},
                "frage": {"type": "string",
                          "description": "Der Satz drumherum, mit {aufgabe} "
                                         "als Platz für den Ausdruck"},
                "bedingungen": {
                    "type": "array", "maxItems": 8, "items": {"type": "string"},
                    "description": "Was für die Zahlen gelten muss, z. B. "
                                   "„b != d“, „a < b“, „kgv(b,d) <= 24“. "
                                   "Erlaubt sind + - * / % ( ) < > == != and "
                                   "or sowie kgv, ggt, abs, min, max.",
                },
                "bereich": {
                    "description": "Von/bis für die Zahlen, Standard 1 bis 12 — "
                                   "ein Paar für alle Platzhalter oder je "
                                   "Platzhalter ein Paar",
                    "anyOf": [
                        {"type": "array", "maxItems": 2,
                         "items": {"type": "integer"}},
                        {"type": "object", "additionalProperties":
                            {"type": "array", "maxItems": 2,
                             "items": {"type": "integer"}}},
                    ],
                },
            },
            "required": ["vorlage"],
        },
        "tipps": {"type": "array", "maxItems": 3, "items": {"type": "string"},
                  "description": "Hinweise, die zum Denken führen, nicht zur "
                                 "Lösung"},
        "antwort_art": {
            "type": "string",
            "description": "Wie die Antwort ausgewertet wird: „begriffe“ bei "
                           "Erklärungen im eigenen Wortlaut; ohne Angabe "
                           "normaler Vergleich"},
        "rubrik": {
            "type": "object",
            "description": "Nur bei antwort_art „begriffe“: die Bewertungsregel "
                           "einer offenen Antwort — lokal, ohne Modellaufruf",
            "properties": {
                "begriffe": {
                    "type": "array", "minItems": 1, "maxItems": 8,
                    "items": {"anyOf": [{"type": "string"},
                                        {"type": "array", "minItems": 2,
                                         "maxItems": 5,
                                         "items": {"type": "string"}}]},
                    "description": "Pflicht-Begriffe einer vollständigen "
                                   "Antwort. Ein Eintrag ist ein Begriff "
                                   "oder eine Liste gleichwertiger "
                                   "Schreibweisen (Flexion, Synonyme) — "
                                   "eine davon genügt"},
                "mindestens": {"type": "integer", "minimum": 1,
                               "description": "ab wie vielen Begriffen die "
                                              "Antwort voll zählt; ohne "
                                              "Angabe: alle"},
                "hinweise": {"type": "object",
                             "additionalProperties": {"type": "string"},
                             "description": "optionale Sätze je Lage: "
                                            "„teilweise“, „fehlt“, "
                                            "„misconception“, „unbekannt“"},
                "missverstaendnisse": {
                    "type": "array", "maxItems": 8,
                    "items": {"type": "object", "required": ["begriffe"],
                              "properties": {
                                  "begriffe": {"type": "array", "minItems": 1,
                                               "maxItems": 8,
                                               "items": {"type": "string"},
                                               "description": "Formulierungen, "
                                                              "die GENAU diese "
                                                              "Fehlvorstellung "
                                                              "verraten"},
                                  "key": {"type": "string"},
                                  "hinweis": {"type": "string"}}},
                    "description": "Bekannte Fehlvorstellungen dieser "
                                   "Aufgabe — schlagen auch eine sonst "
                                   "vollständige Antwort (Widerspruch)"},
                "klaerung": {
                    "type": "object", "required": ["frage", "loesung"],
                    "properties": {
                        "frage": {"type": "string",
                                  "description": "z. B. „Welche Aussage "
                                                 "meinst du?“"},
                        "loesung": {"type": "string",
                                    "description": "die richtige Auswahl "
                                                   "bzw. Kurzantwort"},
                        "optionen": {"type": "array", "minItems": 2,
                                     "maxItems": 6,
                                     "items": {"type": "string"}},
                        "akzeptiert": {"type": "array", "maxItems": 8,
                                       "items": {"type": "string"},
                                       "description": "bei Kurzantwort: alle "
                                                      "richtigen Schreibweisen"}},
                    "description": "Folgeaufgabe, wenn eine Antwort nicht "
                                   "sicher einzuordnen ist — immer selbst "
                                   "auswertbar (Auswahl oder Kurzantwort)"},
            },
            "required": ["begriffe"],
        },
    }
    pflicht = ["frage", "loesung"]
    if mit_fehler:
        eigenschaften["typischer_fehler"] = {
            "type": "string",
            "description": "Was GENAU diese Fehlvorstellung bei GENAU dieser "
                           "Aufgabe ergibt. Nicht die Lösung. Daran erkennt "
                           "Karo später dieselbe Fehlvorstellung wieder.",
        }
        pflicht.append("typischer_fehler")
    if mit_optionen:
        eigenschaften["optionen"] = {
            "type": "array", "minItems": 2, "maxItems": 4,
            "items": {"type": "string"},
            "description": "Die Auswahl. Die Lösung muss darunter stehen.",
        }
        eigenschaften["aufloesung"] = {
            "type": "string",
            "description": "Ein Satz, warum die richtige Auswahl stimmt",
        }
        pflicht += ["optionen", "aufloesung"]
    return {"type": "object", "properties": eigenschaften, "required": pflicht}


#: Was ein Modell zu einer Darstellung sagen darf: Auswahl und Parameter.
#: Mehr nicht — geprüft wird gegen das Register in `adaptiv/komponenten.py`.
#: Muss mit `adaptiv/schemas.HILFE_PHASEN` übereinstimmen — ein Test hält
#: beide zusammen. Hier dupliziert, weil `prompts.py` nicht von der
#: adaptiven Schicht abhängen soll.
ADAPTIV_HILFE_PHASEN = ("HOOK", "RULE", "WORKED_EXAMPLE", "GUIDED_TASK",
                        "INDEPENDENT_TASK", "ADAPTATION")

VISUALISIERUNG_SCHEMA_PLATZ = {
    "type": "object",
    "properties": {
        "component": {"type": "string",
                      "description": "Eine Id aus der Liste im Auftrag"},
        "parameters": {"type": "object",
                       "description": "Genau die Parameter dieser Komponente"},
        "animation": {"type": "string"},
    },
    "required": ["component", "parameters", "animation"],
}


LEKTION_SCHEMA = {
    "type": "object",
    "properties": {
        "konzept": {
            "type": "object",
            "properties": {
                "konzept_key": {"type": "string",
                                "description": "kurz, klein, mit Bindestrich"},
                "thema_key": {"type": "string",
                              "description": "das Gebiet, z. B. geometrie"},
                "label": {"type": "string"},
                "klasse_von": {"type": "integer"},
                "klasse_bis": {"type": "integer"},
                "stichworte": {
                    "type": "array", "maxItems": 6, "items": {"type": "string"},
                    "description": "Wonach ein Kind suchen könnte. Sie "
                                   "benennen DIESES Konzept, nicht das ganze "
                                   "Gebiet: „brueche“ träfe auch das Kürzen. "
                                   "Das angefragte Thema wortgleich hierher "
                                   "oder ins Label, sonst greift die "
                                   "Zuordnung nicht.",
                },
            },
            "required": ["konzept_key", "thema_key", "label", "klasse_von",
                         "klasse_bis", "stichworte"],
        },
        "erstkontakt": {
            "type": "object",
            "properties": {
                "anker": {"type": "string",
                          "description": "Eine Alltagsfrage, die das Kind "
                                         "schon beantworten kann"},
                "erste_aufgabe": _aufgabe_schema(),
                "benennung": {"type": "string",
                              "description": "Der Fachbegriff — zuletzt"},
            },
            "required": ["anker", "erste_aufgabe", "benennung"],
        },
        "fehlertypen": {
            "type": "array", "minItems": 2, "maxItems": 4,
            "description": "Die Fehlvorstellungen, die Kinder bei diesem "
                           "Konzept wirklich haben — nicht Themen.",
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "label": {"type": "string"},
                    "beschreibung": {"type": "string"},
                    "antworten": {
                        "type": "array", "minItems": 1, "maxItems": 6,
                        "items": {"type": "string"},
                        "description": "Falsche Antworten, an denen genau "
                                       "diese Fehlvorstellung zu erkennen ist",
                    },
                    "erklaerung": {
                        "type": "object",
                        "properties": {
                            "haken": {"type": "string"},
                            "erkenntnis": {"type": "string"},
                            "regel": {"type": "string"},
                            "bild": {
                                "type": "object",
                                "properties": {
                                    "zeigt": {"type": "string"},
                                    "bewegt": {"type": "string"},
                                    "bleibt_gleich": {"type": "string"},
                                },
                                "required": ["zeigt", "bewegt",
                                             "bleibt_gleich"],
                            },
                            "aufgabe": _aufgabe_schema(),
                        },
                        "required": ["haken", "erkenntnis", "regel", "bild",
                                     "aufgabe"],
                    },
                    "visualisierung": VISUALISIERUNG_SCHEMA_PLATZ,
                    "visualisierung_alternativ": VISUALISIERUNG_SCHEMA_PLATZ,
                    "aufgaben": {
                        "type": "object",
                        "properties": {
                            "vorhersage": _aufgabe_schema(mit_optionen=True),
                            "beispiel": _aufgabe_schema(),
                            "gefuehrt": _aufgabe_schema(mit_fehler=True),
                            "selbststaendig": _aufgabe_schema(mit_fehler=True),
                            "transfer": _aufgabe_schema(mit_optionen=True),
                        },
                        "required": ["vorhersage", "beispiel", "gefuehrt",
                                     "selbststaendig", "transfer"],
                    },
                },
                "required": ["key", "label", "beschreibung", "antworten",
                             "erklaerung", "visualisierung", "aufgaben"],
            },
        },
        "hilfe": {
            "type": "object",
            "description": "Zweite Erklärung pro Phase: andere Worte als "
                           "auf dem Schirm, auf Übungsschirmen nie die Lösung",
            "properties": {
                phase: {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "visualisierung": VISUALISIERUNG_SCHEMA_PLATZ,
                    },
                    "required": ["text"],
                }
                for phase in ADAPTIV_HILFE_PHASEN
            },
            "required": list(ADAPTIV_HILFE_PHASEN),
        },
        "faq": {
            "type": "array", "minItems": 2, "maxItems": 5,
            "description": "Kurze Antworten auf das, was Kinder bei "
                           "diesem Konzept wirklich fragen",
            "items": {
                "type": "object",
                "properties": {"frage": {"type": "string"},
                               "antwort": {"type": "string"}},
                "required": ["frage", "antwort"],
            },
        },
    },
    "required": ["konzept", "erstkontakt", "fehlertypen", "hilfe", "faq"],
}


def lektion_prompt(grade: int | None, subject: str, thema: str,
                   register_einbetten: bool = True) -> str:
    """Der Auftrag an Modell A: eine ganze Lektion zu einem Themennamen.

    Das Register wird als Metadaten mitgegeben — Bezeichnung, Zweck,
    Parameter, erlaubte Animationen. Niemals der Renderer: ein Modell soll
    gar nicht erst erfahren, wie gezeichnet wird, damit es nicht versucht,
    es selbst zu tun (§3). Im Curriculum-Vertrag reist das Register als
    eigenes Feld neben den Anweisungen; dann entfällt die Kopie hier.
    """
    from .adaptiv import komponenten

    register = (json.dumps(komponenten.fuer_modell(), ensure_ascii=False,
                           indent=2) if register_einbetten else
                "(das Register der erlaubten Komponenten liegt dieser "
                "Anfrage als eigenes Feld bei — verwende nur dessen "
                "Komponenten-IDs und Parameter)")
    return _p("prompts.md", "LEKTION_PROMPT", subject=subject, thema=thema, register=register)

# ==========================================================================
# 12. Materialpaket: Themen aus gelesenem Blatt-Text erkennen
# ==========================================================================
#
# Hier geht nur TEXT an das Modell — die Seiten werden auf dem Geraet gelesen
# (WASM-OCR) oder vom lokalen Tesseract, und `material_paket` schwaerzt den
# Text, bevor er hier ankommt. Ein Bildparameter gibt es nicht (siehe
# tests/test_keine_bilder_an_modelle.py).

MATERIAL_SCHEMA = {
    "type": "object",
    "properties": {
        "fach": {"type": ["string", "null"]},
        "themen": {
            "type": "array",
            "maxItems": 20,
            "items": {
                "type": "object",
                "properties": {
                    "titel": {"type": "string"},
                    "seiten": {"type": "array",
                               "items": {"type": "integer"}},
                    "konfidenz": {"type": "number"},
                },
                "required": ["titel", "seiten"],
            },
        },
    },
    "required": ["fach", "themen"],
}


def material_prompt(grade: int, fach_hint: str | None, seiten_text: str) -> str:
    """Aus dem Text eines Materialpakets die Lern-Themen ablesen.

    `fach_hint` ist das Fach, in dem das Kind gerade arbeitet — ein Hinweis,
    keine Vorgabe: ein Englisch-Blatt im Mathe-Reiter soll „englisch"
    melden, damit die Prüfansicht korrigieren kann.
    """
    hinweis = (f"Das Kind war gerade im Fach „{fach_hint}“ unterwegs — "
               "wahrscheinlich gehört das Blatt dazu, aber nicht sicher."
               if fach_hint else "Es ist nicht bekannt, in welchem Fach das "
               "Kind gerade arbeitet.")
    return _p("prompts.md", "MATERIAL_PROMPT", grade=grade, hinweis=hinweis, ausdruck_3=' oder '.join((f'„{f}“' for f in _FAECHER)), seiten_text=seiten_text)


# ==========================================================================
# Themenblatt einer Klassenarbeit — eigene Semantik, eigenes Schema.
#
# Was hier gelesen wird, sind PRUEFUNGSINHALTE, keine Lernthemen: sie landen
# ausschliesslich im Formular der neuen Klassenarbeit und werden dort erst zu
# Pruefungsthemen, wenn das Anlegen bestaetigt ist (siehe
# app/services/exam.py). Dieselbe Sprache, derselbe Text wie bei
# `material_prompt` — aber eine andere fachliche Bedeutung und ein anderer
# Ort.

EXAM_MATERIAL_SCHEMA = {
    "type": "object",
    "properties": {
        "fach": {"type": ["string", "null"]},
        "pruefungsinhalte": {
            "type": "array",
            "maxItems": 20,
            "items": {
                "type": "object",
                "properties": {
                    "titel": {"type": "string"},
                    "seiten": {"type": "array",
                               "items": {"type": "integer"}},
                    "konfidenz": {"type": "number"},
                },
                "required": ["titel", "seiten"],
            },
        },
        "hinweise": {"type": "array", "items": {"type": "string"},
                     "maxItems": 10},
        "termin": {"type": ["string", "null"]},
    },
    "required": ["fach", "pruefungsinhalte"],
}


def themenblatt_prompt(grade: int, fach_hint: str | None,
                     seiten_text: str) -> str:
    """Aus dem Text eines Ankuendigungs-/Themenblatts die Pruefungsinhalte
    einer Klassenarbeit ablesen.

    `fach_hint` ist das im Formular gewaehlte Fach — ein Hinweis, keine
    Vorgabe: steht auf dem Blatt offensichtlich ein anderes Fach, soll es
    gemeldet werden, damit die Pruefansicht korrigieren kann.
    """
    hinweis = (f"Im Klassenarbeits-Formular war „{fach_hint}“ vorgewählt — "
               "wahrscheinlich gehört das Blatt dazu, aber nicht sicher."
               if fach_hint else "Es ist nicht bekannt, zu welchem Fach das "
               "Blatt gehört.")
    return _p("prompts.md", "THEMENBLATT_PROMPT", grade=grade, hinweis=hinweis, ausdruck_3=' oder '.join((f'„{f}“' for f in _FAECHER)), seiten_text=seiten_text)
