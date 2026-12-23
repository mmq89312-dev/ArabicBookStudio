import sys
import time
import tkinter as tk
from pathlib import Path

from PIL import ImageGrab

ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "screenshots_guide"
OUT_DIR.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(ROOT))
import heritage_book_converter as hbc


def grab_full_screen(win, out_path: Path) -> None:
    win.update_idletasks()
    win.update()
    time.sleep(0.8)
    img = ImageGrab.grab()
    img.save(out_path)
    print(f"CAPTURED_FULL_OK -> {out_path.name} ({img.width}x{img.height})")


def main() -> None:
    root = tk.Tk()
    gui = hbc.BookConverterGUI(root)

    # فتح البرنامج بملء الشاشة (Maximized) وإظهاره في المقدمة
    try:
        root.state("zoomed")
    except Exception:
        w, h = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"{w}x{h}+0+0")

    root.lift()
    root.attributes("-topmost", True)
    root.update()
    time.sleep(1.2)
    root.attributes("-topmost", False)

    tab_names = [
        "01_convert_main.png",
        "02_layout_format.png",
        "03_api_settings.png",
        "04_guide_help.png",
        "05_in_progress.png",
        "06_theme_appearance.png",
    ]

    def capture_sequence(idx: int = 0) -> None:
        pages = getattr(gui, "page_frames", [])
        if idx >= len(pages):
            print(f"\nALL_TABS_CAPTURED_OK -> {OUT_DIR}")
            root.destroy()
            return

        if hasattr(gui, "show_page"):
            gui.show_page(idx)
        else:
            for i, f in enumerate(pages):
                if i == idx:
                    f.tkraise()

        root.update_idletasks()
        root.update()

        fname = tab_names[idx] if idx < len(tab_names) else f"{idx+1:02d}_tab.png"
        grab_full_screen(root, OUT_DIR / fname)
        root.after(550, lambda: capture_sequence(idx + 1))

    root.after(1000, lambda: capture_sequence(0))
    root.mainloop()


if __name__ == "__main__":
    main()