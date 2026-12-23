import textwrap
import re
import ctypes
from pathlib import Path
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

# الهوية الثابتة (الشريط الجانبي الزمردي واللمسات الذهبية)
BRAND_LOCKED = {
    "nav_bg": "#12382D",
    "nav_active": "#1D5A48",
    "nav_hover": "#17473A",
    "side_box": "#19483A",
    "side_border": "#285D4D",
    "gold": "#C29553",
    "gold_hover": "#A97D3E",
    "gold_soft": "#F2E3B6",
}

LIGHT_PALETTE = {
    **BRAND_LOCKED,
    "mode": "light",
    "bg_canvas": "#F2EFE9",
    "card_bg": "#FCFBF9",
    "card_shadow": "#D8D2C5",
    "card_border": "#DFD9CC",
    "input_bg": "#FFFFFF",
    "input_border": "#C9C2B4",
    "text_main": "#202724",
    "heading_fg": "#12382D",
    "accent_fg": "#165743",
    "muted": "#5E6862",
    "notice_bg": "#FAF5E8",
    "notice_border": "#E0CA96",
    "notice_fg": "#4D3C15",
    "badge_bg": "#E7F2EE",
    "badge_fg": "#165743",
    "sec_btn": "#E9EFED",
    "sec_btn_hover": "#D8E4E0",
    "table_alt": "#F4F6F4",
    "trough": "#E6E2D8",
    "danger": "#C04444",
    "danger_hover": "#A13535",
    "danger_fg": "#C04444",
    "log_bg": "#16201C",
    "log_fg": "#DCEBE5",
}

DARK_PALETTE = {
    **BRAND_LOCKED,
    "mode": "dark",
    "bg_canvas": "#111715",
    "card_bg": "#19221F",
    "card_shadow": "#0A0F0D",
    "card_border": "#293A34",
    "input_bg": "#212D29",
    "input_border": "#364C44",
    "text_main": "#EEF3F1",
    "heading_fg": "#F2E3B6",
    "accent_fg": "#6FD3B0",
    "muted": "#A3B6AE",
    "notice_bg": "#242016",
    "notice_border": "#5D4B28",
    "notice_fg": "#F2DDA8",
    "badge_bg": "#1E3A31",
    "badge_fg": "#7CE0BC",
    "sec_btn": "#24342F",
    "sec_btn_hover": "#31463F",
    "table_alt": "#1E2925",
    "trough": "#1D2824",
    "danger": "#D05252",
    "danger_hover": "#B23C3C",
    "danger_fg": "#F27B7B",
    "log_bg": "#0D1311",
    "log_fg": "#CFE5DC",
}

NEW_PALETTE = dict(LIGHT_PALETTE)
ACTIVE_PALETTE = dict(LIGHT_PALETTE)

_AR_TO_EN_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_APP_DIR = Path(__file__).resolve().parent


def to_english_digits(text: str) -> str:
    return str(text if text is not None else "").translate(_AR_TO_EN_DIGITS)

_BIDI_MARKS_RE = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_URL_OR_PATH_INLINE_RE = re.compile(r"(https?://\S+|[A-Za-z]:[\\/][^\s]+)")
_WIN_PATH_TAIL_RE = re.compile(r"([A-Za-z]:[\\/].*)$")
_DIGIT_SPAN_RE = re.compile(r"(?<![A-Za-z0-9\\/_.\u200e])(\d+(?:[.,:/-]\d+)*(?:\s*/\s*\d+)*%?)(?![A-Za-z0-9\\/_.])")


def strip_bidi_controls(text: str) -> str:
    return _BIDI_MARKS_RE.sub("", str(text if text is not None else ""))


def clean_window_title(win: tk.Misc, raw_title: str = "") -> str:
    """تنظيف عنوان نافذة ويندوز من علامات Bidi حتى لا تنقلب أيقونة شريط العنوان."""
    try:
        src = raw_title if raw_title else str(win.title())
    except Exception:
        src = raw_title
    cleaned = to_english_digits(strip_bidi_controls(src)).strip()
    if cleaned:
        try:
            win.title(cleaned)
        except Exception:
            pass
    return cleaned


def _format_rtl_single_line(raw: str) -> str:
    s = to_english_digits(strip_bidi_controls(raw)).strip()
    if not s:
        return ""
    # إزالة المسافات الزائدة قبل علامات الترقيم
    s = re.sub(r"\s+([.،؛:!?؟])", r"\1", s)
    if s.endswith(".") and not s.endswith("...") and len(s) <= 130 and s.count(".") == 1:
        s = s[:-1].rstrip()
    # إذا كان السطر كله مسار ويندوز أو رابطاً، يثبّت من اليسار إلى اليمين
    if re.match(r"^(https?://|[A-Za-z]:[\\/])", s):
        return f"\u202a\u200e{s}\u200e\u202c"

    # حماية الروابط والمسارات في عناصر نائبة دون أرقام
    saved: list[str] = []

    def _stash(val: str) -> str:
        idx = len(saved)
        saved.append(val)
        return "\ue000" + ("a" * (idx + 1)) + "\ue001"

    m_tail = _WIN_PATH_TAIL_RE.search(s)
    if m_tail and re.search(r"[\u0600-\u06FF]", m_tail.group(1)):
        # مسار ويندوز في آخر السطر يحتوي مجلداً عربياً مثل Test-إثبات الولاية
        s = s[: m_tail.start(1)] + _stash(m_tail.group(1))
    s = _URL_OR_PATH_INLINE_RE.sub(lambda m: _stash(m.group(0)), s)

    # حماية الأرقام القياسية (0-9) ضد التشكيل السياقي في ويندوز ar-KW
    s = _DIGIT_SPAN_RE.sub("\u200e\\1\u200e", s)
    s = re.sub(r":\s*\u200e", ":\u200f \u200e", s)

    # إعادة الروابط والمسارات معزولة باتجاه LTR صريح
    for idx in range(len(saved) - 1, -1, -1):
        tok = "\ue000" + ("a" * (idx + 1)) + "\ue001"
        s = s.replace(tok, f"\u202a\u200e{saved[idx]}\u200e\u202c")

    # تغليف السطر كاملاً باتجاه RTL صريح (RLE + RLM ... RLM + PDF) لتثبيت النقطة والأقواس يساراً
    s = s.replace("•", "\u200f•\u200f")
    return f"\u202b\u200f{s}\u200f\u202c"


