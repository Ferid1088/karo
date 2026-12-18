"""Deutsche Reste einer Seite mit dem Modell ins Englische bringen.

Das Wörterbuch (`i18n.py`) kennt feste Texte. Alles, was Karo oder der
Lehrplan-Dienst vorher auf Deutsch erzeugt und gespeichert hat — Lektionen,
Fragen, Erklärungen —, steht darin nicht. Ist Englisch gewählt, werden diese
Textstücke hier **nur zur Anzeige** übersetzt; gespeichert, bewertet und
verglichen wird weiter das Deutsche (Formularwerte und Attribute bleiben
unangetastet, nur sichtbarer Text ändert sich).

* Einmal übersetzt, immer aus dem Zwischenspeicher (`uebersetzung`): jeder Text
  kostet höchstens einen Modellaufruf.
* Was den Rechner verlässt, ist nur sichtbarer Seitentext, vorher mit `pii`
  geschwärzt; ein Text, in dem etwas geschwärzt würde, bleibt deutsch.
* Zahlen, Rechnungen und Einheiten müssen die Übersetzung unverändert
  überstehen — sonst gilt sie nicht und der Text bleibt deutsch.
* Fällt das Modell aus, bleibt die Seite deutsch (kurze Pause, kein Fehler).
"""
from __future__ import annotations

import hashlib
import html as _html
import logging
import re
import threading
import time

from . import config, db, pii
from .prompttexte import p as _p

log = logging.getLogger("karo.uebersetzung")

MAX_TEXTE = 60            # je Seite; mehr bleibt deutsch
MAX_ZEICHEN = 6000        # je Seite
_PAUSE_SEKUNDEN = 90
_pause_bis = 0.0
_lock = threading.Lock()

# Wörter, die im Englischen nicht vorkommen — ein einziger Treffer genügt.
_DEUTSCH = re.compile(
    r"\b(der|das|und|nicht|ist|du|dein|deine|deinen|wir|mit|ein|eine|einen|wie|"
    r"warum|wenn|auf|zu|von|den|dem|im|sie|bei|nur|noch|auch|aber|oder|wird|sind|"
    r"haben|kann|dass|ich|mir|dir|uns|gibt|jetzt|dann|weil|also|schon|wieder|"
    r"immer|sehr|viel|mehr|zum|zur|vom|beim|ins|ihr|weiter|diese|dieser|dieses|"
    r"welche|welcher|wofür|für|über|gleich|ja|nein|schau|gib|wähle)\b|[äöüß]",
    re.I)
_ZAHLEN = re.compile(r"\d+(?:[.,]\d+)?")
_SCHEMA = {"type": "object",
           "properties": {"texte": {"type": "array", "items": {"type": "string"}}},
           "required": ["texte"]}


def sieht_deutsch_aus(text: str) -> bool:
    t = text.strip()
    if len(t) < 8 or len(t.split()) < 2:
        return False
    return bool(_DEUTSCH.search(t))


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def _zahlen_gleich(de: str, en: str) -> bool:
    norm = lambda s: sorted(z.replace(",", ".") for z in _ZAHLEN.findall(s))  # noqa: E731
    return norm(de) == norm(en)


def _aus_speicher(sprache: str, texte: list[str]) -> dict[str, str]:
    if not texte:
        return {}
    hashes = {_hash(t): t for t in texte}
    marken = ",".join("?" * len(hashes))
    zeilen = db.q(f"SELECT de_hash, uebersetzt FROM uebersetzung "
                  f"WHERE sprache=? AND de_hash IN ({marken})", sprache, *hashes)
    return {hashes[z["de_hash"]]: z["uebersetzt"] for z in zeilen if z["de_hash"] in hashes}


def _speichern(sprache: str, paare: dict[str, str]) -> None:
    if not paare:
        return
    with db.tx() as c:
        for de, en in paare.items():
            c.execute("INSERT OR REPLACE INTO uebersetzung(sprache,de_hash,de,uebersetzt,created_at) "
                      "VALUES (?,?,?,?,?)", (sprache, _hash(de), de, en, db.now()))


