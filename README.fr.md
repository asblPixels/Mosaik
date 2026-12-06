<div align="center">

<img src="docs/noel.svg" width="900" alt="Joyeuses fêtes">

<img src="assets/mosaik-256.png" width="160" alt="Logo Mosaïk">

# Mosaïk 10 — récupération de données et effacement sécurisé gratuits pour Windows

**Retrouver, récupérer et effacer pour de bon. Gratuit, libre, sans abonnement.**

Windows 10/11 · [🇬🇧 English](README.md)

[![Licence MIT](https://img.shields.io/badge/licence-MIT-yellow.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-10.0.3-26EFC5.svg)](CHANGELOG.md)
[![CI](https://github.com/asblPixels/Mosaik/actions/workflows/ci.yml/badge.svg)](https://github.com/asblPixels/Mosaik/actions/workflows/ci.yml)

### [⬇ Installer Mosaïk pour Windows](https://github.com/asblPixels/Mosaik/releases/latest/download/Mosaik-Setup.exe)

<img src="docs/v7-analyse.png" width="900" alt="Mosaïk : carte du disque et fichiers retrouvés">

</div>

## En une phrase

Mosaïk retrouve les photos, documents, musiques et vidéos perdus sur un disque, une clé USB ou une carte mémoire, **même quand les fichiers sont fragmentés**, et efface définitivement un disque avec certificat. Le disque analysé n'est **jamais écrit**.

## Une seule fenêtre, tous les outils

<img src="docs/v7-accueil.png" width="900" alt="Accueil : tous les outils, parcours en 3 étapes">

**Accueil en 3 étapes** : choisir l'outil (tous visibles, rangés par usage), choisir le disque, lancer. La page « Tâche en cours » montre la carte du disque, le journal et les fichiers retrouvés, avec aperçu des photos, audio, vidéo et PDF.

<img src="docs/v7-reglages.png" width="900" alt="Mode avancé : tous les réglages sur une page">

**Mode avancé** (menu de gauche) : tous les réglages sur une seule page, en groupes repliables (méthode, types de fichiers, erreurs matérielles, RAID, vue hexadécimale). La santé S.M.A.R.T. et la lecture seule restent en haut.

## Ce que Mosaïk fait, très exactement

| Besoin | Ce que fait Mosaïk |
|---|---|
| **Fichiers supprimés** | Moteur intégré : NTFS, FAT12/16/32, exFAT, ext2/3/4, XFS, Btrfs, F2FS, JFS, HFS, HFS+, MFS, APFS, UDF, ISO 9660, iPod, sans outil externe. Plus de 30 systèmes reconnus (ReFS, ZFS, LVM, LUKS…). |
| **Téléphones et tablettes** | Copie en lecture seule des fichiers visibles d'un Android ou d'un iPhone/iPad (pas la mémoire brute ni les fichiers supprimés). |
| **Disque formaté ou partition perdue** | Recherche par signature de **420 formats de fichiers** (liste complète plus bas). **Réassemble** les PNG, JPEG, Office/ZIP et GZIP fragmentés et vérifie le résultat (CRC). Retrouve aussi la **MFT NTFS** sans secteur de démarrage. |
| **Disque qui clique ou ralentit** | « Image d'abord » : copie des zones saines, puis des zones abîmées, reprise exacte après coupure, `.img` ou `.img.gz`, empreintes SHA-256/MD5, carte des secteurs (format ddrescue). Réglages : lecture inversée, relectures, taille des blocs, temps maximal. |
| **Partitions** | Analyse MBR/GPT, recherche des partitions perdues, réparation toujours sur copie, jamais sur le disque. |
| **Santé** | S.M.A.R.T. expliqué en mots simples, avec un verdict et un conseil. |
| **RAID et NAS** | Reconstruction virtuelle RAID 0, 1, 5, JBOD (Synology, QNAP, mdadm), même avec un membre manquant. |
| **Disques chiffrés** | Déverrouillage BitLocker, LUKS, VeraCrypt avec la clé connue, en lecture seule. |
| **Clonage, découpage, formatage** | Copie disque à disque, découpage et recollage d'image vérifiés (SHA-256), formatage, tous avec phrase de confirmation. |
| **Effacement certifié** | NVMe Sanitize ou écrasement complet (NIST SP 800-88), vérification par échantillons, **certificat PDF au nom et au logo de l'atelier**. Disque système refusé. |
| **Organiser et chercher** | Tri par type réel, doublons écartés, index de recherche, sources réseau (SMB, NFS, SFTP). |
| **Suivi et rapports** | CPU, RAM, températures avec pause automatique ; analyse hexadécimale ; rapport client à imprimer ou enregistrer en PDF ; rapport CSV avec empreintes. |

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

Python 3.8+ suffit, aucune bibliothèque externe. Droits administrateur pour lire un disque (aucun pour une image).

## Utiliser

1. Choisir le disque (le disque **entier** si la partition a été supprimée ou formatée), ou coller le chemin d'une image.
2. Régler si besoin : méthode, types de fichiers, erreurs matérielles.
3. **Lancer l'analyse**, suivre la carte, ouvrir les fichiers retrouvés.

Les fichiers sont écrits dans `~/Mosaik-recuperation/mosaik-AAAAMMJJ-HHMMSS/`, triés par type, avec `rapport.csv` et `LISEZMOI.txt`. Statuts : **complet**, **reconstruit** (fragments validés), **partiel**, **intact** (lu via le système de fichiers), **probable**, **écrasé ?**.

Ligne de commande : `sudo mosaik --cli /dev/sdb --sortie /media/externe/recup` (options : `--cloner`, `--profond`, `--types`, `--sans-tsk`…). Outils : `mosaik turbo image | partitions | sante | effacer | run | search`.

## Sécurité

- Disque source ouvert en **lecture seule** ; Mosaïk refuse d'enregistrer sur le disque analysé.
- Interface accessible **uniquement depuis l'ordinateur** (127.0.0.1, jeton aléatoire).
- Écriture (effacement, clonage, formatage) : disque entier uniquement, système refusé, phrase à recopier.
- Téléchargements d'outils limités à des adresses HTTPS autorisées, avec empreinte vérifiée.

## Conseils

- Dès la perte, **cessez d'utiliser le disque** et récupérez toujours **vers un autre disque**.
- Disque qui clique : faites l'image d'abord. SSD : le TRIM efface souvent pour de bon, agissez vite.
- Disque qui ne tourne pas ou n'est pas détecté : panne matérielle, aucun logiciel ne peut aider.

## Contribuer

Tests : `pip install pillow pytest && python3 -m pytest tests`. Architecture : [CONTRIBUTING.md](CONTRIBUTING.md). Historique : [CHANGELOG.md](CHANGELOG.md).

Conçu et développé par **Mehdy Sghaiar** — **[Pixel's ASBL](https://github.com/asblPixels)** (Boussu, Belgique). Concept de la recherche des fichiers fragmentés et bêta-test : Stéphane Quain. Licence MIT.
