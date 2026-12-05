"""Interface en français, anglais et néerlandais : dictionnaires ui/lang/*.json, clés stables, mêmes clés
partout, aucune clé utilisée absente, et texte français du HTML identique au dictionnaire français."""
import json
import os
import re
from html.parser import HTMLParser

from mosaik_app.api import statique

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LANGS = ("fr", "en", "nl")


def _read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as fh:
        return fh.read()


DICT = {l: json.loads(_read("ui", "lang", l + ".json")) for l in LANGS}
HTML = _read("ui.html")
SCRIPTS = re.findall(r'<script src="(ui/js/[a-z0-9-]+\.js)(?:\?[^"]*)?"></script>', HTML)
JS = "\n".join(_read(*s.split("/")) for s in SCRIPTS)
ATTRS = ("data-i18n", "data-i18n-html", "data-i18n-tip", "data-i18n-ph", "data-i18n-aria")
KEY = re.compile(r"^[a-z][a-z0-9_]*(\.[A-Za-z0-9_]+)+$")


def _norm(s):
    return re.sub(r"\s+", " ", s).strip()


def test_memes_cles_dans_les_trois_langues():
    fr = set(DICT["fr"])
    for l in ("en", "nl"):
        assert set(DICT[l]) == fr, (l, sorted(fr ^ set(DICT[l]))[:10])
    for l in LANGS:
        for k, v in DICT[l].items():
            assert KEY.match(k), k
            assert isinstance(v, str) and v.strip(), (l, k)


def test_espaces_reserves_et_balises_identiques():
    ph = lambda s: sorted(re.findall(r"\{\w+\}", s))        # noqa: E731
    tags = lambda s: re.findall(r"</?\w+>", s)              # noqa: E731
    for k, v in DICT["fr"].items():
        for l in ("en", "nl"):
            assert ph(v) == ph(DICT[l][k]), (l, k)
            assert tags(v) == tags(DICT[l][k]), (l, k)


def _used():
    keys = set()
    for a in ATTRS:
        keys |= set(re.findall(r'\b%s="([^"]+)"' % a, HTML))
    keys |= set(re.findall(r"""\bt\(\s*["']([a-z][\w]*(?:\.\w+)+)["']""", JS))
    keys |= set(re.findall(r"""["'`](js(?:\.\w+)+)["'`]""", JS))      # clés dans des tables (TOOLS, LEG, STATUS…)
    return keys


def test_aucune_cle_utilisee_n_est_absente():
    manque = sorted(k for k in _used() if k not in DICT["fr"])
    assert not manque, manque


def test_aucune_cle_inutilisee():
    # js.err.<code> : composée à l'exécution à partir du « code » renvoyé par l'API
    inutiles = sorted(k for k in DICT["fr"] if k not in _used() and not k.startswith("js.err."))
    assert not inutiles, inutiles


def test_codes_d_erreur_de_l_api_ont_une_traduction():
    src = "".join(_read("mosaik_app", "api", n) for n in ("serveur.py", "commun.py"))
    codes = set(re.findall(r'"code": "([a-z_]+)"', src))
    assert codes >= {"busy", "not_found", "denied", "bad_request"}
    for c in codes:
        assert "js.err." + c in DICT["fr"], c


class _Scan(HTMLParser):
    """Texte (data-i18n) et aide (data-i18n-tip) français du HTML, comparés au dictionnaire français."""

    def __init__(self):
        super().__init__()
        self.stack, self.texts, self.tips = [], [], []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "data-i18n-tip" in a:
            self.tips.append((a["data-i18n-tip"], a.get("data-tip")))
        if "data-i18n-ph" in a and a.get("placeholder") is not None:
            self.tips.append((a["data-i18n-ph"], a["placeholder"]))
        if tag not in ("input", "img", "br", "meta", "link", "use"):
            self.stack.append([tag, a.get("data-i18n"), []])

    def handle_data(self, d):
        for fr in self.stack:
            if fr[1]:
                fr[2].append(d)

    handle_entityref = handle_charref = lambda self, n: None

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                _, key, buf = self.stack[i]
                if key:
                    self.texts.append((key, "".join(buf)))
                del self.stack[i:]
                break


def test_texte_francais_du_html_egal_au_dictionnaire():
    from html import unescape
    s = _Scan()
    s.feed(HTML)
    assert len(s.texts) > 150 and len(s.tips) > 150
    for key, txt in s.texts:
        assert _norm(unescape(txt)) == _norm(DICT["fr"][key]), key
    for key, val in s.tips:
        assert _norm(unescape(val)) == _norm(DICT["fr"][key]), key


def test_les_dictionnaires_sont_servis():
    for l in LANGS:
        r = statique.public("/ui/lang/%s.json" % l)
        assert r and r[0] == 200 and r[2].startswith("application/json")
        assert json.loads(r[1].decode("utf-8")) == DICT[l]
    assert statique.public("/ui/lang/de.json") is None
    assert statique.public("/ui/lang/../js/base.js") is None


def test_selecteur_de_langue_et_choix_par_defaut():
    assert 'id="langSel"' in HTML and all('<option value="%s">' % l in HTML for l in LANGS)
    assert 'data-tip=' in HTML.split('id="langSel"', 1)[1].split(">", 1)[0]
    assert "mosaik-lang" in JS and "navigator.languages" in JS and 'return "fr"' in JS
