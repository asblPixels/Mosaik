"""Rapport final pour le client : une page HTML autonome, imprimable en PDF depuis le navigateur.

Rassemble ce que Mosaïk a fait pendant la session : santé du disque, partitions, image disque
(empreintes), fichiers récupérés (par catégorie et par état), doublons écartés.
Aucune ressource externe : le fichier s'ouvre hors ligne et s'imprime tel quel (A4).
"""
import datetime
import html
import os

MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre")
ETATS = {"complet": "Complet", "reconstruit": "Reconstruit (fragments recollés)", "partiel": "Partiel",
         "intact": "Intact", "probable": "Probable", "écrasé ?": "Possiblement écrasé"}
MAX_ROWS = 2000


def _e(v):
    return html.escape("" if v is None else str(v))


def human(n):
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "–"
    for u in ("o", "Ko", "Mo", "Go", "To"):
        if abs(n) < 1024 or u == "To":
            return ("%.1f %s" % (n, u)).replace(".0 ", " ").replace(".", ",")
        n /= 1024.0


def _date(ts=None):
    d = datetime.datetime.fromtimestamp(ts) if ts else datetime.datetime.now()
    return "%d %s %d à %02d:%02d" % (d.day, MOIS[d.month - 1], d.year, d.hour, d.minute)


CSS = """
*{box-sizing:border-box}body{margin:0;font:14px/1.5 "Segoe UI",system-ui,-apple-system,Roboto,sans-serif;color:#1e2328;background:#f5f7f8}
.page{max-width:900px;margin:24px auto;background:#fff;border:1px solid #e1e5e9;border-radius:14px;padding:40px 44px}
header{display:flex;justify-content:space-between;align-items:flex-start;gap:20px;border-bottom:3px solid #0f8f77;padding-bottom:18px}
h1{font-size:26px;margin:0 0 4px;letter-spacing:-.02em}h2{font-size:17px;margin:30px 0 10px;color:#0b6e5f}
.sub{color:#5c6670}.brand{text-align:right;font-size:13px;color:#5c6670}.brand b{font-size:18px;color:#0b6e5f}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-top:18px}
.kpi{border:1px solid #e1e5e9;border-radius:10px;padding:10px 12px}.kpi b{display:block;font-size:22px}
.kpi span{font-size:12px;color:#5c6670}
table{width:100%;border-collapse:collapse;font-size:12.5px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #eef1f3;vertical-align:top}
th{background:#f5f7f8;font-weight:600}td.n{text-align:right;white-space:nowrap}code{font:12px Consolas,monospace;word-break:break-all}
.v{display:inline-block;padding:2px 10px;border-radius:99px;font-weight:600;font-size:12.5px}
.v.ok,.v.bon{background:#e5f5ee;color:#0f6b46}.v.warn,.v.surveiller{background:#fff3dd;color:#8a5300}
.v.bad,.v.critique{background:#fde7e4;color:#a12a1a}.v.info,.v.inconnu{background:#eef1f3;color:#5c6670}
.note{background:#f5f7f8;border-radius:10px;padding:12px 14px;margin-top:10px}
footer{margin-top:34px;font-size:12px;color:#5c6670;border-top:1px solid #e1e5e9;padding-top:12px}
.noprint{text-align:center;margin:16px}.noprint button{font:inherit;padding:10px 18px;border-radius:10px;border:0;background:#0f8f77;color:#fff;cursor:pointer}
@media print{body{background:#fff}.page{border:0;margin:0;padding:0;max-width:none}.noprint{display:none}h2{break-after:avoid}tr{break-inside:avoid}}
@page{size:A4;margin:16mm}
"""


