# Mini-wiki de récupération Mosaïk

[Retour au README français](../README.fr.md) · [English quick start](../README.md#recovery-tutorial) · [Support de secours](SECOURS.md)

## Choisir une méthode

| Situation | Point de départ | Ce qu’il faut vérifier |
|---|---|---|
| Suppression sur un support stable | **Fichiers supprimés** | Le système de fichiers peut encore fournir les noms et dossiers. Ouvrez quelques fichiers récupérés. |
| Formatage ou partition disparue | **Rechercher les partitions perdues**, puis **Recherche profonde** sur le disque entier ou son image | L’analyse de partitions ne restaure pas à elle seule les fichiers. La recherche par signature peut restituer le contenu sans le nom d’origine. |
| Support détecté mais lent ou avec erreurs | **Image disque** vers un support sain, puis récupération depuis l’image | Surveillez la stabilité et les secteurs illisibles. En cas de claquements répétés ou de déconnexions, cessez les essais et envisagez un diagnostic spécialisé. |
| Volume chiffré | **Déverrouiller un disque chiffré**, avec la clé légitime, puis sélectionner le volume accessible | Sans la clé nécessaire, une image chiffrée reste chiffrée. Évitez de communiquer les secrets dans un rapport. |
| Téléphone accessible | **Copier depuis un téléphone** | Déverrouillez l’appareil et autorisez le transfert. L’outil copie les fichiers visibles et ne lit pas la mémoire brute. |
| RAID ou NAS | Travailler à partir d’images des membres si possible. Consulter **Reconstruction RAID** | Notez l’ordre des membres, leurs tailles et les paramètres connus. Vérifiez le volume reconstruit avant d’extraire des fichiers. |

## Trouver le plus de fichiers possible

Le nombre affiché dans **À propos → Formats retrouvés par signature** désigne les formats reconnus. Le compteur de fichiers récupérés dépend de chaque analyse.

1. Depuis une image du support, choisissez **Recherche profonde**. Gardez la recherche de noms et la recherche par signature actives, avec tous les formats sélectionnés. Les métadonnées peuvent restituer des fichiers sans extension ou dans un format inconnu du moteur de signatures.
2. Cochez **Copier aussi les fichiers existants** si le volume est inaccessible dans votre système et si vous voulez également récupérer les fichiers encore présents.
3. Vérifiez le rapport et les fichiers partiels. La déduplication par empreinte peut éviter d’enregistrer plusieurs copies d’un même contenu. Les secteurs écrasés et ceux restés illisibles ne peuvent pas être reconstruits par une seconde analyse logicielle.

### Mesurer le taux de récupération

L’objectif de 99 % se mesure sur un corpus de référence dont les originaux sont connus. Un résultat exact correspond à une copie dont le SHA-256 concorde avec l’original. Le rapport du banc compte séparément le contenu exact et la conservation du nom d’origine. Pour comparer des versions, utilisez le même corpus et séparez les résultats par système de fichiers et scénario de perte. Incluez les fichiers intacts, fragmentés, écrasés et ceux dont les métadonnées ont disparu dans les scénarios appropriés.

Le scénario synthétique tourne sans privilèges et produit un rapport JSON.

```sh
MOSAIK_BENCH=1 MOSAIK_BENCH_JSON=resultats.json python -m pytest -q tests_bench/test_bench_recuperation.py -k mixte
python tests_bench/resume.py resultats.json
```

## Travailler sur une image

Une image disque est une copie secteur par secteur. Un dossier de fichiers copiés ne contient généralement ni les zones libres ni les métadonnées nécessaires pour retrouver des fichiers supprimés.

1. Préparez un **autre support physique**, avec assez de place pour l’image et les résultats. Pour une image brute, prévoyez au moins la capacité de la source, plus la place nécessaire aux fichiers récupérés.
2. Dans **Accueil**, ouvrez **Image disque**, sélectionnez la source et vérifiez son modèle et sa capacité. Relisez le chemin de destination.
3. Lancez l’imagerie. En cas d’interruption, conservez ensemble l’image partielle et sa carte de progression `.map`. Reprenez avec la même source et la même destination. Gardez aussi le fichier `.idx` avec une image gzip indexée.
4. Retournez dans **Accueil**, choisissez la récupération et indiquez le chemin de l’image comme source. Gardez une copie intacte de l’image avant toute tentative de réparation.
5. Conservez les empreintes et le journal avec les résultats. Une empreinte confirme l’identité des octets copiés. Elle ne reconstitue pas les secteurs manquants.

## Comprendre l’interface

- **Accueil** propose deux entrées. Les cartes de situation aident à choisir une méthode. Le catalogue sert quand vous savez déjà quel outil ouvrir. Le parcours guidé distingue l’outil, la source et le lancement.
- **Mode avancé** regroupe la source, la méthode, les formats, les options de lecture et les accès directs aux outils. Pour un premier essai, gardez les réglages par défaut. Réduire les formats limite les résultats parasites et peut raccourcir certaines analyses.
- **Parcourir les fichiers** et **Choisir un dossier** ouvrent le navigateur local. Vous pouvez aussi saisir directement un chemin. Le formatage et l’effacement conservent leurs confirmations propres, puis demandent de taper `POURSUIVRE`. Dans la dernière fenêtre, **Non** est disponible immédiatement et **Oui** après 10 secondes.
- **Tâche en cours** présente la progression, les messages et les fichiers retrouvés. Si nécessaire, utilisez **Arrêter** et attendez la fin de l’arrêt avant de débrancher le support.
- **Sons et annonces** active ou coupe les signaux de sélection et les annonces de tâche. La synthèse privilégie une voix locale de qualité supérieure quand le système en propose une. Pendant un scan dont la progression est connue, Mosaïk annonce les paliers de 10 %. Il réserve l’annonce de 100 % aux scans arrivés à leur terme.
- **Rapport client** permet de conserver un compte rendu de l’intervention. Pour une transmission, retirez les chemins, noms de fichiers et identifiants sensibles.

## Interpréter le résultat

| Résultat | Ce que cela signifie |
|---|---|
| Complet ou intact | Le moteur a obtenu une lecture ou une structure cohérente. Vérifiez le contenu dans l’application d’origine. |
| Reconstruit | Le moteur a assemblé des fragments. Le contrôle dépend du format et des données disponibles. |
| Partiel ou probable | Le fichier peut être tronqué ou seulement détecté par des indices. Conservez-le à part et essayez une autre méthode si elle est adaptée. |
| Écrasé ? | Des indices suggèrent que les données ont pu être réutilisées. Un nom retrouvé ne garantit pas la présence du contenu d’origine. |

Vérifiez plusieurs fichiers représentatifs de chaque type. Ouvrez le début et la fin d’une vidéo, parcourez plusieurs pages d’un document et contrôlez que les photos s’affichent entièrement. Conservez le `rapport.csv` et le `LISEZMOI.txt` lorsqu’ils sont produits.

## Dépannage

- **Le support n’apparaît pas.** Vérifiez d’abord s’il est reconnu par le système. Un accès brut peut demander des droits élevés. Une image accessible reste un bon point de départ sans droits administrateur.
- **Le système propose de formater.** Annulez. Une partition RAW ou sans lettre peut encore contenir des données.
- **Rien ne sort.** Revérifiez la source, l’espace libre, les formats sélectionnés et l’état du disque. Sur SSD, TRIM ou l’écrasement peuvent avoir rendu le contenu indisponible.
- **Le scan est très lent.** Un disque lent avec erreurs peut être en panne. Évitez de multiplier les balayages. Sur un support stable, la recherche par système de fichiers est souvent le premier essai le moins coûteux.
- **Le fichier récupéré ne s’ouvre pas.** Conservez le résultat original et utilisez **Réparer un fichier** sur une copie. Pour certains formats, une référence saine du même appareil ou logiciel aide le moteur.
