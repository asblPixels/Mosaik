"""Registre des fonctions Pro : (identifiant, nom, catégorie, palier)."""

FEATURES = [
    ("ultra_turbo", "Moteur Ultra Turbo (image disque : compression et empreintes sur tous les cœurs)", "Récupération", "pro"),
    ("dechiffrement", "Déverrouillage et déchiffrement (BitLocker, LUKS, VeraCrypt)", "Récupération", "pro"),
    ("raid_nas", "RAID et NAS", "Récupération", "pro"),
    ("telephones", "Copier depuis un téléphone ou une tablette", "Récupération", "pro"),
    ("clonage", "Clonage de disque", "Disques", "pro"),
    ("partitions", "Découpage et formatage", "Disques", "pro"),
    ("surveillance", "Surveillance CPU, RAM et température", "Système", "pro"),
    ("outils", "Gestionnaire d'outils", "Système", "pro"),
    ("destruction", "Destruction certifiée NIST 800-88", "Effacement", "pro"),
    ("certificat_logo", "Certificats au nom et au logo de l'atelier", "Effacement", "pro"),
]

# Fonctions déjà livrées (les autres s'affichent « Bientôt »).
PRETS = {"certificat_logo", "clonage", "dechiffrement", "destruction", "outils", "partitions", "raid_nas", "surveillance", "telephones", "ultra_turbo"}

_TIER = {f[0]: f[3] for f in FEATURES}


def allowed(feature_id):
    """Mosaïk 6 : tous les outils sont gratuits et disponibles."""
    return feature_id in _TIER
