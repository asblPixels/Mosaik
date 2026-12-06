# Mosaïk — création d'une clé USB de secours Windows PE (Windows 10/11).
#
# À lancer sur un PC Windows, dans PowerShell ouvert « en tant qu'administrateur », avec :
#   - le Windows ADK (outils de déploiement) et le module complémentaire Windows PE ;
#   - Mosaïk installé (Mosaik-Setup.exe), par défaut dans C:\Program Files\Mosaik.
#
#   powershell -ExecutionPolicy Bypass -File scripts\creer-cle-secours.ps1 -Lecteur F
#   powershell -ExecutionPolicy Bypass -File scripts\creer-cle-secours.ps1 -Iso C:\Mosaik-secours.iso
#   powershell -ExecutionPolicy Bypass -File scripts\creer-cle-secours.ps1 -Lecteur F -Simulation
#
# ATTENTION : avec -Lecteur, TOUT le contenu de la clé est effacé (MakeWinPEMedia /UFD).
# Pas à pas : docs/SECOURS.md
[CmdletBinding(DefaultParameterSetName = "Cle")]
param(
    [Parameter(ParameterSetName = "Cle", Mandatory = $true)]
    [ValidatePattern('^[A-Za-z]:?$')]
    [string]$Lecteur,

    [Parameter(ParameterSetName = "Iso", Mandatory = $true)]
    [string]$Iso,

    # Dossier de Mosaïk installé (celui qui contient Mosaik.exe)
    [string]$DossierMosaik = (Join-Path $env:ProgramFiles "Mosaik"),

    # Navigateur portable fourni par vous (dossier entier), copié tel quel sur la clé dans \Navigateur.
    # Rien n'est téléchargé : sans ce paramètre, la clé n'embarque aucun navigateur.
    [string]$Navigateur,

    # Disposition du clavier dans Windows PE (par défaut : français de Belgique)
    [string]$Clavier = "080c:0000080c",

    [string]$Travail = (Join-Path $env:TEMP "Mosaik-WinPE"),
    [switch]$AutoriserGrand,
    [switch]$Simulation
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2

$LIEN_ADK  = "https://learn.microsoft.com/fr-fr/windows-hardware/get-started/adk-install"
$LIEN_DOC  = "https://learn.microsoft.com/fr-fr/windows-hardware/manufacture/desktop/winpe-create-usb-bootable-drive"
$GIO       = [int64]1024 * 1024 * 1024
$MAX_CLE   = 512 * $GIO              # au-delà : probablement pas une clé, refusé sauf -AutoriserGrand
$MIN_CLE   = 1 * $GIO
$ICI       = Split-Path -Parent $PSCommandPath
$RACINE    = Split-Path -Parent $ICI
$WINPE_SRC = Join-Path $RACINE "packaging\winpe"
$MARQUEUR  = "mosaik-secours.id"

function Dire($m)   { Write-Host "> $m" -ForegroundColor Cyan }
function Alerte($m) { Write-Host "! $m" -ForegroundColor Yellow }
function Stop-Erreur($m) { Write-Host "ERREUR : $m" -ForegroundColor Red; exit 1 }

# Exécute un programme sans shell (arguments passés tels quels) ; en simulation, l'affiche seulement.
function Lancer([string]$exe, [string]$arguments) {
    if ($Simulation) { Write-Host "[simulation] $exe $arguments"; return }
    $p = Start-Process -FilePath $exe -ArgumentList $arguments -NoNewWindow -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "$exe a échoué (code $($p.ExitCode)) : $arguments" }
}

# Commande des outils de déploiement (copype, MakeWinPEMedia) : leur environnement vient de DandISetEnv.bat.
function Lancer-Adk([string]$commande) {
    Lancer "$env:ComSpec" ('/s /c ""' + $script:SetEnv + '" && ' + $commande + '"')
}

# --- 1. Droits administrateur ------------------------------------------------------
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin -and -not $Simulation) {
    Stop-Erreur "ouvrez PowerShell « en tant qu'administrateur » (clic droit), puis relancez. Ou essayez d'abord avec -Simulation."
}

