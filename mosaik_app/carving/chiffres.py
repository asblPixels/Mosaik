# -*- coding: utf-8 -*-
"""Repérage (sans déverrouillage) des volumes chiffrés : LUKS, BitLocker, TrueCrypt / VeraCrypt.

Un volume chiffré n'a pas de signature à rechercher : il est repéré à l'en-tête (LUKS, BitLocker) ou,
pour TrueCrypt / VeraCrypt, à des octets d'allure aléatoire aux deux endroits où se trouvent l'en-tête
et sa copie de secours. Le résultat sert à prévenir : une recherche par signature ne trouvera rien
dans un volume chiffré tant qu'il n'est pas déverrouillé (voir « mosaik turbo … --cle »)."""


def _aleatoire(b):
    """512 octets d'allure aléatoire ? (khi-deux de la répartition des 256 valeurs d'octet)"""
    if len(b) < 512:
        return False
    cnt = [0] * 256
    for x in b[:512]:
        cnt[x] += 1
    chi = sum((c - 2) ** 2 for c in cnt) / 2.0
    return 185 <= chi <= 335


def detecter_chiffre(src):
    """Liste de phrases décrivant les volumes chiffrés repérés au début de la source (vide si aucun)."""
    out = []
    try:
        h = src.read(0, 512)
        if h[:6] == b"LUKS\xba\xbe":
            out.append("Volume chiffré LUKS repéré : déverrouillez-le d'abord, sinon la recherche ne trouvera rien.")
        elif h[3:11] == b"-FVE-FS-":
            out.append("Volume chiffré BitLocker repéré : déverrouillez-le d'abord, sinon la recherche ne trouvera rien.")
        elif src.size >= 262144 and _aleatoire(h) and _aleatoire(src.read(src.size - 131072, 512)):
            out.append("Volume probablement chiffré (TrueCrypt / VeraCrypt) : l'en-tête et sa copie de secours "
                       "ont l'allure de données aléatoires. Sans mot de passe, la recherche ne trouvera rien.")
    except Exception:
        pass
    return out
