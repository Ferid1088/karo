"""Themenliste als Zeilen: Lernweg-Haken, Archiv, Löschen, Herkunft, Suche."""
import re

from .test_app import csrf_from, einrichten, kind_modus_aktivieren


def _thema(app_env, label, fach="mathematik", doc=False, created="2026-12-01T10:00:00"):
    app_env.db.init()
    with app_env.db.tx() as c:
        did = None
        if doc:
            did = c.execute(
                "INSERT INTO document (sha256, source_name, stored_path, mime, subject, created_at) "
                "VALUES (?,?,?,?,?,?)", (label, f"{label}.jpg", "/x", "image/jpeg", fach, created)).lastrowid
        return c.execute(
            "INSERT INTO topic (subject, code, label, state, quelle_doc, sort, created_at) "
            "VALUES (?,?,?,?,?,0,?)", (fach, label.lower(), label, "aktiv", did, created)).lastrowid


def _kind(client, fake_llm):
    einrichten(client, fake_llm)
    kind_modus_aktivieren(client)


def _post(client, pfad, **felder):
    token = csrf_from(client.get("/lernen/mathematik").text)
    return client.post(pfad, data={"_csrf": token, **felder}, follow_redirects=False)


def test_zeilen_zeigen_herkunft_und_datum(client, fake_llm, app_env):
    _kind(client, fake_llm)
    _thema(app_env, "Brüche kürzen")
    _thema(app_env, "Textaufgaben", doc=True, created="2026-12-03T10:00:00")
    seite = client.get("/lernen/mathematik").text
    assert 'class="topic-row eingetragen' in seite
    assert 'class="topic-row aus-blatt' in seite
    assert "Hinzugefügt 03.12.2026" in seite
    # Neueste zuerst — auch in der Suchliste.
    assert seite.index("Textaufgaben") < seite.index("Brüche kürzen")
    assert '<datalist id="topic-suggest">' in seite
    assert "Schulblätter in" not in seite
    assert "ansehen oder ein Blatt hinzufügen" not in seite


def test_haken_blendet_thema_aus_dem_lernweg_aus(client, fake_llm, app_env):
    _kind(client, fake_llm)
    tid = _thema(app_env, "Brüche kürzen")
    from app.services import learning_hub
    assert any(t["id"] == tid for t in learning_hub.personal_topics(lernweg_only=True))
    r = _post(client, f"/lernen/{tid}/lernweg", sichtbar="0", fach="mathematik")
    assert r.status_code in (302, 303)
    assert not any(t["id"] == tid for t in learning_hub.personal_topics(lernweg_only=True))
    # In der Liste bleibt es, nur abgeblendet.
    assert 'nicht-im-weg' in client.get("/lernen/mathematik").text
    _post(client, f"/lernen/{tid}/lernweg", sichtbar="1", fach="mathematik")
    assert any(t["id"] == tid for t in learning_hub.personal_topics(lernweg_only=True))


def test_archivieren_zurueckholen_und_loeschen(client, fake_llm, app_env):
    _kind(client, fake_llm)
    tid = _thema(app_env, "Brüche kürzen")
    _post(client, f"/lernen/{tid}/archivieren", fach="mathematik")
    assert "Brüche kürzen" not in client.get("/lernen/mathematik").text
    archiv = client.get("/lernen/archiv")
    assert archiv.status_code == 200 and "Brüche kürzen" in archiv.text
    _post(client, f"/lernen/{tid}/zurueckholen", fach="archiv")
    assert "Brüche kürzen" in client.get("/lernen/mathematik").text
    _post(client, f"/lernen/{tid}/archivieren", fach="mathematik")
    _post(client, f"/lernen/{tid}/endgueltig-loeschen", fach="archiv")
    assert "Brüche kürzen" not in client.get("/lernen/archiv").text
    assert "Brüche kürzen" not in client.get("/lernen/mathematik").text


def test_archiv_ist_reiter_rechts_neben_dem_letzten_fach(client, fake_llm, app_env):
    _kind(client, fake_llm)
    seite = client.get("/lernen/chemie").text
    subnav = re.search(r'<nav class="sub-nav".*?</nav>', seite, re.S).group()
    assert subnav.index("/lernen/chemie") < subnav.index("/lernen/archiv")
    assert subnav.rstrip().endswith("Archiv</a>\n</nav>") or "Archiv</a>" in subnav


# --- Prüfungspläne: Themenliste mit Haken ---------------------------------

