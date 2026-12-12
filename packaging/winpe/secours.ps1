# Mosaïk — clé de secours Windows PE : lancé au démarrage par startnet.cmd (compte SYSTEM, sans UAC).
#
# 1. verrouille en lecture seule les disques internes (diskpart : attributes disk set readonly) ;
#    la clé de secours et les disques USB restent modifiables (destination des fichiers récupérés) ;
# 2. démarre Mosaïk en serveur local (--no-browser) : Windows PE n'a ni navigateur ni WebView2 ;
# 3. ouvre l'interface dans le navigateur portable placé par vous sur la clé (\Navigateur), s'il existe ;
# 4. propose un menu : mode texte sans navigateur, état des disques, déverrouillage pour effacement,
#    réparation d'un Windows qui ne démarre plus (bcdboot, chkdsk, DISM, sfc)…
#
# Un disque interne n'est déverrouillé que sur demande explicite, avec une phrase à recopier.

$ErrorActionPreference = "Continue"
$ICI      = Split-Path -Parent $PSCommandPath
$EXE      = Join-Path $ICI "Mosaik.exe"
$PORT     = 8765
$MARQUEUR = "mosaik-secours.id"
$DONNEES  = "X:\Mosaik-donnees"
$JOURNAL  = Join-Path $DONNEES "Mosaik\mosaik.log"
$NAVIGATEURS = @("firefox.exe", "chrome.exe", "msedge.exe", "brave.exe", "palemoon.exe", "basilisk.exe")

function Titre($m) { Write-Host ""; Write-Host "  $m" -ForegroundColor Cyan }
function Alerte($m) { Write-Host "  ! $m" -ForegroundColor Yellow }

# --- La clé de secours : reconnue par son fichier marqueur ---------------------------
function Find-Cle {
    foreach ($l in [char[]]"CDEFGHIJKLMNOPQRSTUVWYZ") {
        if (Test-Path -LiteralPath "${l}:\$MARQUEUR") { return [string]$l }
    }
    return $null
}

function Get-NumeroDisque([string]$lettre) {
    if (-not $lettre) { return $null }
    try { return [int](Get-Partition -DriveLetter $lettre -ErrorAction Stop).DiskNumber } catch { return $null }
}

function Get-Disques {
    try {
        return @(Get-Disk -ErrorAction Stop | Sort-Object Number | ForEach-Object {
            [pscustomobject]@{ Numero = [int]$_.Number; Bus = [string]$_.BusType; Nom = [string]$_.FriendlyName
                               Taille = [int64]$_.Size; LectureSeule = [bool]$_.IsReadOnly }
        })
    } catch {
        # Sans StorageWMI : WMI classique (pas d'état lecture seule connu)
        return @(Get-CimInstance Win32_DiskDrive | Sort-Object Index | ForEach-Object {
            [pscustomobject]@{ Numero = [int]$_.Index; Bus = [string]$_.InterfaceType; Nom = [string]$_.Model
                               Taille = [int64]$_.Size; LectureSeule = $null }
        })
    }
}

function Invoke-Diskpart([string[]]$lignes) {
    $f = Join-Path $env:TEMP ("mosaik-diskpart-" + [guid]::NewGuid().ToString("N") + ".txt")
    Set-Content -LiteralPath $f -Value $lignes -Encoding ASCII
    try { & diskpart.exe /s $f | Out-String } finally { Remove-Item -LiteralPath $f -ErrorAction SilentlyContinue }
}

# Disque interne = ni la clé de secours, ni un disque USB.
function Test-Interne($d, $disqueCle) {
    if ($null -ne $disqueCle -and $d.Numero -eq $disqueCle) { return $false }
    return ($d.Bus -ne "USB")
}

function Lock-DisquesInternes($disqueCle) {
    Titre "Verrouillage des disques internes en lecture seule…"
    foreach ($d in Get-Disques) {
        if (-not (Test-Interne $d $disqueCle)) {
            Write-Host ("    disque {0} ({1}, {2}) : laissé modifiable (clé ou USB)" -f $d.Numero, $d.Bus, $d.Nom)
            continue
        }
        Invoke-Diskpart @("select disk $($d.Numero)", "attributes disk set readonly") | Out-Null
        Write-Host ("    disque {0} ({1}, {2}) : lecture seule" -f $d.Numero, $d.Bus, $d.Nom) -ForegroundColor Green
    }
    # Contrôle : un disque interne resté modifiable est signalé, jamais ignoré en silence.
    foreach ($d in Get-Disques) {
        if ((Test-Interne $d $disqueCle) -and $d.LectureSeule -eq $false) {
            Alerte "le disque $($d.Numero) n'a pas pu être verrouillé : ne l'utilisez qu'en lecture."
        }
    }
}

