"""Liste des outils avancés : (identifiant, nom, catégorie, palier). Tous gratuits depuis la 6.0."""

FEATURES = [
    ("artefacts", "Adresses et liens dans une image", "Récupération", "pro"),
    ("ultra_turbo", "Moteur Ultra Turbo (image disque : compression et empreintes sur tous les cœurs)", "Récupération", "pro"),
    ("dechiffrement", "Déverrouillage et déchiffrement (BitLocker, LUKS, VeraCrypt)", "Récupération", "pro"),
    ("raid_nas", "RAID et NAS", "Récupération", "pro"),
    ("journal_usn", "Fichiers supprimés récemment (journal des modifications NTFS)", "Récupération", "pro"),
    ("telephones", "Copier depuis un téléphone ou une tablette", "Récupération", "pro"),
    ("reparation", "Réparer des fichiers abîmés (photos, vidéos, Office, ZIP, PDF)", "Récupération", "pro"),
    ("demarrage", "Réparer un Windows qui ne démarre plus (démarrage, disque, mise à jour bloquée)", "Disques", "pro"),
    ("clonage", "Clonage de disque", "Disques", "pro"),
    ("partitions", "Découpage et formatage", "Disques", "pro"),
    ("surveillance", "Surveillance CPU, RAM et température", "Système", "pro"),
    ("outils", "Gestionnaire d'outils", "Système", "pro"),
    ("destruction", "Destruction certifiée NIST 800-88", "Effacement", "pro"),
    ("certificat_logo", "Certificats au nom et au logo de l'atelier", "Effacement", "pro"),
]
PRETS = {f[0] for f in FEATURES}      # compatibilité : tous livrés
