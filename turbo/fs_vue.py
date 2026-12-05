"""Vue « volume » (interface de turbo.fs_detect : lister / lire / fermer) sur un lecteur intégré
de turbo.fs_undelete (F2FS, JFS…) : l'arbre est construit à partir de walk(include_live=True).

Les fichiers supprimés retrouvés sont rangés sous le dossier virtuel « _supprimes ». Lecture seule.
"""
from turbo.fs_detect import LectureImpossible

DOSSIER_SUPPRIMES = "_supprimes"


class VolumeEntrees:
    def __init__(self, vol, lecteur):
        self.vol, self.r = vol, lecteur
        self.infos = {"avertissements": [m for m, _ in vol.issues.lines()]}
        self._arbre = {"": {}}           # dossier -> {nom: entrée ou None (sous-dossier)}
        for e in vol.walk(include_live=True):
            parts = [p for p in e["path"].split("/") if p]
            if not parts:
                continue
            if e.get("deleted"):
                parts = [DOSSIER_SUPPRIMES] + parts
            d = ""
            for p in parts[:-1]:
                self._arbre[d].setdefault(p, None)
                d = (d + "/" + p) if d else p
                self._arbre.setdefault(d, {})
            self._arbre[d][parts[-1]] = e

    def fermer(self):
        pass                             # le lecteur appartient à l'appelant

    @staticmethod
    def _cle(chemin):
        return "/".join(p for p in (chemin or "/").replace("\\", "/").split("/") if p)

    def lister(self, chemin="/"):
        c = self._cle(chemin)
        if c not in self._arbre:
            raise NotADirectoryError(chemin)
        out = []
        for nom, e in sorted(self._arbre[c].items()):
            if e is None:
                out.append({"nom": nom, "dir": True, "taille": 0, "mtime": None})
            else:
                out.append({"nom": nom, "dir": False, "taille": e["size"], "mtime": e.get("mtime")})
        return out

    def lire(self, chemin, offset=0, n=None):
        c = self._cle(chemin)
        d, _, nom = c.rpartition("/")
        e = self._arbre.get(d, {}).get(nom)
        if e is None:
            raise FileNotFoundError(chemin)
        offset = max(0, int(offset))
        fin = e["size"] if n is None else min(e["size"], offset + max(0, int(n)))
        if fin <= offset:
            return b""
        if e.get("data") is not None:
            return e["data"][offset:fin]
        if e.get("stream") is not None:      # contenu décodé à la volée (fichiers compressés)
            return b"".join(e["stream"]())[offset:fin]
        out, pos = bytearray(), 0
        for off, ln in e.get("runs") or []:
            a, b = max(pos, offset), min(pos + ln, fin)
            if a < b:
                if off is None:
                    out += bytes(b - a)
                else:
                    try:
                        chunk = self.r.read(off + a - pos, b - a) or b""
                    except OSError:
                        chunk = b""
                    out += chunk.ljust(b - a, b"\0")
            pos += ln
            if pos >= fin:
                break
        return bytes(out)


def ouvrir_avec(classe):
    """Fabrique une fonction ouvrir(lecteur, offset, taille) pour fs_detect.enregistrer."""
    def ouvrir(lecteur, offset=0, taille=None):
        try:
            return VolumeEntrees(classe(lecteur, offset), lecteur)
        except (ValueError, IndexError, OverflowError) as e:
            raise LectureImpossible("Volume illisible : %s" % e)
    return ouvrir
