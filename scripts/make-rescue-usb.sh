#!/usr/bin/env bash
# Mosaïk — préparation d'une clé USB de secours (Linux).
#
# À partir des sources de Mosaïk (archive du dépôt à une étiquette vX.Y.Z, ou dossier local)
# et d'une image live Debian ou Ubuntu choisie par vous, prépare une clé bootable : le système live est écrit sur la clé, puis une
# partition de persistance y ajoute Mosaïk, lancé à l'ouverture de la session, avec les
# disques internes verrouillés en lecture seule.
#
#   sudo bash scripts/make-rescue-usb.sh --iso debian-live.iso --version v7.0.1 --device /dev/sdX
#   sudo bash scripts/make-rescue-usb.sh --iso debian-live.iso --source ~/Mosaik --device /dev/sdX
#   bash scripts/make-rescue-usb.sh --dry-run --iso x.iso --tar y.tar.gz --device fausse-cle.img
#
# ATTENTION : ce script EFFACE TOUT le contenu de la clé cible. Voir docs/SECOURS.md.
set -euo pipefail

REPO="https://github.com/asblPixels/Mosaik"
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# fichiers de Mosaïk copiés sur la clé (le reste du dépôt n'y sert pas)
CONTENU="mosaik.py mosaik_app turbo mosaik_outils ui.html ui assets LICENSE"
MIB=$((1024 * 1024))
MIN_PERSIST=$((512 * MIB))        # taille minimale de la partition de persistance
MAX_DEVICE=$((512 * 1024 * MIB))  # au-delà : probablement pas une clé, refusé sauf --allow-large

ISO="" TARBALL="" SRCDIR="" TAG="" DEVICE="" DISTRO="" ISO_SHA256=""
DRY=0 ALLOW_LARGE=0
TMP=""
ISO_MOUNT=""

say()  { printf '\033[1;36m▶\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mERREUR\033[0m %s\n' "$*" >&2; exit 1; }

cleanup() {
  if [ -n "$ISO_MOUNT" ] && mountpoint -q -- "$ISO_MOUNT"; then
    umount "$ISO_MOUNT" || warn "impossible de démonter l'image live : $ISO_MOUNT"
  fi
  if [ -n "$TMP" ] && [ -d "$TMP" ]; then rm -rf -- "$TMP"; fi
}
trap cleanup EXIT

usage() {
  cat <<'EOF'
Usage : make-rescue-usb.sh --iso IMAGE.iso --device /dev/sdX [options]

  --iso FICHIER        image live Debian ou Ubuntu (obligatoire)
  --device PÉRIPH      clé USB cible, disque entier, ex. /dev/sdb (obligatoire) — SERA EFFACÉE
  --version vX.Y.Z     version de Mosaïk : archive des sources téléchargée depuis GitHub (HTTPS)
  --source DOSSIER     dossier local des sources de Mosaïk (contient mosaik.py)
  --tar FICHIER        archive .tar.gz des sources déjà téléchargée
                       (une seule de ces trois options, obligatoire)
  --distro debian|ubuntu   famille de l'image (sinon devinée d'après le nom du fichier)
  --iso-sha256 SOMME   somme SHA-256 attendue de l'image (recommandé)
  --allow-large        accepter une cible de plus de 512 Gio (déconseillé)
  --dry-run            simulation : ne touche à rien, accepte un fichier comme fausse clé
  -h, --help           cette aide
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --iso)         [ $# -ge 2 ] || die "--iso demande une valeur"; ISO="$2"; shift 2 ;;
    --device)      [ $# -ge 2 ] || die "--device demande une valeur"; DEVICE="$2"; shift 2 ;;
    --tar)         [ $# -ge 2 ] || die "--tar demande une valeur"; TARBALL="$2"; shift 2 ;;
    --source)      [ $# -ge 2 ] || die "--source demande une valeur"; SRCDIR="$2"; shift 2 ;;
    --version)     [ $# -ge 2 ] || die "--version demande une valeur"; TAG="$2"; shift 2 ;;
    --distro)      [ $# -ge 2 ] || die "--distro demande une valeur"; DISTRO="$2"; shift 2 ;;
    --iso-sha256)  [ $# -ge 2 ] || die "--iso-sha256 demande une valeur"; ISO_SHA256="$2"; shift 2 ;;
    --allow-large) ALLOW_LARGE=1; shift ;;
    --dry-run)     DRY=1; shift ;;
    -h|--help)     usage; exit 0 ;;
    *)             usage >&2; die "option inconnue : $1" ;;
  esac
