"""Journal des modifications NTFS ($Extend\\$UsnJrnl:$J), en Python pur et en lecture seule.

Windows note dans ce journal chaque création, suppression et changement de nom de fichier. Lu
directement sur le volume brut (disque, partition ou image), il permet :
  - de lister les fichiers supprimés ou renommés récemment (nom, dossier d'origine, date, raison) ;
  - de rendre son nom et son dossier à un fichier supprimé quand l'entrée MFT du fichier ou de son
    dossier a été réutilisée depuis (la MFT seule ne le permet plus).

Formats lus (spécification publique USN_RECORD_V2 / V3 / V4) :
  v2 : références de fichier sur 64 bits, date, raison, nom ;
  v3 : références sur 128 bits (les 64 bits bas portent la référence NTFS), date, raison, nom ;
  v4 : plages modifiées, sans nom ni date (comptées, pas listées).
Le flux $J est « creux » : seule sa fin est allouée. On ne lit que les zones allouées, en
partant de la fin, dans la limite de `cap` octets.
"""
import re
import struct

from turbo.fs_undelete import _PARSE_ERRORS, _nt_time, _rd_chunks

CAP = 64 * 1024 * 1024               # octets du journal lus au plus (les plus récents)
BLOC = 8 * 1024 * 1024
EXTEND = 11                          # enregistrement MFT du dossier $Extend

CREE, SUPPRIME, ANCIEN_NOM, NOUVEAU_NOM, FERME = 0x100, 0x200, 0x1000, 0x2000, 0x80000000
RAISONS = (
    (0x1, "contenu écrasé"), (0x2, "contenu agrandi"), (0x4, "contenu raccourci"),
    (0x10, "flux nommé écrasé"), (0x20, "flux nommé agrandi"), (0x40, "flux nommé raccourci"),
    (CREE, "créé"), (SUPPRIME, "supprimé"), (0x400, "attributs étendus modifiés"), (0x800, "sécurité modifiée"),
    (ANCIEN_NOM, "renommé (ancien nom)"), (NOUVEAU_NOM, "renommé (nouveau nom)"),
    (0x4000, "indexation modifiée"), (0x8000, "attributs modifiés"), (0x10000, "lien ajouté ou retiré"),
    (0x20000, "compression modifiée"), (0x40000, "chiffrement modifié"), (0x80000, "identifiant modifié"),
    (0x100000, "point d'analyse modifié"), (0x200000, "flux nommé modifié"), (0x400000, "transaction"),
    (FERME, "fermé"),
)
_NON_NUL = re.compile(b"[^\x00]")
_T_MIN, _T_MAX = 315532800, 4102444800        # dates plausibles : 1980 à 2100


def raisons(code):
    return [lib for bit, lib in RAISONS if code & bit and bit != FERME] or ["fermé"]


def _ref(v):
    return v & 0xFFFFFFFFFFFF, (v >> 48) & 0xFFFF


def _decode(b, p, ln, maj):
    """Un enregistrement USN à la position p, ou None s'il est incohérent."""
    if maj == 4:
        if ln < 0x40:
            return None
        ref, par = struct.unpack_from("<QQ", b, p + 8)[0], struct.unpack_from("<Q", b, p + 0x18)[0]
        usn, why = struct.unpack_from("<qI", b, p + 0x28)
        nb = struct.unpack_from("<H", b, p + 0x3C)[0]
        if 0x40 + 16 * nb > ln:
            return None
        r, s = _ref(ref)
        pr, ps = _ref(par)
        return {"version": 4, "rec": r, "seq": s, "prec": pr, "pseq": ps, "usn": usn, "raison": why,
                "date": None, "nom": "", "attr": 0, "plages": nb}
    if maj == 2:
        if ln < 0x3C:
            return None
        ref, par, usn, ts, why = struct.unpack_from("<QQqqI", b, p + 8)
        attr = struct.unpack_from("<I", b, p + 0x34)[0]
        nl, no = struct.unpack_from("<HH", b, p + 0x38)
    else:
        if ln < 0x4C:
            return None
        ref, par = struct.unpack_from("<Q", b, p + 8)[0], struct.unpack_from("<Q", b, p + 0x18)[0]
        usn, ts, why = struct.unpack_from("<qqI", b, p + 0x28)
        attr = struct.unpack_from("<I", b, p + 0x44)[0]
        nl, no = struct.unpack_from("<HH", b, p + 0x48)
    if nl == 0 or nl % 2 or no < 0x3C or no + nl > ln or usn < 0:
        return None
    date = _nt_time(ts)
    if date is None or not _T_MIN <= date <= _T_MAX:
        return None
    nom = b[p + no:p + no + nl].decode("utf-16-le", "replace")
    if "\x00" in nom or "/" in nom or "\\" in nom:
        return None
    r, s = _ref(ref)
    pr, ps = _ref(par)
    return {"version": maj, "rec": r, "seq": s, "prec": pr, "pseq": ps, "usn": usn, "raison": why,
            "date": date, "nom": nom, "attr": attr}


