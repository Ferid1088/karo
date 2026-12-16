"""SQLite-Zugriff.

Alle Datenbankzugriffe der App laufen ueber dieses Modul. Das ist die Stelle,
an der spaeter ein tenant_id ergaenzt oder auf PostgreSQL gewechselt wird —
und zwar nur hier.
"""

from __future__ import annotations

import datetime as dt
import logging
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from . import config

log = logging.getLogger("karo.db")

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
SCHEMA_VERSION = 6

_local = threading.local()


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def today() -> str:
    return dt.date.today().isoformat()


def _connect() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn_ = sqlite3.connect(
        str(config.DATA_DIR / "karo.db"),
        timeout=config.ops().db_connect_timeout_seconds,
        isolation_level=None,       # explizite Transaktionen
        check_same_thread=False,
    )
    conn_.row_factory = sqlite3.Row
    conn_.execute("PRAGMA journal_mode=WAL")
    conn_.execute("PRAGMA foreign_keys=ON")
    # Ohne recursive_triggers umgeht ein INSERT OR REPLACE den
    # BEFORE-DELETE-Trigger und koennte eine Beobachtung ueberschreiben.
    conn_.execute("PRAGMA recursive_triggers=ON")
    conn_.execute(f"PRAGMA busy_timeout={config.ops().db_busy_timeout_ms}")
    conn_.execute("PRAGMA synchronous=NORMAL")
    return conn_


def conn() -> sqlite3.Connection:
    """Eine Verbindung pro Thread."""
    c = getattr(_local, "conn", None)
    if c is None:
        c = _connect()
        _local.conn = c
    return c


def _discard_connection() -> None:
    """Wirft eine Verbindung weg, die in einem unklaren Zustand steckt.

    Ohne das bleibt eine Verbindung nach einem fehlgeschlagenen ROLLBACK in
    einer offenen Transaktion, und jeder weitere Schreibversuch in diesem
    Thread scheitert bis zum Neustart."""
    c = getattr(_local, "conn", None)
    _local.conn = None
    if c is not None:
        try:
            c.close()
        except sqlite3.Error:
            pass


@contextmanager
def tx():
    """Transaktion. Verschachtelung ist nicht erlaubt und wird erkannt."""
    c = conn()
    if c.in_transaction:
        raise RuntimeError(
            "Verschachtelte Transaktion: db.tx() darf nicht innerhalb einer "
            "anderen db.tx() aufgerufen werden."
        )
    c.execute("BEGIN IMMEDIATE")
    try:
        yield c
    except BaseException:
        try:
            if c.in_transaction:
                c.execute("ROLLBACK")
        except sqlite3.Error:
            _discard_connection()
        raise
    else:
        try:
            c.execute("COMMIT")
        except sqlite3.Error:
            _discard_connection()
            raise


def init() -> None:
    c = conn()
    c.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    _migrate(c)
    _faecher_vereinheitlichen(c)
    from .woche.pilot_store import init as init_woche
    init_woche()
    from .welten.store import init as init_welten
    init_welten()
    from .adaptiv.store import init as init_adaptiv
    init_adaptiv()
    _faecher_vereinheitlichen(c)
    # Verfasste Lektionen gehoeren beim Hochfahren in den Katalog, nicht beim
    # ersten Klick: seit `/lernen` die adaptive Schicht nicht mehr anfasst,
    # haenge der Katalog sonst davon ab, welche Seite zuerst besucht wird.
    # Idempotent — `saeen()` legt an oder zieht nach.
    from .adaptiv.lektionen import saee_alle
    saee_alle()
    from .services.learning_hub import migrate_exams
    migrate_exams()
    row = c.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
    if row is None or row["v"] is None or row["v"] < SCHEMA_VERSION:
        with tx() as migration:
            from .services.workflow_repair import repair
            repair(migration)
            migration.execute(
                "INSERT OR REPLACE INTO schema_version (version, applied_at) VALUES (?, ?)",
                (SCHEMA_VERSION, now()))


# Spalten, die spaeter dazugekommen sind. CREATE TABLE IF NOT EXISTS legt sie
# in einer bestehenden Datenbank nicht an, deshalb hier einzeln nachziehen.
_ADDED_COLUMNS = [
    ("topic", "learning_visible", "INTEGER NOT NULL DEFAULT 1"),
    ("topic", "grade", "INTEGER"),
    ("topic", "merged_into", "INTEGER REFERENCES topic(id)"),
    ("quiz", "superseded_by", "INTEGER REFERENCES quiz(id)"),
    ("quiz", "draft_revision", "INTEGER NOT NULL DEFAULT 0"),
    ("quiz", "draft_position", "INTEGER NOT NULL DEFAULT 0"),
    ("quiz", "draft_updated_at", "TEXT"),
    ("quiz", "review_draft", "TEXT NOT NULL DEFAULT '{}'"),
    ("topic", "learning_started_at", "TEXT"),
    ("topic", "learned_at", "TEXT"),
    ("topic", "deleted_at", "TEXT"),
    ("exam", "deleted_at", "TEXT"),
    ("topic", "purged_at", "TEXT"),
    # 1 = Thema bleibt in der Liste, taucht aber im Lernweg (Heute) nicht auf.
    ("topic", "journey_hidden", "INTEGER NOT NULL DEFAULT 0"),
    # 0 = Prüfungsthema per Haken aus dem Lernplan genommen (bleibt in der Liste).
    ("topic", "teile_versucht_at", "TEXT"),
    ("exam_topic", "lernplan_aktiv", "INTEGER NOT NULL DEFAULT 1"),
    ("exam", "purged_at", "TEXT"),
    ("document", "rolle", "TEXT NOT NULL DEFAULT 'wissen'"),
    ("llm_call", "backend", "TEXT"),
    ("job", "not_before", "TEXT"),
    ("lesson", "max_runden", "INTEGER NOT NULL DEFAULT 4"),
    ("question", "auswert_call_id", "INTEGER"),
    ("lesson_round_variant", "ausgabe", "TEXT"),
    ("material_paket", "original_bytes", "INTEGER NOT NULL DEFAULT 0"),
    ("lesson", "abbruch_grund", "TEXT"),
    ("lesson", "prompt_wunsch", "TEXT"),
    ("document", "themenname", "TEXT"),
    ("document", "subject", "TEXT"),
    ("research_hit", "inhalt", "TEXT"),
    ("research_hit", "inhalt_geholt_am", "TEXT"),
    ("lesson_round", "notebooklm_quelle_pfad", "TEXT"),
    ("lesson_round_variant", "notebooklm_quelle_pfad", "TEXT"),
]