def format_rtl_line(line: str) -> str:
    return _format_rtl_single_line(line)


def format_rtl_text(text: str) -> str:
    if not text:
        return ""
    return "\n".join(_format_rtl_single_line(ln) for ln in str(text).splitlines())


def wrap_rtl_message(text: str, width: int = 58) -> str:
    """تجهيز نص النوافذ المنبثقة: فصل المسارات على سطر مستقل ولفّ الأسطر يدوياً باتجاه RTL."""
    out_lines: list[str] = []
    for raw_ln in str(text or "").splitlines():
        clean = to_english_digits(strip_bidi_controls(raw_ln)).strip()
        if not clean:
            out_lines.append("")
            continue
        # فصل "مجلد الحفظ: C:/..." على سطرين واضحين لمنع أي اختلاط بين المسار والعربية
        m_p = re.match(r"^([^:]{2,35}:)\s*([A-Za-z]:[\\/].*)$", clean)
        if m_p:
            out_lines.append(_format_rtl_single_line(m_p.group(1)))
            out_lines.append(f"\u202a\u200e{m_p.group(2).strip()}\u200e\u202c")
            continue
        if re.match(r"^(https?://|[A-Za-z]:[\\/])", clean):
            out_lines.append(f"\u202a\u200e{clean}\u200e\u202c")
            continue
        wrapped = textwrap.wrap(
            clean,
            width=width,
            break_long_words=False,
            break_on_hyphens=False,
        ) or [clean]
        for wln in wrapped:
            out_lines.append(_format_rtl_single_line(wln))
    return "\n".join(out_lines)


def force_ltr_english_digits(text: str) -> str:
    """تحويل الأرقام إلى 0-9 وعزلها بعلامة LRM لمنع ويندوز (NumShape=0 + ar-KW) من تحويلها بصرياً لهندية."""
    s = to_english_digits(text)
    if not s:
        return ""
    parts = re.split(r"([A-Za-z]+://\S+|[A-Za-z]:[\\/][^\s]+)", s)
    out = []
    for idx, part in enumerate(parts):
        if idx % 2 == 1:
            out.append(part)
        else:
            out.append(
                re.sub(
                    r"(?<![A-Za-z0-9\\/_.\u200e])(\d+(?:[.,:/-]\d+)*%?)(?![A-Za-z0-9\\/_.])",
                    "\u200e\\1\u200e",
                    part,
                )
            )
    return "".join(out)



def _parse_rgb(color: str) -> tuple[int, int, int] | None:
    if not color:
        return None
    s = str(color).strip()
    if s.startswith("#") and len(s) == 7:
        try:
            return int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16)
        except Exception:
            return None
    if s.startswith("#") and len(s) == 4:
        try:
            return int(s[1] * 2, 16), int(s[2] * 2, 16), int(s[3] * 2, 16)
        except Exception:
            return None
    try:
        root = tk._default_root
        if root is not None:
            r, g, b = root.winfo_rgb(s)
            return r >> 8, g >> 8, b >> 8
    except Exception:
        pass
    return None


def _luminance(rgb: tuple[int, int, int]) -> float:
    r, g, b = rgb
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255.0


def _saturation(rgb: tuple[int, int, int]) -> float:
    mx = max(rgb)
    mn = min(rgb)
    return 0.0 if mx == 0 else (mx - mn) / mx


def _shift_hex(hx: str, delta: int) -> str:
    rgb = _parse_rgb(hx)
    if not rgb:
        return hx
    r = max(0, min(255, rgb[0] + delta))
    g = max(0, min(255, rgb[1] + delta))
    b = max(0, min(255, rgb[2] + delta))
    return f"#{r:02X}{g:02X}{b:02X}"


def _blend_hex(c1: str, c2: str, t: float) -> str:
    a = _parse_rgb(c1)
    b = _parse_rgb(c2)
    if not a or not b:
        return c2
    t = max(0.0, min(1.0, t))
    r = int(a[0] + (b[0] - a[0]) * t)
    g = int(a[1] + (b[1] - a[1]) * t)
    bl = int(a[2] + (b[2] - a[2]) * t)
    return f"#{r:02X}{g:02X}{bl:02X}"


def _hex_to_colorref(hx: str) -> int:
    rgb = _parse_rgb(hx) or (18, 56, 45)
    return (rgb[2] << 16) | (rgb[1] << 8) | rgb[0]


def is_dark_color(hx: str) -> bool:
    rgb = _parse_rgb(hx)
    return bool(rgb and _luminance(rgb) < 0.44)


def get_palette(mode: str = "light", custom_bg: str = "") -> dict:
    cb = str(custom_bg or "").strip()
    effective_mode = str(mode or "light").lower()
    if cb.startswith("#") and len(cb) == 7:
        # ملاءمة الوضع تلقائياً عند اختيار لون مخصص داكن أو فاتح
        if is_dark_color(cb):
            effective_mode = "dark"
    pal = dict(DARK_PALETTE if effective_mode == "dark" else LIGHT_PALETTE)
    if cb.startswith("#") and len(cb) == 7:
        pal["bg_canvas"] = cb
        if effective_mode == "dark":
            pal["card_bg"] = _shift_hex(cb, 11)
            pal["card_shadow"] = _shift_hex(cb, -10)
            pal["card_border"] = _shift_hex(cb, 30)
            pal["input_bg"] = _shift_hex(cb, 20)
            pal["input_border"] = _shift_hex(cb, 42)
            pal["table_alt"] = _shift_hex(cb, 16)
            pal["trough"] = _shift_hex(cb, 14)
        else:
            pal["card_shadow"] = _shift_hex(cb, -24)
            pal["trough"] = _shift_hex(cb, -14)
    return pal


