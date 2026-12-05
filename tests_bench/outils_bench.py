"""Outils communs du banc d'essai : disques virtuels (loop) et garde-fous d'écriture.

RÈGLE ABSOLUE : rien n'est écrit ailleurs que sur des fichiers du dossier temporaire du banc ou sur
des périphériques que le banc a lui-même créés (loop sur ces fichiers, leurs partitions, un RAID
mdadm construit uniquement avec ces loop, un volume dm-crypt ouvert sur ces loop). Chaque écriture
passe par `Banc.garde(chemin)` qui vérifie :
  1. le nom : /dev/loopN, /dev/loopNpM, /dev/mdN (via /dev/md/…), /dev/dm-N (via /dev/mapper/…) ;
  2. que le chemin réel est dans le registre des périphériques créés par ce banc ;
  3. dans /sys, que le fichier de support de la loop est bien dans le dossier du banc, et que tous
     les « slaves » d'un md ou d'un dm sont eux-mêmes des périphériques du registre.
Aucun shell : toutes les commandes sont des listes d'arguments.
"""
import hashlib
import os
import random
import re
import shutil
import subprocess
import tempfile
import time

import pytest

MIB = 1 << 20
RE_LOOP = re.compile(r"/dev/loop(\d+)(?:p(\d+))?")
RE_BLOC = re.compile(r"/dev/(?:loop\d+(?:p\d+)?|md\d+|dm-\d+)")


class Refus(Exception):
    """Écriture refusée par les garde-fous (périphérique qui n'est pas celui du banc)."""


def root():
    geteuid = getattr(os, "geteuid", None)
    return bool(geteuid and geteuid() == 0)


def exiger_root():
    if not root():
        pytest.skip("droits root nécessaires (lancer avec sudo)")


def exiger_outils(*noms):
    manque = [n for n in noms if not shutil.which(n)]
    if manque:
        pytest.skip("outil(s) absent(s) : " + ", ".join(manque))


def lancer(cmd, entree=None, timeout=300, verifier=True):
    """Lance une commande (liste d'arguments, jamais de shell). Renvoie CompletedProcess (texte)."""
    assert isinstance(cmd, (list, tuple)) and all(isinstance(c, str) for c in cmd), cmd
    r = subprocess.run(list(cmd), input=entree, capture_output=True, text=True, timeout=timeout)
    if verifier and r.returncode:
        raise RuntimeError("%s a échoué (code %d) : %s" % (cmd[0], r.returncode, (r.stderr or r.stdout).strip()[-400:]))
    return r


def octets(n, graine):
    """n octets pseudo-aléatoires reproductibles (graine entière)."""
    return random.Random(graine).getrandbits(8 * n).to_bytes(n, "little") if n else b""


