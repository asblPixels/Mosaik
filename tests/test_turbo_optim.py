#!/usr/bin/env python3
"""Optimisations 3.1 : résultats strictement identiques, plus vite.

- doublons parmi beaucoup de fichiers de même taille (index taille + empreinte rapide) ;
- détection de texte (comptage des caractères imprimables) identique à str.isprintable ;
- déplacement par renommage, écritures limitées, repli si le reflink est impossible.
"""
import hashlib
import os
import random
import shutil
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from turbo import classifier, perf  # noqa: E402
from turbo.classifier import Classifier  # noqa: E402


def rbytes(r, n):
    """random.randbytes n'existe qu'à partir de Python 3.9."""
    return bytes(r.getrandbits(8) for _ in range(n))


def tree(root):
    out = {}
    for r, _d, fs in os.walk(root):
        for f in fs:
            p = os.path.join(r, f)
            out[os.path.relpath(p, root)] = hashlib.sha1(open(p, "rb").read()).hexdigest()
    return out


class Optim(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mosaik-optim-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _many_same_size(self, n=400):
        """n fichiers de 3000 octets : 40 contenus distincts, débuts identiques par groupes."""
        src = os.path.join(self.tmp, "src")
        os.makedirs(src)
        r = random.Random(7)
        common = rbytes(r, 2500)
        contents = [b"%PDF-1.4\n" + common + rbytes(r, 491) for _ in range(40)]
        for i in range(n):
            with open(os.path.join(src, "f%05d" % i), "wb") as f:
                f.write(contents[i % 40])
        return src

    def test_dedup_exact_with_many_same_size(self):
        src = self._many_same_size()
        c = Classifier(os.path.join(self.tmp, "dest"))
        with ThreadPoolExecutor(4) as pool:
            res = list(pool.map(c.process, sorted(os.path.join(src, f) for f in os.listdir(src))))
        st = [r["status"] for r in res]
        self.assertEqual(st.count("DUP"), 360)
        self.assertEqual(len(res) - st.count("DUP"), 40)
        # chaque doublon est réellement identique à son original
        for r in res:
            if r["status"] == "DUP":
                self.assertEqual(open(r["dest_path"], "rb").read(), open(r["duplicate_of"], "rb").read())
        # chaque original n'est haché qu'une fois : l'index rapide couvre les 40 contenus
        self.assertEqual(sum(len(v) for v in c._by_quick.values()), 40)

    def test_move_mode_uses_rename_and_keeps_dedup(self):
        src = self._many_same_size(80)
        c = Classifier(os.path.join(self.tmp, "dest"), move_files=True, write_slots=1)
        for f in sorted(os.listdir(src)):
            c.process(os.path.join(src, f))
        self.assertEqual(os.listdir(src), [])
        self.assertEqual(c.stats["statuses"]["DUP"], 40)
        for entries in c.seen_by_size.values():
            for e in entries:
                self.assertTrue(os.path.exists(e.path), e.path)

    def test_printable_count_matches_isprintable(self):
        old = lambda t: sum(1 for ch in t if ch.isprintable() or ch in "\t\r\n\f")  # noqa: E731
        r = random.Random(3)
        pool = [chr(i) for i in range(0, 0x250)] + [" ", "​", "﻿", "\xa0", "　", "😀", "\x85"]
        for _ in range(3000):
            t = "".join(r.choice(pool) for _ in range(r.randint(1, 50)))
            self.assertEqual(classifier._printable_count(t), old(t), repr(t))

    def test_write_slots_limit_concurrency(self):
        src = self._many_same_size(60)
        c = Classifier(os.path.join(self.tmp, "dest"), dedup=False, write_slots=1)
        active, peak, lock = [0], [0], threading.Lock()
        orig = c._copy_or_move

        def spy(s, d):
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            try:
                orig(s, d)
            finally:
                with lock:
                    active[0] -= 1
        c._copy_or_move = spy
        with ThreadPoolExecutor(6) as pool:
            list(pool.map(c.process, [os.path.join(src, f) for f in os.listdir(src)]))
        self.assertEqual(peak[0], 1)
        self.assertEqual(c.stats["files"], 60)

    def test_reflink_failure_falls_back_to_identical_copy(self):
        src = self._many_same_size(5)
        c = Classifier(os.path.join(self.tmp, "dest"), dedup=False)
        for f in os.listdir(src):
            c.process(os.path.join(src, f))
        before = sorted(tree(src).values())
        after = sorted(v for k, v in tree(os.path.join(self.tmp, "dest")).items())
        self.assertEqual(before, after)
        self.assertFalse([f for f in tree(os.path.join(self.tmp, "dest")) if f.endswith(".tmp")])

    def test_plan_sequential_on_rotating_and_usb(self):
        orig = perf.media_kind
        try:
            for kind, workers, writes in (("hdd", 1, 1), ("usb", 1, 1), ("ssd", None, 2), ("nvme", None, 4)):
                perf.media_kind = lambda p, k=kind: k
                p = perf.plan("/src", "/dest")
                if workers:
                    self.assertEqual(p["workers"], workers, kind)
                else:
                    self.assertGreaterEqual(p["workers"], 1)
                self.assertEqual(p["writes"], writes, kind)
        finally:
            perf.media_kind = orig


if __name__ == "__main__":
    unittest.main(verbosity=1)
