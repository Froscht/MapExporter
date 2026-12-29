"""Probe the .pak footer layout to see why index parsing fails."""
import struct, sys
sys.path.insert(0, ".")
from pathlib import Path
from arcpak.crypto import TheiaDecryptor

PAK_MAGIC = 0x5A6F12E1
p = Path("/home/frost/.local/share/Steam/steamapps/common/Arc Raiders/PioneerGame/Content/Paks/pakchunk0-WindowsClient.pak")
size = p.stat().st_size
dec = TheiaDecryptor(Path(str(p) + ".meta").read_bytes(), size)
print("theia decrypted:", dec is not None)

def read(off, n):
    f = open(p, "rb"); f.seek(off); d = bytearray(f.read(n)); f.close()
    dec.decrypt_range(d, off)
    return bytes(d)

tail = read(size - 4096, 4096)
i = tail.rfind(struct.pack("<I", PAK_MAGIC))
print("magic found at tail+", i)
print("bytes around magic:", tail[i-32:i+64].hex())
print("byte before magic:", tail[i-1])
for ver_off in (i+4, i+6, i+8):
    print("at i+%d: u32=%d" % (ver_off-i, struct.unpack_from("<I", tail, ver_off)[0]))
