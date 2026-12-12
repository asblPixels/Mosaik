# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [16.1.0] - 2026-12-12

- **Réparer un Windows qui ne démarre plus**, depuis la clé de secours Linux, la clé Windows PE (choix 8 du menu) ou l'outil « Réparer un Windows qui ne démarre plus » de l'interface (`mosaik demarrage` en ligne de commande). Diagnostic sans rien écrire, puis réparations après la phrase « REPARER WINDOWS », chacune précédée d'une sauvegarde :
  - depuis Linux : fichiers de démarrage UEFI recopiés depuis Windows (et chemin de secours `\EFI\Boot\bootx64.efi`), entrée « Windows Boot Manager » recréée et remise en premier, code MBR et partition active rétablis sur les anciens PC en mode BIOS, NTFS corrigé par ntfsfix avec chkdsk programmé au démarrage, veille prolongée supprimée seulement avec la phrase « SUPPRIMER LA VEILLE » ;
  - depuis Windows PE : chkdsk /f, mise à jour bloquée annulée (DISM /RevertPendingActions), démarrage recréé (bcdboot), fichiers système réparés (sfc hors ligne) ; seul le disque de Windows est déverrouillé, puis reverrouillé.
- Ce que Linux ne sait pas faire (BCD absent, fichiers système de Windows) est signalé avec la marche à suivre sur la clé Windows PE ; un Windows chiffré par BitLocker est signalé, jamais modifié.

## [16.0.0] - 2026-12-09

- Hub conforme à la direction visuelle approuvée : cartes neutres horizontales, regroupement par usage, descriptions et sélection bleue.
- Retour « Tous les outils » disponible dans les pages et fenêtres des outils.
- Maintien du numéro de version dans le splash et du ï rouge signalant une tâche active.

## [15.0.0] - 2026-12-09

- Accueil par cartes avec recherche et explications françaises des actions.
- Numéro de version en grand dans le splash.
- ï rouge vif et animation pendant une tâche active.
- Recherche bornée d’adresses e-mail et de liens dans une image.
- Cette version couvre les fonctions ci-dessus. Le portage Rust et les autres moteurs envisagés restent en développement.

## [14.0.0] - 2026-12-09

- Navigation en grandes cartes pastel, reflets au survol, sélection visible et recherche des outils.
- Annonces vocales désactivées, bips réglables.
- Recherche profonde combinant métadonnées et signatures, tous formats et petits fichiers.
- Récupération des fichiers vides identifiables et meilleure détection des clusters NTFS réutilisés.
- Contrôle de la destination avant sa création et dossiers de récupération distincts.
- Extraction The Sleuth Kit distinguant les résultats partiels et les fichiers existants.

## Développement en cours

- **Couverture de la récupération** · La Recherche profonde associe noms d’origine et signatures, sélectionne tous les formats et conserve aussi les petits fichiers. Le moteur intégré restitue les fichiers vides identifiables sur FAT, exFAT et NTFS.
- **Fiabilité des résultats** · La vérification NTFS parcourt toute la portion du fragment couverte par le bitmap. The Sleuth Kit respecte l’option des fichiers existants et distingue les extractions partielles.
- **Protection des supports** · Imagerie et récupération contrôlent la destination avant sa création. Chaque récupération dispose de son propre dossier. Une sortie inutilisable laisse la tâche dans un état permettant de relancer.
- **Interface** · L’imagerie sépare la source en lecture seule et la destination. Voix intégrées en français, anglais et néerlandais pour les outils, le démarrage, les paliers, la fin et les interruptions.
- **Mesure** · Le banc synthétique compare les copies aux originaux par SHA-256 et distingue contenu exact et nom conservé. Un test vérifie l’extraction intégrale de 425 fichiers.

<a id="version-1310"></a>

## [13.1.0] - 2026-12-09

- Navigateur local pour sélectionner les images, fichiers et dossiers des outils avancés.
- Vérification finale avant une opération destructive, avec saisie de POURSUIVRE et délai de 10 secondes.
- Surveillance native des températures via sysfs sous Linux et les API système sous Windows.

<a id="version-1300"></a>

## [13.0.0] - 2026-12-08

- Annonces de progression par paliers de 10 %, voix locale de qualité supérieure privilégiée et confirmation sonore des sélections.
- Reflets discrets des cartes et fonds, apparition et disparition progressives de l’écran d’ouverture.

<a id="version-1250"></a>

## [12.5.0] - 2026-12-08

- Interface aérée inspirée de GNOME, cartes et pictogrammes aux couleurs des familles d’outils, sélection visible et thèmes clair et sombre.
- Ouverture plus courte, une seule requête d’inventaire au démarrage et surveillance sans appels concurrents.
- Bips et annonces vocales de progression et de réussite, avec un réglage mémorisé pour les désactiver.
- Tutoriels de récupération dans les README, mini-wiki et aide intégrée à la page « À propos ».

<a id="version-1201"></a>

## [12.0.1] - 2026-12-08

- Traductions embarquées dans la page native et familles d’outils clarifiées.

<a id="version-1200"></a>

## [12.0.0] - 2026-12-08

- Grandes cartes à pictogrammes vectoriels et catalogue commun à l’accueil et au mode expert.
- Contrôles renforcés sur les opérations disque, sauvegardes, fichiers compressés et entrées de l’API locale.
- Construction Windows testée par le workflow de release, avec artefacts pour les constructions de branche.

<a id="version-1005"></a>

## 10.0.5
- Sécurité (destruction certifiée, Linux) : « Préparer » ne fait plus que lire les zones cachées HPA/DCO. Leur retrait demande une phrase de confirmation et passe les garde-fous (disque système refusé).

<a id="version-1004"></a>

## 10.0.4
- Carillon de fêtes joué directement par Windows (le son du navigateur intégré restait muet).

