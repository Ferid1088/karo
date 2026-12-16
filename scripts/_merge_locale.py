"""Hilfsskript: fuegt Uebersetzungspaare zu app/locales/en.json hinzu.

Aufruf: python3 scripts/_merge_locale.py paare.py   (Datei definiert P = {...})
"""
import json, sys, pathlib
ziel = pathlib.Path(__file__).resolve().parent.parent / "app" / "locales" / "en.json"
alt = json.loads(ziel.read_text(encoding="utf-8")) if ziel.exists() else {}
ns = {}
exec(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"), ns)
alt.update(ns["P"])
ziel.write_text(json.dumps(dict(sorted(alt.items())), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print(len(alt), "Eintraege")