def _faecher_vereinheitlichen(c: sqlite3.Connection) -> None:
    """Fachangaben auf die drei Schlüssel bringen — idempotent.

    „Mathe“ und „Mathematik“ werden `mathematik`. Was keinem gepflegten Fach
    entspricht (etwa „Biologie“), bleibt unverändert stehen: es ist für das
    Kind unsichtbar und liegt im Elternordner, bis jemand ein Fach wählt.
    Ein Schulblatt ohne Fach erbt es, wenn alle seine Themen dasselbe haben.
    """
    from .faecher import schluessel
    for table, column in (("topic", "subject"), ("exam", "subject"),
                          ("learning_upload", "subject"), ("lern_konzept", "fach")):
        try:
            werte = [r[0] for r in c.execute(f"SELECT DISTINCT {column} FROM {table}")]
        except sqlite3.Error:
            continue
        for wert in werte:
            key = schluessel(wert)
            if key and key != wert:
                c.execute(f"UPDATE {table} SET {column}=? WHERE {column}=?", (key, wert))
    try:
        offen = [r[0] for r in c.execute("SELECT id FROM document WHERE subject IS NULL")]
    except sqlite3.Error:
        return
    for doc_id in offen:
        faecher = {r[0] for r in c.execute(
            """SELECT DISTINCT t.subject FROM kb_chunk k JOIN topic t ON t.id=k.topic_id
                WHERE k.document_id=?
               UNION SELECT subject FROM topic WHERE quelle_doc=?""", (doc_id, doc_id))}
        if len(faecher) == 1 and schluessel(next(iter(faecher))):
            c.execute("UPDATE document SET subject=? WHERE id=?",
                      (schluessel(next(iter(faecher))), doc_id))


def _migrate(c: sqlite3.Connection) -> None:
    _migrate_provider_session(c)
    for table, column, decl in _ADDED_COLUMNS:
        try:
            existing = {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}
        except sqlite3.Error:
            continue
        if existing and column not in existing:
            try:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
                log.info("Spalte %s.%s ergänzt", table, column)
            except sqlite3.Error as exc:      # pragma: no cover
                log.warning("Konnte %s.%s nicht ergänzen: %s", table, column, exc)


def _migrate_provider_session(c: sqlite3.Connection) -> None:
    """provider_session → ai_run: neutrale Namen für beliebige Anbieter."""
    tabellen = {r[0] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    if "provider_session" not in tabellen:
        return
    if "ai_run" in tabellen:
        c.execute("DROP TABLE provider_session")
        return
    c.execute("ALTER TABLE provider_session RENAME TO ai_run")
    c.execute("ALTER TABLE ai_run RENAME COLUMN session_id TO run_id")
    c.execute("ALTER TABLE ai_run ADD COLUMN output TEXT")
    c.execute("ALTER TABLE ai_run ADD COLUMN truncated INTEGER NOT NULL DEFAULT 0")
    c.execute("ALTER TABLE ai_run ADD COLUMN meta TEXT")
    c.execute("UPDATE ai_run SET meta='{\"nudged\":true}' WHERE nudged=1")
    c.execute("UPDATE ai_run SET status='running' WHERE status='working'")
    c.execute("UPDATE ai_run SET status='completed' WHERE status='finished'")
    c.execute("ALTER TABLE ai_run DROP COLUMN nudged")
    log.info("provider_session → ai_run migriert")


def q(sql: str, *params) -> list[sqlite3.Row]:
    return conn().execute(sql, params).fetchall()


def q1(sql: str, *params) -> sqlite3.Row | None:
    return conn().execute(sql, params).fetchone()


def rebuild_fts() -> int:
    """Baut den Volltextindex der Wissensbasis neu auf.

    Wird nach einer Wiederherstellung aus einer Sicherung gebraucht: der
    FTS-Index haengt an Triggern und ist in einem Schnappschuss enthalten,
    kann aber nach einem Schemawechsel veralten.
    """
    with tx() as c:
        c.execute("INSERT INTO kb_fts(kb_fts) VALUES ('rebuild')")
        row = c.execute("SELECT COUNT(*) AS n FROM kb_chunk").fetchone()
        return row["n"] if row else 0
