# -*- coding: utf-8 -*-
"""Lecteurs en lecture seule, Python pur, de ISO 9660 (+ Joliet, Rock Ridge) et d'UDF (1.02 à 2.60).

S'enregistrent dans turbo.fs_detect (clés « iso9660 » et « udf »). Interface d'un volume :
    .lister(chemin="/")                 -> [{"nom", "dir", "taille", "mtime"}]
    .lire(chemin, offset=0, n=None)     -> bytes
    .parcourir()                        -> génère (chemin, entrée) pour tout le volume (cycles et profondeur bornés)
    .extraire(chemin, dossier)          -> chemin du fichier écrit (nom assaini, jamais hors du dossier)
    .extraire_tout(dossier, stop=None)  -> (fichiers_copiés, erreurs)
    .fermer()
    .infos                              -> dict (étiquette, version, avertissements…)
Rien n'est jamais écrit sur la source. Une structure incohérente lève LectureImpossible (message clair).
UDF : partitions « physique », « sparable » (table de remplacement ignorée) et « métadonnées » (UDF 2.50) ;
les disques à partition virtuelle (VAT : CD-RW à paquets) ne sont pas lus.
"""
import calendar
import os
import struct

from turbo import fs_detect
from turbo.fs_detect import LectureImpossible
from turbo.fs_undelete import safe_component

MAX_DIR = 64 * 1024 * 1024        # taille maximale d'un répertoire lu en mémoire
MAX_ENTREES = 500000
MAX_PROFONDEUR = 64
MAX_RALLONGES = 256               # chaînage de descripteurs d'allocation
CHUNK = 1024 * 1024


def _u(fmt, b, off):
    try:
        return struct.unpack_from(fmt, b, off)[0]
    except struct.error:
        raise LectureImpossible("structure tronquée ou corrompue")


def _rd(reader, off, n):
    if off < 0 or n <= 0:
        return b""
    try:
        return reader.read(off, n) or b""
    except (OSError, ValueError):
        return b""


class _Volume:
    """Parcours, lecture et extraction communs ; les sous-classes fournissent _racine, _entrees, _donnees."""

    infos = None

    def __init__(self, reader):
        self.reader = reader
        self.infos = {"avertissements": []}

    def fermer(self):
        pass        # le lecteur appartient à l'appelant

    # sous-classes : _racine() -> noeud ; _entrees(noeud) -> [(nom, noeud)] ; _lire_noeud(noeud, off, n) -> bytes
    # un noeud expose .dir (bool), .taille (int), .mtime (epoch|None)

    def _resoudre(self, chemin):
        n = self._racine()
        for part in [p for p in (chemin or "/").replace("\\", "/").split("/") if p]:
            if not n.dir:
                raise FileNotFoundError(chemin)
            for nom, sous in self._entrees(n):
                if nom == part:
                    n = sous
                    break
            else:
                raise FileNotFoundError(chemin)
        return n

    def lister(self, chemin="/"):
        n = self._resoudre(chemin)
        if not n.dir:
            raise NotADirectoryError(chemin)
        return [{"nom": nom, "dir": s.dir, "taille": s.taille, "mtime": s.mtime} for nom, s in self._entrees(n)]

    def lire(self, chemin, offset=0, n=None):
        nd = self._resoudre(chemin)
        if nd.dir:
            raise IsADirectoryError(chemin)
        offset = max(0, int(offset))
        fin = nd.taille if n is None else min(nd.taille, offset + max(0, int(n)))
        return self._lire_noeud(nd, offset, max(0, fin - offset)) if fin > offset else b""

    def parcourir(self):
        vus = set()

        def rec(chemin, nd, prof):
            if prof > MAX_PROFONDEUR or id_noeud(nd) in vus:
                return
            vus.add(id_noeud(nd))
            for nom, s in self._entrees(nd):
                p = chemin.rstrip("/") + "/" + nom
                yield p, {"nom": nom, "dir": s.dir, "taille": s.taille, "mtime": s.mtime}
                if s.dir:
                    for x in rec(p, s, prof + 1):
                        yield x
        return rec("/", self._racine(), 0)

    def extraire(self, chemin, dossier):
        nd = self._resoudre(chemin)
        if nd.dir:
            raise IsADirectoryError(chemin)
        os.makedirs(dossier, exist_ok=True)
        dest = os.path.join(dossier, safe_component(chemin.rstrip("/").split("/")[-1]))
        with open(dest, "wb") as f:
            pos = 0
            while pos < nd.taille:
                b = self._lire_noeud(nd, pos, min(CHUNK, nd.taille - pos))
                if not b:
                    raise LectureImpossible("données illisibles à l'octet %d de %s" % (pos, chemin))
                f.write(b)
                pos += len(b)
        return dest

    def extraire_tout(self, dossier, stop=None):
        ok, err = 0, []
        base = os.path.abspath(dossier)
        for chemin, e in self.parcourir():
            if stop is not None and stop():
                break
            sous = os.path.join(base, *[safe_component(x) for x in chemin.strip("/").split("/")[:-1]])
            if e["dir"]:
                os.makedirs(os.path.join(sous, safe_component(e["nom"])), exist_ok=True)
                continue
            try:
                self.extraire(chemin, sous)
                ok += 1
            except (OSError, LectureImpossible) as ex:
                err.append("%s : %s" % (chemin, ex))
        return ok, err


