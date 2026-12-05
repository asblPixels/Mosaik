"""Textes des outils avancés de Mosaïk (français). Les textes de licence ne servent plus depuis la 6.0."""

T = {
    # Écran « Mosaïk Pro »
    "titre": "Mosaïk Pro",
    "intro": "Les outils avancés de Mosaïk. Mosaïk Basic reste gratuit et fonctionne sans clé.",
    "etat_aucun": "Mosaïk Pro n'est pas activé.",
    "etat_essai": "Essai gratuit : {n} jour{s} restant{s}.",
    "etat_essai_expire": "L'essai gratuit est terminé. Mosaïk Basic reste disponible.",
    "etat_pro": "Mosaïk Pro est activé sur ce PC.",
    "etat_technicien": "Mosaïk Pro Technicien est activé sur ce PC.",
    "etat_invalide": "Clé non reconnue. Les outils Pro sont désactivés.",
    "etat_revoquee": "Cette clé a été désactivée. Contactez Pixel's ASBL si c'est une erreur.",
    "grace_finie": "Connectez ce PC à Internet pour revalider votre clé.",
    "champ_cle": "Clé de licence",
    "placeholder_cle": "XXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXX",
    "btn_essayer": "Essayer 15 jours",
    "btn_activer": "Activer",
    "btn_acheter": "Acheter",
    "btn_desactiver": "Désactiver ce PC",
    "offre_pro": "Mosaïk Pro — 49 € TTC, à vie, jusqu'à 3 PC.",
    "offre_lancement": "Offre de lancement : 39 € et 119 € pendant le premier mois.",
    # Info-bulles
    "aide_cle": "La clé figure dans l'e-mail de confirmation de votre achat.",
    "aide_desactiver": "Libère ce PC pour utiliser votre clé sur un autre ordinateur.",
    "aide_essai": "Tous les outils Pro pendant 15 jours, sans carte bancaire.",
    "aide_cadenas": "Outil avancé de Mosaïk, gratuit.",
    "aide_hors_ligne": "La clé fonctionne hors ligne. Une vérification a lieu quand Internet est disponible.",
    # Messages
    "ok_active": "Clé activée. Merci pour votre soutien à Pixel's ASBL !",
    "ok_desactive": "Ce PC a été désactivé.",
    "err_vide": "Saisissez votre clé de licence.",
    "err_cle": "Cette clé n'est pas valide. Vérifiez-la et réessayez.",
    "err_limite": "Cette clé est déjà utilisée sur le nombre maximal de PC. Désactivez d'abord un autre PC.",
    "err_produit": "Cette clé ne correspond pas à Mosaïk Pro.",
    "err_reseau": "Impossible de joindre le serveur de licences. Vérifiez votre connexion et réessayez.",
    "err_config": "La vente de Mosaïk Pro n'est pas encore ouverte.",
    "err_inconnue": "Une erreur inattendue est survenue. Mosaïk Basic reste utilisable.",
    "err_verrou": "Outil indisponible.",
    # Destruction certifiée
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