done

[ -n "$ISO" ]    || { usage >&2; die "--iso est obligatoire"; }
[ -n "$DEVICE" ] || { usage >&2; die "--device est obligatoire"; }
n=0; for v in "$TARBALL" "$SRCDIR" "$TAG"; do [ -z "$v" ] || n=$((n + 1)); done
[ "$n" -eq 1 ] || { usage >&2; die "indiquez une seule source de Mosaïk : --version, --source ou --tar"; }
if [ -n "$TAG" ]; then printf '%s' "$TAG" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+$' || die "--version : étiquette attendue au format vX.Y.Z"; fi

# --- Contrôles d'entrée ------------------------------------------------------------
[ -f "$ISO" ] || die "image introuvable : $ISO"
[ -r "$ISO" ] || die "image illisible : $ISO"
case "$DISTRO" in "" | debian | ubuntu) ;; *) die "--distro : « debian » ou « ubuntu »" ;; esac
case "$ISO_SHA256" in "" ) ;; *) printf '%s' "$ISO_SHA256" | grep -Eq '^[0-9a-fA-F]{64}$' || die "--iso-sha256 : 64 caractères hexadécimaux attendus" ;; esac
case "$DEVICE" in -*) die "périphérique invalide : $DEVICE" ;; esac

if [ -z "$DISTRO" ]; then
  lower=$(basename -- "$ISO" | tr '[:upper:]' '[:lower:]')
  case "$lower" in
    *ubuntu*|*mint*) DISTRO=ubuntu ;;
    *debian*) DISTRO=debian ;;
    *) die "famille de l'image non reconnue : précisez --distro debian ou --distro ubuntu" ;;
  esac
fi
if [ "$DISTRO" = "debian" ]; then PERSIST_LABEL="persistence"; PERSIST_PARAM="persistence"
else PERSIST_LABEL="casper-rw"; PERSIST_PARAM="persistent"; fi

for t in dd tar sha256sum stat awk grep sed mktemp cmp; do
  command -v "$t" >/dev/null 2>&1 || die "outil manquant : $t"
done
if [ "$DRY" -eq 0 ]; then
  [ "$(id -u)" -eq 0 ] || die "droits administrateur requis (relancez avec sudo), ou utilisez --dry-run"
  for t in lsblk blockdev sfdisk mkfs.ext4 findmnt udevadm blkid; do
    command -v "$t" >/dev/null 2>&1 || die "outil manquant : $t (paquets util-linux, e2fsprogs)"
  done
fi

TMP=$(mktemp -d)
ISO_SIZE=$(stat -c %s -- "$ISO")
[ "$ISO_SIZE" -gt $((100 * MIB)) ] || die "l'image fait moins de 100 Mio : ce n'est pas une image live"

# --- Sources de Mosaïk -------------------------------------------------------------
if [ -n "$TAG" ]; then
  TARBALL="$TMP/Mosaik-$TAG.tar.gz"
  URL="$REPO/archive/refs/tags/$TAG.tar.gz"
  if [ "$DRY" -eq 1 ]; then
    say "[simulation] téléchargement de $URL"
    : > "$TARBALL"
  else
    command -v curl >/dev/null 2>&1 || die "curl manquant : indiquez les sources avec --source ou --tar"
    say "Téléchargement des sources de Mosaïk $TAG…"
    curl -fL --proto '=https' --tlsv1.2 -o "$TARBALL" "$URL" || die "téléchargement impossible (étiquette $TAG inexistante ?)"
  fi
fi

# Dossier de sources sain : mosaik.py présent, aucun lien symbolique.
check_srcdir() {
  [ -f "$1/mosaik.py" ] && [ -d "$1/mosaik_app" ] || return 1
  [ -z "$(find "$1" -type l -print -quit 2>/dev/null)" ] || return 1
  return 0
}

