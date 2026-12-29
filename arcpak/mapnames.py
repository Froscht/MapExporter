"""Map display names from the game files.

Source 1 (always available): the string tables in IoStore - English source text, e.g.
  ST_MapSelection: ID_MAPSELECTION_DAM_FULL = "Dam Battlegrounds"
  ST_Location_RivenTides: ID_LOCATION_RIVENTIDES = "Riven Tides"
Source 2 (optional): the translations in Localization/<target>/<culture>/<target>.locres. These
live in the classic .pak files. If the pak index is readable they are found by path; otherwise
(ARC since 2026-11) the entries are scanned in file order and assigned to cultures via the
target's .locmeta (compiled culture list, same order as the culture folders in the pak).
On failure the English names are used silently.
"""
from __future__ import annotations

import re
import struct

# GUI language -> UE culture
CULTURES = {"de": "de", "en": "en", "fr": "fr", "es": "es", "it": "it", "pl": "pl",
            "pt": "pt-BR", "ru": "ru", "zh": "zh-Hans", "ja": "ja", "ko": "ko-KR"}

_TABLES = ("/ST_MapSelection.uasset", "/ST_Location.uasset", "/ST_Location_")


def _fstr(b, p):
    n = struct.unpack_from("<i", b, p)[0]
    p += 4
    if n < 0:
        return bytes(b[p:p - 2 * n]).decode("utf-16-le", "replace").rstrip("\x00"), p - 2 * n
    return bytes(b[p:p + n]).decode("utf-8", "replace").rstrip("\x00"), p + n


def read_string_table(data: bytes, table: str) -> tuple[str, dict[str, str]]:
    """FStringTable export: FString namespace, i32 count, (FString key, FString text)*.

    The namespace in the export is not always the file name: cooked tables carry the upper-case
    form (ST_ItemNames -> namespace "ST_ITEMNAMES"), so both spellings are searched and the
    largest table found wins. Returns (namespace, {key: text}); the namespace is what the
    .locres files are keyed by.
    """
    best: dict[str, str] = {}
    best_ns = table
    for name in (table, table.upper()):
        ns = name.encode() + b"\x00"
        pat = re.escape(struct.pack("<i", len(ns)) + ns)
        for m in re.finditer(pat, data):
            try:
                q = m.end()
                n = struct.unpack_from("<i", data, q)[0]
                q += 4
                if not 0 < n < 100000:
                    continue
                out = {}
                for _ in range(n):
                    k, q = _fstr(data, q)
                    v, q = _fstr(data, q)
                    out[k] = v
                if len(out) > len(best):
                    best, best_ns = out, name
            except (struct.error, UnicodeDecodeError):
                continue
    return best_ns, best


def parse_string_table(data: bytes, table: str) -> dict[str, str]:
    return read_string_table(data, table)[1]


def iter_string_tables(containers, only=_TABLES):
    """(table name, namespace, {key: source text}) for every string table in IoStore whose path
    contains one of `only` (None = all tables). Tables that exist in several containers (split
    copies) are yielded once, the largest copy wins."""
    from .iostore import package_entries
    found: dict[str, tuple[str, dict[str, str]]] = {}
    for c, path, ud in package_entries(containers, "/Localization/ST_"):
        if only is not None and not any(t in path for t in only):
            continue
        name = path.rsplit("/", 1)[-1][:-len(".uasset")]
        try:
            ns, tbl = read_string_table(c.get_chunk(ud), name)
        except Exception:
            continue
        if tbl and len(tbl) > len(found.get(name, ("", {}))[1]):
            found[name] = (ns, tbl)
    for name in sorted(found):
        yield name, found[name][0], found[name][1]


def string_tables(containers) -> dict[str, dict[str, str]]:
    return {name: tbl for name, _ns, tbl in iter_string_tables(containers)}


# ---------- .locres ----------
LOCRES_MAGIC = struct.pack("<4I", 0x7574140E, 0xFC034A67, 0x9D90154A, 0x1B7F37C3)
LOCMETA_MAGIC = struct.pack("<4I", 0xA14CEE4F, 0x83554868, 0xBD464C6C, 0x7C50DA70)


def parse_locmeta(b: bytes) -> tuple[str, str, list[str]]:
    """(native culture, native locres path, compiled cultures). Version 0 has no culture list."""
    if b[:16] != LOCMETA_MAGIC:
        raise ValueError("keine .locmeta")
    ver = b[16]
    native, p = _fstr(b, 17)
    path, p = _fstr(b, p)
    cultures = []
    if ver >= 2:   # v1 lists cultures too, but XeSS (v1) lists fewer than it ships: unusable
        n = struct.unpack_from("<i", b, p)[0]
        p += 4
        for _ in range(n):
            c, p = _fstr(b, p)
            cultures.append(c)
    return native, path, cultures


