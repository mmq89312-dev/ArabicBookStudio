import ctypes
import os
import re
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path
from PIL import ImageGrab

# ضبط دقة الشاشة (DPI) حتى تكون إحداثيات الالتقاط دقيقة 100% على ويندوز
try:
    ctypes.windll.user32.SetProcessDPIAware()
except Exception:
    pass

ROOT = Path(".").resolve()
OUT_DIR = ROOT / "manual_screenshots"
OUT_DIR.mkdir(exist_ok=True)

# تنظيف الصور القديمة داخل مجلد اللقطات
for old in OUT_DIR.glob("*.png"):
    try:
        old.unlink()
    except Exception:
        pass

sys.path.insert(0, str(ROOT))
import heritage_book_converter as app_mod


def _safe_name(text: str, idx: int) -> str:
    clean = re.sub(r"[^\w\u0600-\u06FF]+", "_", (text or "").strip()).strip("_")
    return f"{idx:02d}_{clean[:35] or 'tab'}.png"


def _grab_window(root: tk.Tk, out_path: Path) -> None:
    root.deiconify()
    root.lift()
    root.attributes("-topmost", True)
    root.update_idletasks()
    root.update()
    time.sleep(0.65)
    x = root.winfo_rootx()
    y = root.winfo_rooty()
    w = root.winfo_width()
    h = root.winfo_height()
    # تضمين شريط العنوان العلوي للنافذة (تقريباً 32 بكسل)
    bbox = (max(0, x - 2), max(0, y - 34), x + w + 2, y + h + 2)
    img = ImageGrab.grab(bbox=bbox)
    img.save(out_path)
    print(f"CAPTURED_OK -> {out_path.name}")


def _collect_tab_buttons(gui) -> list[tuple[str, tk.Widget]]:
    sim_btn = getattr(gui, "_v24_btn", None) or getattr(gui, "_v23_btn", None)
    found: list[tuple[str, tk.Widget]] = []
    seen = set()

    # 1) فحص nav_buttons (سواء قائمة أو قاموس)
    nb = getattr(gui, "nav_buttons", None)
    if isinstance(nb, dict):
        for k, btn in nb.items():
            if btn is sim_btn or id(btn) in seen:
                continue
            seen.add(id(btn))
            label = str(k)
            try:
                t = btn.cget("text")
                if t:
                    label = t
            except Exception:
                pass
            found.append((label, btn))
    elif isinstance(nb, list):
        for i, btn in enumerate(nb, 1):
            if btn is sim_btn or id(btn) in seen:
                continue
            seen.add(id(btn))
            label = f"tab_{i}"
            try:
                t = btn.cget("text")
                if t:
                    label = t
            except Exception:
                pass
            found.append((label, btn))

    # 2) احتياطي: البحث عن الأزرار داخل الشريط الجانبي
    if not found:
        for attr in ("nav_frame", "sidebar_frame", "sidebar", "nav_buttons_frame"):
            parent = getattr(gui, attr, None)
            if parent is not None:
                for child in parent.winfo_children():
                    if isinstance(child, tk.Button) and child is not sim_btn and id(child) not in seen:
                        seen.add(id(child))
                        found.append((child.cget("text") or "tab", child))
                if found:
                    break

    return found


def _find_sample_epub() -> Path | None:
    search_dirs = [
        ROOT,
        ROOT / "output",
        Path.home() / "Desktop",
        Path.home() / "OneDrive" / "Desktop",
    ]
    epubs = []
    for d in search_dirs:
        if d.is_dir():
            epubs.extend(d.glob("*.epub"))
            for sub in d.iterdir():
                if sub.is_dir() and sub.name not in ("dist_signed", "dist_zip_pkg", "__pycache__"):
                    epubs.extend(sub.glob("*.epub"))
    if not epubs:
        return None
    epubs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return epubs[0]


def _capture_epub_simulator() -> None:
    builder = getattr(app_mod, "_v24_build_true_epub_viewer", None) or getattr(
        app_mod, "_v23_build_true_epub_viewer", None
    )
    if not builder:
        print("SIM_BUILDER_NOT_FOUND")
        return

    epub_path = _find_sample_epub()
    if not epub_path:
        print("NO_EPUB_FOUND_FOR_SIMULATOR (ضع ملف .epub داخل BookApp لتصوير المحاكي)")
        return

    html_path = builder(epub_path)
    out_png = OUT_DIR / "99_محاكي_EPUB.png"

    edge_candidates = [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    ]
    browser = next((p for p in edge_candidates if p.exists()), None)
    if browser:
        cmd = [
            str(browser),
            "--headless=new",
            "--disable-gpu",
            "--window-size=1366,850",
            "--virtual-time-budget=3000",
            f"--screenshot={out_png}",
            html_path.as_uri(),
        ]
        subprocess.run(cmd, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if out_png.exists():
            print(f"CAPTURED_OK -> {out_png.name} (من الملف: {epub_path.name})")
            return

    print("EDGE_HEADLESS_FAILED_SKIPPED_SIM")


def main() -> None:
    root = tk.Tk()
    gui = app_mod.BookConverterGUI(root)
    root.update_idletasks()
    root.update()
    time.sleep(1.0)

    tabs = _collect_tab_buttons(gui)
    if not tabs:
        # التقاط الواجهة الرئيسية على الأقل
        _grab_window(root, OUT_DIR / "01_main_window.png")
    else:
        for idx, (label, btn) in enumerate(tabs, 1):
            if "محاكي" in label:
                continue
            try:
                btn.invoke()
            except Exception:
                pass
            _grab_window(root, OUT_DIR / _safe_name(label, idx))

    try:
        root.destroy()
    except Exception:
        pass

    _capture_epub_simulator()
    print(f"\nALL_SHOTS_SAVED_IN -> {OUT_DIR}")


if __name__ == "__main__":
    main()