def sha256_fichier(chemin, debut=0, taille=None):
    """SHA-256 d'un fichier ou d'un périphérique, en lecture seule."""
    h = hashlib.sha256()
    fd = os.open(chemin, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    try:
        os.lseek(fd, debut, os.SEEK_SET)
        restant = taille
        while restant is None or restant > 0:
            b = os.read(fd, MIB if restant is None else min(MIB, restant))
            if not b:
                break
            h.update(b)
            if restant is not None:
                restant -= len(b)
    finally:
        os.close(fd)
    return h.hexdigest()


def lire(chemin, debut=0, taille=None):
    """Lit un fichier/périphérique en lecture seule (taille None = jusqu'à la fin)."""
    fd = os.open(chemin, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    try:
        os.lseek(fd, debut, os.SEEK_SET)
        out = bytearray()
        while taille is None or len(out) < taille:
            b = os.read(fd, MIB if taille is None else min(MIB, taille - len(out)))
            if not b:
                break
            out += b
        return bytes(out)
    finally:
        os.close(fd)


def taille_bloc(chemin):
    fd = os.open(chemin, os.O_RDONLY)
    try:
        return os.lseek(fd, 0, os.SEEK_END)
    finally:
        os.close(fd)


def sys_nom(dev):
    """Nom noyau (loop3, md127, dm-0…) d'un chemin /dev/…, après résolution des liens."""
    return os.path.basename(os.path.realpath(dev))


def version_outil(cmd):
    """Première ligne de la sortie de `cmd --version` (ou None)."""
    if not shutil.which(cmd[0]):
        return None
    try:
        r = lancer(cmd, verifier=False, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    texte = (r.stdout or r.stderr).strip().splitlines()
    return texte[0] if texte else None


class Banc:
    """Dossier de travail + registre des périphériques créés + nettoyage dans l'ordre inverse."""

    def __init__(self, racine=None):
        self.racine = os.path.realpath(racine or tempfile.mkdtemp(prefix="mosaik-bench-"))
        self.autorises = {}          # chemin réel du périphérique -> description
        self._nettoyage = []
        self._n = 0
        self.mounts = []

    # --- garde-fou --------------------------------------------------------------------------
    def _sys_slaves(self, nom):
        d = "/sys/block/%s/slaves" % nom
        return os.listdir(d) if os.path.isdir(d) else []

    def garde(self, dev):
        """Lève Refus sauf si `dev` est un périphérique créé par ce banc. Renvoie son chemin réel."""
        if not isinstance(dev, str) or not dev.startswith("/dev/") or "\x00" in dev or ".." in dev:
            raise Refus("chemin refusé : %r" % (dev,))
        reel = os.path.realpath(dev)
        if not RE_BLOC.fullmatch(reel):
            raise Refus("ce n'est ni une loop, ni un md, ni un dm : %s" % reel)
        if reel not in self.autorises:
            raise Refus("périphérique non créé par le banc : %s" % reel)
        m = RE_LOOP.fullmatch(reel)
        if m:
            nom = "loop" + m.group(1)
            try:
                with open("/sys/block/%s/loop/backing_file" % nom) as f:
                    support = f.read().strip()
            except OSError:
                raise Refus("support de %s illisible" % reel)
            if not os.path.realpath(support.replace(" (deleted)", "")).startswith(self.racine + os.sep):
                raise Refus("%s n'est pas adossé à un fichier du banc (%s)" % (reel, support))
        else:
            nom = os.path.basename(reel)
            slaves = self._sys_slaves(nom)
            if not slaves:
                raise Refus("%s n'a aucun périphérique de base vérifiable" % reel)
            for s in slaves:
                self.garde("/dev/" + s)           # récursif : tous les supports doivent être au banc
        return reel

    def ecrire(self, dev, data, decalage=0):
        reel = self.garde(dev)
        fd = os.open(reel, os.O_WRONLY)
        try:
            os.lseek(fd, decalage, os.SEEK_SET)
            ecrit = 0
            while ecrit < len(data):
                ecrit += os.write(fd, data[ecrit:ecrit + MIB])
            os.fsync(fd)
        finally:
            os.close(fd)

    def remplir(self, dev, graine, taille=None):
        """Remplit (tout ou `taille` octets) le périphérique d'octets pseudo-aléatoires. Renvoie la taille."""
        reel = self.garde(dev)
        total = taille_bloc(reel) if taille is None else taille
        pos = 0
        while pos < total:
            n = min(MIB, total - pos)
            self.ecrire(reel, octets(n, graine * 100003 + pos // MIB), pos)
            pos += n
        return total

    # --- fichiers et loop -------------------------------------------------------------------
    def chemin(self, nom):
        p = os.path.realpath(os.path.join(self.racine, nom))
        if not p.startswith(self.racine + os.sep):
            raise Refus("chemin hors du banc : %s" % nom)
        return p

    def creer_fichier(self, nom, taille):
        """Fichier creux (sparse) de `taille` octets dans le dossier du banc."""
        p = self.chemin(nom)
        with open(p, "xb") as f:
            f.truncate(taille)
        return p

    def loop(self, nom, taille, partitions=False, fichier=None):
        """Attache une loop à un fichier du banc (nouveau fichier creux, ou `fichier` déjà dans le banc)."""
        exiger_root()
        exiger_outils("losetup")
        p = self.chemin(fichier) if fichier and not os.path.isabs(fichier) else (fichier or self.creer_fichier(nom, taille))
        if os.path.realpath(p) != p or not p.startswith(self.racine + os.sep):
            raise Refus("fichier hors du banc : %s" % p)
        r = lancer(["losetup", "-f", "--show"] + (["-P"] if partitions else []) + [p], verifier=False)
        dev = (r.stdout or "").strip()
        if r.returncode or not re.fullmatch(r"/dev/loop\d+", dev):
            pytest.skip("loop indisponible : %s" % ((r.stderr or r.stdout).strip()[-200:] or "losetup a échoué"))
        self.autorises[dev] = p
        self._nettoyage.append(lambda d=dev: self._detacher(d))
        self.garde(dev)
        if partitions:
            time.sleep(0.5)
        return dev

    def _detacher(self, dev):
        holders = "/sys/block/%s/holders" % os.path.basename(dev)
        for h in os.listdir(holders) if os.path.isdir(holders) else []:
            if re.fullmatch(r"md\d+", h):                 # un RAID réassemblé par udev avec nos membres
                lancer(["mdadm", "--stop", "/dev/" + h], verifier=False)
        for _ in range(5):
            r = lancer(["losetup", "-d", dev], verifier=False)
            if not r.returncode:
                break
            time.sleep(0.3)
        self.autorises.pop(dev, None)

    def partition(self, dev, n=1):
        """Chemin de la partition n d'une loop créée avec partitions=True (skip si le noeud n'existe pas)."""
        reel = self.garde(dev)
        p = "%sp%d" % (reel, n)
        for essai in range(10):
            if os.path.exists(p):
                self.autorises[p] = self.autorises[reel]
                return p
            if essai == 2 and shutil.which("partx"):        # noyau/conteneur sans partscan automatique
                lancer(["partx", "-a", reel], verifier=False)
            time.sleep(0.2)
        pytest.skip("partitions de loop non exposées par ce noyau/conteneur : %s absent" % p)

    def table_mbr(self, fichier, debut_mio=1):
        """Écrit une table MBR à une partition (sfdisk travaille sur le FICHIER du banc, pas sur un disque)."""
        exiger_outils("sfdisk")
        p = os.path.realpath(fichier)
        if not p.startswith(self.racine + os.sep) or not os.path.isfile(p):
            raise Refus("fichier hors du banc : %s" % fichier)
        lancer(["sfdisk", "--quiet", p], entree="label: dos\nstart=%d, type=83\n" % (debut_mio * 2048))

    # --- montage ----------------------------------------------------------------------------
    def monter(self, dev, type_fs=None, options=None):
        """Monte un périphérique du banc dans un dossier du banc. Démonté au nettoyage.
        type_fs : un type, ou un tuple de types à essayer dans l'ordre (ex. ("ntfs-3g", "ntfs3"))."""
        exiger_root()
        reel = self.garde(dev)
        self._n += 1
        point = os.path.join(self.racine, "montage%d" % self._n)
        os.mkdir(point)
        types = type_fs if isinstance(type_fs, (tuple, list)) else (type_fs,)
        erreurs = []
        for t in types:
            cmd = ["mount"] + (["-t", t] if t else []) + (["-o", options] if options else []) + [reel, point]
            r = lancer(cmd, verifier=False)
            if not r.returncode:
                self.mounts.append(point)
                self._nettoyage.append(lambda p=point: self.demonter(p))
                return point
            erreurs.append("%s : %s" % (t or "auto", (r.stderr or r.stdout).strip()[-120:]))
        os.rmdir(point)
        pytest.skip("montage impossible ici (%s)" % " | ".join(erreurs))

    def demonter(self, point):
        if point in self.mounts:
            lancer(["sync"], verifier=False)
            for _ in range(5):
                if not lancer(["umount", point], verifier=False).returncode:
                    break
                time.sleep(0.4)
            else:
                lancer(["umount", "-l", point], verifier=False)
            self.mounts.remove(point)

    # --- mdadm ------------------------------------------------------------------------------
    def md_creer(self, niveau, loops, chunk_ko=64):
        """Crée un RAID mdadm 1.2 avec UNIQUEMENT des loop du banc. Renvoie le chemin réel /dev/mdN."""
        exiger_root()
        exiger_outils("mdadm")
        for d in loops:
            self.garde(d)
        self._n += 1
        nom = "mosaikbench%d_%d" % (os.getpid(), self._n)
        lien = "/dev/md/" + nom
        cmd = ["mdadm", "--create", lien, "--run", "--force", "--level=%s" % niveau, "--metadata=1.2",
               "--raid-devices=%d" % len(loops), "--assume-clean"]
        if str(niveau) in ("1", "5"):
            cmd.append("--bitmap=none")
        if str(niveau) in ("0", "5"):
            cmd.append("--chunk=%d" % chunk_ko)
        r = lancer(cmd + list(loops), verifier=False)
        if r.returncode or not os.path.exists(lien):
            msg = (r.stderr or r.stdout).strip()[-300:]
            if re.search(r"md_mod|/dev/md\d+|modules|Operation not permitted|No such (?:device|file)", msg):
                pytest.skip("RAID logiciel (md) indisponible ici : %s" % msg)      # noyau sans md : pas une erreur de Mosaïk
            raise RuntimeError("mdadm --create a échoué : %s" % msg)
        reel = os.path.realpath(lien)
        self.autorises[reel] = "md " + nom
        self._nettoyage.append(lambda: self.md_arreter(reel))
        self.garde(reel)
        return reel

    def md_arreter(self, reel):
        if reel in self.autorises:
            for _ in range(5):
                if not lancer(["mdadm", "--stop", reel], verifier=False).returncode:
                    break
                time.sleep(0.4)
            self.autorises.pop(reel, None)

    # --- LUKS -------------------------------------------------------------------------------
    def luks_format(self, dev, cle):
        exiger_root()
        exiger_outils("cryptsetup")
        reel = self.garde(dev)
        lancer(["cryptsetup", "luksFormat", "--batch-mode", "--type", "luks2", "--pbkdf", "pbkdf2",
                "--pbkdf-force-iterations", "1000", "--key-file=-", reel], entree=cle)

    def luks_ouvrir(self, dev, nom, cle, lecture_seule=False):
        """Ouvre un volume LUKS du banc sous le nom `nom` (préfixe mosaik_ ou bench_ exigé)."""
        reel = self.garde(dev)
        if not re.fullmatch(r"(?:mosaik|bench)_[A-Za-z0-9_]+", nom):
            raise Refus("nom de mappage refusé : %s" % nom)
        r = lancer(["cryptsetup", "open"] + (["--readonly"] if lecture_seule else []) +
                   ["--key-file=-", reel, nom], entree=cle, verifier=False)
        if r.returncode:
            pytest.skip("dm-crypt indisponible ici : %s" % (r.stderr or r.stdout).strip()[-200:])
        return self.luks_declarer(nom)

    def luks_declarer(self, nom):
        """Enregistre /dev/mapper/nom (ouvert par le banc ou par l'outil testé) pour nettoyage et garde-fou."""
        if not re.fullmatch(r"(?:mosaik|bench)_[A-Za-z0-9_]+", nom):
            raise Refus("nom de mappage refusé : %s" % nom)
        chemin = "/dev/mapper/" + nom
        reel = os.path.realpath(chemin)
        self.autorises[reel] = "dm " + nom
        self._nettoyage.append(lambda: self.luks_fermer(nom))
        return chemin

    def luks_fermer(self, nom):
        reel = os.path.realpath("/dev/mapper/" + nom)
        for _ in range(5):
            if not os.path.exists("/dev/mapper/" + nom) or not lancer(["cryptsetup", "close", nom], verifier=False).returncode:
                break
            time.sleep(0.4)
        self.autorises.pop(reel, None)

    # --- fin --------------------------------------------------------------------------------
    def fermer(self):
        while self._nettoyage:
            try:
                self._nettoyage.pop()()
            except Exception:                       # le nettoyage ne doit jamais masquer le test
                pass
        shutil.rmtree(self.racine, ignore_errors=True)
