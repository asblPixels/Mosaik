"""Rapport final pour le client : une page HTML autonome, imprimable en PDF depuis le navigateur.

Rassemble ce que Mosaïk a fait pendant la session : santé du disque, partitions, image disque
(empreintes), fichiers récupérés (par catégorie et par état), doublons écartés.
Aucune ressource externe (le logo de l'atelier est intégré au fichier) : il s'ouvre hors ligne et
s'imprime tel quel (A4). Bloc « devis / prestation » facultatif, TVA belge 21 % en option.
"""
import base64
import datetime
import html
import os
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre")
ETATS = {"complet": "Complet", "reconstruit": "Reconstruit (fragments recollés)", "partiel": "Partiel",
         "intact": "Intact", "probable": "Probable", "écrasé ?": "Possiblement écrasé"}
MAX_ROWS = 2000
TVA_BE = Decimal("21")                       # taux normal belge, en %
DEVIS_MAX_LIGNES = 40
STATUTS = {"complet": ("ok", "Complet : tous les fichiers sont entiers"),
           "reconstruit": ("warn", "Reconstruit : certains fichiers ont été recollés à partir de fragments"),
           "partiel": ("bad", "Partiel : une partie des fichiers est incomplète"),
           "aucun": ("info", "Aucun fichier récupéré")}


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


