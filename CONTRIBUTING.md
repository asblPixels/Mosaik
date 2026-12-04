# Contribuer à Mosaïk / Contributing to Mosaïk

Merci de vouloir contribuer ! 🎉 · Thank you for considering contributing! 🎉

## Comment contribuer / How to contribute

1. **Forkez** le dépôt / **Fork** the repository.
2. **Clonez** votre fork : `git clone https://github.com/VOTRE_COMPTE/Mosaik.git`
3. **Créez une branche** : `git checkout -b feature/ma-fonctionnalite`
4. **Faites vos changements** et lancez les tests (voir ci-dessous).
5. **Committez** avec un message clair : `git commit -m "feat: décrire le changement"`
6. **Poussez** et ouvrez une **Pull Request**.

## Convention des messages / Commit messages

Nous suivons [Conventional Commits](https://www.conventionalcommits.org/) :

- `feat:` nouvelle fonctionnalité / new feature
- `fix:` correction de bug / bug fix
- `docs:` documentation
- `refactor:` refactorisation
- `style:` mise en forme / formatting
- `test:` tests
- `chore:` maintenance

## Règles du projet / Project rules

- **Aucune dépendance** : uniquement la bibliothèque standard de Python 3.8+. C'est ce qui rend Mosaïk compatible avec toutes les distributions. / **No dependencies**: Python 3.8+ standard library only.
- **Jamais d'écriture sur le disque source** : toute lecture passe par `Source` (ouvert en `O_RDONLY`). / **Never write to the source disk.**
- Python : PEP 8, indentation 4 espaces, `pyflakes` propre.
- Shell : POSIX `sh`, propre avec `shellcheck`.
- Interface : `ui.html` (structure), `ui/mosaik.css` (style) et `ui/js/*.js` (scripts), sans bibliothèque, sans CDN ni outil de construction (fonctionne hors ligne). Aucun script ni gestionnaire d'événement en ligne (`script-src 'self'`). **Chaque élément interactif porte une aide au survol** (`data-tip`, en français simple : ce que ça fait, quand l'utiliser, le risque) ; `tests/test_ui_tooltips.py` le vérifie.
- Pas de bouton mort : une fonction pas encore prête est indiquée « bientôt » ou masquée.
- Nouveau format de fichier : ajoutez un carveur dans le module de sa famille (`mosaik_app/carving/images.py`, `documents.py`, `multimedia.py` ou `archives.py`), sa signature dans `carving/signatures.py`, sa famille dans `FAMILIES` / `FAMILY_GROUPS` (`mosaik_app/config.py`), et un cas dans `tests/test_carving_formats.py`.
- Nouvel outil : une entrée dans `OUTILS` (`mosaik_app/outils.py`, dans une catégorie de la boîte à outils), un contrôleur dans `mosaik_app/api/` dont les routes portent `@route(..., outil="…")`, importé dans `api/serveur.py`, puis sa page dans `ui/js/`.
- Réparations (partitions) : uniquement sur une copie, un clone ou en export de fichiers — jamais sur un disque.

## Carte du code / Code map

