#!/usr/bin/env python3
"""Télécharge LibreHardwareMonitor (dernière release officielle), vérifie son SHA-256 d'après le champ
`digest` de l'API GitHub et extrait la bibliothèque (licence MPL-2.0) dans un dossier lhm/.

Usage : telecharger_lhm.py DOSSIER_SORTIE   (utilise `gh api` ; échec si l'empreinte est absente ou différente)
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.request
import zipfile

DEPOT = "LibreHardwareMonitor/LibreHardwareMonitor"
ASSET = "LibreHardwareMonitor.zip"          # build .NET Framework 4.7.2 (PowerShell 5.1 de Windows 10)
INDISPENSABLES = ("LibreHardwareMonitorLib.dll", "HidSharp.dll")
EXCLUS = re.compile(r"^(OxyPlot|Aga\.Controls|Microsoft\.Win32\.TaskScheduler|LibreHardwareMonitor\.dll$)", re.I)


def choisir_asset(release, nom=ASSET):
    """(url, sha256) de l'asset de la release ; ValueError si absent ou sans empreinte sha256 valide."""
    for a in release.get("assets") or []:
        if a.get("name") == nom:
            m = re.fullmatch(r"sha256:([0-9a-fA-F]{64})", str(a.get("digest") or ""))
            if not m:
                raise ValueError("empreinte sha256 absente pour " + nom)
            url = a.get("browser_download_url") or ""
            if not url.startswith("https://github.com/" + DEPOT + "/releases/download/"):
                raise ValueError("URL de téléchargement inattendue")
            return url, m.group(1).lower()
    raise ValueError("asset introuvable : " + nom)


def verifier(chemin, attendu):
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    if h.hexdigest() != attendu.lower():
        raise ValueError("SHA-256 différent : %s au lieu de %s" % (h.hexdigest(), attendu))


def extraire(zip_path, sortie):
    """Extrait les DLL utiles (à plat) et les licences ; ValueError si un fichier indispensable manque."""
    os.makedirs(sortie, exist_ok=True)
    pris = []
    with zipfile.ZipFile(zip_path) as z:
        for n in z.namelist():
            base = os.path.basename(n)
            if not base or n.endswith("/") or base != os.path.basename(base):
                continue
            dll = base.lower().endswith(".dll") and not EXCLUS.match(base)
            lic = re.match(r"(LICENSE|COPYING|NOTICE)", base, re.I) is not None
            if dll or lic:
                with open(os.path.join(sortie, base), "wb") as f:
                    f.write(z.read(n))
                pris.append(base)
    for need in INDISPENSABLES:
        if need not in pris:
            raise ValueError("absent de l'archive : " + need)
    return sorted(pris)


def main(sortie):
    release = json.loads(subprocess.check_output(["gh", "api", "repos/%s/releases/latest" % DEPOT]))
    url, sha = choisir_asset(release)
    zip_path = os.path.join(os.path.dirname(os.path.abspath(sortie)), "lhm-release.zip")
    urllib.request.urlretrieve(url, zip_path)
    verifier(zip_path, sha)
    print("LibreHardwareMonitor %s : SHA-256 vérifié (%s)" % (release.get("tag_name"), sha))
    pris = extraire(zip_path, sortie)
    if not any(re.match(r"(LICENSE|COPYING)", p, re.I) for p in pris):
        # l'archive du programme ne contient pas toujours la licence : on prend celle du dépôt à l'étiquette publiée
        tag = str(release.get("tag_name", ""))
        if not re.fullmatch(r"[\w.\-]+", tag):
            raise ValueError("étiquette inattendue")
        urllib.request.urlretrieve("https://raw.githubusercontent.com/%s/%s/LICENSE" % (DEPOT, tag),
                                   os.path.join(sortie, "LICENSE-LibreHardwareMonitor.txt"))
        pris.append("LICENSE-LibreHardwareMonitor.txt")
    os.remove(zip_path)
    print("lhm/ :", ", ".join(pris))


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception as e:
        print("ECHEC LibreHardwareMonitor :", e, file=sys.stderr)
        sys.exit(1)
