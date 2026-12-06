# -*- coding: utf-8 -*-
"""Propriétés d'un disque ou d'un volume, en LECTURE SEULE : géométrie (secteurs, clusters), table de partitions,
position de la MFT et de sa copie, taille des enregistrements, numéro de série, état du journal… selon le système
de fichiers reconnu. Réutilise turbo.partitions, turbo.fs_detect et turbo.fs_undelete (aucune écriture).

    proprietes(lecteur) -> {"disque": [(libellé, valeur)…], "volumes": [{"titre", "lignes"}…], "problemes": […]}

`lecteur` : tout objet read(offset, n) / size (Source de Mosaïk, image…). Ne lève jamais d'exception pour un
volume abîmé : la ligne concernée indique ce qui n'a pas pu être lu.
"""
import datetime
import struct

from . import fs_detect, partitions

MAX_VOLUMES = 64


def _u(fmt, b, off):
    return struct.unpack_from(fmt, b, off)[0] if len(b) >= off + struct.calcsize(fmt) else 0


def _taille(n):
    n = float(n or 0)
    for u in ("octets", "Ko", "Mo", "Go", "To"):
        if n < 1024 or u == "To":
            return ("%d %s" % (n, u)) if u == "octets" else ("%.2f %s" % (n, u)).replace(".", ",")
        n /= 1024.0


