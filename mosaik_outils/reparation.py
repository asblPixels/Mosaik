"""Réparer des fichiers abîmés : JPEG, PNG, MP4/MOV, ZIP (Office, OpenDocument…) et PDF.

Implémentation propre à partir des spécifications publiques des formats (JPEG ITU-T T.81, PNG ISO/IEC 15948,
ISO/IEC 14496-12 et 14496-15, APPNOTE ZIP, ISO 32000). Le fichier abîmé n'est JAMAIS modifié : la réparation
écrit une COPIE « …_repare » et un rapport « …_repare_rapport.txt » (ce qui a été corrigé, ce qui est perdu),
à côté du fichier ou dans le dossier choisi. Un fichier sain n'est pas recopié.
"""
import io
import mmap
import os
import re
import struct
import time
import zipfile
import zlib

ECRAN = {
    "titre": "Réparer des fichiers abîmés",
    "aide": "Répare une photo (JPEG, PNG), une vidéo (MP4, MOV), un document Office / OpenDocument, une archive ZIP "
            "ou un PDF abîmé. Le fichier d'origine n'est jamais modifié : Mosaïk crée une copie réparée et un rapport "
            "qui dit ce qui a été corrigé et ce qui est perdu.",
    "champs": [
        {"id": "fichier", "label": "Fichier abîmé", "aide": "Chemin complet du fichier à réparer, ex. D:\\Récupérés\\IMG_0042_partiel.jpg"},
        {"id": "reference", "label": "Fichier sain de référence (facultatif)",
         "aide": "Une photo ou une vidéo saine prise avec le MÊME appareil et les mêmes réglages. Indispensable quand "
                 "l'en-tête d'une photo ou l'index (moov) d'une vidéo a disparu."},
        {"id": "dossier", "label": "Dossier de la copie réparée (facultatif)",
         "aide": "Vide : la copie est créée à côté du fichier abîmé."},
    ],
    "actions": [
        {"id": "analyser", "label": "Analyser", "aide": "Diagnostic seul : dit ce qui est abîmé et ce qui peut être réparé, sans rien écrire."},
        {"id": "reparer", "label": "Réparer (copie)", "aide": "Crée la copie réparée et son rapport. L'original reste intact."},
    ],
}

NOMS = {"jpeg": "JPEG", "png": "PNG", "mp4": "MP4 / MOV", "zip": "ZIP / Office / OpenDocument", "pdf": "PDF"}
EXTS = {"jpeg": (".jpg", ".jpeg", ".jpe", ".jfif"), "png": (".png",),
        "mp4": (".mp4", ".m4v", ".mov", ".3gp", ".3g2", ".qt"),
        "zip": (".zip", ".docx", ".xlsx", ".pptx", ".docm", ".xlsm", ".pptm", ".odt", ".ods", ".odp", ".odg", ".epub",
                ".jar", ".apk"),
        "pdf": (".pdf",)}
BLOC = 16 * 1024 * 1024


class Echec(Exception):
    """Réparation impossible : le message s'adresse à l'utilisateur."""


class Rapport:
    def __init__(self):
        self.budget = 128 << 20
        self.corrige, self.perdu = [], []

    def compter(self, taille):
        if taille > self.budget:
            raise Echec("Données décompressées trop volumineuses pour une réparation en mémoire.")
        self.budget -= taille

    def decompresser(self, flux, donnees):
        brut = flux.decompress(donnees, self.budget + 1)
        self.compter(len(brut))
        return brut

    def fix(self, msg):
        if msg not in self.corrige:
            self.corrige.append(msg)

    def lost(self, msg):
        if msg not in self.perdu:
            self.perdu.append(msg)


def _u16(d, p):
    return (d[p] << 8) | d[p + 1]


def _u32(d, p):
    return struct.unpack_from(">I", d, p)[0]


class _Fichier:
    """Fichier ouvert en lecture seule et projeté en mémoire (rien n'est chargé d'un coup)."""

    def __init__(self, chemin):
        self.f = open(chemin, "rb")
        try:
            self.d = mmap.mmap(self.f.fileno(), 0, access=mmap.ACCESS_READ)
        except (ValueError, OSError):
            self.f.close()
            raise Echec("Fichier vide ou illisible : " + chemin)

    def __enter__(self):
        return self.d

    def __exit__(self, *a):
        self.d.close()
        self.f.close()