def _modell(texte: list[str]) -> dict[str, str]:
    """Ein Aufruf für alle noch unbekannten Texte. Leeres Ergebnis bei jedem Fehler."""
    global _pause_bis
    if time.time() < _pause_bis:
        return {}
    from .ai import AIClient
    cfg = config.load_safe()
    try:
        antwort = AIClient.from_config(cfg, timeout=45).complete(
            "uebersetzung", "Texts (JSON array):\n" + _json(texte), _SCHEMA,
            system=_p("uebersetzung.md", "SYSTEM"), max_tokens=4000)
    except Exception as exc:  # noqa: BLE001 - Anzeige darf nie am Modell scheitern
        with _lock:
            _pause_bis = time.time() + _PAUSE_SEKUNDEN
        log.warning("Übersetzung nicht möglich (%s) — Seite bleibt deutsch", type(exc).__name__)
        return {}
    ergebnis = antwort.data.get("texte")
    if not isinstance(ergebnis, list) or len(ergebnis) != len(texte):
        log.warning("Übersetzung: Antwort passt nicht zur Anfrage")
        return {}
    aus: dict[str, str] = {}
    for de, en in zip(texte, ergebnis):
        if isinstance(en, str) and en.strip() and _zahlen_gleich(de, en) and len(en) < 4 * len(de) + 40:
            aus[de] = " ".join(en.split())
    return aus


def _json(texte: list[str]) -> str:
    import json
    return json.dumps(texte, ensure_ascii=False)


def uebersetze(texte: list[str], sprache: str = "en") -> dict[str, str]:
    """{deutsch: übersetzt} für alles, was übersetzbar ist (Speicher, sonst Modell)."""
    cfg = config.load_safe()
    brauchbar, rest = [], 0
    for t in dict.fromkeys(texte):                 # ohne Doppelte, Reihenfolge bleibt
        if pii.scrub(t, cfg.learner_name) != t:
            continue                               # Persönliches verlässt den Rechner nicht
        brauchbar.append(t)
    ergebnis = _aus_speicher(sprache, brauchbar)
    offen = [t for t in brauchbar if t not in ergebnis]
    if offen:
        neu = _modell(offen)
        _speichern(sprache, neu)
        ergebnis.update(neu)
    return ergebnis


_ROH = re.compile(r"<(script|style|textarea|code|pre)\b[^>]*>.*?</\1\s*>", re.S | re.I)
_TAG = re.compile(r"<[^>]*>", re.S)


def nachuebersetzen(html: str, sprache: str = "en") -> str:
    """Deutsche Textknoten einer (schon durch das Wörterbuch gelaufenen) Seite übersetzen."""
    if sprache != "en":
        return html
    geschuetzt: list[str] = []

    def schuetzen(m):
        geschuetzt.append(m.group(0))
        return f"\x00{len(geschuetzt) - 1}\x00"

    ohne = _ROH.sub(schuetzen, html)
    stuecke, pos = [], 0
    for tag in _TAG.finditer(ohne):
        stuecke.append(ohne[pos:tag.start()])
        stuecke.append(tag.group(0))
        pos = tag.end()
    stuecke.append(ohne[pos:])
    kandidaten: list[tuple[int, str]] = []
    gesamt = 0
    for i in range(0, len(stuecke), 2):          # gerade Stellen = Text zwischen Tags
        roh = stuecke[i]
        text = _html.unescape(roh).strip()
        if "\x00" in text or not sieht_deutsch_aus(text):
            continue
        if len(kandidaten) >= MAX_TEXTE or gesamt + len(text) > MAX_ZEICHEN:
            break
        kandidaten.append((i, text))
        gesamt += len(text)
    if not kandidaten:
        return html
    try:
        karte = uebersetze([t for _, t in kandidaten], sprache)
    except Exception:  # noqa: BLE001
        log.exception("Übersetzung der Seite übersprungen")
        return html
    for i, text in kandidaten:
        en = karte.get(text)
        if en:
            roh = stuecke[i]
            vorn = roh[:len(roh) - len(roh.lstrip())]
            hinten = roh[len(roh.rstrip()):]
            stuecke[i] = vorn + _html.escape(en, quote=False) + hinten
    aus = "".join(stuecke)
    return re.sub(r"\x00(\d+)\x00", lambda m: geschuetzt[int(m.group(1))], aus)