def _pos(octets, secteur=512):
    return "octet %d (secteur %d)" % (octets, octets // secteur)


def _date(ts):
    if not ts:
        return "jamais"
    try:
        return datetime.datetime.utcfromtimestamp(ts).strftime("%d/%m/%Y %H:%M UTC")
    except (ValueError, OverflowError, OSError):
        return "invalide"


def _ntfs(r, off):
    from .fs_undelete import NtfsVolume
    b = r.read(off, 512)
    lignes = []
    bps = _u("<H", b, 11)
    spc = b[13] if b[13] < 0x80 else 1 << (256 - b[13])
    lignes += [("Octets par secteur", bps), ("Secteurs par cluster", spc), ("Taille des clusters", _taille(bps * spc)),
               ("Secteurs du volume", _u("<Q", b, 0x28)), ("Numéro de série", "%016X" % _u("<Q", b, 0x48))]
    crec, cidx = _u("<b", b, 0x40), _u("<b", b, 0x44)
    cs = bps * spc
    lignes.append(("Enregistrements MFT", _taille((1 << -crec) if crec < 0 else crec * cs)))
    lignes.append(("Blocs d'index", _taille((1 << -cidx) if cidx < 0 else cidx * cs)))
    mft, mirr = _u("<Q", b, 0x30), _u("<Q", b, 0x38)
    lignes.append(("Position de la MFT", "cluster %d — %s" % (mft, _pos(off + mft * cs))))
    lignes.append(("Copie de la MFT ($MFTMirr)", "cluster %d — %s" % (mirr, _pos(off + mirr * cs))))
    try:
        vol = NtfsVolume(r, off)
    except (ValueError, OSError, struct.error, IndexError) as e:
        lignes.append(("MFT", "illisible (%s)" % e))
        return lignes
    lignes.append(("Taille de la MFT", _taille(vol.mft_size)))
    lignes.append(("Fragments de la MFT", len(vol.mft_runs)))
    rec = vol.record(3)
    a = vol.attrs(rec) if rec else {}
    nom = a.get((0x60, ""))
    if nom and nom.get("value") is not None:
        lignes.append(("Nom du volume", nom["value"].decode("utf-16-le", "replace") or "(sans nom)"))
    info = a.get((0x70, ""))
    if info and len(info.get("value") or b"") >= 12:
        v = info["value"]
        drap = _u("<H", v, 10)
        lignes.append(("Version NTFS", "%d.%d" % (v[8], v[9])))
        lignes.append(("État du journal", "à rejouer : volume marqué « sale » (arrêt brutal ou débranchement)"
                       if drap & 0x0001 else "propre (volume fermé correctement)"))
        if drap & 0x0020:
            lignes.append(("Vérification", "chkdsk demandé au prochain démarrage"))
    else:
        lignes.append(("État du journal", "inconnu ($Volume illisible)"))
    rec2 = vol.record(2)
    lf = vol.attrs(rec2).get((0x80, "")) if rec2 else None
    if lf:
        lignes.append(("Journal ($LogFile)", _taille(lf.get("size"))))
    j = vol.journal()
    lignes.append(("Journal USN", "présent" if j is not None else "absent ou illisible"))
    return lignes


def _fat(r, off, cle):
    b = r.read(off, 512)
    bps, spc, res, nf = _u("<H", b, 11), b[13], _u("<H", b, 14), b[16]
    fat32 = cle == "fat32"
    tfat = (_u("<I", b, 36) if fat32 else _u("<H", b, 22)) or _u("<H", b, 22)
    lignes = [("Octets par secteur", bps), ("Secteurs par cluster", spc), ("Taille des clusters", _taille(bps * spc)),
              ("Secteurs réservés", res), ("Nombre de FAT", nf), ("Taille d'une FAT", "%d secteurs" % tfat),
              ("Position de la FAT 1", _pos(off + res * bps, bps)),
              ("Secteurs du volume", _u("<H", b, 19) or _u("<I", b, 32))]
    if nf >= 2:
        lignes.append(("Position de la FAT 2 (copie)", _pos(off + (res + tfat) * bps, bps)))
    if fat32:
        lignes += [("Cluster du dossier racine", _u("<I", b, 44)), ("Secteur FSInfo", _u("<H", b, 48)),
                   ("Copie du secteur de démarrage", "secteur %d" % _u("<H", b, 50)),
                   ("Numéro de série", "%08X" % _u("<I", b, 67))]
    else:
        lignes += [("Entrées du dossier racine", _u("<H", b, 17)), ("Numéro de série", "%08X" % _u("<I", b, 39))]
    f = r.read(off + res * bps, 8)
    if fat32 and len(f) >= 8:
        e = _u("<I", f, 4)
        lignes.append(("État", "à vérifier (non démonté proprement)" if not e & 0x08000000 else
                       "erreurs signalées" if not e & 0x04000000 else "propre"))
    elif cle == "fat16" and len(f) >= 4:
        e = _u("<H", f, 2)
        lignes.append(("État", "à vérifier (non démonté proprement)" if not e & 0x8000 else
                       "erreurs signalées" if not e & 0x4000 else "propre"))
    lignes.append(("Journal", "aucun (FAT n'a pas de journal)"))
    return lignes


def _exfat(r, off):
    b = r.read(off, 512)
    bps, spc = 1 << min(b[108], 12), 1 << min(b[109], 25)
    drap = _u("<H", b, 106)
    return [("Octets par secteur", bps), ("Secteurs par cluster", spc), ("Taille des clusters", _taille(bps * spc)),
            ("Secteurs du volume", _u("<Q", b, 72)), ("Position de la FAT", _pos(off + _u("<I", b, 80) * bps, bps)),
            ("Taille de la FAT", "%d secteurs" % _u("<I", b, 84)), ("Nombre de FAT", b[110]),
            ("Zone des clusters", _pos(off + _u("<I", b, 88) * bps, bps)), ("Nombre de clusters", _u("<I", b, 92)),
            ("Cluster du dossier racine", _u("<I", b, 96)), ("Numéro de série", "%08X" % _u("<I", b, 100)),
            ("Révision", "%d.%02d" % (b[105], b[104])), ("Occupation", "%d %%" % b[112] if b[112] <= 100 else "inconnue"),
            ("FAT active", 2 if drap & 1 else 1),
            ("État", "à vérifier (non démonté proprement)" if drap & 2 else "propre"),
            ("Défaut du support", "signalé" if drap & 4 else "aucun"), ("Journal", "aucun (exFAT n'a pas de journal)")]


def _ext(r, off):
    sb = r.read(off + 1024, 1024)
    bsz = 1024 << min(_u("<I", sb, 24), 6)
    compat, incompat = _u("<I", sb, 92), _u("<I", sb, 96)
    blocs = _u("<I", sb, 4) | ((_u("<I", sb, 0x150) << 32) if incompat & 0x80 else 0)
    etat = _u("<H", sb, 58)
    lignes = [("Taille des blocs", _taille(bsz)), ("Nombre de blocs", blocs), ("Blocs libres", _u("<I", sb, 12)),
              ("Inodes", _u("<I", sb, 0)), ("Taille des inodes", _u("<H", sb, 88) or 128),
              ("Blocs par groupe", _u("<I", sb, 32)), ("Inodes par groupe", _u("<I", sb, 40)),
              ("Premier bloc de données", _u("<I", sb, 20)), ("Superbloc", _pos(off + 1024)),
              ("État", "erreurs signalées" if etat & 2 else "propre" if etat & 1 else "non démonté proprement"),
              ("Dernier montage", _date(_u("<I", sb, 44))), ("Dernière écriture", _date(_u("<I", sb, 48))),
              ("Montages", "%d (vérification tous les %d)" % (_u("<H", sb, 52), _u("<h", sb, 54)))]
    if compat & 0x4:
        lignes.append(("Journal", "externe" if incompat & 0x8 else "inode %d" % _u("<I", sb, 224)))
        lignes.append(("État du journal", "à rejouer (needs_recovery)" if incompat & 0x4 else "propre"))
    else:
        lignes.append(("Journal", "aucun (ext2)"))
    return lignes


def _volume(r, p, ss):
    off, taille = p["start"], p["size"]
    titre = "Partition %s" % p["index"] if p["index"] else "Volume"
    lignes = [("Type", p.get("type") or "inconnu")]
    if p.get("name"):
        lignes.append(("Nom de la partition", p["name"]))
    lignes += [("Décalage de partition", _pos(off, ss)), ("Taille", "%s (%d secteurs)" % (_taille(taille), taille // ss))]
    if p.get("type_code"):
        lignes.append(("Code de type", p["type_code"]))
    d = fs_detect.detect(r, off, taille)
    lignes.append(("Système de fichiers", d.get("nom") or "non reconnu"))
    for k, lib in (("etiquette", "Étiquette"), ("uuid", "UUID"), ("version", "Version")):
        if d.get("details", {}).get(k) not in (None, ""):
            lignes.append((lib, str(d["details"][k])))
    cle = d.get("cle")
    try:
        if cle == "ntfs":
            lignes += _ntfs(r, off)
        elif cle in ("fat12", "fat16", "fat32"):
            lignes += _fat(r, off, cle)
        elif cle == "exfat":
            lignes += _exfat(r, off)
        elif cle in ("ext2", "ext3", "ext4"):
            lignes += _ext(r, off)
        elif cle and d.get("details", {}).get("serie"):
            lignes.append(("Numéro de série", d["details"]["serie"]))
    except (OSError, ValueError, struct.error, IndexError) as e:
        lignes.append(("Lecture", "interrompue (%s)" % e))
    return {"titre": "%s — %s" % (titre, d.get("nom") or p.get("type") or "?"), "lignes": lignes}


def proprietes(r):
    an = partitions.analyze(r)
    ss = an.get("sector_size") or 512
    disque = [("Taille", "%s (%d octets)" % (_taille(r.size), r.size)), ("Taille des secteurs", "%d octets" % ss),
              ("Nombre de secteurs", r.size // ss), ("Table de partitions", an["scheme"])]
    s0 = r.read(0, 512)
    if an["scheme"] == "MBR" or (an["scheme"] == "GPT" and len(s0) >= 512):
        disque.append(("Signature du disque (MBR)", "%08X" % _u("<I", s0, 440)))
    g = an.get("gpt") or an.get("gpt_backup")
    if an["scheme"] == "GPT" and g:
        disque += [("GUID du disque", g.get("disk_guid", "?")), ("En-tête GPT", "secteur %s" % g.get("lba")),
                   ("Copie de la GPT", "secteur %s" % g.get("alt")),
                   ("Zone utilisable", "secteurs %s à %s" % (g.get("first"), g.get("last")))]
    disque.append(("Partitions", len(an["partitions"])))
    vols = [_volume(r, p, ss) for p in an["partitions"][:MAX_VOLUMES]]
    return {"disque": [(a, str(b)) for a, b in disque],
            "volumes": [{"titre": v["titre"], "lignes": [(a, str(b)) for a, b in v["lignes"]]} for v in vols],
            "problemes": list(an["problems"]) + list(an["notes"])}