# --- Mosaïk ---------------------------------------------------------------------------
function Start-Mosaik($cle) {
    New-Item -ItemType Directory -Force -Path $DONNEES | Out-Null
    $env:LOCALAPPDATA = $DONNEES              # journal et réglages dans X:\Mosaik-donnees (en mémoire)
    $env:MOSAIK_IDLE_EXIT = "315360000"       # pas d'arrêt automatique quand le navigateur est fermé
    $arguments = "--no-browser --sans-root --port $PORT"
    if ($cle) { $arguments += ' --sortie "' + $cle + ':\Mosaik-recuperation"' }
    Titre "Démarrage de Mosaïk…"
    Start-Process -FilePath $EXE -ArgumentList $arguments | Out-Null
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 1
        $ligne = Get-Content -LiteralPath $JOURNAL -ErrorAction SilentlyContinue | Select-String '^MOSAIK_URL ' | Select-Object -Last 1
        if ($ligne) { return $ligne.Line.Substring(11).Trim() }
    }
    Alerte "Mosaïk ne répond pas. Journal : $JOURNAL"
    return $null
}

function Find-Navigateur($cle) {
    if (-not $cle) { return $null }
    $dossier = "${cle}:\Navigateur"
    if (-not (Test-Path -LiteralPath $dossier)) { return $null }
    foreach ($nom in $NAVIGATEURS) {
        $f = Get-ChildItem -LiteralPath $dossier -Filter $nom -Recurse -File -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($f) { return $f.FullName }
    }
    return $null
}

function Open-Interface($url, $cle) {
    if (-not $url) { Alerte "Mosaïk n'est pas démarré."; return }
    $nav = Find-Navigateur $cle
    if ($nav) {
        Start-Process -FilePath $nav -ArgumentList ('"' + $url + '"') | Out-Null
        Write-Host "  Interface ouverte dans $nav"
    } else {
        Alerte "Aucun navigateur portable sur la clé (dossier \Navigateur)."
        Write-Host "  Utilisez le mode texte (choix 2), ou ajoutez un navigateur portable : voir docs/SECOURS.md."
        Write-Host "  Adresse de l'interface : $url"
    }
}

function Start-ModeTexte($cle, $disqueCle) {
    Show-Disques $disqueCle
    $n = Read-Host "  Numéro du disque à récupérer (Entrée = annuler)"
    if ($n -notmatch '^\d+$') { return }
    $defaut = if ($cle) { "${cle}:\Mosaik-recuperation" } else { "" }
    $sortie = Read-Host "  Dossier de destination, sur la clé ou un disque USB [$defaut]"
    if (-not $sortie) { $sortie = $defaut }
    if (-not $sortie) { Alerte "aucune destination."; return }
    $lettre = $sortie.Substring(0, 1)
    if ((Get-NumeroDisque $lettre) -eq [int]$n) { Alerte "refusé : la destination est sur le disque à récupérer."; return }
    $dossier = Join-Path $DONNEES "texte"
    New-Item -ItemType Directory -Force -Path $dossier | Out-Null
    $journal = Join-Path $dossier "Mosaik\mosaik.log"
    $avant = $env:LOCALAPPDATA
    $env:LOCALAPPDATA = $dossier             # journal séparé de celui du serveur
    $p = Start-Process -FilePath $EXE -PassThru -ArgumentList ('--cli \\.\PhysicalDrive' + $n + ' --sans-root --sortie "' + $sortie + '"')
    $env:LOCALAPPDATA = $avant
    Write-Host "  Récupération en cours, patientez…"
    $vu = 0
    while (-not $p.HasExited) {
        Start-Sleep -Seconds 3
        $l = @(Get-Content -LiteralPath $journal -ErrorAction SilentlyContinue)
        if ($l.Count -gt $vu) { $l[$vu..($l.Count - 1)] | ForEach-Object { Write-Host "    $_" }; $vu = $l.Count }
    }
    Get-Content -LiteralPath $journal -Tail 5 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "    $_" }
    Write-Host "  Terminé. Fichiers dans : $sortie"
}

function Show-Disques($disqueCle) {
    Titre "Disques"
    foreach ($d in Get-Disques) {
        $etat = if ($d.LectureSeule -eq $true) { "lecture seule" } elseif ($d.LectureSeule -eq $false) { "modifiable" } else { "?" }
        $role = if ($null -ne $disqueCle -and $d.Numero -eq $disqueCle) { "  <- clé de secours" } else { "" }
        Write-Host ("    {0,2}  {1,-6} {2,8:N1} Gio  {3,-14} {4}{5}" -f $d.Numero, $d.Bus, ($d.Taille / 1GB), $etat, $d.Nom, $role)
    }
}

