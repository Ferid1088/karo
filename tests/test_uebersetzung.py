"""Deutsche Reste einer Seite werden bei Sprache EN mit dem Modell übersetzt."""


def _seite():
    return ('<html><body><h2>Ist 5 * 3 * 2 dasselbe wie 2 * 3 * 5?</h2>'
            '<p>Ja — dieselben Würfelchen, nur andere Reihenfolge beim Malnehmen. 30 cm³ bleiben 30 cm³.</p>'
            '<input type="radio" value="Ja, das stimmt">'
            '<script>var x = "Das ist nicht übersetzt";</script></body></html>')


def test_deutsche_textknoten_werden_uebersetzt_werte_und_skripte_nicht(client, monkeypatch):
    from app import uebersetzung
    aufrufe = []

    def modell(texte):
        aufrufe.append(list(texte))
        return {t: ("Is 5 * 3 * 2 the same as 2 * 3 * 5?" if t.startswith("Ist") else
                    "Yes — the same little cubes, only the order of multiplying differs. 30 cm³ stay 30 cm³.")
                for t in texte}
    monkeypatch.setattr(uebersetzung, "_modell", modell)
    aus = uebersetzung.nachuebersetzen(_seite(), "en")
    assert "Is 5 * 3 * 2 the same" in aus and "the same little cubes" in aus
    assert 'value="Ja, das stimmt"' in aus and "Das ist nicht übersetzt" in aus
    # zweites Mal: aus dem Speicher, kein neuer Modellaufruf
    uebersetzung.nachuebersetzen(_seite(), "en")
    assert len(aufrufe) == 1


def test_veraenderte_zahlen_machen_die_uebersetzung_ungueltig(client, monkeypatch):
    from app import uebersetzung
    class Antwort:
        data = {"texte": ["Is 5 * 3 * 3 the same as 2 * 3 * 5?"]}

    class Client:
        def complete(self, *a, **k):
            return Antwort()
    monkeypatch.setattr("app.ai.AIClient.from_config", lambda *a, **k: Client())
    aus = uebersetzung._modell(["Ist 5 * 3 * 2 dasselbe wie 2 * 3 * 5?"])
    assert aus == {}


def test_persoenliches_verlaesst_den_rechner_nicht(client, monkeypatch):
    from app import config, uebersetzung
    cfg = config.load_safe()
    monkeypatch.setattr(config, "load_safe", lambda: type(cfg)(**{**cfg.__dict__, "learner_name": "Zorbalina"}))
    gesendet = []
    monkeypatch.setattr(uebersetzung, "_modell", lambda t: gesendet.extend(t) or {})
    uebersetzung.uebersetze(["Zorbalina, schau dir das Bild noch einmal an."], "en")
    assert gesendet == []


def test_deutsch_erkennung():
    from app import uebersetzung
    assert uebersetzung.sieht_deutsch_aus("Ja — dieselben Würfelchen, nur andere Reihenfolge.")
    assert not uebersetzung.sieht_deutsch_aus("Explain it to me again, more simply.")
    assert not uebersetzung.sieht_deutsch_aus("Mathematics")
