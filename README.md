<div align="center">

<img src="docs/noel.svg" width="900" alt="Un peu de lumière pour vos souvenirs">
<img src="assets/mosaik-256.png" width="128" alt="Logo Mosaïk">

# Mosaïk

### Vos souvenirs méritent de retrouver la lumière.

Récupérez vos fichiers, préservez vos supports et effacez vos données lorsque vous le décidez.

**Gratuit · Open source · Sans abonnement**

Windows 10/11 · Interface FR / EN / NL · [English](README.md)

[![Licence MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Version](https://img.shields.io/github/v/release/asblPixels/Mosaik)](https://github.com/asblPixels/Mosaik/releases)
[![CI](https://github.com/asblPixels/Mosaik/actions/workflows/ci.yml/badge.svg)](https://github.com/asblPixels/Mosaik/actions/workflows/ci.yml)

### [Télécharger Mosaïk pour Windows](https://github.com/asblPixels/Mosaik/releases/latest/download/Mosaik-Setup.exe)

*Mosaïk 14 est en développement. Le téléchargement pointe vers la dernière version publiée.*

</div>

---

Une photo qui semblait perdue. Un document devenu invisible. Un disque qui ne répond plus comme avant.

Mosaïk rassemble les outils pour explorer ce qui reste lisible et tenter de reconstituer vos fichiers, fragment après fragment. Derrière cette petite lumière : des lecteurs de systèmes de fichiers, une recherche par signatures et des outils de diagnostic.

[Premiers pas](#premiers-pas) · [Fonctions](#un-atelier-pour-vos-données) · [Technique](#sous-la-lumière-la-technique) · [Limites](#précautions-et-limites) · [Historique](CHANGELOG.md)

## Premiers pas

1. **Préservez le support.** Arrêtez de l’utiliser. Refusez les propositions d’initialisation, de réparation ou de formatage.
2. **Choisissez votre situation.** Fichiers supprimés, partition disparue ou support instable : l’accueil vous guide vers l’outil adapté.
3. **Vérifiez la source.** Contrôlez le modèle et la capacité du disque, ou sélectionnez une image existante.
4. **Récupérez vers un autre disque physique.** Suivez la progression et prévisualisez les résultats disponibles.
5. **Contrôlez les fichiers.** Ouvrez quelques résultats dans leurs applications habituelles avant de considérer la récupération comme terminée.

> **Un disque instable ?** Envisagez d’abord une image du support pour travailler ensuite sur cette copie.

L’installateur Windows inclut l’environnement d’exécution : téléchargez `Mosaik-Setup.exe`, lancez-le et suivez les étapes.

## Un atelier pour vos données

| Votre besoin | Les outils Mosaïk |
|---|---|
| Retrouver des fichiers supprimés | Analyse des structures du système de fichiers et récupération des données encore accessibles. |
| Explorer un support formaté | Recherche par signatures couvrant **420 formats** et recherche de partitions perdues. |
| Préserver un disque fragile | Création d’image, carte des secteurs et reprise d’une acquisition interrompue. |
| Examiner un RAID ou un NAS | Reconstruction virtuelle selon le niveau RAID et les membres disponibles. |
| Accéder à un volume chiffré | Déverrouillage avec une clé connue, puis récupération en lecture seule. |
| Réparer certains fichiers | Création d’une copie réparée, distincte de l’original, pour les structures prises en charge. |
| Trier les résultats | Arborescence, filtres, aperçus, copie sélective et organisation des photos. |
| Préparer ou retirer un disque | Clonage, formatage et effacement avec confirmation de la cible. |

### Une interface qui laisse respirer

L’accueil suit trois étapes : **choisir l’outil, choisir le disque, démarrer**.

La page de tâche rassemble la carte du disque, le journal et les fichiers récupérés. Les aperçus prennent en charge les photos, l’audio, la vidéo et les PDF.

Le mode avancé regroupe les réglages par thème : méthode, formats, erreurs matérielles, RAID et vue hexadécimale. L’état S.M.A.R.T. et le mode de lecture restent visibles.

## Sous la lumière, la technique

### Deux chemins pour retrouver les fichiers

**L’analyse du système de fichiers** exploite les structures encore lisibles. Elle peut conserver les noms et les dossiers lorsque les métadonnées sont disponibles. Les types de fichiers récupérables par cette méthode ne sont pas limités au catalogue de signatures.

**La recherche par signatures — ou carving —** cherche les structures caractéristiques des fichiers dans les données du support. Elle couvre 420 formats. Les noms et les chemins d’origine peuvent manquer ; les résultats dépendent des données restantes et de leur fragmentation.

Mosaïk propose également le réassemblage de certains fichiers fragmentés : PNG, JPEG, Office/ZIP et GZIP, avec contrôle d’intégrité lorsque le format le permet, notamment par CRC.

<details>
<summary><strong>Explorer les capacités techniques</strong></summary>

| Domaine | Prise en charge |
|---|---|
| **Systèmes de fichiers** | Moteur intégré pour NTFS, FAT12/16/32, exFAT, ext2/3/4, XFS, Btrfs, F2FS, JFS, HFS, HFS+, MFS, APFS, UDF, ISO 9660 et iPod. Plus de 30 systèmes ou structures reconnus, dont ReFS, ZFS, LVM et LUKS ; reconnaissance et récupération sont des capacités distinctes. |
| **Structures et partitions** | Analyse MBR/GPT, recherche de partitions perdues et de MFT NTFS sans secteur de démarrage. Réparations sur copie. |
| **Acquisition** | Images `.img` ou `.img.gz`, zones saines puis endommagées, reprise avec l’image et sa carte correspondante, carte au format ddrescue, empreintes SHA-256/MD5. |
| **Réglages de lecture** | Lecture inversée, tentatives supplémentaires, taille de bloc et limite de temps. |
| **RAID / NAS** | RAID 0, 1, 5, 6, 10 et JBOD ; Synology, QNAP et mdadm. Des membres manquants peuvent être tolérés selon la redondance disponible. |
| **Chiffrement** | BitLocker, LUKS et VeraCrypt avec une clé connue. |
| **Réparation de fichiers** | Structures JPEG, PNG, MP4/MOV, Office/ODF, ZIP et PDF prises en charge ; résultat enregistré dans une copie séparée. |
| **Historique NTFS** | Exploitation du journal USN pour retrouver des noms et chemins récents. Le contenu dépend des données encore lisibles. |
| **Téléphones** | Copie en lecture seule des fichiers exposés par Android ou iOS. Pas d’accès à la mémoire brute ni aux fichiers supprimés. |
| **Sources réseau** | SMB, NFS et SFTP. |
| **Sessions et rapports** | Plages d’octets, sessions `.mosaik`, vue hexadécimale, rapport client et export CSV avec empreintes. |
| **Surveillance** | CPU, mémoire et températures, avec pause automatique selon les conditions surveillées. |
| **Clonage et images** | Copie disque à disque, découpage et réassemblage d’images avec vérification SHA-256. |
| **Effacement** | NVMe Sanitize ou écrasement intégral, référence NIST SP 800-88, vérification par échantillonnage et certificat PDF au nom de l’atelier. Le disque système est refusé. |

**Les 420 formats** couvrent les images, photos RAW, documents, vidéos, fichiers audio, archives, bases de données, images disque et d’autres familles.

Ce chiffre décrit le catalogue de signatures, pas un nombre de fichiers récupérables ni une garantie de résultat.

Le gestionnaire d’outils externes renvoie vers les sources officielles de TestDisk, PhotoRec, Windows File Recovery et Recuva. Leurs prérequis restent propres à chaque outil.

</details>

## Précautions et limites

- La récupération ouvre la source en **lecture seule**. Enregistrez les résultats sur un autre disque physique.
- Le clonage écrit sur sa destination. Le formatage et l’effacement modifient le support choisi : vérifiez la cible avant confirmation.
- Les chances de récupération dépendent de l’état du support, des écrasements, du chiffrement et du TRIM sur les SSD.
- Un certificat PDF d’effacement documente l’opération ; il ne constitue pas, à lui seul, une certification indépendante de conformité.
- En cas de claquements répétés, de déconnexions ou de données irremplaçables, interrompez les essais et envisagez un spécialiste.

L’interface locale écoute sur `127.0.0.1` et utilise un jeton de session pour ses opérations.

## Pour aller plus loin

- [Guide de récupération](docs/RECUPERATION.md) : images disque, RAID, téléphones et dépannage.
- [Historique complet](CHANGELOG.md) et [développement de Mosaïk 14](CHANGELOG.md#développement-en-cours).
- [Architecture et contribution](CONTRIBUTING.md).

Pour l’exécution depuis les sources, Python **3.12** est la version testée par le build. L’accès aux disques bruts peut nécessiter des droits élevés ; une image nécessite les droits de lecture du fichier.

Tests :

```sh
pip install pillow pytest
python3 -m pytest tests
