"""Lecteur JFS (IBM) en lecture seule, Python pur.

Structures lues (disposition du noyau Linux, fs/jfs/*.h) : superbloc (0x8000, copie à 0xF000),
table des inodes de l'agrégat (AIT, 0xB000), inode 16 = carte des inodes du fileset (page de contrôle
+ pages IAG), extents d'inodes de 32 × 512 octets, arbres d'extents (xtree) des fichiers et arbres de
répertoire (dtree : racine dans l'inode, pages de 4 Kio, noms UTF-16 sur plusieurs emplacements).

Récupération des supprimés : chaque inode marqué libre dans la carte persistante (pmap) dont le contenu
est encore celui d'un fichier ordinaire (numéro, taille, extents plausibles) est extrait ; son nom est
retrouvé, quand il existe encore, dans les emplacements libérés des pages de répertoire ; sinon il est
rangé dans « _inodes_orphelins ». Les blocs ne sont pas confrontés à la carte des blocs : état « probable ».

Même contrat que turbo.fs_undelete : walk() -> [{path, size, deleted, status, runs, data, mtime, note}].
"""
import struct

from turbo.dense_logger import Issues
from turbo.fs_undelete import _rd, _size_of

MODULE = "UNDEL"
SUPER1_OFF, SUPER2_OFF, AITBL_OFF = 0x8000, 0xF000, 0xB000
FILESYSTEM_I, ROOT_I = 16, 2
PSIZE, DISIZE = 4096, 512
BT_ROOT, BT_LEAF, BT_INTERNAL = 0x01, 0x02, 0x04
XAD_NOTRECORDED = 0x08
S_IFMT, S_IFREG, S_IFDIR = 0xF000, 0x8000, 0x4000
MAX_IAGS = 1 << 12
MAX_ENTRIES = 200000
MAX_DEPTH = 8


def _pxd(b, o):
    la, a2 = struct.unpack_from("<II", b, o)
    return la & 0xFFFFFF, ((la >> 24) << 32) | a2          # (longueur, adresse) en blocs


def _xad(b, o):
    flag, off1, off2 = b[o], b[o + 3], struct.unpack_from("<I", b, o + 4)[0]
    ln, addr = _pxd(b, o + 8)
    return flag, (off1 << 32) | off2, ln, addr


def _plausible(name):
    return bool(name) and all(31 < ord(c) and c not in "/\x7f�" for c in name)


def probe(reader, offset=0):
    """Superbloc JFS plausible ? (taille en octets, étiquette) ou None."""
    b = _rd(reader, offset + SUPER1_OFF, 128)
    if len(b) < 112 or b[:4] != b"JFS1":
        return None
    size, bsize = struct.unpack_from("<QI", b, 8)
    pbsize = struct.unpack_from("<I", b, 24)[0]
    if bsize not in (512, 1024, 2048, 4096) or pbsize not in (512, 1024, 2048, 4096) or not size:
        return None
    return size * pbsize, b[101:112].split(b"\0")[0].decode("latin-1").strip()


