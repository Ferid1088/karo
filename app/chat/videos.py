"""Videovorschläge für den Kinder-Chat — deutsch, aus freigegebenen Kanälen.

Das Modell nennt nur **Stichwörter** (`video_suche`). Alles Weitere macht dieser
Code, damit nie eine erfundene Adresse beim Kind landet:

* Die Kanäle stehen in `prompt_texte/kinder_chat.md` (Abschnitt `VIDEO_KANAELE`):
  Name | Fächer | Klassen. Es kommen nur Kanäle vor, die zu Fach und Klasse passen.
* **Mit `YOUTUBE_API_KEY`** (YouTube Data API v3) werden echte Videos gesucht —
  deutschsprachig, `safeSearch=strict` — und nur Treffer aus diesen Kanälen
  behalten. Karo zeigt Titel, Kanal und den Link `youtube.com/watch?v=<ID>`;
  die ID wird geprüft.
* **Ohne Schlüssel** gibt es je Kanal einen Suchlink („Stichwort + Kanalname“).
  Welche Videos YouTube dann zeigt, bestimmt YouTube.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import urllib.parse
import urllib.request

from .. import config
from . import texte

log = logging.getLogger("karo.chat")

_SUCHE_ERLAUBT = re.compile(r"[^\w äöüÄÖÜß+\-]", re.UNICODE)
_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_CACHE: dict[str, tuple[float, list]] = {}
_CACHE_SEKUNDEN = 24 * 3600


def stichwoerter(suche) -> str:
    return " ".join(_SUCHE_ERLAUBT.sub(" ", str(suche or "")).split())[:80]


def kanaele(fach_schluessel: str, klasse: int, sprache: str = "de") -> list[str]:
    """Kanalnamen, die zu Fach und Klasse passen — in der Reihenfolge der Datei,
    fachspezifische zuerst."""
    spezifisch, allgemein = [], []
    for zeile in (texte.laden().get("VIDEO_KANAELE_EN") if sprache == "en" else None) or texte.laden().get("VIDEO_KANAELE", "").splitlines():
        teile = [t.strip() for t in zeile.split("|")]
        if len(teile) != 3 or zeile.lstrip().startswith("#"):
            continue
        name, faecher, klassen = teile
        try:
            von, bis = (int(x) for x in klassen.split("-"))
        except ValueError:
            continue
        if not von <= klasse <= bis:
            continue
        liste = [f.strip().lower() for f in faecher.split(",")]
        if "*" in liste:
            allgemein.append(name)
        elif (fach_schluessel or "").lower() in liste:
            spezifisch.append(name)
    return spezifisch + allgemein


def _suchlinks(suche: str, namen: list[str], vorlage: str) -> list[dict]:
    return [{"titel": f"{suche} – {n}", "kanal": n, "art": "suche",
             "url": vorlage.replace("{suche}", urllib.parse.quote_plus(f"{suche} {n}"))}
            for n in namen[:3]]


def _api_videos(suche: str, namen: list[str], schluessel: str, sprache: str = "de") -> list[dict]:
    zeit, treffer = _CACHE.get(sprache + suche, (0.0, None))
    if treffer is None or time.time() - zeit > _CACHE_SEKUNDEN:
        abfrage = urllib.parse.urlencode({
            "part": "snippet", "type": "video", "maxResults": 15, "q": f"{suche} explained for kids" if sprache == "en" else f"{suche} erklärt",
            "relevanceLanguage": sprache, "regionCode": "US" if sprache == "en" else "DE", "safeSearch": "strict",
            "videoEmbeddable": "true", "key": schluessel})
        req = urllib.request.Request("https://www.googleapis.com/youtube/v3/search?" + abfrage)
        with urllib.request.urlopen(req, timeout=6) as r:   # noqa: S310
            treffer = json.loads(r.read().decode("utf-8")).get("items") or []
        _CACHE[sprache + suche] = (time.time(), treffer)
    erlaubt = [n.lower() for n in namen]
    aus: list[dict] = []
    for t in treffer:
        vid = (t.get("id") or {}).get("videoId") or ""
        sn = t.get("snippet") or {}
        kanal = str(sn.get("channelTitle") or "")
        if not _ID.match(vid) or not any(n in kanal.lower() or kanal.lower() in n for n in erlaubt):
            continue
        aus.append({"titel": " ".join(str(sn.get("title") or "").split())[:100], "kanal": kanal[:60],
                    "art": "video", "url": f"https://www.youtube.com/watch?v={vid}"})
        if len(aus) == 3:
            break
    return aus


def vorschlaege(suche, fach_schluessel: str, klasse: int, sprache: str = "de") -> list[dict]:
    """Bis zu drei Einträge `{titel, kanal, url, art}`; leer, wenn abgeschaltet. Wirft nie."""
    try:
        if not config.load_safe().chat_video_links:
            return []
        s = stichwoerter(suche)
        namen = kanaele(fach_schluessel, klasse, sprache)
        if not s or not namen:
            return []
        schluessel = os.environ.get("YOUTUBE_API_KEY", "").strip()
        if schluessel:
            try:
                echte = _api_videos(s, namen, schluessel, sprache)
                if echte:
                    return echte
            except Exception as exc:  # noqa: BLE001 - dann eben Suchlinks
                log.warning("YouTube-Suche fehlgeschlagen (%s) — Suchlinks", type(exc).__name__)
        return _suchlinks(s, namen, config.ops().chat_video_url)
    except Exception:  # noqa: BLE001
        log.debug("Videovorschläge übersprungen", exc_info=True)
        return []