def set_app_user_model_id(app_id: str = "ArabicBookStudio.Pro.v21") -> None:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def _apply_dwm_titlebar(
    win: tk.Misc,
    bg_hex: str = "#12382D",
    text_hex: str = "#F2E3B6",
    border_hex: str = "#285D4D",
) -> None:
    try:
        win.update_idletasks()
        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi
        user32.GetParent.argtypes = [ctypes.c_void_p]
        user32.GetParent.restype = ctypes.c_void_p
        dwmapi.DwmSetWindowAttribute.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.c_uint,
        ]
        wid = win.winfo_id()
        hwnd = user32.GetParent(wid) or wid
        dark_val = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_val), ctypes.sizeof(dark_val))
        for attr, hx in ((35, bg_hex), (36, text_hex), (34, border_hex)):
            cval = ctypes.c_int(_hex_to_colorref(hx))
            dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(cval), ctypes.sizeof(cval))
    except Exception:
        pass


def _get_top_hwnd(win: tk.Misc) -> int:
    user32 = ctypes.windll.user32
    user32.GetParent.argtypes = [ctypes.c_void_p]
    user32.GetParent.restype = ctypes.c_void_p
    user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    user32.GetAncestor.restype = ctypes.c_void_p
    wid = win.winfo_id()
    return int(user32.GetAncestor(wid, 2) or user32.GetParent(wid) or wid)


def _apply_win32_icons(win: tk.Misc, ico_path: Path) -> None:
    if not ico_path.is_file():
        return
    try:
        user32 = ctypes.windll.user32
        user32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
        user32.SendMessageW.restype = ctypes.c_void_p
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int

        ico_str = str(ico_path.resolve())
        sm_w = max(16, int(user32.GetSystemMetrics(49) or 16))
        sm_h = max(16, int(user32.GetSystemMetrics(50) or 16))
        bg_w = max(32, int(user32.GetSystemMetrics(11) or 32))
        bg_h = max(32, int(user32.GetSystemMetrics(12) or 32))

        cache = getattr(win, "_win32_hicons", None)
        mtime = ico_path.stat().st_mtime
        if cache and cache[0] == mtime:
            h_small, h_big = cache[1], cache[2]
        else:
            h_small = user32.LoadImageW(None, ico_str, 1, sm_w, sm_h, 0x0010)
            h_big = user32.LoadImageW(None, ico_str, 1, bg_w, bg_h, 0x0010)
            win._win32_hicons = (mtime, h_small, h_big)

        hwnd = _get_top_hwnd(win)
        if h_small:
            user32.SendMessageW(hwnd, 0x0080, 0, h_small)
        if h_big:
            user32.SendMessageW(hwnd, 0x0080, 1, h_big)
    except Exception:
        pass


def setup_window_branding(
    win: tk.Misc,
    bg_hex: str = "#12382D",
    text_hex: str = "#F2E3B6",
    border_hex: str = "#285D4D",
    apply_icon: bool = True,
) -> None:
    """تنظيف العنوان وتثبيت الأيقونة الحادة (16/20/32) عبر Win32 وتلوين شريط عنوان ويندوز."""
    clean_window_title(win)
    ico = _APP_DIR / "app_icon.ico"
    if apply_icon and ico.is_file():
        try:
            if isinstance(win, tk.Tk):
                win.iconbitmap(default=str(ico.resolve()))
            else:
                win.iconbitmap(str(ico.resolve()))
        except Exception:
            pass
    _apply_dwm_titlebar(win, bg_hex=bg_hex, text_hex=text_hex, border_hex=border_hex)
    if apply_icon and ico.is_file():
        _apply_win32_icons(win, ico)

    def _refresh() -> None:
        try:
            if not win.winfo_exists():
                return
            _apply_dwm_titlebar(win, bg_hex=bg_hex, text_hex=text_hex, border_hex=border_hex)
            if apply_icon and ico.is_file():
                _apply_win32_icons(win, ico)
        except Exception:
            pass

    try:
        win.after(120, _refresh)
        win.after(360, _refresh)
        if not getattr(win, "_dwm_map_bound_v6", False):
            win._dwm_map_bound_v6 = True
            win.bind("", lambda _e: _refresh(), add="+")
    except Exception:
        pass


def _pick_modern_font(root: tk.Misc, fallback: str = "Tahoma") -> str:
    try:
        fams = set(tkfont.families(root))
        for name in ("Segoe UI", "Cairo", "Tajawal", "IBM Plex Sans Arabic", "Tahoma"):
            if name in fams:
                return name
    except Exception:
        pass
    return fallback


def fade_in_window(win: tk.Misc, target: float = 1.0, step: float = 0.14, delay_ms: int = 14) -> None:
    try:
        win.attributes("-alpha", 0.0)

        def _step(cur: float = 0.0) -> None:
            try:
                if not win.winfo_exists():
                    return
                nxt = min(target, cur + step)
                win.attributes("-alpha", nxt)
                if nxt < target:
                    win.after(delay_ms, lambda: _step(nxt))
            except Exception:
                try:
                    win.attributes("-alpha", 1.0)
                except Exception:
                    pass

        win.after(12, _step)
    except Exception:
        pass


def _theme_pulse_window(win: tk.Misc) -> None:
    """نبضة شفافية خفيفة عند التبديل بين الثيم الفاتح والداكن."""
    try:
        win.attributes("-alpha", 0.90)

        def _up(cur: float = 0.90) -> None:
            try:
                if not win.winfo_exists():
                    return
                nxt = min(1.0, cur + 0.035)
                win.attributes("-alpha", nxt)
                if nxt < 1.0:
                    win.after(14, lambda: _up(nxt))
            except Exception:
                pass

        win.after(18, _up)
    except Exception:
        pass


