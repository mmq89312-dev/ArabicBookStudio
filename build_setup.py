import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent
ENTRY_SCRIPT = ROOT / "heritage_book_converter.py"
APP_INTERNAL_NAME = "ArabicBookStudio"
APP_DISPLAY_NAME = "رقمنة الكتب العربية"
def _read_app_version() -> str:
    import re
    p = ROOT / "app_updater.py"
    if p.is_file():
        m = re.search(r'CURRENT_VERSION\s*=\s*["\']([^"\']+)["\']', p.read_text(encoding="utf-8"))
        if m:
            return m.group(1).strip()
    return "2.1"

APP_VERSION = _read_app_version()
ICON_PATH = ROOT / "app_icon.ico"
DIST_APP_DIR = ROOT / "dist" / APP_INTERNAL_NAME
INSTALLER_OUT_DIR = ROOT / "installer_output"
ISS_PATH = ROOT / "setup_script.iss"


def create_default_icon(path: Path) -> None:
    """إنشاء أيقونة عصرية باللون الزمردي والذهبي إذا لم توجد أيقونة مخصصة."""
    if path.is_file():
        print(f"استخدام الأيقونة الموجودة: {path.name}")
        return

    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # خلفية زمردية بزوايا دائرية وإطار ذهبي
    draw.rounded_rectangle([12, 12, 244, 244], radius=48, fill="#0F2922", outline="#C29553", width=8)
    draw.rounded_rectangle([24, 24, 232, 232], radius=38, outline="#285E4E", width=3)

    # رسم كتاب مفتوح أنيق في المنتصف
    # الصفحة اليمنى واليسرى
    draw.rounded_rectangle([48, 72, 126, 186], radius=12, fill="#FAF6EE", outline="#C29553", width=4)
    draw.rounded_rectangle([130, 72, 208, 186], radius=12, fill="#F3ECE0", outline="#C29553", width=4)
    # كعب الكتاب الذهبي
    draw.rectangle([124, 68, 132, 190], fill="#C29553")

    # سطور نص رمزية داخل الصفحتين
    for y in (96, 116, 136, 156):
        draw.line([(64, y), (110, y)], fill="#1D5E4C", width=5)
        draw.line([(146, y), (192, y)], fill="#1D5E4C", width=5)

    # قاعدة ذهبية أسفل الكتاب
    draw.rounded_rectangle([78, 198, 178, 208], radius=5, fill="#C29553")

    img.save(
        path,
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
    )
    print(f"تم توليد أيقونة البرنامج: {path.name}")


def build_exe() -> None:
    assert ENTRY_SCRIPT.is_file(), f"الملف الرئيسي غير موجود: {ENTRY_SCRIPT}"

    # تنظيف مخلفات البناء السابقة فقط
    for folder in (ROOT / "build", DIST_APP_DIR):
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        f"--name={APP_INTERNAL_NAME}",
        f"--icon={ICON_PATH}",
        f"--add-data={ICON_PATH};.",
    ]

    # تضمين أي ملفات خطوط أو مجلدات موارد (دون تضمين ملفات JSON أو الإعدادات الشخصية)
    for asset_dir in ("fonts", "assets", "icons"):
        d = ROOT / asset_dir
        if d.is_dir():
            cmd.append(f"--add-data={d};{asset_dir}")
    for ext in ("*.ttf", "*.otf"):
        for f in ROOT.glob(ext):
            cmd.append(f"--add-data={f};.")

    # تضمين وحدات المشروع المحلية
    for local_mod in ("book_engine", "pending_books_store", "ui_modern_theme", "app_updater"):
        if (ROOT / f"{local_mod}.py").is_file():
            cmd.append(f"--hidden-import={local_mod}")

    # جمع المكتبات التي تحتوي بيانات أو إضافات مخفية (فقط المثبّتة فعلياً)
    collect_pkgs = [
        "certifi",
        "arabic_reshaper",
        "bidi",
        "ebooklib",
        "pymupdf",
        "fitz",
        "PIL",
        "lxml",
        "google.genai",
        "google.generativeai",
    ]
    for pkg in collect_pkgs:
        try:
            if importlib.util.find_spec(pkg) is not None:
                cmd.append(f"--collect-all={pkg}")
        except Exception:
            pass

    cmd.append(str(ENTRY_SCRIPT))
    print("جارٍ بناء النسخة التنفيذية عبر PyInstaller (قد يستغرق دقيقة إلى دقيقتين)...")
    res = subprocess.run(cmd, cwd=str(ROOT))
    if res.returncode != 0:
        raise RuntimeError("فشل بناء ملف التشغيل عبر PyInstaller.")
    print(f"اكتمل بناء التطبيق في: {DIST_APP_DIR}")