def lire_enregistrements(buf, fin=False):
    """Décode les enregistrements d'un morceau du flux $J. Renvoie (enregistrements, position d'arrêt) :
    un enregistrement coupé en fin de morceau est laissé pour le morceau suivant (sauf si fin=True).
    Les zones nulles (début creux, remplissage de page) sont sautées ; un octet incohérent fait
    avancer de 8 (les enregistrements sont alignés sur 8 octets)."""
    out, p, n = [], 0, len(buf)
    while p + 8 <= n:
        ln, maj = struct.unpack_from("<IH", buf, p)
        if ln == 0:
            m = _NON_NUL.search(buf, p)
            if not m:
                return out, n
            p = max(p + 8, m.start() & ~7)
            continue
        if ln % 8 or maj not in (2, 3, 4) or ln < 0x38 or ln > 0x10000:
            p += 8
            continue
        if p + ln > n:
            if fin:
                break
            return out, p
        try:
            e = _decode(buf, p, ln, maj)
        except _PARSE_ERRORS:
            e = None
        if e is None:
            p += 8
            continue
        out.append(e)
        p += ln
    return out, (n if fin else p)


# ── Repérage de $UsnJrnl dans la MFT ──
def _fixup(b, taille_secteur):
    b = bytearray(b)
    if len(b) < 8:
        return None
    uso, usn = struct.unpack_from("<HH", b, 4)
    if usn < 1 or uso + 2 * usn > len(b):
        return None
    for i in range(1, usn):
        fin = i * taille_secteur - 2
        if fin + 2 > len(b):
            break
        if b[fin:fin + 2] != b[uso:uso + 2]:
            return None
        b[fin:fin + 2] = b[uso + 2 * i:uso + 2 * i + 2]
    return bytes(b)


def _entrees_index(b, debut, fin):
    """Entrées d'un nœud d'index $I30 : [(enregistrement, nom)]."""
    out, p = [], debut
    while p + 0x10 <= fin:
        ref, ln, kl, fl = struct.unpack_from("<QHHH", b, p)
        if ln < 0x10 or p + ln > fin:
            break
        if kl >= 0x42 and p + 0x10 + kl <= fin:
            k = p + 0x10
            nl = b[k + 0x40]
            out.append((ref & 0xFFFFFFFFFFFF, b[k + 0x42:k + 0x42 + 2 * nl].decode("utf-16-le", "replace")))
        if fl & 2:
            break
        p += ln
    return out


def _dans_extend(vol, nom):
    rec = vol.record(EXTEND)
    if rec is None:
        return None
    at = vol.attrs(rec)
    racine = at.get((0x90, "$I30"))
    entrees, taille_bloc = [], 4096
    if racine and len(racine.get("value", b"")) >= 0x20:
        v = racine["value"]
        taille_bloc = struct.unpack_from("<I", v, 8)[0] or 4096
        eo, tot = struct.unpack_from("<II", v, 0x10)
        entrees += _entrees_index(v, 0x10 + eo, min(len(v), 0x10 + tot))
    alloc = at.get((0xA0, "$I30"))
    if alloc and not any(n == nom for _r, n in entrees):
        data = vol.read_attr(alloc, cap=16 * 1024 * 1024)
        if 512 <= taille_bloc <= 65536:
            for o in range(0, len(data) - taille_bloc + 1, taille_bloc):
                blk = data[o:o + taille_bloc]
                if blk[:4] != b"INDX":
                    continue
                blk = _fixup(blk, vol.bps)
                if blk is None:
                    continue
                eo, tot = struct.unpack_from("<II", blk, 0x18)
                entrees += _entrees_index(blk, 0x18 + eo, min(len(blk), 0x18 + tot))
    for r, n in entrees:
        if n == nom:
            return r
    return None