# L'archive n'est extraite que si elle est saine : aucun chemin absolu, aucun « .. », aucun lien
# ni fichier spécial, un seul dossier racine contenant mosaik.py.
TOP=""
check_tarball() {
  local listing tops
  listing=$(tar -tzf "$TARBALL" 2>/dev/null) || return 1
  [ -n "$listing" ] || return 1
  if printf '%s\n' "$listing" | grep -Eq '(^/|(^|/)\.\.(/|$))'; then return 1; fi
  if tar -tvzf "$TARBALL" 2>/dev/null | grep -Evq '^[-d]'; then return 1; fi
  tops=$(printf '%s\n' "$listing" | sed 's|/.*||' | sort -u)
  [ "$(printf '%s\n' "$tops" | wc -l)" -eq 1 ] || return 1
  case "$tops" in ""|.|-*) return 1 ;; esac
  printf '%s\n' "$listing" | grep -qx "$tops/mosaik.py" || return 1
  TOP="$tops"
  return 0
}

if [ -n "$SRCDIR" ]; then
  [ -d "$SRCDIR" ] || die "dossier des sources introuvable : $SRCDIR"
  check_srcdir "$SRCDIR" || die "le dossier $SRCDIR n'est pas un dossier de sources de Mosaïk valide (mosaik.py, mosaik_app, sans lien symbolique)"
  MOSAIK_ORIG="$SRCDIR"
else
  [ -f "$TARBALL" ] || die "archive introuvable : $TARBALL"
  MOSAIK_ORIG="$TARBALL"
  if [ "$DRY" -eq 1 ] && [ ! -s "$TARBALL" ]; then
    say "[simulation] archive vide ignorée (téléchargement simulé)"
  else
    check_tarball || die "l'archive $TARBALL est invalide ou dangereuse (attendu : un dossier contenant mosaik.py, sans chemin absolu, « .. » ni lien)"
  fi
fi

# --- Vérification de l'image -------------------------------------------------------
ISO_SUM=$(sha256sum -- "$ISO" | awk '{print $1}')
say "Image : $ISO ($((ISO_SIZE / MIB)) Mio) — SHA-256 $ISO_SUM"
if [ -n "$ISO_SHA256" ]; then
  [ "$(printf '%s' "$ISO_SHA256" | tr '[:upper:]' '[:lower:]')" = "$ISO_SUM" ] || die "la somme SHA-256 de l'image ne correspond pas : image corrompue ou falsifiée"
  say "Somme SHA-256 conforme."
else
  warn "Aucune somme --iso-sha256 fournie : l'authenticité de l'image n'est pas vérifiée."
fi

verifier_image_live() {
  if [ "$DRY" -eq 1 ]; then
    say "[simulation] vérification du système live ignorée (image factice)"
    return
  fi
  for t in find mount mountpoint umount unsquashfs; do
    command -v "$t" >/dev/null 2>&1 || die "outil manquant : $t (paquet squashfs-tools ou util-linux)"
  done
  ISO_MOUNT="$TMP/live"
  mkdir -p "$ISO_MOUNT"
  mount -o loop,ro -- "$ISO" "$ISO_MOUNT" || die "impossible d'ouvrir l'image ISO en lecture seule"
  local squash
  squash=$(find "$ISO_MOUNT" -type f -name filesystem.squashfs -print -quit)
  [ -n "$squash" ] || die "aucun système live SquashFS trouvé ; choisissez une image Debian/Ubuntu Desktop"
  unsquashfs -cat "$squash" var/lib/dpkg/status > "$TMP/dpkg-status" 2>/dev/null ||
    die "impossible de lire la liste des paquets du système live"
  bash "$SCRIPT_DIR/check-rescue-image.sh" "$TMP/dpkg-status" ||
    die "image live non compatible avec la clé de secours"
  umount "$ISO_MOUNT" || die "impossible de démonter l'image live après vérification"
  ISO_MOUNT=""
}

verifier_image_live