def _animate_bg(widget: tk.Widget, target_hex: str, steps: int = 6, delay_ms: int = 14) -> None:
    try:
        old_job = getattr(widget, "_hover_anim_id", None)
        if old_job:
            try:
                widget.after_cancel(old_job)
            except Exception:
                pass
        start_hex = str(widget.cget("bg"))
        if start_hex.lower() == target_hex.lower():
            return

        def _frame(i: int = 1) -> None:
            try:
                if not widget.winfo_exists():
                    return
                t = 1.0 - (1.0 - i / steps) ** 2
                widget.configure(bg=_blend_hex(start_hex, target_hex, t))
                if i < steps:
                    widget._hover_anim_id = widget.after(delay_ms, lambda: _frame(i + 1))
                else:
                    widget._hover_anim_id = None
            except Exception:
                pass

        widget._hover_anim_id = widget.after(delay_ms, _frame)
    except Exception:
        pass


def _attach_button_hover(btn: tk.Button, normal_bg: str, hover_bg: str, is_active_fn=None) -> None:
    btn._hover_normal = normal_bg
    btn._hover_target = hover_bg
    if getattr(btn, "_hover_bound_v4", False):
        return
    btn._hover_bound_v4 = True

    def on_enter(_e):
        try:
            if str(btn.cget("state")) == "disabled":
                return
            if is_active_fn and is_active_fn():
                return
            _animate_bg(btn, getattr(btn, "_hover_target", hover_bg))
        except Exception:
            pass

    def on_leave(_e):
        try:
            if str(btn.cget("state")) == "disabled":
                return
            if is_active_fn and is_active_fn():
                _animate_bg(btn, ACTIVE_PALETTE["nav_active"])
                return
            _animate_bg(btn, getattr(btn, "_hover_normal", normal_bg))
        except Exception:
            pass

    btn.bind("<Enter>", on_enter, add="+")
    btn.bind("<Leave>", on_leave, add="+")


def _is_sidebar_widget(w: tk.Misc, sidebar: tk.Misc | None) -> bool:
    if sidebar is None:
        return False
    cur = w
    while cur is not None:
        if cur == sidebar:
            return True
        cur = getattr(cur, "master", None)
    return False


def _configure_ttk_styles(root: tk.Misc, pal: dict) -> None:
    try:
        style = ttk.Style(root)
        if style.theme_use() != "clam":
            style.theme_use("clam")
        style.configure(
            "Studio.Horizontal.TProgressbar",
            troughcolor=pal["trough"],
            background=pal["gold"],
            bordercolor=pal["card_border"],
            lightcolor=pal["gold_soft"],
            darkcolor=pal["gold_hover"],
            thickness=14,
        )
        for ori in ("Vertical", "Horizontal"):
            style.configure(
                f"{ori}.TScrollbar",
                troughcolor=pal["trough"],
                background=pal["sec_btn"],
                bordercolor=pal["trough"],
                arrowcolor=pal["muted"],
                lightcolor=pal["sec_btn"],
                darkcolor=pal["sec_btn"],
            )
            style.map(
                f"{ori}.TScrollbar",
                background=[("active", pal["gold"]), ("pressed", pal["gold_hover"])],
            )
        style.configure(
            "TCombobox",
            fieldbackground=pal["input_bg"],
            background=pal["sec_btn"],
            foreground=pal["text_main"],
            bordercolor=pal["input_border"],
            arrowcolor=pal["gold"],
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", pal["input_bg"])],
            foreground=[("readonly", pal["text_main"])],
            selectbackground=[("readonly", pal["nav_active"])],
            selectforeground=[("readonly", "#FFFFFF")],
        )
    except Exception:
        pass


def _snapshot_widget_orig(w: tk.Misc, store: dict) -> dict:
    wid = str(w)
    if wid in store:
        return store[wid]
    keys = set(w.keys())
    snap: dict = {}
    for k in (
        "bg",
        "fg",
        "activebackground",
        "activeforeground",
        "highlightbackground",
        "highlightcolor",
        "highlightthickness",
        "selectcolor",
        "troughcolor",
        "readonlybackground",
        "disabledbackground",
        "disabledforeground",
        "insertbackground",
    ):
        if k in keys:
            try:
                snap[k] = str(w.cget(k))
            except Exception:
                pass
    if "font" in keys:
        try:
            f_cfg = tkfont.Font(root=w, font=w.cget("font")).actual()
            snap["_is_bold"] = f_cfg.get("weight") == "bold"
        except Exception:
            snap["_is_bold"] = False
    store[wid] = snap
    return snap


def _is_clear_cover_btn(w: tk.Widget) -> bool:
    try:
        return w.winfo_class() == "Button" and str(w.cget("text")).strip() in ("✕", "×", "X")
    except Exception:
        return False


def _map_dark_bg(orig_bg: str, pal: dict, cls: str, parent_cur_bg: str, parent_orig_bg: str) -> str:
    rgb = _parse_rgb(orig_bg)
    if not rgb:
        return pal["card_bg"]
    r, g, b = rgb
    lum = _luminance(rgb)
    sat = _saturation(rgb)
    # إذا كان نفس لون خلفية الأب، يطابق الأب مباشرةً لمنع المربعات المتنافرة
    if orig_bg and parent_orig_bg and orig_bg.lower() == parent_orig_bg.lower() and cls == "Label":
        return parent_cur_bg
    # ألوان كريمية/دافئة فاتحة -> شريط ملاحظة داكن دافئ
    if lum >= 0.80 and (r - b) >= 14:
        return pal["notice_bg"]
    # ألوان نعناعية/خضراء فاتحة جداً -> خلفية شارة/معلومة داكنة
    if lum >= 0.82 and (g - r) >= 4 and (g - b) >= 2 and sat >= 0.03:
        return pal["badge_bg"]
    # خلفيات رمادية فاتحة مطابقة لقماش الواجهة
    if orig_bg.lower() in ("#f2efe9", "#f4f6f5", "#f6f5f0"):
        return pal["bg_canvas"]
    # أبيض أو قريب جداً من الأبيض -> سطح بطاقة
    if lum >= 0.94 or orig_bg.lower() in ("#fcfbf9", "#ffffff"):
        return pal["card_bg"]
    # رماديات متوسطة-فاتحة (صفوف جدول/أزرار ثانوية)
    if lum >= 0.72:
        return pal["table_alt"]
    return orig_bg