<a id="version-1003"></a>

## [10.0.3] - 2026-12-06

### Corrigé
- **Recherche des MFT NTFS perdues** : elle relisait tout le disque sans rien afficher avant la recherche par signature (le processus Système montait à 100 %). Elle est désormais limitée aux 64 premiers Go, où se trouve la MFT, avec sa progression affichée ; la recherche par signature couvre le reste.
- **Crédits** : conception et développement Mehdy Sghaiar (Pixel's ASBL) ; concept des fichiers fragmentés et bêta-test Stéphane Quain.

<a id="version-1002"></a>

## [10.0.2] - 2026-12-06

### Corrigé
- **Carillon de l'animation** : la fenêtre autorise le son sans clic préalable (sinon il part au premier clic).
- **Formats** : la carte annonce plus de 400 formats ; À propos liste les 420 extensions, groupe par groupe, sans « … ».

### Modifié
- **smartctl embarqué** dans l'exe : santé S.M.A.R.T. complète sans rien installer (voir LICENCES-TIERS.md).

<a id="version-1001"></a>

## [10.0.1] - 2026-12-06

### Modifié
- **Animation d'ouverture** plus longue (4,5 s) et centrée au pixel près ; du 1er décembre au 6 janvier, les secteurs forment un sapin étoilé sous la neige (« Joyeuses fêtes »).

<a id="version-1000"></a>

## [10.0.0] - 2026-12-06 — La plateforme de récupération

### Ajouté
- **Accueil « Que s'est-il passé ? »** : 6 situations en mots simples, tout se règle seul ; **chances de récupération** annoncées en moins de 10 s avant toute analyse ; aide « ? » sur chaque écran.
- **Hub** : support détecté au branchement (Récupérer, Copier une image, Effacer), fichiers trouvés en arbre filtrable, aperçu latéral, récupération des seuls fichiers cochés.
- **420 extensions** retrouvées par signature (92 avant).
- **Réparer des fichiers abîmés** : JPEG, PNG, MP4/MOV, Office/ODF/ZIP, PDF, toujours sur une copie, avec rapport.
- **Fichiers supprimés récemment** (journal NTFS) : noms et dossiers retrouvés même quand Windows a réutilisé leur place.
- **Lanceur d'outils gratuits officiels** : TestDisk/PhotoRec (empreinte vérifiée), Windows File Recovery, Recuva (jamais redistribués).
- **Effacement « comme neuf »** : ATA Secure Erase/Sanitize, Format NVM, retrait HPA/DCO, TRIM complet, MBR/GPT de secours effacées, disque rendu non initialisé, vérification début/fin, certificat PDF enrichi.
- **Mode avancé** : sessions `.mosaik` (rouvrir une analyse), analyse d'une zone, propriétés du disque et des volumes, RAID 6 et RAID 10 avec grille visuelle, tri par extension et dates.
- **Clés de secours** : Linux (depuis les sources) et Windows PE.

### Modifié
- Windows uniquement : seules les versions `Mosaik-Setup.exe` sont publiées ; la version en ligne est retirée.

### Limites connues
- Nouveautés testées sur images synthétiques et disques virtuels, pas encore sur de vrais disques. Les commandes d'effacement matérielles peuvent être refusées par certains pilotes ou adaptateurs USB : Mosaïk le signale et propose l'écrasement ou la clé de secours.

<a id="version-900"></a>

## [9.0.0] - 2026-12-05 — Moteur 100 % intégré

### Ajouté
- **ext2/ext3/ext4 intégré** : noms, dossiers et dates, et fichiers supprimés retrouvés, y compris sur ext4 grâce aux copies d'inodes restées dans le journal.
- **APFS intégré** : volumes, instantanés, fichiers compressés zlib/LZVN, fichiers supprimés retrouvés dans les anciens checkpoints ; volumes chiffrés signalés.
- **Animation d'ouverture** : les secteurs abîmés viennent se ranger en mosaïque (une fois par session, un clic la passe, rien si « réduire les animations »).

### Corrigé
- **Installeur** : Mosaïk se lance correctement en fin d'installation (demande d'élévation).

### Limites connues
- ext4 et APFS testés sur images synthétiques et images mke2fs, pas encore sur de vrais disques.

<a id="version-801"></a>

## [8.0.1] - 2026-12-05

### Corrigé
- **The Sleuth Kit retiré** de l'exe et plus jamais lancé d'office : `fls.exe` bloquait la récupération sous Windows. Le moteur intégré (NTFS, FAT, exFAT, XFS, Btrfs, F2FS, JFS, HFS/HFS+, MFS, UDF, ISO) fait le travail ; ext2/3/4 et APFS passent par la recherche par signatures (sans noms). Réactivable pour les experts avec `MOSAIK_TSK=1`.

<a id="version-800"></a>

## [8.0.0] - 2026-12-05 — Tous les supports, toutes les langues

