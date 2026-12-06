# Clé USB de secours Mosaïk (Windows PE)

Une clé USB qui démarre un petit Windows (Windows PE, l'environnement de dépannage de Microsoft) et ouvre Mosaïk tout seul, **sans rien installer ni écrire sur l'ordinateur en panne**. Utile quand Windows ne démarre plus, ou quand on ne veut surtout pas toucher au disque à sauver.

> **Statut : première version, jamais construite ni démarrée sur du vrai matériel.** Le script a seulement été relu et vérifié par analyse automatique. Essayez la clé sur un ordinateur dont vous n'avez pas besoin avant le jour où elle sert vraiment.

## Ce que fait la clé au démarrage

1. Windows PE démarre depuis la clé (il tourne en mémoire, lecteur `X:`).
2. **Les disques internes sont verrouillés en lecture seule** (`diskpart` : `attributes disk set readonly`). La clé de secours et les disques USB restent modifiables : c'est là que vont les fichiers récupérés. Mosaïk ne lit de toute façon jamais ses sources en écriture.
3. Mosaïk démarre en arrière-plan (serveur local, option `--no-browser`).
4. Si vous avez placé un navigateur portable sur la clé (dossier `\Navigateur`), l'interface s'y ouvre. Sinon, un **mode texte** permet de récupérer sans navigateur.
5. Un menu reste affiché : interface, mode texte, liste des disques, déverrouillage pour effacement, invite de commandes, redémarrer, éteindre.

### Pourquoi pas la fenêtre habituelle de Mosaïk ?

Sous Windows, Mosaïk s'affiche dans sa propre fenêtre grâce à WebView2 (le moteur d'Edge). **WebView2 ne fonctionne pas sous Windows PE**, et Windows PE n'a aucun navigateur. Le composant .NET (`WinPE-NetFx`) est ajouté parce que PowerShell en a besoin, pas pour l'affichage. L'option retenue :

