#define MyAppName "رقمنة الكتب العربية"
#define MyAppInternal "ArabicBookStudio"
#define MyAppVersion "2.1"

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
OutputBaseFilename=Setup_ArabicBookStudio_v2.1_Signed
SetupIconFile=C:\Users\Mmq89\OneDrive\Desktop\BookApp\app_icon.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\app\app_icon.ico

[Languages]
Name: "arabic"; MessagesFile: "compiler:Languages\Arabic.isl"

[Tasks]
Name: "desktopicon"; Description: "إنشاء أيقونة للبرنامج على سطح المكتب"; GroupDescription: "الاختصارات:"

[InstallDelete]
Type: files; Name: "{app}\ArabicBookStudio.exe"
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "C:\Users\Mmq89\OneDrive\Desktop\BookApp\dist_signed\ArabicBookStudio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: "-E -s ""{app}\app\heritage_book_converter.py"""; WorkingDir: "{app}\app"; IconFilename: "{app}\app\app_icon.ico"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: "-E -s ""{app}\app\heritage_book_converter.py"""; WorkingDir: "{app}\app"; IconFilename: "{app}\app\app_icon.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-E -s ""{app}\app\heritage_book_converter.py"""; WorkingDir: "{app}\app"; Description: "تشغيل البرنامج الآن"; Flags: nowait postinstall skipifsilent
