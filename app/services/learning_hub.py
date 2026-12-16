"""Personal topic ownership and explicit exam membership; shared teaching content."""
from __future__ import annotations

import hashlib
import json
import uuid

from .. import db, faecher, topics
from ..adaptiv import lektionen, store, wiederholung


def create_topic(label: str, subject: str, grade: int | None = None,
                 *, personal: bool = True, exam_id: int | None = None,
                 modell: bool = True) -> int:
    """Legt ein Thema im Fach ``subject`` an — nie ohne und nie im falschen.

    Fachfremdes wirft `faecher.SubjectMismatch` (SUBJECT_MISMATCH), bevor
    irgendetwas gespeichert ist. ``modell=False`` prüft nur über Katalog und
    Stichworte — für Listen von bis zu 20 Themen, bei denen ein Modellaufruf
    je Name das Anlegen minutenlang aufhielte.
    """
    label = " ".join(label.split())
    subject = faecher.pflicht(subject)
    if not label or len(label) > 200:
        raise ValueError("Beschreibe dein Thema bitte mit 1 bis 200 Zeichen.")
    if grade is not None and not 1 <= int(grade) <= 13:
        raise ValueError("Bitte eine Klasse von 1 bis 13 wählen.")
    # The submitted class is context only, never a curricular classification.
    lesson = lektionen.fuer_thema(label, subject)
    concept = store.konzept(lesson['konzept_id']) if lesson else None
    grade = concept['klasse_bis'] if concept else None
    # Ein eigenes Lernthema und ein Prüfungsthema sind zwei Dinge, auch wenn
    # sie gleich heissen: "Bruchrechnen" fuer die Arbeit am Freitag hat einen
    # anderen Stand als "Bruchrechnen", das aus Neugier laeuft. Deshalb
    # sucht ein Prüfungsthema nur unter Prüfungsthemen nach einem passenden
    # Eintrag — und bekommt sonst seinen eigenen.
    if not personal and exam_id is None:
        raise ValueError("Ein Prüfungsthema braucht eine eigene Klassenarbeit.")
    members = {r['topic_id'] for r in db.q(
        'SELECT topic_id FROM exam_topic WHERE exam_id=?', exam_id)} if not personal else set()
    existing = next((t for t in topics.liste(topics.AKTIV)
                     if t['label'].casefold() == label.casefold()
                     and t['subject'].casefold() == subject.casefold()
                     and bool(t.get('learning_visible', 1)) == personal
                     and not t.get('deleted_at') and not t.get('purged_at')
                     and not t.get('learned_at')
                     and (personal or t['id'] in members)), None)
    if existing:
        return existing['id']
    faecher.pruefe(label, subject, modell=modell)
    key = hashlib.sha256(f'{subject.casefold()}:{grade}:{label.casefold()}'.encode()).hexdigest()[:16]
    with db.tx() as c:
        topic_id = c.execute('''INSERT INTO topic
            (subject,code,label,state,sort,created_at,learning_visible,grade)
            VALUES(?,?,?,'aktiv',500,?,?,?)''',
            (subject, ('LEARN.' if personal else f'EXAM.{exam_id}.') + key + '.' + uuid.uuid4().hex[:8], label,
             db.now(), int(personal), grade)).lastrowid
    if personal:
        teile_anfordern(topic_id)
    return topic_id


def link_exam(exam_id: int, names: list[str], subject: str) -> list[str]:
    """Hängt Prüfungsthemen an. Gibt die Namen zurück, die zu einem anderen
    Fach gehören und deshalb nicht angelegt wurden."""
    subject = faecher.pflicht(subject)
    offset = db.q1('SELECT COALESCE(MAX(position),-1)+1 AS n FROM exam_topic WHERE exam_id=?', exam_id)['n']
    abgewiesen = []
    position = offset
    for name in names:
        try:
            topic_id = create_topic(name, subject, personal=False, exam_id=exam_id, modell=False)
        except faecher.SubjectMismatch:
            abgewiesen.append(name)
            continue
        with db.tx() as c:
            c.execute('INSERT OR IGNORE INTO exam_topic (exam_id, topic_id, position) VALUES(?,?,?)',
                      (exam_id, topic_id, position))
        position += 1
    return abgewiesen


