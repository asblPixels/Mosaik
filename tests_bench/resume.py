"""Résumé lisible du banc d'essai : transforme le JSON écrit par conftest.py en Markdown
(pour $GITHUB_STEP_SUMMARY). Usage : python3 tests_bench/resume.py resultats.json >> "$GITHUB_STEP_SUMMARY"
Bibliothèque standard uniquement ; ne lève jamais sur un JSON absent ou incomplet."""
import json
import sys

ICONES = {"passed": "OK", "failed": "ÉCHEC", "skipped": "ignoré"}
ORDRE = ("failed", "passed", "skipped")


def _cellule(texte, n=160):
    t = " ".join(str(texte).split()).replace("|", "/")
    return t if len(t) <= n else t[:n - 1] + "…"


def _scenario(nodeid):
    nom = nodeid.split("::", 1)[-1]
    fichier = nodeid.split("::", 1)[0].rsplit("/", 1)[-1]
    return "%s — %s" % (fichier.replace("test_bench_", "").replace(".py", ""), nom)


def rendre(data):
    """Markdown du résumé à partir du dictionnaire de conftest.pytest_sessionfinish."""
    res = (data or {}).get("resultats") or []
    comptes = {k: sum(1 for r in res if r.get("resultat") == k) for k in ORDRE}
    L = ["## Banc d'essai Mosaïk — disques virtuels", ""]
    if not res:
        return "\n".join(L + ["Aucun résultat (banc désactivé, ou aucun test collecté).", ""])
    L.append("**%d OK, %d échec(s), %d ignoré(s)** — noyau %s, Python %s, %s" % (
        comptes["passed"], comptes["failed"], comptes["skipped"], data.get("noyau", "?"), data.get("python", "?"),
        "root" if data.get("root") else "SANS droits root (la plupart des scénarios sont ignorés)"))
    L += ["", "| Scénario | Résultat | Durée | Détail |", "|---|---|---|---|"]
    for r in sorted(res, key=lambda r: (ORDRE.index(r["resultat"]) if r.get("resultat") in ORDRE else 9, r.get("id", ""))):
        mesures = "; ".join("%s : %s" % (k, v) for k, v in r.get("mesures") or [])
        detail = r.get("detail") or ""
        L.append("| %s | %s | %.1f s | %s |" % (_cellule(_scenario(r.get("id", "?")), 90), ICONES.get(r.get("resultat"), "?"),
                                              r.get("duree") or 0, _cellule("; ".join(x for x in (detail, mesures) if x))))
    echecs = [r for r in res if r.get("resultat") == "failed"]
    if echecs:
        L += ["", "### Échecs", ""] + ["- `%s` : %s" % (r["id"], _cellule(r.get("detail"), 400)) for r in echecs]
    outils = data.get("outils") or {}
    L += ["", "### Outils du runner", "", "| Outil | Version |", "|---|---|"]
    L += ["| %s | %s |" % (k, _cellule(v) if v else "absent") for k, v in sorted(outils.items())]
    L.append("")
    return "\n".join(L)


def main(argv):
    try:
        with open(argv[1], encoding="utf-8") as f:
            data = json.load(f)
    except (IndexError, OSError, ValueError):
        data = {}
    sys.stdout.write(rendre(data))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
