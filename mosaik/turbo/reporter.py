"""Rapport final synthétique : HTML (autonome), JSON et TXT."""
import datetime
import html
import json
import os


def human(n):
    n = float(n or 0)
    for u in ("o", "Ko", "Mo", "Go", "To"):
        if n < 1024 or u == "To":
            return ("%d %s" if u == "o" else "%.1f %s") % (n, u)
        n /= 1024


def build(data):
    """Complète les champs calculés (débit, durée lisible)."""
    d = dict(data)
    dur = max(float(d.get("duration") or 0), 1e-6)
    d["throughput_mb_s"] = round((d.get("bytes") or 0) / dur / 1e6, 2)
    d.setdefault("generated_at", datetime.datetime.now().isoformat(timespec="seconds"))
    return d


def to_txt(d):
    L = ["RAPPORT MOSAÏK", "=" * 60,
         "Source        : %s" % d.get("source", ""),
         "Destination   : %s" % d.get("dest", ""),
         "Date          : %s" % d.get("generated_at", ""),
         "Méthode       : %s" % d.get("method", ""),
         "Durée         : %.1f s" % float(d.get("duration") or 0),
         "Volume trié   : %s (%d fichiers)" % (human(d.get("bytes")), d.get("files", 0)),
         "Débit         : %.2f Mo/s" % d.get("throughput_mb_s", 0),
         "Doublons      : %d (%s)" % (d.get("duplicates", 0), human(d.get("dup_bytes"))),
         "Ext. corrigées: %d" % d.get("fixed", 0),
         "Erreurs       : %d" % d.get("errors", 0), "", "Répartition par catégorie :"]
    for cat, v in sorted((d.get("by_category") or {}).items(), key=lambda kv: -kv[1]["count"]):
        L.append("  %-18s %7d  %10s" % (cat, v["count"], human(v["bytes"])))
    if d.get("repairs"):
        L += ["", "Vérifications / réparations :"]
        L += ["  [%s] %s %s (%s)" % (r["status"], r["fs"], r["action"], r["target"]) for r in d["repairs"]]
    if d.get("locked"):
        L += ["", "Éléments verrouillés / chiffrés (non traités) :"]
        L += ["  [%s] %s (%s)" % (x["status"], x.get("device"), x.get("kind")) for x in d["locked"]]
    if d.get("ignored"):
        L += ["", "Éléments ignorés :"] + ["  %s" % x for x in d["ignored"]]
    if d.get("sector"):
        s = d["sector"]
        L += ["", "Lecture secteur : lus %s · HS %s · restants %s · .map %s" % (
            human(s.get("done")), human(s.get("bad")), human(s.get("todo")), s.get("map", ""))]
    L += ["", "Journal : %s" % "  ".join("%s=%d" % kv for kv in (d.get("log_counters") or {}).items())]
    return "\n".join(L) + "\n"


def to_html(d):
    e = lambda x: html.escape(str(x if x is not None else ""))  # noqa: E731
    cats = sorted((d.get("by_category") or {}).items(), key=lambda kv: -kv[1]["count"])
    total = max(1, d.get("files") or 0)
    rows = "".join(
        "<tr><td>%s</td><td class=n>%d</td><td class=n>%s</td><td><div class=bar><i style='width:%.1f%%'></i></div></td></tr>"
        % (e(c), v["count"], e(human(v["bytes"])), 100.0 * v["count"] / total) for c, v in cats)

    def kpi(label, value):
        return "<div class=k><b>%s</b><span>%s</span></div>" % (e(value), e(label))

    def lst(title, items):
        if not items:
            return ""
        return "<h2>%s</h2><ul>%s</ul>" % (e(title), "".join("<li>%s</li>" % e(i) for i in items))

    repairs = ["[%s] %s — %s (%s)" % (r["status"], r["fs"], r["action"], r["target"]) for r in d.get("repairs") or []]
    locked = ["[%s] %s (%s)" % (x["status"], x.get("device"), x.get("kind")) for x in d.get("locked") or []]
    return """<!doctype html><html lang=fr><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>Rapport Mosaïk</title><style>
:root{--bg:#121110;--card:#1c1a18;--ink:#ece6df;--mute:#a39a90;--cu:#d97736;--sage:#5ea379;--line:#2c2926}
@media (prefers-color-scheme:light){:root{--bg:#f6f3ef;--card:#fff;--ink:#1d1b19;--mute:#6b635b;--line:#e4ddd5}}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,sans-serif;padding:24px 16px}
main{max-width:900px;margin:auto}h1{font-size:24px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 8px}
.m{color:var(--mute);font-size:13px;word-break:break-all}.g{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:18px 0}
.k{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px}.k b{display:block;font-size:20px;font-variant-numeric:tabular-nums}
.k span{color:var(--mute);font-size:12px}table{width:100%%;border-collapse:collapse;background:var(--card);border-radius:10px;overflow:hidden}
td,th{padding:8px 10px;border-bottom:1px solid var(--line);text-align:left}.n{text-align:right;font-variant-numeric:tabular-nums}
.bar{height:6px;background:var(--line);border-radius:3px;min-width:60px}.bar i{display:block;height:100%%;background:var(--cu);border-radius:3px}
ul{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 10px 10px 28px;font:13px ui-monospace,monospace}
</style></head><body><main><h1>Rapport Mosaïk</h1>
<div class=m>Source : %s<br>Destination : %s<br>Généré le %s · méthode : %s</div>
<div class=g>%s</div><h2>Répartition par catégorie</h2>
<table><tr><th>Catégorie</th><th class=n>Fichiers</th><th class=n>Volume</th><th></th></tr>%s</table>
%s%s%s</main></body></html>""" % (
        e(d.get("source")), e(d.get("dest")), e(d.get("generated_at")), e(d.get("method")),
        kpi("fichiers triés", d.get("files", 0)) + kpi("volume", human(d.get("bytes"))) +
        kpi("débit Mo/s", "%.2f" % d.get("throughput_mb_s", 0)) + kpi("doublons isolés", d.get("duplicates", 0)) +
        kpi("extensions corrigées", d.get("fixed", 0)) + kpi("erreurs", d.get("errors", 0)),
        rows or "<tr><td colspan=4>Aucun fichier</td></tr>",
        lst("Vérifications / réparations", repairs), lst("Éléments verrouillés / chiffrés", locked),
        lst("Éléments ignorés", d.get("ignored")))


def write(dest_dir, data, basename="mosaik_rapport"):
    d = build(data)
    os.makedirs(dest_dir, exist_ok=True)
    paths = {}
    for ext, fn in (("json", lambda x: json.dumps(x, ensure_ascii=False, indent=2)), ("txt", to_txt), ("html", to_html)):
        p = os.path.join(dest_dir, "%s.%s" % (basename, ext))
        with open(p, "w", encoding="utf-8") as f:
            f.write(fn(d))
        paths[ext] = p
    return paths