def migrate_exams() -> None:
    """Backfill exact membership. Preserve existing personal learning history."""
    # Old versions reused one local topic across exams. Preserve that history
    # verbatim, but do not attribute ambiguous answers to a particular exam.
    with db.tx() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS exam_topic_legacy (
            exam_id INTEGER NOT NULL, topic_id INTEGER NOT NULL,
            replacement_id INTEGER NOT NULL, migrated_at TEXT NOT NULL,
            PRIMARY KEY(exam_id, topic_id))""")
    shared = [dict(r) for r in db.q("""SELECT x.*, t.label, t.subject, t.grade
        FROM exam_topic x JOIN topic t ON t.id=x.topic_id
        WHERE t.learning_visible=1 OR x.topic_id IN
          (SELECT topic_id FROM exam_topic GROUP BY topic_id HAVING COUNT(*)>1)""")]
    for old in shared:
        # Creating without old membership prevents reuse of the ambiguous row.
        with db.tx() as c:
            new_id = c.execute("""INSERT INTO topic
                (subject,code,label,state,sort,created_at,learning_visible,grade)
                VALUES(?,?,?,'aktiv',500,?,0,?)""",
                (old['subject'], f"EXAM.{old['exam_id']}." + uuid.uuid4().hex,
                 old['label'], db.now(), old['grade'])).lastrowid
            c.execute("INSERT OR IGNORE INTO exam_topic_legacy VALUES(?,?,?,?)",
                      (old['exam_id'], old['topic_id'], new_id, db.now()))
            c.execute("UPDATE exam_topic SET topic_id=? WHERE exam_id=? AND topic_id=?",
                      (new_id, old['exam_id'], old['topic_id']))
    with db.tx() as c:
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS exam_topic_owner ON exam_topic(topic_id)")
    for e in db.q('SELECT * FROM exam WHERE id NOT IN (SELECT exam_id FROM exam_topic)'):
        try:
            names = json.loads(e['themen'] or '[]')
        except (ValueError, TypeError):
            continue
        # Arbeiten ohne gültiges Fach liegen im Elternordner und bekommen
        # erst Themen, wenn dort ein Fach gewählt ist.
        if isinstance(names, list) and faecher.schluessel(e['subject']):
            link_exam(e['id'], [n for n in names if isinstance(n, str) and n.strip()], e['subject'])


def decorate(rows: list[dict]) -> list[dict]:
    for t in rows:
        lesson = lektionen.fuer_thema(t['label'], t['subject'])
        concept = store.konzept(lesson['konzept_id']) if lesson else None
        t['content_level'] = (f"Klasse {concept['klasse_von']}" +
            (f"–{concept['klasse_bis']}" if concept['klasse_von'] != concept['klasse_bis'] else '')) if concept else None
        # Old topic.grade values came from a form, not a curriculum check.
        t['grade'] = concept['klasse_bis'] if concept else None
        state = store.topic_mastery(t['id'])
        # Schritt 4a: verstanden ist noch nicht sicher. „Thema sicher" wird
        # ein Thema erst, wenn das Kind es nach ein paar Tagen noch einmal
        # konnte — vorher waere es ein Versprechen, das die Klassenarbeit
        # kassiert. Dasselbe Konzept im Pruefungsthema ist ein eigener
        # Lernraum: dessen Festigung zaehlt hier nicht mit.
        fest = bool(concept and wiederholung.gefestigt(
            concept['id'], child_key=store.topic_scope(t['id'])))
        t['learning_status'] = ('sicher' if state == 'MASTERED' and fest else
                                'verstanden' if state == 'MASTERED' else
                                'bearbeitung' if state or t.get('learning_started_at') else 'neu')
        t['status_label'] = {'sicher': 'Sicher', 'verstanden': 'Verstanden',
                             'bearbeitung': 'In Bearbeitung', 'neu': 'Neu'}[t['learning_status']]
    return rows


def personal_topics(fach: str | None = None, lernweg_only: bool = False) -> list[dict]:
    """Eigene Themen — nur gepflegte Fächer, mit ``fach`` nur dieses einen.

    ``lernweg_only`` lässt Themen weg, die das Kind per Haken aus dem Lernweg
    genommen hat: sie bleiben in der Liste, erscheinen aber nicht unter
    „Heute“ und nicht als nächster Schritt.
    """
    erlaubt = (faecher.pflicht(fach),) if fach else faecher.FAECHER
    return decorate([t for t in topics.liste(topics.AKTIV)
                     if t['subject'] in erlaubt
                     and t.get('learning_visible', 1) and not t.get('deleted_at')
                     and not t.get('purged_at') and not t.get('learned_at')
                     and not (lernweg_only and t.get('journey_hidden'))])


def thema_lernweg(topic_id: int, sichtbar: bool) -> None:
    """Haken links in der Zeile: Thema im Lernweg zeigen oder ausblenden."""
    with db.tx() as c:
        c.execute("UPDATE topic SET journey_hidden=? WHERE id=?",
                  (0 if sichtbar else 1, _personal_id(topic_id)))


def _datum(iso: str | None) -> str:
    try:
        return f"{iso[8:10]}.{iso[5:7]}.{iso[0:4]}"
    except (TypeError, IndexError):
        return ""


def herkunft(rows: list[dict]) -> list[dict]:
    """Herkunft je Thema für die Zeilenansicht.

    ``aus_blatt`` (grün): Karo hat das Thema aus hochgeladenen Blättern oder
    Fotos gelesen. Sonst (blau) hat das Kind es selbst eingetragen.
    ``quellen``: die Blätter dahinter, jeweils mit Verweis auf ihre Seite.
    """
    ids = [t['id'] for t in rows]
    docs: dict[int, dict[int, str]] = {i: {} for i in ids}
    if ids:
        marks = ",".join("?" * len(ids))
        for r in db.q(f"""SELECT DISTINCT k.topic_id AS tid, d.id AS did, d.source_name AS name
                          FROM kb_chunk k JOIN document d ON d.id = k.document_id
                          WHERE k.topic_id IN ({marks})""", *ids):
            docs[r['tid']][r['did']] = r['name']
        for r in db.q(f"""SELECT t.id AS tid, d.id AS did, d.source_name AS name
                          FROM topic t JOIN document d ON d.id = t.quelle_doc
                          WHERE t.id IN ({marks})""", *ids):
            docs[r['tid']].setdefault(r['did'], r['name'])
    for t in rows:
        t['quellen'] = [{'id': i, 'name': n} for i, n in docs[t['id']].items()]
        t['aus_blatt'] = bool(t['quellen'])
        t['hinzugefuegt'] = _datum(t.get('created_at'))
    return rows


def exam_topics(exam_id: int, alle: bool = False) -> list[dict]:
    """Prüfungsthemen einer Arbeit — nur die, die im Lernplan sind.

    Alles, was Lernschritte, Kalender, Aufwand und Einstufung berechnet,
    ruft diese Funktion; ein per Haken abgewähltes Thema fällt dort überall
    zugleich weg. ``alle=True`` liefert auch die abgewählten (für die Liste
    mit den Haken), jeweils mit ``lernplan_aktiv``.
    """
    rows = db.q('SELECT topic_id, lernplan_aktiv FROM exam_topic WHERE exam_id=? ORDER BY position', exam_id)
    aktiv = {r['topic_id']: bool(r['lernplan_aktiv']) for r in rows}
    out = decorate([t for r in rows if (t := topics.get(r['topic_id'])) and t['state'] == topics.AKTIV
                    and not t.get('deleted_at') and not t.get('purged_at')
                    and (alle or aktiv[r['topic_id']])])
    for t in out:
        t['lernplan_aktiv'] = aktiv[t['id']]
    return out


def exam_topics_haken(exam_id: int) -> list[dict]:
    """Alle Themen der Arbeit für die Auswahlliste, zuletzt hinzugefügte zuerst."""
    return herkunft(sorted(exam_topics(exam_id, alle=True),
                           key=lambda t: t.get('created_at') or '', reverse=True))


def exam_thema_lernplan(exam_id: int, topic_id: int, aktiv: bool) -> None:
    """Haken am Prüfungsthema: im Lernplan lassen oder daraus nehmen."""
    with db.tx() as c:
        c.execute("UPDATE exam_topic SET lernplan_aktiv=? WHERE exam_id=? AND topic_id=?",
                  (1 if aktiv else 0, exam_id, topic_id))


def topic_in_scope(topic_id: int, exam_id: int | None = None) -> dict | None:
    """Validate ownership at every entry point, not just on the cards."""
    topic = topics.get(topic_id)
    if not topic or topic['state'] != topics.AKTIV or topic.get('deleted_at') or topic.get('purged_at'):
        return None
    if topic['subject'] not in faecher.FAECHER:
        return None
    owner = db.q1('SELECT exam_id FROM exam_topic WHERE topic_id=?', topic_id)
    if exam_id is None:
        return topic if topic.get('learning_visible', 1) and not owner else None
    exam = db.q1('SELECT id FROM exam WHERE id=? AND deleted_at IS NULL AND purged_at IS NULL', exam_id)
    return topic if exam and owner and owner['exam_id'] == exam_id and not topic.get('learning_visible') else None


def catalog(fach: str) -> list[dict]:
    """Verfasste Lektionen nur des aktiven Fachs."""
    return lektionen.verfuegbar(fach)


def monitor(heute: str = "") -> dict:
    """Lernmonitoring der laufenden Woche — das Gegenstueck zur Lernwoche
    eines Ziels (`woche/plaene.goal_week`).

    Ein Kreis je Wochentag: gruen, wenn an dem Tag wirklich eine Lernsitzung
    lief, sonst leer. Dazu drei Kennzahlen ueber die eigenen Themen. Alles
    aus vorhandenen Spuren gerechnet, nichts geschaetzt.
    """
    import datetime as dt

    tag = dt.date.fromisoformat(heute or db.today())
    montag = tag - dt.timedelta(days=tag.isoweekday() - 1)
    sonntag = montag + dt.timedelta(days=6)

    # Nur eigene Lernthemen. Was fuer eine Klassenarbeit gelernt wird, zaehlt
    # auf deren Seite — zwei getrennte Dinge, zwei getrennte Wochen.
    sitzungen = {zeile["tag"]: zeile["anzahl"] for zeile in db.q(
        """SELECT substr(s.updated_at, 1, 10) AS tag, COUNT(*) AS anzahl
             FROM lern_sitzung s
             JOIN lern_eingabe e ON e.id = s.eingabe_id
             JOIN topic t ON t.id = e.topic_id
            WHERE substr(s.updated_at, 1, 10) BETWEEN ? AND ?
              AND t.learning_visible = 1
            GROUP BY tag""", str(montag), str(sonntag))}

    tage = []
    for versatz in range(7):
        heutiger = montag + dt.timedelta(days=versatz)
        text = str(heutiger)
        anzahl = sitzungen.get(text, 0)
        zustand = ("geschafft" if anzahl else
                   "offen" if heutiger >= tag else "frei")
        tage.append({"date": text, "weekday": heutiger.isoweekday(),
                     "state": zustand, "sessions": anzahl,
                     "today": heutiger == tag,
                     "label": (f"{anzahl} Lernrunden" if anzahl > 1 else
                               "eine Lernrunde" if anzahl else
                               "noch offen" if heutiger >= tag else
                               "nicht gelernt")})

    themen = personal_topics()
    stand = {"sicher": 0, "bearbeitung": 0, "neu": 0}
    for t in themen:
        stand[t["learning_status"]] += 1
    return {"days": tage, "sessions_week": sum(sitzungen.values()),
            "days_learned": sum(1 for t in tage if t["state"] == "geschafft"),
            "topics": len(themen), **stand}


# --------------------------------------------------------------------------
# Archiv: was gelernt, geschrieben oder geloescht ist (siehe "Erfolge")
# --------------------------------------------------------------------------

def thema_loeschen(topic_id: int) -> None:
    """Aus der Themenliste nehmen. Geloescht heisst hier: ins Archiv."""
    with db.tx() as c:
        c.execute("UPDATE topic SET deleted_at=? WHERE id=? AND deleted_at IS NULL",
                  (db.now(), _personal_id(topic_id)))


def thema_zurueck(topic_id: int) -> None:
    """Zurück zum Lernen: wieder in der Liste, ohne Haken, ohne Löschung."""
    with db.tx() as c:
        c.execute("""UPDATE topic SET deleted_at=NULL, learned_at=NULL,
                            learning_visible=1 WHERE id=?""", (_personal_id(topic_id),))


def archiv_themen() -> list[dict]:
    """Eigene Themen im Archiv: abgehakt oder geloescht, Geloeschtes zuerst.

    Nur eigene Lernthemen (learning_visible=1). Pruefungsthemen haben ihr
    eigenes Archiv — die beiden Dinge bleiben getrennt.
    """
    zeilen = [dict(r) for r in db.q(
        f"""SELECT * FROM topic
            WHERE learning_visible = 1 AND purged_at IS NULL
              AND subject IN {faecher.SQL_FAECHER}
              AND (deleted_at IS NOT NULL OR learned_at IS NOT NULL)
            ORDER BY COALESCE(deleted_at, learned_at) DESC""")]
    for t in zeilen:
        t["gelöscht"] = bool(t.get("deleted_at"))
    return decorate(zeilen)


def arbeit_loeschen(exam_id: int) -> None:
    with db.tx() as c:
        c.execute("UPDATE exam SET deleted_at=? WHERE id=? AND deleted_at IS NULL",
                  (db.now(), exam_id))


def arbeit_zurueck(exam_id: int) -> None:
    with db.tx() as c:
        c.execute("UPDATE exam SET deleted_at=NULL WHERE id=?", (exam_id,))


def archiv_arbeiten() -> list[dict]:
    """Klassenarbeiten im Archiv: geschrieben (Termin vorbei) oder geloescht."""
    heute = db.today()
    zeilen = [dict(r) for r in db.q(
        f"""SELECT * FROM exam
            WHERE purged_at IS NULL AND subject IN {faecher.SQL_FAECHER}
              AND (deleted_at IS NOT NULL OR exam_date < ?)
            ORDER BY COALESCE(deleted_at, exam_date) DESC""", heute)]
    for e in zeilen:
        e["gelöscht"] = bool(e.get("deleted_at"))
        themen = exam_topics(e["id"])
        e["themen_zahl"] = len(themen)
        e["sicher_zahl"] = sum(t["learning_status"] == "sicher" for t in themen)
    return zeilen


def thema_entfernen(topic_id: int) -> None:
    """Endgueltig loeschen: verschwindet aus Liste und Archiv.

    Die Zeile bleibt in der Datenbank stehen, nur unsichtbar. An ihr haengen
    Fragen, Antworten und der Lernverlauf; ein hartes DELETE liesse die auf
    eine Nummer zeigen, die es nicht mehr gibt. Fuer das Kind ist das Thema
    weg, und der Elternbereich behaelt seine Aufzeichnungen.
    """
    with db.tx() as c:
        c.execute("UPDATE topic SET purged_at=?, deleted_at=COALESCE(deleted_at, ?) WHERE id=?",
                  (db.now(), db.now(), _personal_id(topic_id)))


def _personal_id(topic_id: int) -> int:
    """Archive actions must never move an exam topic into personal learning."""
    row = db.q1('''SELECT id FROM topic WHERE id=? AND learning_visible=1
        AND purged_at IS NULL AND NOT EXISTS
        (SELECT 1 FROM exam_topic WHERE topic_id=topic.id)''', topic_id)
    if row is None:
        from fastapi import HTTPException
        raise HTTPException(404, "Dieses Thema gehört nicht zu deinen Lernthemen.")
    return topic_id


def arbeit_entfernen(exam_id: int) -> None:
    """Endgueltig loeschen — wie thema_entfernen, aus demselben Grund weich."""
    with db.tx() as c:
        c.execute("UPDATE exam SET purged_at=?, deleted_at=COALESCE(deleted_at, ?) WHERE id=?",
                  (db.now(), db.now(), exam_id))


# --- Unterthemen eines Lernthemas -------------------------------------------

TEILE_SCHEMA = {
    "type": "object",
    "properties": {"teile": {"type": "array", "maxItems": 8,
                             "items": {"type": "object",
                                       "properties": {"titel": {"type": "string"}},
                                       "required": ["titel"]}}},
    "required": ["teile"],
}


def teile_anhaengen(rows: list[dict]) -> list[dict]:
    """Hängt jedem Thema seine Unterthemen an (``teile``, ``teile_aktiv``)."""
    ids = [t['id'] for t in rows]
    teile: dict[int, list[dict]] = {i: [] for i in ids}
    if ids:
        marks = ",".join("?" * len(ids))
        for r in db.q(f"SELECT * FROM topic_part WHERE topic_id IN ({marks}) "
                      "ORDER BY position, id", *ids):
            teile[r['topic_id']].append(dict(r))
    for t in rows:
        t['teile'] = teile[t['id']]
        t['teile_aktiv'] = sum(1 for x in t['teile'] if x['aktiv'])
    return rows


def teile_vorschlagen(topic_id: int) -> int:
    """Karo zerlegt ein Thema in Unterthemen. Gibt die Anzahl neuer Teile zurück.

    Wirft `AIError`, wenn das Modell nicht antwortet; vorhandene Teile bleiben.
    """
    from .. import config, pii, prompts
    from ..ai.client import AIClient
    topic = topics.get(_personal_id(topic_id))
    cfg = config.load_safe()
    antwort = AIClient.from_config(cfg).complete(
        purpose="thema_teile", schema=TEILE_SCHEMA, system=prompts.SYSTEM,
        prompt=("Ein Schulkind (Klasse " f"{cfg.learner_grade}) lernt das Thema "
                f"„{pii.scrub(topic['label'], cfg.learner_name)[:200]}“ im Fach "
                f"{faecher.NAMEN.get(topic['subject'], topic['subject'])}.\n"
                "Zerlege es in 3 bis 6 Unterthemen, die man einzeln lernen kann, "
                "in sinnvoller Lernreihenfolge. Kurze Stichworte in der Sprache "
                "des Themas, keine ganzen Sätze. Nur Unterthemen, die wirklich "
                "zu diesem Thema gehören — erfinde nichts dazu."))
    vorhanden = {x['label'].casefold() for x in db.q(
        "SELECT label FROM topic_part WHERE topic_id=?", topic['id'])}
    neu = []
    for e in (antwort.data or {}).get('teile') or []:
        name = " ".join(str(e.get('titel') or '').split())[:120]
        if name and name.casefold() not in vorhanden:
            vorhanden.add(name.casefold())
            neu.append(name)
    start = (db.q1("SELECT COALESCE(MAX(position), -1) + 1 AS p FROM topic_part WHERE topic_id=?",
                   topic['id']) or {'p': 0})['p']
    with db.tx() as c:
        for i, name in enumerate(neu):
            c.execute("INSERT INTO topic_part (topic_id, label, position, quelle, created_at) "
                      "VALUES (?,?,?,?,?)", (topic['id'], name, start + i, 'karo', db.now()))
    return len(neu)


def teile_anfordern(topic_id: int) -> None:
    """Unterthemen im Hintergrund erzeugen lassen — das Anlegen bleibt schnell."""
    from .. import config, jobs
    if config.ops().topic_teile_auto and config.load_safe().has_credentials:
        jobs.enqueue('thema_teile', {'topic_id': topic_id}, dedup_key=f'teile:{topic_id}')


def teile_nachholen(rows: list[dict], limit: int = 3) -> None:
    """Älteren Themen ohne Unterthemen einmalig welche erzeugen lassen."""
    offen = [t for t in rows if not t.get('teile') and not t.get('teile_versucht_at')]
    for t in offen[:limit]:
        teile_anfordern(t['id'])


def teil_aktiv(topic_id: int, part_id: int, aktiv: bool) -> None:
    with db.tx() as c:
        c.execute("UPDATE topic_part SET aktiv=? WHERE id=? AND topic_id=?",
                  (1 if aktiv else 0, part_id, _personal_id(topic_id)))


def _job_thema_teile(payload: dict) -> None:
    """Einmal versuchen; scheitert das Modell, bleibt das Thema ohne Unterthemen."""
    import logging
    topic_id = int(payload['topic_id'])
    with db.tx() as c:
        c.execute("UPDATE topic SET teile_versucht_at=? WHERE id=?", (db.now(), topic_id))
    try:
        teile_vorschlagen(topic_id)
    except Exception:  # noqa: BLE001 - Unterthemen sind nur ein Zusatz
        logging.getLogger("karo.teile").info("Unterthemen nicht erzeugt", exc_info=True)


def _registrieren() -> None:
    from .. import jobs
    jobs.handler('thema_teile')(_job_thema_teile)


_registrieren()
