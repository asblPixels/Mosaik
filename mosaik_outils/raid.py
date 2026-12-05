"""RAID et NAS : réassemblage virtuel en LECTURE SEULE d'un RAID 0, 1, 5 ou JBOD.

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
_NIVEAUX = {"0": 0, "raid0": 0, "1": 1, "raid1": 1, "5": 5, "raid5": 5, "jbod": -1, "linear": -1, "-1": -1}
TAILLES = tuple(4096 << i for i in range(9))          # 4 K … 1 M

ECRAN = {
    "titre": "RAID et NAS",
    "aide": "Réassemble un RAID 0, 1, 5 ou JBOD (NAS Synology, QNAP…) à partir des disques ou de leurs images, "
            "sans jamais écrire dessus. Le volume reconstruit peut ensuite être analysé ou copié en image .img.",
    "champs": [
        {"id": "membres", "label": "Disques membres", "type": "textarea",
         "aide": "Un disque ou une image par ligne (ex. /dev/sdb, \\\\.\\PhysicalDrive2, disque1.img). "
                 "Écrivez « absent » à la place d'un disque manquant (RAID 5 seulement)."},
        {"id": "niveau", "label": "Niveau", "aide": "0, 1, 5 ou jbod. Laissez vide pour « Détecter »."},
        {"id": "taille_bloc", "label": "Taille de bloc (Ko)", "aide": "Ex. 64. Laissez vide si inconnue : utilisez « Deviner »."},
        {"id": "ordre", "label": "Ordre des membres", "aide": "Numéros des lignes ci-dessus dans l'ordre du RAID, ex. 2,0,1. Vide : ordre saisi."},
        {"id": "parite", "label": "Parité (RAID 5)", "aide": "left-symmetric (par défaut), left-asymmetric, right-symmetric ou right-asymmetric."},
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

    def __init__(self, membres, niveau, taille_bloc=65536, ordre=None, parite="left-symmetric", decalage=0):
        self.niveau = _NIVEAUX.get(str(niveau).strip().lower()) if not isinstance(niveau, int) else niveau
        if self.niveau not in (0, 1, 5, -1):
            raise ValueError("Niveau RAID non pris en charge (0, 1, 5 ou jbod).")
        ordre = list(range(len(membres))) if ordre is None else list(ordre)
        if sorted(ordre) != list(range(len(membres))):
            raise ValueError("Ordre des membres invalide.")
        self.m = [membres[i] for i in ordre]
        self.n = len(self.m)
        self.bs = int(taille_bloc)
        self.dec = int(decalage)
        if parite not in PARITES:
            raise ValueError("Parité inconnue.")
        self.left, self.sym = parite.startswith("left"), parite.endswith("-symmetric")
        absents = sum(x is None for x in self.m)
        if self.n < (3 if self.niveau == 5 else 1) or self.bs < 512 or self.bs & (self.bs - 1) or self.dec < 0:
            raise ValueError("Paramètres RAID invalides.")
        if absents > (1 if self.niveau in (1, 5) else 0) or absents == self.n:
            raise ValueError("Trop de membres absents pour ce niveau.")
        tailles = [x.size - self.dec for x in self.m if x is not None]
        if min(tailles) <= 0:
            raise ValueError("Décalage plus grand qu'un membre.")
        mini = min(tailles) // self.bs * self.bs
        self.size = {0: mini * self.n, 1: min(tailles), 5: mini * (self.n - 1), -1: sum(tailles)}[self.niveau]
        if self.niveau == -1:
            self.bornes = list(itertools.accumulate(tailles))

    def _lire(self, d, off, n):
        b = self.m[d].read(self.dec + off, n) if self.m[d] is not None else None
        if b is None:                      # membre absent (RAID 5) : XOR des autres
            acc = 0
            for i, x in enumerate(self.m):
                if i != d:
                    acc ^= int.from_bytes(x.read(self.dec + off, n).ljust(n, b"\0"), "little")
            return acc.to_bytes(n, "little")
        return b.ljust(n, b"\0")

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
        s, k = divmod(c, self.n - 1)
        p = (self.n - 1 - s % self.n) if self.left else s % self.n
        d = (p + 1 + k) % self.n if self.sym else (k if k < p else k + 1)
        return d, s * self.bs + r, self.bs - r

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
                    "decalage": data_offset * 512, "nom": nom}
    if m.size >= 131072:
        pos = (m.size & ~65535) - 65536
        b = m.read(pos, 4096)
        if len(b) == 4096 and struct.unpack_from("<I", b)[0] == MAGIC_MD and struct.unpack_from("<I", b, 4)[0] == 0:
            w = struct.unpack_from("<1024I", b)
            u = b[20:24] + b[52:64]
            return {"version": "0.90", "niveau": struct.unpack_from("<i", b, 28)[0], "membres": w[10], "role": w[992 + 3],
                    "taille_bloc": w[65], "parite": _LAYOUT_MD.get(w[64], "left-symmetric"),
                    "uuid": str(_uuid.UUID(bytes=u)), "decalage": 0, "nom": ""}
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
    return m, p["niveau"], p.get("taille_bloc", 65536), None, p.get("parite", "left-symmetric"), p.get("decalage", 0)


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


def deviner(membres, niveau, tailles=TAILLES, decalage=0, max_ordres=720):
    """Essaie tailles de bloc × ordres (× parités en RAID 5). Renvoie les 5 meilleures combinaisons."""
    niv = _NIVEAUX.get(str(niveau).strip().lower()) if not isinstance(niveau, int) else niveau
    parites = PARITES if niv == 5 else ("left-symmetric",)
    tailles = tailles if niv in (0, 5) else (65536,)
    res = []
    ordres = [tuple(range(len(membres)))] if niv == 1 else itertools.permutations(range(len(membres)))
    for ordre in itertools.islice(ordres, max_ordres):
        for bs in tailles:
            for par in parites:
                try:
                    r = RaidReader(membres, niv, bs, ordre, par, decalage)
                except ValueError:
                    continue
                note = _noter_fs(r)
                if note:
                    res.append({"note": note, "taille_bloc": bs, "ordre": list(ordre), "parite": par, "niveau": niv})
    res.sort(key=lambda x: -x["note"])
    return res[:5]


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
    try:
        with open(cible, "xb") as f:                                  # jamais d'écrasement
            off = 0
            while off < reader.size:
                if arret.is_set():
                    ETAT.update(message="Copie arrêtée à %d %%." % (100 * off // reader.size))
                    return {"ok": False, "message": ETAT["message"]}
                b = reader.read(off, bloc)
                if not b:
                    break
                f.write(b)
                off += len(b)
                ETAT["fait"] = off
        ETAT.update(message="Image créée : " + cible)
        return {"ok": True, "message": ETAT["message"]}
    except FileExistsError:
        ETAT.update(message="Ce fichier existe déjà : choisissez un autre dossier.")
        return {"ok": False, "message": ETAT["message"]}
    finally:
        ETAT["actif"] = False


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
            "ordre": ordre}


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
    if nom not in ("detecter", "deviner", "utiliser", "assembler"):
        return {"ok": False, "message": "Action inconnue."}
    membres = []
    try:
        chemins, membres = _membres(v)
        if nom == "detecter":
            return detecter(membres)
        p = _params(v, len(membres))
        if nom == "deviner":
            top = deviner(membres, p["niveau"], decalage=p["decalage"])
            if not top:
                return {"ok": False, "message": "Aucune combinaison cohérente trouvée."}
            return {"ok": True, "message": "Meilleures combinaisons (note la plus haute d'abord).",
                    "lignes": ["note %d — bloc %d Ko, ordre %s%s" % (t["note"], t["taille_bloc"] // 1024,
                               ",".join(map(str, t["ordre"])), (", " + t["parite"]) if t["niveau"] == 5 else "") for t in top]}
        r = RaidReader(membres, p["niveau"], p["taille_bloc"], p["ordre"], p["parite"], p["decalage"])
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
