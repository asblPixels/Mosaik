# Clé USB de secours Mosaïk

Une clé USB bootable qui démarre un système Linux « live » et ouvre Mosaïk tout seul, **sans rien installer sur l'ordinateur en panne**. Utile quand Windows ne démarre plus ou qu'on ne veut surtout pas écrire sur le disque à sauver.

> **Statut : première version, non éprouvée sur du vrai matériel.** Le script est vérifié en simulation, pas encore sur une vraie clé ni sur un vrai démarrage. Essayez-la d'abord sur un ordinateur dont vous n'avez pas besoin, avant le jour où elle sert vraiment.

## Ce que fait (et ne fait pas) la clé

- Le système live (Debian ou Ubuntu, **à votre choix**) est copié tel quel sur la clé.
- Une partition ajoutée à la fin de la clé contient Mosaïk et son lancement automatique.
- Au démarrage, **les disques internes sont verrouillés en lecture seule** (`blockdev --setro`) avant l'ouverture de Mosaïk. Mosaïk lui-même ne lit jamais ses sources en écriture.
- Le disque de la clé reste modifiable : c'est là (ou sur un autre disque USB amovible) que vont les fichiers récupérés.
- Pas de réseau nécessaire. The Sleuth Kit n'est pas fourni : Mosaïk fonctionne sans, mais sans les noms de fichiers d'origine sur certains systèmes de fichiers.

## Avertissements

1. **Le script EFFACE TOUTE la clé cible**, sans retour possible. Vérifiez deux fois le nom du périphérique.
2. Il vous demande de taper une phrase exacte (`EFFACER /dev/sdX`) : sans elle, rien n'est modifié.
3. Il **refuse** : un disque qui porte le système (`/`, `/boot`, `/home`, swap…), un disque non USB, une partition au lieu d'un disque entier, un disque contenant l'image ou le paquet, une cible de plus de 512 Gio (sauf `--allow-large`).
4. Ces garde-fous ne remplacent pas votre attention. En cas de doute, débranchez tous les autres disques USB avant de commencer.

## Ce qu'il vous faut

- Un ordinateur Linux (pour préparer la clé) avec les outils `dd`, `sfdisk`, `mkfs.ext4` (paquets `util-linux` et `e2fsprogs`, présents par défaut) ; `sgdisk` (paquet `gdisk`) est utile pour les images Ubuntu.
- Une clé USB **d'au moins 4 Gio** (taille de l'image + 512 Mio pour Mosaïk).
- Une image live **Debian** (ex. `debian-live-…-gnome.iso`) ou **Ubuntu** (ex. `ubuntu-…-desktop-amd64.iso`), téléchargée depuis le site officiel de la distribution. Relevez sa somme SHA-256 sur ce site.
- Le paquet `Mosaik-linux.tar.gz` de la [dernière version](https://github.com/asblPixels/Mosaik/releases/latest) (sinon le script le télécharge).
- Le script `scripts/make-rescue-usb.sh`, à télécharger depuis le dépôt (il n'est pas dans le paquet Linux).

## Pas à pas

### 1. Identifier la clé

Branchez **uniquement** la clé, puis :

```sh
lsblk -o NAME,SIZE,MODEL,TRAN,MOUNTPOINT
```

Repérez la ligne de la clé (colonne `TRAN` = `usb`, taille attendue) : son nom, par exemple `/dev/sdb`. C'est le **disque entier** (`sdb`), pas une partition (`sdb1`).

### 2. Essai à blanc (recommandé)

La simulation ne touche à rien. Elle accepte un simple fichier comme fausse clé :

```sh
truncate -s 4G fausse-cle.img
bash scripts/make-rescue-usb.sh --dry-run \
  --iso debian-live.iso --tar Mosaik-linux.tar.gz --device fausse-cle.img
```

### 3. Préparer la vraie clé

```sh
sudo bash scripts/make-rescue-usb.sh \
  --iso debian-live.iso \
  --iso-sha256 LA_SOMME_RELEVEE_SUR_LE_SITE \
  --tar Mosaik-linux.tar.gz \
  --device /dev/sdb
```

- `--distro debian|ubuntu` est à ajouter si le nom du fichier ne contient ni « debian » ni « ubuntu ».
- Le script affiche la clé choisie et attend la phrase `EFFACER /dev/sdb` (à recopier exactement).
- Il écrit l'image, la **relit pour vérifier**, ajoute la partition de persistance, puis y place Mosaïk. Comptez quelques minutes.

### 4. Démarrer sur la clé

1. Branchez la clé sur l'ordinateur en panne, allumez-le et ouvrez le menu de démarrage (souvent `F12`, `F9`, `Échap` ou `F2` selon la marque).
2. Choisissez la clé (ligne « UEFI : … »). Si l'ordinateur a le Secure Boot et refuse, désactivez-le dans le BIOS (les images Debian/Ubuntu officielles le gèrent le plus souvent, pas toujours).
3. **Étape indispensable :** dans le menu de la clé, avant de lancer, ajoutez l'option de démarrage de la persistance. Sans elle, Mosaïk n'est pas lancé.
   - Debian : option `persistence`. Ubuntu : option `persistent`.
   - Menu GRUB (fond noir/bleu) : touche **`e`**, ajoutez l'option à la fin de la ligne qui commence par `linux`, puis `Ctrl+X` (ou `F10`).
   - Menu isolinux (démarrage en mode BIOS) : touche **`Tab`**, ajoutez l'option à la fin de la ligne, puis `Entrée`.
4. Le bureau s'ouvre, puis Mosaïk se lance. Il demande les droits administrateur : sur ces images live, aucun mot de passe n'est en principe demandé.

### 5. Récupérer

Dans Mosaïk, choisissez le disque à sauver (déjà verrouillé en lecture seule) et un dossier de destination **sur la clé ou sur un autre disque USB amovible** (les disques internes sont verrouillés). Les disques USB externes durs qui se déclarent « non amovibles » sont verrouillés aussi : utilisez la clé ou une autre clé.

## Si Mosaïk ne s'ouvre pas

- Vérifiez l'option `persistence` / `persistent` (étape 4.3).
- Ouvrez un terminal dans la session live et regardez `cat /tmp/mosaik-secours.log`.
- Lancement à la main : `python3 /opt/mosaik/mosaik.py`.
- Si `/opt/mosaik` n'existe pas, la persistance n'a pas été prise en compte : redémarrez en ajoutant l'option.

## Limites connues, honnêtement

- Pas encore testé sur du vrai matériel (voir en haut). Le formatage et le remplissage de la partition (`mkfs.ext4 -d`) ont été essayés sur un fichier-image ; l'écriture sur une vraie clé, la table de partitions, le démarrage UEFI/BIOS et le lancement automatique dans la session live **n'ont pas pu être essayés**.
- Ubuntu : la couche de persistance est placée dans `upper/` d'après le fonctionnement de `casper` ; à confirmer sur une vraie image.
- L'option de persistance doit être ajoutée à la main au démarrage : l'image live est en lecture seule et n'est pas modifiée.
- Mosaïk peut avoir besoin de Python 3.8+ et d'un navigateur : présents sur les images « bureau » Debian/Ubuntu, pas sur les images minimales.
- Les disques durs externes qui se déclarent non amovibles sont aussi mis en lecture seule.

## Retirer la clé proprement

Fermez Mosaïk, éteignez l'ordinateur (menu → Éteindre), puis retirez la clé. Pour récupérer la clé comme clé ordinaire, reformatez-la avec l'outil Disques de votre système.
