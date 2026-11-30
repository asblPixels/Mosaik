"""Carving profond : chaque format ajouté en 4.0 est retrouvé à l'identique dans une image synthétique,
y compris un GZIP fragmenté recollé, avec déduplication et classement Catégorie/EXTENSION."""
import bz2
import gzip
import hashlib
import io
import lzma
import os
import random
import struct
import sys
import tempfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import mosaik  # noqa: E402

R = random.Random(2026)
CS = 4096


def rnd(n, lo=0, hi=255):
    return bytes(R.randint(lo, hi) for _ in range(n))


def text(n):
    words = [b"mosaik", b"donnees", b"recuperation", b"fichier", b"disque", b"secteur", b"Stephane", b"Quain"]
    out = bytearray()
    while len(out) < n:
        out += R.choice(words) + b" "
    return bytes(out[:n])


def tiff(make=None, dng=False):
    from PIL import Image
    im = Image.frombytes("RGB", (64, 48), rnd(64 * 48 * 3))
    b = io.BytesIO()
    info = {}
    if make:
        info[271] = make
    if dng:
        info[50706] = b"\x01\x04\x00\x00"
    im.save(b, "TIFF", tiffinfo=info)
    return b.getvalue()


def cr2():
    """TIFF à la façon Canon : « CR » à l'octet 8, premier IFD à 16, une bande de données brutes."""
    data = rnd(12000)
    make = b"Canon\0"
    ifd_off, n = 16, 3
    make_off = ifd_off + 2 + n * 12 + 4
    strip_off = make_off + len(make) + 2
    ifd = struct.pack("<H", n)
    ifd += struct.pack("<HHII", 271, 2, len(make), make_off)
    ifd += struct.pack("<HHII", 273, 4, 1, strip_off)
    ifd += struct.pack("<HHII", 279, 4, 1, len(data)) + struct.pack("<I", 0)
    d = b"II*\x00" + struct.pack("<I", ifd_off) + b"CR\x02\x00\x00\x00\x00\x00" + ifd + make + b"\0\0" + data
    assert len(d) == strip_off + len(data)
    return d


def psd():
    ch, h, w = 3, 16, 16
    d = b"8BPS" + struct.pack(">H6xHIIHH", 1, ch, h, w, 8, 3)
    d += struct.pack(">I", 0) + struct.pack(">I", 12) + b"8BIM" + rnd(8) + struct.pack(">I", 0)
    d += struct.pack(">H", 0) + rnd(ch * h * w)
    return d


def ole_doc():
    ss = 512
    nsec = 10
    hdr = bytearray(512)
    hdr[0:8] = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    struct.pack_into("<HHHH", hdr, 24, 0x3E, 3, 0xFFFE, 9)
    struct.pack_into("<HI", hdr, 32, 6, 0)
    struct.pack_into("<IIIIIIII", hdr, 44, 1, 1, 0, 4096, 0xFFFFFFFE, 0, 0xFFFFFFFE, 0)
    difat = [0] + [0xFFFFFFFF] * 108
    struct.pack_into("<109I", hdr, 76, *difat)
    fat = [0xFFFFFFFD, 0xFFFFFFFE] + [i + 1 for i in range(2, nsec - 1)] + [0xFFFFFFFE]
    fat += [0xFFFFFFFF] * (128 - len(fat))
    dirsec = bytearray(512)
    name = "Root Entry".encode("utf-16-le") + b"\0\0"
    dirsec[0:len(name)] = name
    struct.pack_into("<HB", dirsec, 64, len(name), 5)
    name = "WordDocument".encode("utf-16-le") + b"\0\0"
    dirsec[128:128 + len(name)] = name
    struct.pack_into("<HB", dirsec, 128 + 64, len(name), 2)
    return bytes(hdr) + struct.pack("<128I", *fat) + bytes(dirsec) + rnd(ss * (nsec - 2))


def rtf():
    return b"{\\rtf1\\ansi{\\fonttbl{\\f0 Arial;}}\\f0 Bonjour \\{accolade\\} " + text(6000) + b"\\par}"


def pst():
    d = bytearray(rnd(20000))
    d[0:4], d[8:10] = b"!BDN", b"SM"
    struct.pack_into("<H", d, 10, 23)
    struct.pack_into("<Q", d, 0xB8, len(d))
    return bytes(d)


