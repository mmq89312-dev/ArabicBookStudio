import ast
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENTRY_SCRIPT = ROOT / "heritage_book_converter.py"
APP_INTERNAL_NAME = "ArabicBookStudio"
APP_DISPLAY_NAME = "رقمنة الكتب العربية"
ICON_PATH = ROOT / "app_icon.ico"
STAGE_DIR = ROOT / "dist_signed" / APP_INTERNAL_NAME
STAGE_PY = STAGE_DIR / "python"
STAGE_APP = STAGE_DIR / "app"
INSTALLER_OUT_DIR = ROOT / "installer_output"
ISS_PATH = ROOT / "setup_signed.iss"

EXPLICIT_LOCAL_MODS = (
    "book_engine",
    "pending_books_store",
    "ui_modern_theme",
    "app_updater",
)
EXCLUDED_SCRIPT_PREFIXES = ("patch_", "fix_", "ensure_", "build_setup")
SKIP_LIB_TOP = {
    "test",
    "tests",
    "idlelib",
    "turtledemo",
    "ensurepip",
    "venv",
    "site-packages",
    "__pycache__",
}
SKIP_SITE_PREFIXES = (
    "pyinstaller",
    "altgraph",
    "pefile",
    "pywin32_ctypes",
    "pip",
    "setuptools",
    "wheel",
    "pytest",
    "_pytest",
    "mypy",
    "ruff",
    "black",
)


def read_app_version() -> str:
    updater = ROOT / "app_updater.py"
    if updater.is_file():
        m = re.search(
            r'CURRENT_VERSION\s*=\s*["\']([^"\']+)["\']',
            updater.read_text(encoding="utf-8"),
        )
        if m:
            return m.group(1).strip()
    return "2.1"


APP_VERSION = read_app_version()


def ensure_icon(path: Path) -> None:
    if path.is_file():
        return
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([12, 12, 244, 244], radius=48, fill="#0F2922", outline="#C29553", width=8)
    draw.rounded_rectangle([48, 72, 126, 186], radius=12, fill="#FAF6EE", outline="#C29553", width=4)
    draw.rounded_rectangle([130, 72, 208, 186], radius=12, fill="#F3ECE0", outline="#C29553", width=4)
    draw.rectangle([124, 68, 132, 190], fill="#C29553")
    for y in (96, 116, 136, 156):
        draw.line([(64, y), (110, y)], fill="#1D5E4C", width=5)
        draw.line([(146, y), (192, y)], fill="#1D5E4C", width=5)
    img.save(path, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])


def _is_skipped_site_entry(name: str) -> bool:
    nl = name.lower()
    if nl == "__pycache__":
        return True
    for p in SKIP_SITE_PREFIXES:
        if nl == p or nl.startswith(p + "-") or nl.startswith(p + "_") or nl.startswith(p + "."):
            return True
    return False


def _collect_local_items(entry: Path) -> tuple[list[Path], list[Path]]:
    """اكتشاف جميع ملفات ومجلدات بايثون المحلية المستوردة دون نسخ أي ملفات إعدادات أو كاش."""
    py_files: list[Path] = []
    pkg_dirs: list[Path] = []
    visited_files: set[Path] = set()
    visited_dirs: set[Path] = set()
    queue: list[Path] = [entry]

    for mod in EXPLICIT_LOCAL_MODS:
        cand = ROOT / f"{mod}.py"
        if cand.is_file():
            queue.append(cand)

    while queue:
        cur = queue.pop(0).resolve()
        if cur in visited_files or not cur.is_file():
            continue
        if cur.name.startswith(EXCLUDED_SCRIPT_PREFIXES):
            continue
        visited_files.add(cur)
        py_files.append(cur)

        try:
            tree = ast.parse(cur.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"تنبيه أثناء قراءة {cur.name}: {exc}")
            continue

        imported_roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported_roots.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported_roots.add(node.module.split(".")[0])

        for root_name in imported_roots:
            if root_name.startswith(EXCLUDED_SCRIPT_PREFIXES):
                continue
            cand_py = ROOT / f"{root_name}.py"
            cand_pkg = ROOT / root_name
            if cand_py.is_file() and cand_py.resolve() not in visited_files:
                queue.append(cand_py)
            elif (
                cand_pkg.is_dir()
                and (cand_pkg / "__init__.py").is_file()
                and cand_pkg.resolve() not in visited_dirs
            ):
                visited_dirs.add(cand_pkg.resolve())
                pkg_dirs.append(cand_pkg)

    return sorted(py_files, key=lambda p: p.name), sorted(pkg_dirs, key=lambda p: p.name)


