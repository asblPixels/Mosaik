# Clés USB de secours Mosaïk

Deux clés USB de secours démarrent un ordinateur en panne et ouvrent Mosaïk tout seul, **sans rien installer ni écrire sur ses disques** : les disques internes sont mis en lecture seule au démarrage.

## Quelle clé choisir ?

| | Clé Linux | Clé Windows PE |
|---|---|---|
| Préparée sur | un PC Linux | un PC Windows 10/11 |
| Ce qu'il faut | une image live Debian ou Ubuntu (gratuite) | le Windows ADK et son module Windows PE (gratuits, gros téléchargement) |
| Interface de Mosaïk | complète, dans le navigateur de l'image live | navigateur portable à fournir, sinon mode texte |
| Effacement total | Secure Erase ATA rarement bloqué | effacement par les outils Windows ; Secure Erase ATA plus souvent bloqué |
| Réparer un Windows qui ne démarre plus | fichiers de démarrage UEFI, entrée UEFI, code MBR, NTFS (ntfsfix + chkdsk au démarrage) | tout cela plus BCD (bcdboot), chkdsk, mise à jour bloquée (DISM), fichiers système (sfc) |
| Script | `scripts/make-rescue-usb.sh` | `scripts/creer-cle-secours.ps1` |

- **Choisissez la clé Linux** si vous avez un PC Linux, si vous voulez une clé entièrement gratuite et sans l'ADK, ou pour un effacement total par Secure Erase.
- **Choisissez la clé Windows PE** si vous n'avez que des PC Windows, ou si l'ordinateur en panne a besoin de pilotes Windows (certains contrôleurs RAID ou disques récents).

> **Statut : aucune des deux clés n'a encore été essayée sur du vrai matériel.** Essayez-les sur un ordinateur dont vous n'avez pas besoin avant le jour où elles servent vraiment.

## Réparer un Windows qui ne démarre plus

Quand Windows ne démarre plus (écran noir, « No bootable device », « Boot device not found », redémarrages en boucle après une mise à jour, « Your PC/Device needs to be repaired »…), les deux clés peuvent **remettre le disque C: en route**, sans réinstaller Windows ni toucher à vos fichiers.

**D'abord sauver les fichiers** si le disque est abîmé (bruits, lenteurs, erreurs) : une réparation écrit sur le disque.

### Où la lancer

