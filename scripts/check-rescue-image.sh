#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 1 ] || [ ! -s "$1" ]; then
  echo "Impossible de lire la liste des paquets de l'image live." >&2
  exit 1
fi

status_file=$1
installed_version() {
  awk -v wanted="$1" '
    BEGIN { RS=""; FS="\n" }
    {
      package=version=state=""
      for (i=1; i<=NF; i++) {
        if ($i ~ /^Package: /) { package=substr($i, 10) }
        else if ($i ~ /^Version: /) { version=substr($i, 10) }
        else if ($i ~ /^Status: /) { state=substr($i, 9) }
      }
      if (package == wanted && state == "install ok installed") {
        print version
        exit
      }
    }
  ' "$status_file"
}

python_version=$(installed_version python3)
python_version=${python_version#*:}
python_major=${python_version%%.*}
python_minor=${python_version#*.}
python_minor=${python_minor%%.*}
if ! awk -v major="${python_major:-0}" -v minor="${python_minor:-0}" \
  'BEGIN { exit !(major > 3 || (major == 3 && minor >= 8)) }'; then
  echo "Python 3.8 ou plus récent est absent de l'image." >&2
fi

browser=""
for package in firefox-esr firefox chromium chromium-browser google-chrome-stable brave-browser epiphany-browser; do
  if [ -n "$(installed_version "$package")" ]; then
    browser=$package
    break
  fi
done
[ -n "$browser" ] || echo "Aucun navigateur pris en charge (Firefox, Chromium ou équivalent) n'est installé." >&2

missing=""
for package in efibootmgr ntfs-3g; do
  if [ -z "$(installed_version "$package")" ]; then
    missing="${missing}${missing:+, }$package"
  fi
done
[ -z "$missing" ] || echo "Paquet(s) manquant(s) : $missing." >&2

if ! awk -v major="${python_major:-0}" -v minor="${python_minor:-0}" \
  'BEGIN { exit !(major > 3 || (major == 3 && minor >= 8)) }' ||
  [ -z "$browser" ] || [ -n "$missing" ]; then
  echo "Image live minimale ou incomplète : choisissez une image Debian/Ubuntu avec bureau." >&2
  exit 1
fi

echo "Prérequis de secours présents : Python $python_major.$python_minor, navigateur $browser, efibootmgr et ntfs-3g."
