# -*- coding: utf-8 -*-
"""Carveurs des mails et des sauvegardes : EML, MBOX, journal WAL de SQLite (messageries, historiques),
sauvegardes iPhone/iTunes (plist, Manifest.mbdb) et coffres KeePass (KDBX).

Méthodes de Carvers (classe assemblée dans carving/__init__.py) : chaque méthode
reçoit une position sur le disque et renvoie un Carved ou None."""

import re
import struct

from .fragments import Carved, fin_estimee
from .octets import u16be, u32be, u32le, looks_like_header

_BINAIRE = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1a\x1c-\x1f]")
_ENTETE = re.compile(rb"([A-Za-z][A-Za-z0-9-]{1,40}):[ \t]?(.*)")
_DEBUT_MAIL = re.compile(rb"(?<=\n)(?:Return-Path: |Received: |Delivered-To: |X-Mozilla-Status: |From: )")
_DEBUT_MBOX = re.compile(rb"From \S+ +[A-Z][a-z]{2} [A-Z][a-z]{2} [ \d]\d \d\d:\d\d(?::\d\d)?(?: [-+]\d{4}| [A-Z]{3,4})? ?(?:\d{4})?\r?\n")
_NOMS_MAIL = {b"from", b"to", b"date", b"subject", b"message-id", b"received", b"mime-version", b"return-path",
              b"delivered-to", b"content-type", b"x-mailer", b"reply-to", b"cc", b"in-reply-to", b"sender",
              b"x-mozilla-status", b"x-originating-ip", b"user-agent"}


