# Feuille de route Mosaïk 17 → 19

Mosaïk 16.1.0 est publiée : récupération des fichiers supprimés sur 15 systèmes de fichiers (plus de 30 reconnus) et recherche de 420 formats par signature, imagerie des disques instables, RAID, disques chiffrés, effacement certifié, et deux clés de secours (Linux et Windows PE) qui savent aussi réparer un Windows qui ne démarre plus.

Cette feuille de route liste les travaux **proposés**. Une case n’est cochée que lorsque le critère est vérifié. Les identifiants (M17-01…) servent à les citer dans les commits, PR et notes de version.

**Principes valables pour chaque version**

- La source n’est jamais écrite : lecture seule partout, réparations sur copie ou après une phrase de confirmation et une sauvegarde.
- Tout se fait sur l’appareil, sans envoi de données.
- Chaque fonction a ses tests automatiques ; le banc d’essai hebdomadaire ne régresse pas.
- Les limites sont écrites honnêtement dans la documentation, jusqu’à la recette sur du vrai matériel.
- Licences et crédits des outils tiers tenus à jour (`LICENCES-TIERS.md`).

---

## V17 — « Secours éprouvé » : passer de la simulation au vrai matériel

Les clés de secours et la réparation du démarrage n’ont été vérifiées que sur des disques reconstitués et par lecture du code (voir [SECOURS.md](SECOURS.md), « Limites, honnêtement »). La V17 les rend vérifiables.

### Clés de secours

- [ ] **M17-01 — ISO Windows PE construite par GitHub** : lancer le workflow « Clé de secours Windows PE », corriger ce qui casse, joindre l’ISO et sa somme SHA-256 à la release. Critère : ISO produite sans intervention manuelle, somme publiée.
- [ ] **M17-02 — Clé Linux démarrée en machine virtuelle** : construire la clé avec `make-rescue-usb.sh` sur une image Debian live officielle, la démarrer dans QEMU en UEFI **et** en BIOS. Critère : test automatique qui constate l’ouverture de Mosaïk et les disques internes en lecture seule.
- [ ] **M17-03 — Clé Windows PE démarrée en machine virtuelle** : démarrer l’ISO de M17-01 dans QEMU (UEFI). Critère : menu de secours affiché, Mosaik.exe ouvert, disque interne verrouillé.
- [ ] **M17-04 — Mosaik.exe sous Windows PE** : vérifier la décompression PyInstaller en mémoire et l’interface. Prévoir un repli si aucun navigateur portable ne démarre (interface minimale ou ligne de commande guidée).
- [ ] **M17-05 — Image live incomplète détectée à la création** : `make-rescue-usb.sh` vérifie Python 3.8+, un navigateur, `efibootmgr` et `ntfs-3g` dans l’image choisie et refuse une image minimale en expliquant quoi prendre.
- [ ] **M17-06 — Persistance sans manipulation** : entrée « Mosaïk (avec persistance) » ajoutée au menu de démarrage de la clé ; fonctionnement de la couche `upper/` de `casper` confirmé sur Ubuntu.
- [ ] **M17-07 — Disques USB externes cohérents** : même règle sur les deux clés (aujourd’hui verrouillés sous Linux s’ils se disent « non amovibles », laissés modifiables sous Windows PE) ; choix explicite « Utiliser ce disque comme destination » qui le déverrouille.

### Réparation du démarrage

- [ ] **M17-08 — Recette sur de vrais PC en panne** : partition EFI vidée, entrée UEFI disparue, MBR effacé, NTFS « sale », mise à jour bloquée, veille prolongée. Critère : six pannes réparées sur au moins deux PC (un UEFI récent, un ancien en BIOS), procès-verbal dans `docs/`.
- [ ] **M17-09 — Enchaînement Windows PE exécuté** : `chkdsk`, `DISM /RevertPendingActions`, `bcdboot`, `sfc` hors ligne lancés par Mosaïk dans la VM de M17-03 sur un Windows volontairement cassé.
- [ ] **M17-10 — Journal de réparation remis au client** : chaque réparation produit un compte rendu lisible (ce qui a été trouvé, fait, sauvegardé, comment revenir en arrière), joint au rapport client existant.

### Distribution

- [ ] **M17-11 — Installeur Windows signé** : signature de `Mosaik-Setup.exe` (aujourd’hui non signé : SmartScreen avertit), sommes SHA-256 de tous les fichiers publiées avec chaque release et procédure de vérification documentée.
- [ ] **M17-12 — Avertissement de mise à jour** : Mosaïk indique qu’une nouvelle version existe (lecture de la dernière release, désactivable, jamais de téléchargement silencieux).

**Critère de sortie V17** : cases cochées ou explicitement reportées, recette physique M17-08 réussie.

---

## V18 — « Récupérer plus, plus sûrement »

### Récupération

- [ ] **M18-01 — Réassemblage des vidéos fragmentées** : étendre le réassemblage vérifié (aujourd’hui PNG, JPEG, Office/ZIP, GZIP) aux MP4/MOV et aux PDF. Critère : banc d’essai avec vidéos fragmentées, contenu identique à l’original (SHA-256).
- [ ] **M18-02 — Fichiers ReFS** : passer de « reconnu » à « fichiers listés et copiés » pour les volumes ReFS lisibles (Windows Server, Espaces de stockage).
- [ ] **M18-03 — Sauvegardes de téléphone** : lire les sauvegardes iPhone/iPad déjà présentes sur un ordinateur (Finder/iTunes, non chiffrées puis chiffrées avec le mot de passe connu) et en extraire photos, messages et contacts, en lecture seule.
- [ ] **M18-04 — Chances de récupération sur SSD** : prendre en compte TRIM et l’état du disque dans l’estimation des chances, avec une phrase claire (« ce SSD efface les données supprimées : les chances sont faibles »).
- [ ] **M18-05 — Reprise automatique** : une analyse ou une imagerie interrompue (coupure, déconnexion) propose de reprendre au point exact au prochain lancement.

### Fiabilité

- [ ] **M18-06 — Disques réels dans le banc** : ajouter au banc hebdomadaire des images de vrais supports (clés, cartes SD, disques formatés par Windows, macOS et Android), libres de droits et sans données personnelles.
- [ ] **M18-07 — Résultats du banc publiés** : chaque release indique le taux de fichiers retrouvés à l’identique par système de fichiers, comparé à la version précédente.

---

## V19 — « Atelier »

- [ ] **M19-01 — File d’attente de disques** : plusieurs supports traités l’un après l’autre (imagerie, analyse, effacement), avec un rapport par disque.
- [ ] **M19-02 — Fiche d’intervention** : client, appareil, symptômes, actions, résultat, signature ; reprise dans le rapport client et le certificat d’effacement.
- [ ] **M19-03 — Traductions complètes** : français, anglais et néerlandais sans texte manquant (test automatique), documentation principale en anglais et néerlandais.
- [ ] **M19-04 — Accessibilité** : navigation complète au clavier, lecteur d’écran (NVDA, Orca), contrastes vérifiés dans les deux thèmes.

---

## Qualité et nettoyage (en continu)

- [ ] **MQ-01** — Dater ou clore la section « Développement en cours » du CHANGELOG.
- [ ] **MQ-02** — Portage Rust : décider (poursuivre avec un premier module mesuré, ou retirer la mention du CHANGELOG).
- [ ] **MQ-03** — Chaque limite écrite « pas encore testé » dans `SECOURS.md` est soit levée par la V17, soit maintenue avec sa raison.