# --- Sécurité de la cible ----------------------------------------------------------
# Renvoie 0 si $1 (chemin de périphérique) est, ou contient, un disque du système.
protected_reason() {
  local dev="$1" src mp parents
  # points de montage vitaux : le disque qui les porte (même via LVM/chiffrement) est protégé
  for mp in / /boot /boot/efi /home /usr /var /etc /opt /srv; do
    src=$(findmnt -nro SOURCE --target "$mp" 2>/dev/null | head -1) || true
    [ -n "$src" ] || continue
    case "$src" in /dev/*) ;; *) continue ;; esac
    parents=$(lsblk -nrps -o NAME "$src" 2>/dev/null) || true
    if printf '%s\n%s\n' "$src" "$parents" | grep -qx -- "$dev"; then
      echo "il porte $mp (disque système)"; return 0
    fi
  done
  # espace d'échange actif
  if [ -r /proc/swaps ]; then
    while read -r src _; do
      case "$src" in /dev/*) ;; *) continue ;; esac
      parents=$(lsblk -nrps -o NAME "$src" 2>/dev/null) || true
      if printf '%s\n%s\n' "$src" "$parents" | grep -qx -- "$dev"; then echo "il porte un espace d'échange actif"; return 0; fi
    done < <(tail -n +2 /proc/swaps)
  fi
  # disque qui contient l'image ou le paquet
  for f in "$ISO" "$MOSAIK_ORIG"; do
    src=$(df --output=source -- "$f" 2>/dev/null | tail -1) || true
    case "$src" in /dev/*)
      parents=$(lsblk -nrps -o NAME "$src" 2>/dev/null) || true
      if printf '%s\n%s\n' "$src" "$parents" | grep -qx -- "$dev"; then echo "il contient le fichier $f à copier"; return 0; fi ;;
    esac
  done
  return 1
}

DEV_SIZE=0
if [ "$DRY" -eq 1 ]; then
  [ -e "$DEVICE" ] || die "[simulation] la fausse clé $DEVICE n'existe pas (créez un fichier : truncate -s 4G fausse-cle.img)"
  if [ -b "$DEVICE" ]; then DEV_SIZE=$(blockdev --getsize64 "$DEVICE" 2>/dev/null || echo 0)
  else DEV_SIZE=$(stat -c %s -- "$DEVICE"); fi
else
  [ -b "$DEVICE" ] || die "$DEVICE n'est pas un périphérique bloc"
  [ "$(lsblk -dnro TYPE "$DEVICE" 2>/dev/null)" = "disk" ] || die "$DEVICE n'est pas un disque entier (pas de partition : indiquez /dev/sdb, pas /dev/sdb1)"
  DEVICE=$(readlink -f -- "$DEVICE")
  if reason=$(protected_reason "$DEVICE"); then die "REFUSÉ : $DEVICE — $reason."; fi
  rm_flag=$(lsblk -dnro RM "$DEVICE" 2>/dev/null | tr -d ' ')
  tran=$(lsblk -dnro TRAN "$DEVICE" 2>/dev/null | tr -d ' ')
  if [ "$rm_flag" != "1" ] && [ "$tran" != "usb" ]; then
    die "REFUSÉ : $DEVICE n'est ni amovible ni sur le bus USB (transport « ${tran:-inconnu} »). Seules les clés USB sont acceptées."
  fi
  DEV_SIZE=$(blockdev --getsize64 "$DEVICE")
fi
[ "$DEV_SIZE" -ge $((ISO_SIZE + MIN_PERSIST + 2 * MIB)) ] || die "la clé est trop petite : il faut au moins $(((ISO_SIZE + MIN_PERSIST) / MIB + 2)) Mio (image + 512 Mio), elle en fait $((DEV_SIZE / MIB))"
if [ "$DEV_SIZE" -gt "$MAX_DEVICE" ] && [ "$ALLOW_LARGE" -eq 0 ]; then
  die "$DEVICE fait $((DEV_SIZE / MIB / 1024)) Gio : trop grand pour une clé de secours (ajoutez --allow-large si c'est voulu)"
fi

# --- Récapitulatif et confirmation par phrase --------------------------------------
echo
if [ "$DRY" -eq 1 ]; then say "MODE SIMULATION : rien ne sera écrit."; fi
echo "  Image live    : $ISO ($DISTRO)"
echo "  Mosaïk        : $MOSAIK_ORIG"
echo "  Clé cible     : $DEVICE ($((DEV_SIZE / MIB)) Mio)"
if [ "$DRY" -eq 0 ]; then lsblk -o NAME,SIZE,MODEL,TRAN,LABEL,MOUNTPOINT "$DEVICE" || true; fi
echo
PHRASE="EFFACER $DEVICE"
if [ "$DRY" -eq 1 ]; then
  say "[simulation] phrase de confirmation qui serait demandée : « $PHRASE »"
else
  warn "TOUT le contenu de $DEVICE sera DÉFINITIVEMENT effacé."
  printf 'Pour confirmer, tapez exactement : %s\n> ' "$PHRASE"
  ans=""
  if [ -r /dev/tty ]; then read -r ans < /dev/tty || ans=""; else read -r ans || ans=""; fi
  [ "$ans" = "$PHRASE" ] || die "phrase incorrecte : abandon, rien n'a été modifié."
fi

run() {  # exécute (ou affiche en simulation) une commande, jamais via un shell
  if [ "$DRY" -eq 1 ]; then printf '[simulation] %s\n' "$*"; else "$@"; fi
}

# --- Fichiers à placer dans la partition de persistance ----------------------------
STAGE="$TMP/persist"
ROOT="$STAGE"
if [ "$DISTRO" = "ubuntu" ]; then ROOT="$STAGE/upper"; fi   # casper : couche supérieure dans upper/
mkdir -p "$ROOT/opt" "$ROOT/usr/local/bin" "$ROOT/etc/xdg/autostart" "$ROOT/usr/share/applications" "$ROOT/etc/skel/Desktop"
if [ "$DISTRO" = "ubuntu" ]; then mkdir -p "$STAGE/work"; fi
mkdir -p "$ROOT/opt/mosaik"
SRC_COPIE=""
if [ -n "$SRCDIR" ]; then
  SRC_COPIE="$SRCDIR"
elif [ -s "$TARBALL" ]; then
  mkdir -p "$TMP/src"
  tar -xzf "$TARBALL" -C "$TMP/src" --no-same-owner --no-same-permissions
  SRC_COPIE="$TMP/src/$TOP"
  check_srcdir "$SRC_COPIE" || die "archive extraite invalide"
fi
if [ -n "$SRC_COPIE" ]; then
  for item in $CONTENU; do
    if [ -e "$SRC_COPIE/$item" ]; then cp -R -- "$SRC_COPIE/$item" "$ROOT/opt/mosaik/"; fi
  done
  find "$ROOT/opt/mosaik" -name '__pycache__' -type d -prune -exec rm -rf {} +
else
  : > "$ROOT/opt/mosaik/mosaik.py"   # simulation uniquement (téléchargement simulé)
fi
# Code de démarrage MBR de syslinux (GPL, 440 octets) pour réparer les anciens PC en mode BIOS :
# l'image live ne le contient pas toujours, on prend celui de l'ordinateur qui prépare la clé.
for mbr in /usr/lib/syslinux/mbr/mbr.bin /usr/share/syslinux/mbr.bin /usr/lib/SYSLINUX/mbr.bin; do
  if [ -f "$mbr" ]; then mkdir -p "$ROOT/opt/mosaik/outils" && cp -- "$mbr" "$ROOT/opt/mosaik/outils/mbr.bin"; break; fi
done
chmod -R u+rwX,go+rX,go-w "$ROOT/opt/mosaik"
if [ "$DISTRO" = "debian" ]; then printf '/ union\n' > "$STAGE/persistence.conf"; fi

cat > "$ROOT/usr/local/bin/mosaik-secours" <<'LAUNCHER'
#!/bin/sh
# Lancé à l'ouverture de session de la clé de secours Mosaïk.
# 1. verrouille en lecture seule les disques fixes (hors clé de démarrage) ;
# 2. démarre Mosaïk. Mosaïk ne lit jamais ses sources en écriture.
LOG=/tmp/mosaik-secours.log
exec >>"$LOG" 2>&1
SUDO=""
[ "$(id -u)" -eq 0 ] || SUDO="sudo -n"

# disque qui porte la clé de démarrage (partition de persistance)
keydisk=""
for lab in persistence casper-rw; do
  p=$(blkid -L "$lab" 2>/dev/null) || p=""
  if [ -n "$p" ]; then keydisk=$(lsblk -no PKNAME "$p" 2>/dev/null | head -1); break; fi
done

for d in $(lsblk -dnro NAME,TYPE,RM | awk '$2=="disk" && $3=="0" {print $1}'); do
  [ "$d" = "$keydisk" ] && continue
  $SUDO blockdev --setro "/dev/$d" && echo "lecture seule : /dev/$d"
done

if [ -f /opt/mosaik/mosaik.py ]; then
  exec python3 /opt/mosaik/mosaik.py
fi
echo "Mosaïk introuvable dans /opt/mosaik"
exit 1
LAUNCHER
chmod 755 "$ROOT/usr/local/bin/mosaik-secours"

cat > "$ROOT/etc/xdg/autostart/mosaik-secours.desktop" <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=Mosaïk (clé de secours)
Comment=Récupération de fichiers, disques internes en lecture seule
Exec=/usr/local/bin/mosaik-secours
Terminal=false
X-GNOME-Autostart-enabled=true
DESKTOP
chmod 644 "$ROOT/etc/xdg/autostart/mosaik-secours.desktop"

# Réparer un Windows qui ne démarre plus : terminal, analyse puis réparations après la phrase exacte.
# Seul le disque de Windows est déverrouillé, le temps des réparations (Mosaïk le reverrouille ensuite).
cat > "$ROOT/usr/local/bin/mosaik-reparer-windows" <<'REPARER'
#!/bin/sh
SUDO=""
[ "$(id -u)" -eq 0 ] || SUDO="sudo"
$SUDO python3 /opt/mosaik/mosaik.py demarrage
echo
printf "Appuyez sur Entrée pour fermer cette fenêtre. "
read -r _
REPARER
chmod 755 "$ROOT/usr/local/bin/mosaik-reparer-windows"

for dest in "$ROOT/usr/share/applications" "$ROOT/etc/skel/Desktop"; do
  cat > "$dest/mosaik-reparer-windows.desktop" <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=Réparer Windows (Mosaïk)
Comment=Réparer un Windows qui ne démarre plus : démarrage UEFI ou MBR, disque, veille prolongée
Exec=/usr/local/bin/mosaik-reparer-windows
Terminal=true
Icon=drive-harddisk
Categories=System;
DESKTOP
  chmod 755 "$dest/mosaik-reparer-windows.desktop"
done

# --- Écriture -----------------------------------------------------------------------
if [ "$DRY" -eq 0 ]; then
  say "Démontage des partitions de la clé…"
  for p in $(lsblk -nrpo NAME "$DEVICE" | tail -n +2); do umount "$p" 2>/dev/null || true; done
  if lsblk -nrpo MOUNTPOINT "$DEVICE" | grep -q .; then die "des partitions de $DEVICE restent montées : démontez-les puis relancez"; fi
fi

say "Écriture de l'image live sur la clé (plusieurs minutes)…"
run dd if="$ISO" of="$DEVICE" bs=4M conv=fsync status=progress
run sync

if [ "$DRY" -eq 0 ]; then
  say "Vérification de l'écriture (relecture de l'image)…"
  cmp -n "$ISO_SIZE" -- "$ISO" "$DEVICE" || die "la clé ne contient pas l'image : écriture défectueuse (clé abîmée ?)"
fi

START_SECT=$(( (ISO_SIZE + MIB - 1) / MIB * MIB / 512 + 2048 ))
say "Création de la partition « $PERSIST_LABEL » (début au secteur $START_SECT)…"
if [ "$DRY" -eq 1 ]; then
  printf '[simulation] echo "start=%s, type=83" | sfdisk --append --force %s\n' "$START_SECT" "$DEVICE"
else
  if command -v sgdisk >/dev/null 2>&1 && [ "$(blkid -s PTTYPE -o value "$DEVICE" 2>/dev/null)" = "gpt" ]; then
    sgdisk -e "$DEVICE" >/dev/null || warn "sgdisk -e : copie de la table GPT non déplacée"
  fi
  printf 'start=%s, type=83\n' "$START_SECT" | sfdisk --append --force "$DEVICE" || die "création de la partition impossible"
  udevadm settle || true
  sleep 2
  PART=$(lsblk -nrpo NAME,TYPE "$DEVICE" | awk '$2=="part"{print $1}' | sort -V | tail -1)
  [ -b "$PART" ] || die "nouvelle partition introuvable après création"
fi
PART="${PART:-${DEVICE}N}"

say "Formatage et remplissage de la partition (mkfs.ext4 -d, sans montage)…"
run mkfs.ext4 -F -q -L "$PERSIST_LABEL" -E root_owner=0:0 -d "$STAGE" "$PART"
run sync
if [ "$DRY" -eq 0 ]; then
  [ "$(blkid -s LABEL -o value "$PART")" = "$PERSIST_LABEL" ] || die "étiquette de la partition incorrecte"
fi

echo
say "Terminé. Clé de secours prête sur $DEVICE."
echo "  Au démarrage sur la clé : dans le menu de démarrage, ajoutez l'option « $PERSIST_PARAM »"
echo "  (touche e sous GRUB, Tab sous isolinux), puis lancez. Mosaïk s'ouvre tout seul."
echo "  Détails pas à pas : docs/SECOURS.md"
