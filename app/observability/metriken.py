"""Metriken im Prometheus-Textformat (`GET /metrics`) — ohne Zusatzpaket.

Zwei Quellen:

* **Anfragen** zählt die Middleware im Speicher mit (`anfrage`): Anzahl und
  Dauer je Methode, Routenvorlage (`/lernen/{id}`, nie die echte URL — sonst
  wüchse die Zahl der Reihen mit jeder ID) und Statusklasse.
* **Betrieb** liest `render()` beim Abruf aus der Datenbank: Aufträge je
  Zustand, KI-Aufrufe je Modell (Anzahl, Fehler, Tokens, Kosten, Dauer).
  Das sind Summen über die ganze Zeit; Prometheus bildet daraus Raten.

Es stehen keine Inhalte und keine Namen darin, nur Zahlen und technische
Bezeichner. Die Anfrage-Zähler beginnen nach jedem Neustart bei null —
Prometheus rechnet das mit `rate()` heraus.
"""

from __future__ import annotations

import logging
import threading
import time

from .. import db

log = logging.getLogger("karo.metriken")

#: Obergrenzen der Dauer-Eimer in Sekunden (Prometheus-Histogramm).
_EIMER = (0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)

_lock = threading.Lock()
_anzahl: dict[tuple[str, str, str], int] = {}
_dauer: dict[tuple[str, str], list] = {}   # (methode, route) -> [eimer..., +Inf, summe]
_start = time.time()


def route_von(scope: dict) -> str:
    """Die Routenvorlage der Anfrage; unbekannte Pfade fallen auf „unbekannt"."""
    route = scope.get("route")
    pfad = getattr(route, "path", None)
    return pfad if isinstance(pfad, str) and pfad else "unbekannt"


def anfrage(methode: str, route: str, status: int, sekunden: float) -> None:
    """Eine fertige Anfrage verbuchen. Wirft nie."""
    try:
        klasse = f"{int(status) // 100}xx"
        with _lock:
            k = (methode, route, klasse)
            _anzahl[k] = _anzahl.get(k, 0) + 1
            h = _dauer.setdefault((methode, route), [0] * (len(_EIMER) + 1) + [0.0])
            for i, grenze in enumerate(_EIMER):
                if sekunden <= grenze:
                    h[i] += 1
            h[len(_EIMER)] += 1          # +Inf = Gesamtzahl
            h[-1] += sekunden
    except Exception:  # noqa: BLE001 - Messen darf nie stören
        pass


def _l(wert) -> str:
    """Label-Wert für das Textformat maskieren."""
    return (str(wert if wert is not None else "").replace("\\", "\\\\")
            .replace('"', '\\"').replace("\n", " "))


def _zeile(name: str, labels: dict, wert) -> str:
    teile = ",".join(f'{k}="{_l(v)}"' for k, v in labels.items())
    return f"{name}{{{teile}}} {wert}" if teile else f"{name} {wert}"


def _kopf(z: list, name: str, art: str, hilfe: str) -> None:
    z.append(f"# HELP {name} {hilfe}")
    z.append(f"# TYPE {name} {art}")


def render() -> str:
    z: list[str] = []
    _kopf(z, "karo_up", "gauge", "Karo läuft")
    z.append("karo_up 1")
    _kopf(z, "karo_process_uptime_seconds", "gauge", "Sekunden seit Prozessstart")
    z.append(f"karo_process_uptime_seconds {time.time() - _start:.0f}")

    with _lock:
        anzahl = dict(_anzahl)
        dauer = {k: list(v) for k, v in _dauer.items()}
    _kopf(z, "karo_http_requests_total", "counter", "Anfragen je Route und Statusklasse")
    for (m, r, s), n in sorted(anzahl.items()):
        z.append(_zeile("karo_http_requests_total",
                        {"method": m, "route": r, "status": s}, n))
    _kopf(z, "karo_http_request_duration_seconds", "histogram", "Antwortzeit je Route")
    for (m, r), h in sorted(dauer.items()):
        for i, grenze in enumerate(_EIMER):
            z.append(_zeile("karo_http_request_duration_seconds_bucket",
                            {"method": m, "route": r, "le": grenze}, h[i]))
        z.append(_zeile("karo_http_request_duration_seconds_bucket",
                        {"method": m, "route": r, "le": "+Inf"}, h[len(_EIMER)]))
        z.append(_zeile("karo_http_request_duration_seconds_sum",
                        {"method": m, "route": r}, f"{h[-1]:.6f}"))
        z.append(_zeile("karo_http_request_duration_seconds_count",
                        {"method": m, "route": r}, h[len(_EIMER)]))

    try:
        _kopf(z, "karo_jobs", "gauge", "Aufträge in der Warteschlange je Art und Zustand")
        for r in db.q("SELECT type, state, COUNT(*) AS n FROM job GROUP BY type, state"):
            z.append(_zeile("karo_jobs", {"type": r["type"], "state": r["state"]}, r["n"]))

        _kopf(z, "karo_job_oldest_waiting_seconds", "gauge",
              "Alter des ältesten wartenden Auftrags")
        alt = db.q("SELECT MIN(created_at) AS t FROM job WHERE state='wartend'")
        sek = 0
        if alt and alt[0]["t"]:
            try:
                from datetime import datetime, timezone
                t = datetime.fromisoformat(str(alt[0]["t"]).replace("Z", "+00:00"))
                if t.tzinfo is None:
                    t = t.replace(tzinfo=timezone.utc)
                sek = max(0, int((datetime.now(timezone.utc) - t).total_seconds()))
            except ValueError:
                sek = 0
        z.append(f"karo_job_oldest_waiting_seconds {sek}")

        ki = db.q("""SELECT COALESCE(model,'') AS model, COALESCE(purpose,'') AS purpose,
                            schema_ok AS ok, COUNT(*) AS n,
                            COALESCE(SUM(tokens_in),0) AS tin,
                            COALESCE(SUM(tokens_out),0) AS tout,
                            COALESCE(SUM(cost_usd),0) AS kosten,
                            COALESCE(SUM(duration_ms),0) AS ms
                     FROM llm_call GROUP BY model, purpose, schema_ok""")
        for name, art, hilfe, feld, skal in (
                ("karo_llm_calls_total", "counter", "KI-Aufrufe", "n", 1),
                ("karo_llm_tokens_in_total", "counter", "Eingabe-Tokens", "tin", 1),
                ("karo_llm_tokens_out_total", "counter", "Ausgabe-Tokens", "tout", 1),
                ("karo_llm_cost_usd_total", "counter", "Kosten in USD", "kosten", 1),
                ("karo_llm_duration_seconds_total", "counter",
                 "Summe der Aufrufdauer", "ms", 0.001)):
            _kopf(z, name, art, hilfe)
            for r in ki:
                z.append(_zeile(name, {"model": r["model"], "purpose": r["purpose"],
                                       "ok": "true" if r["ok"] else "false"},
                                round(float(r[feld]) * skal, 6)))
    except Exception:  # noqa: BLE001 - kaputte Datenbank: Rest trotzdem ausliefern
        log.debug("Betriebsmetriken nicht lesbar", exc_info=True)
        _kopf(z, "karo_metrics_db_error", "gauge", "Datenbank für Metriken nicht lesbar")
        z.append("karo_metrics_db_error 1")
    return "\n".join(z) + "\n"
