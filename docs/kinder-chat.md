# Kinder-Chat („Ich habe eine andere Frage“)

Auf jeder Lernseite (Meine Themen und Klassenarbeit) steht unter „Ich habe eine
andere Frage“ ein Chat. Er beantwortet nur Fragen zum **Fach** der Lernrunde,
in einer Sprache, die zur **Klasse** passt, und kennt die **Aufgaben, Antworten
und den Lernplan** des Kindes.

## Was der Chat darf

| Regel | Wo sie durchgesetzt wird |
|---|---|
| Nur das Fach der Lernrunde | Prompt (`im_fach`) **und** Code: nur bei `im_fach=true` geht die Modellantwort ans Kind, sonst ein fester Text |
| Nur, was für die Klasse passt | Prompt (`kindgerecht`) und Stufen-Hinweise je Klasse (1–2, 3–4, 5–6, 7–9, 10–13) |
| Fach, Klasse, Thema | kommen aus der Lernrunde auf dem Server, nie vom Kind |
| Keine Lösungen | Regel im Prompt; die Musterlösung wird dem Modell gar nicht gegeben |
| Keine persönlichen Daten | `pii.scrub` vor dem Modell (Name des Kindes, Telefon, E-Mail, Schule, Lehrkraft) |
| Frage ≤ 300 Zeichen, ≤ 30 Fragen/Stunde | `chat_frage_max_zeichen`, `chat_max_fragen_pro_stunde` (Ops) |
| Modell fällt aus | fester, freundlicher Text; die Lernseite bleibt benutzbar |

## Was der Chat über die Lernrunde weiß

`app/chat/kontext.py` fasst zusammen: die letzten 8 beantworteten Aufgaben mit
Antwort des Kindes und richtig/falsch, die Aufgabe auf dem Bildschirm und – in
der Klassenarbeit – Datum, Themen, Einschätzung und die nächsten 5 Tage des
Lernplans. So funktionieren Fragen wie „Warum war das falsch?“ oder „Was kommt
morgen dran?“.

## Der Prompt steht in einer Datei

`app/prompt_texte/kinder_chat.md` — System-Prompt, Hinweise je Klassenstufe,
alle festen Antworten, die Beispielfragen. Änderungen wirken bei der nächsten
Frage, ohne Neustart. Eine eigene Fassung unter `/data/prompt_texte/kinder_chat.md`
hat Vorrang und überlebt Updates; ist sie defekt, gilt die mitgelieferte.
Platzhalter: `{klasse} {fach} {thema} {alter} {name} {stufe} {kontext}`.

## Modell wechseln (auch auf ein lokales)

In `config.json`:

```json
{ "chat_provider": "lokal", "chat_model": "qwen2.5:7b" }
```

Leer = wie die übrigen KI-Aufrufe (`ai_provider`, `ai_model`). `lokal` spricht
jeden Server mit OpenAI-Schnittstelle an (Ollama, LM Studio, llama.cpp). Die
Adresse steht in `KARO_AI_LOKAL_BASE_URL` (Standard `http://127.0.0.1:11434/v1`;
läuft Karo im Docker: `http://host.docker.internal:11434/v1`). Ein Schlüssel ist
nur nötig, wenn der Server einen verlangt: `LOKAL_KEY`. Ausschalten:
`"chat_aktiv": false`.

Das Modell muss JSON-Objekte liefern können; sehr kleine Modelle halten sich
schlechter an die Regeln — der Code-seitige Schutz (feste Antworten, Schwärzen,
Limit) gilt trotzdem immer.

## Aufbau der Antwort, Bilder, Videolink

Das Modell liefert keine Textwand, sondern Felder: `titel`, `kurz` (1–2 Sätze),
`schritte` (höchstens 4), `beispiel`, `merke`, dazu optional `bild_typ` +
`bild_zahlen` und `video_suche`. Die Seite setzt daraus Karten: Titel,
Kurzantwort, Bild, „So geht's“, „Beispiel“, „Merk dir“ und den Videoknopf.

* **Bilder** zeichnet `app/chat/bilder.py` aus Zahlen (Balken, Kreis, Raster,
  Quader, Zahlenstrahl, Dreieck). Das Modell schickt kein HTML; unbrauchbare
  Zahlen ergeben kein Bild. Neue Bildart = eine Funktion dort + eine Zeile im
  Prompt.
* **Videos auf Deutsch:** das Modell nennt nur deutsche Stichwörter. Der Code
  wählt bis zu 3 Kanäle, die zu Fach und Klasse passen — die Liste steht in
  `app/prompt_texte/kinder_chat.md` (Abschnitt `VIDEO_KANAELE`: Name | Fächer |
  Klassen; Planet Schule, sofatutor, Lehrerschmidt, Mathe by Daniel Jung …).
  * **Mit `YOUTUBE_API_KEY`** (YouTube Data API v3, kostenlos im Rahmen des
    Tageskontingents) sucht Karo echte Videos: deutschsprachig,
    `safeSearch=strict`, nur Treffer aus diesen Kanälen; angezeigt werden Titel,
    Kanal und der Link. Ergebnisse werden einen Tag zwischengespeichert.
  * **Ohne Schlüssel** gibt es je Kanal einen Suchlink („Stichwort + Kanalname“).
    Welche Videos YouTube dann zeigt, bestimmt YouTube.
  * Das Modell erfindet nie eine Adresse. Abschalten: `"chat_video_links": false`;
    andere Suchseite: `KARO_CHAT_VIDEO_URL` (muss `{suche}` enthalten).