def parse_locres(b: bytes) -> dict[tuple[str, str], str]:
    """(namespace, key) -> translated text. Versions 0-3."""
    p, ver = 0, 0
    if b[:16] == LOCRES_MAGIC:
        ver = b[16]
        p = 17
    strings = []
    if ver >= 1:
        soff = struct.unpack_from("<q", b, p)[0]
        p += 8
        q = soff
        n = struct.unpack_from("<i", b, q)[0]
        q += 4
        for _ in range(n):
            s, q = _fstr(b, q)
            if ver >= 3:
                q += 4
            strings.append(s)
    if ver >= 2:
        p += 4                                   # total entry count
    out = {}
    nns = struct.unpack_from("<I", b, p)[0]
    p += 4
    for _ in range(nns):
        if ver >= 2:
            p += 4
        ns, p = _fstr(b, p)
        nk = struct.unpack_from("<I", b, p)[0]
        p += 4
        for _ in range(nk):
            if ver >= 2:
                p += 4
            key, p = _fstr(b, p)
            p += 4                               # source string hash
            if ver >= 1:
                idx = struct.unpack_from("<i", b, p)[0]
                p += 4
                txt = strings[idx] if 0 <= idx < len(strings) else ""
            else:
                txt, p = _fstr(b, p)
            out[(ns, key)] = txt
    return out


def _merge(out, culture, table, cultures):
    if cultures is None or culture in cultures:
        out.setdefault(culture, {}).update(table)


def _locres_by_path(pk, out, cultures):
    for name in pk.find(".locres"):
        m = re.search(r"/Localization/[^/]+/([^/]+)/[^/]+\.locres$", name)
        if m:
            _merge(out, m.group(1), parse_locres(pk.read(name)), cultures)


def _locres_by_scan(pk, out, cultures):
    """Without an index: consecutive .locres with the same namespace set form one localization
    target (de, en, es, ...). Its .locmeta lists the compiled cultures in pak order (by path:
    <target>/<culture>/<target>.locres) and lies between those files, or right before the first.
    A list is only used if it has exactly as many entries as the group has files; a meta inside
    the group wins over one before it. No match -> the group is skipped rather than guessed."""
    groups = []     # [namespace set, [tables], metas inside, metas right before]
    pending = []    # metas since the last group started
    for off, size, enc in pk.scan_entries():
        head = pk.read_at(off, 32 if enc else 16, enc)[:16]
        if head == LOCRES_MAGIC:
            tbl = parse_locres(pk.read_at(off, size, enc))
            sig = frozenset(ns for ns, _ in tbl)
            if groups and groups[-1][0] == sig:
                groups[-1][1].append(tbl)
            else:
                groups.append([sig, [tbl], [], pending])
                pending = []
        elif head == LOCMETA_MAGIC:
            names = parse_locmeta(pk.read_at(off, size, enc))[2]
            pending.append(names)
            if groups:
                groups[-1][2].append(names)
    for _sig, tables, inside, before in groups:
        for candidates in (inside, before):
            fits = {tuple(m) for m in candidates if len(m) == len(tables)}
            if fits:
                if len(fits) == 1:
                    for culture, tbl in zip(next(iter(fits)), tables):
                        _merge(out, culture, tbl, cultures)
                break


def load_all_locres(pak_dir, aes_keys, cultures=None, errors=None) -> dict[str, dict]:
    """{culture: {(namespace, key): text}} over all localization targets (Game, Shared, ...),
    opening the paks once. cultures=None reads every culture found. Problems are appended to
    `errors`."""
    from .pakfile import open_paks
    out = {}
    for pk in open_paks(pak_dir, aes_keys, quiet=True, errors=errors):
        try:
            if pk.files:
                _locres_by_path(pk, out, cultures)
            else:
                _locres_by_scan(pk, out, cultures)
        except Exception as e:
            if errors is not None:
                errors.append(f"{pk.path.name}: {type(e).__name__}: {e}")
        finally:
            pk.close()
    return out


def load_locres(pak_dir, aes_keys, culture: str) -> dict[tuple[str, str], str]:
    return load_all_locres(pak_dir, aes_keys, [culture]).get(culture, {})


# ---------- map folder -> name mapping ----------
def _keys_for(folder: str):
    stem = re.sub(r"_\d+$", "", folder)
    base = stem.upper()
    variants = [base]
    if base.startswith("THE"):
        variants.append(base[3:])
    if base.endswith("ARRAY"):
        variants.append(base[:-5])
    for v in variants:
        for suffix in ("FULL", "SHORT", "TITLE"):
            yield "ST_MapSelection", f"ID_MAPSELECTION_{v}_{suffix}"
        yield f"ST_Location_{stem}", f"ID_LOCATION_{v}"
        yield "ST_Location", f"ID_LOCATION_{v}"


def map_names(containers, folders, lang: str = "en", pak_dir=None, aes_keys=()) -> dict[str, str]:
    """{map folder: display name}; only maps the game has a name for."""
    tables = string_tables(containers)
    loc = {}
    culture = CULTURES.get(lang, lang)
    if culture != "en" and pak_dir:
        try:
            loc = load_locres(pak_dir, aes_keys, culture)
        except Exception:
            loc = {}
    out = {}
    for f in folders:
        for table, key in _keys_for(f):
            src = tables.get(table, {}).get(key)
            if src:
                out[f] = loc.get((table, key)) or src
                break
    return out


if __name__ == "__main__":
    import sys
    from .config import Config
    from .iostore import mount_directory
    cfg = Config.load()
    cs = mount_directory(cfg.pak_dir)
    folders = sorted({m.group(1) for c in cs for p, _ in c.entries
                      for m in [re.search(r"Maps/([^/]+)/", p)] if m})
    lang = sys.argv[1] if len(sys.argv) > 1 else "en"
    for k, v in map_names(cs, folders, lang, cfg.pak_dir, cfg.aes_keys).items():
        print(f"{k:24s} {v}")