class JfsVolume:
    kind = "JFS"

    def __init__(self, reader, offset=0, issues=None):
        self.r, self.off = reader, offset
        self.issues = issues if issues is not None else Issues(MODULE)
        sb = None
        for pos in (SUPER1_OFF, SUPER2_OFF):
            b = _rd(reader, offset + pos, 128, self.issues)
            if len(b) >= 112 and b[:4] == b"JFS1":
                sb = b
                if pos == SUPER2_OFF:
                    self.issues.add("sb_copie", "superbloc JFS principal illisible : copie utilisée",
                                    "superblocs JFS principaux illisibles : copie utilisée", "octet %d" % offset)
                break
        if sb is None:
            raise ValueError("superbloc JFS absent")
        ver, size, bsize, l2bsize = struct.unpack_from("<IQIH", sb, 4)
        pbsize = struct.unpack_from("<I", sb, 24)[0]
        if bsize not in (512, 1024, 2048, 4096) or 1 << l2bsize != bsize or pbsize not in (512, 1024, 2048, 4096) \
                or not size or ver > 2:
            raise ValueError("géométrie JFS invalide (bloc %d, version %d)" % (bsize, ver))
        self.bs, self.size = bsize, size * pbsize
        self.nblocks = self.size // bsize
        self.label = sb[101:112].split(b"\0")[0].decode("latin-1").strip()
        self.flag = struct.unpack_from("<I", sb, 36)[0]
        avail = _size_of(reader)
        if avail and offset + self.size > avail:
            self.issues.add("tronque", "volume tronqué", "volumes tronqués", "octet %d" % offset,
                            "JFS : %d octets présents sur %d déclarés" % (max(0, avail - offset), self.size))
        ait2_len, ait2 = _pxd(sb, 48)
        cands = [offset + AITBL_OFF + FILESYSTEM_I * DISIZE]
        if ait2 and ait2 < self.nblocks:
            cands.append(offset + ait2 * bsize + FILESYSTEM_I * DISIZE)
        self.imap_ext = None
        for pos in cands:
            di = _rd(reader, pos, DISIZE, self.issues)
            if len(di) == DISIZE and struct.unpack_from("<I", di, 8)[0] == FILESYSTEM_I:
                ext = self._extents(di)
                if ext:
                    self.imap_ext = ext
                    break
        if not self.imap_ext:
            raise ValueError("carte des inodes JFS (inode 16) illisible")
        ctl = self._imap_page(0)
        if len(ctl) < 24:
            raise ValueError("page de contrôle de la carte des inodes JFS illisible")
        self.niags = min(struct.unpack_from("<I", ctl, 4)[0], MAX_IAGS)
        self._iag_cache = {}

    # ------------------------------------------------------------------ bas niveau

    def _bytes(self, blk, n):
        if blk <= 0 or blk >= self.nblocks:
            return b""
        return _rd(self.r, self.off + blk * self.bs, n, self.issues)

    def _extents(self, di, depth=0, page=None):
        """Feuilles de l'xtree d'un inode (ou d'une page) : [(flag, offset_blocs, longueur, adresse)]."""
        if page is None:
            buf, base, maxslots = di, 224, 18
        else:
            buf, base, maxslots = page, 0, PSIZE // 16
        if len(buf) < base + 32:
            return []
        flag, nexti = buf[base + 16], struct.unpack_from("<H", buf, base + 18)[0]
        nexti = min(nexti, maxslots)
        out = []
        for i in range(2, nexti):
            x = _xad(buf, base + 16 * i)
            if not x[2] or x[3] <= 0 or x[3] + x[2] > self.nblocks:
                self.issues.add("xad", "extent JFS hors du volume", "extents JFS hors du volume", "bloc %d" % x[3])
                continue
            if flag & BT_LEAF:
                out.append(x)
            elif flag & BT_INTERNAL and depth < MAX_DEPTH:
                out += self._extents(None, depth + 1, self._bytes(x[3], PSIZE))
        return out

    def _lblk(self, extents, lblk):
        for _f, off, ln, addr in extents:
            if off <= lblk < off + ln:
                return addr + lblk - off
        return None

    def _imap_page(self, n):
        per = max(1, PSIZE // self.bs)
        a = self._lblk(self.imap_ext, n * per)
        return self._bytes(a, PSIZE) if a else b""

    def _iag(self, n):
        if n not in self._iag_cache:
            if len(self._iag_cache) > 64:
                self._iag_cache.clear()
            self._iag_cache[n] = self._imap_page(n + 1)
        return self._iag_cache[n]

    def _inode_raw(self, ino):
        """(512 octets de l'inode, alloué ?) ou (b"", False)."""
        if ino < 0 or ino >> 12 >= self.niags:
            return b"", False
        iag = self._iag(ino >> 12)
        if len(iag) < PSIZE:
            return b"", False
        ext = (ino & 4095) >> 5
        ln, addr = _pxd(iag, 3072 + 8 * ext)
        if not addr or not ln:
            return b"", False
        pmap = struct.unpack_from("<I", iag, 2560 + 4 * ext)[0]
        raw = _rd(self.r, self.off + addr * self.bs + (ino & 31) * DISIZE, DISIZE, self.issues)
        return raw, bool(pmap & (0x80000000 >> (ino & 31)))

    @staticmethod
    def _info(raw, ino):
        if len(raw) < DISIZE or struct.unpack_from("<I", raw, 8)[0] != ino:
            return None
        size, = struct.unpack_from("<Q", raw, 24)
        nlink, = struct.unpack_from("<I", raw, 40)
        mode, = struct.unpack_from("<I", raw, 52)
        mtime, = struct.unpack_from("<I", raw, 72)
        return {"ino": ino, "size": size, "nlink": nlink, "mode": mode & 0xFFFF, "mtime": mtime or None, "raw": raw}

    # ------------------------------------------------------------------ répertoires

    def _name(self, buf, slot0, nslots, head_len, first_off, nlen):
        """Nom UTF-16 réparti sur l'emplacement de tête et ses suites. (nom, emplacements utilisés)."""
        chars = []
        used = [slot0]
        k = min(nlen, head_len)
        chars.append(buf[slot0 * 32 + first_off:slot0 * 32 + first_off + 2 * k])
        rest = nlen - k
        nxt = struct.unpack_from("<b", buf, slot0 * 32 + (4 if head_len == 11 else 8))[0]
        guard = 0
        while rest > 0 and 0 < nxt < nslots and guard < 20:
            guard += 1
            s = nxt * 32
            cnt = min(buf[s + 1], 15, rest)
            chars.append(buf[s + 2:s + 2 + 2 * cnt])
            used.append(nxt)
            rest -= cnt
            nxt = struct.unpack_from("<b", buf, s)[0]
        if rest > 0:
            return None, used
        return b"".join(chars).decode("utf-16-le", "replace"), used

    def _dir_pages(self, raw):
        """[(octets, base, nb d'emplacements, stbl, feuille ?)] : racine puis pages, en profondeur."""
        pages, stack = [], [(raw[224:512], True, 0)]
        seen = set()
        while stack:
            buf, root, depth = stack.pop()
            if len(buf) < 32:
                continue
            if root:
                flag, nexti = buf[16], buf[17]
                stbl = list(struct.unpack_from("<8b", buf, 24))[:min(nexti, 8)]
                nslots = 9
            else:
                flag, nexti, maxslot, stblindex = buf[16], buf[17], buf[20], buf[21]
                nslots = min(maxslot or 128, 128)
                if not 0 < stblindex < nslots:
                    continue
                stbl = list(struct.unpack_from("<%db" % min(nexti, 128), buf, stblindex * 32))
            leaf = bool(flag & BT_LEAF)
            pages.append((buf, nslots, [s for s in stbl if 0 < s < nslots], leaf))
            if flag & BT_INTERNAL and depth < MAX_DEPTH:
                for s in stbl:
                    if 0 < s < nslots:
                        ln, addr = _pxd(buf, s * 32)
                        if addr and addr not in seen:
                            seen.add(addr)
                            stack.append((self._bytes(addr, PSIZE), False, depth + 1))
        return pages

    def dir_entries(self, raw):
        """[(nom, ino, vivante)] d'un répertoire ; les noms des entrées supprimées sont tentés aussi."""
        out = []
        for buf, nslots, stbl, leaf in self._dir_pages(raw):
            if not leaf:
                continue
            used = set()
            for s in stbl:
                ino, nlen = struct.unpack_from("<I", buf, s * 32)[0], buf[s * 32 + 5]
                name, sl = self._name(buf, s, nslots, 11, 6, nlen)
                used.update(sl)
                if name and ino:
                    out.append((name, ino, True))
            for s in range(1, nslots):
                if s in used:
                    continue
                ino, nlen = struct.unpack_from("<I", buf, s * 32)[0], buf[s * 32 + 5]
                if not 4 <= ino < self.niags * 4096 or not 0 < nlen <= 255:
                    continue
                name, _sl = self._name(buf, s, nslots, 11, 6, nlen)
                if name and _plausible(name):
                    out.append((name, ino, False))
        return out

    # ------------------------------------------------------------------ fichiers

    def _runs(self, extents, size):
        runs, pos = [], 0
        nblk = (size + self.bs - 1) // self.bs
        for flag, off, ln, addr in sorted(extents, key=lambda x: x[1]):
            if off >= nblk or off < pos:
                continue
            if off > pos:
                runs.append([None, (off - pos) * self.bs])
            ln = min(ln, nblk - off)
            runs.append([None if flag & XAD_NOTRECORDED else self.off + addr * self.bs, ln * self.bs])
            pos = off + ln
        if pos < nblk:
            runs.append([None, (nblk - pos) * self.bs])
        total = sum(r[1] for r in runs)
        while runs and total > size:
            cut = min(total - size, runs[-1][1])
            runs[-1][1] -= cut
            total -= cut
            if not runs[-1][1]:
                runs.pop()
        return [tuple(r) for r in runs]

    def _stale_extents(self, raw):
        """xtree d'un inode libéré : la troncature remet nextindex à 2 mais laisse souvent les xad en place."""
        if raw[240] & BT_INTERNAL:
            return self._extents(raw)
        out = []
        for i in range(2, 18):
            x = _xad(raw, 224 + 16 * i)
            if not x[2] or x[3] <= 0 or x[3] + x[2] > self.nblocks:
                break
            if out and x[1] < out[-1][1] + out[-1][2]:
                break
            out.append(x)
        return out

    def _entry(self, info, path, deleted):
        if info["mode"] & S_IFMT != S_IFREG or not info["size"] or info["size"] > self.size:
            return None
        ext = self._stale_extents(info["raw"]) if deleted else self._extents(info["raw"])
        if deleted and not ext:
            return None
        return {"path": path, "size": info["size"], "deleted": deleted, "mtime": info["mtime"],
                "status": "probable" if deleted else "intact", "runs": self._runs(ext, info["size"]),
                "note": "blocs non confrontés à la carte d'allocation" if deleted else ""}

    def walk(self, include_live=False):
        res, live, hints, dirs = [], set(), {}, {ROOT_I: ""}
        stack, seen, count = [(ROOT_I, "")], set(), 0
        while stack:
            ino, path = stack.pop()
            if ino in seen:
                continue
            seen.add(ino)
            raw, _alloc = self._inode_raw(ino)
            info = self._info(raw, ino)
            if not info or info["mode"] & S_IFMT != S_IFDIR:
                continue
            dirs[ino] = path
            for name, cino, alive in self.dir_entries(raw):
                count += 1
                if count > MAX_ENTRIES:
                    stack = []
                    break
                p = (path + "/" + name) if path else name
                if not alive:
                    hints.setdefault(cino, p)
                    continue
                live.add(cino)
                craw, _a = self._inode_raw(cino)
                ci = self._info(craw, cino)
                if not ci:
                    continue
                if ci["mode"] & S_IFMT == S_IFDIR:
                    stack.append((cino, p))
                elif include_live:
                    e = self._entry(ci, p, False)
                    if e:
                        res.append(e)
        # inodes libérés de tout le fileset
        for n in range(self.niags):
            iag = self._iag(n)
            if len(iag) < PSIZE:
                continue
            for ext in range(128):
                ln, addr = _pxd(iag, 3072 + 8 * ext)
                if not addr or not ln:
                    continue
                pmap = struct.unpack_from("<I", iag, 2560 + 4 * ext)[0]
                blob = _rd(self.r, self.off + addr * self.bs, 32 * DISIZE, self.issues)
                for i in range(32):
                    ino = (n << 12) + ext * 32 + i
                    if pmap & (0x80000000 >> i) or ino < 4 or ino in live:
                        continue
                    info = self._info(blob[i * DISIZE:(i + 1) * DISIZE], ino)
                    if not info:
                        continue
                    path = hints.get(ino) or "_inodes_orphelins/inode_%d" % ino
                    e = self._entry(info, path, True)
                    if e:
                        res.append(e)
        return res


def _enregistrer():
    from turbo import fs_detect, fs_vue
    fs_detect.enregistrer("jfs", fs_vue.ouvrir_avec(JfsVolume))


_enregistrer()