- **Clé Windows PE** : choix **8** du menu, « Réparer un Windows qui ne démarre plus ».
- **Clé Linux** : icône **Réparer Windows (Mosaïk)** sur le bureau ou dans le menu des applications (un terminal s'ouvre).
- **Interface de Mosaïk** (sur la clé, ou sur un autre PC où le disque est branché) : outil « Réparer un Windows qui ne démarre plus », dans la catégorie Disques.
- **Ligne de commande** : `sudo python3 /opt/mosaik/mosaik.py demarrage` (Linux), `Mosaik.exe demarrage --journal X:\demarrage.log` (Windows).

### Comment ça se passe

1. **Analyse, sans rien écrire.** Mosaïk trouve le ou les Windows, la partition de démarrage (EFI) ou le secteur de démarrage (anciens PC en mode BIOS), et liste ce qui ne va pas, avec la réparation proposée.
2. **Confirmation.** Tapez exactement `REPARER WINDOWS`. Sans cette phrase, rien n'est écrit.
3. **Réparations, chacune précédée d'une sauvegarde** (partition EFI en `.zip`, premier Mio du disque…) dans le dossier `Mosaik-reparation`, jamais sur le disque réparé. Les clés de secours verrouillent les disques internes : seul le disque de Windows est déverrouillé le temps de la réparation, puis reverrouillé.
4. **Retirez la clé et redémarrez.** Si Windows lance une vérification du disque (chkdsk), laissez-la finir.

### Ce que chaque clé répare

| Panne | Clé Linux | Clé Windows PE |
|---|---|---|
| Gestionnaire de démarrage UEFI absent ou abîmé | recopié depuis `C:\Windows\Boot\EFI`, plus `\EFI\Boot\bootx64.efi` | `bcdboot` |
| Entrée « Windows Boot Manager » disparue du BIOS (mise à jour du BIOS, pile changée, Linux installé à côté) | recréée et remise en premier (`efibootmgr`) | `bcdboot` |
| Configuration de démarrage (BCD) absente ou fausse | signalé : utilisez la clé Windows PE | `bcdboot` |
| Ancien PC en mode BIOS : code MBR effacé, plus de partition active | rétablis (`mbr.bin` de syslinux, table de partitions intacte) | `bcdboot`, partition rendue active |
| Arrêt brutal, coupure de courant (NTFS « à vérifier ») | `ntfsfix`, puis chkdsk programmé au démarrage | `chkdsk /f` |
| Mise à jour Windows bloquée (redémarrages en boucle) | signalé | `DISM /RevertPendingActions` |
| Fichiers système de Windows abîmés | non | `sfc` hors ligne |
| Windows en veille prolongée (démarrage rapide) | supprimée seulement avec la phrase `SUPPRIMER LA VEILLE` (la session en veille est perdue) | `chkdsk` |
| Disque chiffré par BitLocker | signalé, jamais modifié : déverrouillez-le d'abord avec sa clé de récupération | idem (`manage-bde`) |

### Limites, honnêtement

- Réparations essayées sur des disques reconstitués (partition EFI vidée, entrée UEFI disparue, MBR effacé, NTFS « sale », veille prolongée), **pas encore sur un vrai PC en panne**.
- Les commandes Windows PE (`bcdboot`, `chkdsk`, `DISM`, `sfc`) sont celles de Microsoft ; leur enchaînement par Mosaïk n'a pas pu être exécuté ici (il faut Windows PE).
- Clé Linux : `efibootmgr` et `ntfs-3g` doivent être présents dans l'image live (c'est en général le cas des images de bureau Ubuntu et Debian, à vérifier sur la vôtre) ; sinon l'analyse le dit.
- Un disque physiquement mourant ne se répare pas par logiciel : clonez-le d'abord (Mosaïk, clonage), puis réparez la copie.

## Clé Windows PE

Une clé USB qui démarre un petit Windows (Windows PE, l'environnement de dépannage de Microsoft) et ouvre Mosaïk tout seul, **sans rien installer ni écrire sur l'ordinateur en panne**. Utile quand Windows ne démarre plus, ou quand on ne veut surtout pas toucher au disque à sauver.

### Ce que fait la clé au démarrage

1. Windows PE démarre depuis la clé (il tourne en mémoire, lecteur `X:`).
2. **Les disques internes sont verrouillés en lecture seule** (`diskpart` : `attributes disk set readonly`). La clé de secours et les disques USB restent modifiables : c'est là que vont les fichiers récupérés. Mosaïk ne lit de toute façon jamais ses sources en écriture.
3. Mosaïk démarre en arrière-plan (serveur local, option `--no-browser`).
4. Si vous avez placé un navigateur portable sur la clé (dossier `\Navigateur`), l'interface s'y ouvre. Sinon, un **mode texte** permet de récupérer sans navigateur.
5. Un menu reste affiché : interface, mode texte, liste des disques, déverrouillage pour effacement, invite de commandes, redémarrer, éteindre.

#### Pourquoi pas la fenêtre habituelle de Mosaïk ?

Sous Windows, Mosaïk s'affiche dans sa propre fenêtre grâce à WebView2 (le moteur d'Edge). **WebView2 ne fonctionne pas sous Windows PE**, et Windows PE n'a aucun navigateur. Le composant .NET (`WinPE-NetFx`) est ajouté parce que PowerShell en a besoin, pas pour l'affichage. L'option retenue :

