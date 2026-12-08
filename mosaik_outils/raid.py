"""RAID et NAS : réassemblage virtuel en LECTURE SEULE d'un RAID 0, 1, 5, 6, 10 ou JBOD.

RAID 5 / 6 : ordre des blocs à gauche ou à droite, synchrone (symmetric) ou asynchrone (asymmetric), et
délai de parité (la parité ne change de membre que toutes les N rangées). RAID 6 : double parité P (XOR)
et Q (Reed-Solomon sur GF(2^8), polynôme 0x11D, générateur 2) ; deux membres absents sont recalculés.
RAID 10 : miroirs entrelacés (2 copies « near », comme mdadm par défaut).

Les disques membres (ou leurs images) ne sont jamais écrits. RaidReader offre read(off, n) et size,
comme une Source de Mosaïk : récupération et image disque peuvent donc lire le volume reconstruit.
"""
import itertools
import os
import struct
import threading
import uuid as _uuid

MAGIC_MD = 0xA92B4EFC
PARITES = ("left-symmetric", "left-asymmetric", "right-symmetric", "right-asymmetric")
_LAYOUT_MD = {0: "left-asymmetric", 1: "right-asymmetric", 2: "left-symmetric", 3: "right-symmetric"}
_NIVEAUX = {"0": 0, "raid0": 0, "1": 1, "raid1": 1, "5": 5, "raid5": 5, "6": 6, "raid6": 6, "10": 10, "raid10": 10,
            "1+0": 10, "jbod": -1, "linear": -1, "-1": -1}
TAILLES = tuple(4096 << i for i in range(9))          # 4 K … 1 M

ECRAN = {
    "titre": "RAID et NAS",
    "aide": "Réassemble un RAID 0, 1, 5, 6, 10 ou JBOD (NAS Synology, QNAP…) à partir des disques ou de leurs images, "
            "sans jamais écrire dessus. Le volume reconstruit peut ensuite être analysé ou copié en image .img.",
    "champs": [
        {"id": "membres", "label": "Disques membres", "type": "textarea",
         "aide": "Un disque ou une image par ligne (ex. /dev/sdb, \\\\.\\PhysicalDrive2, disque1.img). "
                 "Écrivez « absent » à la place d'un disque manquant (1 en RAID 5, 2 en RAID 6)."},
        {"id": "niveau", "label": "Niveau", "aide": "0, 1, 5, 6, 10 ou jbod. Laissez vide pour « Détecter »."},
        {"id": "taille_bloc", "label": "Taille de bloc (Ko)", "aide": "Ex. 64. Laissez vide si inconnue : utilisez « Deviner »."},
        {"id": "ordre", "label": "Ordre des membres", "aide": "Numéros des lignes ci-dessus dans l'ordre du RAID, ex. 2,0,1. Vide : ordre saisi."},
        {"id": "parite", "label": "Ordre des blocs (RAID 5 / 6)",
         "aide": "left-symmetric (à gauche, synchrone : par défaut), left-asymmetric (à gauche, asynchrone), "
                 "right-symmetric ou right-asymmetric (à droite)."},
        {"id": "delai", "label": "Délai de parité (rangées)",
         "aide": "Nombre de rangées avant que la parité change de membre (1 = à chaque rangée, cas de mdadm). "
                 "Certains contrôleurs matériels utilisent 16 ou plus. Vide : 1."},
        {"id": "decalage", "label": "Début des données (Ko)", "aide": "Décalage des données sur chaque membre (donné par « Détecter »). Vide : 0."},
        {"id": "dossier", "label": "Dossier de l'image", "aide": "Où créer l'image .img du volume reconstruit (sur un autre disque que les membres)."},
    ],
    "actions": [
        {"id": "detecter", "label": "Détecter", "aide": "Lit les superblocs mdadm et repère LVM, Synology et QNAP."},
        {"id": "deviner", "label": "Deviner", "aide": "Sans superbloc : essaie tailles de bloc et ordres, et propose les 5 meilleurs."},
        {"id": "utiliser", "label": "Vérifier / utiliser", "aide": "Contrôle les paramètres et explique comment ouvrir le volume dans Mosaïk."},
        {"id": "assembler", "label": "Créer l'image .img", "aide": "Copie le volume reconstruit, bloc par bloc, dans le dossier choisi."},
        {"id": "etat", "label": "Progression", "aide": "Affiche l'avancement de la copie."},
        {"id": "arreter", "label": "Arrêter", "aide": "Arrête la copie en cours (l'image partielle est conservée)."},
    ],
}


