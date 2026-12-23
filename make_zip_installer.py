import py_compile
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STAGE_DIR = ROOT / "dist_signed" / "ArabicBookStudio"
PKG_DIR = ROOT / "dist_zip_pkg"
OUT_DIR = ROOT / "installer_output"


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

INSTALLER_PY_SRC = r'''import ctypes
from ctypes import wintypes
import os
import shutil
import subprocess
import tempfile
import threading
import traceback
import uuid
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

APP_INTERNAL = "ArabicBookStudio"
APP_DISPLAY = "رقمنة الكتب العربية"
APP_VERSION = "__APP_VERSION__"

PKG_ROOT = Path(__file__).resolve().parent
PAYLOAD_DIR = PKG_ROOT / "payload"
TARGET_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "Programs" / APP_INTERNAL


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid_from_str(s: str) -> GUID:
    u = uuid.UUID(s)
    g = GUID()
    ctypes.memmove(ctypes.byref(g), u.bytes_le, 16)
    return g


def get_known_folder(guid_str: str, fallback: Path) -> Path:
    try:
        shell32 = ctypes.windll.shell32
        ole32 = ctypes.windll.ole32
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(GUID),
            wintypes.DWORD,
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ole32.CoTaskMemFree.restype = None

        fid = _guid_from_str(guid_str)
        ptr = ctypes.c_void_p()
        hr = shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(ptr))
        if hr == 0 and ptr.value:
            try:
                return Path(ctypes.wstring_at(ptr.value))
            finally:
                ole32.CoTaskMemFree(ptr)
    except Exception:
        pass
    return fallback


def _com_call(obj_ptr: ctypes.c_void_p, idx: int, restype, argtypes, *args):
    vtable = ctypes.cast(obj_ptr, ctypes.POINTER(ctypes.c_void_p))[0]
    fn_addr = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))[idx]
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(fn_addr)(obj_ptr, *args)


def create_shortcut(
    lnk_path: Path,
    target: Path,
    arguments: str,
    workdir: Path,
    icon_path: Path,
    description: str,
) -> None:
    """إنشاء اختصار ويندوز (.lnk) عبر Win32 COM مباشرة دون الحاجة لـ PowerShell."""
    ole32 = ctypes.windll.ole32
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(GUID),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None

    hr_init = ole32.CoInitializeEx(None, 2)
    need_uninit = hr_init in (0, 1)
    sl_ptr = ctypes.c_void_p()
    pf_ptr = ctypes.c_void_p()
    try:
        clsid_sl = _guid_from_str("{00021401-0000-0000-C000-000000000046}")
        iid_sl = _guid_from_str("{000214F9-0000-0000-C000-000000000046}")
        iid_pf = _guid_from_str("{0000010B-0000-0000-C000-000000000046}")

        hr = ole32.CoCreateInstance(
            ctypes.byref(clsid_sl), None, 1, ctypes.byref(iid_sl), ctypes.byref(sl_ptr)
        )
        if hr != 0 or not sl_ptr.value:
            raise OSError(f"CoCreateInstance failed: 0x{hr & 0xFFFFFFFF:08X}")

        _com_call(sl_ptr, 20, ctypes.c_long, [ctypes.c_wchar_p], str(target))
        _com_call(sl_ptr, 11, ctypes.c_long, [ctypes.c_wchar_p], str(arguments))
        _com_call(sl_ptr, 9, ctypes.c_long, [ctypes.c_wchar_p], str(workdir))
        if icon_path.is_file():
            _com_call(sl_ptr, 17, ctypes.c_long, [ctypes.c_wchar_p, ctypes.c_int], str(icon_path), 0)
        _com_call(sl_ptr, 7, ctypes.c_long, [ctypes.c_wchar_p], str(description))

        hr = _com_call(
            sl_ptr,
            0,
            ctypes.c_long,
            [ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)],
            ctypes.byref(iid_pf),
            ctypes.byref(pf_ptr),
        )
        if hr != 0 or not pf_ptr.value:
            raise OSError(f"QueryInterface(IPersistFile) failed: 0x{hr & 0xFFFFFFFF:08X}")

        lnk_path.parent.mkdir(parents=True, exist_ok=True)
        hr = _com_call(
            pf_ptr,
            6,
            ctypes.c_long,
            [ctypes.c_wchar_p, wintypes.BOOL],
            str(lnk_path),
            True,
        )
        if hr != 0:
            raise OSError(f"IPersistFile.Save failed: 0x{hr & 0xFFFFFFFF:08X}")
    finally:
        if pf_ptr.value:
            _com_call(pf_ptr, 2, wintypes.ULONG, [])
        if sl_ptr.value:
            _com_call(sl_ptr, 2, wintypes.ULONG, [])
        if need_uninit:
            ole32.CoUninitialize()


def do_install(create_desktop: bool, status_cb) -> Path:
    if not (PAYLOAD_DIR / "python" / "pythonw.exe").is_file():
        raise FileNotFoundError(
            "ملفات البرنامج غير مكتملة. يرجى فك ضغط الملف المضغوط (Extract All) قبل التشغيل."
        )

    TARGET_DIR.mkdir(parents=True, exist_ok=True)

    status_cb("جارٍ تنظيف ملفات الإصدار السابق إن وُجدت...")
    old_exe = TARGET_DIR / f"{APP_INTERNAL}.exe"
    if old_exe.exists():
        old_exe.unlink()
    for old_dir_name in ("_internal", "app", "python"):
        old_d = TARGET_DIR / old_dir_name
        if old_d.exists():
            shutil.rmtree(old_d)

    status_cb("جارٍ نسخ ملفات البرنامج وبيئة التشغيل الموقّعة...")
    shutil.copytree(PAYLOAD_DIR / "python", TARGET_DIR / "python")
    shutil.copytree(PAYLOAD_DIR / "app", TARGET_DIR / "app")

    pyw_exe = TARGET_DIR / "python" / "pythonw.exe"
    app_dir = TARGET_DIR / "app"
    entry_py = app_dir / "heritage_book_converter.py"
    icon_ico = app_dir / "app_icon.ico"
    args_str = f'-E -s "{entry_py}"'

    status_cb("جارٍ إنشاء اختصارات قائمة ابدأ وسطح المكتب...")
    programs_dir = get_known_folder(
        "{A77F5D77-2E2B-44C3-A6A2-ABA601054A51}",
        Path(os.environ.get("APPDATA", str(Path.home() / "AppData/Roaming")))
        / "Microsoft/Windows/Start Menu/Programs",
    )
    create_shortcut(
        programs_dir / f"{APP_DISPLAY}.lnk",
        pyw_exe,
        args_str,
        app_dir,
        icon_ico,
        f"{APP_DISPLAY} - الإصدار {APP_VERSION}",
    )

    if create_desktop:
        desktop_dir = get_known_folder(
            "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
            Path.home() / "Desktop",
        )
        create_shortcut(
            desktop_dir / f"{APP_DISPLAY}.lnk",
            pyw_exe,
            args_str,
            app_dir,
            icon_ico,
            f"{APP_DISPLAY} - الإصدار {APP_VERSION}",
        )

    status_cb("اكتمل التثبيت بنجاح!")
    return pyw_exe


def run_gui() -> None:
    root = tk.Tk()
    root.title(f"تثبيت {APP_DISPLAY} — الإصدار {APP_VERSION}")
    root.configure(bg="#F4F6F5")
    root.resizable(False, False)

    w, h = 500, 310
    sx = (root.winfo_screenwidth() - w) // 2
    sy = (root.winfo_screenheight() - h) // 2
    root.geometry(f"{w}x{h}+{max(40, sx)}+{max(40, sy)}")

    icon_candidate = PAYLOAD_DIR / "app" / "app_icon.ico"
    if icon_candidate.is_file():
        try:
            root.iconbitmap(str(icon_candidate))
        except Exception:
            pass

    header = tk.Frame(root, bg="#0F2922", padx=20, pady=16)
    header.pack(fill="x")
    tk.Label(
        header,
        text=f"تثبيت برنامج {APP_DISPLAY}",
        font=("Segoe UI", 13, "bold"),
        bg="#0F2922",
        fg="#FFFFFF",
        anchor="e",
    ).pack(fill="x")
    tk.Label(
        header,
        text=f"الإصدار {APP_VERSION} — بيئة تشغيل بايثون موقّعة",
        font=("Segoe UI", 9),
        bg="#0F2922",
        fg="#E5CFA9",
        anchor="e",
    ).pack(fill="x", pady=(4, 0))

    card = tk.Frame(
        root,
        bg="#FFFFFF",
        highlightbackground="#DFE6E2",
        highlightthickness=1,
        padx=18,
        pady=14,
    )
    card.pack(fill="both", expand=True, padx=16, pady=14)

    tk.Label(
        card,
        text=f"مسار التثبيت: {TARGET_DIR}",
        font=("Segoe UI", 8),
        bg="#FFFFFF",
        fg="#5E706A",
        anchor="e",
        wraplength=430,
        justify="right",
    ).pack(fill="x", pady=(0, 8))

    desktop_var = tk.BooleanVar(value=True)
    launch_var = tk.BooleanVar(value=True)

    tk.Checkbutton(
        card,
        text="إنشاء أيقونة للبرنامج على سطح المكتب",
        variable=desktop_var,
        bg="#FFFFFF",
        fg="#142621",
        activebackground="#FFFFFF",
        font=("Segoe UI", 9),
        anchor="e",
    ).pack(fill="x", pady=2)

    tk.Checkbutton(
        card,
        text="تشغيل البرنامج مباشرة بعد اكتمال التثبيت",
        variable=launch_var,
        bg="#FFFFFF",
        fg="#142621",
        activebackground="#FFFFFF",
        font=("Segoe UI", 9),
        anchor="e",
    ).pack(fill="x", pady=2)

    status_var = tk.StringVar(value="اضغط «تثبيت الآن» لبدء التثبيت.")
    tk.Label(
        card,
        textvariable=status_var,
        font=("Segoe UI", 9, "bold"),
        bg="#FFFFFF",
        fg="#1D5E4C",
        anchor="e",
        wraplength=430,
        justify="right",
    ).pack(fill="x", pady=(10, 4))

    pbar = ttk.Progressbar(card, mode="indeterminate")
    pbar.pack(fill="x", pady=(0, 4))

    btns = tk.Frame(root, bg="#F4F6F5", padx=16, pady=8)
    btns.pack(fill="x", side="bottom")

    close_btn = tk.Button(
        btns,
        text="إغلاق",
        command=root.destroy,
        bg="#E9EFED",
        fg="#0F2922",
        relief="flat",
        font=("Segoe UI", 9, "bold"),
        padx=16,
        pady=7,
        cursor="hand2",
    )
    close_btn.pack(side="left")

    def on_install() -> None:
        install_btn.config(state="disabled", text="جارٍ التثبيت...")
        close_btn.config(state="disabled")
        pbar.start(12)

        def _worker() -> None:
            try:
                pyw_exe = do_install(
                    desktop_var.get(),
                    lambda msg: root.after(0, lambda m=msg: status_var.set(m)),
                )

                def _done() -> None:
                    pbar.stop()
                    close_btn.config(state="normal")
                    install_btn.config(text="تم التثبيت")
                    if launch_var.get():
                        entry_py = TARGET_DIR / "app" / "heritage_book_converter.py"
                        subprocess.Popen(
                            [str(pyw_exe), "-E", "-s", str(entry_py)],
                            cwd=str(TARGET_DIR / "app"),
                        )
                        root.after(400, root.destroy)
                    else:
                        messagebox.showinfo(
                            "تم التثبيت",
                            f"تم تثبيت {APP_DISPLAY} بنجاح وإنشاء الأيقونة على سطح المكتب.",
                            parent=root,
                        )
                        root.destroy()

                root.after(0, _done)
            except Exception as exc:
                log_file = Path(tempfile.gettempdir()) / "ArabicBookStudio_install.log"
                log_file.write_text(traceback.format_exc(), encoding="utf-8")
                err_msg = (
                    f"تعذر إتمام التثبيت:\n{exc}\n\n"
                    "إذا كان البرنامج مفتوحاً حالياً، أغلقه ثم حاول مرة أخرى."
                )

                def _fail() -> None:
                    pbar.stop()
                    close_btn.config(state="normal")
                    install_btn.config(state="normal", text="إعادة المحاولة")
                    status_var.set("فشل التثبيت؛ راجع الرسالة.")
                    messagebox.showerror("خطأ في التثبيت", err_msg, parent=root)

                root.after(0, _fail)

        threading.Thread(target=_worker, daemon=True).start()

    install_btn = tk.Button(
        btns,
        text="تثبيت الآن",
        command=on_install,
        bg="#1D5E4C",
        fg="#FFFFFF",
        activebackground="#0F2922",
        activeforeground="#FFFFFF",
        relief="flat",
        font=("Segoe UI", 9, "bold"),
        padx=22,
        pady=7,
        cursor="hand2",
    )
    install_btn.pack(side="right")

    root.mainloop()


if __name__ == "__main__":
    run_gui()
'''