def id_noeud(nd):
    return getattr(nd, "cle", id(nd))


class _Noeud:
    def __init__(self, dir, taille, mtime, cle, **kw):
        self.dir, self.taille, self.mtime, self.cle = dir, taille, mtime, cle
        self.__dict__.update(kw)


# ═════════════════════════════════════════════════════════════════════════════
#  ISO 9660
# ═════════════════════════════════════════════════════════════════════════════

def _iso_date(b):
    try:
        y, mo, d, h, mi, s = b[0] + 1900, b[1], b[2], b[3], b[4], b[5]
        tz = struct.unpack_from("b", b, 6)[0] * 15 * 60
        if not (1 <= mo <= 12 and 1 <= d <= 31):
            return None
        return calendar.timegm((y, mo, d, h, mi, s)) - tz
    except (ValueError, OverflowError, IndexError, struct.error):
        return None


def _rr_nom(su):
    """Nom Rock Ridge (entrées NM) d'une zone « system use » ; None s'il n'y en a pas."""
    nom, p, trouve = b"", 0, False
    while p + 4 <= len(su):
        sig, ln = su[p:p + 2], su[p + 2]
        if ln < 4 or p + ln > len(su):
            break
        if sig == b"NM" and ln >= 5:
            fl = su[p + 4]
            if not fl & 0x6:                    # ni « . » ni « .. »
                nom += su[p + 5:p + ln]
                trouve = True
        p += ln
    return nom.decode("utf-8", "replace") if trouve else None


