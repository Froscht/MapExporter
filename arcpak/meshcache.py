"""arcpak.meshcache — turns a map GLB from arcpak.mapglb into a static line-of-sight cache for NewESP.

NewESP's GLB loader (LoadStaticTbFromGlb) reads POSITION as UE world space (cm, Z up) and applies
no node transforms. A map GLB is the opposite: glTF m/Y up with one node per placement. This step
bakes every node matrix into the vertices, converts back to UE (inverse of the gltf.py convention:
UE = (x, z, y) · 100) and writes one mesh per tag:
    static     everything else
    landscape  meshes mapglb names "Landscape …" (NewESP tags a mesh named "landscape" as terrain)
Each mesh has its own vertex buffer — the loader re-reads POSITION once per primitive.
Door/hatch leaves are dropped: NewESP decodes movable parts live into its dynamic BVH, baked in they
would count as permanently closed. Matched on the mesh name, and on the node (component) name only
when that is not just the mesh name plus a suffix — those suffixes are sockets like "_WIN_DOOR_A" on
static window/balcony parts. Frames, walls with a door opening and closed doors (KEEP) stay.

Output name is the runtime level name NewESP looks up: <Map>_P when the placements come from
Maps/<Map>/<Map>_P(.umap or its /_Generated_/ cells), otherwise <Map> (e.g. PracticeRangeArray).

    python tools/mapexport.py meshcache <Map> [--quelle=…glb] [--ziel=ORDNER] [--voll]
    --quelle  source GLB (default out/map/<Map>_vereinfacht.glb, else out/map/<Map>.glb)
    --voll    prefer out/map/<Map>.glb even if a simplified one exists (several times the triangles)
    --ziel    output folder (default out/meshcache/); e.g. NewESP/data/meshcache

Importing this module has no side effects. The API is run(); main() is the CLI entry point.
"""
import json
import os
import shutil
import struct
import tempfile

from .config import APP_DIR

MAP_DIR = os.path.join(str(APP_DIR), "out", "map")
SKIP = ("door", "hatch")
# static parts named after a door: frames, walls/ceilings with an opening, doorways, trims, tape
KEEP = ("frame", "wall", "ceiling", "doorway", "doordl", "doorblend", "doorsleeve", "doortape", "doorclosed")


def is_movable(node_name, mesh_name):
    """True for door/hatch leaves (see module docstring); static frames and socket suffixes stay."""
    names = [mesh_name] if node_name.startswith(mesh_name) else [mesh_name, node_name]
    for s in names:
        s = s.lower()
        if any(k in s for k in SKIP) and not any(k in s for k in KEEP):
            return True
    return False