def _map_dark_fg(orig_fg: str, pal: dict, is_bold: bool, is_control: bool = False) -> str:
    rgb = _parse_rgb(orig_fg)
    if not rgb:
        return pal["text_main"]
    r, g, b = rgb
    lum = _luminance(rgb)
    # إذا كان النص أصلاً فاتحاً نبقيه واضحاً
    if lum >= 0.70:
        return orig_fg
    # أحمر تحذيري/حذف
    if r > g + 40 and r > b + 40:
        return pal["danger_fg"]
    # درجات الأخضر الزمردي الداكن (#12382D, #165743, #0F2922, #1D5A48)
    if g > r + 6 and g >= b:
        if is_control:
            return pal["heading_fg"] if is_bold else pal["text_main"]
        return pal["heading_fg"] if is_bold else pal["accent_fg"]
    # درجات البني/الذهبي الداكن (نصوص الملاحظات #4D3C15, #5C4B30)
    if r > b + 18 and r >= g:
        return pal["notice_fg"]
    # رمادي ثانوي/باهت
    if lum >= 0.28:
        return pal["muted"]
    # أسود / حبري غامق
    return pal["text_main"]


def apply_dynamic_theme(gui, mode: str = "light", custom_bg: str = "", animate: bool = False) -> None:
    """تحويل شامل للثيم (Light/Dark + خلفية مخصصة) حسب سطوع الألوان مع الحفاظ على الشريط الجانبي والهوية الذهبية."""
    global ACTIVE_PALETTE
    pal = get_palette(mode, custom_bg)
    ACTIVE_PALETTE = dict(pal)
    is_dark = pal["mode"] == "dark"

    gui.bg_canvas = pal["bg_canvas"]
    gui.card_bg = pal["card_bg"]
    gui.card_border = pal["card_border"]
    gui.ink = pal["text_main"]
    gui.muted = pal["muted"]
    gui.notice_bg = pal["notice_bg"]
    gui.notice_border = pal["notice_border"]
    gui.notice_fg = pal["notice_fg"]
    gui.tint_mint = pal["badge_bg"]
    gui.ui_theme_mode = pal["mode"]
    gui.ui_custom_bg = str(custom_bg or "").strip()

    store = getattr(gui, "_orig_widget_styles", None)
    if store is None:
        store = {}
        gui._orig_widget_styles = store

    sidebar = getattr(gui, "_sidebar_ref", None)
    root = gui.root
    if animate:
        _theme_pulse_window(root)
    try:
        root.configure(bg=pal["bg_canvas"])
    except Exception:
        pass
    _configure_ttk_styles(root, pal)

    # تلوين شريط العنوان دائماً بهوية البرنامج
    _apply_dwm_titlebar(root, bg_hex=BRAND_LOCKED["nav_bg"], text_hex=BRAND_LOCKED["gold_soft"], border_hex=BRAND_LOCKED["side_border"])

    def _walk(w: tk.Misc, parent_orig_bg: str, parent_cur_bg: str) -> None:
        if _is_sidebar_widget(w, sidebar):
            return
        if getattr(w, "_is_swatch", False):
            # تمييز العينة المختارة بإطار ذهبي
            try:
                sw_bg = str(w.cget("bg")).lower()
                cur_t = str(gui.ui_custom_bg).lower()
                is_sel = bool(cur_t and sw_bg == cur_t)
                w.configure(highlightthickness=2 if is_sel else 1, highlightbackground=pal["gold"] if is_sel else pal["card_border"])
            except Exception:
                pass
            return

        cls = w.winfo_class()
        snap = _snapshot_widget_orig(w, store)
        orig_bg = snap.get("bg", "")
        orig_fg = snap.get("fg", "")
        is_bold = bool(snap.get("_is_bold", False))
        new_bg = orig_bg

        try:
            if getattr(w, "_is_card_shadow", False):
                new_bg = pal["card_shadow"]
                w.configure(bg=new_bg)
            elif getattr(w, "_is_card_accent", False):
                new_bg = pal["gold"]
                w.configure(bg=new_bg)
            elif getattr(w, "_is_top_sweep", False):
                new_bg = pal["gold"]
                w.configure(bg=new_bg)
            elif getattr(w, "_is_card_box", False):
                new_bg = pal["card_bg"]
                w.configure(bg=new_bg, highlightbackground=pal["card_border"], highlightthickness=1)
            elif getattr(w, "_is_card_title", False):
                new_bg = pal["card_bg"] if is_dark else (orig_bg or pal["card_bg"])
                w.configure(bg=new_bg, fg=pal["heading_fg"])
            elif getattr(w, "_is_badge", False):
                new_bg = pal["badge_bg"]
                w.configure(bg=new_bg, fg=pal["badge_fg"])
            elif cls in ("Frame", "LabelFrame", "Canvas"):
                if is_dark:
                    new_bg = _map_dark_bg(orig_bg, pal, cls, parent_cur_bg, parent_orig_bg)
                else:
                    if orig_bg.lower() in ("#f2efe9", "#f4f6f5", "#f6f5f0"):
                        new_bg = pal["bg_canvas"]
                    else:
                        new_bg = orig_bg or pal["bg_canvas"]
                if "bg" in snap:
                    w.configure(bg=new_bg)
                if "highlightbackground" in snap:
                    hb_rgb = _parse_rgb(snap["highlightbackground"])
                    if is_dark:
                        hb = pal["notice_border"] if (hb_rgb and (hb_rgb[0] - hb_rgb[2]) >= 18) else pal["card_border"]
                    else:
                        hb = snap["highlightbackground"]
                    w.configure(highlightbackground=hb)
            elif cls == "Label":
                if is_dark:
                    new_bg = _map_dark_bg(orig_bg, pal, cls, parent_cur_bg, parent_orig_bg)
                    new_fg = _map_dark_fg(orig_fg, pal, is_bold=is_bold)
                else:
                    if orig_bg.lower() in ("#f2efe9", "#f4f6f5", "#f6f5f0"):
                        new_bg = pal["bg_canvas"]
                    else:
                        new_bg = orig_bg or parent_cur_bg
                    new_fg = orig_fg or pal["text_main"]
                if "bg" in snap:
                    w.configure(bg=new_bg)
                if "fg" in snap:
                    w.configure(fg=new_fg)
            elif cls in ("Checkbutton", "Radiobutton"):
                if is_dark:
                    new_bg = parent_cur_bg if orig_bg else pal["card_bg"]
                    new_fg = _map_dark_fg(orig_fg, pal, is_bold=is_bold, is_control=True)
                    sel_col = pal["input_bg"]
                else:
                    new_bg = orig_bg or parent_cur_bg
                    new_fg = orig_fg or pal["text_main"]
                    sel_col = snap.get("selectcolor", "#FFFFFF")
                w.configure(
                    bg=new_bg,
                    fg=new_fg,
                    activebackground=new_bg,
                    activeforeground=pal["heading_fg"] if is_dark else new_fg,
                    selectcolor=sel_col,
                )
            elif cls in ("Entry", "Spinbox", "Listbox"):
                new_bg = pal["input_bg"] if is_dark else (snap.get("bg", "#FFFFFF") or "#FFFFFF")
                new_fg = pal["text_main"] if is_dark else (snap.get("fg", pal["text_main"]) or pal["text_main"])
                cfg_kw = {"bg": new_bg, "fg": new_fg}
                if "insertbackground" in snap:
                    cfg_kw["insertbackground"] = pal["gold"]
                if "readonlybackground" in snap:
                    cfg_kw["readonlybackground"] = new_bg
                if "disabledbackground" in snap:
                    cfg_kw["disabledbackground"] = pal["bg_canvas"] if is_dark else snap["disabledbackground"]
                if "disabledforeground" in snap:
                    cfg_kw["disabledforeground"] = pal["muted"]
                if cls == "Entry":
                    cfg_kw["relief"] = "flat"
                    cfg_kw["bd"] = 0
                    cfg_kw["highlightthickness"] = 1
                    cfg_kw["highlightbackground"] = pal["input_border"]
                    cfg_kw["highlightcolor"] = pal["gold"]
                w.configure(**cfg_kw)
            elif cls == "Text":
                orig_t_rgb = _parse_rgb(orig_bg)
                was_dark_log = bool(orig_t_rgb and _luminance(orig_t_rgb) < 0.30)
                if was_dark_log:
                    new_bg = pal["log_bg"]
                    new_fg = pal["log_fg"]
                elif is_dark:
                    new_bg = pal["input_bg"]
                    new_fg = pal["text_main"]
                else:
                    new_bg = orig_bg or "#FFFFFF"
                    new_fg = orig_fg or pal["text_main"]
                w.configure(
                    bg=new_bg,
                    fg=new_fg,
                    insertbackground=pal["gold"],
                    highlightthickness=1,
                    highlightbackground=pal["card_border"],
                    highlightcolor=pal["gold"],
                )
            elif cls == "Button":
                if _is_clear_cover_btn(w):
                    new_bg = parent_cur_bg
                    w.configure(
                        bg=new_bg,
                        fg=pal["danger_fg"],
                        activebackground=pal["sec_btn_hover"],
                        activeforeground=pal["danger_fg"],
                    )
                    _attach_button_hover(w, new_bg, pal["sec_btn_hover"])
                else:
                    rgb_b = _parse_rgb(orig_bg)
                    is_light_sec = bool(rgb_b and _luminance(rgb_b) >= 0.72 and _saturation(rgb_b) < 0.28)
                    if is_light_sec:
                        new_bg = pal["sec_btn"] if is_dark else (orig_bg or pal["sec_btn"])
                        new_fg = pal["text_main"] if is_dark else (orig_fg or pal["text_main"])
                        hv = pal["sec_btn_hover"] if is_dark else _shift_hex(new_bg, -15)
                        w.configure(
                            bg=new_bg,
                            fg=new_fg,
                            activebackground=hv,
                            activeforeground=new_fg,
                            highlightthickness=1 if is_dark else 0,
                            highlightbackground=pal["input_border"],
                        )
                        _attach_button_hover(w, new_bg, hv)
                    else:
                        new_bg = orig_bg
                        hv = _shift_hex(orig_bg, 16) if (rgb_b and _luminance(rgb_b) < 0.35) else _shift_hex(orig_bg, -18)
                        _attach_button_hover(w, orig_bg, hv)
            elif cls == "Scrollbar":
                w.configure(
                    bg=pal["sec_btn"],
                    troughcolor=pal["trough"],
                    activebackground=pal["gold"],
                    bd=0,
                    relief="flat",
                    highlightthickness=0,
                )
        except Exception:
            pass

        for ch in w.winfo_children():
            _walk(ch, orig_bg or parent_orig_bg, new_bg or parent_cur_bg)

    _walk(root, "#F2EFE9", pal["bg_canvas"])

    # تحديث ألوان مؤشر الشريط الجانبي والخط الذهبي المتحرك
    ind = getattr(gui, "_nav_indicator", None)
    if ind is not None:
        try:
            ind.configure(bg=pal["gold"])
        except Exception:
            pass
    swp = getattr(gui, "_top_sweep", None)
    if swp is not None:
        try:
            swp.configure(bg=pal["gold"])
            swp.place(relx=0.0, y=0, anchor="nw", relwidth=1.0, height=2)
            swp.lift()
        except Exception:
            pass
    swp_host = getattr(gui, "_top_sweep_host", None)
    if swp_host is not None:
        try:
            swp_host.configure(bg=pal["card_border"])
        except Exception:
            pass