# --- Corps de Galois GF(2^8) (RAID 6) : polynôme x^8 + x^4 + x^3 + x^2 + 1, générateur 2 ---
_EXP, _LOG = [0] * 510, [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _EXP[_i + 255] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
_TABLES = {}


def gf_mul(a, b):
    return _EXP[_LOG[a] + _LOG[b]] if a and b else 0


def gf_pow(k):
    """2 puissance k dans GF(2^8)."""
    return _EXP[k % 255]


def gf_inv(a):
    if not a:
        raise ZeroDivisionError("0 n'a pas d'inverse dans GF(2^8)")
    return _EXP[(255 - _LOG[a]) % 255]


def gf_fois(c, data):
    """Chaque octet de data multiplié par la constante c (table de traduction : rapide)."""
    if c == 1:
        return bytes(data)
    t = _TABLES.get(c)
    if t is None:
        t = _TABLES[c] = bytes(gf_mul(c, v) for v in range(256))
    return bytes(data).translate(t)


def xor(*blocs):
    n = max(len(b) for b in blocs)
    acc = 0
    for b in blocs:
        acc ^= int.from_bytes(bytes(b).ljust(n, b"\0"), "little")
    return acc.to_bytes(n, "little")


def rangee(niveau, n, s, parite="left-symmetric", delai=1):
    """Rôles des membres sur la rangée s d'un RAID 5 / 6 : (parité P, parité Q ou None, membres de données
    dans l'ordre logique). Ordre des blocs : à gauche (left) la parité part du dernier membre, à droite (right)
    du premier ; synchrone (symmetric) les données reprennent juste après la parité. Délai : la parité ne
    change de membre que toutes les `delai` rangées."""
    g = s // max(1, int(delai))
    p = (n - 1 - g % n) if parite.startswith("left") else g % n
    sym = parite.endswith("-symmetric")
    if niveau == 5:
        return p, None, [((p + 1 + k) % n) if sym else (k if k < p else k + 1) for k in range(n - 1)]
    q = (p + 1) % n
    if sym:
        data = [(p + 2 + k) % n for k in range(n - 2)]
    elif p == n - 1:                                   # Q D D … P : Q revient au premier membre
        data = [k + 1 for k in range(n - 2)]
    else:
        data = [k if k < p else k + 2 for k in range(n - 2)]
    return p, q, data


def coefficients(n, p, q):
    """Rang de chaque membre de données dans le calcul de Q (en partant du membre qui suit Q, comme mdadm)."""
    rangs, i = {}, (q + 1) % n
    while len(rangs) < n - 2:
        if i not in (p, q):
            rangs[i] = len(rangs)
        i = (i + 1) % n
    return rangs


class _Fichier:
    """Disque ou image ouvert en lecture seule."""

    def __init__(self, chemin):
        self.fd = os.open(chemin, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_LARGEFILE", 0))
        self.size = os.lseek(self.fd, 0, os.SEEK_END)
        if self.size <= 0:
            os.close(self.fd)
            raise ValueError("Taille inconnue : " + chemin)

    def read(self, off, n):
        if off < 0 or n <= 0 or off >= self.size:
            return b""
        os.lseek(self.fd, off, os.SEEK_SET)
        return os.read(self.fd, min(n, self.size - off))


def ouvrir_membre(chemin):
    """Ouvre un membre en lecture seule (Source de Mosaïk si disponible : disques physiques Windows)."""
    try:
        from mosaik_app.source import Source
        return Source(chemin)
    except ImportError:
        return _Fichier(chemin)


class RaidReader:
    """Volume RAID virtuel, lecture seule. membres : objets read/size (ou None pour un membre absent)."""

    def __init__(self, membres, niveau, taille_bloc=65536, ordre=None, parite="left-symmetric", decalage=0, delai=1):
        self.niveau = _NIVEAUX.get(str(niveau).strip().lower()) if not isinstance(niveau, int) else niveau
        if self.niveau not in (0, 1, 5, 6, 10, -1):
            raise ValueError("Niveau RAID non pris en charge (0, 1, 5, 6, 10 ou jbod).")
        ordre = list(range(len(membres))) if ordre is None else list(ordre)
        if sorted(ordre) != list(range(len(membres))):
            raise ValueError("Ordre des membres invalide.")
        self.m = [membres[i] for i in ordre]
        self.n = len(self.m)
        self.bs = int(taille_bloc)
        self.dec = int(decalage)
        self.delai = int(delai or 1)
        if parite not in PARITES:
            raise ValueError("Parité inconnue.")
        if not 1 <= self.delai <= 65536:
            raise ValueError("Délai de parité invalide (1 à 65536).")
        self.parite = parite
        self.left, self.sym = parite.startswith("left"), parite.endswith("-symmetric")
        absents = sum(x is None for x in self.m)
        if self.n < {5: 3, 6: 4, 10: 2}.get(self.niveau, 1) or self.bs < 512 or self.bs & (self.bs - 1) or self.dec < 0:
            raise ValueError("Paramètres RAID invalides.")
        if absents > {1: 1, 5: 1, 6: 2, 10: self.n // 2}.get(self.niveau, 0) or absents == self.n:
            raise ValueError("Trop de membres absents pour ce niveau.")
        if self.niveau == 10 and any(self.m[(2 * c) % self.n] is None and self.m[(2 * c + 1) % self.n] is None
                                     for c in range(self.n)):
            raise ValueError("RAID 10 : les deux copies d'un même bloc sont absentes.")
        tailles = [x.size - self.dec for x in self.m if x is not None]
        if min(tailles) <= 0:
            raise ValueError("Décalage plus grand qu'un membre.")
        mini = min(tailles) // self.bs * self.bs
        self.size = {0: mini * self.n, 1: min(tailles), 5: mini * (self.n - 1), 6: mini * (self.n - 2),
                     10: (mini // self.bs * self.n // 2) * self.bs, -1: sum(tailles)}[self.niveau]
        if self.niveau == -1:
            self.bornes = list(itertools.accumulate(tailles))

    def _brut(self, d, off, n):
        return self.m[d].read(self.dec + off, n).ljust(n, b"\0")

    def _lire(self, d, off, n):
        if self.m[d] is not None:
            return self._brut(d, off, n)
        if self.niveau == 5:                 # membre absent (RAID 5) : XOR des autres
            return xor(*[self._brut(i, off, n) for i in range(self.n) if i != d])
        return self._reconstruire6(d, off, n)

    def _reconstruire6(self, d, off, n):
        """Bloc de données d'un membre absent en RAID 6 (un ou deux membres absents)."""
        p, q, data = rangee(6, self.n, off // self.bs, self.parite, self.delai)
        rang = coefficients(self.n, p, q)
        connus = [i for i in data if i != d and self.m[i] is not None]
        autre = [i for i in data if i != d and self.m[i] is None]
        if not autre and self.m[p] is not None:                   # P suffit : XOR
            return xor(self._brut(p, off, n), *[self._brut(i, off, n) for i in connus])
        sq = xor(self._brut(q, off, n), *[gf_fois(gf_pow(rang[i]), self._brut(i, off, n)) for i in connus])
        if not autre:                                             # P absent aussi : Q seul
            return gf_fois(gf_inv(gf_pow(rang[d])), sq)
        y = autre[0]                                              # deux données absentes : P et Q
        sp = xor(self._brut(p, off, n), *[self._brut(i, off, n) for i in connus])
        gx, gy = gf_pow(rang[d]), gf_pow(rang[y])
        return gf_fois(gf_inv(gx ^ gy), xor(sq, gf_fois(gy, sp)))

    def _place(self, off):
        """(membre, position sur le membre, octets contigus disponibles)."""
        if self.niveau == 1:
            return next(i for i, x in enumerate(self.m) if x is not None), off, self.size - off
        if self.niveau == -1:
            d = next(i for i, b in enumerate(self.bornes) if off < b)
            debut = self.bornes[d - 1] if d else 0
            return d, off - debut, self.bornes[d] - off
        c, r = divmod(off, self.bs)
        if self.niveau == 0:
            return c % self.n, (c // self.n) * self.bs + r, self.bs - r
        if self.niveau == 10:                # copies 2c et 2c+1, réparties sur les membres à la suite
            fente = 2 * c if self.m[(2 * c) % self.n] is not None else 2 * c + 1
            return fente % self.n, (fente // self.n) * self.bs + r, self.bs - r
        s, k = divmod(c, self.n - (1 if self.niveau == 5 else 2))
        return rangee(self.niveau, self.n, s, self.parite, self.delai)[2][k], s * self.bs + r, self.bs - r

    def read(self, off, n):
        if off < 0 or n <= 0 or off >= self.size:
            return b""
        n = min(n, self.size - off)
        out = bytearray()
        while n > 0:
            d, o, dispo = self._place(off)
            k = min(n, dispo)
            out += self._lire(d, o, k)
            off, n = off + k, n - k
        return bytes(out)


# --- Détection (superblocs mdadm, LVM, NAS) ---

def _md(m):
    """Superbloc mdadm d'un membre : dict ou None. Essaie 1.2, 1.1, 1.0 puis 0.90."""
    for version, pos in (("1.2", 4096), ("1.1", 0), ("1.0", ((m.size >> 9) - 16 & ~7) << 9)):
        b = m.read(pos, 512) if pos >= 0 else b""
        if len(b) >= 256 and struct.unpack_from("<II", b) == (MAGIC_MD, 1):
            level, layout = struct.unpack_from("<iI", b, 72)
            chunk, raid_disks = struct.unpack_from("<II", b, 88)
            data_offset = struct.unpack_from("<Q", b, 128)[0]
            dev_number, = struct.unpack_from("<I", b, 160)
            max_dev, = struct.unpack_from("<I", b, 220)
            role = None
            if dev_number < max_dev and 256 + 2 * dev_number + 2 <= len(m.read(pos, 256 + 2 * max_dev)):
                role = struct.unpack_from("<H", m.read(pos, 256 + 2 * max_dev), 256 + 2 * dev_number)[0]
                role = None if role >= 0xFFFE else role
            nom = b[32:64].split(b"\0")[0].decode("utf-8", "replace")
            return {"version": version, "niveau": level, "membres": raid_disks, "role": role, "taille_bloc": chunk * 512,
                    "parite": _LAYOUT_MD.get(layout, "left-symmetric"), "uuid": str(_uuid.UUID(bytes=b[16:32])),
                    "decalage": data_offset * 512, "nom": nom, "layout": layout}
    if m.size >= 131072:
        pos = (m.size & ~65535) - 65536
        b = m.read(pos, 4096)
        if len(b) == 4096 and struct.unpack_from("<I", b)[0] == MAGIC_MD and struct.unpack_from("<I", b, 4)[0] == 0:
            w = struct.unpack_from("<1024I", b)
            u = b[20:24] + b[52:64]
            return {"version": "0.90", "niveau": struct.unpack_from("<i", b, 28)[0], "membres": w[10], "role": w[992 + 3],
                    "taille_bloc": w[65], "parite": _LAYOUT_MD.get(w[64], "left-symmetric"),
                    "uuid": str(_uuid.UUID(bytes=u)), "decalage": 0, "nom": "", "layout": w[64]}
    return None


def _lvm(m, debut=0):
    for s in range(4):
        b = m.read(debut + s * 512, 32)
        if b[:8] == b"LABELONE" and b[24:32] == b"LVM2 001":
            return True
    return False


def detecter(membres):
    """membres : objets read/size. Renvoie {ok, message, lignes, params?}."""
    lignes, infos = [], []
    for i, m in enumerate(membres):
        sb = _md(m) if m is not None else None
        infos.append(sb)
        if sb:
            lignes.append("Membre %d : mdadm %s, RAID %s, %d membres, rôle %s, bloc %d Ko, UUID %s%s" % (
                i, sb["version"], "jbod" if sb["niveau"] == -1 else sb["niveau"], sb["membres"], sb["role"],
                sb["taille_bloc"] // 1024, sb["uuid"], (", nom « %s »" % sb["nom"]) if sb["nom"] else ""))
        elif m is not None and _lvm(m):
            lignes.append("Membre %d : volume LVM (pas de RAID mdadm)." % i)
        else:
            lignes.append("Membre %d : aucun superbloc." % i)
    trouves = [(i, s) for i, s in enumerate(infos) if s]
    if not trouves:
        return {"ok": False, "message": "Aucun superbloc RAID : essayez « Deviner ».", "lignes": lignes}
    ref = trouves[0][1]
    if len({s["uuid"] for _, s in trouves}) > 1:
        lignes.append("Attention : plusieurs RAID différents (UUID distincts).")
    ordre = [None] * max(ref["membres"], 1)
    for i, s in trouves:
        if s["uuid"] == ref["uuid"] and s["role"] is not None and s["role"] < len(ordre):
            ordre[s["role"]] = i
    params = {"niveau": ref["niveau"], "taille_bloc": ref["taille_bloc"] or 65536, "parite": ref["parite"],
              "decalage": ref["decalage"], "ordre": ordre, "uuid": ref["uuid"]}
    if ref["niveau"] == 10 and (ref.get("layout") or 0x102) != 0x102:
        lignes.append("RAID 10 mdadm : disposition 0x%X (copies « far » ou « offset ») non prise en charge ; "
                      "seule la disposition « near » à 2 copies est reconstruite." % ref["layout"])
    try:
        lv = _lvm(RaidReader(*_args(membres, params)))
    except (ValueError, StopIteration):
        lv = _lvm(membres[trouves[0][0]], ref["decalage"])
    if lv:
        nas = "Synology" if ":" in ref["nom"] or ref["version"] == "1.2" else "QNAP"
        lignes.append("LVM dans le RAID : NAS %s probable (mdadm + LVM). Ouvrez ensuite le volume logique." % nas)
    if None in ordre:
        lignes.append("Membre(s) absent(s) aux rôles %s." % [r for r, x in enumerate(ordre) if x is None])
    return {"ok": True, "message": "RAID mdadm trouvé.", "lignes": lignes, "params": params}


def _args(membres, p):
    """Membres réordonnés selon p['ordre'] (indices dans membres, None = absent) → arguments de RaidReader."""
    ordre = p.get("ordre") or list(range(len(membres)))
    m = [membres[i] if i is not None else None for i in ordre]
    return (m, p["niveau"], p.get("taille_bloc", 65536), None, p.get("parite", "left-symmetric"), p.get("decalage", 0),
            p.get("delai", 1))


# --- Devinette (sans superbloc) ---

def _u(b, fmt, off):
    return struct.unpack_from(fmt, b, off)[0] if len(b) >= off + struct.calcsize(fmt) else 0


def _noter_fs(r, base=0, prof=0):
    """Note de cohérence du système de fichiers (ou de la table de partitions) à la position base."""
    b = r.read(base, 1024)
    if len(b) < 1024:
        return 0
    note = 0
    sup = r.read(base + 1024, 1024)
    if _u(sup, "<H", 56) == 0xEF53:                                   # ext2/3/4
        bsz, bpg = 1024 << min(_u(sup, "<I", 24), 6), _u(sup, "<I", 32)
        note += 4
        for g in (1, 3, 5, 7, 9):
            pos = base + g * bpg * bsz + (1024 if bsz == 1024 else 0)
            if bpg and pos < r.size and _u(r.read(pos, 64), "<H", 56) == 0xEF53:
                note += 8
        return note
    if b[510:512] != b"\x55\xaa":
        return 0
    bps = _u(b, "<H", 11)
    if b[3:11] == b"NTFS    " and bps in (512, 1024, 2048, 4096):
        spc = b[13] if b[13] < 0x80 else 1 << (256 - b[13])
        clus = bps * spc
        mft = base + _u(b, "<Q", 48) * clus
        note += 4 + 4 * (r.read(base + _u(b, "<Q", 56) * clus, 4) == b"FILE")
        return note + sum(r.read(mft + i * 1024, 4) == b"FILE" for i in range(0, 1024, 16))
    if (b[0x36:0x39] == b"FAT" or b[0x52:0x57] == b"FAT32") and bps in (512, 1024, 2048, 4096) and b[16]:
        res, nf = _u(b, "<H", 14), b[16]
        fsz = (_u(b, "<H", 22) or _u(b, "<I", 36)) * bps
        f1 = base + res * bps
        note += 4 + 4 * (r.read(f1, 1)[:1] == b[21:22])
        if nf >= 2 and fsz:
            pas = max(fsz // 64 // bps * bps, bps)
            w = 4 if b[0x52:0x57] == b"FAT32" else 2
            for o in range(0, fsz, pas):
                x = r.read(f1 + o, bps)
                if not x.strip(b"\0") or x != r.read(f1 + fsz + o, bps):
                    continue
                e = struct.unpack("<%d%s" % (len(x) // w, "I" if w == 4 else "H"), x)
                suite = sum((v & 0x0FFFFFFF) == o // w + i + 1 for i, v in enumerate(e))   # chaînes contiguës
                note += 1 + (2 * suite >= sum(1 for v in e if v))
        return note
    if prof:
        return 0
    if r.read(base + 512, 8) == b"EFI PART":                          # GPT : premier volume
        h = r.read(base + 512, 92)
        e = r.read(base + _u(h, "<Q", 72) * 512, 128)
        return 4 + (_noter_fs(r, base + _u(e, "<Q", 32) * 512, 1) if e[:16].strip(b"\0") else 0)
    for i in range(4):                                                # MBR : première partition
        t, lba = b[446 + 16 * i + 4], _u(b, "<I", 446 + 16 * i + 8)
        if t and t != 0xEE and lba:
            return 2 + _noter_fs(r, base + lba * 512, 1)
    return 0


def deviner(membres, niveau, tailles=TAILLES, decalage=0, max_ordres=720, delai=1):
    """Essaie tailles de bloc × ordres (× ordres des blocs en RAID 5 / 6). Renvoie les 5 meilleures combinaisons."""
    niv = _NIVEAUX.get(str(niveau).strip().lower()) if not isinstance(niveau, int) else niveau
    parites = PARITES if niv in (5, 6) else ("left-symmetric",)
    tailles = tailles if niv in (0, 5, 6, 10) else (65536,)
    res = []
    ordres = [tuple(range(len(membres)))] if niv == 1 else itertools.permutations(range(len(membres)))
    for ordre in itertools.islice(ordres, max_ordres):
        for bs in tailles:
            for par in parites:
                try:
                    r = RaidReader(membres, niv, bs, ordre, par, decalage, delai)
                except ValueError:
                    continue
                note = _noter_fs(r)
                if note:
                    res.append({"note": note, "taille_bloc": bs, "ordre": list(ordre), "parite": par, "niveau": niv,
                                "delai": delai})
    res.sort(key=lambda x: -x["note"])
    return res[:5]


# --- Grille des blocs (aperçu visuel, aucun disque lu) ---

def grille(niveau, n, parite="left-symmetric", delai=1, rangees=8):
    """Disposition des blocs : rangées × membres. Chaque case : {"t": "D" (données), "M" (copie miroir),
    "P" / "Q" (parités), "b": numéro du bloc logique (None pour une parité)}."""
    niv = _NIVEAUX.get(str(niveau).strip().lower()) if not isinstance(niveau, int) else niveau
    n, rangees, delai = int(n), max(1, min(64, int(rangees))), max(1, min(65536, int(delai or 1)))
    if niv not in (0, 1, 5, 6, 10, -1) or not 1 <= n <= 32 or n < {5: 3, 6: 4, 10: 2}.get(niv, 1):
        raise ValueError("Niveau ou nombre de membres incompatibles.")
    if parite not in PARITES:
        raise ValueError("Parité inconnue.")
    out = []
    for s in range(rangees):
        if niv == 0:
            ligne = [{"t": "D", "b": s * n + d} for d in range(n)]
        elif niv == 1:
            ligne = [{"t": "D" if d == 0 else "M", "b": s} for d in range(n)]
        elif niv == -1:
            ligne = [{"t": "D", "b": d * rangees + s} for d in range(n)]
        elif niv == 10:
            ligne = [{"t": "D" if (s * n + d) % 2 == 0 else "M", "b": (s * n + d) // 2} for d in range(n)]
        else:
            p, q, data = rangee(niv, n, s, parite, delai)
            ligne = [None] * n
            ligne[p] = {"t": "P", "b": None}
            if q is not None:
                ligne[q] = {"t": "Q", "b": None}
            for k, d in enumerate(data):
                ligne[d] = {"t": "D", "b": s * len(data) + k}
        out.append(ligne)
    return out


# --- Image disque du volume reconstruit ---

ETAT = {"actif": False, "fait": 0, "total": 0, "fichier": "", "message": ""}
_ARRET = threading.Event()


def assembler(reader, dossier, nom="raid_reconstruit.img", bloc=4 << 20, arret=None, membres_chemins=()):
    """Copie le volume dans dossier/nom (fichier nouveau seulement). Renvoie {ok, message}."""
    arret = arret or _ARRET
    dossier = os.path.realpath(dossier or "")
    if not os.path.isdir(dossier):
        return {"ok": False, "message": "Dossier introuvable."}
    cible = os.path.join(dossier, os.path.basename(nom) or "raid_reconstruit.img")
    if os.path.realpath(cible) in {os.path.realpath(c) for c in membres_chemins}:
        return {"ok": False, "message": "La cible ne peut pas être un membre du RAID."}
    ETAT.update(actif=True, fait=0, total=reader.size, fichier=cible, message="Copie en cours…")
    incomplet = False
    try:
        with open(cible, "xb") as f:                                  # jamais d'écrasement
            incomplet = True
            off = 0
            while off < reader.size:
                if arret.is_set():
                    ETAT.update(message="Copie arrêtée à %d %%." % (100 * off // reader.size))
                    return {"ok": False, "message": ETAT["message"]}
                reste = min(bloc, reader.size - off)
                b = reader.read(off, reste)
                if not b or len(b) > reste:
                    ETAT.update(message="Image incomplète à %d octets." % off)
                    return {"ok": False, "message": ETAT["message"]}
                f.write(b)
                off += len(b)
                ETAT["fait"] = off
        incomplet = False
        ETAT.update(message="Image créée : " + cible)
        return {"ok": True, "message": ETAT["message"]}
    except FileExistsError:
        ETAT.update(message="Ce fichier existe déjà : choisissez un autre dossier.")
        return {"ok": False, "message": ETAT["message"]}
    finally:
        ETAT["actif"] = False
        if incomplet:
            os.unlink(cible)


# --- Écran générique ---

def _membres(v):
    chemins = [l.strip() for l in str(v.get("membres") or "").splitlines() if l.strip()]
    if not chemins:
        raise ValueError("Indiquez au moins un disque membre.")
    return chemins, [None if c.lower() == "absent" else ouvrir_membre(c) for c in chemins]


def _params(v, n):
    niveau = str(v.get("niveau") or "").strip().lower()
    ordre = [int(x) for x in str(v.get("ordre") or "").replace(" ", "").split(",") if x != ""] or list(range(n))
    return {"niveau": niveau, "taille_bloc": int(float(v.get("taille_bloc") or 64) * 1024),
            "parite": (v.get("parite") or "left-symmetric").strip(), "decalage": int(float(v.get("decalage") or 0) * 1024),
            "ordre": ordre, "delai": int(float(v.get("delai") or 1))}


def _grille_ecran(v):
    """Action « grille » : aperçu de la disposition d'après les champs saisis (aucun disque ouvert)."""
    lignes = [l.strip() for l in str(v.get("membres") or "").splitlines() if l.strip()]
    p = _params(v, len(lignes) or 4)
    n = len(lignes) or len(p["ordre"])
    niveau = p["niveau"] or "5"
    if sorted(p["ordre"]) != list(range(n)):
        p["ordre"] = list(range(n))
    noms = [(lignes[i] if i < len(lignes) else "membre %d" % i) for i in p["ordre"]]
    g = grille(niveau, n, p["parite"], p["delai"], 8)
    return {"ok": True, "message": "", "grille": {"membres": noms, "rangees": g,
                                                  "absents": [k for k, nom in enumerate(noms) if nom.lower() == "absent"]}}


def _fermer(membres):
    for m in membres:
        fd = getattr(m, "fd", None)
        if isinstance(fd, int):
            try:
                os.close(fd)
            except OSError:
                pass


def action(nom, v):
    """Point d'entrée de l'écran générique. Ne lève jamais."""
    v = v or {}
    if nom == "etat":
        pct = 100 * ETAT["fait"] // ETAT["total"] if ETAT["total"] else 0
        return {"ok": True, "message": ETAT["message"] or "Aucune copie lancée.", "lignes": ["%d %%" % pct] if ETAT["total"] else []}
    if nom == "arreter":
        _ARRET.set()
        return {"ok": True, "message": "Arrêt demandé."}
    if nom == "grille":
        try:
            return _grille_ecran(v)
        except (ValueError, TypeError) as e:
            return {"ok": False, "message": str(e) or "Paramètres invalides."}
    if nom not in ("detecter", "deviner", "utiliser", "assembler"):
        return {"ok": False, "message": "Action inconnue."}
    membres = []
    try:
        chemins, membres = _membres(v)
        if nom == "detecter":
            res = detecter(membres)
            pr = res.get("params")
            if pr and None not in pr["ordre"]:
                res["valeurs"] = {"niveau": "jbod" if pr["niveau"] == -1 else str(pr["niveau"]),
                                  "taille_bloc": str(pr["taille_bloc"] // 1024), "parite": pr["parite"],
                                  "decalage": str(pr["decalage"] // 1024), "ordre": ",".join(map(str, pr["ordre"]))}
            return res
        p = _params(v, len(membres))
        if nom == "deviner":
            top = deviner(membres, p["niveau"], decalage=p["decalage"], delai=p["delai"])
            if not top:
                return {"ok": False, "message": "Aucune combinaison cohérente trouvée."}
            t0 = top[0]
            return {"ok": True, "message": "Meilleures combinaisons (note la plus haute d'abord). La première est appliquée.",
                    "lignes": ["note %d — bloc %d Ko, ordre %s%s" % (t["note"], t["taille_bloc"] // 1024,
                               ",".join(map(str, t["ordre"])), (", " + t["parite"]) if t["niveau"] in (5, 6) else "")
                               for t in top],
                    "valeurs": {"taille_bloc": str(t0["taille_bloc"] // 1024), "ordre": ",".join(map(str, t0["ordre"])),
                                "parite": t0["parite"]}}
        r = RaidReader(membres, p["niveau"], p["taille_bloc"], p["ordre"], p["parite"], p["decalage"], p["delai"])
        if nom == "utiliser":
            note = _noter_fs(r)
            return {"ok": True, "message": "Volume reconstruit : %.2f Go (cohérence %d)." % (r.size / 1e9, note),
                    "lignes": ["Sans copie : Mosaïk peut lire ce volume via raid.RaidReader (lecture seule).",
                               "Sinon : « Créer l'image .img », puis ouvrez l'image comme source dans Mosaïk."]}
        if ETAT["actif"]:
            return {"ok": False, "message": "Une copie est déjà en cours."}
        _ARRET.clear()
        cible_ok = os.path.isdir(os.path.realpath(str(v.get("dossier") or "")))
        if not cible_ok:
            return {"ok": False, "message": "Choisissez un dossier existant pour l'image."}

        def tache(r=r, membres=membres):
            try:
                assembler(r, str(v.get("dossier")), membres_chemins=chemins)
            except OSError as e:
                ETAT.update(actif=False, message="Erreur d'écriture : %s" % e.strerror)
            finally:
                _fermer(membres)
        ETAT.update(actif=True, fait=0, total=r.size, message="Copie en cours…")
        threading.Thread(target=tache, daemon=True).start()
        membres = []                                                  # fermés par la tâche
        return {"ok": True, "message": "Copie lancée (%.2f Go). Suivez-la avec « Progression »." % (r.size / 1e9)}
    except (OSError, ValueError, TypeError, StopIteration, struct.error) as e:
        msg = str(e) if isinstance(e, ValueError) else "Disque ou image illisible."
        return {"ok": False, "message": msg or "Paramètres invalides."}
    except Exception:
        return {"ok": False, "message": "Erreur inattendue."}
    finally:
        _fermer(membres)