def stage_app_files() -> None:
    if STAGE_DIR.exists():
        shutil.rmtree(STAGE_DIR, ignore_errors=True)
    STAGE_APP.mkdir(parents=True, exist_ok=True)
    STAGE_PY.mkdir(parents=True, exist_ok=True)

    py_files, pkg_dirs = _collect_local_items(ENTRY_SCRIPT)
    print("الملفات البرمجية المضمّنة:", ", ".join(p.name for p in py_files))
    for f in py_files:
        shutil.copy2(f, STAGE_APP / f.name)

    for d in pkg_dirs:
        shutil.copytree(
            d,
            STAGE_APP / d.name,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )

    ensure_icon(ICON_PATH)
    shutil.copy2(ICON_PATH, STAGE_APP / ICON_PATH.name)

    for asset_dir in ("fonts", "assets", "icons"):
        src = ROOT / asset_dir
        if src.is_dir():
            shutil.copytree(src, STAGE_APP / asset_dir, ignore=shutil.ignore_patterns("__pycache__"))

    for ext in ("*.ttf", "*.otf"):
        for f in ROOT.glob(ext):
            shutil.copy2(f, STAGE_APP / f.name)


def copy_signed_python() -> None:
    import site

    base = Path(sys.base_prefix).resolve()
    assert (base / "pythonw.exe").is_file(), f"تعذر العثور على pythonw.exe في {base}"
    assert (base / "python.exe").is_file(), f"تعذر العثور على python.exe في {base}"

    print(f"جارٍ نسخ بيئة بايثون الموقّعة من: {base}")
    for f in base.iterdir():
        if f.is_file() and f.suffix.lower() in (".exe", ".dll"):
            if f.name.lower() in ("py.exe", "pyw.exe"):
                continue
            shutil.copy2(f, STAGE_PY / f.name)

    for folder in ("DLLs", "tcl"):
        src = base / folder
        if src.is_dir():
            shutil.copytree(
                src,
                STAGE_PY / folder,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )

    lib_src = (base / "Lib").resolve()

    def _ignore_lib(src_dir: str, names: list[str]) -> set[str]:
        ignored = {n for n in names if n == "__pycache__" or n.endswith(".pyc")}
        if Path(src_dir).resolve() == lib_src:
            ignored.update(n for n in names if n.lower() in SKIP_LIB_TOP)
        return ignored

    shutil.copytree(lib_src, STAGE_PY / "Lib", ignore=_ignore_lib)

    # جمع كل مجلدات site-packages (العامة + الخاصة بالمستخدم)
    site_candidates: list[Path] = [Path(sys.prefix).resolve() / "Lib" / "site-packages"]
    try:
        for sp in site.getsitepackages():
            p = Path(sp).resolve()
            if p.name.lower() == "site-packages":
                site_candidates.append(p)
    except Exception:
        pass
    try:
        usp = site.getusersitepackages()
        if usp:
            site_candidates.append(Path(usp).resolve())
    except Exception:
        pass

    seen_sites: set[Path] = set()
    site_sources: list[Path] = []
    for p in site_candidates:
        if p.is_dir() and p not in seen_sites:
            seen_sites.add(p)
            site_sources.append(p)

    site_dst = STAGE_PY / "Lib" / "site-packages"
    site_dst.mkdir(parents=True, exist_ok=True)
    for site_src in site_sources:
        print(f"جارٍ نسخ المكتبات من: {site_src}")
        for item in site_src.iterdir():
            if _is_skipped_site_entry(item.name):
                continue
            dst_item = site_dst / item.name
            if item.is_dir():
                shutil.copytree(
                    item,
                    dst_item,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
                    dirs_exist_ok=True,
                )
            elif item.is_file():
                shutil.copy2(item, dst_item)


def smoke_test_staged_env() -> None:
    print("جارٍ اختبار بيئة التشغيل المجمّعة قبل إنشاء ملف التثبيت...")
    check_candidates = [
        "fitz",
        "PIL",
        "ebooklib",
        "lxml",
        "requests",
        "httpx",
        "certifi",
        "arabic_reshaper",
        "bidi",
        "google.genai",
        "google.generativeai",
    ]
    host_available = []
    for m in check_candidates:
        try:
            __import__(m)
            host_available.append(m)
        except Exception:
            pass

    code = (
        "import sys, tkinter, py_compile, pathlib\n"
        "root = tkinter.Tk(); root.withdraw(); root.destroy()\n"
        "for f in pathlib.Path('.').glob('*.py'):\n"
        "    py_compile.compile(str(f), doraise=True)\n"
        f"mods = {host_available!r}\n"
        "missing = []\n"
        "for m in mods:\n"
        "    try:\n"
        "        __import__(m)\n"
        "    except Exception as e:\n"
        "        missing.append((m, str(e)))\n"
        "for app_mod in ('book_engine', 'pending_books_store', 'ui_modern_theme', 'app_updater'):\n"
        "    if pathlib.Path(app_mod + '.py').is_file():\n"
        "        try:\n"
        "            __import__(app_mod)\n"
        "        except Exception as e:\n"
        "            missing.append((app_mod, str(e)))\n"
        "print('TKINTER_AND_APP_MODULES_OK', 'CHECKED=', mods, 'MISSING=', missing)\n"
        "if missing:\n"
        "    sys.exit(2)\n"
    )
    res = subprocess.run(
        [str(STAGE_PY / "python.exe"), "-E", "-s", "-c", code],
        cwd=str(STAGE_APP),
        capture_output=True,
        text=True,
    )
    print(res.stdout.strip())
    if res.stderr.strip():
        print(res.stderr.strip())
    if res.returncode != 0:
        raise RuntimeError("فشل اختبار البيئة المجمّعة؛ راجع الأخطاء أعلاه.")