def _place_sidebar_indicator(gui, target_idx: int, animate: bool = True) -> None:
    ind = getattr(gui, "_nav_indicator", None)
    btns = getattr(gui, "nav_buttons", []) or []
    sidebar = getattr(gui, "_sidebar_ref", None)
    if ind is None or sidebar is None or not (0 <= target_idx < len(btns)):
        return
    try:
        sidebar.update_idletasks()
        btn = btns[target_idx]
        ty = btn.winfo_y() + 5
        th = max(22, btn.winfo_height() - 10)
        if ty <= 5 or th <= 10:
            return
        cur_y = getattr(gui, "_nav_ind_y", None)
        if cur_y is None or not animate:
            gui._nav_ind_y = float(ty)
            ind.place(x=0, y=ty, width=4, height=th)
            ind.lift()
            return
        old_job = getattr(gui, "_nav_ind_job", None)
        if old_job:
            try:
                sidebar.after_cancel(old_job)
            except Exception:
                pass
        start_y = float(cur_y)
        steps = 11

        def _glide(i: int = 1) -> None:
            try:
                if not ind.winfo_exists():
                    return
                t = 1.0 - (1.0 - i / steps) ** 3
                ny = start_y + (ty - start_y) * t
                gui._nav_ind_y = ny
                ind.place(x=0, y=int(round(ny)), width=4, height=th)
                ind.lift()
                if i < steps:
                    gui._nav_ind_job = sidebar.after(12, lambda: _glide(i + 1))
                else:
                    gui._nav_ind_job = None
            except Exception:
                pass

        gui._nav_ind_job = sidebar.after(10, _glide)
    except Exception:
        pass