# --- 2. Windows ADK et module Windows PE -------------------------------------------
$kits = $null
foreach ($cle in @("HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows Kits\Installed Roots",
                   "HKLM:\SOFTWARE\Microsoft\Windows Kits\Installed Roots")) {
    try { $kits = (Get-ItemProperty -Path $cle -Name KitsRoot10 -ErrorAction Stop).KitsRoot10; break } catch { }
}
if (-not $kits) { $kits = Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\" }
$adk          = Join-Path $kits "Assessment and Deployment Kit"
$script:SetEnv = Join-Path $adk "Deployment Tools\DandISetEnv.bat"
$winpeRoot    = Join-Path $adk "Windows Preinstallation Environment"
$copype       = Join-Path $winpeRoot "copype.cmd"
$ocs          = Join-Path $winpeRoot "amd64\WinPE_OCs"
$dism         = Join-Path $adk "Deployment Tools\amd64\DISM\dism.exe"
if (-not (Test-Path $dism)) { $dism = Join-Path $env:SystemRoot "System32\dism.exe" }

$manque = @()
if (-not (Test-Path $script:SetEnv)) { $manque += "Windows ADK (cochez « Outils de déploiement » à l'installation)" }
if (-not (Test-Path $copype) -or -not (Test-Path (Join-Path $winpeRoot "amd64\en-us\winpe.wim"))) {
    $manque += "module complémentaire Windows PE pour l'ADK (même version que l'ADK)"
}
if ($manque.Count -gt 0) {
    Write-Host ""
    Write-Host "Il manque : $($manque -join ' ; ')." -ForegroundColor Red
    Write-Host "Téléchargez-les sur le site officiel de Microsoft (gratuit) :"
    Write-Host "  Windows ADK et module Windows PE : $LIEN_ADK"
    Write-Host "  Documentation Windows PE sur clé USB : $LIEN_DOC"
    Write-Host "Installez d'abord l'ADK, puis le module Windows PE, et relancez ce script."
    exit 1
}
Dire "Windows ADK trouvé : $adk"

# --- 3. Mosaïk installé et fichiers de la clé --------------------------------------
$exe = Join-Path $DossierMosaik "Mosaik.exe"
if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) {
    Stop-Erreur "Mosaik.exe introuvable dans « $DossierMosaik ». Installez Mosaïk (Mosaik-Setup.exe) ou indiquez -DossierMosaik."
}
foreach ($f in @("startnet.cmd", "secours.ps1")) {
    if (-not (Test-Path -LiteralPath (Join-Path $WINPE_SRC $f))) { Stop-Erreur "fichier manquant : packaging\winpe\$f (dépôt incomplet)" }
}
if ($Navigateur -and -not (Test-Path -LiteralPath $Navigateur -PathType Container)) {
    Stop-Erreur "dossier du navigateur portable introuvable : $Navigateur"
}
if (Test-Path -LiteralPath $Travail) {
    Stop-Erreur "le dossier de travail « $Travail » existe déjà (copype exige un dossier neuf) : supprimez-le ou indiquez -Travail."
}

# --- 4. Contrôle de la cible -------------------------------------------------------
function Get-DisqueDeLecteur([string]$lettre) {
    $part = Get-Partition -DriveLetter $lettre -ErrorAction Stop
    return Get-Disk -Number $part.DiskNumber -ErrorAction Stop
}