def _balayage(vol, nom, limite=65536):
    """Repli quand l'index de $Extend est abîmé : cherche l'enregistrement par son nom."""
    for n in range(16, min(vol.mft_size // vol.rec_size, limite)):      # sans re-signaler les anomalies de la MFT
        rec = vol.record(n)
        if rec is None:
            continue
        try:
            at = vol.attrs(rec)
        except _PARSE_ERRORS:
            continue
        for a in at["_names"]:
            f = vol._fname(a)
            if f and f["name"] == nom and f["parent"] == EXTEND:
                return n
    return None


def _flux_j(vol, n):
    """Attribut $DATA:$J de l'enregistrement n : (fragments [(lcn|None, nb)], taille) ou None."""
    rec = vol.record(n)
    if rec is None:
        return None
    at = vol.attrs(rec)
    j = at.get((0x80, "$J"))
    if j is not None:
        return (j.get("runs") or [], j.get("size", 0)) if j["nonres"] else None
    lst = at.get((0x20, ""))
    if lst is None:
        return None
    # liste d'attributs : $J réparti sur plusieurs enregistrements (journal très fragmenté)
    v = vol.read_attr(lst, cap=1024 * 1024)
    morceaux, p = {}, 0
    while p + 0x1A <= len(v):
        t, ln, nl, no = struct.unpack_from("<IHBB", v, p)
        if ln < 0x1A or p + ln > len(v):
            break
        if t == 0x80 and v[p + no:p + no + 2 * nl].decode("utf-16-le", "replace") == "$J":
            morceaux.setdefault(struct.unpack_from("<Q", v, p + 0x10)[0] & 0xFFFFFFFFFFFF, None)
        p += ln
    parts = []
    for m in morceaux:
        r = vol.record(m)
        a = vol.attrs(r).get((0x80, "$J")) if r is not None else None
        if a and a["nonres"]:
            parts.append(a)
    if not parts:
        return None
    parts.sort(key=lambda a: a.get("start_vcn", 0))
    runs = [x for a in parts for x in a.get("runs") or []]
    return runs, parts[0].get("size", 0)


class Journal:
    """Journal USN d'un volume NTFS ouvert (turbo.fs_undelete.NtfsVolume), lu une seule fois."""

    def __init__(self, vol, cap=CAP, stop=None):
        self.vol, self.cap = vol, cap
        self.evenements, self.v4, self.lu, self.trouve = [], 0, 0, False
        self.noms = {}                # (enregistrement, séquence) -> (nom, enr. parent, séq. parent)
        self._chemins = {}
        try:
            n = _dans_extend(vol, "$UsnJrnl")
            if n is None:
                n = _balayage(vol, "$UsnJrnl")
            flux = _flux_j(vol, n) if n is not None else None
        except _PARSE_ERRORS:
            flux = None
        if not flux:
            return
        self.trouve = True
        self._lire(flux[0], flux[1], stop)

    def _lire(self, runs, taille, stop):
        vol = self.vol
        segs, vcn = [], 0                      # zones allouées : (position dans $J, octet sur le volume, longueur)
        for lcn, cnt in runs:
            ln = min(cnt * vol.cs, max(0, taille - vcn))
            if lcn is not None and ln > 0 and 0 <= lcn and lcn + cnt <= vol.nclusters:
                segs.append((vcn, vol.off + lcn * vol.cs, ln))
            vcn += cnt * vol.cs
        reste, choisis = self.cap, []
        for pos, off, ln in reversed(segs):     # les plus récents sont à la fin
            if reste <= 0:
                break
            k = min(ln, reste)
            choisis.append((pos + ln - k, off + ln - k, k))
            reste -= k
        for _pos, off, ln in reversed(choisis):
            report = b""
            fait = 0
            while fait < ln:
                if stop and stop():
                    return
                n = min(BLOC, ln - fait)
                buf = report + _rd_chunks(vol.r, off + fait, n, vol.issues).ljust(n, b"\0")
                fait += n
                recs, arret = lire_enregistrements(buf, fin=fait >= ln)
                report = buf[arret:]
                self.lu += n
                for e in recs:
                    if e["version"] == 4:
                        self.v4 += 1
                    else:
                        self.evenements.append(e)
        self.evenements.sort(key=lambda e: e["usn"])
        for e in self.evenements:              # le plus récent l'emporte
            self.noms[(e["rec"], e["seq"])] = (e["nom"], e["prec"], e["pseq"])

    def chemin_dossier(self, rec, seq, prof=0):
        """Chemin du dossier (enregistrement, séquence), d'après le journal puis la MFT ; None si inconnu."""
        if rec == 5:
            return ""
        cle = (rec, seq)
        if cle in self._chemins:
            return self._chemins[cle]
        if prof > 64:
            return None
        self._chemins[cle] = None              # protège des boucles
        nom = self.noms.get(cle)
        if nom is None:
            nom = self._dans_mft(rec, seq)
        res = None
        if nom is not None and nom[1] != rec:
            haut = self.chemin_dossier(nom[1], nom[2], prof + 1)
            if haut is not None:
                res = (haut + "/" if haut else "") + nom[0]
        self._chemins[cle] = res
        return res

    def _dans_mft(self, rec, seq):
        r = self.vol.record(rec)
        if r is None or (seq and struct.unpack_from("<H", r, 0x10)[0] != seq):
            return None
        try:
            fns = [f for f in (self.vol._fname(a) for a in self.vol.attrs(r)["_names"]) if f]
        except _PARSE_ERRORS:
            return None
        if not fns:
            return None
        f = sorted(fns, key=lambda f: {1: 0, 3: 0, 0: 1, 2: 2}.get(f["ns"], 3))[0]
        return f["name"], f["parent"], f["pseq"]

    def etat_mft(self, rec, seq):
        """« présente » : l'entrée MFT du fichier supprimé existe encore (récupérable avec son nom) ;
        « réutilisée » : elle décrit désormais un autre fichier ; « illisible » sinon."""
        r = self.vol.record(rec)
        if r is None:
            return "illisible"
        s, flags = struct.unpack_from("<H", r, 0x10)[0], struct.unpack_from("<H", r, 0x16)[0]
        if flags & 1 and s != seq:
            return "réutilisée"
        return "présente"

    def recents(self, limite=2000):
        """Fichiers supprimés ou renommés, du plus récent au plus ancien :
        dicts {date, nom, dossier, chemin, action, raisons, rec, seq, usn, mft, note}."""
        import heapq
        return heapq.nlargest(limite, self._recents(), key=lambda x: x["usn"])

    def _recents(self):
        vus, renomme = set(), {}
        for e in self.evenements:
            r = e["raison"]
            if r & ANCIEN_NOM and not r & SUPPRIME:
                renomme[(e["rec"], e["seq"])] = e
                continue
            if r & NOUVEAU_NOM and (e["rec"], e["seq"]) in renomme:
                ancien = renomme.pop((e["rec"], e["seq"]))
                cle = ("ren", e["rec"], e["seq"], ancien["usn"])
                if cle in vus:
                    continue
                vus.add(cle)
                corbeille = e["nom"].startswith("$R") and "$Recycle.Bin" in (self.chemin_dossier(e["prec"], e["pseq"]) or "")
                yield self._ligne(ancien, "mis à la corbeille" if corbeille else "renommé",
                                       "nouveau nom : %s" % self._chemin(e))
                continue
            if r & SUPPRIME:
                cle = ("sup", e["rec"], e["seq"])
                if cle in vus:
                    continue
                vus.add(cle)
                yield self._ligne(e, "supprimé", "")

    def _chemin(self, e):
        d = self.chemin_dossier(e["prec"], e["pseq"])
        return (d + "/" if d else "") + e["nom"] if d is not None else "?/" + e["nom"]

    def _ligne(self, e, action, note):
        d = self.chemin_dossier(e["prec"], e["pseq"])
        mft = self.etat_mft(e["rec"], e["seq"]) if action == "supprimé" else ""
        if mft == "réutilisée":
            note = (note + " ; " if note else "") + \
                "entrée MFT réutilisée : nom et dossier connus grâce au journal, contenu à chercher par la recherche profonde"
        return {"date": e["date"], "nom": e["nom"], "dossier": "?" if d is None else "/" + d,
                "chemin": self._chemin(e), "action": action, "raisons": raisons(e["raison"]), "rec": e["rec"],
                "seq": e["seq"], "usn": e["usn"], "mft": mft, "dossier_sur": d is not None,
                "est_dossier": bool(e["attr"] & 0x10), "note": note}

    def disparus(self):
        """Suppressions dont l'entrée MFT a été réutilisée : la MFT n'en garde plus trace."""
        return [x for x in self.recents(limite=1 << 30) if x["mft"] == "réutilisée" and not x["est_dossier"]]
