"""/metrics: öffentlich lesbar, nur Zahlen, Routenvorlagen statt echter URLs."""


def test_metrics_ist_ohne_anmeldung_lesbar_und_zaehlt_routen(client):
    client.get("/health")
    client.get("/gibt-es-nicht-4711")
    r = client.get("/metrics")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    t = r.text
    assert "karo_up 1" in t
    assert 'karo_http_requests_total{method="GET",route="/health",status="2xx"}' in t
    # unbekannte Pfade bilden keine eigene Reihe (sonst wüchse die Zahl unbegrenzt)
    assert "gibt-es-nicht" not in t
    assert 'route="unbekannt"' in t
    assert "karo_http_request_duration_seconds_bucket" in t


def test_metrics_zeigt_auftraege_und_ki_aufrufe(client, app_env):
    db = app_env.db
    with db.tx() as c:
        c.execute("INSERT INTO job (type, state, created_at) VALUES ('x','wartend',?)",
                  (db.now(),))
        c.execute("INSERT INTO llm_call (purpose, backend, model, prompt, had_image,"
                  " schema_ok, tokens_in, tokens_out, cost_usd, duration_ms, created_at)"
                  " VALUES ('p','apimaster','glm',?,0,1,10,5,0.002,500,?)",
                  ("geheim", db.now()))
    t = client.get("/metrics").text
    assert 'karo_jobs{type="x",state="wartend"} 1' in t
    assert 'karo_llm_tokens_in_total{model="glm",purpose="p",ok="true"} 10' in t
    assert "geheim" not in t
