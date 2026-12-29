"""Probe: can we read item string tables (English) from IoStore?"""
import sys, re
sys.path.insert(0, ".")
from arcpak.config import Config
from arcpak.iostore import mount_directory, package_entries
from arcpak.mapnames import parse_string_table

cfg = Config.load()
cs = mount_directory(cfg.pak_dir)

cands = []
for c, path, ud in package_entries(cs, ""):
    name = path.rsplit("/", 1)[-1]
    if name.startswith("ST_") and name.endswith(".uasset"):
        cands.append((c, path, ud))
print("string-table assets:", len(cands))

ITEMISH = re.compile(r"Weapon|Equipment|Item|Trinket|Outfit|Ammo|Mod|Quest|WorldObjects|Rarity|Store|Shop|Exfil|POI|Map|Location", re.I)
ok = fail = 0
for c, path, ud in cands:
    name = path.rsplit("/", 1)[-1][:-len(".uasset")]
    try:
        tbl = parse_string_table(c.get_chunk(ud), name)
    except Exception as e:
        fail += 1
        continue
    if not tbl:
        fail += 1
        continue
    ok += 1
    if ITEMISH.search(name):
        items = list(tbl.items())[:6]
        print(f"\n== {name} ({len(tbl)} keys)")
        for k, v in items:
            print(f"   {k:44s} {v[:60]!r}")
print(f"\nparsed ok={ok} empty/fail={fail}")
