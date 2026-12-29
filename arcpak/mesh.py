"""Geometry readers: cooked StaticMesh and SkeletalMesh render data, spline-mesh deformation, landscape.

The StaticMesh render-data layout follows CUE4Parse (Apache-2.0), see NOTICE.
"""
import math
import struct
from collections import OrderedDict

import numpy as np


# ---------- static mesh render data ----------
SEP = 0x100


class Walk:
    def __init__(self, d, p, end):
        self.d, self.p, self.end = d, p, end

    def u8(self):
        v = self.d[self.p]; self.p += 1; return v

    def i32(self):
        v = struct.unpack_from("<i", self.d, self.p)[0]; self.p += 4; return v

    def skip(self, n):
        self.p += n
        if self.p > self.end:
            raise ValueError(f"über das Ende hinaus ({self.p - self.end} B)")

    def strip(self):
        g, c = self.d[self.p], self.d[self.p + 1]; self.p += 2; return g, c

    def bulk_array(self):
        """(offset, element size, count) of a bulk array; leaves the cursor behind it."""
        size, count = self.i32(), self.i32()
        if size < 0 or count < 0:
            raise ValueError(f"bulk array size={size} count={count}")
        off = self.p
        self.skip(size * count)
        return off, size, count


def read_buffers(w, nsec):
    """SerializeBuffers -> dict of buffer locations (absolute offsets into w.d)."""
    b = {}
    sg, sc = w.strip()
    b["pos_stride"] = w.i32()
    b["num_verts"] = w.i32()
    b["pos"] = w.bulk_array()
    vg, _vc = w.strip()
    b["num_uv"] = w.i32()
    nv2 = w.i32()
    b["full_uv"] = w.i32()
    b["high_tan"] = w.i32()
    if nv2 != b["num_verts"]:
        raise ValueError(f"NumVertices Position {b['num_verts']} gegen VertexBuffer {nv2}")
    b["tan"] = b["uv"] = None
    if not vg & 2:
        b["tan"] = w.bulk_array()
        b["uv"] = w.bulk_array()
    cg, _cc = w.strip()
    w.i32()
    ncv = w.i32()
    b["color"] = w.bulk_array() if (not cg & 2 and ncv > 0) else None

    def index_buffer():
        is32 = w.i32()
        arr = w.bulk_array()
        w.i32()                                                 # bShouldExpandTo32Bit
        return is32, arr
    b["index"] = index_buffer()
    b["rev_index"] = index_buffer() if not sc & 4 else None
    b["depth_index"] = index_buffer()
    b["rev_depth_index"] = index_buffer() if not sc & 4 else None
    if not sg & 1:
        index_buffer()                                          # Wireframe
    b["arc_index"] = index_buffer()                             # GAME_ArcRaiders
    b["arc_vertcount"] = w.i32()
    if not sc & 8:
        w.skip(24)
        w.bulk_array()                                          # rayTracingGeometry

    def sampler():
        w.skip(4 * w.i32()); w.skip(4 * w.i32()); w.skip(4)
    for _ in range(nsec):
        sampler()
    sampler()
    return b


def walk_native(d, p, end):
    w = Walk(d, p, end)
    out = {"lods": [], "nanite": None, "proxy": [], "df": []}
    w.strip()
    if w.i32() != 1:
        raise ValueError("bCooked != 1")
    w.i32(); w.i32()
    w.skip(16)
    w.skip(4 * w.i32())
    nlod = w.i32()
    if not 0 <= nlod <= 16:
        raise ValueError(f"LOD-Zahl {nlod}")
    for _ in range(nlod):
        lg, _lc = w.strip()
        ns = w.i32()
        if not 0 <= ns <= 512:
            raise ValueError(f"Sektionen {ns}")
        secs = []
        for _s in range(ns):
            mat, first, ntri, vmin, vmax = struct.unpack_from("<5i", d, w.p)
            secs.append((mat, first, ntri, vmin, vmax))
            w.skip(48)
        w.skip(56 + 4)
        cooked_out, inlined = w.i32(), w.i32()
        if cooked_out not in (0, 1) or inlined not in (0, 1):
            raise ValueError(f"bool außerhalb 0/1: {cooked_out} {inlined}")
        lod = {"sections": secs, "kind": "leer", "buffers": None, "bulk": None}
        if not lg & 2 and not cooked_out:
            w.skip(4)
            if inlined:
                lod["kind"], lod["buffers"] = "inline", read_buffers(w, ns)
            else:
                lod["kind"], lod["bulk"] = "bulk", w.i32()
                w.skip(116)
            w.skip(16)
        out["lods"].append(lod)
    w.u8()
    ng, _nc = w.strip()
    if not ng & 2:
        w.i32()
        out["nanite"] = w.i32()
        w.skip(w.i32())                                         # RootData

        def arr(elem):
            n = w.i32()
            if not 0 <= n <= (end - w.p) // max(1, elem):
                raise ValueError(f"Nanite-Feld {n} x {elem}")
            w.skip(n * elem)
        for elem in (20, 224, 4, 2, 48, 4, 4):
            arr(elem)
        w.skip(28)
        arr(2)
        w.skip(32)
    if w.i32():
        pg, _pc = w.strip()
        w.i32()
        if not pg & 2:
            for _ in range(w.i32()):
                ob = w.i32()
                if ob:
                    w.skip(48 * w.i32())
                ort, inl = w.i32(), w.i32()
                if inl:
                    raise ValueError("Proxy-LOD inline")
                out["proxy"].append(w.i32())
                if ob:
                    w.skip(44)
                if ort:
                    w.skip(32)
    cg, cc = w.strip()
    if not cg & 2 and not cc & 2:
        for _ in range(nlod):
            if w.i32():
                w.skip(53)
                w.skip(61 * w.i32())

    def df5():
        w.skip(29 + 112)
        w.skip(w.i32())
        w.skip(6)
        out["df"].append(w.i32())
    dg, dc = w.strip()
    if not dg & 2 and not dc & 1:
        for _ in range(nlod):
            if w.i32():
                df5()
            for _ in range(w.i32()):
                df5()
    out["bounds"] = struct.unpack_from("<7d", d, w.p)           # Origin, BoxExtent, SphereRadius
    w.skip(56)
    w.u8()
    for _ in range(8):
        cooked = w.i32()
        w.skip(4)
        if not cooked:
            w.skip(w.i32() * 12)
    w.strip()
    if w.i32():
        for _ in range(5):
            w.bulk_array()
    if w.i32():
        raise ValueError("bHasSpeedTreeWind")
    out["num_materials"] = w.i32()
    w.skip(40 * out["num_materials"])
    out["end"] = w.p
    return out