### Ajouté
- **Systèmes de fichiers lus en lecture seule, sans outil externe** : Btrfs (sous-volumes, snapshots, compression zlib/lzo, fichiers supprimés via les anciennes racines), XFS v4/v5, F2FS (Android, cartes SD), JFS, HFS, HFS+ (même en conteneur HFS), MFS, UDF et ISO 9660 ; table de partitions Apple (APM) ; titres des morceaux d'iPod retrouvés (iTunesDB, ID3/M4A).
- **Reconnaissance** de plus de 30 systèmes de fichiers et conteneurs (ReFS, ZFS, NILFS2, bcachefs, ReiserFS, LVM2, RAID Linux, LUKS, BitLocker…), affichée pour chaque disque et partition avec ou sans lecture des noms.
- **Recherche par signatures élargie** : vidéos de caméras et drones (MTS/M2TS, MPG, MOV, GoPro, DJI), RAW X3F/MRW, AMR, MIDI, mails EML/MBOX, bases SQLite aux pages écrasées réparées, sauvegardes iPhone, KeePass, PDF fragmentés recollés ; volumes chiffrés signalés. Les fichiers abîmés sont gardés en « partiel », jamais écartés.
- **Copier depuis un téléphone ou une tablette** (Android MTP, iPhone/iPad) : copie reprenable en lecture seule des fichiers exposés, empreintes SHA-256 et rapport CSV.
- **Température toujours visible en couleur** avec bridage automatique : vert = pleine vitesse, orange = 75 %, rouge = 40 % ; pause seulement en forte surchauffe. LibreHardwareMonitorLib (MPL-2.0) intégrée à l'exe pour lire le processeur.
- **Rapport client complet** (logo et coordonnées de l'atelier, état avant/après, résultat, empreintes, devis avec TVA 21 % en option) et page **Historique** des interventions (recherche, export CSV).
- **Aide au tri des photos** : doublons visuels, regroupement par date et appareil, rangement en copie Année/Mois. Aucun tri sur la qualité : toutes les photos restent disponibles.
- **Interface en français, anglais et néerlandais**.
- **Installeur Windows** Mosaik-Setup.exe (non signé) et **clé USB de secours** bootable (docs/SECOURS.md).
- **Banc d'essai hebdomadaire** sur disques virtuels (clonage, RAID, LUKS, effacement, récupération).

### Limites connues
- Ces nouveautés sont testées sur des images et des disques virtuels, pas encore sur du vrai matériel.

<a id="version-701"></a>

## [7.0.1] - 2026-12-05

### Modifié
- **Retour au parcours guidé** en 3 étapes (outil, disque, lancer) comme avant la v5, avec tous les nouveaux outils visibles dès l'accueil, thème clair par défaut. Le Hub devient le « Mode avancé » (menu de gauche) ; la progression revient sur la page « Tâche en cours ».

### Corrigé
- **Fenêtre noire** : plus aucune console ne s'ouvre pour les outils lancés par Mosaïk (smartctl, The Sleuth Kit, PowerShell) ; elle bloquait le démarrage jusqu'à sa fermeture.
- **Température du processeur** : une sonde Windows de plus (compteur « Thermal Zone Information ») ; l'aide de « Proc. » explique quand Windows ne la fournit pas et comment la lire avec LibreHardwareMonitor.

<a id="version-700"></a>

## [7.0.0] - 2026-12-05 — Tout gratuit, Hub central

### Ajouté
- **Lecture inversée** (bloc « Erreurs matérielles ») : le disque est lu de la fin vers le début, utile quand il bloque dès le début.
- **Analyse hexadécimale** (bloc « Options avancées ») : octets bruts du disque ou de l'image, secteur par secteur, en lecture seule.
- **Tous les outils avancés intégrés et gratuits** (fin de Mosaïk Pro, plus de licence) : RAID et NAS (0, 1, 5, JBOD, membre manquant), clonage de disque à disque, découpage/recollage d'image et formatage, déverrouillage BitLocker/LUKS/VeraCrypt (clé connue), destruction certifiée NIST SP 800-88 avec certificat PDF au nom et au logo de l'atelier, surveillance CPU/RAM/température avec pause automatique, Ultra Turbo, gestionnaire d'outils.
- **Hub central** (accueil) sans menu caché : disque et santé S.M.A.R.T. en haut avec le bloqueur d'écriture ; à gauche toutes les options, une seule ouverte à la fois repliées en 5 groupes (une aide au survol de chacune) (méthode, types de fichiers et extensions, erreurs matérielles : image d'abord, relectures, taille des blocs, temps maximal sur les zones abîmées ; options avancées ; autres outils) ; au centre la carte du disque, le journal et les fichiers trouvés.
- Les écrans d'outils proposent la liste des disques dans les champs disque/volume.

### Modifié
- Charte « Labo & Technique » : sombre par défaut (#12151A), bleu électrique pour les actions, vert/ambre/rouge pour sain/lent/défectueux.

<a id="version-600"></a>

## [6.0.0] - 2026-12-05

- Hub central sans menu caché, charte Labo, outils avancés accessibles avec liste des disques et contrôle des relectures, de la taille des blocs et des délais.

<a id="version-510"></a>

## [5.1.0] - 2026-12-05 — The Sleuth Kit intégré

### Ajouté
- **The Sleuth Kit intégré à Mosaik.exe** (Windows) : plus rien à installer pour récupérer les fichiers supprimés avec leur nom sur ext2/3/4, HFS+, APFS, et lire les images E01, VHD, VMDK. Version officielle 4.14.0, empreinte SHA-256 vérifiée à la construction ; licences jointes. Sous Linux : le paquet `sleuthkit` reste utilisé s'il est installé.

<a id="version-500"></a>

## [5.0.0] - 2026-12-05 — Nouvelle interface (1/4)

### Modifié
- **Style « macOS »** : fenêtre claire et aérée, barre latérale translucide, cartes aux angles doux, typographie système ; mode sombre automatique selon le système.
- **Barre d'outils en haut de chaque page** : page en cours, tâche en direct (étape, %, vitesse, pause ; un clic l'ouvre), température et charge (Mosaïk Pro), lecture seule.
- **Navigation regroupée** : Accueil, Outils, Mosaïk Pro.
- **Tous les outils sur l'accueil**, sans menu : récupérer, image disque, partitions, déverrouillage, effacement, destruction certifiée, santé, tri, rapport, surveillance. On choisit l'outil d'abord, puis le disque, puis on lance.

<a id="version-450"></a>

## [4.5.0] - 2026-12-05 — MFT retrouvée sans partition