# Seule voie pour rendre un disque interne modifiable : demande explicite + phrase exacte.
function Unlock-PourEffacement($disqueCle) {
    Show-Disques $disqueCle
    Alerte "Déverrouiller un disque permet de l'EFFACER avec Mosaïk. Ne le faites que pour un effacement voulu."
    $n = Read-Host "  Numéro du disque à déverrouiller (Entrée = annuler)"
    if ($n -notmatch '^\d+$') { return }
    if ($null -ne $disqueCle -and [int]$n -eq $disqueCle) { Alerte "refusé : c'est la clé de secours."; return }
    if (-not (Get-Disques | Where-Object { $_.Numero -eq [int]$n })) { Alerte "disque $n introuvable."; return }
    $phrase = "DEVERROUILLER DISQUE $n"
    $r = Read-Host "  Pour confirmer, tapez exactement : $phrase"
    if ($r -cne $phrase) { Alerte "phrase incorrecte : rien n'a été modifié."; return }
    Invoke-Diskpart @("select disk $n", "attributes disk clear readonly") | Out-Null
    Write-Host "  Disque $n déverrouillé. Mosaïk demandera encore sa propre confirmation avant d'effacer." -ForegroundColor Yellow
}

# --- Réparer un Windows qui ne démarre plus -------------------------------------------
# Mosaik.exe (sans console) analyse puis répare ; il écrit son compte rendu dans un journal affiché ici.
# Le disque de Windows n'est déverrouillé (puis reverrouillé) que par Mosaïk, après la phrase exacte.
function Repair-Windows {
    Titre "Réparer un Windows qui ne démarre plus"
    Alerte "Si le disque est abîmé (bruits, lenteurs), sauvez d'abord vos fichiers (choix 2)."
    $j = Join-Path $DONNEES "demarrage.log"
    Remove-Item -LiteralPath $j -ErrorAction SilentlyContinue
    Start-Process -FilePath $EXE -Wait -WindowStyle Hidden -ArgumentList ('demarrage --analyser --journal "' + $j + '"') | Out-Null
    Get-Content -LiteralPath $j -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "  $_" }
    $phrase = "REPARER WINDOWS"
    Write-Host "  Réparations : chkdsk, mise à jour bloquée annulée (DISM), démarrage recréé (bcdboot), fichiers système (sfc)."
    Write-Host "  Comptez 15 à 60 minutes. Ne coupez pas le courant."
    $r = Read-Host "  Pour lancer, tapez exactement : $phrase (Entrée = annuler)"
    if ($r -cne $phrase) { Alerte "annulé : rien n'a été écrit."; return }
    Remove-Item -LiteralPath $j -ErrorAction SilentlyContinue
    Write-Host "  Réparation en cours, patientez…"
    Start-Process -FilePath $EXE -Wait -WindowStyle Hidden -ArgumentList ('demarrage --confirmer "' + $phrase + '" --journal "' + $j + '"') | Out-Null
    Get-Content -LiteralPath $j -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "  $_" }
    Write-Host "  Ensuite : choix 6 (Redémarrer), retirez la clé. Laissez Windows terminer s'il vérifie le disque."
}

# --- Démarrage ------------------------------------------------------------------------
Clear-Host
Write-Host "  Mosaïk — clé de secours (Pixel's ASBL)" -ForegroundColor Cyan
$cle = Find-Cle
$disqueCle = Get-NumeroDisque $cle
if ($cle) { Write-Host "  Clé de secours : ${cle}:" } else { Alerte "clé de secours non trouvée (démarrage depuis un CD ou une image ?)" }
Lock-DisquesInternes $disqueCle
$url = Start-Mosaik $cle
Open-Interface $url $cle

while ($true) {
    Titre "Menu"
    Write-Host "    1  Ouvrir l'interface (navigateur portable de la clé)"
    Write-Host "    2  Mode texte : récupérer sans navigateur"
    Write-Host "    3  Afficher les disques"
    Write-Host "    4  Déverrouiller un disque interne pour l'effacer"
    Write-Host "    5  Invite de commandes"
    Write-Host "    6  Redémarrer"
    Write-Host "    7  Éteindre"
    Write-Host "    8  Réparer un Windows qui ne démarre plus"
    switch (Read-Host "  Votre choix") {
        "1" { Open-Interface $url $cle }
        "2" { Start-ModeTexte $cle $disqueCle }
        "3" { Show-Disques $disqueCle }
        "4" { Unlock-PourEffacement $disqueCle }
        "5" { Start-Process -FilePath "$env:SystemRoot\System32\cmd.exe" | Out-Null }
        "6" { & wpeutil.exe reboot }
        "7" { & wpeutil.exe shutdown }
        "8" { Repair-Windows }
        default { }
    }
}
