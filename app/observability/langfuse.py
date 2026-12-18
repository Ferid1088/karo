"""Langfuse-Anbindung: KI-Aufrufe als „Generations“ beobachten.

Aus, solange `LANGFUSE_PUBLIC_KEY` und `LANGFUSE_SECRET_KEY` fehlen — dann
passiert nichts, auch kein Netzwerkzugriff. Gesendet wird, was ohnehin im
Audit-Protokoll (`llm_call`) steht: Prompt und Antwort sind dort schon
geschwärzt, Dokumentenscans (`audit_prompt`) nur als Hash. Mit
`langfuse_inhalte = false` gehen nur Zweck, Modell, Dauer, Tokens, Kosten
und Fehlerstatus hinaus.

Der Versand läuft in einem Hintergrund-Thread über die OTLP-Schnittstelle von Langfuse
(OpenTelemetry, `POST /api/public/otel/v1/traces`, Basic-Auth). Er blockiert nie einen Aufruf und
wirft nie: ein nicht erreichbares Langfuse darf Karo nicht stören.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import queue
import threading
import time
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

from .. import config, db

log = logging.getLogger("karo.langfuse")

_QUEUE: "queue.Queue[dict]" = queue.Queue(maxsize=500)
_thread: threading.Thread | None = None
_lock = threading.Lock()
_gewarnt = False


def _schluessel() -> tuple[str, str] | None:
    pub = os.environ.get("LANGFUSE_PUBLIC_KEY", "").strip()
    sec = os.environ.get("LANGFUSE_SECRET_KEY", "").strip()
    return (pub, sec) if pub and sec else None


def aktiv() -> bool:
    return _schluessel() is not None


def melden(call_id: int) -> None:
    """Reiht den (fertigen) `llm_call` für Langfuse ein. Wirft nie."""
    try:
        if not aktiv():
            return
        zeilen = db.q("SELECT * FROM llm_call WHERE id=?", call_id)
        if not zeilen:
            return
        _einreihen(_ereignisse(dict(zeilen[0]), config.ops().langfuse_inhalte))
        _starten()
    except Exception:  # noqa: BLE001 - Beobachtung darf nie stören
        log.debug("Langfuse-Meldung übersprungen", exc_info=True)


def _attr(key: str, wert) -> dict:
    if isinstance(wert, bool):
        return {"key": key, "value": {"boolValue": wert}}
    if isinstance(wert, int):
        return {"key": key, "value": {"intValue": str(wert)}}
    return {"key": key, "value": {"stringValue": str(wert)}}


def _ereignisse(z: dict, inhalte: bool) -> list[dict]:
    """Ein KI-Aufruf als OpenTelemetry-Span (Langfuse-Typ „generation“).

    Die frühere Ingestion-API nimmt seit dem 16.11.2026 keine Traces mehr an;
    der Weg ist OTLP/JSON nach `/api/public/otel/v1/traces`.
    """
    ende = datetime.now(timezone.utc)
    dauer_ms = int(z.get("duration_ms") or 0)
    start = ende - timedelta(milliseconds=dauer_ms)
    erfolg = bool(z.get("schema_ok"))
    name = z.get("purpose") or "ki-aufruf"
    attrs = [
        _attr("langfuse.observation.type", "generation"),
        _attr("langfuse.trace.name", name),
        _attr("langfuse.observation.model.name", z.get("model") or ""),
        _attr("gen_ai.request.model", z.get("model") or ""),
        _attr("langfuse.observation.level", "DEFAULT" if erfolg else "ERROR"),
        _attr("langfuse.observation.usage_details", json.dumps({
            "input": int(z.get("tokens_in") or 0),
            "output": int(z.get("tokens_out") or 0)})),
        _attr("langfuse.observation.metadata.backend", z.get("backend") or ""),
        _attr("langfuse.observation.metadata.call_id", int(z.get("id") or 0)),
        _attr("langfuse.observation.metadata.schema_ok", erfolg),
        _attr("langfuse.trace.tags", json.dumps(["karo", str(z.get("backend") or "")])),
    ]
    if z.get("cost_usd") is not None:
        attrs.append(_attr("langfuse.observation.cost_details",
                           json.dumps({"total": float(z["cost_usd"])})))
    if z.get("error"):
        attrs.append(_attr("langfuse.observation.status_message",
                           str(z["error"])[:500]))
    if inhalte:
        attrs.append(_attr("langfuse.observation.input", z.get("prompt") or ""))
        attrs.append(_attr("langfuse.observation.output", z.get("response_raw") or ""))
    span = {
        "traceId": uuid.uuid4().hex, "spanId": uuid.uuid4().hex[:16],
        "name": name, "kind": 1,
        "startTimeUnixNano": str(int(start.timestamp() * 1e9)),
        "endTimeUnixNano": str(int(ende.timestamp() * 1e9)),
        "attributes": attrs,
        "status": {"code": 1 if erfolg else 2,
                   "message": str(z.get("error") or "")[:200]},
    }
    return [span]


def _einreihen(ereignisse: list[dict]) -> None:
    for e in ereignisse:
        try:
            _QUEUE.put_nowait(e)
        except queue.Full:   # lieber Daten verlieren als die App ausbremsen
            return


def _starten() -> None:
    global _thread
    with _lock:
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_schleife, name="langfuse",
                                       daemon=True)
            _thread.start()


def _schleife() -> None:
    while True:
        batch = [_QUEUE.get()]
        try:
            while len(batch) < 50:
                batch.append(_QUEUE.get(timeout=1.0))
        except queue.Empty:
            pass
        _senden(batch)


def _senden(batch: list[dict]) -> bool:
    global _gewarnt
    schluessel = _schluessel()
    if not schluessel:
        return False
    host = (config.ops().langfuse_host or "").rstrip("/")
    auth = base64.b64encode(f"{schluessel[0]}:{schluessel[1]}".encode()).decode()
    req = urllib.request.Request(
        f"{host}/api/public/otel/v1/traces",
        data=json.dumps({"resourceSpans": [{
            "resource": {"attributes": [_attr("service.name", "karo")]},
            "scopeSpans": [{"scope": {"name": "karo"}, "spans": batch}],
        }]}, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Basic {auth}",
                 "Content-Type": "application/json",
                 "x-langfuse-ingestion-version": "4"},
        method="POST")
    letzter = None
    for versuch in (1, 2):                      # ein zweiter Versuch fängt kurze Aussetzer ab
        try:
            with urllib.request.urlopen(req, timeout=15) as r:   # noqa: S310
                r.read()
            return True
        except Exception as exc:  # noqa: BLE001
            letzter = exc
            if versuch == 1:
                time.sleep(2)
    _warnen(letzter)
    return False


_letzte_warnung = 0.0


def _warnen(exc) -> None:
    """Jeden Fehlschlag sichtbar machen (höchstens einmal pro Minute), mit Status und Antwort."""
    global _gewarnt, _letzte_warnung
    jetzt = time.time()
    if jetzt - _letzte_warnung < 60:
        return
    _letzte_warnung = jetzt
    _gewarnt = True
    detail = type(exc).__name__
    code = getattr(exc, "code", None)
    if code is not None:
        try:
            detail += f" {code}: {exc.read()[:200].decode('utf-8', 'replace')}"
        except Exception:  # noqa: BLE001
            detail += f" {code}"
    elif str(exc):
        detail += f": {str(exc)[:120]}"
    log.warning("Langfuse nicht erreichbar (%s) — Beobachtung läuft still weiter", detail)