class MessagerieCarvers:
    """Carveurs des mails et des sauvegardes"""

    # ── Texte : un mail se termine au premier octet binaire ou au mail suivant ──
    def _fin_texte(self, off, limit=256 * 1024 * 1024, coupe_aux_mails=True):
        """Fin d'un bloc de texte commençant en off : premier octet de contrôle (ou NUL), ou début
        d'un autre mail à une frontière de secteur, ou limite. Renvoie (fin, raison)."""
        s, p = self.src, off
        while p < off + limit:
            if self.stop and self.stop():
                return p, "arret"
            blk = s.read(p, 1024 * 1024)
            if not blk:
                return p, "fin"
            m = _BINAIRE.search(blk)
            fin = m.start() if m else len(blk)
            if coupe_aux_mails:
                for mm in _DEBUT_MAIL.finditer(blk, 0, fin):
                    if (p + mm.start()) % 512 == 0 and p + mm.start() > off:
                        return p + mm.start(), "suivant"
            if m:
                return p + fin, "binaire"
            if len(blk) < 1024 * 1024:
                return p + len(blk), "fin"
            p += len(blk)
        return p, "limite"

    @staticmethod
    def _entetes_ok(txt):
        """Le début de txt est-il un bloc d'en-têtes de mail plausible ? (au moins 4 champs dont « From »)"""
        fin = re.search(rb"\r?\n\r?\n", txt)
        if not fin or _BINAIRE.search(txt[:fin.start()]):
            return False
        names, last = [], None
        for line in txt[:fin.start()].splitlines():
            if line[:1] in (b" ", b"\t") and last is not None:
                continue
            m = _ENTETE.match(line)
            if not m:
                return False
            last = m.group(1).lower()
            names.append(last)
        known = [n for n in names if n in _NOMS_MAIL or n.startswith(b"x-")]
        return len(names) >= 4 and len(known) >= 3 and (b"from" in names or b"return-path" in names) \
            and bool({b"date", b"message-id", b"subject", b"received", b"to"} & set(names))

    def eml(self, off):
        head = self.src.read(off, 65536)
        if not head or not self._entetes_ok(head):
            return None
        end, why = self._fin_texte(off)
        if why == "arret" or end - off < 200:
            return None
        return Carved("eml", [(off, end - off)], "partiel" if why == "limite" else "complet",
                      "fin estimée d'après le texte (%s)" % {"binaire": "données non textuelles",
                                                              "suivant": "mail suivant", "fin": "fin du support",
                                                              "limite": "limite de taille"}.get(why, why))

    def mbox(self, off):
        head = self.src.read(off, 65536)
        m = _DEBUT_MBOX.match(head)
        if not m or not self._entetes_ok(head[m.end():]):
            return None
        end, why = self._fin_texte(off, coupe_aux_mails=False)
        if why == "arret" or end - off < 200:
            return None
        total = ""
        if end - off <= 64 * 1024 * 1024:
            total = "environ %d message(s), " % (len(re.findall(rb"\n\r?\nFrom \S+ ", self.src.read(off, end - off))) + 1)
        return Carved("mbox", [(off, end - off)], "partiel" if why == "limite" else "complet",
                      total + "fin estimée d'après le texte")

    # ── Journal WAL de SQLite : trames contrôlées par somme de contrôle ─────
    @staticmethod
    def _wal_somme(data, s0, s1, gros):
        w = struct.unpack((">" if gros else "<") + "%dI" % (len(data) // 4), data)
        for i in range(0, len(w) - 1, 2):
            s0 = (s0 + w[i] + s1) & 0xFFFFFFFF
            s1 = (s1 + w[i + 1] + s0) & 0xFFFFFFFF
        return s0, s1

    def sqlwal(self, off):
        s = self.src
        h = s.read(off, 32)
        if len(h) < 32 or h[:3] != b"\x37\x7f\x06" or h[3] not in (0x82, 0x83) or u32be(h, 4) != 3007000:
            return None
        ps = u32be(h, 8)
        if ps < 512 or ps > 65536 or ps & (ps - 1):
            return None
        gros = h[3] == 0x83
        s0, s1 = self._wal_somme(h[:24], 0, 0, gros)
        if (s0, s1) != (u32be(h, 24), u32be(h, 28)):
            return None
        salts, p, frames = h[16:24], off + 32, 0
        limit = off + 512 * 1024 * 1024
        while p < limit:
            if self.stop and self.stop():
                return None
            fh = s.read(p, 24)
            pg = s.read(p + 24, ps)
            if len(fh) < 24 or len(pg) < ps or fh[8:16] != salts or u32be(fh, 0) == 0:
                break
            c0, c1 = self._wal_somme(fh[:8], s0, s1, gros)
            c0, c1 = self._wal_somme(pg, c0, c1, gros)
            if (c0, c1) != (u32be(fh, 16), u32be(fh, 20)):
                break
            s0, s1, p, frames = c0, c1, p + 24 + ps, frames + 1
        if not frames:
            return Carved("wal", [(off, 32)], "partiel", "en-tête seul : aucune trame valide") if p == off + 32 else None
        return Carved("wal", [(off, p - off)], "complet", "%d page(s) récente(s) d'une base SQLite" % frames)

    # ── Sauvegardes iPhone / iTunes : plist et Manifest.mbdb ────────────────
    PLIST_BIN = re.compile(rb"\x00{5}\x00([\x01-\x04])([\x01-\x04])\x00{4}(.{4})\x00{4}(.{4})\x00{4}(.{4})", re.S)

    def _nature_plist(self, d):
        for marque, nom in ((b"BackupKeyBag", "Manifest.plist d'une sauvegarde iPhone/iTunes"),
                            (b"IsEncrypted", "Manifest.plist d'une sauvegarde iPhone/iTunes"),
                            (b"iTunes Version", "Info.plist d'une sauvegarde iPhone/iTunes"),
                            (b"Unique Identifier", "Info.plist d'une sauvegarde iPhone/iTunes"),
                            (b"SnapshotState", "Status.plist d'une sauvegarde iPhone/iTunes")):
            if marque in d:
                return nom
        return ""

    def ibackup(self, off):
        s = self.src
        h = s.read(off, 256)
        if h.startswith(b"bplist00"):
            return self._bplist(off)
        if h.startswith(b"mbdb\x05\x00"):
            return self._mbdb(off)
        if h.startswith(b"<?xml") and b"<!DOCTYPE plist" in h[:300]:
            blk = s.read(off, 4 * 1024 * 1024)
            i = blk.find(b"</plist>")
            if i < 0 or _BINAIRE.search(blk[:i]):
                return None
            return Carved("plist", [(off, i + 8 + (1 if blk[i + 8:i + 9] == b"\n" else 0))], "complet",
                          self._nature_plist(blk[:i]))
        return None

    def _bplist(self, off):
        s, p, limit = self.src, off + 8, off + 64 * 1024 * 1024
        while p < limit:
            blk = s.read(p, 4 * 1024 * 1024 + 32)
            if not blk:
                break
            for m in self.PLIST_BIN.finditer(blk):
                osz = m.group(1)[0]
                nobj, top, otab = (struct.unpack(">I", m.group(k))[0] for k in (3, 4, 5))
                fin = p + m.end() - off
                if nobj and top < nobj and otab == fin - 32 - nobj * osz and otab >= 9:
                    head = s.read(off, min(fin, 1024 * 1024))
                    return Carved("plist", [(off, fin)], "complet", self._nature_plist(head))
            if len(blk) < 4 * 1024 * 1024 + 32:
                break
            p += 4 * 1024 * 1024
        return Carved("plist", [(off, fin_estimee(s, off + 8) - off)], "partiel", "fin de liste introuvable")

    def _mbdb(self, off):
        d = self.src.read(off, 16 * 1024 * 1024)

        def chaine(q):
            if q is None or q + 2 > len(d):
                return None
            ln = u16be(d, q)
            return q + 2 if ln == 0xFFFF else (q + 2 + ln if q + 2 + ln <= len(d) else None)
        p, n = 6, 0
        while p < len(d):
            q = p
            for _champ in range(5):             # domaine, chemin, cible, empreinte, clé
                q = chaine(q)
            if q is None or q + 40 > len(d) or u16be(d, q) & 0xF000 not in (0x4000, 0x8000, 0xA000):
                break
            nprop = d[q + 39]
            q += 40
            for _prop in range(nprop * 2):
                q = chaine(q)
            if q is None:
                break
            p, n = q, n + 1
        if n < 2:
            return None
        return Carved("mbdb", [(off, p)], "complet", "Manifest.mbdb : liste des fichiers d'une sauvegarde iPhone (%d)" % n)

    # ── KeePass (KDBX 3 et 4) ───────────────────────────────────────────────
    def kdbx(self, off):
        s = self.src
        h = s.read(off, 12)
        if len(h) < 12 or h[:8] != b"\x03\xd9\xa2\x9a\x67\xfb\x4b\xb5":
            return None
        major = h[10] | h[11] << 8
        if major not in (3, 4):
            return None
        p, ids, big = off + 12, set(), major == 4
        while len(ids) < 32:
            f = s.read(p, 5 if big else 3)
            if len(f) < (5 if big else 3):
                return None
            fid, ln = f[0], (u32le(f, 1) if big else f[1] | f[2] << 8)
            if ln > 1024 * 1024 or fid > 20:
                return None
            ids.add(fid)
            p += (5 if big else 3) + ln
            if fid == 0:
                break
        else:
            return None
        if not {2, 3, 4} <= ids:
            return None
        if big:
            p += 64                                  # SHA-256 et HMAC de l'en-tête
            blocs, limit = 0, off + 4 * 1024 ** 3
            while p < limit:
                b = s.read(p, 36)
                if len(b) < 36:
                    return Carved("kdbx", [(off, min(p, s.size) - off)], "partiel", "bloc final manquant") if blocs else None
                ln = u32le(b, 32)
                if ln > 64 * 1024 * 1024:
                    return Carved("kdbx", [(off, p - off)], "partiel", "bloc abîmé") if blocs else None
                p += 36 + ln
                blocs += 1
                if ln == 0:
                    return Carved("kdbx", [(off, p - off)], "complet")
            return None
        # KDBX 3 : le contenu chiffré n'a pas de marqueur de fin ; on s'arrête au premier secteur vide
        # ou à l'en-tête d'un autre fichier, et on arrondit au bloc de 16 octets.
        debut, q, limit = p, p, p + 64 * 1024 * 1024
        while q < limit:
            blk = s.read(q, 512)
            if not blk.strip(b"\0") or (q > debut and looks_like_header(blk)):
                break
            q += len(blk)
            if len(blk) < 512:
                break
        taille = (q - debut) // 16 * 16
        if taille < 32:
            taille = 0
        return Carved("kdbx", [(off, debut + taille - off)], "partiel",
                      "KDBX 3 : taille estimée (pas de marqueur de fin), la fin peut contenir des octets en trop")
