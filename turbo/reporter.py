"""Rapports de fin de traitement : HTML autonome (thème sombre), JSON complet, TXT compact.

Toutes les clés de `data` sont facultatives : un rapport partiel reste lisible.
"""
import html
import json
import os
import time

MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre")
MODES = {"montage": "Montage du volume", "extraction": "Extraction depuis une image",
         "secteurs": "Lecture secteur par secteur", "dossier": "Dossier"}
STATUTS = ("OK", "FIX", "DUP", "WARN", "ERR")
STATUT_LIBELLE = {"OK": "Rangés", "FIX": "Extension corrigée", "DUP": "Doublons isolés",
                  "WARN": "Avertissements", "ERR": "Erreurs"}
MAX_ROWS = 500


def _num(v, default=0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def human_size(n):
    """Taille lisible en unités françaises : 1,5 Mo."""
    n = _num(n)
    for unit in ("o", "Ko", "Mo", "Go", "To"):
        if abs(n) < 1024 or unit == "To":
            if unit == "o":
                return "%d o" % n
            return ("%.1f %s" % (n, unit)).replace(".", ",")
        n /= 1024.0
    return "%d o" % n  # pragma: no cover


def french_date(ts):
    """22 novembre 2026 à 14:05:09 ; « — » si inconnu."""
    if not ts:
        return "—"
    try:
        t = time.localtime(float(ts))
    except (TypeError, ValueError, OverflowError, OSError):
        return str(ts)
    return "%d %s %d à %02d:%02d:%02d" % (t.tm_mday, MOIS[t.tm_mon - 1], t.tm_year, t.tm_hour, t.tm_min, t.tm_sec)


def human_duration(seconds):
    s = int(round(_num(seconds)))
    if s <= 0:
        return "—"
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    if h:
        return "%d h %02d min %02d s" % (h, m, s)
    if m:
        return "%d min %02d s" % (m, s)
    return "%d s" % s


def _fr_num(v, digits=1):
    return ("%.*f" % (digits, _num(v))).replace(".", ",")


def _list(v):
    if isinstance(v, (list, tuple)):
        return list(v)
    return [] if v is None else [v]


def _dict(v):
    return v if isinstance(v, dict) else {}


def _duplicates(v):
    """Accepte {count, bytes|bytes_saved}, (count, bytes) ou un simple nombre."""
    if isinstance(v, dict):
        return int(_num(v.get("count"))), _num(v.get("bytes", v.get("bytes_saved")))
    if isinstance(v, (list, tuple)):
        return int(_num(v[0] if v else 0)), _num(v[1] if len(v) > 1 else 0)
    return int(_num(v)), 0


def summarize(data):
    """Valeurs calculées communes aux trois formats."""
    data = _dict(data)
    started, finished = _num(data.get("started"), None), _num(data.get("finished"), None)
    duration = (finished - started) if started and finished and finished >= started else 0
    total = _num(data.get("bytes_total"))
    speed = data.get("speed_mo_s")
    speed = _num(speed) if speed is not None else (total / duration / 1048576.0 if duration else 0)
    statuses = _dict(data.get("statuses"))
    cats = {}
    for name, v in _dict(data.get("per_category")).items():
        v = v if isinstance(v, dict) else {"count": v}
        cats[str(name)] = {"count": int(_num(v.get("count"))), "bytes": _num(v.get("bytes"))}
    files_total = data.get("files_total")
    if files_total is None:
        files_total = sum(c["count"] for c in cats.values())
    dup_count, dup_bytes = _duplicates(data.get("duplicates"))
    return {
        "source": str(data.get("source") or "—"), "dest": str(data.get("dest") or "—"),
        "mode": MODES.get(data.get("mode"), str(data.get("mode") or "—")),
        "started": started, "finished": finished, "duration": duration,
        "bytes_total": total, "files_total": int(_num(files_total)), "speed": speed,
        "statuses": {s: int(_num(statuses.get(s))) for s in STATUTS},
        "categories": sorted(cats.items(), key=lambda kv: (-kv[1]["bytes"], -kv[1]["count"], kv[0])),
        "repairs": [_dict(r) for r in _list(data.get("repairs"))],
        "locked": [_dict(r) for r in _list(data.get("locked"))],
        "skipped": [_dict(r) for r in _list(data.get("skipped"))],
        "dup_count": dup_count, "dup_bytes": dup_bytes,
        "log_tail": [str(l) for l in _list(data.get("log_tail"))],
    }


# ---------------------------------------------------------------------------
# TXT
# ---------------------------------------------------------------------------

def render_txt(s, generated):
    out = ["RAPPORT MOSAÏK", "=" * 60,
           "Généré le      : %s" % french_date(generated),
           "Mode           : %s" % s["mode"],
           "Source         : %s" % s["source"],
           "Destination    : %s" % s["dest"],
           "Début / fin    : %s / %s" % (french_date(s["started"]), french_date(s["finished"])),
           "Durée          : %s" % human_duration(s["duration"]),
           "Fichiers       : %d (%s)" % (s["files_total"], human_size(s["bytes_total"])),
           "Débit moyen    : %s Mo/s" % _fr_num(s["speed"]),
           "Statuts        : " + "  ".join("%s=%d" % (k, v) for k, v in s["statuses"].items()),
           "Doublons       : %d (%s économisés)" % (s["dup_count"], human_size(s["dup_bytes"])), ""]
    if s["categories"]:
        out.append("Par catégorie :")
        for name, c in s["categories"]:
            out.append("  %-18s %8d fichiers  %12s" % (name, c["count"], human_size(c["bytes"])))
        out.append("")
    sections = (("Réparations", s["repairs"], ("tool", "status", "cmd")),
                ("Éléments verrouillés ou chiffrés", s["locked"], ("source", "kind", "reason")),
                ("Éléments ignorés", s["skipped"], ("path", "reason")))
    for title, rows, keys in sections:
        if rows:
            out.append("%s (%d) :" % (title, len(rows)))
            for r in rows[:MAX_ROWS]:
                out.append("  - " + " | ".join(str(r.get(k, "")) for k in keys))
            if len(rows) > MAX_ROWS:
                out.append("  … et %d autres" % (len(rows) - MAX_ROWS))
            out.append("")
    if s["log_tail"]:
        out.append("Dernières lignes du journal :")
        out.extend("  " + l for l in s["log_tail"])
    return "\n".join(out).rstrip() + "\n"


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------

_CSS = """
*{box-sizing:border-box}
body{margin:0;background:#000000;color:#ffffff;font-family:"Poppins",system-ui,sans-serif;line-height:1.5}
main{max-width:1100px;margin:0 auto;padding:32px 20px 60px}
h1{margin:0 0 4px;font-size:2rem;font-weight:700}
h1 span{color:#26EFC5}
h2{font-size:1.15rem;color:#26EFC5;margin:0 0 14px;font-weight:600}
.sub{color:#9fb3ae;margin:0 0 24px;font-size:.92rem}
.panel{background:#0a1110;border:1px solid #16302b;border-radius:14px;padding:20px 22px;margin:0 0 18px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px;margin:0 0 18px}
.kpi{background:#0a1110;border:1px solid #16302b;border-radius:14px;padding:16px 18px}
.kpi b{display:block;font-size:1.6rem;color:#26EFC5;font-weight:700}
.kpi small{color:#9fb3ae;text-transform:uppercase;letter-spacing:.06em;font-size:.72rem}
dl{display:grid;grid-template-columns:max-content 1fr;gap:6px 18px;margin:0}
dt{color:#9fb3ae}dd{margin:0;word-break:break-all}
.bar-row{display:grid;grid-template-columns:170px 1fr 150px;gap:12px;align-items:center;margin:6px 0}
.bar{background:#12201e;border-radius:6px;height:12px;overflow:hidden}
.bar i{display:block;height:100%;background:#26EFC5;border-radius:6px}
.num{text-align:right;color:#cfe;font-variant-numeric:tabular-nums;font-size:.9rem}
table{width:100%;border-collapse:collapse;font-size:.9rem}
th{text-align:left;color:#9fb3ae;font-weight:500;border-bottom:1px solid #16302b;padding:6px 8px}
td{border-bottom:1px solid #111d1b;padding:6px 8px;vertical-align:top;word-break:break-all}
code,pre{font-family:ui-monospace,"Cascadia Mono","DejaVu Sans Mono",Consolas,monospace}
pre{background:#050908;border:1px solid #16302b;border-radius:10px;padding:14px;overflow:auto;
    font-size:.8rem;margin:0;white-space:pre-wrap;word-break:break-all;color:#d9f7f0}
.chips{display:flex;flex-wrap:wrap;gap:8px}
.chip{border-radius:999px;padding:4px 12px;font-size:.85rem;border:1px solid #16302b;background:#050908}
.s-OK{color:#26EFC5}.s-FIX{color:#7cc4ff}.s-DUP{color:#c9a7ff}.s-WARN{color:#ffcc66}.s-ERR{color:#ff6b6b}
.empty{color:#6f8a84;font-style:italic;margin:0}
footer{color:#6f8a84;font-size:.8rem;text-align:center;margin-top:30px}
@media (max-width:640px){.bar-row{grid-template-columns:1fr}.num{text-align:left}}
"""


def _e(v):
    return html.escape("" if v is None else str(v), quote=True)


def _status_class(v):
    v = str(v or "").upper()
    for s in STATUTS:
        if s in v:
            return "s-" + s
    return ""


def _table(rows, cols, empty):
    if not rows:
        return '<p class="empty">%s</p>' % _e(empty)
    head = "".join("<th>%s</th>" % _e(label) for _, label in cols)
    body = []
    for r in rows[:MAX_ROWS]:
        cells = []
        for key, _ in cols:
            val = r.get(key, "")
            if key == "status":
                cells.append('<td class="%s">%s</td>' % (_status_class(val), _e(val)))
            elif key in ("cmd", "path", "source"):
                cells.append("<td><code>%s</code></td>" % _e(val))
            else:
                cells.append("<td>%s</td>" % _e(val))
        body.append("<tr>%s</tr>" % "".join(cells))
    more = ""
    if len(rows) > MAX_ROWS:
        more = '<p class="empty">… et %d autres (voir le rapport JSON)</p>' % (len(rows) - MAX_ROWS)
    return "<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>%s" % (head, "".join(body), more)


def render_html(s, generated):
    kpis = (("Fichiers", "{:,}".format(s["files_total"]).replace(",", " ")),
            ("Volume", human_size(s["bytes_total"])),
            ("Durée", human_duration(s["duration"])),
            ("Débit moyen", "%s Mo/s" % _fr_num(s["speed"])))
    kpi_html = "".join('<div class="kpi"><small>%s</small><b>%s</b></div>' % (_e(k), _e(v)) for k, v in kpis)
    chips = "".join('<span class="chip %s">%s : %d</span>' % ("s-" + k, _e(STATUT_LIBELLE[k]), v)
                    for k, v in s["statuses"].items())
    if s["categories"]:
        top = max(max(c["bytes"] for _, c in s["categories"]), 1)
        top_count = max(max(c["count"] for _, c in s["categories"]), 1)
        bars = []
        for name, c in s["categories"]:
            pct = 100.0 * (c["bytes"] / top if any(x["bytes"] for _, x in s["categories"]) else c["count"] / top_count)
            bars.append('<div class="bar-row"><span>%s</span><div class="bar"><i style="width:%.1f%%"></i></div>'
                        '<span class="num">%d · %s</span></div>' % (_e(name), max(pct, 0.5), c["count"],
                                                                     _e(human_size(c["bytes"]))))
        cat_html = "".join(bars)
    else:
        cat_html = '<p class="empty">Aucune catégorie.</p>'
    dup_html = ('<p>%d doublon(s) exact(s) isolé(s) dans <code>_Doublons</code>, soit %s d\'espace économisé.</p>'
                % (s["dup_count"], _e(human_size(s["dup_bytes"])))) if s["dup_count"] else \
        '<p class="empty">Aucun doublon détecté.</p>'
    log_html = "<pre>%s</pre>" % _e("\n".join(s["log_tail"])) if s["log_tail"] else \
        '<p class="empty">Journal vide.</p>'
    sections = [
        ("Répartition par catégorie", cat_html),
        ("Réparations", _table(s["repairs"], (("tool", "Outil"), ("status", "Statut"), ("cmd", "Commande")),
                               "Aucune réparation lancée.")),
        ("Éléments verrouillés ou chiffrés", _table(s["locked"], (("source", "Source"), ("kind", "Type"),
                                                                  ("reason", "Motif")),
                                                    "Aucun élément verrouillé.")),
        ("Éléments ignorés", _table(s["skipped"], (("path", "Chemin"), ("reason", "Motif")),
                                    "Aucun élément ignoré.")),
        ("Doublons", dup_html),
        ("Dernières lignes du journal", log_html),
    ]
    body = "".join('<section class="panel"><h2>%s</h2>%s</section>' % (_e(t), c) for t, c in sections)
    info = ("<dl><dt>Mode</dt><dd>%s</dd><dt>Source</dt><dd><code>%s</code></dd>"
            "<dt>Destination</dt><dd><code>%s</code></dd><dt>Début</dt><dd>%s</dd><dt>Fin</dt><dd>%s</dd></dl>"
            % (_e(s["mode"]), _e(s["source"]), _e(s["dest"]), _e(french_date(s["started"])),
               _e(french_date(s["finished"]))))
    return ("<!DOCTYPE html>\n<html lang=\"fr\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>Rapport Mosaïk</title><style>%s</style></head><body><main>"
            "<h1>Rapport <span>Mosaïk</span></h1><p class=\"sub\">Généré le %s</p>"
            "<div class=\"kpis\">%s</div>"
            "<section class=\"panel\"><h2>Résumé</h2>%s<div class=\"chips\" style=\"margin-top:14px\">%s</div>"
            "</section>%s<footer>Mosaïk — logiciel libre de récupération de fichiers</footer>"
            "</main></body></html>\n" % (_CSS, _e(french_date(generated)), kpi_html, info, chips, body))


# ---------------------------------------------------------------------------
# Écriture
# ---------------------------------------------------------------------------

def _write(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def write_reports(out_dir, data, logger=None):
    """Écrit rapport_mosaik_<date>.html / .json / .txt dans out_dir. Renvoie {html, json, txt}."""
    data = dict(_dict(data))
    generated = time.time()
    os.makedirs(out_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(_num(data.get("finished"), None) or generated))
    base = os.path.join(out_dir, "rapport_mosaik_" + stamp)
    s = summarize(data)
    meta = {"generateur": "Mosaïk", "format": 1, "genere_le": generated,
            "genere_le_texte": french_date(generated), "duree_s": round(s["duration"], 3),
            "debit_mo_s": round(s["speed"], 3), "volume_lisible": human_size(s["bytes_total"])}
    payload = dict(data)
    payload["_meta"] = meta
    paths = {"html": base + ".html", "json": base + ".json", "txt": base + ".txt"}
    try:
        _write(paths["json"], json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        _write(paths["txt"], render_txt(s, generated))
        _write(paths["html"], render_html(s, generated))
    except OSError as e:
        if logger:
            logger.err("RAPPORT", "Échec de l'écriture des rapports dans %s : %s" % (out_dir, e))
        raise
    if logger:
        logger.ok("RAPPORT", "Rapports écrits → %s.{html,json,txt}" % base,
                  fichiers=s["files_total"], volume=human_size(s["bytes_total"]))
    return paths
