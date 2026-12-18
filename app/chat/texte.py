"""Die Texte des Kinder-Chats — aus einer Datei, nicht aus dem Code.

`app/prompt_texte/kinder_chat.md` enthält System-Prompt, Stufen-Hinweise und
alle festen Antworten. Eine Fassung unter `<DATA_DIR>/prompt_texte/` hat
Vorrang: Eltern ändern den Text dort, ein Update überschreibt ihn nicht. Die
Datei wird bei jedem Aufruf neu gelesen (nach Änderungszeit zwischengespeichert),
ein Neustart ist nicht nötig.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

from .. import config

log = logging.getLogger("karo.chat")

DATEI = "kinder_chat.md"
_STANDARD = Path(__file__).resolve().parent.parent / "prompt_texte" / DATEI
_cache: dict[str, tuple[int, dict[str, str]]] = {}


def pfad() -> Path:
    eigene = config.DATA_DIR / "prompt_texte" / DATEI
    return eigene if eigene.is_file() else _STANDARD


def _lesen(datei: Path) -> dict[str, str]:
    text = datei.read_text(encoding="utf-8")
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    abschnitte: dict[str, str] = {}
    name = None
    zeilen: list[str] = []
    for zeile in text.splitlines():
        if zeile.startswith("## "):
            if name:
                abschnitte[name] = "\n".join(zeilen).strip()
            name, zeilen = zeile[3:].strip().upper(), []
        elif name:
            zeilen.append(zeile)
    if name:
        abschnitte[name] = "\n".join(zeilen).strip()
    return abschnitte


def laden() -> dict[str, str]:
    """Alle Abschnitte. Fehlt etwas Wichtiges, gilt die mitgelieferte Datei."""
    datei = pfad()
    try:
        stand = datei.stat().st_mtime_ns
        gemerkt = _cache.get(str(datei))
        if gemerkt and gemerkt[0] == stand:
            return gemerkt[1]
        abschnitte = _lesen(datei)
        if "SYSTEM" not in abschnitte:
            raise ValueError("Abschnitt SYSTEM fehlt")
        if datei != _STANDARD:      # fehlende Abschnitte kommen aus der mitgelieferten Datei
            abschnitte = {**_lesen(_STANDARD), **abschnitte}
        _cache[str(datei)] = (stand, abschnitte)
        return abschnitte
    except (OSError, ValueError) as exc:
        log.warning("Chat-Texte in %s unbrauchbar (%s) — mitgelieferte Fassung", datei, exc)
        return _lesen(_STANDARD)


def stufe_name(klasse: int) -> str:
    if klasse <= 2:
        return "STUFE_1_2"
    if klasse <= 4:
        return "STUFE_3_4"
    if klasse <= 6:
        return "STUFE_5_6"
    if klasse <= 9:
        return "STUFE_7_9"
    return "STUFE_10_13"


class _Offen(dict):
    def __missing__(self, key):          # unbekannter Platzhalter bleibt stehen
        return "{" + key + "}"


def fuellen(vorlage: str, **werte) -> str:
    return vorlage.format_map(_Offen(werte))


def beispielfragen() -> list[str]:
    return [z.strip() for z in laden().get("BEISPIELFRAGEN", "").splitlines() if z.strip()]
