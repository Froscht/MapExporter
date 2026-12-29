"""Reader for classic UE .pak files (version 11/12) as used by ARC Raiders.

Layout: the whole file is Theia-encrypted (sidecar <file>.pak.meta, as with .ucas); underneath
is a normal UE5 pak: footer at the end of the file, AES-encrypted index with "encoded entries"
and a full directory index. Mainly needed for the localization files
(Localization/Game/<culture>/Game.locres), which are not stored in IoStore.

The index cannot always be read: since the 2026-11 patch ARC protects it with something other
than the data AES key (the key still decrypts encrypted entries, verified). scan_entries() then
walks the entries themselves - each one is preceded by its serialized FPakEntry, large files are
aligned to 64 KiB with zero padding - which reaches the index offset byte-exactly.
"""
from __future__ import annotations

import struct
from pathlib import Path

from Crypto.Cipher import AES

from .crypto import TheiaDecryptor

PAK_MAGIC = 0x5A6F12E1


def _fstring(b, p):
    n = struct.unpack_from("<i", b, p)[0]
    p += 4
    if n == 0:
        return "", p
    if n < 0:
        s = bytes(b[p:p - 2 * n]).decode("utf-16-le", "replace")
        return s.rstrip("\x00"), p - 2 * n
    s = bytes(b[p:p + n]).decode("utf-8", "replace")
    return s.rstrip("\x00"), p + n


