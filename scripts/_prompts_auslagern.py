"""Hilfsskript: verschiebt lange Prompt-Texte aus einem Modul in app/prompt_texte/<modul>.md.

Aufruf: python3 scripts/_prompts_auslagern.py app/modul.py [--min 150] [--ausfuehren]

Gefunden werden Zeichenketten und f-Strings ab --min Zeichen (ohne Docstrings und
ohne Strings, die innerhalb eines Schemas als `description` stehen). Platzhalter
einfacher Namen bleiben `{name}`; andere Ausdrücke werden zu `{ausdruck_N}` und
als Schlüsselwort übergeben. Ohne --ausfuehren wird nur aufgelistet.
"""
import ast, re, sys, pathlib

wurzel = pathlib.Path(__file__).resolve().parent.parent
pfad = pathlib.Path(sys.argv[1])
minimum = int(sys.argv[sys.argv.index("--min") + 1]) if "--min" in sys.argv else 150
ausfuehren = "--ausfuehren" in sys.argv
quelle = pfad.read_text(encoding="utf-8")
zeilen = quelle.splitlines(keepends=True)
baum = ast.parse(quelle)
modul = pfad.stem
mdname = modul + ".md"

eltern = {}
for n in ast.walk(baum):
    for k in ast.iter_child_nodes(n):
        eltern[id(k)] = n

doc = set()
for n in ast.walk(baum):
    if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body \
            and isinstance(n.body[0], ast.Expr) and isinstance(getattr(n.body[0], "value", None), ast.Constant):
        doc.add(id(n.body[0].value))


def umschliessende(n):
    while id(n) in eltern:
        n = eltern[id(n)]
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return n.name
        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name):
            pass
    return None


def ziel_name(n):
    k, var = n, None
    while id(k) in eltern:
        k = eltern[id(k)]
        if var is None and isinstance(k, ast.Assign) and isinstance(k.targets[0], ast.Name):
            var = k.targets[0].id
        if var is None and isinstance(k, ast.AnnAssign) and isinstance(k.target, ast.Name):
            var = k.target.id
        if isinstance(k, (ast.FunctionDef, ast.AsyncFunctionDef)):
            f = k.name.lstrip("_")
            return f if not var or var.lstrip("_") == f else f + "_" + var.lstrip("_")
    return (var or "TEXT")


def in_description(n):
    k = n
    while id(k) in eltern:
        p = eltern[id(k)]
        if isinstance(p, ast.Dict):
            for key, val in zip(p.keys, p.values):
                if val is k and isinstance(key, ast.Constant) and key.value in ("description", "title"):
                    return True
        k = p
    return False


funde = []
kinder_von_jstr = set()
for n in ast.walk(baum):
    if isinstance(n, ast.JoinedStr):
        for k in ast.walk(n):
            if k is not n:
                kinder_von_jstr.add(id(k))
for n in ast.walk(baum):
    if id(n) in doc or id(n) in kinder_von_jstr:
        continue
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        text, teile = n.value, None
    elif isinstance(n, ast.JoinedStr):
        text = None
    else:
        continue
    # Gesamtlänge schätzen
    if isinstance(n, ast.Constant):
        laenge = len(n.value)
    else:
        laenge = sum(len(v.value) for v in n.values if isinstance(v, ast.Constant))
    if laenge < minimum or in_description(n):
        continue
    funde.append(n)
funde.sort(key=lambda n: (n.lineno, n.col_offset))

# Ausschluss: Strings, die SQL / Code sind
def wirkt_wie_code(n):
    s = n.value if isinstance(n, ast.Constant) else "".join(v.value for v in n.values if isinstance(v, ast.Constant))
    return bool(re.match(r"\s*(SELECT|INSERT|UPDATE|CREATE|DELETE|PRAGMA|WITH)\b", s, re.I)) or "<" in s[:3] and "html" in s[:200].lower()

