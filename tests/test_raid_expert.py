"""RAID 6 (double parité P+Q Reed-Solomon), RAID 10, ordres des blocs, délai de parité et grille visuelle."""
import itertools
import os

import pytest

from mosaik_outils import raid

K = 1024


class Mem:
    def __init__(self, b):
        self.b, self.size = bytes(b), len(b)

    def read(self, off, n):
        return self.b[off:off + n]


def _gmul(a, b):                       # multiplication GF(2^8) écrite indépendamment du lecteur (bit à bit)
    r = 0
    while b:
        if b & 1:
            r ^= a
        a <<= 1
        if a & 0x100:
            a ^= 0x11D
        b >>= 1
    return r


def _g(k):
    r = 1
    for _ in range(k):
        r = _gmul(r, 2)
    return r


def raid6(v, n, bs, parite="left-symmetric", delai=1):
    """Écrit un RAID 6 (P = XOR, Q = somme des g^i·D, i compté depuis le membre qui suit Q, comme mdadm)."""
    nd = n - 2
    d = [bytearray() for _ in range(n)]
    for s in range(len(v) // (bs * nd)):
        g = s // delai
        p = (n - 1 - g % n) if parite.startswith("left") else g % n
        q = (p + 1) % n
        if parite.endswith("-symmetric"):
            pos = [(p + 2 + k) % n for k in range(nd)]
        elif p == n - 1:
            pos = [k + 1 for k in range(nd)]
        else:
            pos = [k if k < p else k + 2 for k in range(nd)]
        ordre_q = [i % n for i in range(q + 1, q + 1 + n) if i % n not in (p, q)]
        rangee = [None] * n
        for k in range(nd):
            rangee[pos[k]] = v[(s * nd + k) * bs:(s * nd + k + 1) * bs]
        P, Q = bytearray(bs), bytearray(bs)
        for i, dev in enumerate(ordre_q):
            c = _g(i)
            for j, x in enumerate(rangee[dev]):
                P[j] ^= x
                Q[j] ^= _gmul(c, x)
        rangee[p], rangee[q] = bytes(P), bytes(Q)
        for i in range(n):
            d[i] += rangee[i]
    return [bytes(x) for x in d]


@pytest.mark.parametrize("parite", raid.PARITES)
def test_raid6_deux_membres_manquants_reconstruit_a_l_identique(parite):
    n, bs = 5, 4 * K
    v = os.urandom(3 * 6 * bs)
    membres = raid6(v, n, bs, parite)
    complet = raid.RaidReader([Mem(x) for x in membres], 6, bs, parite=parite)
    assert complet.size == len(v) and complet.read(0, len(v)) == v
    for a, b in itertools.combinations(range(n), 2):          # toutes les paires de membres absents
        m = [None if i in (a, b) else Mem(x) for i, x in enumerate(membres)]
        r = raid.RaidReader(m, 6, bs, parite=parite)
        assert r.read(0, len(v)) == v, (a, b)
        assert r.read(bs - 7, 3 * bs) == v[bs - 7:4 * bs - 7]   # lecture à cheval sur plusieurs blocs


def test_raid6_un_membre_manquant_et_delai_de_parite():
    n, bs = 4, 2 * K
    v = os.urandom(16 * 2 * bs)
    membres = raid6(v, n, bs, "right-asymmetric", delai=4)
    assert raid.RaidReader([Mem(x) for x in membres], 6, bs, parite="right-asymmetric", delai=4).read(0, len(v)) == v
    for a in range(n):
        m = [None if i == a else Mem(x) for i, x in enumerate(membres)]
        assert raid.RaidReader(m, "raid6", bs, parite="right-asymmetric", delai=4).read(0, len(v)) == v
    with pytest.raises(ValueError):
        raid.RaidReader([None, None, None, Mem(membres[3])], 6, bs)
    # sans le bon délai, le volume n'est pas le même
    assert raid.RaidReader([Mem(x) for x in membres], 6, bs, parite="right-asymmetric").read(0, len(v)) != v


def test_raid5_delai_de_parite_et_compatibilite():
    n, bs = 3, 2 * K
    v = os.urandom(12 * 2 * bs)
    d = [bytearray() for _ in range(n)]
    for s in range(len(v) // (2 * bs)):
        p = n - 1 - (s // 3) % n
        ch = [v[(2 * s + k) * bs:(2 * s + k + 1) * bs] for k in range(2)]
        for k, c in enumerate(ch):
            d[(p + 1 + k) % n] += c
        d[p] += raid.xor(*ch)
    m = [Mem(x) for x in d]
    assert raid.RaidReader(m, 5, bs, delai=3).read(0, len(v)) == v
    assert raid.RaidReader([m[0], None, m[2]], 5, bs, delai=3).read(0, len(v)) == v


def test_raid10_near_et_membre_absent():
    n, bs = 4, 4 * K
    v = os.urandom(10 * 2 * bs)
    d = [bytearray() for _ in range(n)]
    for c in range(len(v) // bs):
        for j in (0, 1):
            d[(2 * c + j) % n] += v[c * bs:(c + 1) * bs]
    m = [Mem(x) for x in d]
    assert raid.RaidReader(m, 10, bs).read(0, len(v)) == v
    assert raid.RaidReader([m[0], None, None, m[3]], "raid10", bs).read(0, len(v)) == v
    with pytest.raises(ValueError):
        raid.RaidReader([None, None, m[2], m[3]], 10, bs)        # les deux copies d'un même bloc


def test_gf_inverse():
    for a in range(1, 256):
        assert raid.gf_mul(a, raid.gf_inv(a)) == 1
        assert raid.gf_mul(a, 7) == _gmul(a, 7)


def test_grille_raid6_et_mise_a_jour_des_parametres():
    g = raid.grille(6, 4, "left-symmetric", 1, 4)
    assert [[c["t"] for c in r] for r in g] == [["Q", "D", "D", "P"], ["D", "D", "P", "Q"], ["D", "P", "Q", "D"],
                                                ["P", "Q", "D", "D"]]
    assert [c["b"] for c in g[0]] == [None, 0, 1, None]
    assert sorted(c["b"] for r in g for c in r if c["t"] == "D") == list(range(8))
    g2 = raid.grille(6, 4, "left-symmetric", 2, 4)
    assert [c["t"] for c in g2[1]] == [c["t"] for c in g2[0]]          # délai 2 : même place deux rangées
    g3 = raid.grille(5, 3, "right-asymmetric", 1, 3)
    assert [[c["t"] for c in r] for r in g3] == [["P", "D", "D"], ["D", "P", "D"], ["D", "D", "P"]]
    assert [[c["t"] for c in r] for r in raid.grille(10, 4, rangees=1)] == [["D", "M", "D", "M"]]
    r = raid.action("grille", {"membres": "a.img\nb.img\nabsent\nd.img", "niveau": "6", "ordre": "3,2,1,0"})
    assert r["ok"] and r["grille"]["membres"] == ["d.img", "absent", "b.img", "a.img"] and r["grille"]["absents"] == [1]
    assert not raid.action("grille", {"membres": "a\nb", "niveau": "6"})["ok"]


def test_deviner_raid6_et_valeurs_proposees(tmp_path):
    import test_raid
    v = test_raid.volume_fat(3 << 20)
    bs = 64 * K
    membres = raid6(v[:len(v) // (2 * bs) * 2 * bs], 4, bs, "left-asymmetric")
    top = raid.deviner([Mem(x) for x in membres], 6, tailles=(32 * K, 64 * K))
    assert top and top[0]["taille_bloc"] == bs and top[0]["parite"] == "left-asymmetric" and top[0]["ordre"] == [0, 1, 2, 3]
    chemins = []
    for i, x in enumerate(membres):
        f = tmp_path / ("m%d.img" % i)
        f.write_bytes(x)
        chemins.append(str(f))
    r = raid.action("deviner", {"membres": "\n".join(chemins), "niveau": "6"})
    assert r["ok"] and r["valeurs"]["taille_bloc"] == "64" and r["valeurs"]["parite"] == "left-asymmetric"