function Test-Cible([string]$lettre) {
    try { $d = Get-DisqueDeLecteur $lettre } catch { Stop-Erreur "lecteur ${lettre}: introuvable (la clé est-elle branchée ?)" }
    # Refus du disque système : celui qui porte Windows, le démarrage, ou les fichiers utilisés ici.
    if ($d.IsSystem -or $d.IsBoot) { Stop-Erreur "REFUSÉ : ${lettre}: est sur le disque système (disque $($d.Number))." }
    foreach ($chemin in @($env:SystemDrive, $env:SystemRoot, $DossierMosaik, $Travail, $RACINE, $env:TEMP)) {
        if (-not $chemin) { continue }
        $l = ([IO.Path]::GetPathRoot([IO.Path]::GetFullPath($chemin))).TrimEnd('\').TrimEnd(':')
        if ($l.Length -ne 1) { continue }
        try { $autre = Get-DisqueDeLecteur $l } catch { continue }
        if ($autre.Number -eq $d.Number) { Stop-Erreur "REFUSÉ : ${lettre}: est sur le même disque que « $chemin »." }
    }
    if ($d.BusType -ne "USB") { Stop-Erreur "REFUSÉ : ${lettre}: n'est pas sur le bus USB (type « $($d.BusType) »). Seules les clés USB sont acceptées." }
    if ($d.Size -lt $MIN_CLE) { Stop-Erreur "la clé est trop petite ($([math]::Round($d.Size / $GIO, 1)) Gio ; au moins 1 Gio)." }
    if ($d.Size -gt $MAX_CLE -and -not $AutoriserGrand) {
        Stop-Erreur "le disque fait $([math]::Round($d.Size / $GIO)) Gio : trop grand pour une clé de secours (ajoutez -AutoriserGrand si c'est voulu)."
    }
    if ($d.Size -gt 32 * $GIO) { Alerte "clé de plus de 32 Gio : MakeWinPEMedia formate en FAT32, ce qui peut échouer sur une grande clé." }
    return $d
}

$cible = $null
if ($PSCmdlet.ParameterSetName -eq "Cle") {
    $Lecteur = $Lecteur.Substring(0, 1).ToUpper()
    $cible = Test-Cible $Lecteur
    Write-Host ""
    Write-Host "  Mosaïk    : $DossierMosaik"
    Write-Host "  Clé cible : ${Lecteur}: — disque $($cible.Number), $($cible.FriendlyName), $([math]::Round($cible.Size / $GIO, 1)) Gio, n° de série $($cible.SerialNumber)"
    Write-Host ""
    $phrase = "EFFACER LA CLE ${Lecteur}:"
    if ($Simulation) {
        Dire "MODE SIMULATION : rien ne sera écrit. Phrase qui serait demandée : « $phrase »"
    } else {
        Alerte "TOUT le contenu de la clé ${Lecteur}: sera DÉFINITIVEMENT effacé."
        $reponse = Read-Host "Pour confirmer, tapez exactement : $phrase"
        if ($reponse -cne $phrase) { Stop-Erreur "phrase incorrecte : abandon, rien n'a été modifié." }
    }
} else {
    $Iso = [IO.Path]::GetFullPath($Iso)
    if (Test-Path -LiteralPath $Iso) { Stop-Erreur "le fichier « $Iso » existe déjà : choisissez un autre nom." }
    if ($Simulation) { Dire "MODE SIMULATION : rien ne sera écrit." }
}

# --- 5. Windows PE : copype amd64, composants, Mosaïk ------------------------------
$mount = Join-Path $Travail "mount"
$wim   = Join-Path $Travail "media\sources\boot.wim"
$monte = $false
try {
    Dire "Copie de Windows PE (copype amd64)…"
    Lancer-Adk ('copype amd64 "' + $Travail + '"')

    Dire "Ouverture de l'image boot.wim…"
    Lancer $dism ('/Mount-Image /ImageFile:"' + $wim + '" /Index:1 /MountDir:"' + $mount + '"')
    $monte = $true

    # Ordre imposé par les dépendances : PowerShell exige WMI, NetFx et Scripting.
    # NetFx sert à PowerShell (pas à l'interface : WebView2 ne fonctionne pas sous Windows PE).
    $composants = @("WinPE-WMI", "WinPE-NetFx", "WinPE-Scripting", "WinPE-PowerShell", "WinPE-StorageWMI")
    foreach ($c in $composants) {
        Dire "Ajout du composant $c…"
        Lancer $dism ('/Image:"' + $mount + '" /Add-Package /PackagePath:"' + (Join-Path $ocs "$c.cab") + '"')
        Lancer $dism ('/Image:"' + $mount + '" /Add-Package /PackagePath:"' + (Join-Path $ocs "en-us\${c}_en-us.cab") + '"')
    }
    # Mosaik.exe (un seul fichier) se décompresse au lancement dans le dossier temporaire, en mémoire.
    Lancer $dism ('/Image:"' + $mount + '" /Set-ScratchSpace:512')
    Lancer $dism ('/Image:"' + $mount + '" /Set-InputLocale:' + $Clavier)

    Dire "Copie de Mosaïk et du démarrage automatique…"
    $dest = Join-Path $mount "Mosaik"
    if ($Simulation) {
        Write-Host "[simulation] copie de « $DossierMosaik » vers X:\Mosaik, startnet.cmd et secours.ps1"
    } else {
        Copy-Item -LiteralPath $DossierMosaik -Destination $dest -Recurse -Force
        Copy-Item -LiteralPath (Join-Path $WINPE_SRC "secours.ps1") -Destination (Join-Path $dest "secours.ps1") -Force
        Copy-Item -LiteralPath (Join-Path $WINPE_SRC "startnet.cmd") -Destination (Join-Path $mount "Windows\System32\startnet.cmd") -Force
    }

    Dire "Fermeture de l'image (enregistrement)…"
    Lancer $dism ('/Unmount-Image /MountDir:"' + $mount + '" /Commit')
    $monte = $false
} catch {
    if ($monte -and -not $Simulation) {
        Alerte "Abandon : l'image est refermée sans enregistrer."
        Start-Process -FilePath $dism -ArgumentList ('/Unmount-Image /MountDir:"' + $mount + '" /Discard') -NoNewWindow -Wait | Out-Null
    }
    Stop-Erreur $_.Exception.Message
}

# Marqueur : permet au démarrage de reconnaître la clé (jamais verrouillée, destination par défaut).
if (-not $Simulation) {
    Set-Content -LiteralPath (Join-Path $Travail "media\$MARQUEUR") -Value "Mosaik - cle de secours" -Encoding ASCII
    if ($Navigateur) {
        Dire "Copie du navigateur portable fourni…"
        Copy-Item -LiteralPath $Navigateur -Destination (Join-Path $Travail "media\Navigateur") -Recurse -Force
    }
}

# --- 6. Écriture -------------------------------------------------------------------
if ($PSCmdlet.ParameterSetName -eq "Cle") {
    if (-not $Simulation) {
        # La clé peut avoir été changée pendant la préparation : nouveau contrôle complet.
        $encore = Test-Cible $Lecteur
        if ($encore.Number -ne $cible.Number -or $encore.SerialNumber -ne $cible.SerialNumber -or $encore.Size -ne $cible.Size) {
            Stop-Erreur "la clé ${Lecteur}: a changé depuis la confirmation : abandon, rien n'a été écrit."
        }
    }
    Dire "Écriture de la clé (MakeWinPEMedia /UFD, plusieurs minutes)…"
    Lancer-Adk ('MakeWinPEMedia /UFD /F "' + $Travail + '" ' + $Lecteur + ':')
    if (-not $Simulation -and -not (Test-Path -LiteralPath "${Lecteur}:\$MARQUEUR")) {
        Stop-Erreur "la clé ne contient pas les fichiers attendus : écriture défectueuse (clé abîmée ?)."
    }
} else {
    Dire "Création de l'image ISO (MakeWinPEMedia /ISO)…"
    Lancer-Adk ('MakeWinPEMedia /ISO "' + $Travail + '" "' + $Iso + '"')
}

if (-not $Simulation) { Remove-Item -LiteralPath $Travail -Recurse -Force -ErrorAction SilentlyContinue }
Write-Host ""
Dire "Terminé."
Write-Host "  Démarrez l'ordinateur en panne sur la clé (menu de démarrage : F12, F9, Échap ou F2)."
Write-Host "  Mosaïk se lance tout seul, disques internes en lecture seule. Détails : docs/SECOURS.md"
