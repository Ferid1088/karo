"""Langfuse-Beobachtung: aus ohne Schlüssel, geschwärzt, nie störend."""


def _call(db, c, **kw):
    werte = dict(purpose="test", backend="apimaster", model="glm-5.3-flash",
                 prompt="Frage", response_raw='{"a": 1}', schema_ok=1, error=None,
                 tokens_in=10, tokens_out=5, cost_usd=0.001, duration_ms=120)
    werte.update(kw)
    return c.execute(
        "INSERT INTO llm_call (purpose, backend, model, prompt, had_image, response_raw,"
        " schema_ok, error, tokens_in, tokens_out, cost_usd, duration_ms, created_at)"
        " VALUES (?,?,?,?,0,?,?,?,?,?,?,?,?)",
        (werte["purpose"], werte["backend"], werte["model"], werte["prompt"],
         werte["response_raw"], werte["schema_ok"], werte["error"], werte["tokens_in"],
         werte["tokens_out"], werte["cost_usd"], werte["duration_ms"], db.now())).lastrowid


def _lf():
    from app.observability import langfuse
    return langfuse


def test_ohne_schluessel_passiert_nichts(app_env, monkeypatch):
    langfuse, db = _lf(), app_env.db
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    app_env.db.init()
    gesendet = []
    monkeypatch.setattr(langfuse, "_senden", lambda b: gesendet.append(b))
    with db.tx() as c:
        cid = _call(db, c)
    langfuse.melden(cid)
    assert not langfuse.aktiv() and langfuse._QUEUE.empty() and not gesendet


def test_ereignisse_mit_und_ohne_inhalte(app_env):
    langfuse, db = _lf(), app_env.db
    app_env.db.init()
    with db.tx() as c:
        cid = _call(db, c, schema_ok=0, error="Felder fehlen")
    zeile = dict(db.q("SELECT * FROM llm_call WHERE id=?", cid)[0])
    mit = langfuse._ereignisse(zeile, True)[0]
    ohne = langfuse._ereignisse(zeile, False)[0]

    def werte(span):
        return {a["key"]: next(iter(a["value"].values())) for a in span["attributes"]}
    w, o = werte(mit), werte(ohne)
    assert mit["name"] == "test" and w["langfuse.observation.type"] == "generation"
    assert w["langfuse.observation.model.name"] == "glm-5.3-flash"
    assert w["langfuse.observation.level"] == "ERROR" and mit["status"]["code"] == 2
    assert w["langfuse.observation.status_message"] == "Felder fehlen"
    assert '"input": 10' in w["langfuse.observation.usage_details"]
    assert '"total": 0.001' in w["langfuse.observation.cost_details"]
    assert w["langfuse.observation.input"] == "Frage"
    assert "langfuse.observation.input" not in o and "langfuse.observation.output" not in o
    assert len(mit["traceId"]) == 32 and len(mit["spanId"]) == 16


def test_aktiv_reiht_ein_und_ein_fehler_stoert_nicht(app_env, monkeypatch):
    langfuse, db = _lf(), app_env.db
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")
    app_env.db.init()
    monkeypatch.setattr(langfuse, "_starten", lambda: None)   # kein Thread im Test
    while not langfuse._QUEUE.empty():
        langfuse._QUEUE.get_nowait()
    with db.tx() as c:
        cid = _call(db, c)
    langfuse.melden(cid)
    assert langfuse._QUEUE.qsize() == 1
    # Unerreichbares Ziel: _senden meldet False, wirft aber nie.
    monkeypatch.setattr("urllib.request.urlopen",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    assert langfuse._senden([langfuse._QUEUE.get_nowait()]) is False
    langfuse.melden(999999)      # unbekannte Kennung: still ignoriert