def _date_iso(iso):
    """Date lisible depuis un texte ISO (AAAA-MM-JJTHH:MM:SS) ; vide si illisible."""
    try:
        d = datetime.datetime.strptime(str(iso)[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return ""
    return "%d %s %d à %02d:%02d" % (d.day, MOIS[d.month - 1], d.year, d.hour, d.minute)


def duree(sec):
    """Durée lisible : « 2 h 05 min », « 4 min 12 s », « 38 s » ; « – » si inconnue."""
    try:
        s = int(round(float(sec)))
    except (TypeError, ValueError):
        return "–"
    if s <= 0:
        return "–"
    h, m = divmod(s // 60, 60)
    return "%d h %02d min" % (h, m) if h else "%d min %02d s" % (m, s % 60) if m else "%d s" % s


def euros(x):
    """Montant belge : « 1 234,50 € »."""
    return ("{:,.2f}".format(Decimal(x)).replace(",", " ").replace(".", ",")) + " €"


def _nombre(v, nom, maxi):
    try:
        d = Decimal(str(v).strip().replace(",", ".").replace(" ", "").replace("€", ""))
    except (InvalidOperation, ValueError):
        raise ValueError("%s invalide : « %s »." % (nom, str(v)[:30]))
    if not d.is_finite() or d < 0 or d > maxi:
        raise ValueError("%s hors limites : « %s »." % (nom, str(v)[:30]))
    return d


def devis_calcul(devis):
    """Valide et calcule le bloc devis : {lignes: [{desc, qte, pu}], tva: bool}.

    Renvoie None s'il n'y a aucune ligne ; lève ValueError si une ligne est invalide.
    Calcul en Decimal (jamais en flottant), arrondi au centime ; TVA belge 21 % si demandée."""
    if not isinstance(devis, dict):
        return None
    brut = devis.get("lignes")
    if not isinstance(brut, list):
        return None
    lignes, ht = [], Decimal("0")
    for l in brut:
        if not isinstance(l, dict):
            continue
        desc = str(l.get("desc") or "").strip()[:200]
        if not desc and not str(l.get("pu") or "").strip():
            continue                                        # ligne vide
        if not desc:
            raise ValueError("Une ligne du devis n'a pas de description.")
        if len(lignes) >= DEVIS_MAX_LIGNES:
            raise ValueError("Le devis est limité à %d lignes." % DEVIS_MAX_LIGNES)
        qte = _nombre(l.get("qte") if str(l.get("qte") or "").strip() else "1", "Quantité", Decimal("99999"))
        pu = _nombre(l.get("pu") if str(l.get("pu") or "").strip() else "0", "Prix", Decimal("1000000"))
        tot = (qte * pu).quantize(Decimal("0.01"), ROUND_HALF_UP)
        ht += tot
        lignes.append({"desc": desc, "qte": qte.normalize(), "pu": pu.quantize(Decimal("0.01"), ROUND_HALF_UP), "total": tot})
    if not lignes:
        return None
    on = bool(devis.get("tva"))
    tva = (ht * TVA_BE / 100).quantize(Decimal("0.01"), ROUND_HALF_UP) if on else Decimal("0.00")
    return {"lignes": lignes, "ht": ht, "tva_on": on, "tva": tva, "ttc": ht + tva,
            "taux": TVA_BE, "ref": str(devis.get("ref") or "")[:60]}


def logo_uri(path):
    """Logo PNG/JPEG intégré au rapport (data:), ou '' s'il est absent, trop lourd ou illisible."""
    try:
        if not path or not os.path.isfile(path) or os.path.getsize(path) > 2 * 1024 * 1024:
            return ""
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return ""
    mime = "image/png" if raw[:4] == b"\x89PNG" else "image/jpeg" if raw[:3] == b"\xff\xd8\xff" else ""
    return "data:%s;base64,%s" % (mime, base64.b64encode(raw).decode("ascii")) if mime else ""



def logo_pixels():
    from mosaik_app.config import HERE
    return logo_uri(os.path.join(HERE, "assets", "pixels-logo.png"))


def atelier_info():
    """Coordonnées de l'atelier : « Mon atelier » (mosaik_outils/atelier.py), sinon Pixel's ASBL.
    Ne lève jamais : sans le paquet d'outils, le rapport reste valable (sans coordonnées)."""
    try:
        from mosaik_outils import atelier, destruction
        a = atelier.charger()
        base = {k: str(destruction.EMETTEUR.get(k) or "") for k in ("nom", "adresse", "tva")}
    except Exception:
        return {}
    if not a:
        return dict(base, signataire="", email="info.asblpixels@gmail.com", telephone="", logo_uri=logo_pixels())
    a = dict(a)
    a["logo_uri"] = logo_uri(a.get("logo")) or logo_pixels()
    for k in ("email", "telephone", "signataire"):
        a.setdefault(k, "")
    return a


def resume_fichiers(files):
    """Nombre et types de fichiers, états, statut global (complet / reconstruit / partiel), empreinte du lot."""
    cats, exts, etats, taille, shas = {}, {}, {}, 0, []
    for f in files or []:
        c = f.get("cat") or "Autres"
        cats[c] = cats.get(c, 0) + 1
        e = (f.get("ext") or os.path.splitext(str(f.get("name") or ""))[1]).lower().lstrip(".")
        exts[e or "?"] = exts.get(e or "?", 0) + 1
        st = f.get("status") or ""
        etats[st] = etats.get(st, 0) + 1
        taille += f.get("size") or 0
        if f.get("sha256"):
            shas.append(str(f["sha256"]))
    if not files:
        statut = "aucun"
    elif etats.get("partiel") or etats.get("écrasé ?"):
        statut = "partiel"
    elif etats.get("reconstruit"):
        statut = "reconstruit"
    else:
        statut = "complet"
    import hashlib
    lot = hashlib.sha256("\n".join(sorted(shas)).encode("ascii", "replace")).hexdigest() if shas else ""
    return {"total": len(files or []), "volume": taille, "cats": cats, "exts": exts, "etats": etats,
            "statut": statut, "lot": lot}


def etat_support(snap):
    """Résumé d'un état du support (santé SMART + partitions) : liste de (libellé, valeur)."""
    snap = snap or {}
    rows = []
    h, p = snap.get("health"), snap.get("partitions")
    if h and h.get("available", True) is not False and (h.get("title") or h.get("verdict")):
        rows.append(("Santé S.M.A.R.T.", h.get("title") or h.get("verdict")))
        raw = h.get("raw") or {}
        for k, lab in (("pending", "Secteurs en attente"), ("reallocated", "Secteurs réalloués"),
                       ("uncorrectable", "Secteurs non corrigeables")):
            if raw.get(k) is not None:
                rows.append((lab, str(raw[k])))
    if p:
        rows.append(("Table de partitions", p.get("scheme") or "–"))
        parts = p.get("partitions") or []
        rows.append(("Partitions", str(len(parts))))
        fs = sorted({str(x.get("fs")) for x in parts if x.get("fs")})
        rows.append(("Système de fichiers", ", ".join(fs) if fs else "–"))
        rows.append(("Anomalies de partitions", str(len(p.get("problems") or []))))
    return rows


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
.logo{max-height:64px;max-width:220px;display:block;margin-bottom:10px}
table.tot{width:320px;margin:8px 0 0 auto}
.note{background:#f5f7f8;border-radius:10px;padding:12px 14px;margin-top:10px}
footer{margin-top:34px;font-size:12px;color:#5c6670;border-top:1px solid #e1e5e9;padding-top:12px}
.noprint{text-align:center;margin:16px}.noprint button{font:inherit;padding:10px 18px;border-radius:10px;border:0;background:#0f8f77;color:#fff;cursor:pointer}
@media print{body{background:#fff}.page{border:0;margin:0;padding:0;max-width:none}.noprint{display:none}h2{break-after:avoid}tr{break-inside:avoid}}
@page{size:A4;margin:16mm}
"""


def _ligne_coord(at):
    parts = [at.get("adresse"), ("TVA " + at["tva"]) if at.get("tva") else "", at.get("email"), at.get("telephone")]
    return "<br>".join(_e(x) for x in parts if x)


def _bloc_support(a, data, job, rs):
    sp = data.get("support") or {}
    hl = (data.get("apres") or {}).get("health") or data.get("health") or {}
    pt = (data.get("apres") or {}).get("partitions") or data.get("partitions") or {}
    fs = sorted({str(x.get("fs")) for x in (pt.get("partitions") or []) if x.get("fs")})
    rows = [("Support", sp.get("model") or hl.get("model") or ""),
            ("Numéro de série", sp.get("serial") or hl.get("serial") or ""),
            ("Taille", human(sp.get("capacity") or hl.get("capacity") or sp.get("size") or job.get("size"))
             if (sp.get("capacity") or hl.get("capacity") or sp.get("size") or job.get("size")) else ""),
            ("Système de fichiers", ", ".join(fs)),
            ("Emplacement analysé", sp.get("source") or job.get("source") or "")]
    rows = [(k, v) for k, v in rows if v]
    if not rows:
        return
    a("<h2>Support concerné</h2><table>")
    for k, v in rows:
        a("<tr><th style='width:180px'>%s</th><td>%s</td></tr>" % (_e(k), _e(v)))
    a("</table><p class='sub'>Le support a été lu en lecture seule : rien n'a été écrit dessus.</p>")


def _bloc_avant_apres(a, data):
    av, ap = etat_support(data.get("avant")), etat_support(data.get("apres") or
                                                           {"health": data.get("health"), "partitions": data.get("partitions")})
    if not av and not ap:
        return
    a("<h2>État du support</h2>")
    if av and ap and av != ap:
        da, db = dict(av), dict(ap)
        labels = [k for k, _ in av] + [k for k, _ in ap if k not in da]
        a("<table><tr><th>Indicateur</th><th>Avant l'intervention</th><th>Après l'intervention</th></tr>")
        for k in labels:
            x, y = da.get(k, "–"), db.get(k, "–")
            a("<tr><td>%s</td><td>%s</td><td>%s%s</td></tr>" % (_e(k), _e(x), _e(y), "" if x == y else " <b>*</b>"))
        a("</table><p class='sub'>* valeur modifiée entre les deux constats.</p>")
    else:
        rows = ap or av
        a("<table><tr><th>Indicateur</th><th>Constat</th></tr>")
        for k, v in rows:
            a("<tr><td>%s</td><td>%s</td></tr>" % (_e(k), _e(v)))
        a("</table><p class='sub'>%s</p>" % ("État identique avant et après l'intervention." if av and ap else
                                              "Un seul constat a été relevé pendant cette session."))


def _bloc_devis(a, d):
    a("<h2>Devis / prestation</h2><table><tr><th>Description</th><th class='n'>Quantité</th>"
      "<th class='n'>Prix unitaire</th><th class='n'>Total</th></tr>")
    for l in d["lignes"]:
        a("<tr><td>%s</td><td class='n'>%s</td><td class='n'>%s</td><td class='n'>%s</td></tr>" % (
            _e(l["desc"]), _e(str(l["qte"]).replace(".", ",")), euros(l["pu"]), euros(l["total"])))
    a("</table><table class='tot'>")
    if d["tva_on"]:
        a("<tr><td>Total hors TVA</td><td class='n'>%s</td></tr><tr><td>TVA %s %%</td><td class='n'>%s</td></tr>"
          "<tr><th>Total TVA comprise</th><th class='n'>%s</th></tr>" % (
              euros(d["ht"]), _e(str(d["taux"])), euros(d["tva"]), euros(d["ttc"])))
    else:
        a("<tr><th>Total</th><th class='n'>%s</th></tr><tr><td colspan='2' class='sub'>TVA non appliquée.</td></tr>"
          % euros(d["ht"]))
    a("</table>")


def build(data):
    """data : {client, technicien, notes, version, date, duree, outil, atelier, support, avant, apres,
    job: {...}, health: {...}, partitions: {...}, image: {...}, devis: {lignes, tva}}"""
    job = data.get("job") or {}
    files = job.get("files") or []
    rs = resume_fichiers(files)
    at = dict(data.get("atelier") or {})
    if not at.get("logo_uri"):
        at["logo_uri"] = logo_pixels()
    devis = data.get("devis")
    if devis is not None and "ht" not in devis:
        devis = devis_calcul(devis)
    h = []
    a = h.append
    a("<!DOCTYPE html><html lang='fr'><head><meta charset='utf-8'><title>Rapport de récupération — Mosaïk</title>")
    a("<meta name='viewport' content='width=device-width,initial-scale=1'><style>%s</style></head><body>" % CSS)
    a("<div class='noprint'><button onclick='print()'>Imprimer ou enregistrer en PDF</button></div><div class='page'>")
    a("<header><div>")
    if at.get("logo_uri", "").startswith("data:image/"):
        a("<img class='logo' alt='Logo' src='%s'>" % _e(at["logo_uri"]))
    a("<h1>Rapport de récupération de données</h1><div class='sub'>%s</div>" % _e(_date_iso(data.get("date")) or _date()))
    if data.get("client"):
        a("<div style='margin-top:8px'>Client : <b>%s</b></div>" % _e(data["client"]))
    if data.get("technicien") or at.get("signataire"):
        a("<div>Réalisé par : <b>%s</b></div>" % _e(data.get("technicien") or at.get("signataire")))
    if data.get("outil"):
        a("<div>Intervention : <b>%s</b></div>" % _e(data["outil"]))
    a("</div><div class='brand'>")
    if at.get("nom"):
        a("<b>%s</b><br>%s" % (_e(at["nom"]), _ligne_coord(at)))
    else:
        a("<b>Mosaïk</b><br>version %s<br>logiciel libre (MIT)" % _e(data.get("version", "")))
    a("</div></header>")
    vib, vtxt = STATUTS[rs["statut"]]
    a("<div class='kpis'><div class='kpi'><b>%d</b><span>fichiers récupérés</span></div>" % rs["total"])
    a("<div class='kpi'><b>%s</b><span>volume récupéré</span></div>" % human(rs["volume"]))
    a("<div class='kpi'><b>%s</b><span>durée de l'intervention</span></div>" % _e(duree(data.get("duree"))))
    a("<div class='kpi'><b>%d</b><span>doublons écartés</span></div></div>" % int(job.get("dups") or 0))
    _bloc_support(a, data, job, rs)
    _bloc_avant_apres(a, data)
    hl = data.get("health")
    if hl and hl.get("available", True) is not False:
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
        a("<h2>Image disque et empreintes</h2><table>")
        rows = [("Image", im.get("final") or im.get("image")), ("Taille", human(im.get("size"))),
                ("Lu correctement", human(im.get("read"))), ("Illisible", human(im.get("bad_bytes"))),
                ("SHA-256", (im.get("hashes") or {}).get("sha256")), ("MD5", (im.get("hashes") or {}).get("md5")),
                ("Vérification", {True: "conforme", False: "ÉCHEC", None: "non faite"}.get(im.get("verified")))]
        for k, v in rows:
            a("<tr><th style='width:180px'>%s</th><td><code>%s</code></td></tr>" % (_e(k), _e(v)))
        a("</table>")
    if files:
        a("<h2>Résultat de la récupération</h2><p><span class='v %s'>%s</span></p>" % (vib, _e(vtxt)))
        a("<table><tr><th>Catégorie</th><th class='n'>Fichiers</th></tr>")
        for c, n in sorted(rs["cats"].items(), key=lambda x: -x[1]):
            a("<tr><td>%s</td><td class='n'>%d</td></tr>" % (_e(c), n))
        a("</table><h2>Types de fichiers</h2><table><tr><th>Extension</th><th class='n'>Fichiers</th></tr>")
        top = sorted(rs["exts"].items(), key=lambda x: (-x[1], x[0]))
        for e, n in top[:15]:
            a("<tr><td>.%s</td><td class='n'>%d</td></tr>" % (_e(e), n))
        if len(top) > 15:
            a("<tr><td>autres types (%d)</td><td class='n'>%d</td></tr>" % (len(top) - 15, sum(n for _, n in top[15:])))
        a("</table><h2>État des fichiers</h2><table><tr><th>État</th><th class='n'>Fichiers</th></tr>")
        for s, n in sorted(rs["etats"].items(), key=lambda x: -x[1]):
            a("<tr><td>%s</td><td class='n'>%d</td></tr>" % (_e(ETATS.get(s, s or "–")), n))
        a("</table><div class='note'><b>Complet / intact</b> : fichier retrouvé entier. <b>Reconstruit</b> : "
          "fichier fragmenté dont les morceaux ont été recollés et vérifiés. <b>Probable</b> : fichier supprimé "
          "retrouvé avec son nom, à ouvrir pour vérifier. <b>Partiel</b> : une partie manque, le début est "
          "souvent utilisable.</div>")
        if rs["lot"]:
            a("<p class='sub' style='margin-top:10px'>Empreinte du lot (SHA-256 des empreintes de tous les fichiers) : "
              "<code>%s</code></p>" % _e(rs["lot"]))
        a("<h2>Liste des fichiers</h2><table><tr><th>Fichier</th><th>Catégorie</th><th>État</th>"
          "<th>SHA-256 (début)</th><th class='n'>Taille</th></tr>")
        for f in files[:MAX_ROWS]:
            a("<tr><td>%s</td><td>%s</td><td>%s</td><td><code>%s</code></td><td class='n'>%s</td></tr>" % (
                _e(f.get("origin") or f.get("name")), _e(f.get("cat")), _e(ETATS.get(f.get("status"), f.get("status"))),
                _e(str(f.get("sha256") or "")[:16]), human(f.get("size"))))
        a("</table>")
        if len(files) > MAX_ROWS:
            a("<p class='sub'>… et %d autres fichiers (liste complète dans rapport.csv).</p>" % (len(files) - MAX_ROWS))
    if devis:
        _bloc_devis(a, devis)
    if data.get("notes"):
        a("<h2>Remarques</h2><div class='note'>%s</div>" % _e(data["notes"]).replace("\n", "<br>"))
    a("<footer>Rapport généré par Mosaïk %s, logiciel libre de récupération de données (licence MIT), "
      "conçu et développé par Mehdy Sghaiar (Pixel's ASBL), concept des fichiers fragmentés : M. Stéphane Quain. Aucun logiciel ne garantit la "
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