- Mosaïk tourne en **serveur local** (`--no-browser`) ;
- l'interface s'ouvre dans un **navigateur portable que vous fournissez** (aucun n'est embarqué ni téléchargé par le script : licences, taille, mises à jour de sécurité) ;
- sans navigateur, le **mode texte** (choix 2 du menu) fait la récupération complète : il suffit de donner le numéro du disque et le dossier de destination.

Tous les navigateurs portables ne démarrent pas sous Windows PE (il manque des composants de Windows). Rien n'a pu être essayé : testez le vôtre avant d'en avoir besoin.

## Avertissements

1. **Le script EFFACE TOUTE la clé cible**, sans retour possible.
2. Il demande de taper une phrase exacte (`EFFACER LA CLE F:`) : sans elle, rien n'est modifié.
3. Il **refuse** : le disque système (Windows, démarrage), un disque qui n'est pas sur le bus USB, le disque qui contient Mosaïk, le dossier de travail ou le script, une clé de moins de 1 Gio, une cible de plus de 512 Gio (sauf `-AutoriserGrand`).
4. Juste avant d'écrire, il vérifie que la clé n'a pas été changée (même disque, même numéro de série, même taille).
5. En cas de doute, débranchez tous les autres disques USB avant de commencer.

## Ce qu'il vous faut

- Un PC sous **Windows 10 ou 11**, avec les droits administrateur.
- **Mosaïk installé** (Mosaik-Setup.exe, [dernière version](https://github.com/asblPixels/Mosaik/releases/latest)), par défaut dans `C:\Program Files\Mosaik`.
- Le **Windows ADK** (cochez « Outils de déploiement ») **et le module complémentaire Windows PE**, gratuits, sur le site officiel de Microsoft : <https://learn.microsoft.com/fr-fr/windows-hardware/get-started/adk-install>. Installez l'ADK d'abord, puis le module Windows PE de la même version. Le script vérifie leur présence et redonne ce lien s'ils manquent.
- Une clé USB d'**au moins 1 Gio** (idéalement 8 à 32 Gio : elle est formatée en FAT32).
- Le dépôt Mosaïk (bouton « Code » → « Download ZIP » sur GitHub), pour avoir `scripts\creer-cle-secours.ps1` et `packaging\winpe\`.
- Facultatif : un navigateur portable (dossier complet), à copier sur la clé.

## Pas à pas

### 1. Ouvrir PowerShell en administrateur

Menu Démarrer → tapez `PowerShell` → clic droit → **Exécuter en tant qu'administrateur**. Placez-vous dans le dossier du dépôt :

```powershell
cd C:\Users\VOUS\Downloads\Mosaik-main
```

### 2. Repérer la lettre de la clé

Branchez la clé et regardez sa lettre dans l'Explorateur (par exemple `F:`).

### 3. Essai à blanc (recommandé)

La simulation fait tous les contrôles (ADK, Mosaïk, clé) et affiche les commandes, sans rien écrire :

```powershell
powershell -ExecutionPolicy Bypass -File scripts\creer-cle-secours.ps1 -Lecteur F -Simulation
```

### 4. Créer la clé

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

### 5. Démarrer sur la clé

1. Branchez la clé sur l'ordinateur en panne, allumez-le et ouvrez le menu de démarrage (souvent `F12`, `F9`, `Échap` ou `F2` selon la marque).
2. Choisissez la clé (ligne « UEFI : … »). Windows PE est signé par Microsoft : le Secure Boot n'a en principe pas besoin d'être désactivé.
3. Après une minute environ, le menu Mosaïk s'affiche, avec la liste des disques verrouillés.

### 6. Récupérer

- **Avec un navigateur portable** : l'interface s'ouvre ; choisissez le disque à sauver et une destination **sur la clé ou un autre disque USB** (proposée par défaut : `\Mosaik-recuperation` sur la clé).
- **Sans navigateur** : choix 2 du menu, numéro du disque, puis dossier de destination. La progression s'affiche.
- La clé est en FAT32 : un fichier récupéré de plus de 4 Gio n'y tient pas. Pour les gros fichiers (vidéos, images disque), branchez un disque USB en NTFS ou exFAT.

### Effacer un disque interne

Les disques internes sont verrouillés pour qu'aucune erreur ne les abîme. Pour un effacement voulu : choix 4 du menu, numéro du disque, puis phrase `DEVERROUILLER DISQUE N`. Mosaïk demande ensuite sa propre confirmation avant d'effacer. La clé de secours ne peut pas être déverrouillée de cette façon.

## Si Mosaïk ne s'ouvre pas

- Journal : `X:\Mosaik-donnees\Mosaik\mosaik.log` (choix 5 du menu, puis `type` suivi du chemin).
- Relancer le menu : `powershell -ExecutionPolicy Bypass -File X:\Mosaik\secours.ps1`.
- Mémoire : Windows PE et Mosaïk tournent en mémoire ; prévoyez au moins 4 Gio de RAM.

## Limites connues, honnêtement

- **Rien n'a été construit ni démarré** : ni clé, ni ISO, ni démarrage sur un PC. Le script a été vérifié par lecture et par des tests automatiques qui cherchent ses garde-fous, pas exécuté.
- Le fonctionnement de Mosaik.exe sous Windows PE (exécutable PyInstaller, décompression en mémoire) n'est pas vérifié.
- Un navigateur portable peut refuser de démarrer sous Windows PE.
- Un disque dur externe USB est laissé modifiable (comme la clé) : Mosaïk ne l'écrit pas s'il est la source, mais il n'est pas verrouillé.
- Le workflow GitHub « Clé de secours Windows PE » (déclenchement manuel) peut produire l'ISO ; il n'a pas encore été lancé.

## Retirer la clé proprement

Fermez le navigateur, choisissez 7 (Éteindre) dans le menu, puis retirez la clé. Pour la réutiliser comme clé ordinaire, reformatez-la depuis l'Explorateur Windows (clic droit → Formater).