def _play_top_sweep(gui) -> None:
    swp = getattr(gui, "_top_sweep", None)
    if swp is None:
        return
    try:
        if swp.winfo_exists():
            swp.place(relx=0.0, y=0, anchor="nw", relwidth=1.0, height=2)
            swp.lift()
    except Exception:
        pass


def on_tab_changed(gui, index: int) -> None:
    _place_sidebar_indicator(gui, index, animate=True)
    _play_top_sweep(gui)


def install_animations(gui) -> None:
    """تركيب المؤشر الذهبي المنزلق وخط المسح العلوي وحلقات التركيز الذهبية وحركة التمرير."""
    if getattr(gui, "_anims_installed_v4", False):
        return
    gui._anims_installed_v4 = True

    sidebar = getattr(gui, "_sidebar_ref", None)
    if sidebar is not None:
        try:
            ind = tk.Frame(sidebar, bg=BRAND_LOCKED["gold"], width=4, bd=0)
            gui._nav_indicator = ind
            for idx, btn in enumerate(getattr(gui, "nav_buttons", []) or []):
                _attach_button_hover(
                    btn,
                    BRAND_LOCKED["nav_bg"],
                    BRAND_LOCKED["nav_hover"],
                    is_active_fn=lambda i=idx: getattr(gui, "active_tab_idx", 0) == i,
                )
            sidebar.after(120, lambda: _place_sidebar_indicator(gui, getattr(gui, "active_tab_idx", 0), animate=False))
        except Exception:
            pass

    # شريط المسح الذهبي الرفيع أسفل الشريط العلوي
    top_strip = getattr(gui, "_top_strip_ref", None)
    if top_strip is not None:
        try:
            host = tk.Frame(top_strip, bg=ACTIVE_PALETTE["card_border"], height=2, bd=0)
            host.pack(side="bottom", fill="x")
            swp = tk.Frame(host, bg=ACTIVE_PALETTE["gold"], height=2, bd=0)
            swp._is_top_sweep = True
            swp.place(relx=0.0, y=0, anchor="nw", relwidth=1.0, height=2)
            swp.lift()
            gui._top_sweep_host = host
            gui._top_sweep = swp
        except Exception:
            pass

    # حلقات التركيز الذهبية على حقول الإدخال
    def _bind_focus(w: tk.Misc) -> None:
        if w.winfo_class() == "Entry":
            try:
                w.bind(
                    "<FocusIn>",
                    lambda _e, ew=w: ew.configure(highlightthickness=1, highlightbackground=ACTIVE_PALETTE["gold"]),
                    add="+",
                )
                w.bind(
                    "<FocusOut>",
                    lambda _e, ew=w: ew.configure(highlightthickness=1, highlightbackground=ACTIVE_PALETTE["input_border"]),
                    add="+",
                )
            except Exception:
                pass
        for ch in w.winfo_children():
            _bind_focus(ch)

    _bind_focus(gui.root)


def apply_modern_theme(gui, ui_txt_fn=None) -> None:
    root = gui.root
    fam = _pick_modern_font(root, getattr(gui, "font_ui", "Tahoma"))
    gui.font_ui = fam
    _configure_ttk_styles(root, LIGHT_PALETTE)
    setup_window_branding(root, bg_hex=BRAND_LOCKED["nav_bg"], text_hex=BRAND_LOCKED["gold_soft"], border_hex=BRAND_LOCKED["side_border"])
    install_animations(gui)
    fade_in_window(root, target=1.0, step=0.16, delay_ms=14)


