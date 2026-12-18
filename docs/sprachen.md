# Sprachen (DE / EN)

Der Umschalter **EN | DE** steht auf **jeder** Seite: in der Kopfzeile neben „Design“,
auf Seiten ohne Kopfzeile (Anmeldung, Einrichtung, Lernrunde, Sperr- und Fehlerseiten)
frei oben rechts. Die aktive Sprache ist hell hinterlegt. Gewählt wird per Link
(`/sprache/en`, `/sprache/de`), gemerkt im Cookie `karo_lang`.

## Wie übersetzt wird

* **Server** (`app/i18n.py`, `SpracheMiddleware`): fertige HTML-Seiten werden beim
  Ausliefern Satz für Satz anhand von `app/locales/en.json` übersetzt — Textknoten und
  `title`, `aria-label`, `placeholder`, `alt`, `data-confirm`, `data-label`. Skripte,
  `textarea`, `code`, `pre` bleiben unverändert. Fehlt dort der Umschalter (Sperr-/Fehlerseiten),
  ergänzt ihn die Middleware.
* **Browser** (`app/static/i18n.js`, nur bei Englisch geladen): übersetzt, was Skripte
  nach dem Laden einfügen (Status- und Fehlermeldungen), mit demselben Wörterbuch
  (`/sprache/woerterbuch.json`).
* **Inhalte bleiben, wie sie sind:** Themennamen, Aufgaben, Erklärungen der KI, Namen und
  die Antworten des Kinder-Chats werden nicht übersetzt — nur die App.

## Das Wörterbuch (`app/locales/en.json`)

Schlüssel ist der deutsche Text (Leerraum normalisiert), Wert die englische
Übersetzung. Einträge mit `{}` sind **Muster**: jedes `{}` steht für einen beliebigen
Teil, der an derselben Stelle zurückkehrt — für Sätze mit Zahlen oder Namen
(`"Klasse {}": "Grade {}"`). Muster, die fast nur aus `{}` bestehen (`"{} von {}"`),
nehmen nur Zahlen und Kurzwörter an, damit sie keine deutschen Sätze zerlegen.
Inline-`<code>` in einem Satz zählt als `{}`.

Neue Übersetzungen: Paare in die JSON-Datei eintragen (oder `scripts/_merge_locale.py`
mit einer Datei benutzen, die `P = {...}` definiert). Kein Code nötig.

## Abdeckung wird geprüft

`tests/test_sprache.py::test_die_oberflaeche_ist_vollstaendig_uebersetzt` ruft alle
Hauptseiten (Eltern- und Kinderbereich, Hilfe, Einrichtung) auf Englisch ab und schlägt
fehl, wenn deutscher Oberflächentext übrig ist — mit Seite und Text in der Meldung.
Kommt eine Seite oder ein Text dazu, trägt man die Übersetzung nach.

## Eine weitere Sprache

`app/locales/<code>.json` anlegen und `<code>` in `app/i18n.py::SPRACHEN` ergänzen;
den Umschalter in `base.html` und in `i18n._schalter_html` um den Eintrag erweitern.
