"""Sprachschalter DE/EN: Menü und App englisch, Inhalte unverändert."""
from .test_app import einrichten, kind_modus_aktivieren
from app import i18n


def test_umschalter_setzt_cookie_und_leitet_lokal_um(client, fake_llm):
    einrichten(client, fake_llm)
    kind_modus_aktivieren(client)
    r = client.get("/sprache/en?ziel=/lernen", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/lernen"
    assert "karo_lang=en" in r.headers["set-cookie"]
    # Kein Umleitungsziel nach draussen.
    r = client.get("/sprache/en?ziel=//boese.example", follow_redirects=False)
    assert r.headers["location"] == "/"
    # Unbekannte Sprache setzt nichts.
    r = client.get("/sprache/fr", follow_redirects=False)
    assert "karo_lang" not in r.headers.get("set-cookie", "")


def test_menue_wird_englisch_und_aktive_sprache_markiert(client, fake_llm):
    einrichten(client, fake_llm)
    kind_modus_aktivieren(client)
    de = client.get("/lernen/mathematik").text
    assert ">Heute<" in de and ">Abmelden<" in de
    assert '<a href="/sprache/de?ziel=/lernen/mathematik" lang="de" hreflang="de" aria-current=true>' in de
    client.get("/sprache/en")
    en = client.get("/lernen/mathematik").text
    assert '<html lang="en"' in en
    assert ">Today<" in en and ">Log out<" in en and "Achievements" in en
    assert ">Heute<" not in en and ">Abmelden<" not in en
    assert 'lang="en" hreflang="en" aria-current=true' in en


def test_inhalte_bleiben_unveraendert(client, fake_llm, app_env):
    einrichten(client, fake_llm)
    kind_modus_aktivieren(client)
    app_env.db.init()
    with app_env.db.tx() as c:
        c.execute("INSERT INTO topic (subject, code, label, state, sort, created_at) "
                  "VALUES ('mathematik','x','Brüche kürzen','aktiv',0,'2026-12-01T10:00:00')")
    client.get("/sprache/en")
    seite = client.get("/lernen/mathematik").text
    assert "Brüche kürzen" in seite


def test_muster_mit_platzhaltern_und_geschuetzte_bereiche():
    i18n.neu_laden()
    html = ('<p> Hallo Max! </p><script>var s = "Heute";</script>'
            '<textarea>Heute</textarea><a title="Archiv">Heute</a>')
    out = i18n.uebersetze_html(html, "en")
    assert "Hello Max!" in out
    assert 'var s = "Heute";' in out and "<textarea>Heute</textarea>" in out
    assert 'title="Archive"' in out and ">Today</a>" in out
    assert i18n.uebersetze_html(html, "de") == html


# --- Umschalter überall, Wörterbuch für Skripte, Abdeckung ------------------------

def test_umschalter_ist_auch_ohne_kopfzeile_da(client, fake_llm):
    """Anmeldung, Einrichtung und Lernrunde haben keine Kopfzeile — der Umschalter
    steht dort frei oben rechts."""
    for pfad in ("/setup", "/login"):
        seite = client.get(pfad, follow_redirects=True).text
        assert "sprach-schalter" in seite and "/sprache/en?ziel=" in seite, pfad
    einrichten(client, fake_llm)
    client.post("/logout", follow_redirects=False)
    login = client.get("/login").text
    assert "sprach-schalter--frei" in login          # show_nav=False: freistehend


def test_umschalter_in_der_lernrunde_und_in_allen_bereichen(client, fake_llm, app_env):
    from app import topics
    from .conftest import csrf_from
    einrichten(client, fake_llm)
    app_env.config.update(adaptive_learning_enabled=True, learner_grade=6)
    topics.anlegen("Brüche addieren und subtrahieren", subject="mathematik")
    token = csrf_from(client.get("/eltern").text)
    runde = client.post("/lernen/adaptiv/start",
                        data={"_csrf": token, "thema": "Brüche addieren und subtrahieren"}).text
    assert "sprach-schalter" in runde
    for pfad in ("/eltern", "/hilfe", "/lernen", "/woche", "/klassenarbeit", "/vorbereitung", "/themen"):
        assert "sprach-schalter" in client.get(pfad, follow_redirects=True).text, pfad
    # Auch Sperr- und Fehlerseiten ohne Vorlage tragen ihn (die Middleware ergänzt ihn).
    for pfad in ("/lernen", "/lernen/mathematik", "/klassenarbeit/1/lernen", "/gibt-es-nicht"):
        r = client.get(pfad, follow_redirects=True)
        if "text/html" in r.headers.get("content-type", ""):
            assert "sprach-schalter" in r.text, (pfad, r.status_code)


def test_schalter_wird_nur_an_fehler_und_sperrseiten_ergaenzt():
    sperre = "<h1>Nur ansehen</h1><p>Text</p>"
    mit = i18n.schalter_ergaenzen(sperre, 403, "/lernen", "a=1", "de")
    assert "sprach-schalter" in mit and "/sprache/en?ziel=%2Flernen%3Fa%3D1" in mit
    assert 'lang="en" hreflang="en" aria-current="true"' in i18n.schalter_ergaenzen(sperre, 500, "/x", "", "en")
    # Erzeugtes Lernmaterial (ganzes Dokument, Status 200) bleibt byte-genau.
    material = "<!doctype html><html><body><p>Lektion</p></body></html>"
    assert i18n.schalter_ergaenzen(material, 200, "/x/inhalt", "", "de") == material
    fragment = "<div>Teilstück, per Skript nachgeladen</div>"
    assert i18n.schalter_ergaenzen(fragment, 200, "/bericht", "", "de") == fragment
    schon = '<div class="sprach-schalter"></div>'
    assert i18n.schalter_ergaenzen(schon, 403, "/", "", "de") == schon


def test_skript_wird_nur_bei_englisch_geladen_und_woerterbuch_kommt_vom_server(client, fake_llm):
    einrichten(client, fake_llm)
    assert "/static/i18n.js" not in client.get("/hilfe").text
    assert client.get("/sprache/woerterbuch.json").json() == {"fest": {}, "muster": []}   # Deutsch: leer
    client.get("/sprache/en")
    assert "/static/i18n.js" in client.get("/hilfe").text
    d = client.get("/sprache/woerterbuch.json").json()
    assert d["fest"]["Bericht wird geladen."] == "Loading report."
    assert any(de == "Thema auswählen: {}" for de, _ in d["muster"])
    assert all("{}" not in k for k in d["fest"])


def test_muster_mit_leerem_teil():
    i18n.neu_laden()
    assert i18n._uebersetze_text("1 Inhalt ohne gültiges Fach", "en") == "1 item without a valid subject"
    assert i18n._uebersetze_text("3 Inhalte ohne gültiges Fach", "en") == "3 items without a valid subject"


def _unuebersetzt(html):
    import re
    tag = re.compile(r"<[^>]*>", re.S)
    attr = re.compile(r'\b(?:title|aria-label|placeholder|alt|data-confirm|data-label)="([^"]*)"')
    deutsch = re.compile(r"[äöüÄÖÜß]|\b(und|der|das|nicht|mit|für|ist|eine|dein|deine|du|zu|im|auf|noch|kein|keine|bitte|oder|wenn|hier|dann|auch|nach|wird|sind)\b", re.I)
    ohne = i18n._ROH_BLOCK.sub(lambda m: "{}" if m.group(1).lower() in ("code", "pre") else "", html)
    teile, pos = [], 0
    for t in tag.finditer(ohne):
        teile.append(ohne[pos:t.start()]); teile += attr.findall(t.group(0)); pos = t.end()
    teile.append(ohne[pos:])
    fehlend = []
    for t in teile:
        k = " ".join(t.split())
        kk = k.replace("{}", "\x000\x00")
        if k and i18n._BUCHSTABE.search(k) and deutsch.search(k) and i18n._uebersetze_text(kk, "en") == kk:
            fehlend.append(k)
    return fehlend


#: Namen von Themen und Marken sind Inhalt, keine Oberfläche.
_INHALT = {"Brüche addieren und subtrahieren", "Brüche mit verschiedenen Nennern addieren",
           "BRUCHE.ADDIEREN.UND.SUBTRAHIEREN", "Grundschulkönig"}


def test_die_oberflaeche_ist_vollstaendig_uebersetzt(client, fake_llm, app_env):
    """Jede Hauptseite — Eltern- und Kinderbereich, Hilfe, Einrichtung — hat im
    Englischen keinen deutschen Oberflächentext mehr. Kommt eine Seite oder ein
    Text dazu, steht die Übersetzung in app/locales/en.json."""
    from fastapi.routing import APIRoute
    from app import topics
    i18n.neu_laden()
    client.get("/sprache/en")
    fehlend = {}
    for pfad in ("/setup", "/login", "/hilfe"):
        for k in _unuebersetzt(client.get(pfad, follow_redirects=True).text):
            fehlend.setdefault(k, pfad)
    einrichten(client, fake_llm)
    app_env.config.update(adaptive_learning_enabled=True, learner_grade=6)
    topics.anlegen("Brüche addieren und subtrahieren", subject="mathematik")
    routen = sorted({r.path for r in app_env.main.app.routes if isinstance(r, APIRoute)
                     and "GET" in r.methods and "{" not in r.path
                     and not r.path.startswith(("/static", "/sprache", "/logout", "/metrics", "/health"))})
    for modus in ("eltern", "kind"):
        if modus == "kind":
            kind_modus_aktivieren(client)
        for pfad in routen:
            r = client.get(pfad, follow_redirects=True)
            if r.status_code == 200 and "text/html" in r.headers.get("content-type", ""):
                # Die Seite ist schon vom Server übersetzt — was noch deutsch ist, fehlt im Wörterbuch.
                for k in _unuebersetzt(r.text):
                    fehlend.setdefault(k, f"{modus} {pfad}")
    fehlend = {k: v for k, v in fehlend.items()
               if not any(n in k for n in _INHALT) and not k.startswith("❤️")}
    assert not fehlend, "\n".join(f"{v}: {k[:120]}" for k, v in sorted(fehlend.items(), key=lambda x: x[1]))


def test_platzhalter_im_textfeld_wird_uebersetzt_der_inhalt_nicht():
    from app import i18n
    html = '<textarea placeholder="Schreib hier …">Schreib hier …</textarea>'
    aus = i18n.uebersetze_html(html, "en")
    assert 'placeholder="Write here …"' in aus and ">Schreib hier …<" in aus


def test_umschalten_auf_einer_nur_post_adresse_endet_nicht_in_405(client):
    r = client.get("/sprache/en", params={"ziel": "/lernen/adaptiv/frage"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    r = client.get("/sprache/en", params={"ziel": "/health"}, follow_redirects=False)
    assert r.headers["location"] == "/health"