_GLB_MAGIC, _JSON, _BIN = 0x46546C67, 0x4E4F534A, 0x004E4942
_CT = {5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
_NC = {"SCALAR": 1, "VEC3": 3}


def _read_glb(path):
    with open(path, "rb") as f:
        b = f.read()
    magic, _ver, _len = struct.unpack_from("<III", b, 0)
    if magic != _GLB_MAGIC:
        raise SystemExit(f"keine GLB-Datei: {path}")
    jl = struct.unpack_from("<I", b, 12)[0]
    j = json.loads(b[20:20 + jl])
    o = 20 + jl
    bl = struct.unpack_from("<I", b, o)[0]
    return j, memoryview(b)[o + 8:o + 8 + bl]


def _accessor(np, j, bin_, i):
    a = j["accessors"][i]
    v = j["bufferViews"][a["bufferView"]]
    n, dt = _NC[a["type"]], np.dtype(_CT[a["componentType"]])
    start = v.get("byteOffset", 0) + a.get("byteOffset", 0)
    stride = v.get("byteStride", 0) or dt.itemsize * n
    out = np.ndarray((a["count"], n), dt, bin_, start, (stride, dt.itemsize))
    return out if n > 1 else out[:, 0]


def _node_matrix(np, n):
    if "matrix" in n:
        return np.array(n["matrix"], float).reshape(4, 4).T
    x, y, z, w = n.get("rotation", (0, 0, 0, 1))
    m = np.eye(4)
    m[:3, :3] = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                          [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                          [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]) \
        * np.array(n.get("scale", (1, 1, 1)))
    m[:3, 3] = n.get("translation", (0, 0, 0))
    return m


def runtime_name(name, map_dir=MAP_DIR):
    """<Map>_P if the map's placements come from its persistent level <Map>_P — the .umap itself or
    its World-Partition cells under Maps/<Map>/<Map>_P/_Generated_/ (MountainCompound has only those)."""
    marker = f"/Maps/{name}/{name}_P"
    try:
        with open(os.path.join(map_dir, f"{name}_placements.jsonl"), encoding="utf-8") as f:
            if any(marker in line for line in f):
                return f"{name}_P"
    except FileNotFoundError:
        pass
    return name


def source_glb(name, voll=False, map_dir=MAP_DIR):
    for stem in ([name] if voll else [f"{name}_vereinfacht", name]):
        p = os.path.join(map_dir, f"{stem}.glb")
        if os.path.exists(p):
            return p
    raise SystemExit(f"keine Karten-GLB für {name} in {map_dir} — erst `mapexport.py karte {name}`")


def run(name, quelle=None, ziel=None, voll=False):
    """Writes <ziel>/<runtime name>.glb and returns its path."""
    import numpy as np
    src = quelle or source_glb(name, voll)
    ziel = ziel or os.path.join(str(APP_DIR), "out", "meshcache")
    os.makedirs(ziel, exist_ok=True)
    out = os.path.join(ziel, runtime_name(name) + ".glb")
    print(f"[{name}] {os.path.basename(src)} → {out}", flush=True)

    j, bin_ = _read_glb(src)
    meshes = []
    for m in j.get("meshes", []):
        parts = [(_accessor(np, j, bin_, p["attributes"]["POSITION"]).astype(np.float64),
                  _accessor(np, j, bin_, p["indices"]).astype(np.uint32))
                 for p in m["primitives"] if p.get("mode", 4) == 4 and "indices" in p]
        meshes.append(("landscape" if m.get("name", "").lower().startswith("landscape") else "static", parts))

    # glTF m (x, y, z) -> UE cm (x, z, y), applied after the node's world matrix
    to_ue = np.array([[100., 0, 0, 0], [0, 0, 100., 0], [0, 100., 0, 0], [0, 0, 0, 1]])
    tmp = tempfile.mkdtemp(prefix=".meshcache_", dir=ziel)    # spill to disk: up to ~80 M triangles
    try:
        grp = {k: {"p": open(os.path.join(tmp, k + ".p"), "wb"), "i": open(os.path.join(tmp, k + ".i"), "wb"),
                   "n": 0, "lo": np.full(3, np.inf), "hi": np.full(3, -np.inf)} for k in ("static", "landscape")}
        skipped = 0
        scene = j["scenes"][j.get("scene", 0)] if j.get("scenes") else {"nodes": []}
        stack = [(r, np.eye(4)) for r in scene["nodes"]]
        while stack:
            ni, parent = stack.pop()
            n = j["nodes"][ni]
            if "mesh" in n and is_movable(n.get("name", ""), j["meshes"][n["mesh"]].get("name", "")):
                skipped += 1
                continue
            w = parent @ _node_matrix(np, n)
            if "mesh" in n:
                u = to_ue @ w
                tag, parts = meshes[n["mesh"]]
                g = grp[tag]
                for pos, idx in parts:
                    v = (pos @ u[:3, :3].T + u[:3, 3]).astype(np.float32)
                    g["lo"], g["hi"] = np.minimum(g["lo"], v.min(0)), np.maximum(g["hi"], v.max(0))
                    g["p"].write(v.tobytes())
                    g["i"].write((idx + np.uint32(g["n"])).tobytes())
                    g["n"] += len(pos)
            stack.extend((c, w) for c in n.get("children", ()))

        gj = {"asset": {"version": "2.0", "generator": "arcpak.meshcache (UE cm, Z up)"},
              "scene": 0, "scenes": [{"nodes": []}], "nodes": [], "meshes": [],
              "buffers": [], "bufferViews": [], "accessors": []}
        files, off = [], 0
        for tag, g in grp.items():
            g["p"].close()
            g["i"].close()
            if not g["n"]:
                continue
            pl, il = os.path.getsize(g["p"].name), os.path.getsize(g["i"].name)
            print(f"  {tag:9} {g['n']:>12,} Vertices {il // 12:>12,} Dreiecke", flush=True)
            bv, ac = len(gj["bufferViews"]), len(gj["accessors"])
            gj["bufferViews"] += [{"buffer": 0, "byteOffset": off, "byteLength": pl, "target": 34962},
                                  {"buffer": 0, "byteOffset": off + pl, "byteLength": il, "target": 34963}]
            gj["accessors"] += [{"bufferView": bv, "componentType": 5126, "count": g["n"], "type": "VEC3",
                                 "min": g["lo"].tolist(), "max": g["hi"].tolist()},
                                {"bufferView": bv + 1, "componentType": 5125, "count": il // 4, "type": "SCALAR"}]
            gj["meshes"].append({"name": tag, "primitives": [{"attributes": {"POSITION": ac},
                                                               "indices": ac + 1, "mode": 4}]})
            gj["scenes"][0]["nodes"].append(len(gj["nodes"]))
            gj["nodes"].append({"mesh": len(gj["meshes"]) - 1})
            files += [g["p"].name, g["i"].name]
            off += pl + il
        print(f"  {skipped:,} Tür-/Luken-Knoten ausgelassen", flush=True)
        if not files:
            raise SystemExit(f"{src} enthält keine Dreiecke")
        gj["buffers"].append({"byteLength": off})
        js = json.dumps(gj, separators=(",", ":")).encode()
        js += b" " * (-len(js) % 4)
        total = 28 + len(js) + off
        if total >= 2 ** 32:
            raise SystemExit(f"Ergebnis > 4 GiB (GLB-Grenze) — vereinfachte Quelle verwenden")
        part = out + ".part"                                    # never leave a half-written cache
        with open(part, "wb") as o:
            o.write(struct.pack("<III", _GLB_MAGIC, 2, total))
            o.write(struct.pack("<II", len(js), _JSON) + js)
            o.write(struct.pack("<II", off, _BIN))
            for f in files:
                with open(f, "rb") as s:
                    shutil.copyfileobj(s, o, 1 << 24)
        os.replace(part, out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def parse_options(argv) -> dict:
    names = [a for a in argv if not a.startswith("--")]
    if not names:
        raise SystemExit("meshcache braucht einen Map-Namen, z. B. PracticeRangeArray")

    def opt(key):
        return next((a[len(key) + 1:] for a in argv if a.startswith(key + "=")), None)
    return {"name": names[0].strip("/").split("/")[-1], "quelle": opt("--quelle"), "ziel": opt("--ziel"),
            "voll": "--voll" in argv}


def main(argv=None) -> str:
    return run(**parse_options(list(argv or [])))