def build(data):
    """data : {client, technicien, notes, version, job: {...}, health: {...}, partitions: {...}, image: {...}}"""
    job = data.get("job") or {}
    files = job.get("files") or []
    counts = {}
    states = {}
    total_size = 0
    for f in files:
        counts[f.get("cat", "Autres")] = counts.get(f.get("cat", "Autres"), 0) + 1
        states[f.get("status", "")] = states.get(f.get("status", ""), 0) + 1
        total_size += f.get("size") or 0
    h = []
    a = h.append
    a("<!DOCTYPE html><html lang='fr'><head><meta charset='utf-8'><title>Rapport de récupération — Mosaïk</title>")
    a("<meta name='viewport' content='width=device-width,initial-scale=1'><style>%s</style></head><body>" % CSS)
    a("<div class='noprint'><button onclick='print()'>Imprimer ou enregistrer en PDF</button></div><div class='page'>")
    a("<header><div><h1>Rapport de récupération de données</h1><div class='sub'>%s</div>" % _e(_date()))
    if data.get("client"):
        a("<div style='margin-top:8px'>Client : <b>%s</b></div>" % _e(data["client"]))
    if data.get("technicien"):
        a("<div>Réalisé par : <b>%s</b></div>" % _e(data["technicien"]))
    a("</div><div class='brand'><b>Mosaïk</b><br>version %s<br>logiciel libre (MIT)</div></header>"
      % _e(data.get("version", "")))
    a("<div class='kpis'><div class='kpi'><b>%d</b><span>fichiers récupérés</span></div>" % len(files))
    a("<div class='kpi'><b>%s</b><span>volume récupéré</span></div>" % human(total_size))
    a("<div class='kpi'><b>%d</b><span>doublons écartés</span></div>" % int(job.get("dups") or 0))
    a("<div class='kpi'><b>%s</b><span>source analysée</span></div></div>" % human(job.get("size") or 0))
    if job.get("source"):
        a("<p class='sub' style='margin-top:12px'>Support : <code>%s</code> — analysé en lecture seule, "
          "rien n'a été écrit dessus.</p>" % _e(job["source"]))
    hl = data.get("health")
    if hl:
        a("<h2>Santé du disque</h2><p><span class='v %s'>%s</span> %s</p>" % (
            _e(hl.get("verdict")), _e(hl.get("title")), _e(hl.get("model", ""))))
        if hl.get("advice"):
            a("<div class='note'>%s</div>" % _e(hl["advice"]))
        if hl.get("items"):
            a("<table style='margin-top:10px'><tr><th>Indicateur</th><th>Valeur</th><th>Explication</th></tr>")
            for it in hl["items"]:
                a("<tr><td>%s</td><td><span class='v %s'>%s</span></td><td>%s</td></tr>" % (
                    _e(it["label"]), _e(it["level"]), _e(it["value"]), _e(it["explain"])))
            a("</table>")
    pt = data.get("partitions")
    if pt:
        a("<h2>Partitions</h2><p>Table : <b>%s</b> — %s</p>" % (
            _e(pt.get("scheme")), "aucune anomalie" if not pt.get("problems") else
            "%d anomalie(s)" % len(pt["problems"])))
        if pt.get("partitions"):
            a("<table><tr><th>#</th><th>Type</th><th>Système de fichiers</th><th class='n'>Début</th><th class='n'>Taille</th></tr>")
            for p in pt["partitions"]:
                a("<tr><td>%s</td><td>%s</td><td>%s %s</td><td class='n'>%s</td><td class='n'>%s</td></tr>" % (
                    _e(p.get("index")), _e(p.get("type")), _e(p.get("fs")), _e(p.get("label")),
                    human(p.get("start")), human(p.get("size"))))
            a("</table>")
        for pb in pt.get("problems") or []:
            a("<div class='note'>⚠ %s</div>" % _e(pb))
    im = data.get("image")
    if im:
        a("<h2>Image disque</h2><table>")
        rows = [("Image", im.get("final") or im.get("image")), ("Taille", human(im.get("size"))),
                ("Lu correctement", human(im.get("read"))), ("Illisible", human(im.get("bad_bytes"))),
                ("SHA-256", (im.get("hashes") or {}).get("sha256")), ("MD5", (im.get("hashes") or {}).get("md5")),
                ("Vérification", {True: "conforme", False: "ÉCHEC", None: "non faite"}.get(im.get("verified")))]
        for k, v in rows:
            a("<tr><th style='width:180px'>%s</th><td><code>%s</code></td></tr>" % (_e(k), _e(v)))
        a("</table>")
    if files:
        a("<h2>Fichiers récupérés par catégorie</h2><table><tr><th>Catégorie</th><th class='n'>Fichiers</th></tr>")
        for c, n in sorted(counts.items(), key=lambda x: -x[1]):
            a("<tr><td>%s</td><td class='n'>%d</td></tr>" % (_e(c), n))
        a("</table><h2>État des fichiers</h2><table><tr><th>État</th><th class='n'>Fichiers</th></tr>")
        for s, n in sorted(states.items(), key=lambda x: -x[1]):
            a("<tr><td>%s</td><td class='n'>%d</td></tr>" % (_e(ETATS.get(s, s or "–")), n))
        a("</table><div class='note'><b>Complet / intact</b> : fichier retrouvé entier. <b>Reconstruit</b> : "
          "fichier fragmenté dont les morceaux ont été recollés et vérifiés. <b>Probable</b> : fichier supprimé "
          "retrouvé avec son nom, à ouvrir pour vérifier. <b>Partiel</b> : une partie manque, le début est "
          "souvent utilisable.</div>")
        a("<h2>Liste des fichiers</h2><table><tr><th>Fichier</th><th>Catégorie</th><th>État</th><th class='n'>Taille</th></tr>")
        for f in files[:MAX_ROWS]:
            a("<tr><td>%s</td><td>%s</td><td>%s</td><td class='n'>%s</td></tr>" % (
                _e(f.get("origin") or f.get("name")), _e(f.get("cat")), _e(ETATS.get(f.get("status"), f.get("status"))),
                human(f.get("size"))))
        a("</table>")
        if len(files) > MAX_ROWS:
            a("<p class='sub'>… et %d autres fichiers (liste complète dans rapport.csv).</p>" % (len(files) - MAX_ROWS))
    if data.get("notes"):
        a("<h2>Remarques</h2><div class='note'>%s</div>" % _e(data["notes"]).replace("\n", "<br>"))
    a("<footer>Rapport généré par Mosaïk %s, logiciel libre de récupération de données (licence MIT), "
      "créé et maintenu par Pixel's ASBL sur une idée de M. Stéphane Quain. Aucun logiciel ne garantit la "
      "récupération : les données écrasées ou effacées par TRIM sont perdues définitivement.</footer>"
      % _e(data.get("version", "")))
    a("</div></body></html>")
    return "".join(h)


def write(data, out_dir, name="rapport-client.html"):
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(build(data))
    return path