- Mosaïk tourne en **serveur local** (`--no-browser`) ;
- l'interface s'ouvre dans un **navigateur portable que vous fournissez** (aucun n'est embarqué ni téléchargé par le script : licences, taille, mises à jour de sécurité) ;
- sans navigateur, le **mode texte** (choix 2 du menu) fait la récupération complète : il suffit de donner le numéro du disque et le dossier de destination.

Tous les navigateurs portables ne démarrent pas sous Windows PE (il manque des composants de Windows). Rien n'a pu être essayé : testez le vôtre avant d'en avoir besoin.

### Avertissements

1. **Le script EFFACE TOUTE la clé cible**, sans retour possible.
2. Il demande de taper une phrase exacte (`EFFACER LA CLE F:`) : sans elle, rien n'est modifié.
3. Il **refuse** : le disque système (Windows, démarrage), un disque qui n'est pas sur le bus USB, le disque qui contient Mosaïk, le dossier de travail ou le script, une clé de moins de 1 Gio, une cible de plus de 512 Gio (sauf `-AutoriserGrand`).
4. Juste avant d'écrire, il vérifie que la clé n'a pas été changée (même disque, même numéro de série, même taille).
5. En cas de doute, débranchez tous les autres disques USB avant de commencer.

### Ce qu'il vous faut

- Un PC sous **Windows 10 ou 11**, avec les droits administrateur.
- **Mosaïk installé** (Mosaik-Setup.exe, [dernière version](https://github.com/asblPixels/Mosaik/releases/latest)), par défaut dans `C:\Program Files\Mosaik`.
- Le **Windows ADK** (cochez « Outils de déploiement ») **et le module complémentaire Windows PE**, gratuits, sur le site officiel de Microsoft : <https://learn.microsoft.com/fr-fr/windows-hardware/get-started/adk-install>. Installez l'ADK d'abord, puis le module Windows PE de la même version. Le script vérifie leur présence et redonne ce lien s'ils manquent.
- Une clé USB d'**au moins 1 Gio** (idéalement 8 à 32 Gio : elle est formatée en FAT32).
- Le dépôt Mosaïk (bouton « Code » → « Download ZIP » sur GitHub), pour avoir `scripts\creer-cle-secours.ps1` et `packaging\winpe\`.
- Facultatif : un navigateur portable (dossier complet), à copier sur la clé.

### Pas à pas

#### 1. Ouvrir PowerShell en administrateur

Menu Démarrer → tapez `PowerShell` → clic droit → **Exécuter en tant qu'administrateur**. Placez-vous dans le dossier du dépôt :

```powershell
cd C:\Users\VOUS\Downloads\Mosaik-main
```

#### 2. Repérer la lettre de la clé

Branchez la clé et regardez sa lettre dans l'Explorateur (par exemple `F:`).

#### 3. Essai à blanc (recommandé)

La simulation fait tous les contrôles (ADK, Mosaïk, clé) et affiche les commandes, sans rien écrire :

```powershell
powershell -ExecutionPolicy Bypass -File scripts\creer-cle-secours.ps1 -Lecteur F -Simulation
```

#### 4. Créer la clé

```powershell
powershell -ExecutionPolicy Bypass -File scripts\creer-cle-secours.ps1 -Lecteur F
```

Options utiles :

- `-DossierMosaik "D:\Mosaik"` si Mosaïk est installé ailleurs ;
- `-Navigateur "D:\MonNavigateurPortable"` pour copier votre navigateur portable sur la clé (dossier `\Navigateur`) ;
- `-Clavier 040c:0000040c` pour un clavier français de France (par défaut : français de Belgique) ;
- `-Iso C:\Mosaik-secours.iso` à la place de `-Lecteur` : crée une image ISO (pour une machine virtuelle, Ventoy, Rufus…), sans toucher à aucune clé.

Le script affiche la clé choisie, attend la phrase `EFFACER LA CLE F:` (à recopier exactement), puis :

1. copie Windows PE (`copype amd64`) ;
2. ajoute les composants WMI, NetFx, Scripting, PowerShell et StorageWMI ;
3. copie Mosaïk et le démarrage automatique (`startnet.cmd`) dans l'image ;
4. écrit la clé (`MakeWinPEMedia /UFD`).

Comptez 10 à 20 minutes. Vous pouvez ensuite copier ou remplacer le navigateur portable dans `F:\Navigateur` à tout moment, sans refaire la clé.

#### 5. Démarrer sur la clé

1. Branchez la clé sur l'ordinateur en panne, allumez-le et ouvrez le menu de démarrage (souvent `F12`, `F9`, `Échap` ou `F2` selon la marque).
2. Choisissez la clé (ligne « UEFI : … »). Windows PE est signé par Microsoft : le Secure Boot n'a en principe pas besoin d'être désactivé.
3. Après une minute environ, le menu Mosaïk s'affiche, avec la liste des disques verrouillés.

#### 6. Récupérer

- **Avec un navigateur portable** : l'interface s'ouvre ; choisissez le disque à sauver et une destination **sur la clé ou un autre disque USB** (proposée par défaut : `\Mosaik-recuperation` sur la clé).
- **Sans navigateur** : choix 2 du menu, numéro du disque, puis dossier de destination. La progression s'affiche.
- La clé est en FAT32 : un fichier récupéré de plus de 4 Gio n'y tient pas. Pour les gros fichiers (vidéos, images disque), branchez un disque USB en NTFS ou exFAT.

#### Effacer un disque interne

Les disques internes sont verrouillés pour qu'aucune erreur ne les abîme. Pour un effacement voulu : choix 4 du menu, numéro du disque, puis phrase `DEVERROUILLER DISQUE N`. Mosaïk demande ensuite sa propre confirmation avant d'effacer. La clé de secours ne peut pas être déverrouillée de cette façon.

### Si Mosaïk ne s'ouvre pas

- Journal : `X:\Mosaik-donnees\Mosaik\mosaik.log` (choix 5 du menu, puis `type` suivi du chemin).
- Relancer le menu : `powershell -ExecutionPolicy Bypass -File X:\Mosaik\secours.ps1`.
- Mémoire : Windows PE et Mosaïk tournent en mémoire ; prévoyez au moins 4 Gio de RAM.

### Limites connues, honnêtement

- **Rien n'a été construit ni démarré** : ni clé, ni ISO, ni démarrage sur un PC. Le script a été vérifié par lecture et par des tests automatiques qui cherchent ses garde-fous, pas exécuté.
- Le fonctionnement de Mosaik.exe sous Windows PE (exécutable PyInstaller, décompression en mémoire) n'est pas vérifié.
- Un navigateur portable peut refuser de démarrer sous Windows PE.
- Un disque dur externe USB est laissé modifiable (comme la clé) : Mosaïk ne l'écrit pas s'il est la source, mais il n'est pas verrouillé.
- Le workflow GitHub « Clé de secours Windows PE » (déclenchement manuel) peut produire l'ISO ; il n'a pas encore été lancé.

### Retirer la clé proprement

Fermez le navigateur, choisissez 7 (Éteindre) dans le menu, puis retirez la clé. Pour la réutiliser comme clé ordinaire, reformatez-la depuis l'Explorateur Windows (clic droit → Formater).

## Clé Linux

Une clé USB bootable qui démarre un système Linux « live » et ouvre Mosaïk tout seul, **sans rien installer sur l'ordinateur en panne**. Utile quand Windows ne démarre plus ou qu'on ne veut surtout pas écrire sur le disque à sauver.

> **Statut : première version, non éprouvée sur du vrai matériel.** Le script est vérifié en simulation, pas encore sur une vraie clé ni sur un vrai démarrage. Essayez-la d'abord sur un ordinateur dont vous n'avez pas besoin, avant le jour où elle sert vraiment.

### Ce que fait (et ne fait pas) la clé

- Le système live (Debian ou Ubuntu, **à votre choix**) est copié tel quel sur la clé.
- Une partition ajoutée à la fin de la clé contient Mosaïk et son lancement automatique.
- Au démarrage, **les disques internes sont verrouillés en lecture seule** (`blockdev --setro`) avant l'ouverture de Mosaïk. Mosaïk lui-même ne lit jamais ses sources en écriture.
- Le disque de la clé reste modifiable : c'est là (ou sur un autre disque USB amovible) que vont les fichiers récupérés.
- Pas de réseau nécessaire. The Sleuth Kit n'est pas fourni : Mosaïk fonctionne sans, mais sans les noms de fichiers d'origine sur certains systèmes de fichiers.

### Avertissements

1. **Le script EFFACE TOUTE la clé cible**, sans retour possible. Vérifiez deux fois le nom du périphérique.
2. Il vous demande de taper une phrase exacte (`EFFACER /dev/sdX`) : sans elle, rien n'est modifié.
3. Il **refuse** : un disque qui porte le système (`/`, `/boot`, `/home`, swap…), un disque non USB, une partition au lieu d'un disque entier, un disque contenant l'image ou les sources de Mosaïk, une cible de plus de 512 Gio (sauf `--allow-large`).
4. Ces garde-fous ne remplacent pas votre attention. En cas de doute, débranchez tous les autres disques USB avant de commencer.

### Ce qu'il vous faut

- Un ordinateur Linux (pour préparer la clé) avec les outils `dd`, `sfdisk`, `mkfs.ext4` (paquets `util-linux` et `e2fsprogs`, présents par défaut) ; `unsquashfs` (paquet `squashfs-tools`) est requis pour vérifier l’image ; `sgdisk` (paquet `gdisk`) est utile pour les images Ubuntu.
- Une clé USB **d'au moins 4 Gio** (taille de l'image + 512 Mio pour Mosaïk).
- Une image live **Debian** (ex. `debian-live-…-gnome.iso`) ou **Ubuntu** (ex. `ubuntu-…-desktop-amd64.iso`), téléchargée depuis le site officiel de la distribution. Relevez sa somme SHA-256 sur ce site.
- Les **sources de Mosaïk**, au choix :
  - `--version vX.Y.Z` : le script télécharge en HTTPS l'archive du dépôt à cette étiquette (voir les [versions publiées](https://github.com/asblPixels/Mosaik/releases)) ;
  - `--source DOSSIER` : un dossier local du dépôt (par exemple après `git clone`) ;
  - `--tar FICHIER` : l'archive `.tar.gz` des sources déjà téléchargée.
- Le script `scripts/make-rescue-usb.sh`, dans le dépôt.

### Pas à pas

#### 1. Identifier la clé

Branchez **uniquement** la clé, puis :

```sh
lsblk -o NAME,SIZE,MODEL,TRAN,MOUNTPOINT
```

Repérez la ligne de la clé (colonne `TRAN` = `usb`, taille attendue) : son nom, par exemple `/dev/sdb`. C'est le **disque entier** (`sdb`), pas une partition (`sdb1`).

#### 2. Essai à blanc (recommandé)

La simulation ne touche à rien. Elle accepte un simple fichier comme fausse clé :

```sh
truncate -s 4G fausse-cle.img
bash scripts/make-rescue-usb.sh --dry-run \
  --iso debian-live.iso --version v7.0.1 --device fausse-cle.img
```

#### 3. Préparer la vraie clé

```sh
sudo bash scripts/make-rescue-usb.sh \
  --iso debian-live.iso \
  --iso-sha256 LA_SOMME_RELEVEE_SUR_LE_SITE \
  --version v7.0.1 \
  --device /dev/sdb
```

- `--distro debian|ubuntu` est à ajouter si le nom du fichier ne contient ni « debian » ni « ubuntu ».
- Le script affiche la clé choisie et attend la phrase `EFFACER /dev/sdb` (à recopier exactement).
- Avant de demander confirmation ou d'écrire sur la clé, il vérifie dans le système live que Python 3.8+, un navigateur, `efibootmgr` et `ntfs-3g` sont installés ; une image minimale ou incomplète est refusée.
- L'archive des sources est contrôlée avant extraction (un seul dossier racine, ni chemin absolu, ni « .. », ni lien) ; un dossier local avec un lien symbolique est refusé. Seuls les fichiers utiles de Mosaïk sont copiés.
- Il écrit l'image, la **relit pour vérifier**, ajoute la partition de persistance, puis y place Mosaïk. Comptez quelques minutes.

#### 4. Démarrer sur la clé

1. Branchez la clé sur l'ordinateur en panne, allumez-le et ouvrez le menu de démarrage (souvent `F12`, `F9`, `Échap` ou `F2` selon la marque).
2. Choisissez la clé (ligne « UEFI : … »). Si l'ordinateur a le Secure Boot et refuse, désactivez-le dans le BIOS (les images Debian/Ubuntu officielles le gèrent le plus souvent, pas toujours).
3. **Étape indispensable :** dans le menu de la clé, avant de lancer, ajoutez l'option de démarrage de la persistance. Sans elle, Mosaïk n'est pas lancé.
   - Debian : option `persistence`. Ubuntu : option `persistent`.
   - Menu GRUB (fond noir/bleu) : touche **`e`**, ajoutez l'option à la fin de la ligne qui commence par `linux`, puis `Ctrl+X` (ou `F10`).
   - Menu isolinux (démarrage en mode BIOS) : touche **`Tab`**, ajoutez l'option à la fin de la ligne, puis `Entrée`.
4. Le bureau s'ouvre, puis Mosaïk se lance. Il demande les droits administrateur : sur ces images live, aucun mot de passe n'est en principe demandé.

#### 5. Récupérer

Dans Mosaïk, choisissez le disque à sauver (déjà verrouillé en lecture seule) et un dossier de destination **sur la clé ou sur un autre disque USB amovible** (les disques internes sont verrouillés). Les disques USB externes durs qui se déclarent « non amovibles » sont verrouillés aussi : utilisez la clé ou une autre clé.

### Si Mosaïk ne s'ouvre pas

- Vérifiez l'option `persistence` / `persistent` (étape 4.3).
- Ouvrez un terminal dans la session live et regardez `cat /tmp/mosaik-secours.log`.
- Lancement à la main : `python3 /opt/mosaik/mosaik.py`.
- Si `/opt/mosaik` n'existe pas, la persistance n'a pas été prise en compte : redémarrez en ajoutant l'option.

### Limites connues, honnêtement

- Pas encore testé sur du vrai matériel (voir en haut). Le formatage et le remplissage de la partition (`mkfs.ext4 -d`) ont été essayés sur un fichier-image ; l'écriture sur une vraie clé, la table de partitions, le démarrage UEFI/BIOS et le lancement automatique dans la session live **n'ont pas pu être essayés**.
- Ubuntu : la couche de persistance est placée dans `upper/` d'après le fonctionnement de `casper` ; à confirmer sur une vraie image.
- L'option de persistance doit être ajoutée à la main au démarrage : l'image live est en lecture seule et n'est pas modifiée.
- Mosaïk peut avoir besoin de Python 3.8+ et d'un navigateur : présents sur les images « bureau » Debian/Ubuntu, pas sur les images minimales.
- Les disques durs externes qui se déclarent non amovibles sont aussi mis en lecture seule.

### Retirer la clé proprement

Fermez Mosaïk, éteignez l'ordinateur (menu → Éteindre), puis retirez la clé. Pour récupérer la clé comme clé ordinaire, reformatez-la avec l'outil Disques de votre système.
