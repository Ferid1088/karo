<!-- Prompt-Texte von app/research.py. Eine Fassung unter DATA_DIR/prompt_texte/ ersetzt einzelne Abschnitte. -->

## SUCHEN_PROMPT
Suche im Netz nach deutschem Lernmaterial für Klassenstufe
{grade} zu: {ausdruck_2}

Gib nur Treffer von diesen Seiten zurück: {erlaubte}
Bei YouTube nur diese Kanäle: {kanaele}

Nenne Titel, vollständige URL und, wenn erkennbar, den Kanal. Erfinde keine
URLs — gib nur zurück, was du tatsächlich gefunden hast. Findest du nichts
auf diesen Seiten, gib eine leere Liste zurück.

## JOB_RESEARCH_FETCH_PROMPT
Rufe die folgende Seite auf und gib ihren fachlichen
Lerninhalt wieder — Klassenstufe {ausdruck_1} in Deutschland, Fach
{ausdruck_2}:

{hit_url}

Gib den Inhalt in eigenen Worten auf Deutsch wieder: Erklärungen,
Merkregeln, Rechenwege, Beispiele. Keine Navigation, keine Werbung, keine
Kommentare, keine Beschreibung der Seite selbst — nur den fachlichen Inhalt.
Ist die Seite nicht erreichbar oder ohne brauchbaren Lerninhalt, setze
erreichbar auf false und inhalt auf einen leeren Text. Erfinde nichts.
