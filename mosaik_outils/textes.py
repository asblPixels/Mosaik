"""Textes des outils avancés de Mosaïk (français). """

T = {
    # Écran « Mosaïk Pro »
    "titre": "Mosaïk Pro",
    "aide_cadenas": "Outil avancé de Mosaïk, gratuit.",
    "err_inconnue": "Une erreur inattendue est survenue. Mosaïk Basic reste utilisable.",
    "dest_mention": ("Ce certificat atteste du procédé appliqué et vérifié par l'émetteur, conformément aux lignes "
                     "directrices NIST SP 800-88 (modèle de certificat de l'annexe G, Rev. 1). Il est établi par "
                     "l'émetteur sous sa propre responsabilité : il n'est délivré ni par le NIST ni par une "
                     "autorité publique. L'empreinte SHA-256 et le numéro se vérifient dans le registre de "
                     "l'émetteur."),
    "dest_etapes": [
        {"id": "identification", "titre": "1. Identification",
         "aide": "Modèle, numéro de série, capacité et santé SMART sont lus sur le disque.",
         "champs": [["device", "Disque", "Le disque entier à détruire (jamais le disque système)."],
                    ["inventaire", "N° d'inventaire", "Facultatif : numéro d'étiquette du client ou de l'atelier."],
                    ["origine", "Origine", "Facultatif : PC ou personne d'où provient le disque."],
                    ["photo", "Photo du support", "Facultatif : chemin d'une photo PNG ou JPEG du disque."]]},
        {"id": "purge", "titre": "2. Purge logicielle",
         "aide": "Effacement de Mosaïk Basic, vérifié par échantillons. Sous Linux, les zones cachées HPA et DCO "
                 "sont retirées d'abord si hdparm est installé.",
         "champs": [["method", "Méthode", "La plus sûre est proposée en premier."],
                    ["confirm", "Confirmation", "Tapez exactement la phrase affichée : EFFACER <n° de série>."],
                    ["motif", "Purge impossible", "Disque mort ou illisible : indiquez pourquoi, la destruction "
                                                  "physique reste certifiée."]]},
        {"id": "physique", "titre": "3. Destruction physique",
         "aide": "Déclarez la destruction réalisée : elle figure telle quelle sur le certificat.",
         "champs": [["methode", "Méthode", "Perçage, broyage, démagnétisation, désintégration ou autre."],
                    ["precision", "Précision", "Facultatif : nombre de trous, taille des fragments…"],
                    ["photo", "Photo après destruction", "Facultatif : chemin d'une photo PNG ou JPEG."],
                    ["operateur", "Opérateur", "Personne qui a détruit le support."],
                    ["temoin", "Témoin", "Facultatif : personne présente lors de la destruction."],
                    ["date", "Date et heure", "Laissez vide pour maintenant."]]},
        {"id": "certificat", "titre": "4. Certificat",
         "aide": "Un PDF au modèle de l'annexe G de NIST SP 800-88, numéroté et inscrit au registre.",
         "champs": [["destination", "Destination du support", "Recyclage, retour client…"],
                    ["emetteur", "Émetteur", "Nom, adresse, TVA, logo PNG et signataire : personnalisables avec "
                                             "Mosaïk Pro Technicien. Sinon : Pixel's ASBL."]]},
    ],
}