def _arbeit(client, app_env, themen):
    from app.services import exam
    app_env.config.update(klassenarbeit_kind=True)
    return exam.create_exam("2099-05-05", manual_topics=themen, subject="mathematik").exam_id


def test_plan_themen_mit_haken_und_nach_datum_sortiert(client, fake_llm, app_env):
    _kind(client, fake_llm)
    eid = _arbeit(client, app_env, "Brüche kürzen, Textaufgaben, Dezimalzahlen")
    with app_env.db.tx() as c:
        for i, label in enumerate(("Brüche kürzen", "Textaufgaben", "Dezimalzahlen")):
            c.execute("UPDATE topic SET created_at=? WHERE label=?", (f"2026-12-0{i+1}T10:00:00", label))
    seite = client.get("/klassenarbeit").text
    assert 'class="exam-themen-drop"' in seite
    assert "3 von 3 im Lernplan" in seite
    assert seite.index("Dezimalzahlen") < seite.index("Textaufgaben") < seite.index("Brüche kürzen")


def test_abgewaehltes_pruefungsthema_verschwindet_aus_den_lernschritten(client, fake_llm, app_env):
    _kind(client, fake_llm)
    eid = _arbeit(client, app_env, "Brüche kürzen, Textaufgaben")
    from app.services import learning_hub
    tid = next(t["id"] for t in learning_hub.exam_topics(eid) if t["label"] == "Textaufgaben")
    token = csrf_from(client.get("/klassenarbeit").text)
    r = client.post(f"/klassenarbeit/{eid}/thema/{tid}/lernplan",
                    data={"_csrf": token, "aktiv": "0", "weiter": "/klassenarbeit"},
                    follow_redirects=False)
    assert r.status_code in (302, 303)
    assert [t["label"] for t in learning_hub.exam_topics(eid)] == ["Brüche kürzen"]
    # In der Liste bleibt es, abgewählt und wieder anwählbar.
    seite = client.get("/klassenarbeit").text
    assert "1 von 2 im Lernplan" in seite and "abgewaehlt" in seite
    client.post(f"/klassenarbeit/{eid}/thema/{tid}/lernplan",
                data={"_csrf": token, "aktiv": "1", "weiter": "/klassenarbeit"})
    assert len(learning_hub.exam_topics(eid)) == 2


def test_detailseite_zeigt_themen_nach_hinzufuegedatum(client, fake_llm, app_env):
    _kind(client, fake_llm)
    eid = _arbeit(client, app_env, "Brüche kürzen, Textaufgaben, Dezimalzahlen")
    with app_env.db.tx() as c:
        for i, label in enumerate(("Brüche kürzen", "Textaufgaben", "Dezimalzahlen")):
            c.execute("UPDATE topic SET created_at=? WHERE label=?", (f"2026-12-0{i+1}T10:00:00", label))
    seite = client.get(f"/klassenarbeit/{eid}").text
    liste = seite[seite.index('class="exam-topic-list"'):]
    assert liste.index("Dezimalzahlen") < liste.index("Textaufgaben") < liste.index("Brüche kürzen")


# --- Unterthemen -------------------------------------------------------------

def test_unterthemen_nur_wenn_vorhanden_mit_haken(client, fake_llm, app_env):
    _kind(client, fake_llm)
    mit = _thema(app_env, "Einheiten umrechnen")
    _thema(app_env, "Brüche kürzen")
    seite = client.get("/lernen/mathematik").text
    # Ohne Unterthemen kein Reiter, keine Knöpfe zum Anlegen.
    assert "Unterthemen" not in seite and "topic-parts" not in seite
    with app_env.db.tx() as c:
        for i, name in enumerate(("Länge", "Gewicht", "Zeit")):
            c.execute("INSERT INTO topic_part (topic_id, label, position, created_at) VALUES (?,?,?,?)",
                      (mit, name, i, "2026-12-04T10:00:00"))
    seite = client.get("/lernen/mathematik").text
    assert seite.count('class="topic-parts"') == 1 and "3 von 3 aktiv" in seite
    assert "vorschlagen" not in seite and "Eigenes Unterthema" not in seite
    teil = app_env.db.q("SELECT id FROM topic_part WHERE label='Gewicht'")[0]["id"]
    _post(client, f"/lernen/{mit}/teil/{teil}/aktiv", aktiv="0", fach="mathematik")
    assert "2 von 3 aktiv" in client.get("/lernen/mathematik").text


