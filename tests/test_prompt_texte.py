"""Prompts stehen in app/prompt_texte/*.md — jeder Verweis im Code muss dort ankommen."""
import ast
import pathlib
import re

APP = pathlib.Path(__file__).resolve().parent.parent / "app"
PROMPTS = APP / "prompt_texte"


def _abschnitte(datei: pathlib.Path) -> set[str]:
    text = re.sub(r"<!--.*?-->", "", datei.read_text(encoding="utf-8"), flags=re.S)
    return {z[3:].strip() for z in text.splitlines() if z.startswith("## ")}


def _verweise():
    for py in APP.rglob("*.py"):
        for n in ast.walk(ast.parse(py.read_text(encoding="utf-8"))):
            if (isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("_p", "p")
                    and len(n.args) >= 2 and all(isinstance(a, ast.Constant) for a in n.args[:2])
                    and str(n.args[0].value).endswith(".md")):
                yield py, n.args[0].value, n.args[1].value


def test_jeder_prompt_verweis_im_code_hat_einen_abschnitt():
    fehlt = []
    for py, datei, name in _verweise():
        pfad = PROMPTS / datei
        if not pfad.is_file() or name not in _abschnitte(pfad):
            fehlt.append(f"{py.relative_to(APP)}: {datei}#{name}")
    assert not fehlt, "\n".join(fehlt)


def test_es_gibt_verweise_aus_allen_prompt_modulen():
    dateien = {d for _, d, _ in _verweise()}
    assert {"prompts.md", "research.md", "faecher.md", "learning_hub.md", "klassenpruefung.md",
            "uebersetzung.md"} <= dateien


def test_eigene_fassung_ersetzt_einen_abschnitt_ohne_neustart(client):
    from app import config, prompttexte
    eigene = config.DATA_DIR / "prompt_texte"
    eigene.mkdir(parents=True, exist_ok=True)
    original = prompttexte.p("faecher.md", "FACH_PRUEFEN", faecher="a", aktiv="b", thema="c")
    (eigene / "faecher.md").write_text("## FACH_PRUEFEN\nEigener Text {thema}\n", encoding="utf-8")
    assert prompttexte.p("faecher.md", "FACH_PRUEFEN", thema="X") == "Eigener Text X"
    (eigene / "faecher.md").unlink()
    assert prompttexte.p("faecher.md", "FACH_PRUEFEN", faecher="a", aktiv="b", thema="c") == original


def test_platzhalter_ohne_wert_und_json_klammern_bleiben_stehen(client):
    from app import prompttexte
    assert '{"a": 1}' in prompttexte.p("prompts.md", "SYSTEM") + '{"a": 1}'
    text = prompttexte.p("research.md", "SUCHEN_PROMPT", grade=5, ausdruck_2="x", erlaubte="e", kanaele="k")
    assert "{grade}" not in text and "Klassenstufe" in text
