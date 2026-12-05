<div align="center">

<img src="assets/mosaik-256.png" width="220" alt="Logo Mosaïk">

# 🧩 Mosaïk

### Récupérez vos fichiers, même fragmentés.

**Un atelier de récupération de données visuel, gratuit et libre, pour Windows (.exe) et Linux (toutes distributions)**

[![Licence : MIT](https://img.shields.io/badge/Licence-MIT-yellow.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-4.5.0-26EFC5.svg)](CHANGELOG.md)
[![En ligne](https://img.shields.io/badge/en%20ligne-sans%20installation-26EFC5.svg)](https://asblpixels.github.io/Mosaik/)
[![Plateforme](https://img.shields.io/badge/plateforme-Linux%20%26%20Windows-blue.svg)](#️-systèmes-compatibles)
[![Python](https://img.shields.io/badge/python-3.8%2B-blue.svg)](https://www.python.org/)
[![Dépendances](https://img.shields.io/badge/d%C3%A9pendances-aucune-brightgreen.svg)](#️-systèmes-compatibles)
[![Interface](https://img.shields.io/badge/interface-navigateur%20web-teal.svg)](#-utilisation)
[![The Sleuth Kit](https://img.shields.io/badge/forensique-The%20Sleuth%20Kit-orange.svg)](https://www.sleuthkit.org/)
[![CI](https://github.com/asblPixels/Mosaik/actions/workflows/ci.yml/badge.svg)](https://github.com/asblPixels/Mosaik/actions/workflows/ci.yml)

<br>

[🇬🇧 English](README.md) · [🇫🇷 Français](README.fr.md)

<br>

### [▶ Utiliser Mosaïk en ligne, sans rien installer](https://asblpixels.github.io/Mosaik/) · [⬇ Télécharger pour Windows (.exe)](https://github.com/asblPixels/Mosaik/releases/latest/download/Mosaik.exe) · [🐧 Télécharger pour Linux (.tar.gz)](https://github.com/asblPixels/Mosaik/releases/latest/download/Mosaik-linux.tar.gz)

<br>

<img src="docs/screenshot-analyse.png" width="900" alt="Mosaïk en cours d'analyse : la mosaïque du disque et les fichiers retrouvés">

</div>

---

## 📖 À propos

**Mosaïk** est un logiciel libre de récupération de fichiers pour Linux et Windows. Il retrouve les photos, documents, musiques et vidéos effacés ou perdus sur un disque dur, un SSD, une clé USB ou une carte mémoire, **même lorsqu'ils sont fragmentés**, c'est-à-dire stockés en plusieurs fragments non contigus sur le support.

Pendant l'analyse, le disque s'affiche comme une **mosaïque** qui se colore au fur et à mesure : on voit où sont les images, les documents, les zones vides, les zones abîmées et les fichiers recollés. Les fichiers retrouvés apparaissent en direct, avec un aperçu des photos.

> **Origine** : ce projet est créé et maintenu par **[asblPixels](https://github.com/asblPixels)**, dans le cadre de son initiative de logiciels libres, sur une idée de **M. Stéphane Quain**, qui a participé au projet et en assure le bêta-test. Il est publié sous licence MIT : libre d'utilisation, de modification et de diffusion.

### 🧽 Nouveau en 4.2 — Effacement sécurisé sous Windows

L'effacement sécurisé fonctionne maintenant dans `Mosaik.exe`, sous **Windows 10 et 11**, sans rien installer (API Windows uniquement) :

| Disque | Méthode proposée | Garantie |
|---|---|---|
| SSD NVMe qui annonce Sanitize (Windows 10 21H1 ou plus récent) | **Effacement par le contrôleur** (`IOCTL_STORAGE_REINITIALIZE_MEDIA` → NVMe Sanitize, cryptographique ou par blocs) : toutes les cellules, zones de réserve comprises | totale |
| Disque dur, clé USB, carte mémoire, tout disque | **Écrasement complet** : zéros, ou aléatoire puis zéros, avec progression, vitesse, temps restant et arrêt possible | élevée (disque dur) |
| SSD (écrasement) | Même écrasement, mais les zones de réserve du contrôleur ne sont pas garanties : Mosaïk le dit et recommande le sanitize NVMe quand il existe | limitée |
| SSD SATA | ATA Secure Erase n'est pas proposé sous Windows (souvent bloqué) : utilisez l'outil du fabricant ou l'effacement sécurisé du BIOS/UEFI | — |

Avant d'écrire, Mosaïk verrouille et démonte chaque volume du disque, le met hors ligne, puis le remet en ligne à la fin. Mêmes garde-fous que sous Linux : disque physique entier uniquement, disque système et de démarrage refusés, ainsi que le disque qui porte Mosaïk, le dossier de sortie ou un fichier d'échange, ou dont un volume ne peut pas être verrouillé ; opérations exactes affichées avant le lancement ; phrase « EFFACER &lt;n° de série&gt; » ; vérification par échantillons et **certificat d'effacement** (JSON + TXT). Chaque version de `Mosaik.exe` est testée sur un vrai disque virtuel VHDX avant publication.

### 🚀 Nouveau en 4.0 — refonte totale : tout le parcours de récupération dans un seul outil gratuit

<img src="docs/screenshot-outils.png" width="900" alt="Mosaïk 4.0 : choix de l'outil, étape 2 du parcours guidé">

**Nouvelle interface** au style « Office moderne », de la même famille que Plume, le traitement de texte de Pixel's ASBL : barre latérale, **parcours guidé en 3 étapes** (choisir le disque → choisir l'outil → lancer), cartes d'outils, progression lisible (vitesse, temps restant, fichiers trouvés, doublons, secteurs illisibles), **aperçu** des fichiers retrouvés (photos, audio, vidéo, PDF), **thème clair et thème sombre**. Chaque bouton, option et réglage affiche une **aide au survol** en français simple (aussi au clavier) : ce que ça fait, quand l'utiliser, le risque éventuel.

Ce que l'on fait d'habitude avec plusieurs logiciels séparés se fait ici dans un seul outil, gratuit et sous licence MIT :

| Outil | Ce qu'il fait | Habituellement fait avec |
|---|---|---|
| 🧩 **Récupérer mes fichiers** | Fichiers supprimés avec leur nom, puis recherche profonde par signature ; doublons écartés (SHA-256), classement automatique `Catégorie/EXTENSION` | PhotoRec + Recuva |
| 🗑️ **Fichiers supprimés** | Moteur intégré, **sans rien installer, sous Windows comme sous Linux** : NTFS (MFT, noms et dossiers d'origine, dates, fichiers fragmentés, clusters réattribués signalés), FAT12/16/32 (noms longs reconstitués), exFAT. ext2/3/4, HFS+, APFS… avec The Sleuth Kit s'il est installé | Recuva, The Sleuth Kit |
| 🔍 **Recherche profonde** | Plus de 40 formats par signature, dont les **photos RAW**, Office 97-2003, les mails Outlook, 7-Zip/RAR ; recollage des fichiers fragmentés **PNG, JPEG, Office/ZIP et GZIP** | PhotoRec |
| 💿 **Image disque** | Copie secteur par secteur : **zones saines d'abord**, découpage puis grattage des zones abîmées, **carte des secteurs** (.map, format ddrescue), **reprise après interruption**, image `.img` ou **`.img.gz` compressée** (gzip standard, lisible en accès direct par Mosaïk), empreintes **SHA-256 / MD5** et **vérification**, puis récupération **depuis l'image** | GNU ddrescue, Clonezilla |
| 🧭 **Partitions** | Analyse MBR (partitions logiques comprises) et GPT (CRC32, copie de secours, chevauchements, dépassements), **recherche des partitions perdues** (NTFS, FAT, exFAT, ext2/3/4, copies de secours NTFS et FAT32), réparation : GPT restaurée depuis sa copie de secours, nouveau MBR ou nouvelle GPT — **toujours sur une copie ou exportée en fichiers, jamais écrite sur le disque** | TestDisk |
| ❤️ **Santé du disque** | SMART (smartctl) ou compteurs de fiabilité de Windows, **expliqués simplement**, avec un verdict et un conseil (« faites d'abord une image ») | smartctl, CrystalDiskInfo |
| 🧽 **Effacement sécurisé** | Commandes du contrôleur (NVMe/ATA) ou écrasement complet, confirmation forte et certificat — **Linux et Windows** | outils des fabricants |
| 📄 **Rapport client** | Page HTML autonome à imprimer ou **enregistrer en PDF** depuis le navigateur : santé, partitions, image et empreintes, fichiers récupérés | — |

| Accueil | Recherche en cours | Partitions perdues |
|---|---|---|
| <img src="docs/screenshot-accueil.png" width="290" alt="Étape 1 : choisir le disque"> | <img src="docs/screenshot-analyse.png" width="290" alt="Progression : vitesse, temps restant, mosaïque"> | <img src="docs/screenshot-partitions.png" width="290" alt="Partitions retrouvées et réparation"> |
| **Santé du disque** | **Réglages de la récupération** | **Thème sombre** |
| <img src="docs/screenshot-sante.png" width="290" alt="Santé SMART expliquée"> | <img src="docs/screenshot-setup.png" width="290" alt="Méthodes, types de fichiers, destination"> | <img src="docs/screenshot-sombre.png" width="290" alt="Galerie des fichiers retrouvés, thème sombre"> |

**Toujours en lecture seule** : le disque analysé n'est jamais écrit, sauf par l'effacement sécurisé, explicitement confirmé.

### ⚡ Nouveau en 3.1 — Plus rapide, effacement sécurisé des SSD, outils de référence

| | |
|---|---|
| 🎨 **Nouvelle interface** | Refonte graphique complète : graphite chaud, cuivre et sauge, navigation latérale entre les trois modes, journaux colorés par statut, thèmes **sombre et clair** selon le système, utilisable sur téléphone. |
| 🚀 **Tri 30 à 45 % plus rapide** | Doublons indexés par taille et empreinte (chaque fichier n'est haché qu'une fois), détection du texte accélérée, lecture séquentielle sur disque mécanique et clé USB, écritures dosées selon le disque de destination, déplacement instantané sur un même disque, copie instantanée (reflink) sur Btrfs / XFS. **Résultat identique fichier pour fichier.** |
| 🧽 **Effacer un SSD** | Effacement sécurisé **définitif** avant de donner, vendre ou recycler un disque : NVMe sanitize, ATA sanitize / Secure Erase, avec la méthode la plus sûre que le disque propose. Garde-fous : disque système et volumes montés refusés, plan préalable, phrase « EFFACER &lt;n° de série&gt; », vérification par 64 échantillons et **certificat d'effacement**. Linux, droits administrateur. |
| 🧰 **Outils de référence** | **GNU ddrescue** pour cloner un disque abîmé (s'il est installé), **SMART** (smartctl) pour juger de la santé du disque avant de le lire : si le disque faiblit, Mosaïk conseille et coche le clonage. |

### 🗂️ Nouveau en 3.0 — Organiser & rechercher (Mosaïk Turbo)

Après une récupération brute, on se retrouve souvent avec des milliers de fichiers renommés (`f123456.doc`, `.bin`, sans extension) et mélangés. Le mode **Organiser & rechercher** les remet en ordre automatiquement :

1. **Source** : dossier de fichiers récupérés, disque, partition, image (.img, .dd, .iso), volume **LVM**, volume chiffré (**LUKS, BitLocker, VeraCrypt**, avec la clé) ou partage réseau (**SMB/CIFS, NFS, SFTP**). Tout est ouvert **en lecture seule (RO)**.
2. **Tri & indexation** : identification du type réel par signature binaire, extension corrigée, rangement par catégorie, **dédoublonnage en entonnoir** (taille → empreinte rapide 64 Ko → empreinte complète) avec les copies isolées dans `_Doublons/`, puis index **SQLite**.
3. **Recherche & rapport** : recherche instantanée (`facture 2023`, `ext:pdf`, `cat:Images`, `>10M`), pastille **EXISTE · OUVRIR** qui ouvre l'explorateur sur le bon dossier, ou **MANQUANT** ; rapport **HTML, JSON et TXT**.

| Systèmes de fichiers | Accès |
|---|---|
| ext2/3/4, FAT16/32, exFAT, NTFS, HFS/HFS+, Btrfs, XFS, **JFS**, ISO 9660, UDF | montage en lecture seule |
| APFS, ReiserFS, BeFS, UFS, F2FS, SquashFS, Amiga, **Commodore 64 (.d64)**… | extraction (The Sleuth Kit, 7-Zip, lecteur intégré) |
| système de fichiers détruit ou inconnu | lecture secteur + recherche par signature |

**Mode Bit-à-Bit (expert)** : taille de secteur (512, 4096, 65536), offsets de début et de fin (décimal ou hexadécimal), nombre d'essais, fichier **.map compatible ddrescue** pour reprendre après une coupure, relance des seules zones HS, vérification/réparation du système de fichiers (réparation uniquement sur une image), et la **commande équivalente** générée en direct.

**Journal compact** : une ligne = un événement complet, `[HH:MM:SS] [STATUT] [MODULE] message | métriques`, avec les statuts `OK`, `FIX`, `DUP`, `WARN`, `ERR`.
**Performance adaptative** : nombre de tâches parallèles ajusté au processeur, à la mémoire et au support (pleine vitesse sur NVMe, cadence maîtrisée sur clé USB, disque mécanique ou réseau).

```bash
sudo mosaik turbo run --source /dev/sdb1 --dest /media/externe/Tri
mosaik turbo run --source ~/Recuperation/brut --dest ~/Tri --deplacer
sudo mosaik turbo run --source /dev/sdc --dest ~/Tri --secteurs --taille-secteur 4096 --map ~/sdc.map --essais 3
mosaik turbo search "facture ext:pdf" --dest ~/Tri
```

> Montage, déchiffrement, LVM et partages réseau nécessitent Linux et les outils correspondants (`cryptsetup`, `lvm2`, `cifs-utils`, `nfs-common`, `sshfs`, `sleuthkit`, `p7zip`). Sous Windows, le tri, le dédoublonnage, l'index, la recherche, le rapport et la lecture secteur fonctionnent sur les dossiers, images et disques.

### 🌐 Version en ligne (2.1)

Mosaïk s'utilise aussi **directement dans le navigateur**, sans téléchargement : **[https://asblpixels.github.io/Mosaik/](https://asblpixels.github.io/Mosaik/)**

- 💽 Analyse une **image disque** (.img, .dd, .raw, .iso…) avec **le même moteur** que la version installée : recherche par signature, recollage des fichiers fragmentés, mosaïque, aperçus.
- 🔒 **Rien n'est envoyé sur internet** : le moteur Python tourne dans votre navigateur (WebAssembly, Pyodide intégré au site, aucun service tiers).
- ⬇️ Chaque fichier retrouvé se télécharge d'un clic, ou tout d'un coup en **.zip** avec le rapport.
- 💻 Fonctionne sur Windows, macOS, Linux, ChromeOS, dans Firefox, Chrome, Edge et Safari récents.

> ⚠️ **Limite des navigateurs** : pour des raisons de sécurité, aucun site web ne peut lire directement un disque, une clé USB ou une carte SD. Pour analyser un support branché, **installez Mosaïk** (Windows ou Linux), ou créez d'abord une image du support. The Sleuth Kit (noms d'origine) et le mode « disque abîmé » sont réservés à la version installée.

| Version en ligne | Version installée |
|---|---|
| <img src="docs/screenshot-web-accueil.png" width="440" alt="Mosaïk en ligne : dépôt d'une image disque"> | <img src="docs/screenshot-analyse.png" width="440" alt="Mosaïk installé : analyse d'un disque"> |

### 🆕 Nouveautés de la version 2.0 — mise à jour majeure

| | |
|---|---|
| ⚡ **Vitesse** | Les zones abîmées ne sont plus relues secteur par secteur : elles sont sautées de façon exponentielle (méthode ddrescue) et jamais relues. Sur une zone abîmée simulée de 20 Mo : **~34 min → 1,7 s**. Lecture anticipée par blocs de 16 Mo, zones vides ignorées instantanément, temps limité par recherche de fragments. |
| 🪟 **Portage Windows** | Mosaïk fonctionne désormais sous **Windows 10 et 11** : disques physiques et lecteurs (C:, D:…), installation en un double-clic, raccourcis menu Démarrer et Bureau. |

Détails dans le [CHANGELOG](CHANGELOG.md).

### ✨ Pourquoi Mosaïk ?

Les outils de récupération existants sont soit **en ligne de commande** (PhotoRec, foremost, scalpel, The Sleuth Kit), soit **payants et réservés à Windows**. Aucun ne montre ce qui se passe, et la plupart abandonnent les fichiers **fragmentés**.

Mosaïk veut être **l'outil le plus simple possible** :

- 🖱️ **Trois questions, un bouton** : quel disque ? quoi chercher ? où ranger ? → *Lancer la récupération*.
- 👀 **On voit tout** : la mosaïque du disque, la progression, les photos qui reviennent une à une.
- 🧩 **Les fichiers fragmentés sont réassemblés** et chaque reconstruction est validée (CRC, structure du format).
- 🐧🪟 **Partout** : Windows 10/11 et toutes les distributions Linux (Fedora, Ubuntu, Debian, Mint, Arch, Manjaro, openSUSE…). Python 3 suffit.

### 🆘 Pour qui ?

```
  🗑️ Fichiers effacés   💾 Clé formatée   📷 Carte SD illisible   🔊 Disque qui claque
                 ╲              │                  │                   ╱
                  ╰─────────────┴──► 🧩 Mosaïk ◄───┴──────────────────╯
                                         │
                      📁 Photos · Documents · Musiques · Vidéos retrouvés
```

- 👨‍👩‍👧 **Les particuliers** qui ont perdu les photos de famille.
- 🛠️ **Les ateliers de réparation et repair cafés** qui dépannent le public.
- 🏫 **Les écoles et formations** pour enseigner la récupération de données de façon visuelle.
- 🔎 **Les techniciens** qui veulent The Sleuth Kit avec une interface simple.

## 🎯 Fonctionnalités

### 🧩 Recherche par signature et recollage des fragments

- 🔍 **Recherche par signature** : retrouve les fichiers même quand le système de fichiers a disparu (disque formaté, partition supprimée, table de partitions corrompue).
- 🧩 **Recollage des fichiers fragmentés** (« gap carving ») : quand un fichier est coupé, Mosaïk cherche la suite plus loin sur le disque et **vérifie** le recollage :
  - **PNG** : contrôle CRC de chaque bloc → recollage **certain** ;
  - **Word, Excel, PowerPoint, LibreOffice, ZIP, EPUB** : contrôle CRC de chaque fichier interne → recollage **certain** ;
  - **JPEG** : analyse de la structure et des marqueurs de synchronisation → recollage **probable**, à vérifier en ouvrant la photo.
- 🖼️ **Photos partielles utilisables** : une photo dont la fin manque est complétée pour s'afficher jusqu'à la zone perdue.
- ⚡ **Rapide** : analyse alignée sur les secteurs, en Python pur, sans bibliothèque externe.

### 🏷️ Intégration The Sleuth Kit (noms d'origine)

Si [The Sleuth Kit](https://www.sleuthkit.org/sleuthkit/desc.php) est installé, Mosaïk l'utilise automatiquement :

- 🗂️ **Fichiers supprimés avec leur nom et leur dossier d'origine** (`Photos/Vacances 2023/plage.jpg` au lieu de `jpg_0001a000.jpg`), avec leurs **dates d'origine**.
- ℹ️ Sans The Sleuth Kit, le **moteur intégré** de Mosaïk 4.0 retrouve déjà les fichiers supprimés avec leur nom sur **NTFS, FAT12/16/32 et exFAT** (Windows et Linux, rien à installer).
- 💽 **Partitions** : tables DOS/MBR, GPT, BSD, Mac et Sun.
- 📂 **Systèmes de fichiers** : NTFS, FAT12/16/32, exFAT, ext2/ext3/ext4, HFS+, APFS, ISO 9660, UFS 1/2, YAFFS2.
- 🕵️ **Flux de données alternatifs NTFS** (données cachées dans un fichier).
- 🕒 **Chronologie** de l'activité de tous les fichiers (`chronologie.csv`, à ouvrir dans un tableur).
- 🧱 **Images forensiques** : E01 (EnCase), VHD, VMDK et AFF, en plus des images brutes `.img` / `.dd`.

### 🩺 Disques abîmés

- 💿 **Mode « copier d'abord »** : le disque est lu **une seule fois** vers une image ; les zones illisibles sont sautées, puis retentées secteur par secteur (méthode ddrescue). Le disque fatigué est sollicité au minimum.
- 🗺️ **Outil « Image disque »** : zones saines d'abord, découpage puis grattage des zones abîmées (durée bornée), carte `.map` au format GNU ddrescue enregistrée en continu, **reprise exacte après une coupure**, `.img` ou `.img.gz` (blocs gzip indépendants + index `.idx` : lisible par `gunzip` et en accès direct par Mosaïk), fichiers `.sha256` et `.json` (empreintes, zones illisibles), **vérification** par relecture.
- 🟥 Les **secteurs illisibles** apparaissent en rouge sur la mosaïque.

### 🔐 Empreintes et base de hachages

- #️⃣ Empreintes **MD5** et **SHA-256** de chaque fichier récupéré (dans `rapport.csv`).
- 📚 **Base de hachages** facultative (NIST NSRL, HashKeeper, sortie de `md5sum` / `sha256sum`) : les fichiers déjà connus (fichiers système, logiciels) sont signalés pour être écartés facilement.

### 🛡️ Sécurité

- 🔒 Le disque source est ouvert en **lecture seule** : rien n'est jamais écrit dessus.
- 🚫 Mosaïk **refuse d'enregistrer sur le disque analysé**, y compris derrière LVM, RAID ou LUKS.
- 🏠 L'interface n'est accessible **que depuis l'ordinateur lui-même** (`127.0.0.1`), protégée par un jeton aléatoire et contre le « DNS rebinding ».
- 👤 Le navigateur s'ouvre avec **votre compte**, jamais en administrateur ; les fichiers récupérés vous appartiennent.
- 🧯 Les noms de fichiers piégés (`../../etc/passwd`) sont neutralisés.

## 📋 Formats retrouvés par signature

| Famille | Formats | Recollage des fragments |
|---|---|---|
| 📷 Images | JPEG, PNG, GIF, BMP, WEBP, HEIC, AVIF, TIFF, Photoshop (PSD / PSB) | ✅ PNG (certain) · ✅ JPEG (probable) |
| 📸 Photos RAW | Canon CR2 et CR3, Nikon NEF, Sony ARW, Adobe DNG, Olympus ORF, Panasonic RW2, Pentax PEF, Samsung SRW, Fujifilm RAF… | — |
| 📄 Documents | PDF, DOCX, XLSX, PPTX, ODT, ODS, ODP, EPUB, **DOC, XLS, PPT** (Office 97-2003), RTF | ✅ formats Office / LibreOffice récents (certain) |
| ✉️ Mails | Outlook **PST / OST**, messages **MSG** | — |
| 🗜️ Archives | ZIP, JAR, APK, **7-Zip, RAR 4 et 5, GZIP / TAR.GZ, BZIP2, XZ** | ✅ ZIP (certain) · ✅ GZIP (certain : CRC32 final) |
| 🎵 Audio | MP3 (ID3), WAV, M4A, **FLAC, Ogg Vorbis / Opus, AIFF, WMA** | — |
| 🎬 Vidéos | MP4, MOV, AVI, 3GP, M4V, **MKV, WebM, WMV, FLV, Ogg Theora** | — |
| 🗃️ Bases de données | SQLite (historiques de navigation, messageries, contacts) | — |

Chaque fichier est contrôlé par sa structure (tailles, en-têtes, CRC, décompression complète pour 7-Zip, GZIP, BZIP2 et XZ). Les **doublons exacts** (empreinte SHA-256) ne sont enregistrés qu'une fois, y compris ceux déjà retrouvés avec leur nom.

Avec The Sleuth Kit, **tous les types de fichiers** supprimés sont retrouvés, avec leur nom, quel que soit leur format.

## 🖼️ Captures d'écran

| Choix de l'outil | Analyse |
|---|---|
| <img src="docs/screenshot-outils.png" width="440" alt="Cartes d'outils, étape 2"> | <img src="docs/screenshot-analyse.png" width="440" alt="Mosaïque du disque et progression"> |
| **Santé du disque** | **Fichiers retrouvés (thème sombre)** |
| <img src="docs/screenshot-sante.png" width="440" alt="Santé SMART expliquée"> | <img src="docs/screenshot-sombre.png" width="440" alt="Galerie et aperçus"> |

## 🖥️ Systèmes compatibles

| Élément | Exigence |
|---|---|
| **Système** | N'importe quelle distribution Linux (Fedora, RHEL, Ubuntu, Debian, Mint, Arch, Manjaro, openSUSE, Gentoo, Void, NixOS, Alpine…) **ou Windows 10 / 11** |
| **Python** | 3.8 ou plus récent (déjà présent sur presque toutes les distributions) |
| **Bibliothèques** | **Aucune** : uniquement la bibliothèque standard de Python |
| **Interface** | N'importe quel navigateur (Firefox, Chromium, Chrome, Epiphany…) ; mode texte disponible sans écran |
| **Bureau** | GNOME, KDE Plasma, Xfce, Cinnamon, MATE, LXQt… X11 et Wayland |
| **Architecture** | x86_64, ARM (Raspberry Pi), etc. |
| **Droits** | Mot de passe administrateur pour lire un disque (pkexec, sudo ou doas ; fenêtre UAC sous Windows) ; aucun pour analyser une image |
| **Facultatif** | `sleuthkit` pour les noms d'origine sur ext2/3/4, HFS+, APFS…, la chronologie et les images E01/VHD/VMDK ; `smartmontools` pour la santé complète du disque |
| **Espace disque** | Celui des fichiers récupérés ; mode « disque abîmé » : la taille du disque en plus |

## 🚀 Installation

### ⚡ Installation en une ligne

```bash
curl -fsSL https://raw.githubusercontent.com/asblPixels/Mosaik/main/scripts/install-linux.sh | bash
```

Le script :
1. détecte votre distribution ;
2. vérifie Python 3 et propose d'installer **The Sleuth Kit** ;
3. télécharge Mosaïk ;
4. ajoute **Mosaïk** au menu des applications.

> ℹ️ Tant que le dépôt est **privé**, cette commande ne fonctionne pas sans connexion à GitHub : utilisez l'installation manuelle ci-dessous.

### 🪟 Windows 10 / 11

1. **[Téléchargez Mosaik.exe](https://github.com/asblPixels/Mosaik/releases/latest/download/Mosaik.exe)** (un seul fichier, rien d'autre à installer).
2. **Double-cliquez** dessus et acceptez l'autorisation administrateur : elle est nécessaire pour lire un disque.
3. Mosaïk s'ouvre dans votre navigateur.

L'exécutable est compilé et testé automatiquement sur une vraie machine Windows avant chaque publication ([Releases](https://github.com/asblPixels/Mosaik/releases)).
En cas de souci, le journal se trouve dans `%LOCALAPPDATA%\Mosaik\mosaik.log`.

<details><summary>Autre méthode : installateur avec Python</summary>

Téléchargez le ZIP (**Code → Download ZIP**), décompressez-le, puis double-cliquez sur `scripts\install-windows.bat` : il installe Python si besoin (winget) et crée les raccourcis menu Démarrer et Bureau.
</details>

> Facultatif : pour les noms d'origine, installez [The Sleuth Kit pour Windows](https://www.sleuthkit.org/sleuthkit/download.php) et ajoutez son dossier `bin` au PATH.

### 🐧 Linux — Étape 1 — Télécharger

```bash
git clone https://github.com/asblPixels/Mosaik.git
cd Mosaik
```

> Pas de `git` ? Téléchargez le ZIP (bouton **Code → Download ZIP**) et décompressez-le.

### Étape 2 — (Facultatif, recommandé) Installer The Sleuth Kit

| Distribution | Commande |
|---|---|
| Fedora / RHEL / CentOS | `sudo dnf install sleuthkit` |
| Debian / Ubuntu / Mint | `sudo apt install sleuthkit` |
| Arch / Manjaro / EndeavourOS | `sudo pacman -S sleuthkit` |
| openSUSE | `sudo zypper install sleuthkit` |
| Gentoo | `sudo emerge app-forensics/sleuthkit` |
| Void | `sudo xbps-install sleuthkit` |
| NixOS | `nix-env -iA nixpkgs.sleuthkit` |

### Étape 3 — Installer

```bash
./install.sh
```

Pas besoin de droits administrateur : Mosaïk est installé dans votre dossier personnel (`~/.local`), avec son icône dans le menu des applications.

### Étape 4 — Lancer

Cherchez **Mosaïk** dans le menu des applications, ou tapez :

```bash
mosaik
```

Sans installation, depuis le dossier téléchargé : `python3 mosaik.py`.

### Vérifier que tout fonctionne

```bash
python3 --version                       # 3.8 ou plus
command -v fls icat mmls && echo "The Sleuth Kit OK"
mosaik --version
```

### Désinstaller

```bash
./uninstall.sh
```

Les fichiers déjà récupérés sont conservés.

## 🎬 Utilisation

1. **Lancez Mosaïk.** Votre mot de passe administrateur est demandé (nécessaire pour lire un disque), puis le navigateur s'ouvre.
2. **Étape 1 — Choisir le disque.** Cliquez sur le disque ou la partition, ou indiquez le chemin d'une image. Choisissez le **disque entier** si la partition a été supprimée ou reformatée. Les disques en cours d'utilisation sont signalés. La santé du disque est lue en arrière-plan : s'il faiblit, l'outil « Image disque » est conseillé.
3. **Étape 2 — Choisir l'outil** : *Récupérer mes fichiers* (le plus complet), *Fichiers supprimés*, *Recherche profonde*, *Image disque*, *Partitions* ou *Santé du disque*. Survolez une carte pour savoir quand l'utiliser.
4. **Étape 3 — Lancer.** Vérifiez les réglages (types de fichiers, doublons, dossier de destination **sur un autre disque**…) et lancez. Suivez la vitesse, le temps restant et les fichiers retrouvés ; cliquez sur un fichier pour l'aperçu.
5. À la fin : **Rapport client** pour une page récapitulative à imprimer ou enregistrer en PDF.

### Les couleurs de la mosaïque

| Couleur | Signification |
|---|---|
| ⬛ Gris foncé | Pas encore lu |
| 🟦 Gris bleu | Zone vide / données sans fichier reconnu |
| 🔵 Bleu | Images |
| 🟡 Jaune | Documents |
| 🟢 Vert | Audio |
| 🩷 Rose | Vidéos |
| 🟣 Violet | Archives |
| 🟠 Orange | Fichier fragmenté recollé |
| 🔴 Rouge | Zone illisible (secteurs abîmés) |

### Ce que vous obtenez

Les fichiers sont rangés dans `~/Mosaik-recuperation/mosaik-AAAAMMJJ-HHMMSS/` :

```
mosaik-20261116-220315/
├── Noms d'origine/        fichiers supprimés avec leur nom et dossier (moteur intégré ou The Sleuth Kit)
│   └── partition1_NTFS/Users/Marie/Photos/vacances.jpg
├── Images/JPG/ …          photos et images trouvées par signature, rangées par extension
├── Photos RAW/NEF/ …      photos RAW des appareils photo
├── Documents/PDF/ …       PDF, Word, Excel, LibreOffice, RTF, SQLite…
├── Mails/PST/ …           boîtes et messages Outlook
├── Audio/  Vidéos/  Archives/
├── rapport.csv            liste complète : état, fragments, position, MD5, SHA-256
├── chronologie.csv        activité des fichiers (création, modification, accès)
├── partitions.txt         partitions et systèmes de fichiers détectés
└── LISEZMOI.txt           explication des résultats
```

| État | Signification |
|---|---|
| **complet** | Fichier retrouvé en un seul morceau |
| **reconstruit** | Fichier fragmenté, fragments réassemblés et validés |
| **partiel** | Une partie manque ; le début est souvent utilisable |
| **intact** | Fichier lu par le système de fichiers, emplacement certain |
| **probable** | Fichier supprimé retrouvé avec son nom ; à ouvrir pour vérifier |
| **écrasé ?** | Une partie de ses clusters a été réutilisée depuis la suppression |

### Réglages avancés

| Réglage | Par défaut | Rôle |
|---|---|---|
| Recherche profonde | non | Cherche aussi entre les secteurs (plus lent ; anciennes cartes mémoire) |
| Taille de cluster | 4096 octets | Granularité des fragments recherchés |
| Distance max. entre fragments | 1024 clusters (4 Mo) | Jusqu'où chercher la suite d'un fichier coupé |
| Taille minimale | 2048 octets | Ignore les vignettes et miettes |
| Base de hachages | — | Fichier NSRL / md5sum pour repérer les fichiers connus |

### Mode texte (serveurs, live USB, sans écran)

```bash
sudo mosaik --cli /dev/sdb --sortie /media/externe/recup
sudo mosaik --cli /dev/sdb --cloner --sortie /media/externe/recup       # disque abîmé
mosaik --cli disque.E01 --types jpg,png,pdf --hachages NSRLFile.txt     # image forensique
```

| Option | Rôle |
|---|---|
| `--cli SOURCE` | Disque, partition ou image à analyser |
| `--sortie DOSSIER` | Où ranger les fichiers |
| `--types LISTE` | `jpg,png,gif,bmp,tiff,raf,psd,pdf,zip,ole,rtf,pst,sevenz,rar,gz,bz2,xz,riff,mp4,mkv,asf,flv,mp3,flac,ogg,aiff,sqlite` |
| `--cloner` | Copier d'abord le disque abîmé vers une image |
| `--profond` | Recherche hors des limites de secteur |
| `--sans-tsk` | Ne pas utiliser The Sleuth Kit |
| `--sans-signatures` | Uniquement les noms d'origine (The Sleuth Kit) |
| `--hachages FICHIER` | Base de hachages (NSRL, md5sum…) |
| `--sans-root` | Ne pas demander les droits (pour analyser une image) |
| `--version` | Afficher la version |

### Image disque, partitions et santé (ligne de commande)

```bash
sudo mosaik turbo image /dev/sdb /media/externe/Images --compresser   # relancez la même commande pour reprendre
sudo mosaik turbo partitions /dev/sdb --rechercher                     # --profonde : secteur par secteur
sudo mosaik turbo sante /dev/sdb                                       # code de sortie : 0 bon, 1 à surveiller, 2 critique
mosaik --cli /media/externe/Images/image-sdb.img.gz --sortie ~/Recup   # récupérer depuis l'image compressée
```

### Effacement sécurisé d'un SSD (ligne de commande)

```bash
sudo mosaik turbo effacer                       # liste des disques, avec ce qui interdit l'effacement
sudo mosaik turbo effacer /dev/nvme0n1          # plan seul : méthodes, commandes exactes — rien n'est effacé
sudo mosaik turbo effacer /dev/nvme0n1 --confirmer "EFFACER S4EWNX0R123456"   # effacement DÉFINITIF
```

Le certificat d'effacement (JSON + TXT) est enregistré dans `~/Mosaik-effacements/`. Si un ATA Secure Erase est interrompu, le disque se déverrouille avec `hdparm --security-disable mosaik /dev/sdX`.

Sous Windows, le plus simple est l'écran « Effacement sécurisé » de `Mosaik.exe`. Depuis les sources, dans une invite de commandes administrateur : `python mosaik.py turbo effacer \\.\PhysicalDrive2` (plan seul), puis la même commande avec `--confirmer "EFFACER <n° de série>"`.

## 💡 Conseils pour maximiser les chances

- 🛑 **N'utilisez plus le disque concerné** dès que vous constatez la perte : chaque nouvelle écriture peut écraser vos fichiers. N'installez pas Mosaïk dessus.
- 💾 Récupérez **toujours vers un autre disque** (Mosaïk le refuse de toute façon).
- 🔊 Disque qui claque, ralentit ou affiche des erreurs : cochez **« Le disque est abîmé »** pour ne le lire qu'une fois.
- ⚡ **SSD** : la commande TRIM efface souvent définitivement les données supprimées. Agissez vite, débranchez le SSD si possible.
- 🧊 Disque qui ne tourne plus du tout ou n'est plus reconnu : panne mécanique ou électronique, un logiciel ne peut rien. Ne l'ouvrez pas.

## 🗂️ Structure du projet

```
Mosaik/
├── mosaik.py                 # Point d'entrée (mince) : `python3 mosaik.py`, `mosaik turbo …`
├── mosaik_app/               # Application : moteur de recherche profonde, récupération, disques, serveur local (api/),
│                             #   fenêtre et cycle de vie, ligne de commande — carte dans CONTRIBUTING.md
├── ui.html · ui/             # Interface : structure (ui.html), style (ui/mosaik.css), scripts (ui/js/), sans dépendance
├── turbo/                    # Moteurs : partitions (MBR/GPT), fs_undelete (NTFS/FAT/exFAT), imager (image disque),
│                             #   health (SMART), client_report, sanitize (effacement) ; Organiser & rechercher
├── install.sh / uninstall.sh # Installation pour l'utilisateur courant
├── scripts/
│   ├── install-linux.sh      # Installation en une ligne (toutes distributions)
│   └── install-windows.bat   # Installation Windows (double-clic) + .ps1
├── web/                      # Version en ligne : pont navigateur (web.js) et moteur en Web Worker
├── docs/                     # Site publié par GitHub Pages (généré par tools/build_web.py) + captures
├── packaging/
│   └── mosaik.desktop        # Entrée du menu des applications
├── assets/                   # Logo, icônes (SVG + PNG 16→512), aperçu social
├── assets/fonts/             # Police Poppins intégrée (SIL OFL 1.1)
├── tools/brand.py            # Génère logo et icônes (couleurs Pixel's, Poppins)
├── tests/                    # pytest : carving, fichiers supprimés, partitions, image disque, interface, serveur
├── .github/                  # CI, modèles de tickets
├── CHANGELOG.md · CONTRIBUTING.md · LICENSE
└── README.md · README.fr.md
```

## 🧪 Tests

```bash
pip install pillow pytest
python3 -m pytest tests
```

Les tests fabriquent des volumes synthétiques (FAT16, exFAT, NTFS, MBR, GPT), une image avec plus de vingt formats de fichiers dont un GZIP fragmenté, un disque aux secteurs défectueux simulés pour l'image disque (carte, reprise, compression, vérification), vérifient que chaque élément interactif de l'interface a son aide au survol, et pilotent le serveur local par son API. Le test historique (`test_recuperation.py`) fabrique une image disque contenant des photos, un PDF et un document Word, dont **trois fragmentés** (JPEG, PNG, DOCX) au milieu de données parasites, lance Mosaïk et vérifie que chaque fichier est récupéré **à l'identique, octet pour octet**.

## 🐛 Dépannage

### « Lecture impossible de /dev/sdX »
Mosaïk n'a pas les droits administrateur. Relancez-le depuis le menu (le mot de passe est demandé) ou avec `sudo mosaik`.

### Le navigateur ne s'ouvre pas
Copiez le lien `http://127.0.0.1:…/?t=…` affiché dans le terminal et collez-le dans votre navigateur.

### Le disque n'apparaît pas
Cliquez sur **↻ Actualiser**. Vérifiez qu'il est reconnu : `lsblk`. S'il n'y apparaît pas, le problème est matériel (câble, alimentation, adaptateur USB).

### « Le dossier de sortie est sur le disque à récupérer »
C'est une protection : choisissez un dossier sur un autre disque.

### The Sleuth Kit est indiqué « absent »
Installez le paquet `sleuthkit` de votre distribution (voir l'étape 2), puis relancez Mosaïk.

### Une photo « reconstruit » s'affiche avec une bande grise ou décalée
Le recollage des JPEG est probable, pas certain. Gardez la photo : la partie haute est presque toujours correcte. Essayez aussi d'augmenter la *distance max. entre fragments*.

### L'analyse est lente
Depuis la version 2.0, les zones abîmées sont sautées rapidement. La vitesse dépend ensuite surtout du support : une clé USB 2.0 lit à ~20 Mo/s (1 To ≈ 14 h), un disque USB 3.0 à ~120 Mo/s (1 To ≈ 2 h 30). Pour aller plus vite : décochez les formats inutiles et, si The Sleuth Kit est installé, décochez la recherche par signature pour ne récupérer que les fichiers supprimés avec leur nom (quelques minutes).

### Windows : « Windows a protégé votre ordinateur » (SmartScreen)
Cliquez sur **Informations complémentaires → Exécuter quand même** : le script n'est pas signé numériquement, comme la plupart des logiciels libres.

### Windows : le disque n'apparaît pas
Mosaïk n'a pas été autorisé en administrateur. Relancez-le et acceptez la fenêtre de contrôle de compte (UAC).

## 🤝 Besoin d'un coup de main ?

Mosaïk est créé par **Pixel's ASBL**, un atelier d'inclusion numérique.
Vous ne voulez pas le faire vous-même, ou le disque ne répond plus ? Contactez-nous : nous récupérons vos données ou vous accompagnons pas à pas.

📞 +32 456 96 03 28 · ✉️ info@asblpixels.be · 🌐 [asblpixels.be](https://www.asblpixels.be) · [Facebook](https://www.facebook.com/asblpixels)

⭐ **Le projet vous plaît ? Mettez une étoile au dépôt** : c'est le moyen le plus simple d'aider d'autres personnes à le trouver.

## 🙏 Remerciements

Ce projet s'appuie sur le travail remarquable de :

- **[The Sleuth Kit](https://www.sleuthkit.org/)** (Brian Carrier et contributeurs) : analyse des partitions et systèmes de fichiers.
- **[PhotoRec / TestDisk](https://www.cgsecurity.org/)** (Christophe Grenier) : référence de la récupération par signature, source d'inspiration.
- **[GNU ddrescue](https://www.gnu.org/software/ddrescue/)** : méthode de copie des disques abîmés.
- **[NIST NSRL](https://www.nist.gov/itl/ssd/software-quality-group/national-software-reference-library-nsrl)** : base de hachages de référence.
- La recherche sur le **recollage de fichiers fragmentés** (Garfinkel, Pal & Memon, DFRWS).
- **[Python](https://www.python.org/)** et toute la communauté du logiciel libre.

## 📚 Sources et références

- The Sleuth Kit — description et outils : https://www.sleuthkit.org/sleuthkit/desc.php
- The Sleuth Kit — documentation : https://wiki.sleuthkit.org/
- Format PNG (spécification W3C) : https://www.w3.org/TR/png/
- Format JPEG (ITU-T T.81) : https://www.w3.org/Graphics/JPEG/itu-t81.pdf
- Format ZIP (APPNOTE PKWARE) : https://pkware.cachefly.net/webdocs/casestudies/APPNOTE.TXT
- Format de fichier SQLite : https://www.sqlite.org/fileformat.html
- ISO base media file format (MP4/MOV/HEIC) : ISO/IEC 14496-12
- Simson Garfinkel, *Carving contiguous and fragmented files with fast object validation*, DFRWS 2007
- A. Pal, N. Memon, *The evolution of file carving*, IEEE Signal Processing Magazine, 2009

## 👨‍💻 Créateurs

**Mosaïk** est créé et maintenu par **[asblPixels](https://github.com/asblPixels)** dans le cadre de son initiative de logiciels libres.

| Rôle | Personne |
|---|---|
| 💡 Idée originale | **M. Stéphane Quain** |
| 🤝 Participation au projet | **M. Stéphane Quain** |
| 🧪 Bêta-test | **M. Stéphane Quain** |
| 🛠️ Développement et maintenance | [asblPixels](https://github.com/asblPixels) |

Contributions, signalements de bugs et idées sont les bienvenus : voir [CONTRIBUTING.md](CONTRIBUTING.md).

## 📜 Licence

Ce projet est sous licence **MIT** : voir [LICENSE](LICENSE). The Sleuth Kit est un projet distinct (licences IBM Public License / CPL / GPL selon les modules), utilisé uniquement s'il est installé. La police [Poppins](https://github.com/itfoundry/Poppins) est intégrée sous licence SIL Open Font License 1.1 ([assets/fonts/OFL.txt](assets/fonts/OFL.txt)).

## ⚠️ Avertissement légal

Mosaïk est destiné à récupérer **vos propres données**, ou celles d'une personne qui vous a **donné son accord**.

- ✅ Vos disques, clés et cartes mémoire, ou ceux d'un proche / client avec son accord.
- ⚠️ Récupérer les données d'un appareil qui ne vous appartient pas sans autorisation est interdit (vie privée, RGPD).
- ⚠️ Aucun logiciel ne garantit la récupération : les données écrasées ou effacées par TRIM sont perdues définitivement.
- ❌ Mosaïk n'est pas un outil d'expertise judiciaire certifié ; pour une procédure légale, faites appel à un expert.

---

<div align="center">

Fait avec ❤️ par [asblPixels](https://github.com/asblPixels) · Logiciel libre · Licence MIT

</div>
