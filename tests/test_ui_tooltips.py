"""Interface : chaque élément interactif a une aide au survol (data-tip), et le composant
d'info-bulle est unique, accessible (focus clavier, aria-describedby), retardé (~400 ms)
et contenu dans l'écran."""
import os
import re
from html.parser import HTMLParser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(ROOT, "ui.html"), encoding="utf-8") as fh:
    HTML = fh.read()
# Interface découpée : ui.html (structure), ui/mosaik.css (style), ui/js/*.js (scripts, dans l'ordre de chargement)
with open(os.path.join(ROOT, "ui", "mosaik.css"), encoding="utf-8") as fh:
    CSS = fh.read()
SCRIPTS = re.findall(r'<script src="(ui/js/[a-z0-9-]+\.js)(?:\?[^"]*)?"></script>', HTML)
JS = ""
for _src in SCRIPTS:
    with open(os.path.join(ROOT, *_src.split("/")), encoding="utf-8") as fh:
        JS += fh.read() + "\n"

INTERACTIVE = {"button", "input", "select", "textarea", "summary", "audio", "video"}
VOID = {"input", "img", "br", "meta", "link", "use", "hr", "source"}


class Scan(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack, self.missing, self.count, self.script = [], [], 0, []
        self.in_script = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script":
            self.in_script = True
        interactive = tag in INTERACTIVE or (tag == "a" and "href" in a) or "tabindex" in a \
            or a.get("role") in ("button", "tab")
        if interactive:
            self.count += 1
            ok = bool(a.get("data-tip")) or any(t == "label" and at.get("data-tip") for t, at in self.stack)
            if not ok:
                self.missing.append("<%s id=%s class=%s>" % (tag, a.get("id"), a.get("class")))
        if "data-tip" in a and not (a["data-tip"] or "").strip():
            self.missing.append("data-tip vide sur <%s id=%s>" % (tag, a.get("id")))
        if tag not in VOID:
            self.stack.append((tag, a))

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_script = False
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self.in_script:
            self.script.append(data)


def _scan():
    s = Scan()
    s.feed(HTML)
    return s


def test_tous_les_elements_interactifs_statiques_ont_une_aide():
    s = _scan()
    assert s.count > 60
    assert not s.missing, s.missing


def test_elements_crees_en_javascript_ont_une_aide():
    js = "".join(_scan().script) + JS
    tags = re.findall(r"<(button|input|select|textarea|a|audio|video)\b([^<]*?)>", js)
    assert len(tags) >= 15
    sans = [t + a[:80] for t, a in tags if "data-tip" not in a]
    assert not sans, sans
    assert "createElement(" not in js         # tout passe par des gabarits contrôlés ci-dessus


def test_composant_info_bulle_unique_et_accessible():
    assert HTML.count('id="tipbox"') == 1 and 'role="tooltip"' in HTML
    js = "".join(_scan().script) + JS
    assert "aria-describedby" in js and "focusin" in js and "mouseover" in js
    assert re.search(r"setTimeout\([^;]*,\s*400\)", js)          # délai ~400 ms
    assert "innerWidth" in js and "innerHeight" in js             # repositionnement dans l'écran
    assert 'e.key === "Escape"' in js


def test_themes_clair_et_sombre_et_parcours_en_trois_etapes():
    assert 'html[data-theme="dark"]' in CSS and "prefers-color-scheme" in CSS + JS
    for i in (1, 2, 3):
        assert 'id="st%d"' % i in HTML
    assert "Stéphane Quain" in HTML
    assert "BCE 1013.334.947" in HTML and "7300 Boussu" in HTML


def test_interface_sans_script_en_ligne():
    """CSP script-src 'self' : aucun script ni gestionnaire d'événement en ligne, jeton dans une balise meta."""
    assert len(SCRIPTS) >= 5 and SCRIPTS[-1] == "ui/js/demarrage.js"
    assert not _scan().script, "script en ligne dans ui.html"
    assert not re.search(r"<[a-z][^>]*\son[a-z]+\s*=", HTML, re.I)
    assert '<meta name="mosaik-token" content="__TOKEN__">' in HTML and "__TOKEN__" not in CSS + JS
    assert '<link rel="stylesheet" href="ui/mosaik.css' in HTML and "<style" not in HTML