def find_iscc() -> Path | None:
    which_iscc = shutil.which("ISCC") or shutil.which("iscc")
    if which_iscc:
        return Path(which_iscc)
    candidates = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / r"Inno Setup 6\ISCC.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / r"Inno Setup 6\ISCC.exe",
        Path.home() / r"AppData\Local\Programs\Inno Setup 6\ISCC.exe",
    ]
    return next((p for p in candidates if p.is_file()), None)


def generate_iss(iscc_path: Path | None) -> None:
    INSTALLER_OUT_DIR.mkdir(parents=True, exist_ok=True)

    # التحقق من توفر ملف اللغة العربية داخل Inno Setup وإلا استخدام الافتراضي
    lang_line = 'Name: "english"; MessagesFile: "compiler:Default.isl"'
    if iscc_path:
        ar_isl = iscc_path.parent / "Languages" / "Arabic.isl"
        if ar_isl.is_file():
            lang_line = 'Name: "arabic"; MessagesFile: "compiler:Languages\\Arabic.isl"'

    iss_content = f"""#define MyAppName "{APP_DISPLAY_NAME}"
#define MyAppInternal "{APP_INTERNAL_NAME}"
#define MyAppVersion "{APP_VERSION}"
#define MyAppExeName "{APP_INTERNAL_NAME}.exe"

[Setup]
AppId={{{{8A4C9E21-5B7F-4D32-9C18-7F2E61B0A4D9}}}}
AppName={{#MyAppName}}
AppVersion={{#MyAppVersion}}
AppPublisher=Arabic Book Studio
DefaultDirName={{autopf}}\\{{#MyAppInternal}}
DefaultGroupName={{#MyAppName}}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir={INSTALLER_OUT_DIR}
OutputBaseFilename=Setup_{APP_INTERNAL_NAME}_v{APP_VERSION}
SetupIconFile={ICON_PATH}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={{app}}\\{{#MyAppExeName}}

[Languages]
{lang_line}

[Tasks]
Name: "desktopicon"; Description: "إنشاء أيقونة للبرنامج على سطح المكتب"; GroupDescription: "الاختصارات:"

[Files]
Source: "{DIST_APP_DIR}\\*"; DestDir: "{{app}}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{{autoprograms}}\\{{#MyAppName}}"; Filename: "{{app}}\\{{#MyAppExeName}}"; IconFilename: "{{app}}\\{{#MyAppExeName}}"
Name: "{{autodesktop}}\\{{#MyAppName}}"; Filename: "{{app}}\\{{#MyAppExeName}}"; IconFilename: "{{app}}\\{{#MyAppExeName}}"; Tasks: desktopicon

[Run]
Filename: "{{app}}\\{{#MyAppExeName}}"; Description: "تشغيل البرنامج الآن"; Flags: nowait postinstall skipifsilent
"""
    # الحفظ بـ UTF-8 مع BOM ضروري لظهور العربية بشكل سليم في Inno Setup
    ISS_PATH.write_text(iss_content, encoding="utf-8-sig")
    print(f"تم إنشاء ملف إعداد المُثبّت: {ISS_PATH.name}")


def compile_installer(iscc_path: Path | None) -> None:
    if not iscc_path:
        print("\nتنبيه: لم يتم العثور على Inno Setup على جهازك.")
        print("ثبّته عبر الأمر: winget install -e --id JRSoftware.InnoSetup")
        print("ثم أعد تشغيل: python build_setup.py")
        return

    print("جارٍ إنشاء ملف التثبيت النهائي عبر Inno Setup...")
    res = subprocess.run([str(iscc_path), str(ISS_PATH)], cwd=str(ROOT))
    if res.returncode != 0:
        raise RuntimeError("فشل إنشاء ملف Setup عبر Inno Setup.")
    out_exe = INSTALLER_OUT_DIR / f"Setup_{APP_INTERNAL_NAME}_v{APP_VERSION}.exe"
    print("\n==========================================")
    print("اكتمل إنشاء ملف التثبيت بنجاح!")
    print(f"المسار: {out_exe}")
    print("==========================================")


if __name__ == "__main__":
    create_default_icon(ICON_PATH)
    build_exe()
    iscc = find_iscc()
    generate_iss(iscc)
    compile_installer(iscc)