### Ajouté
- **Récupération par la MFT même sans partition** (gratuit) : quand aucun système de fichiers n'est lisible (disque reformaté, partition supprimée, table de partitions écrasée), Mosaïk cherche sur tout le disque la MFT NTFS restée en place, en déduit le volume (début, taille de cluster) et récupère les fichiers avec leur nom et leurs dossiers d'origine.

### Corrigé
- **Destruction certifiée (Pro)** : les méthodes d'effacement s'affichent dès l'étape 2, un numéro de série illisible n'affiche plus de caractère cassé, et l'assistant occupe toute la fenêtre (clé de licence et boutons masqués).

<a id="version-442"></a>

## [4.4.2] - 2026-12-05

### Corrigé
- **Fenêtre au lieu du navigateur** : sur un Windows sans le composant Microsoft WebView2 (fréquent sous Windows 10), Mosaïk ouvrait une page web. Il installe maintenant WebView2 lui-même (installateur officiel, signature Microsoft vérifiée), puis ouvre sa vraie fenêtre.

### Ajouté
- **Menu « Mosaïk Pro »** toujours visible dans la barre latérale : licence, essai et outils Pro dans MosaikPro.exe ; présentation des outils Pro dans Mosaïk Basic.

<a id="version-441"></a>

## [4.4.1] - 2026-12-05

### Ajouté
- **Ultra Turbo (Mosaïk Pro)** : Pro peut remplacer la compression et le calcul d'empreintes de l'imageur par des versions parallèles, au résultat identique octet pour octet. Sans Pro, rien ne change.

<a id="version-440"></a>

## [4.4.0] - 2026-12-05 — Outils Pro à écran générique

### Ajouté
- **Outils Mosaïk Pro** : un outil Pro livré s'ouvre depuis la fenêtre Pro (bouton « Ouvrir »), avec ses champs et ses actions décrits par le module Pro ; Basic n'affiche que du texte (aucun HTML venu du module). Premier outil : déverrouillage BitLocker / LUKS avec clé connue. Fermer la fenêtre efface la clé saisie.

<a id="version-433"></a>

## [4.3.3] - 2026-12-05

### Corrigé
- **Effacement sécurisé** : les raisons d'un disque interdit débordaient de sa carte ; elles sont listées une par une, sans doublon, dans la carte. Un numéro de série illisible (cartes SD) n'affiche plus de caractère cassé.
- **Fenêtre figée (suite)** : la remise au premier plan n'utilise plus « toujours au-dessus », qui bloquait la fenêtre sous Windows.

<a id="version-432"></a>

## [4.3.2] - 2026-12-05

### Corrigé
- **Fenêtre bloquée** : relancer Mosaïk pendant que sa fenêtre se chargeait pouvait figer WebView2 ; la croix ne fermait plus rien et Mosaik.exe restait en mémoire. La remise au premier plan attend maintenant la fin du chargement.

<a id="version-431"></a>

## [4.3.1] - 2026-12-05 — Destruction certifiée (Mosaïk Pro)

### Ajouté
- **Destruction certifiée** (avec Mosaïk Pro) : assistant en 4 étapes dans la fenêtre Pro — identification du disque, purge logicielle confirmée par une phrase, destruction physique déclarée, certificat PDF numéroté (NIST SP 800-88, annexe G) à télécharger.

### Interne
- Test de fermeture de la fenêtre : diagnostic détaillé en cas d'échec (processus, journal, pile Python).

<a id="version-430"></a>

## [4.3.0] - 2026-12-04 — Plus robuste, code découpé, prêt pour Mosaïk Pro