class ThemedMessageBox:
    """نوافذ منبثقة تجارية باتجاه RTL كامل وأيقونة برنامج حادة في شريط العنوان."""

    @staticmethod
    def _draw_badge(parent: tk.Misc, kind: str, bg_hex: str, accent_hex: str) -> tk.Canvas:
        cv = tk.Canvas(parent, width=30, height=30, bg=bg_hex, highlightthickness=0, bd=0)
        cv.create_oval(2, 2, 28, 28, fill=accent_hex, outline="")
        if kind == "error":
            cv.create_line(10, 10, 20, 20, fill="#FFFFFF", width=2.5, capstyle="round")
            cv.create_line(20, 10, 10, 20, fill="#FFFFFF", width=2.5, capstyle="round")
        elif kind == "warning":
            cv.create_line(15, 8, 15, 17, fill="#FFFFFF", width=2.6, capstyle="round")
            cv.create_oval(13.5, 20, 16.5, 23, fill="#FFFFFF", outline="")
        elif kind == "question":
            cv.create_text(15, 15, text="؟", fill="#FFFFFF", font=("Segoe UI", 12, "bold"))
        else:
            cv.create_oval(13.5, 8, 16.5, 11, fill="#FFFFFF", outline="")
            cv.create_line(15, 13.5, 15, 22, fill="#FFFFFF", width=2.6, capstyle="round")
        return cv

    @staticmethod
    def _show(kind: str, title: str, message: str, parent=None, yes_no: bool = False):
        pal = ACTIVE_PALETTE
        root = parent if parent is not None else tk._default_root
        win = tk.Toplevel(root)
        win.withdraw()
        win.title("رقمنة الكتب العربية")
        win.configure(bg=pal["card_bg"])
        win.resizable(False, False)
        if root is not None:
            win.transient(root)

        hdr = tk.Frame(win, bg=pal["nav_bg"], height=48)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        accent = pal["danger"] if kind == "error" else pal["gold"]
        badge = ThemedMessageBox._draw_badge(hdr, kind, pal["nav_bg"], accent)
        badge.pack(side="right", padx=(8, 16), pady=9)
        tk.Label(
            hdr,
            text=format_rtl_line(title),
            bg=pal["nav_bg"],
            fg=pal["gold_soft"],
            font=("Segoe UI", 10, "bold"),
            anchor="e",
            justify="right",
        ).pack(side="right", fill="y")
        tk.Frame(win, bg=accent, height=2).pack(fill="x")

        body = tk.Frame(win, bg=pal["card_bg"], padx=24, pady=18)
        body.pack(fill="both", expand=True)
        wrapped_msg = wrap_rtl_message(message, width=58)
        for ln in wrapped_msg.splitlines():
            if not ln.strip():
                tk.Frame(body, bg=pal["card_bg"], height=8).pack(fill="x")
                continue
            is_ltr_line = ln.startswith("\u202a")
            tk.Label(
                body,
                text=ln,
                bg=pal["card_bg"],
                fg=pal["muted"] if is_ltr_line else pal["text_main"],
                font=("Consolas" if is_ltr_line else "Segoe UI", 9 if is_ltr_line else 10),
                justify="left" if is_ltr_line else "right",
                anchor="w" if is_ltr_line else "e",
            ).pack(fill="x", pady=1)

        result = {"val": False if yes_no else "ok"}
        foot = tk.Frame(win, bg=pal["bg_canvas"], padx=16, pady=12)
        foot.pack(fill="x")

        def _close(val):
            result["val"] = val
            win.destroy()

        if yes_no:
            b_yes = tk.Button(
                foot, text=format_rtl_line("نعم"), command=lambda: _close(True),
                bg=pal["nav_bg"], fg="#FFFFFF", activebackground=pal["nav_active"],
                relief="flat", font=("Segoe UI", 9, "bold"), width=11, pady=5, cursor="hand2",
            )
            b_yes.pack(side="right", padx=(6, 0))
            _attach_button_hover(b_yes, pal["nav_bg"], pal["nav_active"])

            b_no = tk.Button(
                foot, text=format_rtl_line("إلغاء"), command=lambda: _close(False),
                bg=pal["sec_btn"], fg=pal["text_main"], activebackground=pal["sec_btn_hover"],
                relief="flat", font=("Segoe UI", 9), width=11, pady=5, cursor="hand2",
            )
            b_no.pack(side="right", padx=(6, 0))
            _attach_button_hover(b_no, pal["sec_btn"], pal["sec_btn_hover"])
        else:
            btn_bg = pal["danger"] if kind == "error" else pal["gold"]
            btn_hv = pal["danger_hover"] if kind == "error" else pal["gold_hover"]
            b_ok = tk.Button(
                foot, text=format_rtl_line("حسناً"), command=lambda: _close("ok"),
                bg=btn_bg, fg="#FFFFFF", activebackground=btn_hv,
                relief="flat", font=("Segoe UI", 9, "bold"), width=12, pady=5, cursor="hand2",
            )
            b_ok.pack(side="left")
            _attach_button_hover(b_ok, btn_bg, btn_hv)

        win.update_idletasks()
        w, h = max(430, min(680, win.winfo_reqwidth() + 12)), win.winfo_reqheight()
        if root is not None:
            rx = root.winfo_rootx() + (root.winfo_width() - w) // 2
            ry = root.winfo_rooty() + (root.winfo_height() - h) // 2
        else:
            rx = (win.winfo_screenwidth() - w) // 2
            ry = (win.winfo_screenheight() - h) // 2
        win.geometry(f"{w}x{h}+{max(40, rx)}+{max(40, ry)}")
        win.deiconify()
        setup_window_branding(
            win,
            bg_hex=pal["nav_bg"],
            text_hex=pal["gold_soft"],
            border_hex=pal["side_border"],
            apply_icon=True,
        )
        fade_in_window(win, target=1.0, step=0.22, delay_ms=14)
        win.grab_set()
        win.bind("<Escape>", lambda _e: _close(False if yes_no else "ok"))
        win.bind("<Return>", lambda _e: _close(True if yes_no else "ok"))
        win.wait_window()
        return result["val"]

    @classmethod
    def showinfo(cls, title: str, message: str, parent=None, **_kw):
        return cls._show("info", title, message, parent=parent, yes_no=False)

    @classmethod
    def showwarning(cls, title: str, message: str, parent=None, **_kw):
        return cls._show("warning", title, message, parent=parent, yes_no=False)

    @classmethod
    def showerror(cls, title: str, message: str, parent=None, **_kw):
        return cls._show("error", title, message, parent=parent, yes_no=False)

    @classmethod
    def askyesno(cls, title: str, message: str, parent=None, **_kw):
        return cls._show("question", title, message, parent=parent, yes_no=True)