# ---------------------------------------------------------------- détection
def detecter(d, nom=""):
    """Famille du fichier : jpeg, png, mp4, zip, pdf, ou None. Par la signature, puis l'extension, puis le contenu."""
    tete = bytes(d[:64])
    if tete[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if tete[:4] == b"\x89PNG" or tete[12:16] == b"IHDR":
        return "png"
    if tete[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip"):
        return "mp4"
    if tete[:4] == b"PK\x03\x04":
        return "zip"
    if tete[:5] == b"%PDF-":
        return "pdf"
    ext = os.path.splitext(nom)[1].lower()
    for fam, exts in EXTS.items():
        if ext in exts:
            return fam
    debut = bytes(d[:1 << 20])
    for motif, fam in ((b"%PDF-", "pdf"), (b"IHDR", "png"), (b"PK\x03\x04", "zip"), (b"ftyp", "mp4"),
                       (b"mdat", "mp4"), (b"\xff\xd8\xff", "jpeg")):
        if motif in debut:
            return fam
    return None


# ---------------------------------------------------------------- JPEG
_SOF = set(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
_SEG = {0xC4, 0xCC, 0xDA, 0xDB, 0xDD, 0xFE} | set(range(0xE0, 0xF0)) | _SOF


def _jpeg_entete(d, p, rep):
    """Segments de SOI à SOS inclus. Renvoie (parties, début des données compressées ou None, marqueurs vus)."""
    n, parts, vus = len(d), [b"\xff\xd8"], set()
    p += 2
    while p + 4 <= n:
        m = d[p + 1] if d[p] == 0xFF else -1
        if m == 0xFF:
            p += 1
            continue
        if m == 0xD8 or 0xD0 <= m <= 0xD7 or m == 0x01:
            p += 2
            continue
        ln = _u16(d, p + 2) if m in _SEG else 0
        if m not in _SEG or ln < 2 or p + 2 + ln > n:
            q = p + 1
            while True:                         # marqueur invalide : on saute jusqu'au prochain segment plausible
                q = d.find(b"\xff", q)
                if q < 0 or q + 4 > n:
                    return parts, None, vus
                if d[q + 1] in _SEG and 2 <= _u16(d, q + 2) and q + 2 + _u16(d, q + 2) <= n:
                    break
                q += 1
            rep.fix("En-tête : %d octet(s) invalide(s) ignoré(s)" % (q - p))
            p = q
            continue
        vus.add(m)
        parts.append((p, p + 2 + ln))
        p += 2 + ln
        if m == 0xDA:
            return parts, p, vus
    return parts, None, vus


def _jpeg_donnees(d, p, rep, progressif):
    """Données compressées depuis p : marqueurs invalides neutralisés, fin FFD9 garantie."""
    n, parts, a, corriges = len(d), [], p, 0
    fin = None
    while True:
        i = d.find(b"\xff", p)
        if i < 0 or i + 1 >= n:
            break
        m = d[i + 1]
        if m == 0 or 0xD0 <= m <= 0xD7:
            p = i + 2
            continue
        if m == 0xFF:
            p = i + 1
            continue
        if m == 0xD9:
            fin = i
            break
        if progressif and m in _SEG and i + 5 <= n:
            ln = _u16(d, i + 2)
            plausible = 2 < ln and i + 2 + ln <= n and (
                (m == 0xDA and ln == 6 + 2 * d[i + 4] and 1 <= d[i + 4] <= 4)
                or (m == 0xC4 and d[i + 4] >> 4 <= 1 and d[i + 4] & 15 <= 3)
                or (m == 0xDB and d[i + 4] >> 4 <= 1 and d[i + 4] & 15 <= 3)
                or m in (0xDD, 0xFE) or 0xE0 <= m <= 0xEF)
            if plausible:
                p = i + 2 + ln
                continue
        parts += [(a, i + 1), b"\x00"]          # FF xx invalide dans l'image -> FF 00 (octet de bourrage)
        a = p = i + 2
        corriges += 1
    if corriges:
        rep.fix("%d marqueur(s) invalide(s) neutralisé(s) dans les données de l'image" % corriges)
    if fin is None:
        fin = n - 1 if d[n - 1] == 0xFF else n
        rep.fix("Fin d'image (FFD9) ajoutée")
        rep.lost("Le fichier est coupé : le bas de l'image manque (il s'affiche en gris)")
    elif n - fin - 2 > 0:
        rep.lost("%d octet(s) après la fin de l'image ignoré(s)" % (n - fin - 2))
    parts += [(a, fin), b"\xff\xd9"]
    return parts


def _jpeg_ref(r):
    """En-tête d'une photo saine (sans EXIF ni commentaire : ils décriraient la mauvaise photo)."""
    if bytes(r[:2]) != b"\xff\xd8":
        raise Echec("La référence n'est pas une photo JPEG.")
    parts, debut, vus = _jpeg_entete(r, 0, Rapport())
    if debut is None or not vus & _SOF:
        raise Echec("La photo de référence est elle-même abîmée.")
    out = []
    for x in parts:
        if isinstance(x, tuple) and r[x[0] + 1] in (0xE1, 0xFE):
            continue
        out.append(x if isinstance(x, bytes) else bytes(r[x[0]:x[1]]))
    return b"".join(out), bool(vus & {0xC2, 0xC6, 0xCA, 0xCE})


def _jpeg(d, rep, ref):
    n = len(d)
    soi = d.find(b"\xff\xd8\xff", 0, min(n, 65536))
    parts, debut, vus = ([], None, set())
    if soi > 0:
        rep.fix("%d octet(s) parasite(s) avant le début de la photo retiré(s)" % soi)
    if soi >= 0:
        parts, debut, vus = _jpeg_entete(d, soi, rep)
    if debut is not None and vus & _SOF and 0xDB in vus:
        return parts + _jpeg_donnees(d, debut, rep, bool(vus & {0xC2, 0xC6, 0xCA, 0xCE}))
    # en-tête absent ou incomplet : on reprend celui d'une photo saine du même appareil
    if ref is None:
        raise Echec("L'en-tête de la photo est absent ou abîmé : indiquez comme référence une photo saine "
                    "prise avec le même appareil (même résolution).")
    tete, progressif = _jpeg_ref(ref)
    if debut is None:
        q, debut = max(soi, 0), None
        while True:
            q = d.find(b"\xff\xda", q, min(n, 1 << 18))
            if q < 0 or q + 4 > n:
                break
            ln = _u16(d, q + 2)
            if 6 <= ln <= 14 and ln == 6 + 2 * d[q + 4]:
                debut = q + 2 + ln
                break
            q += 2
        if debut is None:
            debut = 0
            while debut < n and d[debut] == 0:           # zone effacée (remplie de zéros)
                debut += 1
            if debut:
                rep.lost("%d octet(s) effacé(s) au début du fichier" % debut)
    if debut >= n:
        raise Echec("Aucune donnée d'image après l'en-tête.")
    rep.fix("En-tête reconstruit à partir de la photo de référence (même appareil)")
    rep.lost("Les informations EXIF d'origine (date, réglages, miniature) sont perdues ; si l'image paraît décalée "
             "ou aux mauvaises couleurs, essayez une autre référence de même résolution")
    return [tete] + _jpeg_donnees(d, debut, rep, progressif)


# ---------------------------------------------------------------- PNG
PNG_SIG = b"\x89PNG\r\n\x1a\n"
_PNG_CONNUS = (b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"cHRM", b"gAMA", b"iCCP", b"sBIT", b"sRGB", b"cICP",
               b"tEXt", b"zTXt", b"iTXt", b"bKGD", b"hIST", b"pHYs", b"sPLT", b"eXIf", b"tIME", b"acTL", b"fcTL",
               b"fdAT")
_PNG_RE = re.compile(b"|".join(_PNG_CONNUS))
_CANAUX = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


def _png_blocs(d, rep):
    n = len(d)
    if bytes(d[:8]) == PNG_SIG:
        p = 8
    else:
        m = _PNG_RE.search(d, 0, min(n, 1 << 16))
        p = m.start() - 4 if m and m.start() >= 4 else 8
        rep.fix("Signature PNG restaurée")
    blocs = []
    while p + 12 <= n:
        ln, typ = _u32(d, p), bytes(d[p + 4:p + 8])
        if typ not in _PNG_CONNUS and not (typ.isalpha() and ln <= n - p - 12):
            m = _PNG_RE.search(d, p + 5)
            while m and (m.start() < 4 or _u32(d, m.start() - 4) > n):
                m = _PNG_RE.search(d, m.start() + 1)
            if not m:
                rep.lost("Fin du fichier illisible (%d octets)" % (n - p))
                break
            rep.lost("Zone abîmée de %d octet(s) ignorée" % (m.start() - 4 - p))
            p = m.start() - 4
            continue
        a, b = p + 8, p + 8 + ln
        if b + 4 > n:
            if typ == b"IDAT":
                blocs.append((typ, bytes(d[a:min(b, n)])))
                rep.lost("Le fichier est coupé : le bas de l'image manque")
            else:
                rep.lost("Bloc %s coupé ignoré" % typ.decode("latin-1"))
            break
        data = bytes(d[a:b])
        if _u32(d, b) != zlib.crc32(typ + data) & 0xFFFFFFFF:
            if typ in (b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS"):
                rep.fix("Somme de contrôle (CRC) corrigée")
            else:
                rep.lost("Bloc %s abîmé ignoré" % typ.decode("latin-1"))
                p = b + 4
                continue
        blocs.append((typ, data))
        p = b + 4
        if typ == b"IEND":
            break
    return blocs


def _png_passes(w, h, profondeur, couleur, entrelace):
    """(lignes, octets par ligne) de chaque passe ; ligne = 1 octet de filtre + données."""
    bpp = _CANAUX[couleur] * profondeur
    grilles = [(0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)] \
        if entrelace else [(0, 0, 1, 1)]
    out = []
    for x0, y0, dx, dy in grilles:
        pw, ph = (w - x0 + dx - 1) // dx, (h - y0 + dy - 1) // dy
        if pw > 0 and ph > 0:
            out.append((ph, (pw * bpp + 7) // 8))
    return out


def _inflate_partiel(z, rep):
    o, out = zlib.decompressobj(), []
    for i in range(0, len(z), 1024):
        try:
            out.append(rep.decompresser(o, z[i:i + 1024]))
        except zlib.error:
            return b"".join(out), False
        if o.eof:
            break
    return b"".join(out), o.eof


def _png(d, rep, ref):
    blocs = _png_blocs(d, rep)
    types = [t for t, _ in blocs]
    if b"IHDR" not in types:
        if ref is None:
            raise Echec("L'en-tête de l'image (IHDR) a disparu : indiquez comme référence une image PNG saine "
                        "de même taille, issue du même appareil ou logiciel.")
        rb = _png_blocs(ref, Rapport())
        hd = [x for x in rb if x[0] in (b"IHDR", b"PLTE")]
        if not hd or hd[0][0] != b"IHDR":
            raise Echec("L'image de référence n'est pas un PNG lisible.")
        blocs = hd + [x for x in blocs if x[0] not in (b"IHDR", b"PLTE")]
        rep.fix("En-tête (IHDR) repris de l'image de référence")
    else:
        blocs.sort(key=lambda x: x[0] != b"IHDR")           # IHDR toujours en premier
    ihdr = blocs[0][1]
    if len(ihdr) != 13:
        raise Echec("En-tête PNG illisible.")
    w, h, prof, coul, _, _, entr = struct.unpack(">IIBBBBB", ihdr)
    if coul not in _CANAUX or not w or not h or w > 1 << 24 or h > 1 << 24:
        raise Echec("En-tête PNG incohérent (dimensions ou couleurs).")
    if coul == 3 and b"PLTE" not in [t for t, _ in blocs]:
        raise Echec("La palette de couleurs (PLTE) a disparu : impossible d'afficher l'image.")
    passes = _png_passes(w, h, prof, coul, entr)
    attendu = sum(l * (1 + o) for l, o in passes)
    idat = b"".join(x for t, x in blocs if t == b"IDAT")
    if not idat:
        raise Echec("Aucune donnée d'image (IDAT) dans le fichier.")
    if attendu > rep.budget:
        raise Echec("Dimensions PNG trop importantes pour la réparation.")
    brut, complet = _inflate_partiel(idat, rep)
    filtres_ko, pos = 0, 0
    for lignes, octets in passes:
        for _ in range(lignes):
            if pos < len(brut) and brut[pos] > 4:
                filtres_ko += 1
            pos += 1 + octets
    if not complet or len(brut) < attendu or filtres_ko:
        bon = min(len(brut), attendu)
        perdu = attendu - bon
        brut = bytearray(brut[:bon]) + bytes(perdu)
        pos = 0
        for lignes, octets in passes:
            for _ in range(lignes):
                if brut[pos] > 4:
                    brut[pos] = 0
                pos += 1 + octets
        if perdu:
            rep.lost("Environ %d ligne(s) de l'image illisible(s), remplacée(s) par du noir"
                     % -(-perdu // (1 + passes[0][1])))
        if filtres_ko:
            rep.fix("%d ligne(s) au filtre invalide corrigée(s)" % filtres_ko)
        rep.fix("Données de l'image recompressées")
        nouveau = zlib.compress(bytes(brut), 9)
        i = types.index(b"IDAT") if b"IDAT" in types else 1
        blocs = [x for x in blocs if x[0] != b"IDAT"]
        blocs.insert(min(i, len(blocs)), (b"IDAT", nouveau))
    if blocs[-1][0] != b"IEND":
        blocs = [x for x in blocs if x[0] != b"IEND"] + [(b"IEND", b"")]
        rep.fix("Fin d'image (IEND) ajoutée")
    out = [PNG_SIG]
    for t, x in blocs:
        out.append(struct.pack(">I", len(x)) + t + x + struct.pack(">I", zlib.crc32(t + x) & 0xFFFFFFFF))
    return out


# ---------------------------------------------------------------- MP4 / MOV
_HAUT = {b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide", b"uuid", b"udta", b"meta", b"pnot", b"PICT", b"junk",
         b"pdin", b"styp", b"sidx", b"moof", b"mfra"}
_CONTENEURS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"dinf"}


def _boite(d, p, fin):
    """(type, taille d'en-tête, taille) de la boîte en p, ou None. La taille peut dépasser fin (coupure)."""
    if p + 8 > fin:
        return None
    t, typ = struct.unpack_from(">I4s", d, p)
    h = 8
    if t == 1:
        if p + 16 > fin:
            return None
        t, h = struct.unpack_from(">Q", d, p + 8)[0], 16
    elif t == 0:
        t = fin - p
    if t < h:
        return None
    return typ, h, t


def _arbre(d, a, b):
    out, p = [], a
    while p + 8 <= b:
        e = _boite(d, p, b)
        if not e or p + e[2] > b:
            raise ValueError("boîte abîmée")
        typ, h, t = e
        out.append([typ, _arbre(d, p + h, p + t) if typ in _CONTENEURS else bytes(d[p + h:p + t])])
        p += t
    return out


def _ser(noeuds):
    out = []
    for typ, c in noeuds:
        x = _ser(c) if isinstance(c, list) else c
        out.append(struct.pack(">I4s", 8 + len(x), typ) + x)
    return b"".join(out)


def _fils(noeud, typ):
    for c in noeud:
        if c[0] == typ:
            return c
    return None


def _chemin(noeud, *types):
    for t in types:
        noeud = _fils(noeud, t)
        if noeud is None:
            return None
        noeud = noeud[1]
    return noeud


def _echantillons(stbl):
    """[décalage, taille, durée, synchro, décalage de composition] de chaque échantillon d'une piste."""
    g = {t: c for t, c in stbl}
    if b"stsz" not in g or b"stsc" not in g or not (b"stco" in g or b"co64" in g):
        raise ValueError("table d'échantillons incomplète")
    fixe, nb = struct.unpack_from(">II", g[b"stsz"], 4)
    tailles = [fixe] * nb if fixe else list(struct.unpack_from(">%dI" % nb, g[b"stsz"], 12))
    c = g.get(b"co64")
    offs = struct.unpack_from(">%dQ" % _u32(c, 4), c, 8) if c else struct.unpack_from(">%dI" % _u32(g[b"stco"], 4), g[b"stco"], 8)
    sc = g[b"stsc"]
    stsc = [struct.unpack_from(">III", sc, 8 + 12 * i) for i in range(_u32(sc, 4))]
    durs = []
    if b"stts" in g:
        for i in range(_u32(g[b"stts"], 4)):
            k, v = struct.unpack_from(">II", g[b"stts"], 8 + 8 * i)
            durs += [v] * k
    sync = set(struct.unpack_from(">%dI" % _u32(g[b"stss"], 4), g[b"stss"], 8)) if b"stss" in g else None
    cts = []
    if b"ctts" in g:
        f = ">Ii" if g[b"ctts"][0] else ">II"
        for i in range(_u32(g[b"ctts"], 4)):
            k, v = struct.unpack_from(f, g[b"ctts"], 8 + 8 * i)
            cts += [v] * k
    out, si, e = [], 0, 0
    for ci, off in enumerate(offs, 1):
        while e + 1 < len(stsc) and stsc[e + 1][0] <= ci:
            e += 1
        for _ in range(stsc[e][1] if stsc else 0):
            if si >= nb:
                break
            out.append([off, tailles[si], durs[si] if si < len(durs) else (durs[-1] if durs else 1),
                        sync is None or si + 1 in sync, cts[si] if si < len(cts) else 0])
            off += tailles[si]
            si += 1
    return out


def _stbl(ancien, ech, base, co64):
    """Nouvelle table d'échantillons : un échantillon par bloc, décalages = base + position dans le mdat."""
    stsd = _fils(ancien, b"stsd")
    sdi = struct.unpack_from(">I", _fils(ancien, b"stsc")[1], 16)[0] if _fils(ancien, b"stsc") and \
        len(_fils(ancien, b"stsc")[1]) >= 20 else 1
    runs = []
    for e in ech:
        if runs and runs[-1][1] == e[2]:
            runs[-1][0] += 1
        else:
            runs.append([1, e[2]])
    out = [stsd, [b"stts", struct.pack(">II", 0, len(runs)) + b"".join(struct.pack(">II", k, v) for k, v in runs)]]
    if any(e[4] for e in ech):
        neg = any(e[4] < 0 for e in ech)
        out.append([b"ctts", struct.pack(">II", 0x01000000 if neg else 0, len(ech))
                    + b"".join(struct.pack(">Ii" if neg else ">II", 1, e[4]) for e in ech)])
    if not all(e[3] for e in ech):
        s = [i + 1 for i, e in enumerate(ech) if e[3]]
        out.append([b"stss", struct.pack(">II", 0, len(s)) + struct.pack(">%dI" % len(s), *s)])
    out.append([b"stsz", struct.pack(">III", 0, 0, len(ech)) + struct.pack(">%dI" % len(ech), *[e[1] for e in ech])])
    out.append([b"stsc", struct.pack(">IIIII", 0, 1, 1, 1, sdi)])
    offs = [base + e[0] for e in ech]
    out.append([b"co64", struct.pack(">II", 0, len(ech)) + struct.pack(">%dQ" % len(ech), *offs)] if co64 else
               [b"stco", struct.pack(">II", 0, len(ech)) + struct.pack(">%dI" % len(ech), *offs)])
    return out


def _duree(payload, valeur, champ):
    """Réécrit la durée de mvhd / mdhd (champ « mvhd ») ou tkhd (champ « tkhd »), versions 0 et 1."""
    b = bytearray(payload)
    v1 = b[0] == 1
    pos = (28 if v1 else 20) if champ == b"tkhd" else (24 if v1 else 16)
    struct.pack_into(">Q" if v1 else ">I", b, pos, min(valeur, (1 << 64) - 1 if v1 else 0xFFFFFFFF))
    return bytes(b)


def _echelle(payload):
    return _u32(payload, 20 if payload[0] == 1 else 12)


def _moov(moov, pistes, base, co64):
    """moov reconstruit : pistes = [(trak, échantillons)], décalages relatifs au début des données du mdat."""
    mvhd = _fils(moov, b"mvhd")
    if mvhd is None:
        raise ValueError("mvhd absent")
    ts = _echelle(mvhd[1]) or 1
    out, total = [], 0
    for trak, ech in pistes:
        t = [c for c in trak[1] if c[0] != b"edts"]
        mdia = _fils(t, b"mdia")[1]
        mdhd = _fils(mdia, b"mdhd")
        dm = sum(e[2] for e in ech)
        mdhd[1] = _duree(mdhd[1], dm, b"mdhd")
        stbl = _fils(_fils(mdia, b"minf")[1], b"stbl")
        stbl[1] = _stbl(stbl[1], ech, base, co64)
        dt = dm * ts // (_echelle(mdhd[1]) or 1)
        tkhd = _fils(t, b"tkhd")
        tkhd[1] = _duree(tkhd[1], dt, b"tkhd")
        total = max(total, dt)
        out.append([b"trak", t])
    tete = [[b"mvhd", _duree(mvhd[1], total, b"mvhd")]]
    return tete + out + [c for c in moov if c[0] not in (b"mvhd", b"trak", b"mvex")]


def _gestionnaire(trak):
    h = _chemin(trak[1], b"mdia", b"hdlr")
    return bytes(h[8:12]) if h and len(h) >= 12 else b""


def _cherche_boite(d, typ, debut=0):
    """Boîte « typ » plausible hors de sa place (en-têtes voisins abîmés)."""
    n, q = len(d), debut
    while True:
        q = d.find(typ, q)
        if q < 4:
            if q < 0:
                return None
            q += 1
            continue
        e = _boite(d, q - 4, n)
        if e and e[0] == typ and (typ != b"moov" or d.find(b"mvhd", q, q + 16) >= 0):
            return q - 4, e[1], e[2]
        q += 1


def _nal(d, p, fin, ls, hevc):
    """Taille totale de l'unité NAL en p (préfixe compris), ou 0 si elle n'est pas plausible."""
    if p + ls + 3 > fin:
        return 0
    ln = int.from_bytes(d[p:p + ls], "big")
    if ln < 2 or p + ls + ln > fin:
        return 0
    h = d[p + ls]
    if h & 0x80:
        return 0
    if hevc:
        t = (h >> 1) & 0x3F
        if t > 40 or (h & 1) or (d[p + ls + 1] >> 3) or not d[p + ls + 1] & 7:
            return 0
    elif not 1 <= h & 0x1F <= 12:
        return 0
    return ls + ln


def _codec(trak):
    """(taille des préfixes NAL, H.265 ?) d'une piste vidéo H.264 / H.265, sinon None."""
    stsd = _chemin(trak[1], b"mdia", b"minf", b"stbl", b"stsd")
    if _gestionnaire(trak) != b"vide" or not stsd or bytes(stsd[12:16]) not in (b"avc1", b"avc3", b"hvc1", b"hev1"):
        return None
    hevc = bytes(stsd[12:16]) in (b"hvc1", b"hev1")
    i = stsd.find(b"hvcC" if hevc else b"avcC")
    return ((stsd[i + 4 + (21 if hevc else 4)] & 3) + 1 if i >= 0 and i + 26 < len(stsd) else 4), hevc


def _decalage(d, lues, rayon=1 << 20):
    """Décalage entre l'index et les données réelles (octets ajoutés ou perdus avant le mdat), vérifié sur
    les premières images vidéo : leurs unités NAL doivent remplir exactement chaque image."""
    for trak, ech in lues:
        c = _codec(trak)
        if c is None or not ech:
            continue
        n, test = len(d), ech[:6]

        def pave(delta):
            for off, taille, _, _, _ in test:
                p, fin = off + delta, off + delta + taille
                if p < 0 or fin > n:
                    return False
                while p < fin:
                    t = _nal(d, p, fin, c[0], c[1])
                    if not t:
                        return False
                    p += t
            return True
        if pave(0):
            return 0
        for k in range(1, rayon):
            for delta in (k, -k):
                if pave(delta):
                    return delta
        return 0
    return 0


def _debut_image(d, p, hevc):
    """Vrai si l'unité NAL en p ouvre une image : première tranche, en-tête de tranche cohérent."""
    h = d[p]
    if hevc:
        t = (h >> 1) & 0x3F
        return t < 32 and (t <= 9 or 16 <= t <= 21) and bool(d[p + 2] & 0x80)
    t = h & 0x1F
    if t not in (1, 5) or (t == 5 and not h & 0x60) or not d[p + 1] & 0x80:
        return False
    bits = ((d[p + 1] << 16) | (d[p + 2] << 8) | d[p + 3]) & 0x7FFFFF   # après first_mb_in_slice = 0
    z = 0
    while z < 4 and not bits & (1 << (22 - z)):
        z += 1
    if z > 3:
        return False
    typ = (1 << z) - 1 + ((bits >> (22 - 2 * z)) & ((1 << z) - 1))   # slice_type, ue(v)
    return typ <= 9 and (t != 5 or typ in (2, 4, 7, 9))


def _video_brute(d, a, b, ls, hevc, rep):
    """Découpe les données vidéo H.264 / H.265 en images (échantillons), en sautant ce qui n'est pas de la vidéo."""
    ech, cur, p, saute = [], None, a, 0
    while p < b:
        t = _nal(d, p, b, ls, hevc)
        if not t:
            q = p + 1
            while q < b:                        # reprise : une unité suivie d'une autre, ou un début d'image sûr
                t1 = _nal(d, q, b, ls, hevc)
                if t1 and (q + t1 == b or _nal(d, q + t1, b, ls, hevc) or _debut_image(d, q + ls, hevc)):
                    break
                q += 1
            saute += q - p
            p = q
            continue
        h = d[p + ls]
        typ = (h >> 1) & 0x3F if hevc else h & 0x1F
        vcl = typ < 32 if hevc else 1 <= typ <= 5
        prem = bool(d[p + ls + (2 if hevc else 1)] & 0x80) if vcl else False
        idr = 16 <= typ <= 21 if hevc else typ == 5
        debut_au = (typ in (32, 33, 34, 35, 39) or 41 <= typ <= 44) if hevc else typ in (6, 7, 8, 9, 14, 15)
        if cur is None or p != cur[1] or (cur[3] and ((vcl and prem) or debut_au)):
            if cur is not None and cur[3]:
                ech.append(cur)
            cur = [p, p + t, idr, vcl]
        else:
            cur[1] = p + t
            cur[2] = cur[2] or idr
            cur[3] = cur[3] or vcl
        p += t
    if cur is not None and cur[3]:
        ech.append(cur)
    if saute:
        rep.lost("%s de données non vidéo ou illisibles ignoré(s) (le son, s'il y en avait)" % _taille(saute))
    return ech


def _mp4_reference(r):
    top = _haut(r)[0]
    m = [x for x in top if x[0] == b"moov"]
    if not m:
        raise Echec("La vidéo de référence n'a pas d'index (moov) lisible.")
    p, h, t = m[0][1:]
    try:
        moov = _arbre(r, p + h, p + t)
    except ValueError:
        raise Echec("La vidéo de référence est elle-même abîmée.")
    ftyp = [bytes(r[x[1]:x[1] + x[3]]) for x in top if x[0] == b"ftyp"]
    return moov, (ftyp[0] if ftyp else b"")


def _haut(d):
    """Boîtes de premier niveau [type, début, en-tête, taille] et position où la lecture s'est arrêtée."""
    n, p, out = len(d), 0, []
    while p + 8 <= n:
        e = _boite(d, p, n)
        if not e or e[0] not in _HAUT:
            break
        out.append([e[0], p, e[1], e[2]])
        p += e[2]
    return out, p


def _mp4(d, rep, ref):
    n = len(d)
    top, arret = _haut(d)
    if arret < n and not (top and top[-1][1] + top[-1][3] > n):
        rep.fix("Zone abîmée après %s ignorée" % _taille(arret) if arret else "Début du fichier abîmé ignoré")
    ftyp = [bytes(d[x[1]:x[1] + x[3]]) for x in top if x[0] == b"ftyp" and x[1] + x[3] <= n]
    ftyp = ftyp[0] if ftyp else b""
    mo = [x[1:] for x in top if x[0] == b"moov"]
    mo = mo[0] if mo else None
    deplace = False
    if mo is None:
        mo = _cherche_boite(d, b"moov")
        deplace = mo is not None
    md = [x[1:] for x in top if x[0] == b"mdat"]
    md = md[0] if md else _cherche_boite(d, b"mdat")
    moov = None
    if mo is not None and mo[0] + mo[2] <= n:
        try:
            moov = _arbre(d, mo[0] + mo[1], mo[0] + mo[2])
            if _fils(moov, b"mvhd") is None or _fils(moov, b"mvex") is not None:
                moov = None
        except ValueError:
            moov = None
    if md is not None:
        a, b = md[0] + md[1], md[0] + md[2]
        if b > n:
            rep.fix("Taille des données (mdat) corrigée : le fichier est coupé")
            b = n
    else:
        a, b = (len(ftyp) if ftyp else 0), n
        if mo is not None and mo[0] >= a:
            b = mo[0]
        rep.fix("En-tête des données (mdat) reconstruit")
    if moov is not None:
        pistes, retirees, coupes, lues = [], 0, 0, []
        for trak in [c for c in moov if c[0] == b"trak"]:
            try:
                lues.append((trak, _echantillons(_chemin(trak[1], b"mdia", b"minf", b"stbl"))))
            except (ValueError, struct.error, TypeError, IndexError):
                rep.lost("Une piste illisible a été retirée")
        delta = _decalage(d, lues)
        if delta:
            rep.fix("Données décalées de %d octet(s) par rapport à l'index : décalage corrigé" % delta)
        for trak, ech in lues:
            ech = [[e[0] + delta] + e[1:] for e in ech]
            bons = [[e[0] - a] + e[1:] for e in ech if a <= e[0] and e[0] + e[1] <= b]
            coupes += len(ech) - len(bons)
            if bons:
                pistes.append((trak, bons))
            else:
                retirees += 1
        if not pistes:
            raise Echec("Aucune image de la vidéo n'est lisible.")
        if coupes:
            rep.lost("%d image(s) ou extrait(s) audio au-delà de la coupure perdu(s)" % coupes)
        if retirees:
            rep.lost("%d piste(s) sans données retirée(s)" % retirees)
        if deplace:
            rep.fix("Index de la vidéo (moov) retrouvé hors de sa place et remis en tête")
        if not (rep.corrige or rep.perdu):
            return None
        return _mp4_sortie(d, ftyp, moov, pistes, a, b, rep)
    # index absent : reconstruction à partir d'une vidéo saine du même appareil
    if ref is None:
        raise Echec("L'index de la vidéo (moov) a disparu : indiquez comme référence une vidéo saine filmée avec "
                    "le même appareil et les mêmes réglages.")
    rmoov, rftyp = _mp4_reference(ref)
    vid = [(t, _codec(t)) for t in rmoov if t[0] == b"trak" and _codec(t)]
    if not vid:
        raise Echec("Codec de la vidéo de référence non pris en charge (H.264 ou H.265 seulement).")
    trak, (ls, hevc) = vid[0]
    ref_ech = _echantillons(_chemin(trak[1], b"mdia", b"minf", b"stbl"))
    duree = ref_ech[0][2] if ref_ech else 1
    brut = _video_brute(d, a, b, ls, hevc, rep)
    if not brut:
        raise Echec("Aucune image vidéo reconnue dans le fichier (codec ou réglages différents de la référence ?).")
    ech = [[s - a, e - s, duree, bool(sy), 0] for s, e, sy, _ in brut]
    autres = [c for c in rmoov if c[0] == b"trak" and c is not trak]
    moov = [c for c in rmoov if c[0] != b"trak"] + [trak]
    rep.fix("Index de la vidéo (moov) reconstruit à partir de la vidéo de référence : %d image(s)" % len(ech))
    if autres:
        rep.lost("Le son n'a pas pu être reconstruit (piste audio de la référence non utilisée)")
    if any(e[4] for e in ref_ech[:200]):
        rep.lost("Ordre d'affichage approximatif : quelques saccades possibles")
    return _mp4_sortie(d, ftyp or rftyp, moov, [(trak, ech)], a, b, rep)


def _mp4_sortie(d, ftyp, moov, pistes, a, b, rep):
    long = b - a
    co64 = long + (1 << 26) > 0xFFFFFFFF
    taille_moov = len(_ser([[b"moov", _moov(moov, pistes, 0, co64)]]))
    tete_mdat = struct.pack(">I4s", 8 + long, b"mdat") if long + 8 <= 0xFFFFFFFF else \
        struct.pack(">I4sQ", 1, b"mdat", long + 16)
    base = len(ftyp) + taille_moov + len(tete_mdat)
    if not ftyp:
        rep.fix("En-tête du fichier (ftyp) ajouté")
        ftyp = struct.pack(">I4s4sI4s4s", 24, b"ftyp", b"isom", 512, b"isom", b"mp42")
        base += len(ftyp)
    nouveau = _ser([[b"moov", _moov(moov, pistes, base, co64)]])
    rep.fix("Fichier réorganisé : index en tête, lecture immédiate")
    return [ftyp, nouveau, tete_mdat, (a, b)]


# ---------------------------------------------------------------- ZIP, Office, OpenDocument
_PRINCIPAL = {"word/document.xml": ".docx", "xl/workbook.xml": ".xlsx", "ppt/presentation.xml": ".pptx"}
_ODF = {"text": ".odt", "spreadsheet": ".ods", "presentation": ".odp", "graphics": ".odg"}


def _zip_sain(chemin, budget):
    try:
        with zipfile.ZipFile(chemin) as z:
            infos = z.infolist()
            if sum(info.file_size for info in infos) > budget:
                raise Echec("Archive trop volumineuse pour la validation de réparation.")
            for info in infos:
                with z.open(info) as entree:
                    while True:
                        bloc = entree.read(min(65536, budget + 1))
                        if not bloc:
                            break
                        budget -= len(bloc)
                        if budget < 0:
                            raise Echec("Archive trop volumineuse pour la validation de réparation.")
            return bool(infos)
    except Echec:
        raise
    except Exception:
        return False


def _zip_entree(d, p, rep):
    """Contenu vérifié de l'entrée locale en p : (nom, date, données, fin) ou (nom, None, None, suivant)."""
    n = len(d)
    if p + 30 > n:
        return None, None, None, n
    _, _, fl, meth, heure, date, crc, cs, us, nl, xl = struct.unpack_from("<4sHHHHHIIIHH", d, p)
    if p + 30 + nl + xl > n or nl == 0:
        return None, None, None, p + 4
    nom = bytes(d[p + 30:p + 30 + nl]).decode("utf-8" if fl & 0x800 else "cp437", "replace").replace("\\", "/")
    ex, q = bytes(d[p + 30 + nl:p + 30 + nl + xl]), 0
    while q + 4 <= len(ex):                         # Zip64 : tailles réelles dans le champ 0x0001
        hid, hl = struct.unpack_from("<HH", ex, q)
        if hid == 1:
            k = q + 4
            if us == 0xFFFFFFFF and k + 8 <= q + 4 + hl:
                us = struct.unpack_from("<Q", ex, k)[0]
                k += 8
            if cs == 0xFFFFFFFF and k + 8 <= q + 4 + hl:
                cs = struct.unpack_from("<Q", ex, k)[0]
        q += 4 + hl
    ds = p + 30 + nl + xl
    dt = ((date >> 9) + 1980, (date >> 5) & 15 or 1, date & 31 or 1, heure >> 11, (heure >> 5) & 63, (heure & 31) * 2)
    dt = dt if 1 <= dt[1] <= 12 and dt[3] < 24 and dt[4] < 60 and dt[5] < 60 else (1980, 1, 1, 0, 0, 0)
    if fl & 1:
        rep.lost("%s : chiffré, non vérifiable, ignoré" % nom)
        return nom, None, None, p + 4
    if meth not in (0, 8):
        rep.lost("%s : méthode de compression non prise en charge" % nom)
        return nom, None, None, p + 4
    try:
        if fl & 8 or (meth == 8 and cs == 0 and us == 0):
            if meth == 8:
                o, f = zlib.decompressobj(-15), ds
                morceaux = []
                while not o.eof and f < n:
                    bloc = d[f:f + (1 << 20)]
                    morceaux.append(rep.decompresser(o, bloc))
                    f += len(bloc)
                if not o.eof:
                    raise zlib.error("coupé")
                data = b"".join(morceaux)
                fin = f - len(o.unused_data)
            else:
                fin = d.find(b"PK\x07\x08", ds)
                if fin < 0:
                    raise zlib.error("fin introuvable")
                rep.compter(fin - ds)
                data = bytes(d[ds:fin])
            if d[fin:fin + 4] == b"PK\x07\x08":
                fin += 4
            if fin + 4 <= n:
                crc = _u32le(d, fin)
            fin += 12
        else:
            fin = ds + cs
            if fin > n:
                raise zlib.error("coupé")
            if meth == 8:
                flux = zlib.decompressobj(-15)
                with memoryview(d)[ds:fin] as compresse:
                    data = rep.decompresser(flux, compresse)
                if not flux.eof:
                    raise zlib.error("coupé")
            else:
                rep.compter(fin - ds)
                data = bytes(d[ds:fin])
        if zlib.crc32(data) & 0xFFFFFFFF != crc:
            raise zlib.error("crc")
    except zlib.error:
        rep.lost("%s : abîmé, non récupérable" % nom)
        return nom, None, None, p + 4
    return nom, dt, data, fin


def _u32le(d, p):
    return struct.unpack_from("<I", d, p)[0]


def _zip(d, rep):
    entrees, vus, p = [], set(), 0
    while True:
        p = d.find(b"PK\x03\x04", p)
        if p < 0:
            break
        nom, dt, data, suivant = _zip_entree(d, p, rep)
        if data is not None and nom not in vus:
            vus.add(nom)
            entrees.append((nom, dt, data))
        p = max(suivant, p + 4)
    if not entrees:
        raise Echec("Aucun fichier interne lisible dans l'archive.")
    noms = [e[0] for e in entrees]
    ext = ""
    for k, v in _PRINCIPAL.items():
        if k in noms:
            ext = v
    mime = dict((e[0], e[2]) for e in entrees).get("mimetype", b"").decode("ascii", "replace")
    if mime.startswith("application/vnd.oasis.opendocument."):
        ext = _ODF.get(mime.rsplit(".", 1)[-1], ".odt")
    elif mime == "application/epub+zip":
        ext = ".epub"
    if "[Content_Types].xml" in noms and not ext:
        rep.lost("La partie principale du document Office a disparu : il ne s'ouvrira probablement pas")
    if mime.startswith("application/vnd.oasis.opendocument.") and "content.xml" not in noms:
        rep.lost("Le contenu du document (content.xml) a disparu : il ne s'ouvrira probablement pas")
    rep.fix("%d fichier(s) interne(s) récupéré(s), répertoire central reconstruit" % len(entrees))
    entrees.sort(key=lambda e: (e[0] != "mimetype", e[0] != "[Content_Types].xml"))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for nom, dt, data in entrees:
            zi = zipfile.ZipInfo(nom, dt)
            zi.compress_type = zipfile.ZIP_STORED if nom == "mimetype" else zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            z.writestr(zi, data)
    return [buf.getvalue()], ext


# ---------------------------------------------------------------- PDF
_OBJ = re.compile(rb"(?<![0-9])(\d{1,10})[ \t\r\n\f\x00]+(\d{1,5})[ \t\r\n\f\x00]+obj\b")
_LEN = re.compile(rb"/Length[ \t\r\n]+(\d+)(?:[ \t\r\n]+(\d+)[ \t\r\n]+R)?")


def _pdf_xref_ok(d):
    n = len(d)
    s = d.rfind(b"startxref", max(0, n - 2048))
    m = re.match(rb"startxref\s+(\d+)", d[s:s + 40]) if s >= 0 else None
    if not m or d.find(b"%%EOF", s) < 0:
        return False
    off = int(m.group(1))
    if off >= n:
        return False
    if d[off:off + 4] != b"xref":
        o = _OBJ.match(d, off)
        return bool(o) and b"/XRef" in d[off:off + 2048]
    p = off + 4
    for _ in range(100000):
        m = re.match(rb"\s*(\d+)\s+(\d+)\s*\r?\n?", d[p:p + 64])
        if not m:
            return d[p:p + 64].lstrip().startswith(b"trailer")
        prem, nb = int(m.group(1)), int(m.group(2))
        p += m.end()
        for k in range(nb):
            e = bytes(d[p + 20 * k:p + 20 * k + 20])
            if len(e) < 18:
                return False
            if e[17:18] == b"n":
                o = _OBJ.match(d, int(e[:10]))
                if not o or int(o.group(1)) != prem + k:
                    return False
        p += 20 * nb
    return False


def _pdf_objet(d, a, b, rep, objs):
    """Objet entre a et b (après « endobj » compris), longueur de flux corrigée si besoin."""
    x = bytes(d[a:b])
    s = x.find(b"stream")
    if s < 0 or x[s - 3:s] == b"end":
        return x
    ds = s + 6 + (2 if x[s + 6:s + 8] == b"\r\n" else 1 if x[s + 6:s + 7] in (b"\n", b"\r") else 0)
    es = x.rfind(b"endstream")
    if es < ds:
        return x
    fin = es - (2 if x[es - 2:es] == b"\r\n" else 1 if x[es - 1:es] in (b"\n", b"\r") else 0)
    reel = fin - ds
    m = _LEN.search(x, 0, s)
    val = None
    if m and m.group(2) is None:
        val = int(m.group(1))
    elif m:
        r = objs.get(int(m.group(1)))
        v = re.search(rb"obj\s*(\d+)\s*endobj", bytes(d[r[1]:r[2]])) if r else None
        val = int(v.group(1)) if v else None
    if m and val != reel:
        rep.fix("Longueur de flux corrigée")
        x = x[:m.start()] + b"/Length %d" % reel + x[m.end():]
    return x


def _pdf_objstm(contenu, n_reg, rep):
    """Objets rangés dans un flux d'objets (/ObjStm, FlateDecode) : {numéro: octets}."""
    if b"/ObjStm" not in contenu[:contenu.find(b"stream")]:
        return {}
    dico = contenu[:contenu.find(b"stream")]
    if b"/DecodeParms" in dico or (b"/Filter" in dico and b"/FlateDecode" not in dico):
        return {}
    m1, m2 = re.search(rb"/N\s+(\d+)", dico), re.search(rb"/First\s+(\d+)", dico)
    s, e = contenu.find(b"stream") + 6, contenu.rfind(b"endstream")
    brut = contenu[s:e].lstrip(b"\r\n") if s < e else b""
    try:
        brut = rep.decompresser(zlib.decompressobj(), brut) if b"/FlateDecode" in dico else brut
    except zlib.error:
        return {}
    if not (m1 and m2):
        return {}
    prem, nb = int(m2.group(1)), int(m1.group(1))
    nums = [int(v) for v in brut[:prem].split()]
    paires = list(zip(nums[0::2], nums[1::2]))[:nb]
    out = {}
    for i, (num, off) in enumerate(paires):
        fin = paires[i + 1][1] if i + 1 < len(paires) else len(brut) - prem
        if num not in n_reg:
            out[num] = brut[prem + off:prem + fin].strip()
    return out


def _pdf(d, rep):
    n = len(d)
    objs, abimes = {}, 0
    trouves = list(_OBJ.finditer(d))
    for i, m in enumerate(trouves):
        borne = trouves[i + 1].start() if i + 1 < len(trouves) else n
        e = d.find(b"endobj", m.end(), borne)
        num, gen = int(m.group(1)), int(m.group(2))
        if e < 0:
            abimes += 1
            continue
        objs[num] = (gen, m.start(), e + 6)             # le dernier l'emporte (mises à jour incrémentales)
    if not objs:
        raise Echec("Aucun objet PDF lisible dans le fichier.")
    if abimes:
        rep.lost("%d objet(s) coupé(s) ou abîmé(s) retiré(s) (une page ou une image peut manquer)" % abimes)
    tete = re.search(rb"%PDF-(\d\.\d)", d[:1024])
    if not tete:
        rep.fix("En-tête %PDF ajouté")
    corps = {}
    for num, (gen, a, b) in objs.items():
        x = _pdf_objet(d, a, b, rep, objs)
        if b"/XRef" in x[:x.find(b"stream")] and b"/Type" in x:
            continue                                     # ancienne table en flux : remplacée par la nouvelle
        corps[num] = (gen, x)
    extraits = {}
    for gen, x in list(corps.values()):
        extraits.update(_pdf_objstm(x, corps, rep))
    for num, x in extraits.items():
        corps[num] = (0, b"%d 0 obj\n" % num + x + b"\nendobj")
    if extraits:
        rep.fix("%d objet(s) compressé(s) sorti(s) de leurs flux" % len(extraits))
    racine = None
    for m in re.finditer(rb"/Root\s+(\d+)\s+(\d+)\s+R", d):
        if int(m.group(1)) in corps:
            racine = int(m.group(1))
    if racine is None:
        for num, (gen, x) in sorted(corps.items()):
            if re.search(rb"/Type\s*/Catalog\b", x):
                racine = num
        if racine is None:
            raise Echec("Le catalogue du PDF (liste des pages) a disparu : document irrécupérable.")
        rep.fix("Catalogue du document retrouvé")
    extra = b""
    for cle in (rb"/Info\s+(\d+)\s+\d+\s+R", rb"/Encrypt\s+(\d+)\s+\d+\s+R"):
        ms = [m for m in re.finditer(cle, d) if int(m.group(1)) in corps]
        if ms:
            extra += b" " + ms[-1].group(0)
        elif cle.startswith(b"/Info"):                  # fin coupée : les propriétés du document se retrouvent
            info = [k for k, (g, x) in sorted(corps.items()) if re.search(rb"/(Producer|Creator|Author)\b", x)
                    and not re.search(rb"/Type\b|stream", x)]
            if info:
                extra += b" /Info %d %d R" % (info[-1], corps[info[-1]][0])
    ids = list(re.finditer(rb"/ID\s*\[\s*<[0-9A-Fa-f]*>\s*<[0-9A-Fa-f]*>\s*\]", d))
    if ids:
        extra += b" " + ids[-1].group(0)
    if not rep.corrige and not rep.perdu and _pdf_xref_ok(d):
        return None
    out = [b"%PDF-" + (tete.group(1) if tete else b"1.7") + b"\n%\xe2\xe3\xcf\xd3\n"]
    pos, offs = len(out[0]), {}
    for num in sorted(corps):
        gen, x = corps[num]
        offs[num] = (pos, gen)
        out.append(x + b"\n")
        pos += len(x) + 1
    taille = max(offs) + 1
    xref = [b"xref\n0 %d\n" % taille, b"0000000000 65535 f \n"]
    for i in range(1, taille):
        xref.append(b"%010d %05d n \n" % offs[i] if i in offs else b"0000000000 00000 f \n")
    out += xref + [b"trailer\n<< /Size %d /Root %d %d R%s >>\nstartxref\n%d\n%%%%EOF\n"
                   % (taille, racine, corps[racine][0], extra, pos)]
    rep.fix("Table des objets (xref) et fin de fichier reconstruites (%d objets)" % len(corps))
    return out


# ---------------------------------------------------------------- orchestration
def _taille(n):
    for u in ("octets", "Ko", "Mo", "Go"):
        if n < 1024 or u == "Go":
            return ("%d %s" % (n, u)) if u == "octets" else ("%.1f %s" % (n, u))
        n /= 1024.0
    return ""


def _nettoie(v):
    return (v or "").strip().strip('"').strip()


def _sortie(chemin, dossier, ext):
    base = os.path.splitext(os.path.basename(chemin))[0]
    base = re.sub(r"_(partiel|reconstruit)$", "", base) + "_repare"
    cible = os.path.join(dossier, base + ext)
    i = 2
    while os.path.exists(cible) or os.path.exists(os.path.splitext(cible)[0] + "_rapport.txt"):
        cible = os.path.join(dossier, "%s_%d%s" % (base, i, ext))
        i += 1
    return cible


def _ecrire(cible, d, parts):
    with open(cible, "xb") as f:
        try:
            for x in parts:
                if isinstance(x, tuple):
                    for i in range(x[0], x[1], BLOC):
                        f.write(d[i:min(x[1], i + BLOC)])
                else:
                    f.write(x)
            f.flush()
        except BaseException:
            f.close()
            os.remove(cible)
            raise


def _meme(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def reparer(fichier, reference="", dossier="", ecrire=True):
    """Répare une COPIE de `fichier`. Renvoie {ok, message, lignes, sortie, rapport, format}."""
    fichier, reference, dossier = _nettoie(fichier), _nettoie(reference), _nettoie(dossier)
    if not fichier or not os.path.isfile(fichier):
        return {"ok": False, "message": "Fichier introuvable : indiquez le chemin complet du fichier abîmé."}
    if reference and not os.path.isfile(reference):
        return {"ok": False, "message": "Fichier de référence introuvable."}
    if reference and _meme(reference, fichier):
        return {"ok": False, "message": "La référence doit être un AUTRE fichier, sain, du même appareil."}
    dossier = dossier or os.path.dirname(os.path.abspath(fichier))
    if not os.path.isdir(dossier):
        return {"ok": False, "message": "Dossier de destination introuvable."}
    rep = Rapport()
    try:
        with _Fichier(fichier) as d:
            fam = detecter(d, fichier)
            if fam is None:
                return {"ok": False, "message": "Format non pris en charge : JPEG, PNG, MP4/MOV, ZIP, Office, "
                                                "OpenDocument et PDF seulement."}
            ext = os.path.splitext(fichier)[1].lower()
            ext = ext if ext in EXTS[fam] else EXTS[fam][0]
            if fam == "zip" and _zip_sain(fichier, rep.budget):
                parts = None
            elif fam in ("jpeg", "png", "mp4") and reference:
                with _Fichier(reference) as r:
                    parts = {"jpeg": _jpeg, "png": _png, "mp4": _mp4}[fam](d, rep, r)
            elif fam in ("jpeg", "png", "mp4"):
                parts = {"jpeg": _jpeg, "png": _png, "mp4": _mp4}[fam](d, rep, None)
            elif fam == "zip":
                parts, e2 = _zip(d, rep)
                ext = e2 if e2 and ext[:4] != e2[:4] else ext
            else:
                parts = _pdf(d, rep)
            if parts is not None and not rep.corrige and not rep.perdu:
                parts = None
            if parts is None:
                return {"ok": True, "format": NOMS[fam], "sortie": "", "rapport": "",
                        "message": "%s : aucun dommage détecté, rien à réparer." % NOMS[fam], "lignes": []}
            lignes = ["Corrigé : " + x for x in rep.corrige] + ["Perdu : " + x for x in rep.perdu]
            if not ecrire:
                return {"ok": True, "format": NOMS[fam], "sortie": "", "rapport": "", "lignes": lignes,
                        "message": "%s abîmé : réparation possible sur une copie (rien n'a été écrit)." % NOMS[fam]}
            cible = _sortie(fichier, dossier, ext)
            if _meme(cible, fichier):                # ne peut pas arriver : garde-fou
                return {"ok": False, "message": "Refus : la copie écraserait l'original."}
            _ecrire(cible, d, parts)
    except Echec as e:
        return {"ok": False, "message": str(e), "lignes": ["Perdu : " + x for x in rep.perdu]}
    except (OSError, ValueError, struct.error, IndexError, MemoryError, zlib.error) as e:
        return {"ok": False, "message": "Réparation impossible : %s" % e}
    rapport = os.path.splitext(cible)[0] + "_rapport.txt"
    texte = ["Mosaïk — rapport de réparation", "",
             "Fichier abîmé : " + fichier, "Référence : " + (reference or "aucune"), "Copie réparée : " + cible,
             "Format : " + NOMS[fam], "Date : " + time.strftime("%Y-%m-%d %H:%M:%S"), "", "Corrigé :"]
    texte += [" - " + x for x in rep.corrige] or [" - rien"]
    texte += ["", "Perdu ou non récupérable :"] + ([" - " + x for x in rep.perdu] or [" - rien"])
    texte += ["", "Le fichier d'origine n'a pas été modifié."]
    try:
        with open(rapport, "x", encoding="utf-8") as f:
            f.write("\n".join(texte) + "\n")
    except OSError:
        rapport = ""
    return {"ok": True, "format": NOMS[fam], "sortie": cible, "rapport": rapport,
            "message": "Copie réparée : %s" % cible,
            "lignes": lignes + (["Rapport : " + rapport] if rapport else [])}


def action(nom, v):
    v = v or {}
    if nom not in ("analyser", "reparer"):
        return {"ok": False, "message": "Action inconnue."}
    return reparer(v.get("fichier"), v.get("reference"), v.get("dossier"), ecrire=nom == "reparer")