### Ajouté
- **Branchement Mosaïk Pro (facultatif)** : si le module privé `mosaik_pro` est livré avec Mosaïk, il ajoute ses outils et ses routes sous `/api/pro/` seulement (il ne peut remplacer aucune route de Basic, et n'injecte aucun HTML ni script dans la page). Un badge « Pro » ouvre la gestion de la licence (essai de 15 jours, clé), et un mini-moniteur CPU / RAM / température s'affiche en bas à droite. Sans `mosaik_pro`, rien ne change : Mosaïk Basic reste gratuit et complet.
- **Pause de lecture** : une tâche (récupération, image disque, recherche de partitions) peut être mise en pause puis reprise ; un arrêt demandé l'emporte toujours. Utilisé par Mosaïk Pro pour protéger le matériel en cas de surchauffe.

### Interne
- **Code découpé pour être plus facile à maintenir**, sans aucun changement de comportement : mêmes commandes (`python mosaik.py …`, `mosaik turbo …`), mêmes options, mêmes fichiers retrouvés. `mosaik.py` n'est plus qu'un point d'entrée ; le code est dans le paquet `mosaik_app/` : configuration, plateforme, lecture de la source, moteur de recherche profonde (`carving/`, un module par famille de formats), The Sleuth Kit, disques, tâche, clonage, récupération, serveur local (`api/`, un contrôleur par domaine : récupération, image, partitions, santé, effacement, rapport, tri, système), cycle de vie (fenêtre, instance unique, watchdog) et lancement (ligne de commande, droits administrateur). Carte du code dans `CONTRIBUTING.md`.
- **Interface** : le style (`ui/mosaik.css`) et les scripts (`ui/js/`, un fichier par page ou outil) sortent de `ui.html`. Plus aucun script en ligne : la politique de sécurité du contenu passe à `script-src 'self'`, le jeton de session est transmis par une balise `meta`. Les fichiers de `ui/` sont servis sans jeton (liste blanche, aucune donnée personnelle), comme les polices.
- **Petites fenêtres** : sous 900 px de large, la barre latérale devient une barre compacte en haut de la page ; tout reste accessible en faisant défiler la page.
- **Boîte à outils** : les outils existants sont classés par catégorie (Sauver ; Réparer et vérifier ; Copier, cloner, découper ; Formater et partitionner ; Effacer et détruire ; Surveiller) dans `mosaik_app/outils.py`, et listés par `GET /api/outils`. Aucun nouvel outil.
- **Version en ligne** : seuls les modules du moteur sont embarqués (ni serveur, ni fenêtre, ni ligne de commande). `tools/build_web.py` accepte de nouveau le dossier `docs/pyodide` lui-même.
- **Publication** : une fusion sur `main` ne republie plus la version courante. La release n'est créée que si l'étiquette `vVERSION` n'existe pas encore ; sinon « version inchangée : rien n'est publié ». Les fichiers d'une version publiée ne sont plus jamais remplacés.
- Paquets : `Mosaik.exe` embarque `mosaik_app` et `ui/` ; le paquet Linux, `install.sh` et l'installation Windows (`install-windows.ps1`) copient `mosaik_app/` et `ui/`. La version se lit dans `mosaik_app/config.py`.

### Corrigé
- **Fichiers supprimés (NTFS)** : une seule entrée MFT abîmée (attribut aux bornes incohérentes) faisait abandonner tout le volume ; elle est maintenant ignorée et les autres fichiers sont récupérés. Un `$MFT` déchiré est relu dans sa copie miroir (`$MFTMirr`).
- **Fichiers supprimés** : une taille ou une liste de fragments corrompue pouvait écrire un fichier de plusieurs Go (voire Eo) de zéros sur la destination, ou bloquer le parcours (exFAT, MFT de taille aberrante) ; tailles, fragments et parcours sont désormais bornés par le support réel, le fichier est marqué « partiel ».
- **Fichiers supprimés (FAT, exFAT)** : un secteur de démarrage incohérent pouvait faire lire toute la FAT annoncée en mémoire (plusieurs Go) ; les paramètres sont vérifiés et la lecture est limitée à la partie présente. Un secteur illisible dans la FAT n'en fait plus perdre la totalité : la seconde copie prend le relais. Les chaînes cycliques, cassées ou hors du volume sont détectées.
- **Partitions** : un secteur de démarrage tronqué (Btrfs) faisait planter l'analyse ; une chaîne d'EBR en boucle, hors du disque ou illisible, une GPT au nombre d'entrées aberrant ou tronquée sont signalées comme anomalies.
- **Image disque** : une carte `.map` abîmée empêchait la reprise ; une image `.img.gz` tronquée faisait planter la récupération (les blocs abîmés sont maintenant vus comme des zones illisibles) ; un index `.idx` corrompu donne un message clair.
- **Disquettes C64 (.d64)** : un répertoire abîmé ne fait plus perdre toute la disquette ; les noms réservés de Windows (`CON`, `NUL`…) sont renommés.
- **Effacement sous Windows** : une sortie PowerShell inattendue (numéro ou taille illisible, un seul fichier d'échange en texte) ne fait plus planter la liste des disques ; un disque illisible reste refusé.

### Interne
- Journal des anomalies non bloquantes (`turbo.dense_logger.Issues`) : une ligne WARN par type, agrégée (« 1 532 entrées MFT illisibles (premières : #12, #57…) »), avec la raison. Zones illisibles de l'imageur plafonnées à 10 lignes plus un résumé.
- Tests de robustesse sur supports abîmés (`tests/test_robustesse_*.py`) : images tronquées, structures corrompues, secteurs illisibles simulés, fuzzing déterministe ; générateurs FAT12/FAT32, partitions logiques et variantes abîmées dans `tests/synth.py`.

<a id="version-420"></a>

## [4.2.0] - 2026-12-01 — Effacement sécurisé sous Windows

### Ajouté
- **Effacement sécurisé sous Windows 10 et 11**, dans `Mosaik.exe`, sans aucun outil externe (`turbo/sanitize_win.py` : API Windows par ctypes et `DeviceIoControl`, module Storage de PowerShell pour `Get-Disk` et `Set-Disk`). Méthodes, présentées honnêtement selon le disque :
  - **SSD NVMe, effacement par le contrôleur** (garantie totale) : `IOCTL_STORAGE_REINITIALIZE_MEDIA`, qui fait envoyer par le pilote Windows une commande NVMe Sanitize « crypto erase » ou « block erase ». Proposé uniquement si le contrôleur l'annonce (champ SANICAP de l'identification NVMe, lue par `IOCTL_STORAGE_QUERY_PROPERTY`) et sous Windows 10 21H1 ou plus récent. La fin est suivie dans le journal « Sanitize Status » quand il est lisible.
  - **Écrasement complet** (tous les disques) : zéros, ou un passage aléatoire puis des zéros, sur tout `\\.\PhysicalDriveN`, par blocs de 4 Mio alignés sur la taille de secteur, avec progression (vitesse, temps restant) et arrêt possible. Avant d'écrire, chaque volume du disque est verrouillé et démonté (`FSCTL_LOCK_VOLUME` + `FSCTL_DISMOUNT_VOLUME`) et le disque est mis hors ligne, puis remis en ligne à la fin. Garantie élevée sur un disque dur ; sur un SSD, l'interface indique que les zones de réserve ne sont pas garanties et recommande le sanitize NVMe quand il existe.
  - **ATA Secure Erase n'est pas proposé sous Windows** (souvent bloqué : disque « gelé », commandes filtrées par le pilote ; résultat non vérifiable de façon fiable) : pour un SSD SATA, l'interface renvoie vers l'outil du fabricant ou l'effacement sécurisé du BIOS/UEFI.
- Garde-fous Windows : disque physique entier uniquement ; refus du disque système et de démarrage (`Get-Disk` IsSystem/IsBoot, disque de `%SystemDrive%` et de Windows), du disque qui porte Mosaïk, le dossier de sortie, les certificats ou un fichier d'échange ; refus d'un volume réparti sur plusieurs disques, d'une conversion BitLocker en cours, ou d'un volume impossible à verrouiller (message clair). Même phrase « EFFACER &lt;n° de série&gt; », même jeton, échantillons avant et après, certificat JSON et TXT (avec les opérations exécutées). Les opérations exactes sont affichées avant le lancement.
- Interface : libellé et garantie de chaque méthode, barre de progression, vitesse et temps restant de l'écrasement, bouton « Arrêter l'écrasement ». API : `POST /api/sanitize/stop`.
- Tests : structures Windows, garde-fous, plan et écrasement complet sur un faux système Windows (Linux et Windows) ; dans la construction de `Mosaik.exe`, **test réel sur un disque virtuel VHDX** (diskpart) : plan refusé pour le disque système, plan accepté pour le disque virtuel, effacement confirmé, disque relu entièrement à zéro, certificat présent, disque système intact, sanitize NVMe déclaré non disponible.

### Modifié
- La mention « Effacement sécurisé sous Windows : bientôt » disparaît de l'interface et des README.
- Le comportement sous Linux est inchangé.

<a id="version-410"></a>

## [4.1.0] - 2026-12-01 — Une vraie application Windows

### Ajouté
- **Fenêtre d'application** : sous Windows, Mosaïk s'ouvre dans sa propre fenêtre (moteur Edge WebView2, déjà présent sur Windows 10 et 11) au lieu d'un onglet du navigateur. Sans WebView2, ou avec `--navigateur`, l'interface s'ouvre dans le navigateur comme avant.
- **Instance unique** : relancer Mosaïk pendant qu'il est ouvert remet simplement sa fenêtre au premier plan. Une ancienne instance restée bloquée en mémoire est arrêtée automatiquement.

### Corrigé
- **Mosaïk restait en mémoire après la fermeture** (il fallait le tuer dans le Gestionnaire des tâches) : fermer la fenêtre ou cliquer sur « Quitter » arrête désormais complètement le programme. En mode navigateur, Mosaïk s'arrête seul quand l'onglet est fermé et qu'aucune tâche ne tourne.
- Fermer la fenêtre pendant une tâche demande confirmation (les fichiers déjà récupérés sont conservés).

<a id="version-400"></a>

## [4.0.0] - 2026-11-29 — Refonte totale : un atelier complet de récupération, gratuit

### Ajouté
- **Nouvelle interface** au style « Office moderne » (famille de Plume) : barre latérale, **parcours guidé en 3 étapes** (choisir le disque, choisir l'outil, lancer), cartes d'outils, progression lisible (vitesse, temps restant, fichiers trouvés, doublons écartés, secteurs illisibles), mosaïque avec légende, galerie filtrable et **aperçu** des fichiers retrouvés (images, audio, vidéo, PDF), **thèmes clair et sombre** (automatique ou au choix, mémorisé).
- **Aide au survol partout** : un composant d'info-bulle unique et accessible (survol et focus clavier, `aria-describedby`, délai de 400 ms, toujours dans l'écran) sur chaque bouton, option, réglage, carte d'outil et champ ; un test vérifie qu'aucun élément interactif n'en est dépourvu.
- **Fichiers supprimés avec leur nom, sans outil externe** (`turbo/fs_undelete.py`, Windows et Linux) : NTFS (MFT, noms et dossiers d'origine, dates, données résidentes, fichiers fragmentés, clusters réattribués signalés « écrasé ? » grâce à `$Bitmap`), FAT12/16/32 (noms longs, premier caractère du nom court reconstitué par la somme de contrôle), exFAT. The Sleuth Kit reste utilisé en priorité s'il est installé.
- **Carving profond étendu** : TIFF et photos RAW (CR2, CR3, NEF, ARW, DNG, ORF, RW2, PEF, SRW, RAF…), PSD/PSB, AVIF, Office 97-2003 (DOC, XLS, PPT) et mails MSG (OLE2), RTF, Outlook PST/OST, 7-Zip, RAR 4 et 5, GZIP / TAR.GZ, BZIP2, XZ, Ogg (Vorbis, Opus, Theora), FLAC, WMV/WMA, FLV, MKV/WebM, AIFF, M4V. **Recollage des GZIP fragmentés** (état du décompresseur conservé à chaque cluster, CRC32 final). **Déduplication** par SHA-256 (y compris avec les fichiers retrouvés par leur nom) et **classement automatique** `Catégorie/EXTENSION` (nouvelles catégories « Photos RAW » et « Mails »).
- **Partitions** (`turbo/partitions.py`, à la façon de TestDisk) : analyse MBR (partitions logiques comprises) et GPT (CRC32, copie de secours, chevauchements, dépassements, système de fichiers de chaque partition), **recherche des partitions perdues** rapide ou profonde (NTFS, FAT, exFAT, ext2/3/4, copies de secours NTFS et FAT32), réparation (GPT restaurée depuis sa copie de secours, nouveau MBR, nouvelle GPT) **sur une copie de l'image, dans un clone ou exportée en fichiers `.bin` avec mode d'emploi — jamais écrite sur un disque**.
- **Image disque** (`turbo/imager.py`, à la façon de ddrescue et Clonezilla) : zones saines d'abord, découpage puis grattage des zones abîmées, carte `.map` au format ddrescue, **reprise après interruption**, image `.img` ou **`.img.gz`** (gzip standard par blocs avec index : lisible par `gunzip` et en accès direct par Mosaïk), empreintes SHA-256 et MD5, **vérification** par relecture, puis **récupération depuis l'image** (y compris compressée).
- **Santé du disque** (`turbo/health.py`) : SMART via smartctl ou compteurs de fiabilité de Windows, chaque indicateur **expliqué simplement**, verdict (bon, à surveiller, critique) et conseil ; l'outil « Image disque » est conseillé automatiquement pour un disque fragile.
- **Rapport client** (`turbo/client_report.py`) : page HTML autonome imprimable ou enregistrable en PDF depuis le navigateur (santé, partitions, image et empreintes, fichiers récupérés par catégorie et par état, remarques).
- Ligne de commande : `mosaik turbo image`, `mosaik turbo partitions`, `mosaik turbo sante`.
- Tests **pytest** pour chaque moteur (volumes FAT16 / exFAT / NTFS synthétiques, MBR et GPT, plus de vingt formats, GZIP fragmenté, secteurs défectueux simulés, reprise, compression, vérification), l'interface et le serveur ; les scripts de test historiques sont exécutés par pytest.

### Modifié
- `Mosaik.exe` : les nouveaux moteurs sont explicitement embarqués (`--collect-submodules turbo`, imports cachés) ; la construction vérifie l'exécutable (version, interface 4.0, analyse de partitions et image disque compressée vérifiée via l'API).
- La CI lance `python -m pytest tests` sur Linux et Windows (Python 3.8 à 3.13).
- Version en ligne reconstruite avec la nouvelle interface (outil « Recherche profonde »).

### Bientôt
- Effacement sécurisé sous Windows (indiqué « bientôt » dans l'interface ; disponible sous Linux). Fait en 4.2.0.

<a id="version-310"></a>

## [3.1.0] - 2026-11-29 — New look, faster, secure SSD erase, reference tools

### Added
- **Complete visual redesign** ("modern workshop" direction): warm graphite, copper and sage, Instrument Sans / Plus Jakarta Sans / JetBrains Mono (bundled, SIL OFL), side navigation with the three modes (Recover, Organise & search, Erase an SSD), page headers, cards with soft top lighting, status-coloured logs (OK / FIX / DUP / WARN / ERR), mosaic colours taken from the theme, **dark and light themes** following the system, phone-friendly layout. Same features, same element IDs, online version included.
- **Erase an SSD** (`turbo/sanitize.py`, interface mode, `mosaik turbo effacer`): permanent secure erase using the drive's own commands — NVMe sanitize (crypto / block erase) and secure format, ATA sanitize (crypto scramble / block erase) and Secure Erase, then secure discard or zero-fill as fallbacks. Safeguards: Linux + root, whole disks only, system disk, mounted volumes, active swap, open LVM/RAID/encrypted volumes and recovery folders on that disk refused; refused while a recovery or sort runs; plan first, exact phrase `EFFACER <serial>`, single-use 10-minute token, drive re-identified just before erasing; 64-sample before/after verification and an erasure certificate (JSON + TXT).
- **GNU ddrescue** is used to clone a failing drive when installed (fast pass, then 3 retries, direct access, resumable `.map`); the mosaic follows the map live. The built-in engine remains the fallback.
- **SMART health** (smartctl) before reading a disk: failure announced, pending / uncorrectable / reallocated sectors, NVMe wear; the interface recommends and ticks cloning on a weakening drive.
- Tool inventory in `/api/info`; the Linux one-line installer offers ddrescue, smartmontools, nvme-cli and hdparm.

### Changed
- **Sorting 30–45 % faster with identical output** (15,000 files, 1.6 GB: 9.9 s → 6.8 s): duplicate lookup indexed by (size, quick hash) instead of comparing every same-size file; printable-text check computed in C for ASCII (identical to `str.isprintable`); one task on hard drives and USB sticks (parallel reads made the head seek: 4.2 s vs 7.8 s measured); concurrent writes limited by destination (1 on HDD/USB/unknown, 2 on SSD, 4 on NVMe); moves on the same file system use a rename; copies use reflink on Btrfs/XFS when possible.

### Fixed
- Selecting a disk in the Recover screen no longer affects disks listed in other screens.

<a id="version-302"></a>

## [3.0.2] - 2026-11-24

### Fixed
- Windows checks the elevation of the running process and tests read access by opening the selected source read-only. Device errors now include the system message.

<a id="version-301"></a>

## [3.0.1] - 2026-11-22 — Linux package

### Added
- **Linux package** attached to each release: `Mosaik-linux.tar.gz` (sources ready to install with `sh install.sh`, Python 3.8+ only).

### Fixed
- Linux package: Unix line endings and executable permissions (the first upload, built on the Windows runner, had CRLF line endings and `install.sh` failed).
- The Linux (`install.sh`) and Windows (`install-windows.ps1`) installers now copy the `turbo/` package: the **Organise & search** mode and `mosaik turbo` failed with `No module named 'turbo'` after installation.

<a id="version-300"></a>

## [3.0.0] - 2026-11-22 — Organise & search (Mosaïk Turbo)

### Added
- New **Organise & search** mode and `mosaik turbo` command (`run`, `search`, `open`), package `turbo/`:
  - `dense_logger` (one line = one event: OK, FIX, DUP, WARN, ERR), `perf` (adaptive parallelism by CPU, RAM and medium),
  - `crypto_lock` (read-only unlock of LUKS, BitLocker, VeraCrypt; locked volumes reported without blocking),
  - `mounter` (read-only mounts: local devices, images via loop, LVM, SMB/CIFS, NFS, SFTP),
  - `fs_universal` (filesystem switch: mount → TSK / 7-Zip extraction → sector reading; built-in Commodore 64 .d64 reader),
  - `repair_runner` (fsck tools with timeout, non-modifying by default, repair refused on devices),
  - `sector_reader` (sector reads 512/4096/65536, offsets, retries, ddrescue-compatible .map resume),
  - `classifier` (magic-byte identification, extension fixes, funnel deduplication into `_Doublons/`),
  - `index_locator` (SQLite WAL index, live existence check, open in file manager), `reporter` (HTML/JSON/TXT).
- Interface: Standard / Bit-à-Bit switch, RO badge, expert drawer, live CLI command generator, KPI counters, search with EXISTE · OUVRIR / MANQUANT.

### Changed
- Recovery log lines now use the dense format `[HH:MM:SS] [STATUS] [MODULE] message`.

<a id="version-220"></a>

## [2.2.0] - 2026-11-17 — Windows: Mosaik.exe

### Added
- **`Mosaik.exe`**: single executable for Windows 10/11, nothing else to install (Python included). Asks for administrator rights at launch (needed to read a disk), embedded icon and interface.
- Automatic build on a real Windows machine (GitHub Actions + PyInstaller), tested before publication (fragmented-file recovery, local interface), then attached to the GitHub release.
- Log file `%LOCALAPPDATA%\Mosaik\mosaik.log` when running without a console, to diagnose problems.

### Changed
- The `.bat` / `.ps1` installer is kept as an alternative; `Mosaik.exe` is now the recommended way on Windows.

<a id="version-210"></a>

## [2.1.0] - 2026-11-16 — Online version

### Added
- **Mosaïk online** (GitHub Pages, `docs/`): the same engine (`mosaik.py`) and interface (`ui.html`) run in the browser through Pyodide (Python in WebAssembly) inside a Web Worker. Disk images are read locally (WORKERFS), nothing is uploaded; recovered files are downloaded one by one or as a ZIP built in the browser. Pyodide is bundled with the site (no CDN).
- `tools/build_web.py` builds the site; `web/web.js` replaces the local server API, `web/worker.mjs` runs the engine.

### Changed
- Engine: works without threads or `os.pread` (browser), progress and per-file hooks.
- Interface: relative asset paths, image drop zone and download buttons in online mode.

<a id="version-200"></a>

## [2.0.0] - 2026-11-16 — Major update: speed and Windows port

### Added
- **Windows 10/11 support**: physical drives (`\\.\PhysicalDriveN`) and volumes (`\\.\C:`), drive listing via PowerShell, disk size via `DeviceIoControl`, sector-aligned raw reads, UAC elevation, Windows-safe file names (reserved names, trailing dots).
- Windows installer (`scripts/install-windows.bat` / `.ps1`): finds or installs Python (winget), Start menu and Desktop shortcuts with icon (`assets/mosaik.ico`).
- **Quit** button in the interface (needed on Windows where Mosaïk runs without a console).
- CI now also runs the recovery test on **Windows**.

### Changed — speed
- **Damaged areas no longer read sector by sector**: unreadable zones are handled in 64 KB units, remembered (never re-read) and, after 3 consecutive failures, skipped exponentially (ddrescue method). Simulated 20 MB bad zone at 50 ms per failed read: **~34 min → 1.7 s**.
- **"Failing drive" mode**: second pass now only trims the edges of bad zones (8 consecutive failures per side, 5 min budget) instead of retrying every sector. Same simulation: **~34 min → 7.5 s**.
- **Read-ahead**: the next 16 MB block is read while the current one is analysed (I/O and CPU overlap); empty zones are skipped instantly.
- **Time budget** of 2 s per fragment search (JPEG, PNG, ZIP/Office) so a damaged file can no longer stall the scan.
- PDF end search limited to 96 MB.

### Added (docs)
- English and French READMEs, screenshots, social preview image (`assets/social-preview.png`, 1280×640).
- One-line installer for all distributions (`scripts/install-linux.sh`).
- CI (syntax, lint, shellcheck, recovery test), issue templates, contributing guide.

### Changed
- New visual identity in Pixel's ASBL colours (black, white, turquoise #26EFC5) with Poppins typography; text outlined in SVGs (`tools/brand.py`).
- Poppins font bundled (WOFF2, SIL OFL 1.1) and served locally, so the interface title matches the logo even when Poppins is not installed.
- Vendor IDs such as `0x1af4` are no longer shown as disk names.
- After a scan, reopening the interface shows the results instead of the setup screen.

<a id="version-100"></a>

## [1.0.0] - 2026-11-16

### Added
- **Signature carving** with sector-aligned scanning: JPEG, PNG, GIF, BMP, WEBP, HEIC, PDF, DOCX/XLSX/PPTX, ODT/ODS/ODP, EPUB, ZIP/JAR/APK, MP3, WAV, M4A, MP4, MOV, AVI, 3GP, SQLite.
- **Fragmented file re-assembly** (gap carving): PNG (chunk CRC), ZIP/Office (per-entry CRC with saved decompressor state), JPEG (entropy-data validation and restart markers). Partial JPEGs are closed with an end marker so they display.
- **The Sleuth Kit integration** (optional): partitions (`mmls`), file systems (`fsstat`), deleted files with original names and folders (`fls` + `icat -r`), NTFS alternate data streams, CSV timeline, E01/VHD/VMDK/AFF images (`img_cat`).
- **Failing drive mode**: ddrescue-style imaging (fast pass skipping bad areas, then sector-by-sector retry).
- **MD5 and SHA-256** for every recovered file; optional hash database (NSRL, HashKeeper, md5sum).
- **Visual web interface**: live disk mosaic, progress, photo previews, filters (by type, re-assembled, partial, known).
- **Text mode** (`--cli`) for servers and live USB systems.
- **Safety**: read-only source, refusal to write onto the scanned disk (including LVM/RAID/LUKS), localhost-only server with random token and DNS-rebinding protection, browser opened as the regular user, path-traversal protection.
- Per-user installer, desktop entry, icons (SVG + PNG 16→512), logo.
- Recovery test with fragmented JPEG, PNG and DOCX files (byte-for-byte check).
