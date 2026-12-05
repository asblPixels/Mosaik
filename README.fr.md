<div align="center">

<img src="assets/mosaik-256.png" width="160" alt="Logo Mosaïk">

# Mosaïk 8

**Retrouver, récupérer et effacer pour de bon. Gratuit, libre, sans abonnement.**

Windows (.exe) et Linux · [🇬🇧 English](README.md)

[![Licence MIT](https://img.shields.io/badge/licence-MIT-yellow.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-8.0.1-26EFC5.svg)](CHANGELOG.md)
[![CI](https://github.com/asblPixels/Mosaik/actions/workflows/ci.yml/badge.svg)](https://github.com/asblPixels/Mosaik/actions/workflows/ci.yml)

### [⬇ Windows (.exe)](https://github.com/asblPixels/Mosaik/releases/latest/download/Mosaik.exe) · [🐧 Linux (.tar.gz)](https://github.com/asblPixels/Mosaik/releases/latest/download/Mosaik-linux.tar.gz) · [🌐 Version en ligne](https://asblpixels.github.io/Mosaik/)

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
| **Fichiers supprimés** | Moteur intégré : NTFS, FAT12/16/32, exFAT, XFS, Btrfs, F2FS, JFS, HFS, HFS+, MFS, UDF, ISO 9660, iPod. ext2/3/4 et APFS via The Sleuth Kit, **fourni dans l'exe**. Plus de 30 systèmes reconnus (ReFS, ZFS, LVM, LUKS…). |
| **Téléphones et tablettes** | Copie en lecture seule des fichiers visibles d'un Android ou d'un iPhone/iPad (pas la mémoire brute ni les fichiers supprimés). |
| **Disque formaté ou partition perdue** | Recherche par signatures de plus de 40 formats (photos RAW, Office, mails Outlook, 7-Zip/RAR…). **Réassemble** les PNG, JPEG, Office/ZIP et GZIP fragmentés et vérifie le résultat (CRC). Retrouve aussi la **MFT NTFS** sans secteur de démarrage. |
| **Disque qui clique ou ralentit** | « Image d'abord » : copie des zones saines, puis des zones abîmées, reprise exacte après coupure, `.img` ou `.img.gz`, empreintes SHA-256/MD5, carte des secteurs (format ddrescue). Réglages : lecture inversée, relectures, taille des blocs, temps maximal. |
| **Partitions** | Analyse MBR/GPT, recherche des partitions perdues, réparation toujours sur copie, jamais sur le disque. |
| **Santé** | S.M.A.R.T. expliqué en mots simples, avec un verdict et un conseil. |
| **RAID et NAS** | Reconstruction virtuelle RAID 0, 1, 5, JBOD (Synology, QNAP, mdadm), même avec un membre manquant. |
| **Disques chiffrés** | Déverrouillage BitLocker, LUKS, VeraCrypt avec la clé connue, en lecture seule. |
| **Clonage, découpage, formatage** | Copie disque à disque, découpage et recollage d'image vérifiés (SHA-256), formatage, tous avec phrase de confirmation. |
| **Effacement certifié** | NVMe Sanitize ou écrasement complet (NIST SP 800-88), vérification par échantillons, **certificat PDF au nom et au logo de l'atelier**. Disque système refusé. |
| **Organiser et chercher** | Tri par type réel, doublons écartés, index de recherche, sources réseau (SMB, NFS, SFTP). |
| **Suivi et rapports** | CPU, RAM, températures avec pause automatique ; analyse hexadécimale ; rapport client à imprimer ou enregistrer en PDF ; rapport CSV avec empreintes. |

## Installer

- **Windows 10/11** : télécharger `Mosaik.exe`, double-clic, accepter l'invite administrateur. Rien d'autre à installer.
- **Linux** : `curl -fsSL https://raw.githubusercontent.com/asblPixels/Mosaik/main/scripts/install-linux.sh | bash`, ou depuis les sources : `./install.sh` puis `mosaik`.
- **Sans installer** : [la version en ligne](https://asblpixels.github.io/Mosaik/) analyse une image disque dans le navigateur, rien n'est envoyé sur internet.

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

Créé par **[asblPixels](https://github.com/asblPixels)** (Boussu, Belgique), sur une idée de Stéphane Quain. Licence MIT.
