"""Quick probe: which string tables / locres are actually readable?"""
import re, sys, collections
sys.path.insert(0, ".")
from arcpak.config import Config
from arcpak.iostore import mount_directory, package_entries
from arcpak.mapnames import parse_string_table, parse_locres, load_locres

cfg = Config.load()
cs = mount_directory(cfg.pak_dir)

tables = collections.Counter()
for c, path, ud in package_entries(cs, ""):
    name = path.rsplit("/", 1)[-1]
    if name.startswith("ST_") and name.endswith(".uasset"):
        tables[path] += 1
print(f"{len(tables)} string-table assets in IoStore:")
for p in sorted(tables):
    print("   ", p)

# pak index -> locres files
from arcpak.pakfile import open_paks
paks = open_paks(cfg.pak_dir, cfg.aes_keys)
print(f"\n{len(paks)} paks with readable index")
loc = []
for pk in paks:
    for k in pk.files:
        if "ocalization" in k:
            loc.append((pk.path.name, k, pk.files[k][1]))
print(f"{len(loc)} localization files in pak indexes:")
for a in sorted(loc)[:40]:
    print("   ", a)
