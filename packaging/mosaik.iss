; Mosaïk — installeur Windows (Inno Setup 6)
; Construit par .github/workflows/release.yml :
;   ISCC.exe /DMyAppVersion=7.0.1 packaging\mosaik.iss   ->  dist\Mosaik-Setup.exe
; Fichier enregistré en UTF-8 avec BOM (obligatoire pour les accents sous Inno Setup 6).
; L'installeur n'est PAS signé : Windows SmartScreen peut demander « Exécuter quand même ».

#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#define MyAppName "Mosaik"
#define MyAppPublisher "Pixel's ASBL"
#define MyAppURL "https://github.com/asblPixels/Mosaik"
#define MyAppExe "Mosaik.exe"

[Setup]
; GUID fixe : permet les mises à jour par-dessus et un désinstalleur unique.
AppId={{6D0A5C32-8F6B-4D8E-9C0B-3A7E5B1F2C94}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
; Mosaik.exe demande déjà les droits administrateur (lecture des disques) : l'installeur aussi.
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=Mosaik-Setup
SetupIconFile=..\assets\mosaik.ico
UninstallDisplayIcon={app}\{#MyAppExe}
UninstallDisplayName={#MyAppName} {#MyAppVersion}
LicenseFile=..\LICENSE
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\{#MyAppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; Comment: "Récupération de fichiers"
Name: "{group}\Désinstaller {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; Tasks: desktopicon; Comment: "Récupération de fichiers"

[Run]
; shellexec : Mosaïk demande les droits administrateur ; sans ce drapeau, le lancement en fin d'installation échoue (erreur 740).
Filename: "{app}\{#MyAppExe}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent shellexec

[UninstallDelete]
; Le journal et les réglages de l'utilisateur (%LOCALAPPDATA%\Mosaik) sont volontairement conservés.
Type: filesandordirs; Name: "{app}"