zaehler = {}
ersetzungen, abschnitte, hinweise = [], [], []
for n in funde:
    if wirkt_wie_code(n):
        hinweise.append(f"übersprungen (Code): Zeile {n.lineno}")
        continue
    basis = ziel_name(n).upper().lstrip("_") or "TEXT"
    zaehler[basis] = zaehler.get(basis, 0) + 1
    name = basis if zaehler[basis] == 1 else f"{basis}_{zaehler[basis]}"
    schl = {}
    if isinstance(n, ast.Constant):
        vorlage = n.value
    else:
        stuecke = []
        ok = True
        for v in n.values:
            if isinstance(v, ast.Constant):
                stuecke.append(v.value)
            else:
                if v.format_spec is not None or v.conversion != -1:
                    hinweise.append(f"Zeile {n.lineno}: Formatangabe in {{{ast.unparse(v.value)}}} — manuell")
                    ok = False
                    break
                ausdruck = ast.unparse(v.value)
                if isinstance(v.value, ast.Name):
                    marke = v.value.id
                else:
                    marke = None
                    for bek, a in schl.items():
                        if a == ausdruck:
                            marke = bek
                    if marke is None:
                        roh = re.sub(r"\W+", "_", ausdruck).strip("_").lower()[:24]
                        marke = roh if re.match(r"[a-z_]", roh or "1") and 0 < len(roh) <= 14 else f"ausdruck_{len(schl)+1}"
                        if marke in schl and schl[marke] != ausdruck:
                            marke = f"{marke}_{len(schl)+1}"
                schl[marke] = ausdruck
                stuecke.append("{" + marke + "}")
        if not ok:
            continue
        vorlage = "".join(stuecke)
    kern = vorlage.strip()
    if not kern:
        continue
    vorn = vorlage[:len(vorlage) - len(vorlage.lstrip())]
    hinten = vorlage[len(vorlage.rstrip()):]
    if re.search(r"(?m)^## ", kern):
        hinweise.append(f"Zeile {n.lineno}: Text enthält '## ' am Zeilenanfang — manuell")
        continue
    args = "".join(f", {k}={a}" for k, a in schl.items() if not (a == k))
    args = "".join(f", {k}={a}" for k, a in schl.items())
    aufruf = f'_p("{mdname}", "{name}"{args})'
    if vorn:
        aufruf = f'{vorn!r} + {aufruf}'
    if hinten:
        aufruf = f'{aufruf} + {hinten!r}'
    ersetzungen.append((n, aufruf))
    abschnitte.append((name, kern))
    print(f"{name:32} Zeile {n.lineno:4}  {len(kern):5} Zeichen  Platzhalter: {', '.join(schl) or '-'}")
for h in hinweise:
    print("HINWEIS", h)

if not ausfuehren:
    sys.exit(0)

# Von hinten nach vorn ersetzen (Zeilen/Spalten bleiben gültig).
zeichen = []
pos = 0
zeilenstart = [0]
for z in zeilen:
    zeilenstart.append(zeilenstart[-1] + len(z.encode("utf-8")))
roh = quelle.encode("utf-8")
for n, aufruf in sorted(ersetzungen, key=lambda x: -(x[0].lineno * 10000 + x[0].col_offset)):
    a = zeilenstart[n.lineno - 1] + n.col_offset
    e = zeilenstart[n.end_lineno - 1] + n.end_col_offset
    roh = roh[:a] + aufruf.encode("utf-8") + roh[e:]
neu = roh.decode("utf-8")
imp = "from .prompttexte import p as _p" if pfad.parent.name == "app" else "from ..prompttexte import p as _p"
# Import hinter dem letzten Top-Level-Import
m = list(re.finditer(r"(?m)^(from \S+ import .+|import .+)$", neu))
kopf = m[-1].end() if m else 0
# nur Imports am Dateianfang (vor erster def/class)
erste_def = re.search(r"(?m)^(def|class) ", neu)
m = [x for x in m if not erste_def or x.start() < erste_def.start()]
kopf = m[-1].end() if m else 0
neu = neu[:kopf] + "\n" + imp + neu[kopf:]
pfad.write_text(neu, encoding="utf-8")
md = wurzel / "app" / "prompt_texte" / mdname
alt = md.read_text(encoding="utf-8") if md.exists() else (
    f"<!-- Prompt-Texte von {pfad.as_posix()}. Eine Fassung unter DATA_DIR/prompt_texte/ ersetzt einzelne Abschnitte. -->\n")
md.write_text(alt + "".join(f"\n## {n}\n{t}\n" for n, t in abschnitte), encoding="utf-8")
print("geschrieben:", md)
