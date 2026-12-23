#define MyAppName "رقمنة الكتب العربية"
#define MyAppInternal "ArabicBookStudio"
#define MyAppVersion "2.1"
#define MyAppExeName "ArabicBookStudio.exe"

[Setup]
AppId={{8A4C9E21-5B7F-4D32-9C18-7F2E61B0A4D9}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=Arabic Book Studio
DefaultDirName={autopf}\{#MyAppInternal}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=C:\Users\Mmq89\OneDrive\Desktop\BookApp\installer_output
OutputBaseFilename=Setup_ArabicBookStudio_v2.1
SetupIconFile=C:\Users\Mmq89\OneDrive\Desktop\BookApp\app_icon.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "arabic"; MessagesFile: "compiler:Languages\Arabic.isl"

[Tasks]
Name: "desktopicon"; Description: "إنشاء أيقونة للبرنامج على سطح المكتب"; GroupDescription: "الاختصارات:"

[Files]
Source: "C:\Users\Mmq89\OneDrive\Desktop\BookApp\dist\ArabicBookStudio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "تشغيل البرنامج الآن"; Flags: nowait postinstall skipifsilent