class VolumeISO(_Volume):
    def __init__(self, reader, offset=0, taille=None):
        _Volume.__init__(self, reader)
        self.off = offset
        pvd, joliet = None, None
        for i in range(0, 32):
            d = _rd(reader, offset + 0x8000 + 2048 * i, 2048)
            if len(d) < 2048 or d[1:6] != b"CD001":
                break
            if d[0] == 1 and pvd is None:
                pvd = d
            elif d[0] == 2 and d[88:91] in (b"%/@", b"%/C", b"%/E") and joliet is None:
                joliet = d
            elif d[0] == 255:
                break
        if pvd is None:
            raise LectureImpossible("Descripteur de volume ISO 9660 introuvable.")
        bs = _u("<H", pvd, 128)
        if bs not in (512, 1024, 2048, 4096):
            raise LectureImpossible("Taille de bloc ISO 9660 invalide (%s)." % bs)
        self.bs = bs
        self.infos.update(etiquette=pvd[40:72].decode("latin-1").strip(), blocs=_u("<I", pvd, 80), bloc=bs)
        racine_pvd = pvd[156:190]
        rr = False
        dot = self._dir_data(_u("<I", racine_pvd, 2), min(_u("<I", racine_pvd, 10), 4096))
        if len(dot) >= 41 and dot[32] == 1:
            rr = dot[34:38] == b"SP\x07\x01"                      # indicateur Rock Ridge de la racine
        self.rr = rr
        if joliet is not None and not rr:
            self.joliet, rec = True, joliet[156:190]
        else:
            self.joliet, rec = False, racine_pvd
        self.infos.update(joliet=self.joliet, rock_ridge=rr)
        self._rec_racine = rec
        self._cache = {}

    def _dir_data(self, lba, taille):
        if taille < 0 or taille > MAX_DIR:
            raise LectureImpossible("Répertoire ISO 9660 de taille absurde.")
        return _rd(self.reader, self.off + lba * self.bs, taille)

    def _noeud_rec(self, r):
        flags = r[25]
        return _Noeud(bool(flags & 2), _u("<I", r, 10), _iso_date(r[18:25]), ("iso", _u("<I", r, 2), flags & 2),
                      extents=[(_u("<I", r, 2), _u("<I", r, 10))])

    def _racine(self):
        return self._noeud_rec(self._rec_racine)

    def _entrees(self, nd):
        if nd.cle in self._cache:
            return self._cache[nd.cle]
        data = self._dir_data(nd.extents[0][0], nd.taille)
        sortie, p, courant = [], 0, None
        while p < len(data) and len(sortie) < MAX_ENTREES:
            ln = data[p]
            if ln == 0:                              # remplissage jusqu'à la fin du secteur
                p = (p // 2048 + 1) * 2048
                continue
            if ln < 34 or p + ln > len(data):
                break
            r = data[p:p + ln]
            p += ln
            nl = r[32]
            if 33 + nl > ln:
                break
            brut = r[33:33 + nl]
            if brut in (b"\x00", b"\x01"):
                continue
            if self.joliet:
                nom = brut.decode("utf-16-be", "replace")
            else:
                nom = None
                su = r[33 + nl + (1 if nl % 2 == 0 else 0):]
                if self.rr:
                    nom = _rr_nom(su)
                if nom is None:
                    nom = brut.decode("latin-1")
            if not (r[25] & 2):
                nom = nom.split(";")[0]
                if nom.endswith(".") and len(nom) > 1:
                    nom = nom[:-1]
            if "/" in nom or nom in ("", ".", ".."):
                nom = safe_component(nom.replace("/", "_"))
            n = self._noeud_rec(r)
            if courant is not None and courant[0] == nom and not r[25] & 2:       # fichier en plusieurs extents
                courant[1].extents.append(n.extents[0])
                courant[1].taille += n.taille
            else:
                courant = [nom, n]
                sortie.append(courant)
            if not r[25] & 0x80:
                courant = None
        res = [(a, b) for a, b in sortie]
        self._cache[nd.cle] = res
        return res

    def _lire_noeud(self, nd, off, n):
        out, pos = [], 0
        for lba, ln in nd.extents:
            if off < pos + ln and n > 0:
                d = max(0, off - pos)
                k = min(ln - d, n)
                b = _rd(self.reader, self.off + lba * self.bs + d, k)
                out.append(b)
                n -= len(b)
                off += len(b)
                if len(b) < k:
                    break
            pos += ln
        return b"".join(out)


def ouvrir_iso(lecteur, offset=0, taille=None):
    return VolumeISO(lecteur, offset, taille)


# ═════════════════════════════════════════════════════════════════════════════
#  UDF
# ═════════════════════════════════════════════════════════════════════════════

def _tag(b, off=0):
    """Identifiant d'un descripteur UDF si son en-tête (somme de contrôle) est valide, sinon None."""
    if len(b) < off + 16:
        return None
    if (sum(b[off:off + 4]) + sum(b[off + 5:off + 16])) & 0xFF != b[off + 4]:
        return None
    return struct.unpack_from("<H", b, off)[0]


def _dstring(b):
    """Chaîne UDF (dstring ou champ de nom) : 8 = Latin-1, 16 = UCS-2 grand-boutiste."""
    if not b:
        return ""
    c, d = b[0], b[1:]
    if c == 8:
        return d.decode("latin-1")
    if c == 16:
        return d[:len(d) // 2 * 2].decode("utf-16-be", "replace")
    return ""


def _champ(b):
    """dstring de longueur fixe : le dernier octet donne la longueur utile."""
    ln = b[-1] if b else 0
    return _dstring(b[:ln]) if 0 < ln < len(b) else ""


def _udf_date(b):
    try:
        tz_t, y, mo, d, h, mi, s = struct.unpack_from("<HHBBBBB", b, 0)
        if not (1 <= mo <= 12 and 1 <= d <= 31 and 1601 <= y <= 9999):
            return None
        tz = tz_t & 0xFFF
        if tz & 0x800:
            tz -= 0x1000
        tz = 0 if (tz_t >> 12) != 1 or tz == -2047 else tz
        return calendar.timegm((y, mo, d, h, mi, s)) - tz * 60
    except (struct.error, ValueError, OverflowError):
        return None


class VolumeUDF(_Volume):
    def __init__(self, reader, offset=0, taille=None):
        _Volume.__init__(self, reader)
        self.off = offset
        self.taille = taille or getattr(reader, "size", 0) or 0
        self.bs = self._trouver_avdp()
        self._lire_vds()
        self._cache = {}
        fsd = self._lire_bloc_logique(self.fsd_pref, self.fsd_blk)
        if _tag(fsd) != 256:
            raise LectureImpossible("UDF : descripteur d'ensemble de fichiers (FSD) introuvable.")
        self.root_icb = (_u("<H", fsd, 400 + 8), _u("<I", fsd, 400 + 4))
        self.infos["etiquette"] = _champ(fsd[112:240]) or self.infos.get("etiquette", "")

    # ── structure ─────────────────────────────────────────────────────────────
    def _trouver_avdp(self):
        for bs in (2048, 512, 4096, 1024):
            cands = [self.off + 256 * bs]
            if self.taille > 257 * bs:
                cands.append(self.off + self.taille - bs)
                cands.append(self.off + self.taille - 256 * bs)
            for c in cands:
                b = _rd(self.reader, c, bs)
                if _tag(b) == 2:
                    self.avdp = b
                    return bs
        raise LectureImpossible("UDF : point d'ancrage (AVDP) introuvable.")

    def _lire_vds(self):
        pd, lvd, pvd = {}, None, None
        ok = False
        for ofs in (16, 24):                          # séquence principale, puis de réserve
            ln, loc = _u("<I", self.avdp, ofs), _u("<I", self.avdp, ofs + 4)
            if not 0 < ln <= 256 * self.bs:
                continue
            for i in range(ln // self.bs):
                b = _rd(self.reader, self.off + (loc + i) * self.bs, self.bs)
                t = _tag(b)
                if t is None or t == 8:
                    break
                seq = _u("<I", b, 16)
                if t == 1 and (pvd is None or seq >= pvd[0]):
                    pvd = (seq, b)
                elif t == 5:
                    n = _u("<H", b, 22)
                    if n not in pd or seq >= pd[n][0]:
                        pd[n] = (seq, b)
                elif t == 6 and (lvd is None or seq >= lvd[0]):
                    lvd = (seq, b)
            if lvd and pd:
                ok = True
                break
        if not ok:
            raise LectureImpossible("UDF : séquence de descripteurs de volume incomplète.")
        lv = lvd[1]
        lbs = _u("<I", lv, 212)
        if lbs != self.bs:
            raise LectureImpossible("UDF : taille de bloc logique %d différente du support (%d)." % (lbs, self.bs))
        if pvd:
            self.infos["etiquette"] = _champ(pvd[1][24:56])
        self.parts = {n: (_u("<I", b, 188), _u("<I", b, 192)) for n, (_, b) in pd.items()}
        self.fsd_blk, self.fsd_pref = _u("<I", lv, 248 + 4), _u("<H", lv, 248 + 8)
        # cartes de partitions
        self.maps, p = [], 440
        for _ in range(min(_u("<I", lv, 268), 16)):
            tp, ln = lv[p], lv[p + 1]
            if ln < 6 or p + ln > len(lv):
                raise LectureImpossible("UDF : carte de partitions invalide.")
            if tp == 1:
                self.maps.append({"type": "phys", "num": _u("<H", lv, p + 4)})
            elif tp == 2:
                ident = lv[p + 5:p + 28]
                num = _u("<H", lv, p + 38)
                if ident.startswith(b"*UDF Virtual"):
                    raise LectureImpossible("UDF à partition virtuelle (VAT, CD-RW à paquets) : lecture non gérée.")
                if ident.startswith(b"*UDF Sparable"):
                    self.maps.append({"type": "sparable", "num": num})
                    self.infos["avertissements"].append("UDF sparable : table de remplacement des secteurs défectueux ignorée.")
                elif ident.startswith(b"*UDF Metadata"):
                    self.maps.append({"type": "meta", "num": num, "loc": _u("<I", lv, p + 40), "extents": None})
                else:
                    raise LectureImpossible("UDF : type de partition inconnu.")
            else:
                raise LectureImpossible("UDF : type de carte de partitions %d inconnu." % tp)
            p += ln
        if not self.maps:
            raise LectureImpossible("UDF : aucune partition déclarée.")
        for m in self.maps:
            if m["num"] not in self.parts:
                raise LectureImpossible("UDF : partition %d déclarée mais absente." % m["num"])

    def _octet(self, pref, blk):
        """Octet absolu d'un bloc d'une partition logique (carte `pref`)."""
        if not 0 <= pref < len(self.maps):
            raise LectureImpossible("UDF : référence de partition %d invalide." % pref)
        m = self.maps[pref]
        if m["type"] == "meta":
            return self._octet_meta(m, blk)
        return self.off + (self.parts[m["num"]][0] + blk) * self.bs

    def _octet_meta(self, m, blk):
        if m["extents"] is None:
            m["extents"] = []                          # évite la récursion pendant la lecture du fichier de métadonnées
            base = next(i for i, x in enumerate(self.maps) if x["type"] != "meta" and x["num"] == m["num"])
            fe = self._lire_icb(base, m["loc"])
            m["extents"] = self._extents_de(fe, base)
        pos = blk * self.bs
        cur = 0
        for (pref, b, ln, t) in m["extents"]:
            if cur <= pos < cur + ln:
                return self._octet(pref, b) + (pos - cur)
            cur += ln
        raise LectureImpossible("UDF : bloc de métadonnées hors du fichier de métadonnées.")

    def _lire_bloc_logique(self, pref, blk, n=None):
        return _rd(self.reader, self._octet(pref, blk), n or self.bs)

    # ── entrées de fichier ────────────────────────────────────────────────────
    def _lire_icb(self, pref, blk):
        b = self._lire_bloc_logique(pref, blk)
        t = _tag(b)
        if t not in (261, 266):
            raise LectureImpossible("UDF : entrée de fichier invalide (bloc %d)." % blk)
        return b

    def _extents_de(self, fe, pref):
        """Liste (partition, bloc, longueur, type) des extents d'un File Entry (261) ou Extended (266)."""
        t = _tag(fe)
        ea, ad = (_u("<I", fe, 168), _u("<I", fe, 172)) if t == 261 else (_u("<I", fe, 208), _u("<I", fe, 212))
        debut = (176 if t == 261 else 216) + ea
        flags = _u("<H", fe, 34) & 7
        if flags == 3:
            return [("emb", fe[debut:debut + ad], 0, 0)]
        taille_ad = 8 if flags == 0 else 16
        if flags not in (0, 1):
            raise LectureImpossible("UDF : type de descripteurs d'allocation %d non géré." % flags)
        data, res, rall = fe[debut:debut + ad], [], 0
        while True:
            for i in range(0, len(data) - taille_ad + 1, taille_ad):
                raw = _u("<I", data, i)
                ln, typ = raw & 0x3FFFFFFF, raw >> 30
                blk = _u("<I", data, i + 4)
                pr = pref if flags == 0 else _u("<H", data, i + 8)
                if typ == 3:                                    # rallonge : bloc de descripteurs suivants
                    rall += 1
                    if rall > MAX_RALLONGES or ln == 0:
                        raise LectureImpossible("UDF : chaînage d'allocation excessif.")
                    aed = self._lire_bloc_logique(pr, blk, max(ln, self.bs))
                    if _tag(aed) != 258:
                        raise LectureImpossible("UDF : rallonge d'allocation invalide.")
                    data = aed[24:24 + _u("<I", aed, 20)]
                    break
                if ln:
                    res.append((pr, blk, ln, typ))
            else:
                return res

    def _noeud(self, pref, blk):
        fe = self._lire_icb(pref, blk)
        t = _tag(fe)
        ft = fe[27]
        info = _u("<Q", fe, 56)
        mt = _udf_date(fe[84:96] if t == 261 else fe[92:104])
        return _Noeud(ft == 4, info, mt, ("udf", pref, blk), fe=fe, pref=pref, ext=None, symlink=(ft == 12))

    def _etendues(self, nd):
        if nd.ext is None:
            nd.ext = self._extents_de(nd.fe, nd.pref)
        return nd.ext

    def _racine(self):
        return self._noeud(*self.root_icb)

    def _donnees(self, nd, off, n):
        out = []
        ext = self._etendues(nd)
        if ext and ext[0][0] == "emb":
            return ext[0][1][off:off + n]
        pos = 0
        for (pref, blk, ln, typ) in ext:
            if n <= 0:
                break
            if off < pos + ln:
                d = max(0, off - pos)
                k = min(ln - d, n)
                if typ in (1, 2):
                    b = bytes(k)                                  # alloué non écrit / non alloué : zéros
                else:
                    b = _rd(self.reader, self._octet(pref, blk) + d, k)
                    if len(b) < k:
                        out.append(b)
                        break
                out.append(b)
                n -= k
                off += k
            pos += ln
        return b"".join(out)

    _lire_noeud = _donnees

    def _entrees(self, nd):
        if nd.cle in self._cache:
            return self._cache[nd.cle]
        if nd.taille > MAX_DIR:
            raise LectureImpossible("UDF : répertoire de taille absurde.")
        data = self._donnees(nd, 0, nd.taille)
        sortie, p = [], 0
        while p + 38 <= len(data) and len(sortie) < MAX_ENTREES:
            if _tag(data, p) != 257:
                break
            carac, lfi = data[p + 18], data[p + 19]
            liu = _u("<H", data, p + 36)
            ln = (38 + liu + lfi + 3) & ~3
            if p + ln > len(data):
                break
            if not carac & 0x0C:                    # ni supprimé (bit 2) ni parent (bit 3)
                nom = _dstring(data[p + 38 + liu:p + 38 + liu + lfi])
                nom = nom.replace("/", "_").replace("\0", "")
                if nom in ("", ".", ".."):
                    nom = safe_component(nom)
                icb_blk, icb_pref = _u("<I", data, p + 20 + 4), _u("<H", data, p + 20 + 8)
                try:
                    sortie.append((nom, self._noeud(icb_pref, icb_blk)))
                except LectureImpossible:
                    pass                                  # entrée illisible : on la saute, le reste reste accessible
            p += ln
        self._cache[nd.cle] = sortie
        return sortie


def ouvrir_udf(lecteur, offset=0, taille=None):
    try:
        return VolumeUDF(lecteur, offset, taille)
    except LectureImpossible:
        r = fs_detect._d_iso_udf(b"", lecteur, offset, taille)
        if r and r[1].get("pont_iso9660"):
            return VolumeISO(lecteur, offset, taille)         # disque « pont » : l'arbre ISO 9660 reste lisible
        raise


fs_detect.enregistrer("iso9660", ouvrir_iso)
fs_detect.enregistrer("udf", ouvrir_udf)
