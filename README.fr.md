<div align="center">

<img src="docs/noel.svg" width="900" alt="Joyeuses fêtes">

<img src="assets/mosaik-256.png" width="160" alt="Logo Mosaïk">

# Mosaïk — récupération de données et effacement sécurisé gratuits pour Windows

**Retrouver, récupérer et effacer pour de bon. Gratuit, libre, sans abonnement.**

Windows 10/11 · [🇬🇧 English](README.md)

[![Licence MIT](https://img.shields.io/badge/licence-MIT-yellow.svg)](LICENSE)
[![Version](https://img.shields.io/github/v/release/asblPixels/Mosaik)](CHANGELOG.md)
[![CI](https://github.com/asblPixels/Mosaik/actions/workflows/ci.yml/badge.svg)](https://github.com/asblPixels/Mosaik/actions/workflows/ci.yml)

### [⬇ Installer Mosaïk pour Windows](https://github.com/asblPixels/Mosaik/releases/latest/download/Mosaik-Setup.exe)

</div>

[Fonctionnalités](#ce-que-mosaïk-fait-très-exactement) · [Tutoriel](#tutoriel-de-récupération) · [Historique](#historique-des-versions) · [Journal détaillé](CHANGELOG.md)

## En une phrase

Mosaïk retrouve les photos, documents, musiques et vidéos perdus sur un disque, une clé USB ou une carte mémoire, **même quand les fichiers sont fragmentés**, et efface définitivement un disque avec certificat. La récupération lit la source. Le clonage, le formatage et l’effacement écrivent sur leur cible.

## Une seule fenêtre, tous les outils

**Accueil en 3 étapes** : choisir l'outil (tous visibles, rangés par usage), choisir le disque, lancer. La page « Tâche en cours » montre la carte du disque, le journal et les fichiers retrouvés, avec aperçu des photos, audio, vidéo et PDF.

**Mode avancé** (menu de gauche) : tous les réglages sur une seule page, en groupes repliables (méthode, types de fichiers, erreurs matérielles, RAID, vue hexadécimale). La santé S.M.A.R.T. et la lecture seule restent en haut.

## Aperçu de l’interface

Captures de Mosaïk 16.1.0, interface française. L’accueil regroupe les fonctions par usage ; le mode avancé rassemble les réglages et garde la lecture seule visible.

<p align="center"><img src="docs/capture-accueil-16-1.png" width="100%" alt="Accueil de Mosaïk 16.1.0, avec les fonctions groupées par usage"></p>
<p align="center"><img src="docs/capture-mode-avance-16-1.png" width="100%" alt="Mode avancé de Mosaïk 16.1.0, réglages d’analyse et lecture seule"></p>

## Ce que Mosaïk fait, très exactement

| Besoin | Ce que fait Mosaïk |
|---|---|
| **Fichiers supprimés** | Moteur intégré : NTFS, FAT12/16/32, exFAT, ext2/3/4, XFS, Btrfs, F2FS, JFS, HFS, HFS+, MFS, APFS, UDF, ISO 9660, iPod, sans outil externe. Plus de 30 systèmes reconnus (ReFS, ZFS, LVM, LUKS…). |
| **Téléphones et tablettes** | Copie en lecture seule des fichiers visibles d'un Android ou d'un iPhone/iPad (pas la mémoire brute ni les fichiers supprimés). |
| **Disque formaté ou partition perdue** | Recherche par signature de **420 formats de fichiers** (liste complète plus bas). **Réassemble** les PNG, JPEG, Office/ZIP et GZIP fragmentés et vérifie le résultat (CRC). Retrouve aussi la **MFT NTFS** sans secteur de démarrage. |
| **Disque détecté mais instable** | Support détecté mais instable : « Image d’abord » copie les zones saines, puis des zones abîmées, reprise avec l’image et sa carte correspondante, `.img` ou `.img.gz`, empreintes SHA-256/MD5, carte des secteurs (format ddrescue). Réglages : lecture inversée, relectures, taille des blocs, temps maximal. |
| **Partitions** | Analyse MBR/GPT, recherche des partitions perdues, réparation toujours sur copie, jamais sur le disque. |
| **Santé** | S.M.A.R.T. expliqué en mots simples, avec un verdict et un conseil. |
| **RAID et NAS** | Reconstruction virtuelle RAID 0, 1, 5, 6, 10, JBOD (Synology, QNAP, mdadm), avec des membres manquants si le niveau de RAID et la redondance le permettent. |
| **Disques chiffrés** | Déverrouillage BitLocker, LUKS, VeraCrypt avec la clé connue, puis récupération en lecture seule. |
| **Clonage, découpage, formatage** | Copie disque à disque, découpage et recollage d'image vérifiés (SHA-256), formatage. Le clonage et le formatage demandent confirmation. |
| **Effacement certifié** | NVMe Sanitize ou écrasement complet (NIST SP 800-88), vérification par échantillons, **certificat PDF au nom et au logo de l'atelier**. Disque système refusé. |
| **Organiser et chercher** | Tri par type réel, doublons écartés, index de recherche, sources réseau (SMB, NFS, SFTP). |
| **Suivi et rapports** | CPU, RAM, températures avec pause automatique ; analyse hexadécimale ; rapport client à imprimer ou enregistrer en PDF ; rapport CSV avec empreintes. |

| **Réparation de fichiers** | Produit une copie réparée pour les structures JPEG, PNG, MP4/MOV, Office/ODF, ZIP et PDF prises en charge, avec rapport. |
| **Historique des suppressions NTFS** | Le journal USN peut retrouver les noms et chemins de fichiers supprimés récemment même si leur entrée a été réutilisée. Le contenu dépend des données encore lisibles. |
| **Diagnostic guidé et interventions** | Six situations proposent des réglages. Le mode avancé permet de limiter la zone à analyser et de rouvrir des sessions .mosaik. Le guide de secours couvre Linux et Windows PE. |
| **Explorer et sélectionner** | Arborescence, filtres, aperçus et copie des fichiers choisis. Le tri photo regroupe les copies par date ou appareil et repère les images similaires. |
| **Outils externes** | Le gestionnaire indique les sources officielles d’outils comme TestDisk, PhotoRec, Windows File Recovery et Recuva. Leurs propres prérequis s’appliquent. |

**420 désigne les formats reconnus par signature.** Le nombre de fichiers récupérés dépend du support et de la méthode.

<!-- formats:debut -->
## Les 420 formats retrouvés par signature

Liste complète, sans raccourci : chaque extension ci-dessous est reconnue par sa signature, même après suppression, formatage ou disque endommagé. Les fichiers retrouvés avec leur nom par le moteur intégré (NTFS, FAT, exFAT, ext4, APFS…) ne se limitent pas à cette liste : tout type de fichier est récupéré.

**Images** (63) : `.ai`, `.avif`, `.blp`, `.bmp`, `.bpg`, `.cin`, `.clip`, `.cpt`, `.cur`, `.dcm`, `.dcx`, `.dds`, `.dpx`, `.emf`, `.eps`, `.exr`, `.fits`, `.flif`, `.gif`, `.hdr`, `.heic`, `.icns`, `.ico`, `.j2k`, `.jb2`, `.jng`, `.jp2`, `.jpg`, `.jpm`, `.jpx`, `.jxl`, `.jxr`, `.ktx`, `.ktx2`, `.miff`, `.mj2`, `.mng`, `.pam`, `.pbm`, `.pcd`, `.pcx`, `.pdn`, `.pfm`, `.pgm`, `.pic`, `.png`, `.ppm`, `.psb`, `.psd`, `.psp`, `.qoi`, `.ras`, `.sgi`, `.svg`, `.tga`, `.tif`, `.vtf`, `.webp`, `.wmf`, `.wpg`, `.xar`, `.xcf`, `.xpm`

**Audio** (60) : `.aac`, `.ac3`, `.adx`, `.aiff`, `.amr`, `.ape`, `.au`, `.bcstm`, `.bcwav`, `.bfstm`, `.bfwav`, `.bnk`, `.brstm`, `.caf`, `.dff`, `.dsf`, `.dts`, `.eac3`, `.flac`, `.flp`, `.fsb`, `.gbs`, `.gsf`, `.hca`, `.it`, `.m4a`, `.med`, `.mid`, `.mmf`, `.mod`, `.mp3`, `.mpc`, `.mtm`, `.mus`, `.ofr`, `.ogg`, `.okt`, `.opus`, `.psf`, `.psf2`, `.qsf`, `.ra`, `.s3m`, `.shn`, `.sid`, `.snsf`, `.spc`, `.ssf`, `.tak`, `.tta`, `.usf`, `.vgm`, `.voc`, `.vqf`, `.w64`, `.wav`, `.wma`, `.wv`, `.xm`, `.xwb`

**Documents** (38) : `.chm`, `.djvu`, `.doc`, `.docm`, `.docx`, `.epub`, `.hlp`, `.indd`, `.lit`, `.mobi`, `.odf`, `.odg`, `.odp`, `.ods`, `.odt`, `.ole`, `.one`, `.onetoc2`, `.pdb`, `.pdf`, `.ppt`, `.pptm`, `.pptx`, `.ps`, `.qxd`, `.rtf`, `.sqlite`, `.tex`, `.vsd`, `.vsdx`, `.wal`, `.wpd`, `.wri`, `.xls`, `.xlsb`, `.xlsm`, `.xlsx`, `.xps`

**Jeux** (35) : `.adf`, `.bsp`, `.crt`, `.d64`, `.dem`, `.ess`, `.fos`, `.g64`, `.gb`, `.gba`, `.gbc`, `.gcm`, `.mcr`, `.md`, `.mpq`, `.n64`, `.nds`, `.nes`, `.nsp`, `.pak`, `.pck`, `.rpa`, `.sav`, `.stfs`, `.t64`, `.tap`, `.unity3d`, `.v64`, `.vpk`, `.wad`, `.wbfs`, `.wux`, `.xbe`, `.xex`, `.z64`

**Textes et pages web** (35) : `.ass`, `.asx`, `.cue`, `.dae`, `.desktop`, `.enex`, `.fb2`, `.fodg`, `.fodp`, `.fods`, `.fodt`, `.gpx`, `.html`, `.ipynb`, `.kml`, `.lrc`, `.m3u`, `.m3u8`, `.mm`, `.nzb`, `.opml`, `.ovf`, `.pls`, `.rss`, `.sla`, `.smi`, `.smil`, `.srt`, `.ssa`, `.torrent`, `.vtt`, `.wpl`, `.xml`, `.xmp`, `.xspf`

**Vidéos** (33) : `.3gp`, `.avi`, `.bik`, `.bk2`, `.clpi`, `.dav`, `.flc`, `.fli`, `.flv`, `.ifo`, `.ivf`, `.lrv`, `.m2v`, `.m4v`, `.mkv`, `.mov`, `.mp4`, `.mpg`, `.mpls`, `.mts`, `.mxf`, `.nsv`, `.nut`, `.ogv`, `.r3d`, `.rm`, `.smk`, `.swf`, `.ts`, `.webm`, `.wmv`, `.wtv`, `.y4m`

**Archives** (29) : `.3mf`, `.7z`, `.Z`, `.a`, `.ace`, `.alz`, `.apk`, `.appx`, `.arj`, `.bz2`, `.cab`, `.cpio`, `.deb`, `.gz`, `.jar`, `.lz`, `.lz4`, `.lzh`, `.lzma`, `.lzo`, `.rar`, `.rpm`, `.sit`, `.tar`, `.tar.gz`, `.xz`, `.zip`, `.zoo`, `.zst`

**Programmes** (23) : `.bat`, `.c`, `.class`, `.core`, `.crx`, `.cs`, `.dex`, `.dll`, `.dylib`, `.efi`, `.elf`, `.exe`, `.luac`, `.macho`, `.o`, `.php`, `.pl`, `.py`, `.sh`, `.sln`, `.so`, `.sys`, `.wasm`

**CAO et 3D** (22) : `.3dm`, `.3ds`, `.blend`, `.c4d`, `.catpart`, `.dwf`, `.dwg`, `.dxf`, `.fbx`, `.gcode`, `.glb`, `.ma`, `.mb`, `.mtl`, `.obj`, `.ply`, `.shp`, `.shx`, `.skp`, `.step`, `.stl`, `.wrl`

**Photos RAW** (21) : `.3fr`, `.ari`, `.arw`, `.cine`, `.cr2`, `.cr3`, `.crw`, `.dcr`, `.dng`, `.erf`, `.iiq`, `.mef`, `.mrw`, `.nef`, `.orf`, `.pef`, `.raf`, `.rw2`, `.rwz`, `.srw`, `.x3f`

**Images disque** (15) : `.cramfs`, `.dmg`, `.e01`, `.esd`, `.hdd`, `.iso`, `.qcow`, `.qcow2`, `.squashfs`, `.vdi`, `.vhd`, `.vhdx`, `.vmdk`, `.vmx`, `.wim`

**Mails** (11) : `.dbx`, `.eml`, `.ics`, `.mbox`, `.msf`, `.msg`, `.nk2`, `.nsf`, `.pst`, `.vcf`, `.wab`

**Polices** (11) : `.afm`, `.bdf`, `.eot`, `.otf`, `.pcf`, `.pfb`, `.sfd`, `.ttc`, `.ttf`, `.woff`, `.woff2`

**Sauvegardes** (9) : `.asc`, `.csr`, `.kdb`, `.kdbx`, `.mbdb`, `.pem`, `.plist`, `.ppk`, `.psafe3`

**Traces Windows** (9) : `.dat`, `.dmp`, `.evt`, `.evtx`, `.inf`, `.lnk`, `.pf`, `.reg`, `.url`

**Bases de données** (6) : `.accdb`, `.db`, `.dbf`, `.edb`, `.mdb`, `.sql`

<!-- formats:fin -->

## Installer

- **Windows 10/11** : télécharger `Mosaik-Setup.exe`, l'ouvrir, suivre l'installation (Program Files, raccourcis, désinstalleur). Rien d'autre à installer.

L’installeur Windows inclut l’environnement d’exécution. Depuis les sources, utilisez Python 3.12, la version testée par la construction. L’accès brut au disque peut demander des droits élevés. Une image nécessite les droits de lecture du fichier.

## Tutoriel de récupération

1. **Préservez la source.** Cessez de l’utiliser. Si le système vous propose de l’initialiser, de la réparer ou de la formater, annulez. Préparez un autre support physique pour la sortie.
2. **Ouvrez Accueil.** Choisissez la carte qui décrit votre problème ou un outil du catalogue. Pour une suppression récente sur un disque stable, commencez par **Fichiers supprimés**. Pour une partition perdue ou formatée, recherchez d’abord les partitions et utilisez la **Recherche profonde** si nécessaire. Sur un support détecté mais instable, envisagez une **Image disque** avant l’analyse.
3. **Choisissez la source.** Identifiez le disque avec son modèle et sa capacité, ou collez le chemin de l’image. Pour une partition disparue, choisissez le disque entier ou son image. Les réglages de méthode, formats et lecture se trouvent dans **Mode avancé**.
4. **Réglez la destination et lancez.** Vérifiez le dossier de sortie sur un autre disque, puis lancez l’analyse. Suivez la progression dans **Tâche en cours**.
5. **Contrôlez les fichiers.** Ouvrez des exemples dans leurs applications d’origine. Consultez le statut et les rapports de sortie, notamment `rapport.csv` et `LISEZMOI.txt` lorsqu’ils sont présents. Gardez le disque source et l’image jusqu’à validation de la récupération.

Pour le choix de méthode, l’imagerie, les statuts, le RAID, les téléphones et le dépannage, consultez le [mini-wiki de récupération](docs/RECUPERATION.md).

En ligne de commande sous Linux, une récupération vers un disque externe peut s’effectuer avec `sudo mosaik --cli /dev/sdb --sortie /media/externe/recup`. Confirmez d’abord que `/dev/sdb` désigne la source et que la destination se trouve sur un autre support.

## Sécurité et limites

- La récupération ouvre la source en lecture seule. La destination des résultats doit être sur un autre disque.
- L’interface native écoute sur `127.0.0.1` et les opérations sont protégées par un jeton de session.
- Le clonage écrit sur la destination. Le formatage et l’effacement demandent une confirmation. Vérifiez le support cible avant de valider.
- Le résultat dépend de l’état du support, du chiffrement, de TRIM et de l’écrasement des données. Si le disque claque à répétition, se déconnecte ou contient des données irremplaçables, privilégiez l’arrêt et un diagnostic spécialisé.

## Historique des versions

Les prochains chantiers proposés (V17 à V19) sont dans la [feuille de route](docs/FEUILLE-DE-ROUTE.md). Le [journal détaillé](CHANGELOG.md) donne les ajouts, reprises, corrections et limites par version.

| Version | Évolutions et corrections |
|---|---|
| [13.1.0](CHANGELOG.md#version-1310) | Sélecteurs de fichiers et dossiers, confirmation finale différée de 10 secondes, sondes natives Windows et Linux. |
| [13.0.0](CHANGELOG.md#version-1300) | Voix par paliers de 10 %, bips, reflets et transitions douces. Changements intégrés à la version 13.1.0. |
| [12.5.0](CHANGELOG.md#version-1250) | Interface inspirée de GNOME, couleurs par famille, démarrage allégé, annonces vocales, tutoriels et mini-wiki. |
| [12.0.1](CHANGELOG.md#version-1201) | Traductions embarquées, correction des clés visibles et clarification des familles d’outils. |
| [12.0.0](CHANGELOG.md#version-1200) | Catalogue commun, cartes vectorielles, protections sur les écritures disque, le carving, la décompression et l’API locale. |
| [10.0.5](CHANGELOG.md#version-1005) | Lecture seule des zones HPA/DCO pendant la préparation, confirmation nécessaire pour leur retrait. |
| [10.0.4](CHANGELOG.md#version-1004) | Carillon d’ouverture joué par Windows. |
| [10.0.3](CHANGELOG.md#version-1003) | Recherche des MFT perdues bornée à 64 Gio et progression visible. Crédits précisés. |
| [10.0.2](CHANGELOG.md#version-1002) | Liste des 420 extensions rendue complète, son d’ouverture corrigé et smartctl embarqué. |
| [10.0.1](CHANGELOG.md#version-1001) | Animation d’ouverture recentrée et variante saisonnière. |
| [10.0.0](CHANGELOG.md#version-1000) | Guidage par situation, aperçu et extraction sélective, réparation de fichiers, journal USN, analyse par zone et sessions. |
| [9.0.0](CHANGELOG.md#version-900) | Lecteurs intégrés ext2/3/4 et APFS, instantanés et journaux, lancement en fin d’installation corrigé. |
| [8.0.1](CHANGELOG.md#version-801) | Retrait de The Sleuth Kit du chemin par défaut après des blocages de fls.exe. |
| [8.0.0](CHANGELOG.md#version-800) | Nouveaux systèmes de fichiers et signatures, téléphones, trois langues, historique, banc d’essai et secours USB. |
| [7.0.1](CHANGELOG.md#version-701) | Retour du parcours en trois étapes, suppression des consoles parasites, meilleure sonde CPU. |
| [7.0.0](CHANGELOG.md#version-700) | Outils avancés intégrés et gratuits, lecture inversée, vue hexadécimale et réglages matériels. |
| [6.0.0](CHANGELOG.md#version-600) | Hub central, charte Labo, sélection directe des disques et contrôle des relectures, blocs et délais. |
| [5.1.0](CHANGELOG.md#version-510) | Intégration historique de The Sleuth Kit avec contrôle d’empreinte à la construction. |
| [5.0.0](CHANGELOG.md#version-500) | Catalogue sur l’accueil, navigation regroupée, thèmes et état de tâche en direct. |
| [4.5.0](CHANGELOG.md#version-450) | Recherche de MFT sans partition et corrections de l’assistant d’effacement certifié. |
| [4.4.2](CHANGELOG.md#version-442) | Ouverture native avec installation de WebView2 vérifiée et accès Pro visible. |
| [4.4.1](CHANGELOG.md#version-441) | Accroche Ultra Turbo pour la compression et les empreintes. |
| [4.4.0](CHANGELOG.md#version-440) | Écrans génériques pour les outils avancés. |
| [4.3.3](CHANGELOG.md#version-433) | Texte des interdictions lisible et nettoyage des numéros de série. |
| [4.3.2](CHANGELOG.md#version-432) | Correction de la remise au premier plan et de la fermeture. |
| [4.3.1](CHANGELOG.md#version-431) | Assistant de destruction certifiée et diagnostic de fermeture. |
| [4.3.0](CHANGELOG.md#version-430) | Code modularisé, pause, miroir MFT, garde-fous sur les structures corrompues et journaux agrégés. |
| [4.2.0](CHANGELOG.md#version-420) | Effacement Windows, identification des disques et protections de la cible. |
| [4.1.0](CHANGELOG.md#version-410) | Fenêtre native Windows et corrections d’intégration. |
| [4.0.0](CHANGELOG.md#version-400) | Refonte de l’atelier avec récupération, imagerie, partitions et santé dans la même interface. |
| [3.1.0](CHANGELOG.md#version-310) | Interface et performances revues, effacement SSD et références aux outils complémentaires. |
| [3.0.2](CHANGELOG.md#version-302) | Windows vérifie l’élévation réelle et teste l’accès en lecture seule. Les erreurs incluent le message système. |
| [3.0.1](CHANGELOG.md#version-301) | Paquet Linux et correctifs d’installation et de détection. |
| [3.0.0](CHANGELOG.md#version-300) | Mosaïk Turbo pour classer, indexer et retrouver les fichiers. |
| [2.2.0](CHANGELOG.md#version-220) | Distribution sous forme de Mosaik.exe pour Windows. |
| [2.1.0](CHANGELOG.md#version-210) | Introduction de la version en ligne historique, retirée en 10.0.0. |
| [2.0.0](CHANGELOG.md#version-200) | Portage Windows, accélérations du moteur, documentation et distribution. |
| [1.0.0](CHANGELOG.md#version-100) | Première version publique de la récupération de fichiers. |

## Contribuer

Tests : `pip install pillow pytest && python3 -m pytest tests`. Architecture : [CONTRIBUTING.md](CONTRIBUTING.md). Historique : [CHANGELOG.md](CHANGELOG.md).

Conçu et développé par **Mehdy Sghaiar** — **[Pixel's ASBL](https://github.com/asblPixels)** (Boussu, Belgique). Concept de la recherche des fichiers fragmentés et bêta-test : Stéphane Quain. Licence MIT.
