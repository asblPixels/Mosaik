"""Recherche bornée d'adresses e-mail et d'URL dans une image, en lecture seule."""
import os
import re

ECRAN = {
    "titre": "Rechercher des adresses et liens",
    "aide": "Analyse une image en lecture seule. Les résultats indiquent les octets d'origine. Une correspondance doit être vérifiée.",
    "champs": [{"id": "source", "label": "Image à analyser", "type": "text",
                "aide": "Chemin d'un fichier image lisible."}],
    "actions": [{"id": "analyser", "label": "Rechercher", "aide": "Recherche jusqu'à 1 000 correspondances."}],
}
PATTERN = re.compile(rb"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}|https?://[^\x00-\x20<>\x7f-\xff]{1,512}")
BLOCK = 1024 * 1024
OVERLAP = 1024
MAX_SCAN = 256 * BLOCK


def rechercher(path):
    results = []
    carry = b""
    position = 0
    with open(path, "rb") as source:
        if not os.path.isfile(path):
            raise ValueError("Sélectionnez un fichier image.")
        while position < MAX_SCAN:
            block = source.read(min(BLOCK, MAX_SCAN - position))
            final = not block
            data = carry + block
            base = position - len(carry)
            boundary = len(data) if final else max(0, len(data) - OVERLAP)
            for match in PATTERN.finditer(data):
                if match.start() >= boundary:
                    break
                if not final and match.end() > boundary:
                    boundary = match.start()
                    break
                results.append({"offset": base + match.start(),
                                "type": "url" if match[0].startswith(b"http") else "email",
                                "valeur": match[0].decode("ascii")})
                if len(results) >= 1000:
                    return {"resultats": results, "limite": True}
            if final:
                return {"resultats": results, "limite": False}
            carry = data[boundary:]
            position += len(block)
        return {"resultats": results, "limite": True}


def action(nom, valeurs):
    if nom != "analyser":
        return {"ok": False, "message": "Action inconnue."}
    try:
        resultat = rechercher(str(valeurs.get("source") or ""))
    except (OSError, ValueError) as exc:
        return {"ok": False, "message": str(exc)}
    lignes = ["%d | %s | %s" % (r["offset"], r["type"], r["valeur"]) for r in resultat["resultats"]]
    return {"ok": True, "message": "%d correspondance(s).%s" % (
        len(lignes), " Limite atteinte, analyse incomplète." if resultat["limite"] else ""),
        "details": "\n".join(lignes), **resultat}