def sevenz():
    body = rnd(5000)
    nh = rnd(40)
    start = struct.pack("<QQI", len(body), len(nh), zlib.crc32(nh))
    return b"7z\xbc\xaf\x27\x1c\x00\x04" + struct.pack("<I", zlib.crc32(start)) + start + body + nh


def rar4():
    def block(typ, flags, body, add=b""):
        h = struct.pack("<BHH", typ, flags, 5 + 2 + len(body)) + body
        return struct.pack("<H", zlib.crc32(h) & 0xFFFF) + h + add
    data = rnd(6000)
    name = b"photo.jpg"
    fh = struct.pack("<IIBIIBBHI", len(data), len(data), 2, zlib.crc32(data), 0, 29, 0x30, len(name), 0x20) + name
    return b"Rar!\x1a\x07\x00" + block(0x73, 0, b"\0" * 6) + block(0x74, 0x8000, fh, data) + block(0x7B, 0x4000, b"")


def ogg():
    def page(htype, seq, body):
        segs = [255] * (len(body) // 255) + [len(body) % 255]
        h = b"OggS\x00" + bytes([htype]) + struct.pack("<QIII", seq * 1000, 0x1234, seq, 0) + bytes([len(segs)]) + bytes(segs)
        return h + body
    return page(2, 0, b"\x01vorbis" + rnd(23)) + page(0, 1, rnd(3000)) + page(0, 2, rnd(4000)) + page(4, 3, rnd(500))


def crc8(b):
    c = 0
    for x in b:
        c ^= x
        for _ in range(8):
            c = ((c << 1) ^ 0x07) & 0xFF if c & 0x80 else (c << 1) & 0xFF
    return c


def crc16(b):
    c = 0
    for x in b:
        c ^= x << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x8005) & 0xFFFF if c & 0x8000 else (c << 1) & 0xFFFF
    return c


def flac():
    frames = 5
    si = struct.pack(">HH", 4096, 4096) + (100).to_bytes(3, "big") + (6000).to_bytes(3, "big")
    # 44100 Hz, 2 canaux, 16 bits, frames*4096 échantillons
    packed = (44100 << 44) | (1 << 41) | (15 << 36) | (frames * 4096)
    si += packed.to_bytes(8, "big") + rnd(16)
    d = b"fLaC" + bytes([0x80]) + (34).to_bytes(3, "big") + si
    for n in range(frames):
        hdr = bytes([0xFF, 0xF8, 0xC9, 0x18, n])          # bloc 4096, 44,1 kHz, stéréo 16 bits
        hdr += bytes([crc8(hdr)])
        body = hdr + rnd(R.randint(300, 900), 0, 0x7F)
        d += body + struct.pack(">H", crc16(body))
    return d


def asf():
    H = b"\x30\x26\xb2\x75\x8e\x66\xcf\x11\xa6\xd9\x00\xaa\x00\x62\xce\x6c"
    FP = b"\xa1\xdc\xab\x8c\x47\xa9\xcf\x11\x8e\xe4\x00\xc0\x0c\x20\x53\x65"
    VID = b"\xc0\xef\x19\xbc\x4d\x5b\xcf\x11\xa8\xfd\x00\x80\x5f\x5c\x44\x2b"
    payload = rnd(7000)
    fp = FP + struct.pack("<Q", 104) + rnd(16)
    stream = b"\x91\x07\xdc\xb7\xb7\xa9\xcf\x11\x8e\xe6\x00\xc0\x0c\x20\x53\x65" + struct.pack("<Q", 40) + VID
    hsize = 30 + 104 + len(stream)
    total = hsize + len(payload)
    fp += struct.pack("<Q", total) + rnd(104 - len(fp) - 8)
    return H + struct.pack("<QIBB", hsize, 2, 1, 2) + fp + stream + payload


def flv():
    d = b"FLV\x01\x05" + struct.pack(">I", 9) + b"\0\0\0\0"
    for typ in (18, 9, 8, 9):
        body = rnd(R.randint(200, 800))
        d += bytes([typ]) + len(body).to_bytes(3, "big") + b"\0\0\0\0" + b"\0\0\0" + body + struct.pack(">I", len(body) + 11)
    return d


