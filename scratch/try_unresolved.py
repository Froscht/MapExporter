"""Resolve NewESP's not_resolved_yet.json against the game files (v5).

For each unresolved class:
  core    = class name minus its prefix, underscores kept  (DA_Item_Salvage_Paint -> Salvage_Paint)
  family  = assets named  <prefix><core>  for every known prefix  (DA_UIMetaData_Salvage_Paint, ...)
            - no suffix matching, so ..._LaserTrap_SmokeGrenade does not pollute ..._SmokeGrenade
  keys    = every ST_/ID_ identifier referenced by the family's uasset name table or uexp data
  name    = the highest-ranked string-table value for those keys (display names beat descriptions,
            generic prompts are rejected); ties are reported as ambiguous, never guessed.
"""
import json, re, sys, collections
sys.path.insert(0, ".")
from arcpak.config import Config
from arcpak.iostore import mount_directory, package_entries

NR = "/run/media/frost/Coding Stuf/Linux/NewESP/data/not_resolved_yet.json"
CACHE = "scratch/_st_cache3.json"

d = json.load(open(NR))
tables = json.load(open(CACHE))
key2 = {}
for tn, t in tables.items():
    for k, v in t.items():
        key2.setdefault(k.upper(), []).append((tn, v))

BAD = re.compile(r"INGAMEINTERACTION|USEINDICATOR|SELLING|USE_ON|CODEX|INFOROW|PURCHASABLE"
                 r"|RARITY|_DESC$|_DESCRIPTION$|QUEST|VOICELINE|DIALOGUE|TUTORIAL|TRIAL", re.I)

def rank(table, key):
    """higher = more likely this item's display name; 0 = not a name"""
    if BAD.search(table) or BAD.search(key):
        return 0
    n = table.upper()
    if "ITEMNAMES" in n or "ITEMNAME_" in n: return 6
    if "ENEMY" in n: return 5
    if "TRINKET" in n or "WORLDOBJECT" in n or "OUTPOST_FURNITURE" in n: return 4
    if "DEPLOYABLE" in n or "GADGET" in n: return 4
    # ST_ItemDescriptions.ID_ITEMDESCRIPTIONS_OLDBOOK is the NAME, ..._OLDBOOK_DESCRIPTION the text
    if "ITEMDESCRIPTION" in n: return 3
    if n.startswith("ST_"): return 2
    return 0

cfg = Config.load()
cs = mount_directory(cfg.pak_dir)
ANY_KEY = re.compile(rb"(?:ST|ID)_[A-Z0-9_]{8,}")
KEEP = re.compile(r"(?:ST|ID)_(ITEM|ENEMY|TRINKET|WORLD|OUTPOST|DEPLOY|GADGET|CONTAINER)", re.I)

PREFIXES = ("DA_UIMetaData_", "DA_Item_", "DA_Persistence_", "BP_Item_", "C_",
            "DA_EnemyMetaData_", "DA_EnemyType_", "DA_Persistence_Enemy_", "DA_PingInfo_", "BP_")
by_family = collections.defaultdict(list)     # "PREFIX|CORE" -> [(path, ud, container)]
for c, path, ud in package_entries(cs, ""):
    if not path.endswith((".uasset", ".uexp")):
        continue
    stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0].upper()
    for p in PREFIXES:
        pu = p.upper()
        if stem.startswith(pu) and len(stem) > len(pu):
            by_family[f"{pu}|{stem[len(pu):]}"].append((path, ud, c))

def fam_keys(core):
    out = {}
    for p in PREFIXES:
        for path, ud, c in by_family.get(f"{p.upper()}|{core}", ()):
            try:
                blob = c.get_chunk(ud)
            except Exception:
                continue
            for m in ANY_KEY.finditer(blob):
                k = m.group().decode().upper()
                if KEEP.match(k):
                    out.setdefault(k, path.rsplit("/", 1)[-1])
    return out

