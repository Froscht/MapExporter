"""Read index region raw vs AES-decrypted, look for the word 'Localization'."""
import struct, sys
sys.path.insert(0, ".")
from pathlib import Path
from Crypto.Cipher import AES
from arcpak.crypto import TheiaDecryptor

p = Path("/home/frost/.local/share/Steam/steamapps/common/Arc Raiders/PioneerGame/Content/Paks/pakchunk0-WindowsClient.pak")
size = p.stat().st_size
dec = TheiaDecryptor(Path(str(p) + ".meta").read_bytes(), size)

def read(off, n):
    f = open(p, "rb"); f.seek(off); d = bytearray(f.read(n)); f.close()
    dec.decrypt_range(d, off)
    return bytes(d)

ioff, isz = 289644541, 58496
idx = read(ioff, isz)
print("raw index head:", idx[:96].hex())
print("'Localization' in raw?", idx.find(b"Localization"))
print("'uasset' in raw?", idx.find(b"uasset"))
print("printable ratio:", sum(32 <= c < 127 for c in idx[:512])/512)

KEY = bytes.fromhex("047A8AC14396604CE1BAB46366C0A7FDBE40F66264D4625E2E6D11FF17272D7F")
d = AES.new(KEY, AES.MODE_ECB).decrypt(idx)
print("AES-dec head:", d[:96].hex())
print("'Localization' in AES?", d.find(b"Localization"))
print("printable ratio AES:", sum(32 <= c < 127 for c in d[:512])/512)
