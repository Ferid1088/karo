"""Der Kinder-Chat: eine Frage, eine kurze Antwort — oder eine freundliche Umleitung.

Drei Schutzschichten, in dieser Reihenfolge:

1. **Vor dem Modell** (Code): leere/zu lange Fragen, persönliche Angaben werden
   geschwärzt, Stundenlimit. Das Modell sieht nie Namen, Schule oder Kontakt.
2. **Im Modell** (Prompt aus `prompt_texte/kinder_chat.md`): bewertet selbst, ob
   die Frage zum Fach und zur Klasse passt, und antwortet in der Sprache der
   Stufe. Fach, Klasse und Thema kommen aus der Lernsitzung, nie vom Kind.
3. **Nach dem Modell** (Code): nur wenn das Modell *beides* bejaht, geht seine
   Antwort an das Kind. Sonst kommt ein fester Text aus der Prompt-Datei — nie
   die Modellantwort. Ein ausgefallenes Modell zeigt ebenfalls nur einen festen Text.

Anbieter und Modell: `chat_provider` / `chat_model` in config.json (leer = die
allgemeinen). Ein lokales Modell ist `"chat_provider": "lokal"`.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import re
from dataclasses import dataclass

from .. import config, db, pii
from ..i18n import aktuelle_sprache
from ..ai import AIClient, AIError
from ..ai.base import AIConnectionError
from . import bilder, texte, videos

log = logging.getLogger("karo.chat")

PURPOSE = "kinder_chat"

SCHEMA = {
    "type": "object",
    "properties": {
        "im_fach": {"type": "boolean"},
        "kindgerecht": {"type": "boolean"},
        "titel": {"type": "string"},
        "kurz": {"type": "string"},
        "schritte": {"type": "array", "items": {"type": "string"}},
        "beispiel": {"type": "string"},
        "merke": {"type": "string"},
        "bild_typ": {"type": "string", "enum": list(bilder.ARTEN)},
        "bild_zahlen": {"type": "array", "items": {"type": "number"}},
        "video_suche": {"type": "string"},
        "nachfrage": {"type": "string"},
    },
    "required": ["im_fach", "kindgerecht", "kurz"],
}

#: Alter zur Klasse (Deutschland, grob) — nur für den Ton im Prompt.
def _alter(klasse: int) -> int:
    return min(19, max(6, klasse + 6))


@dataclass(frozen=True)
class Antwort:
    """Was an das Kind geht. Bei festen Texten (Umleitung, Limit, Fehler) nur `text`."""
    text: str
    art: str          # "antwort" | "umleitung" | "limit" | "fehler" | "leer"
    nachfrage: str = ""
    titel: str = ""
    schritte: tuple = ()
    beispiel: str = ""
    merke: str = ""
    bild_svg: str = ""
    bild_alt: str = ""
    videos: tuple = ()
    video_titel: str = ""

    def als_dict(self) -> dict:
        return {"art": self.art, "text": self.text, "titel": self.titel,
                "schritte": list(self.schritte), "beispiel": self.beispiel,
                "merke": self.merke, "bild_svg": self.bild_svg, "bild_alt": self.bild_alt,
                "videos": list(self.videos), "video_titel": self.video_titel,
                "nachfrage": self.nachfrage}


def _bereinigen(text: str, max_zeichen: int) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:max_zeichen]


def _verlauf_text(verlauf, max_zeichen: int) -> str:
    """Die letzten Wortwechsel als Gedächtnis — gekürzt, geschwärzt, als Daten."""
    if not isinstance(verlauf, list):
        return ""
    zeilen = []
    for eintrag in verlauf[-3:]:
        if not isinstance(eintrag, dict):
            continue
        frage = _bereinigen(eintrag.get("frage"), max_zeichen)
        antwort = _bereinigen(eintrag.get("antwort"), 600)
        if frage:
            zeilen.append(texte.fuellen(texte.laden()["VERLAUF_KIND"], text=pii.scrub(frage)))
        if antwort:
            zeilen.append(texte.fuellen(texte.laden()["VERLAUF_DU"], text=antwort))
    return "\n".join(zeilen)


def fragen_in_letzter_stunde() -> int:
    import datetime as dt
    grenze = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)).isoformat(timespec="seconds")
    zeile = db.q1("SELECT COUNT(*) AS n FROM llm_call WHERE purpose=? AND created_at>=?",
                  PURPOSE, grenze)
    return int(zeile["n"]) if zeile else 0


def _client(cfg) -> tuple[AIClient, str]:
    anbieter = (cfg.chat_provider or cfg.ai_provider)
    modell = cfg.chat_model or (cfg.ai_model if anbieter == cfg.ai_provider else "")
    return AIClient.from_config(dataclasses.replace(cfg, ai_provider=anbieter)), modell


def frage_beantworten(frage: str, *, klasse: int, fach: str, thema: str, fach_schluessel: str = "",
                      verlauf=None, begleiter: str = "Karo",
                      kontext: str = "") -> Antwort:
    """`fach` ist der Anzeigename („Mathematik“), `thema` der Titel der Lernrunde."""
    t = texte.laden()
    ops = config.ops()
    cfg = config.load_safe()
    werte = dict(klasse=klasse, fach=fach, thema=thema, alter=_alter(klasse),
                 name=begleiter, stufe=t.get(texte.stufe_name(klasse), ""),
                 kontext=kontext.strip() or t.get("KEINE_ANGABEN", ""))

    en = aktuelle_sprache() == "en"

    if en:      # „Mathematik“ -> „Mathematics“ in Satz und Anweisung
        from ..i18n import _uebersetze_text
        werte["fach"] = _uebersetze_text(fach, "en")

    def fest(name: str, art: str) -> Antwort:
        return Antwort(texte.fuellen((t.get(name + "_EN") if en else None) or t.get(name, ""), **werte), art)

    frage = _bereinigen(frage, ops.chat_frage_max_zeichen)
    if not frage:
        return fest("UMLEITUNG_LEER", "leer")
    if fragen_in_letzter_stunde() >= ops.chat_max_fragen_pro_stunde:
        return fest("LIMIT", "limit")

    # Persönliches verlässt den Rechner nicht (siehe pii.py für die Grenzen).
    sauber = pii.scrub(frage, cfg.learner_name)
    user = ""
    gedaechtnis = _verlauf_text(verlauf, ops.chat_frage_max_zeichen)
    if gedaechtnis:
        user += texte.fuellen(t["VERLAUF_KOPF"], verlauf=gedaechtnis) + "\n\n"
    user += texte.fuellen(t["FRAGE_RAHMEN"], frage=sauber)

    ergebnis = None
    for versuch in (1, 2):
        try:
            client, modell = _client(cfg)
            ergebnis = client.complete(
                PURPOSE, user, SCHEMA,
                system=texte.fuellen(t["SYSTEM"], **werte),
                max_tokens=ops.chat_max_tokens, model=modell or None)
            break
        except AIConnectionError as exc:      # Netz/Server weg: nicht doppelt warten
            log.warning("Kinder-Chat: Modell nicht erreichbar (%s)", type(exc).__name__)
            return fest("FEHLER", "fehler")
        except AIError as exc:                # z. B. kein sauberes JSON: einmal neu versuchen
            log.warning("Kinder-Chat: Versuch %d gescheitert (%s)", versuch, type(exc).__name__)
        except Exception:  # noqa: BLE001 - ein Chat darf die Lernseite nie stören
            log.exception("Kinder-Chat: unerwarteter Fehler")
            return fest("FEHLER", "fehler")
    if ergebnis is None:
        return fest("FEHLER", "fehler")

    d = ergebnis.data
    if d.get("kindgerecht") is not True:
        return fest("UMLEITUNG_KIND", "umleitung")
    if d.get("im_fach") is not True:
        return fest("UMLEITUNG_FACH", "umleitung")
    kurz = _bereinigen(d.get("kurz"), 450)
    if not kurz:
        return fest("UMLEITUNG_FACH", "umleitung")
    schritte = tuple(x for x in (_bereinigen(x, 220) for x in (d.get("schritte") if isinstance(d.get("schritte"), list) else [])[:4]) if x)
    svg, alt = bilder.zeichne(d.get("bild_typ"), d.get("bild_zahlen")) or ("", "")
    liste = videos.vorschlaege(d.get("video_suche"), fach_schluessel, klasse, "en" if en else "de")
    return Antwort(kurz, "antwort", _bereinigen(d.get("nachfrage"), 160),
                   titel=_bereinigen(d.get("titel"), 70), schritte=schritte,
                   beispiel=_bereinigen(d.get("beispiel"), 350),
                   merke=_bereinigen(d.get("merke"), 220),
                   bild_svg=svg, bild_alt=alt, videos=tuple(liste),
                   video_titel=((t.get("VIDEO_UEBERSCHRIFT_EN") if en else None) or t.get("VIDEO_UEBERSCHRIFT", "")) if liste else "")