def candidates(keys, core):
    """(rank, key, text, table, asset) for every string table the family references"""
    out = []
    for k, src in keys.items():
        for cand in (k, k.replace("ST_", "ID_"), "ID_" + k[3:] if k.startswith("ST_") else k):
            if cand not in key2:
                continue
            tn, v = key2[cand][0]
            r = rank(tn, cand)
            if not r:
                continue
            if core and core.replace("_", "") in cand.replace("_", ""):
                r += 1                          # key mentions the class itself -> trust it more
            out.append((r, cand, v, tn, src))
    if not out:
        return []
    top = max(r for r, *_ in out)
    return [(c, v, tn, src, r) for r, c, v, tn, src in out if r == top]

def core_of(name):
    n = name[:-2] if name.endswith("_C") else name
    for p in PREFIXES:
        if n.startswith(p):
            return n[len(p):].upper()
    return n.upper()

report = {}
for section in ("items", "containers", "bots"):
    rows = []
    for name in d[section]:
        core = core_of(name)
        cands = candidates(fam_keys(core), core)
        uniq = list(dict.fromkeys(c[1] for c in cands))
        if len(uniq) == 1:
            conf = "ref" if cands[0][4] >= 4 else "weak"
            c = cands[0]
        elif len(uniq) > 1:
            conf, c = "ref?", cands[0]
        else:
            conf, c = "none", (None, None, None, None, 0)
        rows.append({"class": name, "core": core, "confidence": conf,
                     "key": c[0], "name": c[1], "table": c[2], "asset": c[3],
                     "alternatives": uniq[1:]})
    report[section] = rows

print(f"{'section':12s} {'named':>6} {'of':>5}   ref / weak / ambiguous / none")
tot = ok = 0
for section, rows in report.items():
    n = sum(1 for r in rows if r["name"])
    c = collections.Counter(r["confidence"] for r in rows)
    tot += len(rows); ok += n
    print(f"{section:12s} {n:6d} {len(rows):5d}   {c['ref']} / {c['weak']} / {c['ref?']} / {c['none']}")
print(f"{'TOTAL':12s} {ok:6d} {tot:5d}")

for section in ("items", "containers", "bots"):
    rows = report[section]
    print(f"\n===== {section} - resolved by asset reference")
    for r in rows:
        if r["confidence"] == "ref":
            print(f"  {r['class']:48s} {r['name']!r:32} <- {r['key']} ({r['table']})")
    print(f"----- {section} - WEAK (only a description table carries the text)")
    for r in rows:
        if r["confidence"] == "weak":
            print(f"  {r['class']:48s} {r['name']!r:32} <- {r['key']} ({r['table']})")
    print(f"----- {section} - AMBIGUOUS (several names at the same rank)")
    for r in rows:
        if r["confidence"] == "ref?":
            print(f"  {r['class']:48s} {r['name']!r}  also: {r['alternatives']}")
    print(f"----- {section} - no display string referenced")
    for r in rows:
        if r["confidence"] == "none":
            print(f"  {r['class']:48s}")

lang = {"_meta": {"source": "MapExporter scratch/try_unresolved.py",
                  "note": "ref = a name table references it directly; see _review for the rest"},
        "items": {}, "containers": {}, "bots": {}, "_weak": {}, "_review": {}}
for section, rows in report.items():
    for r in rows:
        if r["confidence"] == "ref":
            lang[section][r["class"]] = r["name"]
        elif r["confidence"] == "weak":
            lang["_weak"][r["class"]] = r["name"]
        else:
            lang["_review"][r["class"]] = {"candidates": [r["name"]] + r["alternatives"],
                                           "key": r["key"], "table": r["table"]}
json.dump(lang, open("out/lang_game_names.json", "w"), indent=2, ensure_ascii=False)
json.dump(report, open("scratch/_unresolved_report.json", "w"), indent=1, ensure_ascii=False)
n = sum(len(lang[s]) for s in ("items", "containers", "bots"))
print(f"\nwrote out/lang_game_names.json: {n} ref names, {len(lang['_weak'])} weak, "
      f"{len(lang['_review'])} to review")