CMD_LAUNCHER_SRC = (
    "@echo off\r\n"
    'cd /d "%~dp0"\r\n'
    'if not exist "%~dp0payload\\python\\pythonw.exe" (\r\n'
    "    echo [ERROR] Please extract all files from the ZIP archive first, then run Install_ArabicBookStudio.cmd\r\n"
    "    pause\r\n"
    "    exit /b 1\r\n"
    ")\r\n"
    'start "" "%~dp0payload\\python\\pythonw.exe" -E -s "%~dp0install_app.py"\r\n'
)

README_TXT = (
    "خطوات تثبيت برنامج رقمنة الكتب العربية:\n"
    "1) فك ضغط هذا الملف المضغوط بالكامل (Extract All) في أي مجلد.\n"
    "   (ملاحظة: إذا نزّلت الملف من الإنترنت وظهرت حماية ويندوز، اضغط بزر الفأرة الأيمن\n"
    "   على الملف المضغوط قبل فك الضغط ← خصائص Properties ← ضع علامة على Unblock ثم موافق).\n"
    "2) شغّل الملف: Install_ArabicBookStudio.cmd\n"
    "3) اضغط «تثبيت الآن»؛ ستظهر أيقونة البرنامج تلقائياً على سطح المكتب.\n"
)


def main() -> None:
    assert (STAGE_DIR / "python" / "pythonw.exe").is_file(), (
        f"مجلد البيئة الموقّعة غير موجود: {STAGE_DIR}\n"
        "شغّل python build_setup_signed.py أولاً."
    )

    if PKG_DIR.exists():
        shutil.rmtree(PKG_DIR, ignore_errors=True)
    PKG_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    inst_py = PKG_DIR / "install_app.py"
    inst_py.write_text(
        INSTALLER_PY_SRC.replace("__APP_VERSION__", APP_VERSION),
        encoding="utf-8",
    )
    py_compile.compile(str(inst_py), doraise=True)

    # اختبار إنشاء اختصار تجريبي للتأكد من عمل Win32 COM بنجاح على هذا الجهاز
    import importlib.util

    spec = importlib.util.spec_from_file_location("_test_inst", inst_py)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    tmp_lnk = Path(tempfile.gettempdir()) / "_abs_shortcut_test.lnk"
    if tmp_lnk.exists():
        tmp_lnk.unlink()
    mod.create_shortcut(
        tmp_lnk,
        STAGE_DIR / "python" / "pythonw.exe",
        "-V",
        STAGE_DIR / "app",
        STAGE_DIR / "app" / "app_icon.ico",
        "Test",
    )
    assert tmp_lnk.is_file() and tmp_lnk.stat().st_size > 100, "فشل اختبار إنشاء الاختصار"
    tmp_lnk.unlink()
    print("SHORTCUT_COM_TEST_OK")

    (PKG_DIR / "Install_ArabicBookStudio.cmd").write_bytes(CMD_LAUNCHER_SRC.encode("ascii"))
    (PKG_DIR / "اقرأني_قبل_التثبيت.txt").write_text(README_TXT, encoding="utf-8-sig")

    print("جارٍ تجهيز حزمة التثبيت...")
    shutil.copytree(STAGE_DIR, PKG_DIR / "payload")

    zip_path = OUT_DIR / f"ArabicBookStudio_v{APP_VERSION}_Setup.zip"
    if zip_path.exists():
        zip_path.unlink()

    print(f"جارٍ ضغط الحزمة في: {zip_path.name} ...")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in PKG_DIR.rglob("*"):
            if file_path.is_file():
                rel = file_path.relative_to(PKG_DIR)
                zf.write(file_path, arcname=f"ArabicBookStudio_v{APP_VERSION}/{rel.as_posix()}")

    # حذف ملف Setup_Signed المحظور من Smart App Control حتى لا يلتبس مع الحزمة الجديدة
    blocked_exe = OUT_DIR / f"Setup_ArabicBookStudio_v{APP_VERSION}_Signed.exe"
    if blocked_exe.exists():
        blocked_exe.unlink()

    size_mb = zip_path.stat().st_size / (1024 * 1024)
    print("\n==========================================")
    print("ZIP_INSTALLER_READY_OK")
    print(f"حزمة الإرسال لأصدقائك: {zip_path} ({size_mb:.1f} MB)")
    print(f"للتجربة الفورية على جهازك شغّل: {PKG_DIR / 'Install_ArabicBookStudio.cmd'}")
    print("==========================================")


if __name__ == "__main__":
    main()