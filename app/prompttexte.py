"""Alle Prompt-Texte liegen in `app/prompt_texte/*.md`, nicht im Code.

Eine Datei gehört zu einem Modul (`prompts.md`, `teaching.md`, …) und besteht
aus Abschnitten:

    ## NAME
    Text mit {platzhaltern}

Der Code ruft `p("prompts.md", "NAME", platzhalter=wert)`. Nur Platzhalter, die
der Aufruf angibt, werden ersetzt; alles andere — auch geschweifte Klammern in
JSON-Beispielen — bleibt, wie es dasteht.

Eine Fassung unter `<DATA_DIR>/prompt_texte/<datei>` ersetzt einzelne
Abschnitte (Rest kommt aus der mitgelieferten Datei). Geändert wird sie ohne
Neustart: die Datei wird nach Änderungszeit neu gelesen. Kommentare
`<!-- … -->` werden entfernt. Ein Abschnitt mit dem Namen `NAME_EN` gilt bei
Sprache Englisch anstelle von `NAME`, wenn er existiert.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

from . import config

log = logging.getLogger("karo.prompttexte")

_MITGELIEFERT = Path(__file__).resolve().parent / "prompt_texte"
_cache: dict[str, tuple[int, dict[str, str]]] = {}
_PLATZHALTER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _lesen(datei: Path) -> dict[str, str]:
    text = re.sub(r"<!--.*?-->", "", datei.read_text(encoding="utf-8"), flags=re.S)
    abschnitte: dict[str, str] = {}
    name, zeilen = None, []
    for zeile in text.splitlines():
        if zeile.startswith("## "):
            if name:
                abschnitte[name] = "\n".join(zeilen).strip("\n")
            name, zeilen = zeile[3:].strip(), []
        elif name is not None:
            zeilen.append(zeile)
    if name:
        abschnitte[name] = "\n".join(zeilen).strip("\n")
    return abschnitte


def _datei(pfad: Path) -> dict[str, str]:
    try:
        stand = pfad.stat().st_mtime_ns
    except OSError:
        return {}
    gemerkt = _cache.get(str(pfad))
    if gemerkt and gemerkt[0] == stand:
        return gemerkt[1]
    try:
        inhalt = _lesen(pfad)
    except (OSError, UnicodeDecodeError) as exc:
        log.warning("Prompt-Datei %s nicht lesbar (%s)", pfad, type(exc).__name__)
        return {}
    _cache[str(pfad)] = (stand, inhalt)
    return inhalt


def abschnitte(datei: str) -> dict[str, str]:
    """Alle Abschnitte einer Datei: mitgelieferte, darüber die eigenen."""
    aus = dict(_datei(_MITGELIEFERT / datei))
    aus.update(_datei(config.DATA_DIR / "prompt_texte" / datei))
    return aus


def p(datei: str, name: str, **werte) -> str:
    """Abschnitt `name` aus `datei`, Platzhalter gefüllt. Fehlt er: KeyError."""
    alle = abschnitte(datei)
    vorlage = None
    try:
        from .i18n import aktuelle_sprache
        if aktuelle_sprache() == "en":
            vorlage = alle.get(name + "_EN")
    except Exception:  # noqa: BLE001
        vorlage = None
    if vorlage is None:
        vorlage = alle[name]
    return _PLATZHALTER.sub(
        lambda m: str(werte[m.group(1)]) if m.group(1) in werte else m.group(0), vorlage)