| Fichier | Rôle |
|---|---|
| `mosaik.py` | Point d'entrée mince : `python3 mosaik.py …`, `mosaik turbo …`. `import mosaik` donne les noms du moteur (`Source`, `Job`, `JOB`, `run_scan`, `FAMILIES`, `VERSION`…). |
| `mosaik_app/config.py` | **Version** (`VERSION`), chemins (`HERE` : ressources, ou dossier de l'exe), plateforme, constantes de la mosaïque, catégories et familles de formats, `human()`. |
| `mosaik_app/plateforme.py` | Linux / Windows : droits administrateur, lectures alignées (`pread`), taille d'un disque, PowerShell, disques Windows, `chown_tree`. |
| `mosaik_app/source.py` | `Source` : disque, partition ou image (dont `.img.gz` indexée) ouvert **en lecture seule**, tolérant aux secteurs illisibles. |
| `mosaik_app/carving/` | Recherche profonde : `fragments.py` (`Layout`, `Carved`, `GapSearch` : recollage des fragments), `octets.py`, `signatures.py`, un module de carveurs par famille (`images`, `documents`, `multimedia`, `archives`) ; `Carvers` est assemblée dans `__init__.py`. |
| `mosaik_app/sleuthkit.py` | The Sleuth Kit (facultatif) : partitions, noms d'origine, chronologie ; empreintes et bases de hachages. |
| `mosaik_app/disques.py` | Liste des disques, sécurité « même disque physique », outils externes détectés, santé SMART. |
| `mosaik_app/job.py` | `Job` (état, journal compact, mosaïque) et `JOB`, la tâche unique de l'application. |
| `mosaik_app/clonage.py` | Clonage tolérant aux erreurs : GNU ddrescue, sinon `turbo.imager`. |
| `mosaik_app/recuperation.py` | Moteur de récupération `run_scan` : noms d'origine, recherche par signature, enregistrement, `rapport.csv`. |
| `mosaik_app/outils.py` | Boîte à outils : catégories (Sauver ; Réparer et vérifier ; Copier, cloner, découper ; Formater et partitionner ; Effacer et détruire ; Surveiller) et outils existants. |
| `mosaik_app/etat.py` | État partagé du serveur : jeton, dossier de sortie, propriétaire, tri en cours, derniers résultats. Lire `etat.NOM` (jamais `from .etat import NOM`). |
| `mosaik_app/api/serveur.py` | `Handler` : jeton, protection DNS rebinding, distribution vers les contrôleurs. |
| `mosaik_app/api/statique.py` | `ui.html` (jeton et version injectés, CSP) ; fichiers publics : `ui/`, polices, logo. |
| `mosaik_app/api/routes.py` | Table des routes (`@route`). |
| `mosaik_app/api/*.py` | Contrôleurs : `recuperation`, `image`, `partitions`, `sante`, `effacement`, `rapport`, `tri` (Organiser & rechercher), `systeme` (infos, boîte à outils, quitter, premier plan) ; `commun` (contrôles partagés). |
| `mosaik_app/vie.py` | Cycle de vie : `serve`, fenêtre pywebview, instance unique, watchdog de l'onglet, arrêt propre. |
| `mosaik_app/lanceur.py` | Options de la ligne de commande, mode texte `--cli`, `mosaik turbo …`, élévation des droits (UAC, pkexec/sudo/doas). |
| `turbo/` | Moteurs : partitions, fichiers supprimés (NTFS/FAT/exFAT), image disque, santé, rapport client, effacement, Organiser & rechercher. |
| `ui.html` · `ui/mosaik.css` · `ui/js/` | Interface : `base.js` (API, info-bulle, thème, navigation), `accueil.js` (parcours en 3 étapes), `partitions.js`, `sante.js`, `progression.js` (suivi, mosaïque, fichiers), `systeme.js` (version en ligne, quitter), `rapport.js`, `effacement.js`, `tri.js`, puis `demarrage.js` (toujours en dernier). |
| `web/` · `tools/build_web.py` | Version en ligne (Pyodide) : `build_web.py` copie dans `docs/` l'interface et seulement les modules du moteur importés par `mosaik.py`. |

## Tests

```bash
pip install pillow pyflakes pytest
python3 -m pyflakes mosaik.py mosaik_app turbo tools
python3 -m pytest tests
```

## Signaler un bug / Reporting bugs

Utilisez le [modèle de rapport de bug](.github/ISSUE_TEMPLATE/bug_report.md). Indiquez :
- votre distribution (`cat /etc/os-release`) ;
- la version de Python (`python3 --version`) et de Mosaïk (`mosaik --version`) ;
- la version de The Sleuth Kit si installé (`fls -V`) ;
- le type de support (disque dur, SSD, clé USB, carte SD) et le système de fichiers ;
- le journal affiché dans l'interface et le fichier `rapport.csv`.

⚠️ **Ne joignez jamais d'image disque ni de fichiers récupérés** : ils peuvent contenir des données personnelles.

## Proposer une idée / Feature requests

Utilisez le [modèle de demande de fonctionnalité](.github/ISSUE_TEMPLATE/feature_request.md).

## Licence

En contribuant, vous acceptez que votre contribution soit publiée sous [licence MIT](LICENSE).
