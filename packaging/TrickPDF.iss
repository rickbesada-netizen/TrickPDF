; Inno Setup script for the TrickPDF installer.
; Build: ISCC.exe /DAppVersion=2.1.0 packaging\TrickPDF.iss
; Needs dist\TrickPDF\ (PyInstaller --onedir) and build_assets\trickpdf.ico.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6D3F2A9C-4B7E-4E1A-9F2D-8C5B1A7E3D40}
AppName=TrickPDF
AppVersion={#AppVersion}
AppVerName=TrickPDF {#AppVersion}
AppPublisher=TrickPDF
DefaultDirName={autopf}\TrickPDF
DefaultGroupName=TrickPDF
DisableProgramGroupPage=yes
; Installs for the current user without an administrator prompt; an
; administrator can choose to install for everyone.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=TrickPDF-Setup
SetupIconFile=..\build_assets\trickpdf.ico
UninstallDisplayIcon={app}\TrickPDF.exe
UninstallDisplayName=TrickPDF
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
ChangesAssociations=yes
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "openwith"; Description: "Add TrickPDF to ""Open with"" for PDF files"; GroupDescription: "PDF files:"

[Files]
Source: "..\dist\TrickPDF\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\TrickPDF"; Filename: "{app}\TrickPDF.exe"; AppUserModelID: "TrickPDF.TrickPDF"
Name: "{autodesktop}\TrickPDF"; Filename: "{app}\TrickPDF.exe"; AppUserModelID: "TrickPDF.TrickPDF"; Tasks: desktopicon

[Registry]
; Offers TrickPDF in "Open with" for PDFs. It does not take over the default PDF app.
Root: HKA; Subkey: "Software\Classes\TrickPDF.Document"; ValueType: string; ValueName: ""; ValueData: "PDF Document"; Flags: uninsdeletekey; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\TrickPDF.Document\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\TrickPDF.exe,0"; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\TrickPDF.Document\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\TrickPDF.exe"" ""%1"""; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "TrickPDF.Document"; ValueData: ""; Flags: uninsdeletevalue; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\Applications\TrickPDF.exe"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "TrickPDF"; Flags: uninsdeletekey; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\Applications\TrickPDF.exe\SupportedTypes"; ValueType: string; ValueName: ".pdf"; ValueData: ""; Tasks: openwith

[Run]
Filename: "{app}\TrickPDF.exe"; Description: "{cm:LaunchProgram,TrickPDF}"; Flags: nowait postinstall skipifsilent