class PakFile:
    def __init__(self, path, aes_keys=()):
        self.path = Path(path)
        self.size = self.path.stat().st_size
        meta = Path(str(self.path) + ".meta")
        self._theia = TheiaDecryptor(meta.read_bytes(), self.size) if meta.exists() else None
        self._keys = [bytes.fromhex(k["key"] if isinstance(k, dict) else k) for k in aes_keys]
        self._f = None
        self.files: dict[str, tuple[int, int, bool]] = {}   # path -> (offset, size, encrypted)
        self._read_footer()
        try:
            self._read_index()
        except Exception as e:      # see module docstring; scan_entries() still works
            self.index_error = f"{type(e).__name__}: {e}"
        else:
            self.index_error = None

    # ---- raw access ----
    def _read(self, off, n) -> bytearray:
        if self._f is None:
            self._f = open(self.path, "rb")
        self._f.seek(off)
        data = bytearray(self._f.read(n))
        if self._theia is not None:
            self._theia.decrypt_range(data, off)
        return data

    def _aes(self, data) -> bytes:
        if not self._keys:
            raise ValueError(f"{self.path.name}: Index ist verschlüsselt, aber kein AES-Key gesetzt")
        return AES.new(self._keys[0], AES.MODE_ECB).decrypt(bytes(data[:len(data) // 16 * 16]))

    def _block(self, off, n, encrypted) -> bytes:
        if not encrypted:
            return bytes(self._read(off, n))
        return self._aes(self._read(off, (n + 15) // 16 * 16))[:n]

    # ---- Index ----
    def _read_footer(self):
        tail_n = min(self.size, 1024)
        tail = self._read(self.size - tail_n, tail_n)
        i = tail.rfind(struct.pack("<I", PAK_MAGIC))
        if i < 1:
            raise ValueError(f"{self.path.name}: kein Pak-Footer")
        self._enc_index = tail[i - 1] != 0
        self.version, self.index_offset, self.index_size = struct.unpack_from("<IQQ", tail, i + 4)
        if self.version < 10:
            raise ValueError(f"{self.path.name}: Pak-Version {self.version} nicht unterstützt")

    def _read_index(self):
        enc_index = self._enc_index
        idx = self._block(self.index_offset, self.index_size, enc_index)
        self.mount, p = _fstring(idx, 0)
        n_entries, _seed = struct.unpack_from("<iQ", idx, p); p += 12
        has_hash = struct.unpack_from("<i", idx, p)[0]; p += 4
        if has_hash:
            p += 8 + 8 + 20
        has_full = struct.unpack_from("<i", idx, p)[0]; p += 4
        if not has_full:
            raise ValueError(f"{self.path.name}: kein vollständiger Verzeichnis-Index")
        doff, dsz = struct.unpack_from("<qq", idx, p); p += 8 + 8 + 20
        enc_size = struct.unpack_from("<i", idx, p)[0]; p += 4
        self._encoded = bytes(idx[p:p + enc_size])
        d = self._block(doff, dsz, enc_index)
        q = 0
        ndirs = struct.unpack_from("<i", d, q)[0]; q += 4
        mount = self.mount.replace("../../../", "")
        for _ in range(ndirs):
            dname, q = _fstring(d, q)
            nf = struct.unpack_from("<i", d, q)[0]; q += 4
            for _ in range(nf):
                fname, q = _fstring(d, q)
                loc = struct.unpack_from("<i", d, q)[0]; q += 4
                if loc >= 0:
                    self.files[(mount + dname.lstrip("/") + fname)] = self._decode_entry(loc)

    def _decode_entry(self, p):
        b = self._encoded
        v = struct.unpack_from("<I", b, p)[0]; p += 4
        if (v & 0x3F) == 0x3F:
            p += 4
        method = (v >> 23) & 0x3F
        if v & (1 << 31):
            off = struct.unpack_from("<I", b, p)[0]; p += 4
        else:
            off = struct.unpack_from("<Q", b, p)[0]; p += 8
        if v & (1 << 30):
            usize = struct.unpack_from("<I", b, p)[0]; p += 4
        else:
            usize = struct.unpack_from("<Q", b, p)[0]; p += 8
        if method:
            raise NotImplementedError("komprimierte Pak-Einträge werden nicht unterstützt")
        encrypted = bool((v >> 22) & 1)
        return off, usize, encrypted

    # ---- files ----
    def find(self, suffix: str) -> list[str]:
        return [k for k in self.files if k.endswith(suffix)]

    def read(self, name: str) -> bytes:
        off, size, encrypted = self.files[name]
        # the data is preceded by the serialized FPakEntry (v12, uncompressed: 53 bytes)
        hdr = 8 + 8 + 8 + 4 + 20 + 1 + 4
        return self._block(off + hdr, size, encrypted)

    # ---- index-free access ----
    def _entry_header(self, pos):
        """(header length, size, compression method, encrypted) of the FPakEntry at pos, or None
        if the bytes there are not a plausible in-data entry header (offset field is 0)."""
        h = bytes(self._read(pos, 64))
        if len(h) < 53:
            return None
        off, csize, usize, method = struct.unpack_from("<QQQI", h)
        if off or not 0 < csize < 1 << 34 or not 0 < usize < 1 << 34 or method > 8:
            return None
        q = 48
        if method:
            nblocks = struct.unpack_from("<I", h, q)[0]
            if not 0 < nblocks < 1 << 20:
                return None
            q += 4 + 16 * nblocks
            h = bytes(self._read(pos, q + 5))
        flags = h[q]
        if flags > 3:
            return None
        return q + 5, csize, method, bool(flags & 1)

    def scan_entries(self):
        """Yield (data offset, size, encrypted) for every uncompressed entry, in file order,
        without the index. Compressed entries are skipped (read() does not support them)."""
        pos, end = 0, self.index_offset
        while pos < end:
            e = self._entry_header(pos)
            if e is None:
                # alignment padding: zeros up to the next entry, whose first non-zero byte is
                # in its size field (8..15 bytes after the header start)
                buf = bytes(self._read(pos, min(1 << 20, end - pos)))
                nz = next((j for j, b in enumerate(buf) if b), None)
                if nz is None or nz < 8:
                    return
                pos = next((c for c in range(pos + nz - 8, pos + nz - 16, -1)
                            if self._entry_header(c)), None)
                if pos is None:
                    return
                continue
            hlen, size, method, encrypted = e
            if not method:
                yield pos + hlen, size, encrypted
            pos += hlen + ((size + 15) // 16 * 16 if encrypted else size)

    def read_at(self, data_offset, size, encrypted) -> bytes:
        return self._block(data_offset, size, encrypted)

    def close(self):
        if self._f:
            self._f.close()
            self._f = None


def open_paks(pak_dir, aes_keys, quiet=False, errors=None) -> list[PakFile]:
    """All paks with a readable footer (index_error says whether the index is usable).
    Failures are printed (unless quiet) and appended to `errors`."""
    out = []
    for p in sorted(Path(pak_dir).glob("*.pak")):
        try:
            out.append(PakFile(p, aes_keys))
        except Exception as e:  # empty paks (365 B) often have no directory index
            if errors is not None:
                errors.append(f"{p.name}: {type(e).__name__}: {e}")
            if not quiet:
                print(f"[warn] {p.name}: {e}")
    return out