# ---------- decoding ------------------------------------------------------------------------------
def _half(h):
    return struct.unpack("<e", struct.pack("<H", h))[0]


def positions(d, b):
    off, size, n = b["pos"]
    if size != 12:
        raise ValueError(f"Positionsstride {size} (nur 12 = float3 gemessen)")
    import numpy as np
    # float64 result: reading float32 raw data exactly, but later Python/numpy arithmetic
    # then runs in double precision like the former struct.unpack list of tuples did
    return np.frombuffer(d, dtype="<f4", count=3 * n, offset=off).reshape(n, 3).astype(np.float64)


def indices(d, ib):
    is32, (off, size, n) = ib
    import numpy as np
    raw = d[off:off + size * n]
    if is32:
        return np.frombuffer(raw, dtype="<u4", count=len(raw) // 4)
    return np.frombuffer(raw, dtype="<u2", count=len(raw) // 2)


def normals(d, b):
    """TangentZ per vertex (FPackedNormal: Data ^ 0x80808080, byte / 127.5 - 1)."""
    if b["tan"] is None:
        return None
    import numpy as np
    off, size, n = b["tan"]
    if b["high_tan"] and size == 16:
        # High-precision tangents: FPackedRGBA16N pair per vertex, TangentX 4×u16 then
        # TangentZ 4×u16; each u16 ^ 0x8000, value = v / 32767.5 - 1
        u = np.frombuffer(d, dtype="<u2", count=8 * n, offset=off).reshape(n, 8)[:, 4:7]
        return (u.astype(np.int64) ^ 0x8000) / 32767.5 - 1
    if b["high_tan"] or size != 8:
        raise ValueError(f"Tangenten high_tan={b['high_tan']} size={size} (nicht gemessen)")
    z = np.frombuffer(d, dtype="<u4", count=2 * n, offset=off)[1::2] ^ 0x80808080
    out = np.empty((n, 3), dtype=np.float64)
    out[:, 0] = (z & 0xFF) / 127.5 - 1
    out[:, 1] = ((z >> 8) & 0xFF) / 127.5 - 1
    out[:, 2] = ((z >> 16) & 0xFF) / 127.5 - 1
    return out


def uvs(d, b, channel=0):
    if b["uv"] is None:
        return None
    import numpy as np
    off, size, count = b["uv"]
    ntc = b["num_uv"]
    n = b["num_verts"]
    if b["full_uv"]:
        if n * ntc * 8 <= len(d) - off:
            a = np.frombuffer(d, dtype="<f4", count=2 * ntc * n, offset=off).reshape(n, ntc, 2)
            return np.ascontiguousarray(a[:, channel, :], dtype=np.float64)
        # short buffer: fall back to the per-row reader (raises exactly like before)
        return [struct.unpack_from("<2f", d, off + (i * ntc + channel) * 8) for i in range(n)]
    if n * ntc * 4 <= len(d) - off:
        u = np.frombuffer(d, dtype="<u2", count=2 * ntc * n, offset=off).reshape(n, ntc, 2)[:, channel, :]
        # view, not astype: the u16 bits are the half-float, like struct "<e"
        return u.copy().view(np.float16).astype(np.float64)
    return [(_half(u), _half(v)) for u, v in
            (struct.unpack_from("<2H", d, off + (i * ntc + channel) * 4) for i in range(n))]


# ---------- skeletal mesh render data ----------
# Native USkeletalMesh data after the property block (cooked, UE5 large-world coordinates):
#   FStripDataFlags, FBoxSphereBounds ImportedBounds (7 doubles),
#   TArray<FSkeletalMaterial> (44 bytes each: FPackageIndex material, FName slot name, ...),
#   FReferenceSkeleton (bones: FName + parent index; ref pose: FTransform as 10 doubles;
#   name -> index map), bool32 bCooked, then the LODs (FSkeletalMeshLODRenderData).
# Per LOD: FStripDataFlags, bool32 bIsLODCookedOut, bool32 bInlined, RequiredBones (int16[]),
# render sections, ActiveBoneIndices (int16[]), u32 buffer size, then (inlined) the buffers:
#   FStripDataFlags, FMultiSizeIndexContainer (u8 data type size + bulk array),
#   FPositionVertexBuffer (stride, count, bulk) and FStaticMeshVertexBuffer (same layout as
#   in a StaticMesh: tangents + UVs). Skin weights and the rest follow and are not read.
SKEL_MATERIAL_SIZE = 44
SKEL_SECTION_TAIL = 30          # MaxBoneInfluences, cloth asset index, clothing data, flags


def walk_skeletal(d, p, end, lods=1):
    """Read the native part of a cooked SkeletalMesh starting at p (after the UObject trailer).
    -> {"bounds", "materials": [(package index, slot name index)], "bones": [(name index, parent)],
        "pose": [(quat, translation, scale)] (bone space, relative to the parent),
        "lods": [{"sections": [(mat, first index, ntri, first vertex, last vertex)], "buffers"}]}
    Only the first `lods` LODs are decoded (the reader stops there)."""
    w = Walk(d, p, end)
    out = {"lods": []}
    w.strip()
    out["bounds"] = struct.unpack_from("<7d", d, w.p)
    w.skip(56)
    mats = []
    for _ in range(w.i32()):
        mi, ni = struct.unpack_from("<iI", d, w.p)
        mats.append((mi, ni))
        w.skip(SKEL_MATERIAL_SIZE)
    out["materials"] = mats
    bones = []
    for _ in range(w.i32()):
        ni, _num, parent = struct.unpack_from("<IIi", d, w.p)
        bones.append((ni, parent))
        w.skip(12)
    out["bones"] = bones
    pose = []
    for _ in range(w.i32()):                     # reference pose: FTransform (quat, translation, scale)
        v = struct.unpack_from("<10d", d, w.p)
        pose.append((v[0:4], v[4:7], v[7:10]))
        w.skip(80)
    out["pose"] = pose
    w.skip(12 * w.i32())                         # name -> index map
    if w.i32() != 1:
        raise ValueError("SkeletalMesh not cooked")
    nlod = w.i32()
    if not 0 < nlod <= 16:
        raise ValueError(f"LOD count {nlod}")
    for _ in range(min(lods, nlod)):
        w.strip()
        cooked_out, inlined = w.i32(), w.i32()
        w.skip(2 * w.i32())                      # RequiredBones
        secs, bonemaps = [], []
        for _s in range(w.i32()):
            w.strip()
            mat, first, ntri = struct.unpack_from("<HII", d, w.p)
            w.skip(10)
            w.skip(4 + 1 + 4 + 4)                # bRecomputeTangent, mask channel, cast shadow, ray tracing
            base_vertex = w.i32()
            for _c in range(w.i32()):            # cloth mapping LODs: FMeshToMeshVertData, 64 bytes
                w.skip(64 * w.i32())
            nb = w.i32()                         # BoneMap: section bone index -> skeleton bone
            bonemaps.append(list(struct.unpack_from(f"<{nb}H", d, w.p)))
            w.skip(2 * nb)
            nverts = w.i32()
            w.skip(SKEL_SECTION_TAIL)
            secs.append((mat, first, ntri, base_vertex, base_vertex + nverts - 1))
        w.skip(2 * w.i32())                      # ActiveBoneIndices
        w.i32()                                  # buffer size
        lod = {"sections": secs, "bonemaps": bonemaps, "buffers": None}
        if cooked_out:
            out["lods"].append(lod)
            continue
        if not inlined:
            raise ValueError("SkeletalMesh LOD stored outside the package (not supported)")
        w.strip()
        b = {}
        dts = w.u8()
        b["index"] = (dts == 4, w.bulk_array())
        b["pos_stride"] = w.i32()
        b["num_verts"] = w.i32()
        b["pos"] = w.bulk_array()
        w.strip()
        b["num_uv"] = w.i32()
        if w.i32() != b["num_verts"]:
            raise ValueError("vertex count mismatch between position and vertex buffer")
        b["full_uv"] = w.i32()
        b["high_tan"] = w.i32()
        b["tan"] = w.bulk_array()
        b["uv"] = w.bulk_array()
        # FSkinWeightVertexBuffer: per vertex N bone indices (into the section BoneMap) then N weights
        w.strip()
        variable = w.i32()
        b["max_influences"] = w.i32()
        w.i32()                                  # total influence count
        if w.i32() != b["num_verts"]:
            raise ValueError("vertex count mismatch in the skin weight buffer")
        b["bone16"], b["weight16"] = w.i32(), w.i32()
        b["weights"] = w.bulk_array()
        b["weight_lookup"] = None
        if variable:                             # FSkinWeightLookupVertexBuffer: u32 (offset << 8 | count)
            w.strip()
            w.i32()
            b["weight_lookup"] = w.bulk_array()
        lod["buffers"] = b
        out["lods"].append(lod)
    return out


def skin_weights(d, b, sections, bonemaps, max_out=4):
    """Per vertex: ([skeleton bone] * max_out, [weight] * max_out), strongest influences first,
    weights normalized to 1. Section bone indices are mapped through the section BoneMap."""
    off, _size, _n = b["weights"]
    k = b["max_influences"]
    nv = b["num_verts"]
    raw = d[off:off + 2 * k * nv]
    joints, weights = [None] * nv, [None] * nv
    for (_mat, _first, _ntri, v0, v1), bmap in zip(sections, bonemaps):
        for v in range(v0, min(v1, nv - 1) + 1):
            rec = raw[2 * k * v:2 * k * (v + 1)]
            pairs = sorted(((rec[k + i], rec[i]) for i in range(k) if rec[k + i]), reverse=True)[:max_out]
            total = sum(w for w, _i in pairs) or 1
            jb = [bmap[i] if i < len(bmap) else 0 for _w, i in pairs]
            wb = [w / total for w, _i in pairs]
            jb += [0] * (max_out - len(jb))
            wb += [0.0] * (max_out - len(wb))
            if not pairs:
                wb[0] = 1.0
            joints[v], weights[v] = jb, wb
    for v in range(nv):                          # vertices outside every section (should not happen)
        if joints[v] is None:
            joints[v], weights[v] = [0] * max_out, [1.0] + [0.0] * (max_out - 1)
    return joints, weights


# ---------- spline mesh deformation ----------
DEFAULTS = {"StartPos": (0.0, 0.0, 0.0), "StartTangent": (100.0, 0.0, 0.0),
            "StartScale": (1.0, 1.0), "StartRoll": 0.0, "StartOffset": (0.0, 0.0),
            "EndPos": (100.0, 0.0, 0.0), "EndTangent": (100.0, 0.0, 0.0),
            "EndScale": (1.0, 1.0), "EndRoll": 0.0, "EndOffset": (0.0, 0.0)}

# ESplineMeshAxis: X=0, Y=1, Z=2. Axis permutation putting the forward axis first:
# (forward, local "x" cross axis, local "y" cross axis), as in UE CalcSliceTransform
# (X: Dir,XVec,YVec | Y: YVec,Dir,XVec | Z: XVec,YVec,Dir).
AXES = {0: (0, 1, 2), 1: (1, 2, 0), 2: (2, 0, 1)}


def params(fields):
    """Component fields (Templates.fields) -> complete parameter set with CDO defaults."""
    sp = dict(fields.get("SplineParams") or [])
    out = {}
    for k, v in DEFAULTS.items():
        x = sp.get(k, v)
        if x == "ZERO":                           # unversioned: zero fragment
            x = tuple(0.0 for _ in v) if isinstance(v, tuple) else 0.0
        out[k] = tuple(x) if isinstance(x, (list, tuple)) else x
    fa = fields.get("ForwardAxis")
    if isinstance(fa, str):                       # "enum:ESplineMeshAxis:N"
        fa = int(fa.rsplit(":", 1)[1])
    out["ForwardAxis"] = fa or 0
    out["SplineUpDir"] = tuple(fields.get("SplineUpDir") or (0.0, 0.0, 1.0))
    out["SplineBoundaryMin"] = fields.get("SplineBoundaryMin") or 0.0
    out["SplineBoundaryMax"] = fields.get("SplineBoundaryMax") or 0.0
    out["bSmoothInterpRollScale"] = bool(fields.get("bSmoothInterpRollScale"))
    return out


def _pos_coeffs(t):
    """Hermite weights of the position at t (t: float or numpy array)."""
    t2, t3 = t * t, t * t * t
    return 2 * t3 - 3 * t2 + 1, t3 - 2 * t2 + t, t3 - t2, -2 * t3 + 3 * t2


def _dir_coeffs(t):
    """Hermite weights of the tangent direction at t (t: float or numpy array)."""
    t2 = t * t
    return 6 * t2 - 6 * t, 3 * t2 - 4 * t + 1, 3 * t2 - 2 * t, -6 * t2 + 6 * t


def _norm(a):
    L = math.sqrt(a[0] ** 2 + a[1] ** 2 + a[2] ** 2)
    return (a[0] / L, a[1] / L, a[2] / L) if L > 1e-12 else (0.0, 0.0, 0.0)


def _norm_rows(A):
    """_norm for an (m, 3) array — same operations, same evaluation order."""
    import numpy as np
    L2 = A[:, 0] * A[:, 0] + A[:, 1] * A[:, 1] + A[:, 2] * A[:, 2]
    L = np.sqrt(L2)
    ok = L > 1e-12
    return np.where(ok[:, None], A / np.where(ok, L, 1.0)[:, None], 0.0)


def eval_pos(p, t):
    a, b, c, d = _pos_coeffs(t)
    S, ST, ET, E = p["StartPos"], p["StartTangent"], p["EndTangent"], p["EndPos"]
    return tuple(a * S[i] + b * ST[i] + c * ET[i] + d * E[i] for i in range(3))


def eval_dir(p, t):
    a, b, c, d = _dir_coeffs(t)
    S, ST, ET, E = p["StartPos"], p["StartTangent"], p["EndTangent"], p["EndPos"]
    return _norm(tuple(a * S[i] + b * ST[i] + c * ET[i] + d * E[i] for i in range(3)))


def _frames(p, t):
    """Vectorized CalcSliceTransform for the parameter list t: arrays
    (pos incl. offset, Dir, XVec, YVec, scale_x, scale_y) with one row per t."""
    import numpy as np
    t = np.asarray(t, dtype=np.float64)
    S, ST, ET, E = (np.asarray(p[k], dtype=np.float64)
                    for k in ("StartPos", "StartTangent", "EndTangent", "EndPos"))
    a, b, c, d = (w[:, None] for w in _pos_coeffs(t))
    pos = a * S + b * ST + c * ET + d * E
    a, b, c, d = (w[:, None] for w in _dir_coeffs(t))
    dirs = _norm_rows(a * S + b * ST + c * ET + d * E)
    up = np.asarray(p["SplineUpDir"], dtype=np.float64)
    bx = _norm_rows(np.stack([up[1] * dirs[:, 2] - up[2] * dirs[:, 1],
                              up[2] * dirs[:, 0] - up[0] * dirs[:, 2],
                              up[0] * dirs[:, 1] - up[1] * dirs[:, 0]], axis=1))
    by = _norm_rows(np.stack([dirs[:, 1] * bx[:, 2] - dirs[:, 2] * bx[:, 1],
                              dirs[:, 2] * bx[:, 0] - dirs[:, 0] * bx[:, 2],
                              dirs[:, 0] * bx[:, 1] - dirs[:, 1] * bx[:, 0]], axis=1))
    h = t * t * (3 - 2 * t) if p["bSmoothInterpRollScale"] else t
    so, eo = np.asarray(p["StartOffset"], np.float64), np.asarray(p["EndOffset"], np.float64)
    pos = pos + bx * (so[0] + (eo[0] - so[0]) * h)[:, None]
    pos = pos + by * (so[1] + (eo[1] - so[1]) * h)[:, None]
    ss, es = np.asarray(p["StartScale"], np.float64), np.asarray(p["EndScale"], np.float64)
    sc0 = ss[0] + (es[0] - ss[0]) * h
    sc1 = ss[1] + (es[1] - ss[1]) * h
    roll = p["StartRoll"] + (p["EndRoll"] - p["StartRoll"]) * h
    # math.cos/sin per value (np.cos/np.sin could differ by an ULP → different GLB bytes)
    cs = np.array([math.cos(r) for r in roll], dtype=np.float64)
    sn = np.array([math.sin(r) for r in roll], dtype=np.float64)
    xv = cs[:, None] * bx - sn[:, None] * by
    yv = cs[:, None] * by + sn[:, None] * bx
    return pos, dirs, xv, yv, sc0, sc1


def slice_frame(p, t):
    """(pos incl. offset, Dir, XVec, YVec, scale) at parameter t, as UE CalcSliceTransform."""
    o, d, xv, yv, s0, s1 = _frames(p, (float(t),))
    return tuple(o[0]), tuple(d[0]), tuple(xv[0]), tuple(yv[0]), (float(s0[0]), float(s1[0]))


def deform(pos, nrm, p, mesh_min, mesh_max):
    """Bend positions/normals in component space. mesh_min/max: mesh bounds (3-tuples);
    like UE, the StaticMesh bounds along the forward axis are used unless
    SplineBoundaryMin/Max are set."""
    import numpy as np
    f, ax, ay = AXES[p["ForwardAxis"]]
    lo, hi = mesh_min[f], mesh_max[f]
    if p["SplineBoundaryMin"] < p["SplineBoundaryMax"]:
        lo, hi = p["SplineBoundaryMin"], p["SplineBoundaryMax"]
    L = hi - lo if hi > lo else 1.0
    P = np.asarray(pos, dtype=np.float64)
    if P.size == 0:
        e = np.empty((0, 3), dtype=np.float64)
        return e, (e.copy() if nrm is not None else None)
    o, d, xv, yv, sc0, sc1 = _frames(p, (P[:, f] - lo) / L)
    out_p = (o + xv * (P[:, ax] * sc0)[:, None]) + yv * (P[:, ay] * sc1)[:, None]
    if nrm is None:
        return out_p, None
    N = np.asarray(nrm, dtype=np.float64)
    ok0, ok1 = np.abs(sc0) > 1e-9, np.abs(sc1) > 1e-9
    m = d * N[:, f][:, None]
    m = m + xv * (N[:, ax] / np.where(ok0, sc0, 1.0))[:, None]
    m = m + yv * (N[:, ay] / np.where(ok1, sc1, 1.0))[:, None]
    return out_p, _norm_rows(m)


def _selftest():
    # straight X spline with CDO defaults: (0..100) -> identity
    p = params({})
    q, _ = deform([(0, 5, 7), (100, -3, 2), (50, 1, 1)], None, p, (0, -10, -10), (100, 10, 10))
    assert all(abs(a - b) < 1e-9 for u, w in zip(q, [(0, 5, 7), (100, -3, 2), (50, 1, 1)])
               for a, b in zip(u, w)), q
    # 90° spline towards +Y: local +Y (cross axis) must map to -X (Up × Dir = Z × Y = -X)
    p = params({"SplineParams": [("EndPos", (0.0, 100.0, 0.0)), ("StartTangent", (0.0, 100.0, 0.0)),
                                 ("EndTangent", (0.0, 100.0, 0.0))]})
    q, _ = deform([(100, 1, 0)], None, p, (0, -1, -1), (100, 1, 1))
    assert all(abs(a - b) < 1e-9 for a, b in zip(q[0], (-1, 100, 0))), q


_selftest()


# ---------- landscape heightfield ----------
Q = 64          # default vertices per edge (NumSubsections=1, ComponentSizeQuads=63).
#                 Larger components exist (e.g. ComponentSizeQuads=126 -> 127 per edge); the
#                 actual Q is derived per component from the height count N = Q² (key "q").
S = 100.0       # cm per quad (RelativeScale3D X/Y of the landscape root)
ZS = 100.0      # cm per height unit (RelativeScale3D Z of the landscape root)


def parse_heights(tail):
    """Deterministic parser: N×uint16 heights (N = Q², Q vertices per edge) or None. No
    heuristics: the structure fields (1, 0, N, n, N*(n+2)) must match exactly and N must
    be a perfect square (e.g. N=4096=64², N=16129=127²)."""
    if len(tail) < 36:
        return None
    if struct.unpack_from("<i", tail, 0)[0] != 1:
        return None
    if struct.unpack_from("<i", tail, 20)[0] != 0:
        return None
    N = struct.unpack_from("<i", tail, 24)[0]
    q = int(round(N ** 0.5)) if N > 0 else 0
    if q < 2 or q * q != N:
        return None
    n = struct.unpack_from("<i", tail, 28)[0]
    if not 0 <= n <= 64:
        return None
    if len(tail) < 36 + 8 * n + 2 * N:
        return None
    if struct.unpack_from("<i", tail, 32 + 8 * n)[0] != N * (n + 2):
        return None
    # int32 (not uint16): downstream does (h - 32768), which wraps on 16-bit ints
    return np.frombuffer(tail, dtype="<u2", count=N, offset=36 + 8 * n).astype(np.int32)


def q_of(heights):
    return int(round(len(heights) ** 0.5)) if heights is not None else None


def local_box(body, quads=63):
    """CachedLocalBox, found as the FBox pattern Min=(0,0,z1) Max=(quads,quads,z2) (doubles)."""
    for off in range(0, len(body) - 56):
        m = struct.unpack_from("<3d", body, off)
        M = struct.unpack_from("<3d", body, off + 24)
        if m[0] == 0.0 and m[1] == 0.0 and M[0] == quads and M[1] == quads and abs(M[2]) < 1e4:
            return m[2], M[2]
    return None


# Memo of the last component lists, keyed on id(raw). The karte chain (placements,
# playarea, glb) parses the same umap chunks and calls components() on each — a pure
# function on (raw, schema), so the result is identical and read-only at both call
# sites. The raw ref is kept so the id cannot be recycled by a later GC.
_COMP_CACHE = OrderedDict()
_COMP_CACHE_MAX = 1024


def components(raw, pkg, smap, read_unversioned, fields=None):
    """All LandscapeComponents of the cell:
    [{index, rel (quad grid), heights, q, box, parent}].
    fields: optional (raw, pkg, e) -> fields incl. template chain (as in arcpak.placements);
    RelativeLocation is absent on the origin component (default 0)."""
    hit = _COMP_CACHE.get(id(raw))
    if hit is not None:
        _COMP_CACHE.move_to_end(id(raw))
        return hit[1]
    out = []
    for e in pkg.exports:
        cls = pkg.export_class(e, script_names=smap)
        if cls != "LandscapeComponent":
            continue
        a = pkg.header_size + e.offset
        _q, pr = read_unversioned(raw, a, a + e.size, cls)
        d = dict(pr)
        # RelativeLocation: direct values first (for LandscapeComponents the property reader
        # does not end exactly; the height trailer is not part of the properties).
        # AttachParent: template chain first. The direct reader can return the root of an
        # unrelated actor (e.g. a MergedScatterActor via the Outer chain); the template chain
        # yields the landscape actor's RootComponent.
        fl = fields(raw, pkg, e) if fields else d
        rl = d.get("RelativeLocation") or fl.get("RelativeLocation") or (0.0, 0.0, 0.0)
        h = parse_heights(raw[_q:a + e.size])
        q = q_of(h) or Q
        out.append({"index": e.index, "rel": (int(round(rl[0])), int(round(rl[1]))),
                    "heights": h, "q": q,
                    "box": local_box(raw[a:a + e.size], q - 1),
                    "parent": fl.get("AttachParent") or d.get("AttachParent")})
    if len(_COMP_CACHE) >= _COMP_CACHE_MAX:
        _COMP_CACHE.popitem(last=False)
    _COMP_CACHE[id(raw)] = (raw, out)
    return out


def continuity(comps):
    """(identical edges, total edges, summed |Δ|) between neighbouring components."""
    ok = tot = dsum = 0
    by = {c["rel"]: c for c in comps if c["heights"] is not None}
    for (rx, ry), c in by.items():
        Q = c["q"]
        for dx, dy in ((1, 0), (0, 1)):
            n = by.get((rx + (Q - 1) * dx, ry + (Q - 1) * dy))
            if n is None or n["q"] != Q:
                continue
            if dx:
                ea = c["heights"][Q - 1::Q]
                eb = n["heights"][:Q:Q]
            else:
                ea = c["heights"][(Q - 1) * Q:]
                eb = n["heights"][:Q]
            tot += 1
            dsum += int(np.abs(ea.astype(np.int64) - eb.astype(np.int64)).sum())
            ok += bool((ea == eb).all())
    return ok, tot, dsum


def build(comps, root=(0.0, 0.0, 0.0), s=S, zs=ZS):
    """Welded terrain grid in cell-local UE cm (left-handed, Z up).
    Welding: shared quad positions of neighbouring components become one vertex (their
    border heights are byte-identical). Normals are accumulated from face normals.
    Returns (pos, idx, nrm, stats) — pos/nrm are (m, 3) float64 arrays, idx a 1-D int64
    array (callers pass them through np.asarray / index with it). Vertex numbering keeps
    the first-appearance order of the original grid scan; winding (v00,v10,v11),(v00,v11,v01)
    faces +Z; per-vertex math is the same expression order as the former Python loop,
    so results are bit-identical."""
    GXl, GYl, Hl = [], [], []
    for cp in comps:
        h = cp["heights"]
        if h is None:
            continue
        rx, ry = cp["rel"]
        Q = cp["q"]
        Xg, Yg = np.meshgrid(rx + np.arange(Q, dtype=np.int64), ry + np.arange(Q, dtype=np.int64))
        GXl.append(Xg.ravel())
        GYl.append(Yg.ravel())
        Hl.append(h.reshape(Q, Q).ravel())
    if not GXl:
        return (np.empty((0, 3)), np.empty(0, np.int64), np.empty((0, 3)),
                {"vertices": 0, "dreiecke": 0, "geschweißt": 0, "normale_+z": 0})
    GX = np.concatenate(GXl)
    GY = np.concatenate(GYl)
    H = np.concatenate(Hl)
    # weld in insertion order: the first appearance of each (GX, GY) grid position keeps
    # the old dict id (np.unique sorts = x-major and must NOT be used for the ids)
    key = (GX - GX.min()) * (int(GY.max() - GY.min()) + 1) + (GY - GY.min())
    order = np.argsort(key, kind="stable")
    srt = key[order]
    boundary = np.empty(len(key), bool)
    boundary[0] = True
    boundary[1:] = srt[1:] != srt[:-1]
    grp = np.cumsum(boundary) - 1                        # group per sorted position
    grp_orig = np.empty(len(key), dtype=np.int64)
    grp_orig[order] = grp                                # group per original position
    ngroups = int(grp_orig.max()) + 1
    firstpos = np.full(ngroups, len(key), dtype=np.int64)
    np.minimum.at(firstpos, grp_orig, np.arange(len(key)))
    ins_order = np.argsort(firstpos, kind="stable")      # first appearances, original order
    new_id = np.empty(ngroups, dtype=np.int64)
    new_id[ins_order] = np.arange(ngroups, dtype=np.int64)
    vid = new_id[grp_orig]
    kp = firstpos[ins_order]
    kx, ky, hv = GX[kp], GY[kp], H[kp]
    pos = np.empty((ngroups, 3), dtype=np.float64)
    pos[:, 0] = root[0] + kx * s
    pos[:, 1] = root[1] + ky * s
    pos[:, 2] = root[2] + (hv - 32768) / 128.0 * zs
    # quad indices: corner vertex ids from the welded lattice (a missing corner was a
    # KeyError before, an IndexError now — same "cannot happen" assumption)
    x0g, y0g = int(kx.min()), int(ky.min())
    idmap = np.full((int(ky.max() - y0g) + 1, int(kx.max() - x0g) + 1), -1, dtype=np.int64)
    idmap[ky - y0g, kx - x0g] = np.arange(ngroups, dtype=np.int64)
    parts = []
    for cp in comps:
        if cp["heights"] is None:
            continue
        rx, ry = cp["rel"]
        Q = cp["q"]
        r0, c0 = ry - y0g, rx - x0g
        A = idmap[r0:r0 + Q - 1, c0:c0 + Q - 1]
        B = idmap[r0:r0 + Q - 1, c0 + 1:c0 + Q]
        C = idmap[r0 + 1:r0 + Q, c0 + 1:c0 + Q]
        D = idmap[r0 + 1:r0 + Q, c0:c0 + Q - 1]
        if (A < 0).any() or (B < 0).any() or (C < 0).any() or (D < 0).any():
            raise KeyError(f"fehlende Grid-Ecke bei Rel {rx},{ry} (Q={Q})")
        # per-quad order [a, b, c, a, c, d] exactly as the former nested loop emitted it
        parts.append(np.stack([A, B, C, A, C, D], axis=-1).ravel())
    idx = np.concatenate(parts)
    tri = idx.reshape(-1, 3)
    # np.take per corner: 4x faster than 3x fancy indexing (same gather, bit-identical).
    A, B, C = [np.take(pos, tri[:, k], axis=0) for k in range(3)]
    U, V = B - A, C - A
    F = np.cross(U, V)
    # np.bincount per corner (2.2x faster than np.add.at). The per-vertex multiset of face
    # contributions is unchanged, only the addition order differs: verified bit-identical in
    # the stored float32 normals (0 diffs over 43M real TBG01 values; any f64 reassociation
    # error ~1e-13 rel cannot flip an f32 normal).
    nrm = np.zeros((ngroups, 3), dtype=np.float64)
    for k in range(3):
        for c in range(3):
            nrm[:, c] += np.bincount(tri[:, k], weights=F[:, c], minlength=ngroups)
    # Normalize. A 1-ulp float64 difference in L (CPython's **0.5 vs np.sqrt on some inputs)
    # cannot flip the stored float32 normal (f32 spacing ~4e-9 vs f64 ulp ~1e-16 at these
    # magnitudes), so vectorized sqrt is byte-safe for the GLB and ~100x faster than a loop.
    up = int((nrm[:, 2] > 0).sum())
    L = np.sqrt(nrm[:, 0] ** 2 + nrm[:, 1] ** 2 + nrm[:, 2] ** 2)
    div = L > 1e-9
    nrm[div] /= L[div, None]
    stats = {"vertices": ngroups, "dreiecke": len(idx) // 3,
             "geschweißt": len(key) - ngroups, "normale_+z": up}
    return pos, idx, nrm, stats


# ── MorphTarget reader ─────────────────────────────────────────────────────
# Ported from CUE4Parse: CUE4Parse/UE4/Assets/Exports/Animation/UMorphTarget.cs
# plus FMorphTargetLODModel.cs and FMorphTargetDelta.cs.
#
# One UMorphTarget export per morph target (name = export FName, e.g. "female"
# for the shared body). After the UObject property block + the native-tail
# bHasGuid, the data is:
#
#   FStripDataFlags (2 bytes)
#   bCooked              (uint32 bool, modern UE5)
#   MorphLODModels:      uint32 count, then per LOD:
#       bVerticesAreStrippedForCookedBuilds  (uint32 bool)
#       if stripped:  int32 NumVertices (skipped)
#       else:         int32 N; N × FMorphTargetDelta(28 bytes each)
#       int32 NumBaseMeshVerts
#       int32 SectionIndices count + K × int32
#       uint32 bool bGeneratedByEngine
#       FString SourceFilename   (empty in ARC)
#   if bCooked:
#       uint32 bool bStoreCompressedVertices (False in ARC — CPU deltas are the data)
#
# FMorphTargetDelta is {FVector3f PositionDelta (12), FVector3f TangentZDelta
# (12), uint32 SourceIdx (4)} on modern UE5.
def morph_target_lod0_deltas(d, p, end):
    """Parse one UMorphTarget native tail and return [(src_vert_index, dx, dy, dz)]
    for LOD 0 (the one the overlay cares about). Returns [] if nothing to morph."""

    def rb(pos): return struct.unpack_from('<I', d, pos)[0] != 0, pos + 4   # bool32
    def ri(pos): return struct.unpack_from('<i', d, pos)[0], pos + 4
    def rs(pos):
        n, pos = ri(pos)
        if n == 0: return "", pos
        if n < 0:  return d[pos:pos + (-n) * 2].decode('utf-16-le', 'replace').rstrip('\x00'), pos + (-n) * 2
        return d[pos:pos + n].decode('latin-1', 'replace').rstrip('\x00'), pos + n

    # FStripDataFlags
    glob = d[p]
    p += 2
    if (glob & 2) != 0:                 # audio/visual data stripped
        return []
    bCooked, p = rb(p)
    nmod, p = ri(p)
    if nmod < 1 or nmod > 16:
        return []

    out = []
    for i in range(nmod):
        bStr, p = rb(p)
        if bStr:
            _, p = ri(p)
            n_deltas = 0
        else:
            n_deltas, p = ri(p)
            if i == 0:
                for _ in range(n_deltas):
                    dx, dy, dz = struct.unpack_from('<3f', d, p)
                    # skip tangent delta (12 bytes), read SourceIdx (4 bytes)
                    src = struct.unpack_from('<I', d, p + 24)[0]
                    out.append((src, dx, dy, dz))
                    p += 28
            else:
                p += n_deltas * 28      # higher LODs — ignored
        _nbase, p = ri(p)
        k, p = ri(p); p += k * 4
        _bGen, p = rb(p)
        _fn, p = rs(p)
    return out


def morph_targets(pkg, raw, package_fn, read_unversioned_fn, read_native_tail_fn):
    """-> {name: [(src_vert_index, dx_cm, dy_cm, dz_cm)]} over LOD 0."""
    out = {}
    from . import game as _g
    for e in pkg.exports:
        if pkg.export_class(e, script_names=_g.smap) != "MorphTarget":
            continue
        a = pkg.header_size + e.offset; end = a + e.size
        try:
            q, props = read_unversioned_fn(raw, a, end, "MorphTarget")
            q = read_native_tail_fn(raw, q, end, "MorphTarget", props, bool(e.object_flags & 0x10))
            name = e.name if hasattr(e, 'name') else f"morph{e.index}"
            out[name] = morph_target_lod0_deltas(raw, q, end)
        except Exception:
            pass
    return out