def mkv():
    doc = b"\x42\x82\x84webm"
    hdr = b"\x1a\x45\xdf\xa3" + bytes([0x80 | len(doc)]) + doc
    seg = rnd(5000)
    return hdr + b"\x18\x53\x80\x67" + b"\x01" + len(seg).to_bytes(7, "big") + seg


def aiff():
    body = b"COMM" + struct.pack(">I", 18) + rnd(18) + b"SSND" + struct.pack(">I", 4000) + rnd(4000)
    return b"FORM" + struct.pack(">I", 4 + len(body)) + b"AIFF" + body


def gz():
    return gzip.compress(text(200000), mtime=0)


FILES = {
    "photo.tif": tiff(), "nikon.nef": tiff(b"NIKON CORPORATION"), "canon.cr2": cr2(),
    "adobe.dng": tiff(dng=True), "calque.psd": psd(), "lettre.doc": ole_doc(), "note.rtf": rtf(),
    "outlook.pst": pst(), "archive.7z": sevenz(), "archive.rar": rar4(), "musique.ogg": ogg(),
    "musique.flac": flac(), "video.wmv": asf(), "clip.flv": flv(), "film.webm": mkv(), "son.aiff": aiff(),
    "donnees.bz2": bz2.compress(text(50000)), "donnees.xz": lzma.compress(text(50000)),
}


def test_formats_4_0_et_gzip_fragmente_et_doublons():
    disk = bytearray(rnd(CS * 1200))
    for i in range(0, len(disk), CS * 9):
        disk[i:i + CS] = bytes(CS)
    pos = CS * 8
    where = {}
    for name, data in FILES.items():
        disk[pos:pos + len(data)] = data
        where[name] = pos
        pos += ((len(data) + CS - 1) // CS + 3) * CS
    # GZIP fragmenté : 3 clusters, 12 clusters d'autre chose, puis la suite
    g = gz()
    cut = 3 * CS
    disk[pos:pos + cut] = g[:cut]
    disk[pos + cut:pos + cut + 12 * CS] = rnd(12 * CS)
    disk[pos + cut + 12 * CS:pos + cut + 12 * CS + len(g) - cut] = g[cut:]
    pos += cut + 12 * CS + len(g) - cut + 2 * CS
    pos = (pos // CS + 1) * CS
    # doublon exact du PSD
    dup = FILES["calque.psd"]
    disk[pos:pos + len(dup)] = dup
    pos += 4 * CS
    assert pos < len(disk)
    tmp = tempfile.mkdtemp()
    img = os.path.join(tmp, "disque.img")
    with open(img, "wb") as f:
        f.write(disk)
    job = mosaik.Job()
    job.running = True
    mosaik.run_scan({"source": img, "out": os.path.join(tmp, "out"), "tsk": False, "min_size": 0}, job)
    assert job.phase == "termine", job.log
    found = {}
    for f in job.files:
        with open(f["path"], "rb") as fh:
            found[hashlib.sha256(fh.read()).hexdigest()] = f
    missing = [n for n, d in FILES.items() if hashlib.sha256(d).hexdigest() not in found]
    assert not missing, (missing, [(f["name"], f["size"]) for f in job.files])
    exts = {n: found[hashlib.sha256(d).hexdigest()]["ext"] for n, d in FILES.items()}
    assert exts["nikon.nef"] == "nef" and exts["canon.cr2"] == "cr2" and exts["adobe.dng"] == "dng"
    assert exts["lettre.doc"] == "doc" and exts["musique.flac"] == "flac" and exts["video.wmv"] == "wmv"
    assert exts["film.webm"] == "webm"
    gzf = found.get(hashlib.sha256(g).hexdigest())
    assert gzf and gzf["status"] == "reconstruit" and gzf["frags"] == 2
    assert job.dups >= 1
    nef = found[hashlib.sha256(FILES["nikon.nef"]).hexdigest()]["path"]
    assert os.path.basename(os.path.dirname(nef)) == "NEF"
    assert os.path.basename(os.path.dirname(os.path.dirname(nef))) == "Photos RAW"