def find_iscc() -> Path | None:
    found = shutil.which("ISCC") or shutil.which("iscc")
    if found:
        return Path(found)
    candidates = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / r"Inno Setup 6\ISCC.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / r"Inno Setup 6\ISCC.exe",
        Path.home() / r"AppData\Local\Programs\Inno Setup 6\ISCC.exe",
    ]
    return next((p for p in candidates if p.is_file()), None)


def build_installer() -> None:
    iscc = find_iscc()
    assert iscc is not None, "لم يُعثر على Inno Setup 6؛ تأكد من تثبيته."
    INSTALLER_OUT_DIR.mkdir(parents=True, exist_ok=True)

    ar_isl = iscc.parent / "Languages" / "Arabic.isl"
    lang_line = (
        'Name: "arabic"; MessagesFile: "compiler:Languages\\Arabic.isl"'
        if ar_isl.is_file()
        else 'Name: "english"; MessagesFile: "compiler:Default.isl"'
    )

    iss_content = f"""#define MyAppName "{APP_DISPLAY_NAME}"
#define MyAppInternal "{APP_INTERNAL_NAME}"
#define MyAppVersion "{APP_VERSION}"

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
OutputBaseFilename=Setup_{APP_INTERNAL_NAME}_v{APP_VERSION}_Signed
SetupIconFile={ICON_PATH}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={{app}}\\app\\app_icon.ico

[Languages]
{lang_line}

[Tasks]
Name: "desktopicon"; Description: "إنشاء أيقونة للبرنامج على سطح المكتب"; GroupDescription: "الاختصارات:"

[InstallDelete]
Type: files; Name: "{{app}}\\ArabicBookStudio.exe"
Type: filesandordirs; Name: "{{app}}\\_internal"

[Files]
Source: "{STAGE_DIR}\\*"; DestDir: "{{app}}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{{autoprograms}}\\{{#MyAppName}}"; Filename: "{{app}}\\python\\pythonw.exe"; Parameters: "-E -s ""{{app}}\\app\\heritage_book_converter.py""\"; WorkingDir: "{{app}}\\app"; IconFilename: "{{app}}\\app\\app_icon.ico"
Name: "{{autodesktop}}\\{{#MyAppName}}"; Filename: "{{app}}\\python\\pythonw.exe"; Parameters: "-E -s ""{{app}}\\app\\heritage_book_converter.py""\"; WorkingDir: "{{app}}\\app"; IconFilename: "{{app}}\\app\\app_icon.ico"; Tasks: desktopicon

[Run]
Filename: "{{app}}\\python\\pythonw.exe"; Parameters: "-E -s ""{{app}}\\app\\heritage_book_converter.py""\"; WorkingDir: "{{app}}\\app"; Description: "تشغيل البرنامج الآن"; Flags: nowait postinstall skipifsilent
"""
    ISS_PATH.write_text(iss_content, encoding="utf-8-sig")
    print("جارٍ إنشاء ملف التثبيت النهائي عبر Inno Setup (قد يستغرق نحو دقيقة)...")
    res = subprocess.run([str(iscc), str(ISS_PATH)], cwd=str(ROOT))
    if res.returncode != 0:
        raise RuntimeError("فشل إنشاء ملف Setup عبر Inno Setup.")
    out_exe = INSTALLER_OUT_DIR / f"Setup_{APP_INTERNAL_NAME}_v{APP_VERSION}_Signed.exe"
    print("\n==========================================")
    print("اكتمل بناء المثبّت بالبايثون الموقّع بنجاح!")
    print(f"المسار: {out_exe}")
    print("==========================================")


if __name__ == "__main__":
    stage_app_files()
    copy_signed_python()
    smoke_test_staged_env()
    build_installer()