def _teile_auto(monkeypatch):
    from app import config
    monkeypatch.setenv("KARO_TOPIC_TEILE_AUTO", "1")
    config.ops.cache_clear()


def test_unterthemen_entstehen_im_hintergrund(client, fake_llm, app_env, monkeypatch):
    _teile_auto(monkeypatch)
    from .conftest import run_jobs
    from app.services import learning_hub
    _kind(client, fake_llm)
    fake_llm.responses["thema_teile"] = {"teile": [{"titel": "Länge"}, {"titel": "Gewicht"}]}
    tid = learning_hub.create_topic("Einheiten umrechnen", "mathematik", modell=False)
    assert not app_env.db.q("SELECT 1 FROM topic_part WHERE topic_id=?", tid)   # nicht blockierend
    run_jobs(app_env, fake_llm)
    assert [r["label"] for r in app_env.db.q(
        "SELECT label FROM topic_part WHERE topic_id=? ORDER BY position", tid)] == ["Länge", "Gewicht"]
    assert "2 von 2 aktiv" in client.get("/lernen/mathematik").text


def test_unterthemen_fehler_blockiert_nichts(client, fake_llm, app_env, monkeypatch):
    _teile_auto(monkeypatch)
    from .conftest import run_jobs
    from app.services import learning_hub
    _kind(client, fake_llm)
    fake_llm.fail_auth = True
    tid = learning_hub.create_topic("Brüche kürzen", "mathematik", modell=False)
    run_jobs(app_env, fake_llm)
    assert not app_env.db.q("SELECT 1 FROM topic_part WHERE topic_id=?", tid)
    assert app_env.db.q1("SELECT teile_versucht_at FROM topic WHERE id=?", tid)["teile_versucht_at"]
    assert client.get("/lernen/mathematik").status_code == 200


# --- Neue Klassenarbeit als Pop-up, Themen auswählen und/oder eintippen --------

def test_neue_klassenarbeit_ist_ein_popup_auf_der_uebersicht(client, fake_llm, app_env):
    _kind(client, fake_llm)
    app_env.config.update(klassenarbeit_kind=True)
    _thema(app_env, "Brüche kürzen", created="2026-12-01T10:00:00")
    _thema(app_env, "Dezimalzahlen", created="2026-12-03T10:00:00")
    seite = client.get("/klassenarbeit").text
    assert '<dialog id="neue-arbeit-dialog"' in seite and "/* neu-offen */" not in seite
    # Auswahlliste: neueste zuerst, nach Fach filterbar.
    assert seite.index("Dezimalzahlen") < seite.index("Brüche kürzen")
    assert 'name="vorhandene"' in seite and 'data-fach="mathematik"' in seite
    # Der alte Link öffnet dieselbe Seite mit offenem Pop-up.
    assert "/* neu-offen */" in client.get("/klassenarbeit/neu").text


def test_klassenarbeit_aus_auswahl_und_eigenen_themen(client, fake_llm, app_env):
    from app.services import learning_hub
    _kind(client, fake_llm)
    app_env.config.update(klassenarbeit_kind=True)
    _thema(app_env, "Brüche kürzen")
    token = csrf_from(client.get("/klassenarbeit").text)
    r = client.post("/klassenarbeit", data={
        "_csrf": token, "exam_date": "2099-05-05", "fach": "mathematik",
        "vorhandene": ["Brüche kürzen"], "themen": "Textaufgaben, Brüche kürzen"},
        follow_redirects=False)
    assert r.status_code in (302, 303), r.text[:300]
    eid = app_env.db.q1("SELECT id FROM exam ORDER BY id DESC")["id"]
    assert sorted(t["label"] for t in learning_hub.exam_topics(eid)) == ["Brüche kürzen", "Textaufgaben"]


def test_neues_thema_ist_ein_popup_auf_der_fachseite(client, fake_llm, app_env):
    _kind(client, fake_llm)
    seite = client.get("/lernen/mathematik").text
    assert '<dialog id="neues-thema-dialog"' in seite and "/* neu-offen */" not in seite
    assert 'id="new-topic"' in seite and 'name="thema"' in seite
    # Der alte Link öffnet dieselbe Fachseite mit offenem Pop-up.
    offen = client.get("/lernen/neu?fach=mathematik").text
    assert "/* neu-offen */" in offen and 'class="topic-dialog" aria-labelledby="neues-thema-titel" open' in offen
    assert "Deine Themen in Mathematik" in offen
