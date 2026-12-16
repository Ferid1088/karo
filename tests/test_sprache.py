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
