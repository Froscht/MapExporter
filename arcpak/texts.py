"""Game texts (string tables) in all languages -> CSV/JSON.

Source text: the string tables in IoStore (ST_ItemNames_Firearms, ST_Quests, ...; English).
Translations: Localization/<target>/<culture>/<target>.locres in the classic .pak files, keyed
by (string-table namespace, key). ARC's pak index is unreadable, so mapnames finds them by
scanning the pak entries (see mapnames._locres_by_scan). If nothing is found, only the source
text is exported and the reason is printed.

One file per table: rows = keys, columns = key, source text, one column per culture. A missing
translation stays empty (no fallback to English, so gaps stay visible).
"""
from __future__ import annotations

import csv
import json
import os
import sys
import time

from .config import APP_DIR, Config, report_progress
from .mapnames import CULTURES, iter_string_tables, load_all_locres

HELP = """Spieltexte (String-Tabellen) in allen Sprachen exportieren.

    python tools/mapexport.py texte list   [--filter=ItemNames]
    python tools/mapexport.py texte export [Tabelle …|alle] [--filter=…] [--sprachen=de,en,fr,…]
                                           [--format=csv|json] [--out=ORDNER]

Beispiele:
    texte export ST_ItemNames_Firearms            Waffennamen, alle Sprachen -> out/texts/*.csv
    texte export --filter=ItemNames --format=json alle Item-Namen-Tabellen als JSON
Sprachen: GUI-Kürzel (de, en, fr, es, it, pl, pt, ru, zh, ja, ko) oder UE-Kultur (zh-Hant, tr, uk, …);
ohne --sprachen alle, die das Spiel mitbringt. CSV ist UTF-8 mit BOM (öffnet direkt in Excel).
"""

FORMATS = ("csv", "json")


def catalogue(containers=None) -> list[tuple[str, str, dict[str, str]]]:
    """[(table name, locres namespace, {key: source text})] for every string table, by name."""
    if containers is None:
        from . import game
        containers = game.containers()
    return list(iter_string_tables(containers, only=None))


def translations(cultures=None, cfg=None) -> tuple[dict[str, dict], list[str]]:
    """({culture: {(namespace, key): text}}, problems). Never raises for pak/AES errors."""
    cfg = cfg or Config.load()
    errors: list[str] = []
    try:
        loc = load_all_locres(cfg.pak_dir, cfg.aes_keys, cultures, errors)
    except Exception as e:
        loc = {}
        errors.append(f"{type(e).__name__}: {e}")
    return loc, errors


def culture_order(found) -> list[str]:
    """Cultures in GUI-language order, unknown ones after that alphabetically."""
    known = [c for c in CULTURES.values() if c in found]
    return known + sorted(c for c in found if c not in known)


def rows(namespace: str, table: str, entries: dict[str, str], loc: dict[str, dict],
         cultures: list[str]) -> list[dict[str, str]]:
    """One dict per key: {"key", "quelle", <culture>: text}. The locres namespace is usually the
    exported one (often upper case); the file name is tried as a fallback."""
    out = []
    for key, src in entries.items():
        row = {"key": key, "quelle": src}
        for c in cultures:
            d = loc.get(c, {})
            row[c] = d.get((namespace, key)) or d.get((table, key)) or ""
        out.append(row)
    return out


def write_table(path: str, data: list[dict[str, str]], columns: list[str], fmt: str) -> str:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if fmt == "json":
        with open(path, "w", encoding="utf-8") as f:
            json.dump({r["key"]: {c: r[c] for c in columns if c != "key"} for r in data}, f,
                      ensure_ascii=False, indent=1)
    else:
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=columns)
            w.writeheader()
            w.writerows(data)
    return path


def run(names=(), flt: str = "", languages=None, fmt: str = "csv", out_dir: str | None = None,
        log=print) -> list[str]:
    """Export the selected tables; returns the written paths. names: table names or substrings
    (empty / "alle" = all), flt: substring filter, languages: GUI codes or cultures (None = all
    the game ships)."""
    if fmt not in FORMATS:
        raise ValueError(f"Format '{fmt}' unbekannt ({', '.join(FORMATS)})")
    wanted = [n.lower() for n in names if n.lower() != "alle"]
    flt = flt.lower()
    tables = [t for t in catalogue() if not flt or flt in t[0].lower()]
    if wanted:
        lower = {t[0].lower() for t in tables}
        # an exact table name selects only that table; anything else is a substring
        tables = [t for t in tables
                  if any(w == t[0].lower() or (w not in lower and w in t[0].lower()) for w in wanted)]
    if not tables:
        raise SystemExit("keine passende String-Tabelle (texte list zeigt alle)")

    cultures = [CULTURES.get(x, x) for x in languages] if languages else None
    loc, errors = translations(cultures)
    if not loc:
        log("Übersetzungen nicht lesbar — exportiere nur den Quelltext (Englisch).")
        log("  keine .locres mit zuordenbarer Kulturliste (.locmeta) in den .pak-Dateien gefunden")
        if errors:
            log(f"  {len(errors)} Problem(e), erstes: {errors[0]}")
    elif cultures:
        missing = [c for c in cultures if c not in loc]
        if missing:
            log(f"nicht im Spiel gefunden: {', '.join(missing)}")
    return write_tables(tables, loc, culture_order(loc), fmt, out_dir)


def write_tables(tables, loc, cultures: list[str], fmt: str = "csv", out_dir: str | None = None,
                 progress=report_progress) -> list[str]:
    """One file per (table, namespace, entries) with the given culture columns; returns the paths."""
    out_dir = out_dir or default_out_dir()
    columns = ["key", "quelle"] + list(cultures)
    written = []
    for i, (table, ns, entries) in enumerate(tables):
        path = os.path.join(out_dir, f"{table}.{fmt}")
        written.append(write_table(path, rows(ns, table, entries, loc, cultures), columns, fmt))
        progress(i + 1, len(tables))
    return written


def default_out_dir() -> str:
    return os.path.join(str(APP_DIR), "out", "texts")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in ("list", "export"):
        raise SystemExit(HELP)
    cmd, rest = argv[0], argv[1:]
    flags = [a for a in rest if a.startswith("--")]
    words = [a for a in rest if not a.startswith("--")]

    def opt(name, default=None):
        return next((a[len(name) + 1:] for a in flags if a.startswith(name + "=")), default)

    t0 = time.time()
    if cmd == "list":
        flt = (opt("--filter") or "").lower()
        cat = [t for t in catalogue() if not flt or flt in t[0].lower()]
        print(f"{len(cat)} String-Tabellen, Suche '{flt or '—'}'")
        for name, _ns, entries in cat:
            print(f"{len(entries):6d}  {name}")
        return

    langs = [x.strip() for x in opt("--sprachen", "").split(",") if x.strip()] or None
    paths = run(words, opt("--filter", ""), langs, opt("--format", "csv"), opt("--out"))
    print(f"{len(paths)} Tabellen exportiert nach {os.path.dirname(paths[0])} "
          f"({time.time() - t0:.1f} s)")


if __name__ == "__main__":
    main()
