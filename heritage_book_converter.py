
# === V50_6_UI_WORD_TO_EPUB_START ===
try:
    import ui_word_to_epub_widget as _v50_ui_w2e
    _v50_ui_w2e.install_ui_hook()
except Exception as _v50_ui_err:
    print('[V50_UI_HOOK_WARN]', _v50_ui_err)
# === V50_6_UI_WORD_TO_EPUB_END ===

from pathlib import Path
import re
import textwrap
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import tkinter.font as tkfont
import traceback
import webbrowser

import pymupdf as fitz

import book_engine as be
from book_engine import (
    APP_VERSION,
    _DEFAULT_TOKENS_PER_PAGE,
    _TOKEN_PACKAGES,
    _USD_TO_KWD,
    _app_dir,
    estimate_book_tokens,
    generate_voucher_code,
    load_app_config,
    load_wallet,
    merge_book_batches,
    open_folder_in_explorer,
    redeem_voucher_code,
    run_book_conversion,
    save_app_config,
)
import pending_books_store as pbs
import ui_modern_theme
messagebox = ui_modern_theme.ThemedMessageBox
import app_updater

_MAX_TOKENS_PER_PAGE = getattr(be, "_MAX_TOKENS_PER_PAGE", 2500)
_API_USD_PER_1M = getattr(be, "_API_USD_PER_1M_TOKENS", 0.25)

AI_COMMERCIAL_NOTE = (
    "تتم عملية التفريغ والتنسيق آلياً عبر الذكاء الاصطناعي لتوفير الوقت والجهد؛ "
    "ونظراً لطبيعة المعالجة الآلية قد تظهر أحياناً فروق طباعية طفيفة في الصفحات "
    "الباهتة أو القديمة، لذا يُستحسن إلقاء نظرة مراجعة سريعة قبل الاعتماد النهائي."
)

_AR_DIGITS_MAP = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
_RLM = "\u200F"

_FONT_DISPLAY_TO_INTERNAL = {
    "Traditional Arabic": "Traditional Arabic",
    "Tahoma": "Tahoma",
    "Arial": "Arial",
}
_FONT_INTERNAL_TO_DISPLAY = {v: k for k, v in _FONT_DISPLAY_TO_INTERNAL.items()}


def _ar_digits(text: str) -> str:
    """تحويل الأرقام إلى أرقام عربية مع الحفاظ على المسارات والروابط."""
    if not text:
        return ""
    parts = re.split(r"([A-Za-z0-9_./:\\-]+)", str(text))
    out: list[str] = []
    for part in parts:
        if not part:
            continue
        if "\\" in part or "/" in part or "://" in part:
            out.append(part)
        elif re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]*", part):
            out.append(part)
        else:
            out.append(part.translate(_AR_DIGITS_MAP))
    return "".join(out)


def _ui_txt(text: str) -> str:
    """ضبط اتجاه السطر العربي (RLE+RLM) وعلامات الترقيم والأرقام (0-9)."""
    if not text:
        return ""
    return ui_modern_theme.format_rtl_text(text)


def _wrap_ar_lines(text: str, width: int = 72) -> list[str]:
    """تقسيم النص العربي إلى أسطر مستقلة مضبوطة الاتجاه تمنع التداخل."""
    lines: list[str] = []
    for raw_para in str(text).splitlines():
        clean = " ".join(raw_para.split())
        if not clean:
            continue
        wrapped = textwrap.wrap(
            ui_modern_theme.force_ltr_english_digits(clean),
            width=width,
            break_long_words=False,
            break_on_hyphens=False,
        )
        for ln in wrapped:
            formatted = _ui_txt(ln)
            if formatted:
                lines.append(formatted)
    return [ui_modern_theme.format_rtl_line(_ln) for _ln in lines]



def _pick_best_ui_font(root: tk.Tk) -> str:
    try:
        available = {f.lower(): f for f in tkfont.families(root)}
    except Exception:
        return "Segoe UI"
    for name in (
        "Tajawal",
        "Cairo",
        "IBM Plex Sans Arabic",
        "Almarai",
        "Segoe UI",
        "Tahoma",
    ):
        if name.lower() in available:
            return available[name.lower()]
    return "Segoe UI"


def _get_page_capacity(balance_tokens: int, life_tokens: int, life_pages: int) -> dict:
    if hasattr(be, "get_page_capacity"):
        return be.get_page_capacity(balance_tokens, life_tokens, life_pages)
    avg_tpp = (
        max(1200, min(2400, int(life_tokens / life_pages)))
        if life_pages >= 10 and life_tokens > 0
        else _DEFAULT_TOKENS_PER_PAGE
    )
    return {
        "guaranteed_pages": max(0, balance_tokens // _MAX_TOKENS_PER_PAGE),
        "estimated_pages": max(0, balance_tokens // avg_tpp),
        "avg_tokens_per_page": avg_tpp,
        "max_tokens_per_page": _MAX_TOKENS_PER_PAGE,
    }


def _get_100_pages_summary() -> dict:
    if hasattr(be, "get_100_pages_summary"):
        return be.get_100_pages_summary()
    avg_tok = 100 * _DEFAULT_TOKENS_PER_PAGE
    safe_tok = 100 * _MAX_TOKENS_PER_PAGE
    retail_usd = round((100 / 500.0) * 3.00, 2)
    return {
        "avg_tokens": avg_tok,
        "safe_tokens": safe_tok,
        "api_usd_avg": round((avg_tok / 1_000_000) * _API_USD_PER_1M, 3),
        "retail_usd": retail_usd,
        "retail_kwd": round(retail_usd * _USD_TO_KWD, 3),
    }



def _make_control_icon(kind: str, size: int = 18, color: str = "#FFFFFF"):
    """رسم أيقونات تحكم حادة وعالية الدقة (Stop / Pause / Play) بدون مشاكل خطوط ويندوز."""
    from PIL import Image, ImageDraw, ImageTk

    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    if kind == "stop":
        pad = int(s * 0.18)
        r = max(2, int(s * 0.12))
        draw.rounded_rectangle([pad, pad, s - pad, s - pad], radius=r, fill=color)
    elif kind == "pause":
        pad_y = int(s * 0.16)
        bar_w = int(s * 0.22)
        gap = int(s * 0.16)
        left1 = (s - (2 * bar_w + gap)) // 2
        left2 = left1 + bar_w + gap
        r = max(2, int(s * 0.08))
        draw.rounded_rectangle([left1, pad_y, left1 + bar_w, s - pad_y], radius=r, fill=color)
        draw.rounded_rectangle([left2, pad_y, left2 + bar_w, s - pad_y], radius=r, fill=color)
    elif kind == "play":
        pad_y = int(s * 0.15)
        pad_l = int(s * 0.22)
        pad_r = int(s * 0.16)
        pts = [(pad_l, pad_y), (pad_l, s - pad_y), (s - pad_r, s // 2)]
        draw.polygon(pts, fill=color)

    img = img.resize((size, size), Image.Resampling.LANCZOS)
    return ImageTk.PhotoImage(img)


def _attach_tooltip(widget, text: str) -> None:
    tip = {"win": None}

    def _show(_event=None):
        if tip["win"] is not None:
            return
        x = widget.winfo_rootx() + (widget.winfo_width() // 2) - 45
        y = widget.winfo_rooty() - 30
        tw = tk.Toplevel(widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{max(0, x)}+{max(0, y)}")
        lbl = tk.Label(
            tw,
            text=_ui_txt(text),
            bg="#142621",
            fg="#FFFFFF",
            font=("Segoe UI", 8),
            padx=8,
            pady=3,
            relief="flat",
        )
        lbl.pack()
        tip["win"] = tw

    def _hide(_event=None):
        tw = tip["win"]
        if tw is not None:
            try:
                tw.destroy()
            except Exception:
                pass
            tip["win"] = None

    widget.bind("<Enter>", _show, add="+")
    widget.bind("<Leave>", _hide, add="+")
    widget.bind("<ButtonPress>", _hide, add="+")



def _eta_to_ascii_digits(text: str) -> str:
    return str(text or "").translate(str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789"))


def _format_duration_ar(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h} س و {m} د"
    if m > 0:
        return f"{m} د و {s:02d} ث"
    return f"{s} ثانية"


def _format_mmss(seconds: float) -> str:
    sec = max(0, int(seconds))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


class BookConverterGUI:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.clean_ver = ui_modern_theme.to_english_digits(APP_VERSION.replace("Pro", "الاحترافي").strip())
        self.root.title(ui_modern_theme.to_english_digits(f"رقمنة وتحقيق الكتب العربية — الإصدار {self.clean_ver}"))
        self.root.geometry("1000x760")
        self.root.minsize(940, 720)
        self.root.resizable(True, True)

        self.bg_canvas = "#F2EFE9"
        self.nav_bg = "#12382D"
        self.nav_active = "#1D5A48"
        self.card_bg = "#FCFBF9"
        self.card_border = "#E2DCD0"
        self.line_soft = "#EFEAE0"
        self.tint_sand = "#F5F1E6"
        self.tint_mint = "#E9F3EE"
        self.emerald = "#165743"
        self.gold = "#B68927"
        self.gold_hover = "#9C731D"
        self.gold_soft = "#F2E3B6"
        self.notice_bg = "#FAF5E8"
        self.notice_border = "#E0CA96"
        self.notice_fg = "#4D3C15"
        self.danger = "#A63A3A"
        self.ink = "#202724"
        self.muted = "#5E6862"

        self.font_ui = _pick_best_ui_font(self.root)
        self.root.configure(bg=self.bg_canvas)

        cfg = load_app_config()
        self.cancel_event = threading.Event()
        self.pause_event = threading.Event()
        self.total_doc_pages = 0
        self.active_tab_idx = 0
        self.nav_buttons: list[tk.Button] = []
        self.page_frames: list[tk.Frame] = []

        self.pdf_var = tk.StringVar()
        self.out_var = tk.StringVar()
        self.total_pages_var = tk.StringVar(value=_ui_txt("لم يُختر كتاب بعد"))

        self.billing_mode = tk.StringVar(value="byok")
        self.api_key_var = tk.StringVar(value=cfg.get("api_key", ""))
        self.checkout_url_var = tk.StringVar(
            value=cfg.get("checkout_url", "https://aistudio.google.com/apikey")
        )
        self.workers_var = tk.IntVar(value=int(cfg.get("workers", 2)))
        self.show_key = False

        self.range_mode = tk.StringVar(value="all")
        self.from_page_var = tk.StringVar(value="١")
        self.to_page_var = tk.StringVar(value="٢٠")

        self.pdf_opt = tk.BooleanVar(value=True)
        self.epub_opt = tk.BooleanVar(value=True)
        self.kfx_opt = tk.BooleanVar(value=False)
        self.pdf_cover_var = tk.StringVar(value="")
        self.epub_cover_var = tk.StringVar(value="")
        self.kfx_cover_var = tk.StringVar(value="")
        self.ui_theme_var = tk.StringVar(value=cfg.get("ui_theme", "light"))
        self.ui_bg_var = tk.StringVar(value=cfg.get("ui_bg_custom", ""))
        self.open_out_after = tk.BooleanVar(value=True)

        self.pdf_size_var = tk.StringVar(value=cfg.get("pdf_page_size", "A5"))
        saved_font_internal = cfg.get("font_family", "Traditional Arabic")
        self.font_display_var = tk.StringVar(
            value=_FONT_INTERNAL_TO_DISPLAY.get(
                saved_font_internal, "Traditional Arabic"
            )
        )
        self.font_size_var = tk.IntVar(value=int(cfg.get("font_size_pt", 16)))
        self.stitch_var = tk.BooleanVar(value=bool(cfg.get("stitch_paragraphs", True)))
        self.skip_blank_var = tk.BooleanVar(
            value=bool(cfg.get("skip_blank_pages", True))
        )
        self.inline_pnum_var = tk.BooleanVar(
            value=bool(cfg.get("inline_page_markers", True))
        )

        self.kpi_pages_main = tk.StringVar()
        self.kpi_pages_sub = tk.StringVar()
        self.kpi_tokens_main = tk.StringVar()
        self.kpi_tokens_sub = tk.StringVar()
        self.estimate_banner_var = tk.StringVar(
            value=_ui_txt("اختر ملف كتاب لحساب التوكنز والتكلفة التقديرية قبل البدء")
        )
        self.voucher_var = tk.StringVar()

        self._setup_styles()
        self._build_layout()
        self._refresh_wallet_display()
        self._toggle_range_inputs()
        self._select_page(0)
        self._center_window()

    def _get_internal_font_family(self) -> str:
        return _FONT_DISPLAY_TO_INTERNAL.get(
            self.font_display_var.get(), "Traditional Arabic"
        )

    def _center_window(self) -> None:
        self.root.update_idletasks()
        w, h = 1000, 760
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(
            f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2)}"
        )
        self.root.deiconify()
        self.root.lift()

    def _setup_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Studio.Horizontal.TProgressbar",
            troughcolor="#E6E1D5",
            background=self.emerald,
            bordercolor=self.card_border,
            lightcolor=self.emerald,
            darkcolor=self.nav_bg,
            thickness=10,
        )
        style.configure(
            "TCombobox",
            fieldbackground="#FFFFFF",
            background=self.tint_sand,
            foreground=self.ink,
            padding=4,
        )

    def _make_rtl_paragraph(
        self,
        parent: tk.Widget,
        text: str,
        bg: str | None = None,
        fg: str | None = None,
        font_size: int = 9,
        bold: bool = False,
        width_chars: int = 72,
        padx: int = 8,
        pady: int = 6,
    ) -> tk.Frame:
        """عرض فقرة عربية كأسطر مستقلة تمنع التداخل أو انقلاب علامات الترقيم."""
        box_bg = bg or self.card_bg
        box_fg = fg or self.ink
        weight = "bold" if bold else "normal"
        holder = tk.Frame(parent, bg=box_bg, padx=padx, pady=pady)
        for line_txt in _wrap_ar_lines(text, width=width_chars):
            tk.Label(
                holder,
                text=line_txt,
                font=(self.font_ui, font_size, weight),
                bg=box_bg,
                fg=box_fg,
                anchor="e",
                justify=tk.RIGHT,
            ).pack(fill="x", anchor="e", pady=1)
        return holder

    def _make_card(
        self,
        parent: tk.Widget,
        title: str,
        badge_var: tk.StringVar | None = None,
        pady: int = 6,
    ) -> tk.Frame:
        card = tk.Frame(
            parent,
            bg=self.card_bg,
            highlightbackground=self.card_border,
            highlightthickness=1,
            bd=0,
        )
        card._is_card_box = True
        card.pack(fill="x", padx=20, pady=(pady, 0))
        _sh = tk.Frame(parent, bg="#D8D2C5", height=3, bd=0)
        _sh._is_card_shadow = True
        _sh.pack(fill="x", padx=(22, 18), pady=(0, pady))
        _ac = tk.Frame(card, bg=self.gold, height=2, bd=0)
        _ac._is_card_accent = True
        _ac.pack(fill="x")

        head = tk.Frame(card, bg=self.card_bg)
        head.pack(fill="x", padx=16, pady=(10, 6))

        _ct = tk.Label(
            head,
            text=_ui_txt(title),
            font=(self.font_ui, 10, "bold"),
            bg=self.card_bg,
            fg=self.nav_bg,
            anchor="e",
            justify=tk.RIGHT,
        )
        _ct._is_card_title = True
        _ct.pack(side="right")

        if badge_var is not None:
            _bd = tk.Label(
                head,
                textvariable=badge_var,
                font=(self.font_ui, 9, "bold"),
                bg=self.tint_mint,
                fg=self.emerald,
                padx=10,
                pady=2,
            )
            _bd._is_badge = True
            _bd.pack(side="left")

        tk.Frame(card, bg=self.line_soft, height=1).pack(fill="x", padx=16, pady=(0, 8))

        body = tk.Frame(card, bg=self.card_bg)
        body.pack(fill="x", padx=16, pady=(0, 12))
        return body

    def _build_layout(self) -> None:
        sidebar = tk.Frame(self.root, bg=self.nav_bg, width=225)
        self._sidebar_ref = sidebar
        sidebar.pack(side="right", fill="y")
        sidebar.pack_propagate(False)

        brand = tk.Frame(sidebar, bg=self.nav_bg)
        brand.pack(fill="x", padx=16, pady=(18, 12))
        try:
            _lp = Path(__file__).resolve().parent / "app_logo.png"
            if _lp.is_file():
                from PIL import Image as _PImg, ImageTk as _PImgTk
                self._brand_logo_img = _PImgTk.PhotoImage(_PImg.open(_lp).resize((46, 46), _PImg.Resampling.LANCZOS))
                tk.Label(brand, image=self._brand_logo_img, bg=self.nav_bg).pack(anchor="e", pady=(0, 6))
        except Exception:
            pass
        tk.Label(
            brand,
            text=_ui_txt("رقمنة الكتب العربية"),
            font=(self.font_ui, 13, "bold"),
            bg=self.nav_bg,
            fg="#FCFBF9",
            anchor="e",
            justify=tk.RIGHT,
        ).pack(anchor="e")
        tk.Label(
            brand,
            text=_ui_txt(f"إصدار النشر {self.clean_ver}"),
            font=(self.font_ui, 8, "bold"),
            bg=self.nav_bg,
            fg=self.gold_soft,
            anchor="e",
            justify=tk.RIGHT,
        ).pack(anchor="e", pady=(2, 0))

        tk.Frame(sidebar, bg=self.gold, height=2).pack(fill="x", padx=16, pady=(0, 14))

        menu_items = [
            "الرقمنة والترجمة",
            "تنسيق وإخراج الكتاب",
            "الرصيد والإعدادات",
            "الدليل والإرشادات",
            "كتب قيد الإنجاز",
            "المظهر والثيم",
        ]
        for idx, label in enumerate(menu_items):
            btn = tk.Button(
                sidebar,
                text=_ui_txt(label),
                command=lambda i=idx: self._select_page(i),
                font=(self.font_ui, 9, "bold"),
                relief="flat",
                bd=0,
                anchor="e",
                padx=16,
                pady=11,
                cursor="hand2",
            )
            btn.pack(fill="x", padx=10, pady=3)
            self.nav_buttons.append(btn)

        side_box = tk.Frame(sidebar, bg="#19483A", padx=12, pady=10)
        side_box.pack(side="bottom", fill="x", padx=12, pady=14)
        tk.Label(
            side_box,
            textvariable=self.kpi_pages_main,
            font=(self.font_ui, 9, "bold"),
            bg="#19483A",
            fg="#FCFBF9",
            anchor="e",
            justify=tk.RIGHT,
        ).pack(fill="x")
        tk.Label(
            side_box,
            textvariable=self.kpi_pages_sub,
            font=(self.font_ui, 8),
            bg="#19483A",
            fg=self.gold_soft,
            anchor="e",
            justify=tk.RIGHT,
        ).pack(fill="x", pady=(2, 8))
        tk.Button(
            side_box,
            text=_ui_txt("شحن التوكنز والباقات"),
            command=self._open_topup_dialog,
            bg=self.gold,
            fg="#FFFFFF",
            activebackground=self.gold_hover,
            activeforeground="#FFFFFF",
            relief="flat",
            font=(self.font_ui, 8, "bold"),
            pady=6,
            cursor="hand2",
        ).pack(fill="x")

        main_col = tk.Frame(self.root, bg=self.bg_canvas)
        main_col.pack(side="left", fill="both", expand=True)

        top_strip = tk.Frame(
            main_col,
            bg=self.card_bg,
            highlightbackground=self.card_border,
            highlightthickness=1,
            height=46,
        )
        self._top_strip_ref = top_strip
        top_strip.pack(fill="x", padx=20, pady=(14, 6))
        top_strip.pack_propagate(False)

        tk.Label(
            top_strip,
            textvariable=self.kpi_tokens_main,
            font=(self.font_ui, 9, "bold"),
            bg=self.card_bg,
            fg=self.nav_bg,
            anchor="e",
        ).pack(side="right", padx=14)
        tk.Label(
            top_strip,
            textvariable=self.kpi_tokens_sub,
            font=(self.font_ui, 8),
            bg=self.card_bg,
            fg=self.muted,
            anchor="e",
        ).pack(side="left", padx=14)

        self.page_host = tk.Frame(main_col, bg=self.bg_canvas)
        self.page_host.pack(fill="both", expand=True)

        p_convert = tk.Frame(self.page_host, bg=self.bg_canvas)
        p_format = tk.Frame(self.page_host, bg=self.bg_canvas)
        p_billing = tk.Frame(self.page_host, bg=self.bg_canvas)
        p_guide = tk.Frame(self.page_host, bg=self.bg_canvas)
        p_pending = tk.Frame(self.page_host, bg=self.bg_canvas)
        self.page_frames = [p_convert, p_format, p_billing, p_guide, p_pending]

        self._build_convert_page(p_convert)
        self._build_format_page(p_format)
        self._build_billing_page(p_billing)
        self._build_guide_page(p_guide)
        self._build_pending_page(p_pending)
        p_theme = tk.Frame(self.page_host, bg=self.bg_canvas)
        self._build_theme_page(p_theme)
        self.page_frames.append(p_theme)
        self.root.after(80, lambda: ui_modern_theme.apply_dynamic_theme(self, self.ui_theme_var.get(), self.ui_bg_var.get()))

        footer_card = tk.Frame(
            main_col,
            bg=self.notice_bg,
            highlightbackground=self.notice_border,
            highlightthickness=1,
        )
        footer_card.pack(fill="x", side="bottom", padx=20, pady=(4, 14))
        self._make_rtl_paragraph(
            footer_card,
            f"ملاحظة: {AI_COMMERCIAL_NOTE}",
            bg=self.notice_bg,
            fg=self.notice_fg,
            font_size=8,
            width_chars=84,
            padx=12,
            pady=5,
        ).pack(fill="x")

        ui_modern_theme.apply_modern_theme(self, _ui_txt)
        app_updater.attach_updater_ui(self, _ui_txt)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _select_page(self, index: int) -> None:
        self.active_tab_idx = index
        for idx, frame in enumerate(self.page_frames):
            frame.pack_forget()
            btn = self.nav_buttons[idx]
            if idx == index:
                btn.config(bg=self.nav_active, fg="#FFFFFF")
            else:
                btn.config(bg=self.nav_bg, fg="#DCE5E0")
        self.page_frames[index].pack(fill="both", expand=True)
        ui_modern_theme.on_tab_changed(self, index)
        if index == 4 and hasattr(self, "_refresh_pending_tab"):
            self._refresh_pending_tab()

    def _build_convert_page(self, parent: tk.Frame) -> None:
        f_files = self._make_card(
            parent, "الكتاب ومجلد الحفظ", badge_var=self.total_pages_var
        )

        r1 = tk.Frame(f_files, bg=self.card_bg)
        r1.pack(fill="x", pady=(0, 8))
        tk.Label(
            r1,
            text=_ui_txt("ملف الكتاب المصوّر:"),
            font=(self.font_ui, 9, "bold"),
            bg=self.card_bg,
            fg=self.ink,
            width=16,
            anchor="e",
        ).pack(side="right")
        tk.Entry(
            r1,
            textvariable=self.pdf_var,
            justify="right",
            bg="#FFFFFF",
            fg=self.ink,
            relief="solid",
            bd=1,
            font=(self.font_ui, 9),
        ).pack(side="right", fill="x", expand=True, padx=8, ipady=3)
        tk.Button(
            r1,
            text=_ui_txt("استعراض"),
            command=self._pick_pdf,
            width=10,
            bg=self.emerald,
            fg="#FFFFFF",
            relief="flat",
            font=(self.font_ui, 9, "bold"),
            cursor="hand2",
        ).pack(side="left")
        tk.Button(
            r1,
            text=_ui_txt("فتح المجلد"),
            command=self._open_pdf_folder,
            width=10,
            bg=self.tint_sand,
            fg=self.nav_bg,
            relief="flat",
            font=(self.font_ui, 9),
            cursor="hand2",
        ).pack(side="left", padx=(6, 0))

        r2 = tk.Frame(f_files, bg=self.card_bg)
        r2.pack(fill="x")
        tk.Label(
            r2,
            text=_ui_txt("مجلد المخرجات:"),
            font=(self.font_ui, 9, "bold"),
            bg=self.card_bg,
            fg=self.ink,
            width=16,
            anchor="e",
        ).pack(side="right")
        tk.Entry(
            r2,
            textvariable=self.out_var,
            justify="right",
            bg="#FFFFFF",
            fg=self.ink,
            relief="solid",
            bd=1,
            font=(self.font_ui, 9),
        ).pack(side="right", fill="x", expand=True, padx=8, ipady=3)
        tk.Button(
            r2,
            text=_ui_txt("اختيار"),
            command=self._pick_out,
            width=10,
            bg=self.emerald,
            fg="#FFFFFF",
            relief="flat",
            font=(self.font_ui, 9, "bold"),
            cursor="hand2",
        ).pack(side="left")
        tk.Button(
            r2,
            text=_ui_txt("فتح المجلد"),
            command=self._open_out_folder,
            width=10,
            bg=self.tint_sand,
            fg=self.nav_bg,
            relief="flat",
            font=(self.font_ui, 9),
            cursor="hand2",
        ).pack(side="left", padx=(6, 0))

        f_est = self._make_card(parent, "تقدير التوكنز والتكلفة")
        row_est = tk.Frame(f_est, bg=self.card_bg)
        row_est.pack(fill="x")
        tk.Label(
            row_est,
            textvariable=self.estimate_banner_var,
            font=(self.font_ui, 9, "bold"),
            bg=self.card_bg,
            fg=self.ink,
            anchor="e",
        ).pack(side="right", fill="x", expand=True)
        tk.Button(
            row_est,
            text=_ui_txt("فحص دقيق للكتاب"),
            command=self._run_estimate_clicked,
            bg=self.tint_mint,
            fg=self.nav_bg,
            relief="solid",
            bd=1,
            font=(self.font_ui, 9, "bold"),
            padx=12,
            pady=3,
            cursor="hand2",
        ).pack(side="left", padx=(0, 8))

        g100 = _get_100_pages_summary()
        g_txt = (
            f"تقدير كل ١٠٠ صفحة: {g100['avg_tokens']:,} توكن "
            f"(القدر المتيقن {g100['safe_tokens']:,} توكن) • "
            f"القيمة التقديرية: {g100['retail_kwd']:.3f} د.ك / {g100['retail_usd']:.2f} دولار"
        )
        tk.Label(
            f_est,
            text=_ui_txt(g_txt),
            font=(self.font_ui, 8),
            bg=self.tint_sand,
            fg=self.nav_bg,
            anchor="e",
            padx=10,
            pady=6,
        ).pack(fill="x", pady=(8, 0))

        f_opts = self._make_card(parent, "نطاق الصفحات وصيغ التصدير")
        row_p = tk.Frame(f_opts, bg=self.card_bg)
        row_p.pack(fill="x", pady=(0, 7))

        tk.Radiobutton(
            row_p,
            text=_ui_txt("الكتاب كاملاً دفعة واحدة"),
            variable=self.range_mode,
            value="all",
            command=self._toggle_range_inputs,
            bg=self.card_bg,
            activebackground=self.card_bg,
            font=(self.font_ui, 9, "bold"),
            fg=self.nav_bg,
        ).pack(side="right")

        tk.Radiobutton(
            row_p,
            text=_ui_txt("نطاق صفحات:"),
            variable=self.range_mode,
            value="range",
            command=self._toggle_range_inputs,
            bg=self.card_bg,
            activebackground=self.card_bg,
            font=(self.font_ui, 9),
            fg=self.ink,
        ).pack(side="right", padx=(18, 6))

        tk.Label(
            row_p,
            text=_ui_txt("من"),
            font=(self.font_ui, 9),
            bg=self.card_bg,
            fg=self.muted,
        ).pack(side="right", padx=(4, 4))
        self.from_entry = tk.Entry(
            row_p,
            textvariable=self.from_page_var,
            width=6,
            justify="center",
            relief="solid",
            bd=1,
        )
        self.from_entry.pack(side="right", padx=(2, 10))
        self.from_entry.bind("<KeyRelease>", lambda _e: self._quick_update_estimate_label())

        tk.Label(
            row_p,
            text=_ui_txt("إلى"),
            font=(self.font_ui, 9),
            bg=self.card_bg,
            fg=self.muted,
        ).pack(side="right", padx=(4, 4))
        self.to_entry = tk.Entry(
            row_p,
            textvariable=self.to_page_var,
            width=6,
            justify="center",
            relief="solid",
            bd=1,
        )
        self.to_entry.pack(side="right", padx=2)
        self.to_entry.bind("<KeyRelease>", lambda _e: self._quick_update_estimate_label())

        row_f = tk.Frame(f_opts, bg=self.card_bg)
        row_f.pack(fill="x")
        for lbl_txt, var_obj, cov_var in (
            ("نسخة طباعية (PDF)", self.pdf_opt, self.pdf_cover_var),
            ("كتاب إلكتروني (EPUB)", self.epub_opt, self.epub_cover_var),
            ("كتاب كيندل (KFX)", self.kfx_opt, self.kfx_cover_var),
        ):
            col_f = tk.Frame(row_f, bg=self.card_bg)
            col_f.pack(side="right", padx=(0, 18))
            cov_bar = tk.Frame(col_f, bg=self.card_bg)
            cov_bar.pack(anchor="e", pady=(0, 3))
            btn_add_cov = tk.Button(
                cov_bar,
                text=_ui_txt("إضافة غلاف"),
                command=lambda cv=cov_var: self._pick_format_cover(cv),
                bg="#E9EFED",
                fg=self.ink,
                relief="flat",
                font=(self.font_ui, 8),
                padx=8,
                pady=1,
                cursor="hand2",
            )
            btn_add_cov.pack(side="right")
            btn_clr_cov = tk.Button(
                cov_bar,
                text="✕",
                command=lambda cv=cov_var: cv.set(""),
                bg=self.card_bg,
                fg="#C04444",
                relief="flat",
                font=(self.font_ui, 8, "bold"),
                padx=3,
                pady=1,
                cursor="hand2",
            )
            disp_cov_var = tk.StringVar(value="")
            lbl_cov = tk.Label(
                cov_bar,
                textvariable=disp_cov_var,
                bg=self.card_bg,
                fg=self.muted,
                font=(self.font_ui, 7),
                anchor="e",
            )

            def _sync_cov_ui(*_a, cv=cov_var, dv=disp_cov_var, bx=btn_clr_cov, lb=lbl_cov, ba=btn_add_cov) -> None:
                raw_p = str(cv.get() or "").strip()
                if raw_p:
                    nm = Path(raw_p).name
                    if len(nm) > 16:
                        nm = nm[:14] + "…"
                    dv.set(ui_modern_theme.to_english_digits(nm))
                    ba.config(text=_ui_txt("تغيير الغلاف"))
                    if not bx.winfo_manager():
                        bx.pack(side="right", padx=(3, 0))
                    if not lb.winfo_manager():
                        lb.pack(side="right", padx=(4, 0))
                else:
                    dv.set("")
                    ba.config(text=_ui_txt("إضافة غلاف"))
                    bx.pack_forget()
                    lb.pack_forget()

            cov_var.trace_add("write", _sync_cov_ui)
            _sync_cov_ui()
            tk.Checkbutton(
                col_f,
                text=_ui_txt(lbl_txt),
                variable=var_obj,
                bg=self.card_bg,
                activebackground=self.card_bg,
                font=(self.font_ui, 9, "bold"),
                fg=self.ink,
            ).pack(anchor="e")

        tk.Checkbutton(
            row_f,
            text=_ui_txt("فتح المجلد بعد الانتهاء"),
            variable=self.open_out_after,
            bg=self.card_bg,
            activebackground=self.card_bg,
            fg=self.nav_bg,
            font=(self.font_ui, 9, "bold"),
        ).pack(side="left")

        btn_row = tk.Frame(parent, bg=self.bg_canvas)
        btn_row.pack(fill="x", padx=20, pady=(6, 4))

        self.btn = tk.Button(
            btn_row,
            text=_ui_txt("بدء الرقمنة"),
            font=(self.font_ui, 10, "bold"),
            bg=self.nav_bg,
            fg="#FFFFFF",
            activebackground=self.emerald,
            activeforeground="#FFFFFF",
            relief="flat",
            width=22,
            pady=7,
            cursor="hand2",
            command=self._start,
        )
        self.btn.pack(side="right")

        self.translate_btn = tk.Button(
            btn_row,
            text=_ui_txt("بدء الترجمة"),
            font=(self.font_ui, 10, "bold"),
            bg=self.gold,
            fg="#FFFFFF",
            activebackground=self.gold_hover,
            activeforeground="#FFFFFF",
            relief="flat",
            width=18,
            pady=7,
            cursor="hand2",
            command=self._start_inline_translation,
        )
        self.translate_btn.pack(side="right", padx=(0, 8))

        self._icon_stop = _make_control_icon("stop", size=16, color="#FFFFFF")
        self._icon_pause = _make_control_icon("pause", size=16, color="#FFFFFF")
        self._icon_play = _make_control_icon("play", size=16, color="#FFFFFF")

        self.stop_btn = tk.Button(
            btn_row,
            image=self._icon_stop,
            bg="#C0392B",
            activebackground="#922B21",
            relief="flat",
            bd=0,
            width=40,
            height=34,
            state="disabled",
            cursor="hand2",
            command=self._request_stop,
        )
        self.stop_btn.pack(side="right", padx=(8, 4))
        _attach_tooltip(self.stop_btn, "إيقاف كامل آمن")

        self.pause_btn = tk.Button(
            btn_row,
            image=self._icon_pause,
            bg="#D68910",
            activebackground="#B9770E",
            relief="flat",
            bd=0,
            width=40,
            height=34,
            state="disabled",
            cursor="hand2",
            command=self._request_pause,
        )
        self.pause_btn.pack(side="right", padx=4)
        _attach_tooltip(self.pause_btn, "إيقاف مؤقت")

        self.resume_btn = tk.Button(
            btn_row,
            image=self._icon_play,
            bg="#1E8449",
            activebackground="#145A32",
            relief="flat",
            bd=0,
            width=40,
            height=34,
            state="disabled",
            cursor="hand2",
            command=self._request_resume,
        )
        self.resume_btn.pack(side="right", padx=4)
        _attach_tooltip(self.resume_btn, "استئناف الرقمنة")

        self.merge_btn = tk.Button(
            btn_row,
            text=_ui_txt("دمج الدفعات في كتاب واحد"),
            font=(self.font_ui, 9, "bold"),
            bg=self.card_bg,
            fg=self.nav_bg,
            relief="solid",
            bd=1,
            width=22,
            pady=7,
            cursor="hand2",
            command=self._start_merge,
        )
        self.merge_btn.pack(side="left")
        tk.Label(
            parent,
            text=_ui_txt('يجمع الصفحات المحوّلة سابقاً على دفعات في ملف واحد دون استهلاك توكنز.'),
            font=(self.font_ui, 8),
            bg=self.bg_canvas,
            fg='#5E6D67',
            anchor='w',
        ).pack(fill='x', padx=20, pady=(0, 4))

        prog_box = tk.Frame(parent, bg=self.bg_canvas)
        prog_box.pack(fill="both", expand=True, padx=20, pady=(2, 4))

        self.bar = ttk.Progressbar(
            prog_box, style="Studio.Horizontal.TProgressbar", mode="determinate"
        )
        self.bar.pack(fill="x", pady=(2, 4))

        self.status = tk.Label(
            prog_box,
            text=_ui_txt("جاهز لبدء التحويل"),
            font=(self.font_ui, 9),
            bg=self.bg_canvas,
            fg=self.muted,
            anchor="e",
        )
        self.status.pack(fill="x", pady=(0, 3))
        self.eta_label = tk.Label(
            self.status.master,
            text='',
            font=(self.font_ui, 8, 'bold'),
            bg=self.bg_canvas,
            fg='#1E5B45',
            anchor='e',
        )
        self.eta_label.pack(fill='x', padx=20, pady=(0, 4))

        self.log_box = tk.Text(
            prog_box,
            height=3,
            font=(self.font_ui, 8),
            bg=self.card_bg,
            fg=self.ink,
            relief="solid",
            bd=1,
            highlightbackground=self.card_border,
            state="disabled",
            padx=10,
            pady=4,
        )
        self.log_box.tag_configure("rtl", justify="right")
        self.log_box.pack(fill="both", expand=True)

    def _build_format_page(self, parent: tk.Frame) -> None:
        f_pdf = self._make_card(parent, "المقاس الطباعي والخطوط")

        r1 = tk.Frame(f_pdf, bg=self.card_bg)
        r1.pack(fill="x", pady=6)
        tk.Label(
            r1,
            text=_ui_txt("مقاس الصفحة:"),
            font=(self.font_ui, 9, "bold"),
            bg=self.card_bg,
            fg=self.ink,
            width=16,
            anchor="e",
        ).pack(side="right")
        tk.Radiobutton(
            r1,
            text=_ui_txt("مقاس الكتب القياسي A5 (١٤٨ × ٢١٠ مم)"),
            variable=self.pdf_size_var,
            value="A5",
            bg=self.card_bg,
            activebackground=self.card_bg,
            font=(self.font_ui, 9),
        ).pack(side="right", padx=10)
        tk.Radiobutton(
            r1,
            text=_ui_txt("مقاس الورق الكبير A4 (٢١٠ × ٢٩٧ مم)"),
            variable=self.pdf_size_var,
            value="A4",
            bg=self.card_bg,
            activebackground=self.card_bg,
            font=(self.font_ui, 9),
        ).pack(side="right", padx=10)

        r2 = tk.Frame(f_pdf, bg=self.card_bg)
        r2.pack(fill="x", pady=6)
        tk.Label(
            r2,
            text=_ui_txt("خط المتن الرئيسي:"),
            font=(self.font_ui, 9, "bold"),
            bg=self.card_bg,
            fg=self.ink,
            width=16,
            anchor="e",
        ).pack(side="right")
        ttk.Combobox(
            r2,
            textvariable=self.font_display_var,
            values=list(_FONT_DISPLAY_TO_INTERNAL.keys()),
            state="readonly",
            width=22,
            justify="right",
        ).pack(side="right", padx=10)

        tk.Label(
            r2,
            text=_ui_txt("حجم الخط:"),
            font=(self.font_ui, 9, "bold"),
            bg=self.card_bg,
            fg=self.ink,
        ).pack(side="right", padx=(16, 6))
        tk.Spinbox(
            r2,
            from_=12,
            to=19,
            textvariable=self.font_size_var,
            width=5,
            justify="center",
        ).pack(side="right")

        f_edit = self._make_card(parent, "خيارات التنسيق التلقائي")
        for txt, var in (
            (
                "دمج الفقرات المقطوعة بين الصفحات تلقائياً لانسيابية القراءة.",
                self.stitch_var,
            ),
            (
                "تخطي الصفحات البيضاء الفارغة محلياً لتوفير التوكنز والوقت.",
                self.skip_blank_var,
            ),
            (
                "إظهار رقم الصفحة الأصلية داخل المتن للتوثيق عند الحاجة.",
                self.inline_pnum_var,
            ),
        ):
            tk.Checkbutton(
                f_edit,
                text=_ui_txt(txt),
                variable=var,
                bg=self.card_bg,
                activebackground=self.card_bg,
                font=(self.font_ui, 9),
                fg=self.ink,
            ).pack(anchor="e", pady=4)

        tk.Button(
            parent,
            text=_ui_txt("حفظ إعدادات التنسيق"),
            command=self._save_all_settings,
            bg=self.nav_bg,
            fg="#FFFFFF",
            relief="flat",
            font=(self.font_ui, 10, "bold"),
            padx=22,
            pady=7,
            cursor="hand2",
        ).pack(pady=14)

    def _build_billing_page(self, parent: tk.Frame) -> None:
        f_mode = self._make_card(parent, "نظام الرصيد ومحرك المعالجة")

        tk.Radiobutton(
            f_mode,
            text=_ui_txt("الوضع المباشر بمفتاحك الشخصي — استخدام مباشر لمفتاح جيميناي مع عداد يومي (التلقائي)"),
            variable=self.billing_mode,
            value="byok",
            command=self._refresh_wallet_display,
            bg=self.card_bg,
            activebackground=self.card_bg,
            fg=self.nav_bg,
            font=(self.font_ui, 9, "bold"),
        ).pack(anchor="e", pady=2)

        tk.Radiobutton(
            f_mode,
            text=_ui_txt("نظام محفظة التوكنز — متابعة الرصيد المضمون والشحن عبر الباقات والأكواد"),
            variable=self.billing_mode,
            value="wallet",
            command=self._refresh_wallet_display,
            bg=self.card_bg,
            activebackground=self.card_bg,
            fg=self.ink,
            font=(self.font_ui, 9),
        ).pack(anchor="e", pady=(0, 6))

        tk.Label(
            f_mode,
            text=_ui_txt("جودة التفريغ والتنسيق والسرعة متطابقة تماماً في النظامين؛ والفرق إداري فقط في طريقة متابعة الرصيد."),
            font=(self.font_ui, 8),
            bg=self.tint_mint,
            fg=self.nav_bg,
            anchor="e",
            padx=10,
            pady=5,
        ).pack(fill="x", pady=(0, 8))

        r_eng = tk.Frame(f_mode, bg=self.card_bg)
        r_eng.pack(fill="x", pady=2)
        tk.Label(
            r_eng,
            text=_ui_txt("محرك التفريغ: الذكاء الاصطناعي السحابي"),
            font=(self.font_ui, 9, "bold"),
            bg=self.card_bg,
            fg=self.nav_bg,
        ).pack(side="right", padx=(0, 4))

        for val, lbl in ((6, "فائقة (٦)"), (4, "سريعة (٤)"), (2, "متوازنة (٢)")):
            tk.Radiobutton(
                r_eng,
                text=_ui_txt(lbl),
                variable=self.workers_var,
                value=val,
                bg=self.card_bg,
                activebackground=self.card_bg,
                font=(self.font_ui, 8, "bold"),
                fg=self.muted,
            ).pack(side="left", padx=4)
        tk.Label(
            r_eng,
            text=_ui_txt("السرعة:"),
            font=(self.font_ui, 9, "bold"),
            bg=self.card_bg,
            fg=self.ink,
        ).pack(side="left", padx=(0, 4))

        f_api = self._make_card(parent, "مفتاح الاتصال وبوابة الدفع")
        r_key = tk.Frame(f_api, bg=self.card_bg)
        r_key.pack(fill="x", pady=4)
        tk.Label(
            r_key,
            text=_ui_txt("مفتاح الاتصال السحابي:"),
            font=(self.font_ui, 9, "bold"),
            bg=self.card_bg,
            fg=self.ink,
            width=19,
            anchor="e",
        ).pack(side="right")
        self.api_entry = tk.Entry(
            r_key,
            textvariable=self.api_key_var,
            show="*",
            justify="left",
            relief="solid",
            bd=1,
        )
        self.api_entry.pack(side="right", fill="x", expand=True, padx=8, ipady=3)
        tk.Button(
            r_key,
            text=_ui_txt("حفظ الكل"),
            command=self._save_all_settings,
            bg=self.nav_bg,
            fg="#FFFFFF",
            relief="flat",
            font=(self.font_ui, 9, "bold"),
            width=10,
            cursor="hand2",
        ).pack(side="left")
        self.toggle_key_btn = tk.Button(
            r_key,
            text=_ui_txt("إظهار"),
            command=self._toggle_show_key,
            width=7,
            bg=self.tint_sand,
            fg=self.nav_bg,
            relief="flat",
            font=(self.font_ui, 9),
            cursor="hand2",
        )
        self.toggle_key_btn.pack(side="left", padx=(6, 0))

        r_url = tk.Frame(f_api, bg=self.card_bg)
        r_url.pack(fill="x", pady=4)
        tk.Label(
            r_url,
            text=_ui_txt("رابط الدفع أو الفوترة:"),
            font=(self.font_ui, 9, "bold"),
            bg=self.card_bg,
            fg=self.ink,
            width=19,
            anchor="e",
        ).pack(side="right")
        tk.Entry(
            r_url, textvariable=self.checkout_url_var, justify="left", relief="solid", bd=1
        ).pack(side="right", fill="x", expand=True, padx=(8, 0), ipady=3)

        f_vouch = self._make_card(parent, "شحن الرصيد بكود التفعيل")
        r_v = tk.Frame(f_vouch, bg=self.card_bg)
        r_v.pack(fill="x", pady=4)
        tk.Label(
            r_v,
            text=_ui_txt("كود الشحن:"),
            font=(self.font_ui, 9, "bold"),
            bg=self.card_bg,
            fg=self.ink,
            width=19,
            anchor="e",
        ).pack(side="right")
        tk.Entry(
            r_v,
            textvariable=self.voucher_var,
            justify="center",
            relief="solid",
            bd=1,
            font=(self.font_ui, 9, "bold"),
        ).pack(side="right", fill="x", expand=True, padx=8, ipady=3)
        tk.Button(
            r_v,
            text=_ui_txt("تفعيل الكود"),
            command=self._redeem_clicked,
            bg=self.gold,
            fg="#FFFFFF",
            relief="flat",
            font=(self.font_ui, 9, "bold"),
            width=11,
            cursor="hand2",
        ).pack(side="left")
        tk.Button(
            r_v,
            text=_ui_txt("توليد كود للعملاء"),
            command=self._generate_owner_code,
            bg=self.tint_sand,
            fg=self.nav_bg,
            relief="flat",
            font=(self.font_ui, 8, "bold"),
            width=14,
            cursor="hand2",
        ).pack(side="left", padx=(6, 0))

        r_demo = tk.Frame(f_vouch, bg=self.card_bg)
        r_demo.pack(fill="x", pady=(4, 0))
        tk.Label(
            r_demo,
            text=_ui_txt("للتجربة الفورية يمكنك تعبئة كود التجربة لإضافة ٨٥٠,٠٠٠ توكن (نحو ٥٠٠ صفحة)."),
            font=(self.font_ui, 8),
            bg=self.card_bg,
            fg=self.muted,
            anchor="e",
        ).pack(side="right")
        tk.Button(
            r_demo,
            text=_ui_txt("تعبئة كود التجربة"),
            command=lambda: self.voucher_var.set("DEMO-500P"),
            bg=self.tint_mint,
            fg=self.nav_bg,
            relief="flat",
            font=(self.font_ui, 8, "bold"),
            padx=8,
            pady=2,
            cursor="hand2",
        ).pack(side="left")

    def _build_pending_page(self, parent: tk.Frame) -> None:
        ds = pbs.get_daily_status()
        self.pending_limit_var = tk.StringVar(value=str(ds["limit"]))
        self.pending_used_var = tk.StringVar(value=str(ds["used"]))
        self.pending_enforce_var = tk.BooleanVar(value=ds["enforce"])
        self.pending_summary_var = tk.StringVar(value="")

        wrap = tk.Frame(parent, bg=self.bg_canvas)
        wrap.pack(fill="both", expand=True, padx=20, pady=8)

        # بطاقة إعدادات السقف اليومي
        cfg_card = tk.Frame(
            wrap,
            bg=self.card_bg,
            highlightbackground=self.card_border,
            highlightthickness=1,
            padx=14,
            pady=12,
        )
        cfg_card.pack(fill="x", pady=(0, 10))

        hdr_row = tk.Frame(cfg_card, bg=self.card_bg)
        hdr_row.pack(fill="x")
        tk.Label(
            hdr_row,
            text=_ui_txt("كتب قيد الإنجاز والحد اليومي"),
            font=(self.font_ui, 11, "bold"),
            bg=self.card_bg,
            fg=self.nav_bg,
            anchor="e",
        ).pack(side="right")
        tk.Label(
            hdr_row,
            textvariable=self.pending_summary_var,
            font=(self.font_ui, 8, "bold"),
            bg=self.card_bg,
            fg=self.gold,
            anchor="w",
        ).pack(side="left")

        ctrl_row = tk.Frame(cfg_card, bg=self.card_bg)
        ctrl_row.pack(fill="x", pady=(10, 6))

        tk.Checkbutton(
            ctrl_row,
            text=_ui_txt("إيقاف التحويل الكامل تلقائياً عند بلوغ الحد اليومي"),
            variable=self.pending_enforce_var,
            command=self._save_pending_settings,
            bg=self.card_bg,
            activebackground=self.card_bg,
            fg=self.nav_bg,
            font=(self.font_ui, 9, "bold"),
            cursor="hand2",
        ).pack(side="right")

        tk.Label(
            ctrl_row,
            text=_ui_txt("السقف اليومي:"),
            font=(self.font_ui, 9),
            bg=self.card_bg,
            fg=self.nav_bg,
        ).pack(side="right", padx=(16, 4))
        tk.Entry(
            ctrl_row,
            textvariable=self.pending_limit_var,
            width=6,
            justify="center",
            font=(self.font_ui, 9, "bold"),
        ).pack(side="right", padx=(0, 8))

        tk.Label(
            ctrl_row,
            text=_ui_txt("المحول اليوم:"),
            font=(self.font_ui, 9),
            bg=self.card_bg,
            fg=self.nav_bg,
        ).pack(side="right", padx=(8, 4))
        tk.Entry(
            ctrl_row,
            textvariable=self.pending_used_var,
            width=6,
            justify="center",
            font=(self.font_ui, 9, "bold"),
        ).pack(side="right", padx=(0, 8))

        tk.Button(
            ctrl_row,
            text=_ui_txt("حفظ الإعداد"),
            command=self._save_pending_settings,
            bg=self.nav_bg,
            fg="#FFFFFF",
            activebackground=self.nav_active,
            activeforeground="#FFFFFF",
            relief="flat",
            font=(self.font_ui, 8, "bold"),
            padx=12,
            pady=4,
            cursor="hand2",
        ).pack(side="left", padx=(0, 6))



        act_row = tk.Frame(cfg_card, bg=self.card_bg)
        act_row.pack(fill="x", pady=(6, 0))

        self._make_rtl_paragraph(
            act_row,
            "ملاحظة: الكتب التي تبدأ بتحويلها كاملاً (دون تحديد نطاق صفحات تجريبي) تُحفظ هنا تلقائياً عند التوقف أو بلوغ الحد اليومي لتكملها في اليوم التالي دون إعادة استهلاك التوكنز.",
            bg=self.card_bg,
            fg=self.muted,
            font_size=8,
            width_chars=74,
            padx=0,
            pady=2,
        ).pack(side="right", fill="x", expand=True)

        tk.Button(
            act_row,
            text=_ui_txt("تحديث القائمة"),
            command=self._refresh_pending_tab,
            bg="#EAE6DC",
            fg=self.nav_bg,
            relief="flat",
            font=(self.font_ui, 8, "bold"),
            padx=10,
            pady=5,
            cursor="hand2",
        ).pack(side="left", padx=(6, 0))

        tk.Button(
            act_row,
            text=_ui_txt("إضافة كتاب يدوياً"),
            command=self._add_pending_manual,
            bg="#EAE6DC",
            fg=self.nav_bg,
            relief="flat",
            font=(self.font_ui, 8, "bold"),
            padx=10,
            pady=5,
            cursor="hand2",
        ).pack(side="left", padx=(6, 0))

        # منطقة قائمة الكتب القابلة للتمرير
        list_host = tk.Frame(
            wrap,
            bg=self.bg_canvas,
            highlightbackground=self.card_border,
            highlightthickness=1,
        )
        list_host.pack(fill="both", expand=True)

        self.pending_canvas = tk.Canvas(list_host, bg=self.bg_canvas, highlightthickness=0)
        sb = tk.Scrollbar(list_host, orient="vertical", command=self.pending_canvas.yview)
        self.pending_list_frame = tk.Frame(self.pending_canvas, bg=self.bg_canvas)
        win_id = self.pending_canvas.create_window((0, 0), window=self.pending_list_frame, anchor="nw")
        self.pending_canvas.configure(yscrollcommand=sb.set)

        self.pending_list_frame.bind(
            "<Configure>",
            lambda _e: self.pending_canvas.configure(scrollregion=self.pending_canvas.bbox("all")),
        )
        self.pending_canvas.bind(
            "<Configure>",
            lambda e: self.pending_canvas.itemconfigure(win_id, width=e.width),
        )
        sb.pack(side="left", fill="y")
        self.pending_canvas.pack(side="right", fill="both", expand=True)

        self._refresh_pending_tab()

    def _save_pending_settings(self) -> None:
        limit = max(1, pbs.to_int_safe(self.pending_limit_var.get(), 150))
        used = max(0, pbs.to_int_safe(self.pending_used_var.get(), 0))
        enforce = bool(self.pending_enforce_var.get())
        pbs.set_daily_settings(limit, enforce)
        pbs.set_today_usage(used)
        self.pending_limit_var.set(str(limit))
        self.pending_used_var.set(str(used))
        self._refresh_pending_tab()

    def _reset_today_counter(self) -> None:
        pbs.set_today_usage(0)
        self.pending_used_var.set("0")
        self._refresh_pending_tab()

    def _add_pending_manual(self) -> None:
        from tkinter import filedialog

        pdf = filedialog.askopenfilename(
            parent=self.root,
            title=_ui_txt("اختر ملف الكتاب PDF"),
            filetypes=[
                ("جميع الكتب المدعومة (PDF, DOCX, EPUB)", "*.pdf *.docx *.epub"),
                ("ملفات الكتب المصورة (PDF)", "*.pdf"),
                ("ملفات وورد منسقة (DOCX)", "*.docx"),
                ("كتب إلكترونية (EPUB)", "*.epub"),
                ("كل الملفات", "*.*"),
            ],
        )
        if not pdf:
            return
        out = filedialog.askdirectory(
            parent=self.root,
            title=_ui_txt("اختر مجلد المخرجات الذي يحتوي على _work"),
        )
        if not out:
            return
        pbs.upsert_pending_book(pdf, out, status_note="أُضيف يدوياً للاستكمال")
        self._refresh_pending_tab()

    def _refresh_pending_tab(self) -> None:
        if not hasattr(self, "pending_list_frame"):
            return
        ds = pbs.get_daily_status()
        self.pending_limit_var.set(str(ds["limit"]))
        self.pending_used_var.set(str(ds["used"]))
        self.pending_enforce_var.set(ds["enforce"])
        self.pending_summary_var.set(
            _ui_txt(
                ""
            )
        )

        books = pbs.list_pending_books(rescan=True)
        if len(self.nav_buttons) > 4:
            badge = (
                f"كتب قيد الإنجاز ({ui_modern_theme.to_english_digits(str(len(books)))})"
                if books
                else "كتب قيد الإنجاز"
            )
            self.nav_buttons[4].config(text=_ui_txt(badge))

        for child in self.pending_list_frame.winfo_children():
            child.destroy()

        if not books:
            empty = tk.Frame(
                self.pending_list_frame,
                bg=self.card_bg,
                highlightbackground=self.card_border,
                highlightthickness=1,
                padx=20,
                pady=28,
            )
            empty.pack(fill="x", padx=12, pady=14)
            tk.Label(
                empty,
                text=_ui_txt("لا توجد كتب غير مكتملة حالياً."),
                font=(self.font_ui, 10, "bold"),
                bg=self.card_bg,
                fg=self.muted,
                anchor="center",
            ).pack(fill="x")
            return

        for b in books:
            total = int(b.get("total_pages") or 0)
            cached = int(b.get("cached_pages") or 0)
            rem = max(0, total - cached) if total > 0 else 0
            pct = int(round((cached / total) * 100)) if total > 0 else 0
            pct = max(0, min(100, pct))
            failed = int(b.get("failed_count") or 0)

            card = tk.Frame(
                self.pending_list_frame,
                bg=self.card_bg,
                highlightbackground=self.card_border,
                highlightthickness=1,
                padx=14,
                pady=12,
            )
            card.pack(fill="x", padx=12, pady=6)

            top = tk.Frame(card, bg=self.card_bg)
            top.pack(fill="x")
            title_txt = str(b.get("title") or "كتاب")
            if len(title_txt) > 68:
                title_txt = title_txt[:68] + "..."
            tk.Label(
                top,
                text=_ui_txt(title_txt),
                font=(self.font_ui, 10, "bold"),
                bg=self.card_bg,
                fg=("#F3EFE6" if sum(int(self.card_bg.lstrip("#")[i:i+2], 16) for i in (0, 2, 4)) < 380 else "#1B3B2B"),
                anchor="e",
                justify=tk.RIGHT,
            ).pack(side="right")

            note = str(b.get("status_note") or "جاهز للاستكمال")
            tk.Label(
                top,
                text=_ui_txt(note),
                font=(self.font_ui, 8, "bold"),
                bg=self.card_bg,
                fg=self.gold,
                anchor="w",
            ).pack(side="left")

            unit_lbl = "مقطع" if b.get("kind") == "translation" else "صفحة"
            stats_txt = (
                f"المنجز: {ui_modern_theme.to_english_digits(str(cached))} من {ui_modern_theme.to_english_digits(str(total))} {unit_lbl} ({ui_modern_theme.to_english_digits(str(pct))}%)  •  المتبقي: {ui_modern_theme.to_english_digits(str(rem))} {unit_lbl}"
                if total > 0
                else f"المنجز: {ui_modern_theme.to_english_digits(str(cached))} {unit_lbl} محفوظة"
            )
            if failed > 0:
                stats_txt += f"  •  صفحات تعذرت: {ui_modern_theme.to_english_digits(str(failed))}"
            tk.Label(
                card,
                text=_ui_txt(stats_txt),
                font=(self.font_ui, 9),
                bg=self.card_bg,
                fg=("#E2DDD3" if sum(int(self.card_bg.lstrip("#")[i:i+2], 16) for i in (0, 2, 4)) < 380 else "#2C3E35"),
                anchor="e",
            ).pack(fill="x", pady=(6, 4))

            # شريط التقدم المرئي
            pb_canvas = tk.Canvas(card, height=8, bg="#E2DDD3", highlightthickness=0)
            pb_canvas.pack(fill="x", pady=(0, 6))
            pb_canvas.bind(
                "<Configure>",
                lambda e, c=pb_canvas, p=pct: (
                    c.delete("all"),
                    c.create_rectangle(
                        max(0, e.width - int(e.width * p / 100.0)),
                        0,
                        e.width,
                        e.height,
                        fill=self.nav_active,
                        width=0,
                    ),
                ),
            )

            tk.Label(
                card,
                text=str(b.get("output_dir") or ""),
                font=(self.font_ui, 8),
                bg=self.card_bg,
                fg=self.muted,
                anchor="w",
            ).pack(fill="x", pady=(0, 8))

            btns = tk.Frame(card, bg=self.card_bg)
            btns.pack(fill="x")

            tk.Button(
                btns,
                text=_ui_txt("إكمال الترجمة" if b.get("kind") == "translation" else "استكمال التحويل"),
                command=lambda item=b: self._resume_pending_book(item),
                bg=self.nav_bg,
                fg="#FFFFFF",
                activebackground=self.nav_active,
                activeforeground="#FFFFFF",
                relief="flat",
                font=(self.font_ui, 9, "bold"),
                padx=14,
                pady=6,
                cursor="hand2",
            ).pack(side="right", padx=(6, 0))

            tk.Button(
                btns,
                text=_ui_txt("فتح المجلد"),
                command=lambda o=b.get("output_dir", ""): (
                    open_folder_in_explorer(o) if o and Path(o).exists() else None
                ),
                bg=self.gold,
                fg="#FFFFFF",
                activebackground=self.gold_hover,
                activeforeground="#FFFFFF",
                relief="flat",
                font=(self.font_ui, 8, "bold"),
                padx=12,
                pady=6,
                cursor="hand2",
            ).pack(side="right", padx=(6, 0))

            tk.Button(
                btns,
                text=_ui_txt("حذف من القائمة"),
                command=lambda item=b: self._remove_pending_book(item),
                bg="#A33B3B",
                fg="#FFFFFF",
                activebackground="#822E2E",
                activeforeground="#FFFFFF",
                relief="flat",
                font=(self.font_ui, 8, "bold"),
                padx=12,
                pady=6,
                cursor="hand2",
            ).pack(side="left")

    def _remove_pending_book(self, book: dict) -> None:
        ans = messagebox.askyesno(
            "حذف من القائمة",
            _ui_txt(
                f"هل تريد حذف «{book.get('title', '')}» من قائمة قيد الإنجاز فقط؟\n(لن تُحذف ملفات الصفحات المحفوظة في مجلد المخرجات)."
            ),
            parent=self.root,
        )
        if not ans:
            return
        pbs.remove_translation_job(book.get("pdf_path", "")) if book.get("kind") == "translation" else pbs.remove_pending_book(book.get("id") or book.get("output_dir", ""))
        self._refresh_pending_tab()


    def _start_inline_translation(self) -> None:
        if getattr(self, "_conv_active", False):
            messagebox.showwarning(
                "تنبيه",
                _ui_txt("توجد عملية جارية حالياً، انتظر انتهاءها أو أوقفها أولاً."),
                parent=self.root,
            )
            return

        src_path = self.pdf_var.get().strip()
        if not src_path or not Path(src_path).is_file():
            messagebox.showwarning(
                "تنبيه",
                _ui_txt("الكتب المراد ترجمتها يجب أن تكون بصيغة وورد منسق (DOCX) أو كتاب إلكتروني (EPUB)."),
                parent=self.root,
            )
            return

        ext = Path(src_path).suffix.lower()
        if ext not in (".docx", ".epub"):
            messagebox.showwarning(
                "صيغة غير مدعومة للترجمة",
                _ui_txt("الكتب المراد ترجمتها يجب أن تكون بصيغة وورد منسق (DOCX) أو كتاب إلكتروني (EPUB)."),
                parent=self.root,
            )
            return

        api_key = self.api_key_var.get().strip()
        if not api_key:
            messagebox.showwarning(
                "تنبيه",
                _ui_txt("يرجى إدخال مفتاح الاتصال السحابي من قسم (مفتاح API والإعدادات)."),
                parent=self.root,
            )
            return

        # تحليل الملف وحساب الصفحات والتوكنز التقديرية للترجمة
        try:
            from translation_studio.parser_gate1 import parse_input_book
            parsed = parse_input_book(src_path)
        except Exception as exc:
            messagebox.showerror("خطأ تحليل الملف", _ui_txt(str(exc)), parent=self.root)
            return

        chunks = parsed.get("chunks") or []
        total_chunks = max(1, len(chunks))
        total_words = int(parsed.get("total_words") or 0)
        est_pages = max(1, round(total_words / 250))
        est_tokens = int(total_words * 3.2)

        # تحديث حالة الشريط والـ Logs
        self._conv_active = True
        if hasattr(self, "stop_btn"):
            self.stop_btn.config(state="normal")
        if hasattr(self, "btn"):
            self.btn.config(state="disabled")
        if hasattr(self, "translate_btn"):
            self.translate_btn.config(state="disabled")
        if hasattr(self, "_stop_event"):
            self._stop_event.clear()

        self._append_log(
            f"[ترجمة مدمجة] الملف: {parsed.get('file_name', Path(src_path).name)} | "
            f"الصفحات التقديرية: ~{est_pages} صفحة ({total_words:,} كلمة) | "
            f"التوكنز التقديرية للترجمة: ~{est_tokens:,} توكن | المقاطع: {total_chunks}"
        )
        self._set_progress(0, f"تقدير الترجمة: ~{est_pages} صفحة (~{est_tokens:,} توكن) — جاري البدء...")

        def _worker():
            import datetime
            import hashlib
            import json
            import os
            try:
                from translation_studio.cache_manager import TranslationCache, compute_chunk_key
                from translation_studio.api_client import call_gemini_with_retry, call_claude_with_retry
                from translation_studio.prompts import build_system_prompt
                from translation_studio.ui_translation_window import PROMPT_VERSION
            except Exception as imp_err:
                self.root.after(0, lambda e=imp_err: self._append_log(f"خطأ تحميل محرك الترجمة: {e}"))
                self.root.after(0, lambda: setattr(self, "_conv_active", False))
                return

            work_dir = Path(os.environ.get("LOCALAPPDATA", "")) / "ArabicBookStudio" / "_translation_work"
            work_dir.mkdir(parents=True, exist_ok=True)
            jobs_file = work_dir / "jobs.json"
            cache = TranslationCache(work_dir)

            def _update_job(done_cnt: int, status_val: str = "in_progress"):
                try:
                    raw = json.loads(jobs_file.read_text(encoding="utf-8")) if jobs_file.is_file() else []
                    if not isinstance(raw, list):
                        raw = []
                except Exception:
                    raw = []
                norm = str(Path(src_path)).lower()
                raw = [j for j in raw if str(j.get("file_path", "")).lower() != norm]
                raw.append({
                    "file_path": src_path,
                    "done_chunks": done_cnt,
                    "total_chunks": total_chunks,
                    "status": status_val,
                    "updated_at": datetime.datetime.now().isoformat(timespec="seconds"),
                })
                jobs_file.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")

            use_claude = api_key.startswith("sk-ant-")
            model = "claude-3-5-haiku-latest" if use_claude else "gemini-3.5-flash-lite"

            # كشف تلقائي للغة وتخصص الكتاب عبر الذكاء الاصطناعي من عيّنة البداية
            sample_txt = "\n".join((c.get("text") or "") for c in chunks[:8])[:2500]
            ar_chars = sum(1 for ch in sample_txt if "\u0600" <= ch <= "\u06FF")
            en_chars = sum(1 for ch in sample_txt if "a" <= ch.lower() <= "z")
            direction = "ar2en" if ar_chars >= en_chars else "en2ar"

            dom1, dom2 = "religious_phil_lit", ""
            try:
                detect_prompt = (
                    "صنّف هذا المقتطف من كتاب إلى تخصص رئيسي واحد وتخصص ثانوي اختياري "
                    "من القائمة التالية فقط: religious_phil_lit, natural_sciences, psychology_behavior, technology. "
                    "أجب بصيغة JSON فقط مثل: {\"dom1\": \"religious_phil_lit\", \"dom2\": \"\"}"
                )
                det_res = (call_claude_with_retry if use_claude else call_gemini_with_retry)(
                    api_key=api_key,
                    system_prompt=detect_prompt,
                    user_text=sample_txt,
                    model=model,
                    on_status=lambda m: None,
                    stop_event=stop_ev,
                )
                if det_res.get("ok"):
                    import re as _re
                    m_json = _re.search(r"\{.*?\}", det_res.get("text", ""), _re.S)
                    if m_json:
                        d_obj = json.loads(m_json.group(0))
                        valid_doms = {"religious_phil_lit", "natural_sciences", "psychology_behavior", "technology"}
                        if d_obj.get("dom1") in valid_doms:
                            dom1 = d_obj["dom1"]
                        if d_obj.get("dom2") in valid_doms and d_obj.get("dom2") != dom1:
                            dom2 = d_obj["dom2"]
            except Exception:
                pass

            dir_lbl = "عربي → إنجليزي" if direction == "ar2en" else "إنجليزي → عربي"
            self.root.after(
                0,
                lambda: self._append_log(
                    f"[تحليل ذكي تلقائي] الاتجاه: {dir_lbl} | التخصص الرئيسي: {dom1}"
                    + (f" | الثانوي: {dom2}" if dom2 else "")
                ),
            )
            sys_prompt = build_system_prompt(dom1, dom2, direction)
            g_hash = hashlib.sha256(b"empty_glossary").hexdigest()[:12]
            stop_ev = getattr(self, "_stop_event", None)

            # فحص السقف اليومي للترجمة قبل البدء
            daily_limit = 250
            try:
                usage_now = cache.get_today_usage()
                used_reqs = int(usage_now.get("requests", 0))
            except Exception:
                used_reqs = 0

            if used_reqs >= daily_limit:
                msg_lim = "انتهى الرصيد اليومي للترجمة. جميع المقاطع المترجمة محفوظة في الكاش، يمكنك الإكمال غداً."
                self.root.after(0, lambda: self._set_progress(0, "انتهى الرصيد اليومي للترجمة — أكمل غداً"))
                self.root.after(0, lambda: self._append_log("⚠️ " + msg_lim))
                self.root.after(0, lambda: messagebox.showwarning("انتهى رصيد الترجمة اليومي", _ui_txt(msg_lim), parent=self.root))
                def _cleanup_lim():
                    self._conv_active = False
                    if hasattr(self, "stop_btn"):
                        self.stop_btn.config(state="disabled")
                    if hasattr(self, "btn"):
                        self.btn.config(state="normal")
                    if hasattr(self, "translate_btn"):
                        self.translate_btn.config(state="normal")
                self.root.after(0, _cleanup_lim)
                return

            done_cnt = 0
            try:
                for idx, ch in enumerate(chunks, 1):
                    if stop_ev is not None and stop_ev.is_set():
                        self.root.after(0, lambda i=idx: self._append_log(f"توقف مؤقت عند المقطع {i}/{total_chunks}. تم حفظ كل ما سبق في الكاش."))
                        self.root.after(0, lambda i=idx: self._set_progress(int((i - 1) / total_chunks * 100), f"متوقف مؤقتاً ({i - 1}/{total_chunks})"))
                        _update_job(done_cnt, "in_progress")
                        break

                    try:
                        if int(cache.get_today_usage().get("requests", 0)) >= daily_limit:
                            msg_lim = "انتهى الرصيد اليومي للترجمة. تم حفظ كل المقاطع السابقة في الكاش، يمكنك الإكمال غداً."
                            self.root.after(0, lambda d=done_cnt: self._set_progress(int(d / total_chunks * 100), "انتهى الرصيد اليومي للترجمة — أكمل غداً"))
                            self.root.after(0, lambda: self._append_log("⚠️ " + msg_lim))
                            self.root.after(0, lambda: messagebox.showwarning("انتهى رصيد الترجمة اليومي", _ui_txt(msg_lim), parent=self.root))
                            _update_job(done_cnt, "in_progress")
                            break
                    except Exception:
                        pass

                    ckey = compute_chunk_key(ch["text"], direction, dom1, dom2, PROMPT_VERSION, model, g_hash)
                    cached = cache.get_chunk(ckey)
                    if cached and cached.get("status") == "done":
                        done_cnt += 1
                        pct = int(done_cnt / total_chunks * 100)
                        self.root.after(0, lambda p=pct, d=done_cnt: self._set_progress(p, f"ترجمة ({d}/{total_chunks}) — من الكاش"))
                        continue

                    res = (call_claude_with_retry if use_claude else call_gemini_with_retry)(
                        api_key=api_key,
                        system_prompt=sys_prompt,
                        user_text=ch["text"],
                        model=model,
                        on_status=lambda m: self.root.after(0, lambda msg=m: self._append_log(msg)),
                        stop_event=stop_ev,
                    )
                    if res.get("paused"):
                        _update_job(done_cnt, "in_progress")
                        break
                    if res.get("daily_limit") or "429" in str(res.get("error", "")) or "limit" in str(res.get("error", "")).lower():
                        msg_lim = "انتهى الرصيد اليومي للترجمة أو تم بلوغ حد الطلبات. جميع المقاطع السابقة محفوظة في الكاش."
                        self.root.after(0, lambda d=done_cnt: self._set_progress(int(d / total_chunks * 100), "انتهى الرصيد اليومي للترجمة"))
                        self.root.after(0, lambda: self._append_log("⚠️ " + msg_lim))
                        self.root.after(0, lambda: messagebox.showwarning("انتهى رصيد الترجمة اليومي", _ui_txt(msg_lim), parent=self.root))
                        _update_job(done_cnt, "in_progress")
                        break
                    if res.get("ok"):
                        cache.save_chunk(ckey, ch["chunk_id"], ch.get("kind", "p"), ch.get("level", 0), ch["text"], res.get("text", ""), "done")
                        done_cnt += 1
                        pct = int(done_cnt / total_chunks * 100)
                        self.root.after(0, lambda p=pct, d=done_cnt: self._set_progress(p, f"جاري الترجمة ({d}/{total_chunks})"))
                        self.root.after(0, lambda d=done_cnt, cid=ch["chunk_id"]: self._append_log(f"[{d}/{total_chunks}] تم حفظ: {cid}"))
                        _update_job(done_cnt, "in_progress")
                else:
                    _update_job(total_chunks, "done")
                    self.root.after(0, lambda: self._set_progress(100, "اكتملت الترجمة وحُفظت جميع المقاطع"))
                    self.root.after(0, lambda: self._append_log("✅ اكتملت الترجمة وحُفظت جميع المقاطع في الكاش بنجاح."))
            finally:
                def _cleanup():
                    self._conv_active = False
                    if hasattr(self, "stop_btn"):
                        self.stop_btn.config(state="disabled")
                    if hasattr(self, "btn"):
                        self.btn.config(state="normal")
                    if hasattr(self, "translate_btn"):
                        self.translate_btn.config(state="normal")
                    if hasattr(self, "_refresh_pending_tab"):
                        self._refresh_pending_tab()
                self.root.after(0, _cleanup)

        import threading
        threading.Thread(target=_worker, daemon=True).start()

    def _resume_pending_book(self, book: dict) -> None:
        if book.get("kind") == "translation":
            fp = str(book.get("pdf_path") or book.get("file_path") or "").strip()
            if not fp or not Path(fp).is_file():
                # بحث تلقائي في jobs.json عن الملف المحفوظ فعلياً
                import json, os
                jobs_file = Path(os.environ.get("LOCALAPPDATA", "")) / "ArabicBookStudio" / "_translation_work" / "jobs.json"
                if jobs_file.is_file():
                    try:
                        jobs = json.loads(jobs_file.read_text(encoding="utf-8"))
                        if isinstance(jobs, list):
                            title_hint = str(book.get("title") or "").replace("[ترجمة]", "").strip()
                            for j in reversed(jobs):
                                cand = str(j.get("file_path") or "").strip()
                                if cand and Path(cand).is_file():
                                    if not title_hint or title_hint in cand:
                                        fp = cand
                                        break
                    except Exception:
                        pass
            if not fp or not Path(fp).is_file():
                picked = filedialog.askopenfilename(
                    title="حدد ملف الكتاب الأصلي لإكمال الترجمة",
                    filetypes=[
                        ("ملفات وورد أو كتاب إلكتروني", "*.docx *.epub"),
                        ("ملفات وورد منسقة (DOCX)", "*.docx"),
                        ("كتب إلكترونية (EPUB)", "*.epub"),
                    ],
                )
                if not picked:
                    return
                fp = picked
            self.pdf_var.set(fp)
            self._start_inline_translation()
            return
        if getattr(self, "_conv_active", False):
            messagebox.showwarning(
                "تنبيه",
                _ui_txt("توجد عملية تحويل جارية حالياً، انتظر انتهاءها أو أوقفها أولاً."),
                parent=self.root,
            )
            return
        pdf = str(book.get("pdf_path") or "").strip()
        out = str(book.get("output_dir") or "").strip()
        api_key = self.api_key_var.get().strip()

        if not pdf or not Path(pdf).is_file():
            messagebox.showwarning(
                "تنبيه",
                _ui_txt("ملف الكتاب PDF الأصلي غير موجود في مساره المحفوظ."),
                parent=self.root,
            )
            return
        if not out:
            messagebox.showwarning(
                "تنبيه",
                _ui_txt("مجلد المخرجات غير صالح."),
                parent=self.root,
            )
            return
        if not api_key:
            messagebox.showwarning(
                "تنبيه",
                _ui_txt("يرجى إدخال مفتاح الاتصال السحابي من قسم (الرصيد والإعدادات)."),
                parent=self.root,
            )
            self._select_page(2)
            return
        if not (self.pdf_opt.get() or self.epub_opt.get() or self.kfx_opt.get()):
            messagebox.showwarning(
                "تنبيه",
                _ui_txt("اختر صيغة تصدير واحدة على الأقل."),
                parent=self.root,
            )
            return

        ds = pbs.get_daily_status()
        batch_limit = None
        if ds["enforce"]:
            batch_limit = ds["remaining"]
            if batch_limit <= 0:
                override = messagebox.askyesno(
                    "بلوغ الحد اليومي",
                    _ui_txt(
                        f"سجل اليوم بلغ الحد ({ui_modern_theme.to_english_digits(str(ds['limit']))} صفحة).\n"
                        "هل تريد بدء دفعة جديدة الآن بنفس السقف؟"
                    ),
                    parent=self.root,
                )
                if not override:
                    return
                batch_limit = ds["limit"]

        internal_font = self._get_internal_font_family()
        Path(out).mkdir(parents=True, exist_ok=True)
        pbs.upsert_pending_book(pdf, out, status_note="جارٍ الاستكمال...")
        self._refresh_pending_tab()
        self._select_page(0)

        self.cancel_event.clear()
        self.pause_event.clear()
        self._conv_active = True
        self._set_busy(True)
        self.bar["value"] = 0
        self.log_box.config(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.config(state="disabled")

        threading.Thread(
            target=self._worker,
            args=(pdf, out, api_key, None, None, internal_font, batch_limit),
            daemon=True,
        ).start()


    def _pick_format_cover(self, cov_var: tk.StringVar) -> None:
        p = filedialog.askopenfilename(
            title="اختر صورة الغلاف (اختياري)",
            filetypes=[("صور الغلاف", "*.png;*.jpg;*.jpeg;*.webp")],
        )
        if p:
            cov_var.set(p)

    def _build_theme_page(self, parent: tk.Frame) -> None:
        from tkinter import colorchooser
        card = self._make_card(parent, "المظهر والثيم وألوان الخلفية")
        tk.Label(
            card,
            text=_ui_txt("اختر وضع الواجهة ولون الخلفية المريح لعينيك (يبقى الشريط الجانبي الزمردي والهوية الذهبية ثابتين)."),
            bg=self.card_bg, fg=self.muted, font=(self.font_ui, 9), anchor="e", justify="right",
        ).pack(fill="x", pady=(0, 12))

        mode_row = tk.Frame(card, bg=self.card_bg)
        mode_row.pack(fill="x", pady=(0, 14))
        tk.Radiobutton(
            mode_row, text=_ui_txt("الوضع العادي (الافتراضي - Light)"),
            variable=self.ui_theme_var, value="light",
            command=lambda: self._apply_and_save_theme("light", "" if ui_modern_theme.is_dark_color(self.ui_bg_var.get()) else self.ui_bg_var.get(), animate=True),
            bg=self.card_bg, fg=self.ink, font=(self.font_ui, 10, "bold"),
        ).pack(side="right", padx=(0, 18))
        tk.Radiobutton(
            mode_row, text=_ui_txt("الوضع الداكن (Dark)"),
            variable=self.ui_theme_var, value="dark",
            command=lambda: self._apply_and_save_theme("dark", self.ui_bg_var.get() if ui_modern_theme.is_dark_color(self.ui_bg_var.get()) else "", animate=True),
            bg=self.card_bg, fg=self.ink, font=(self.font_ui, 10, "bold"),
        ).pack(side="right")

        sw_row = tk.Frame(card, bg=self.card_bg)
        sw_row.pack(fill="x", pady=(4, 12))
        tk.Label(sw_row, text=_ui_txt("ألوان خلفية مقترحة:"), bg=self.card_bg, fg=self.ink, font=(self.font_ui, 9, "bold")).pack(side="right", padx=(0, 10))
        swatches = [
            ("رمادي ناعم", "#F2EFE9", "light"),
            ("كريمي دافئ", "#F6F3EC", "light"),
            ("أخضر فاتح", "#EBF3EF", "light"),
            ("أزرق ثلجي", "#EEF3F8", "light"),
            ("فحمي داكن", "#111715", "dark"),
            ("كحلي ليلي", "#131922", "dark"),
        ]
        for nm, hx, md in swatches:
            sw_btn = tk.Button(
                sw_row, text=_ui_txt(nm), bg=hx,
                fg="#142621" if md == "light" else "#EEF3F1",
                activebackground=hx,
                activeforeground="#142621" if md == "light" else "#EEF3F1",
                relief="flat", bd=0, highlightthickness=1, highlightbackground="#C9C2B4",
                font=(self.font_ui, 8, "bold"), padx=10, pady=5, cursor="hand2",
                command=lambda c=hx, m=md: self._apply_and_save_theme(m, c, animate=True),
            )
            sw_btn._is_swatch = True
            sw_btn.pack(side="right", padx=4)

        act_row = tk.Frame(card, bg=self.card_bg)
        act_row.pack(fill="x", pady=(8, 4))

        def _pick_custom():
            res = colorchooser.askcolor(title="اختر لون الخلفية")
            if res and res[1]:
                chosen = res[1]
                auto_mode = "dark" if ui_modern_theme.is_dark_color(chosen) else "light"
                self._apply_and_save_theme(auto_mode, chosen, animate=True)

        tk.Button(
            act_row, text=_ui_txt("اختيار لون مخصص..."), command=_pick_custom,
            bg=self.gold, fg="#FFFFFF", activebackground="#A97D3E", activeforeground="#FFFFFF",
            relief="flat", font=(self.font_ui, 9, "bold"), padx=14, pady=6, cursor="hand2",
        ).pack(side="right", padx=(0, 8))
        tk.Button(
            act_row, text=_ui_txt("استعادة اللون الافتراضي"),
            command=lambda: self._apply_and_save_theme(self.ui_theme_var.get(), "", animate=True),
            bg="#E9EFED", fg=self.ink, relief="flat", font=(self.font_ui, 9), padx=12, pady=6, cursor="hand2",
        ).pack(side="right")

    def _apply_and_save_theme(self, mode: str, custom_bg: str, animate: bool = False) -> None:
        self.ui_theme_var.set(mode)
        self.ui_bg_var.set(custom_bg)
        ui_modern_theme.apply_dynamic_theme(self, mode=mode, custom_bg=custom_bg, animate=animate)
        try:
            cfg = load_app_config()
            cfg["ui_theme"] = mode
            cfg["ui_bg_custom"] = custom_bg
            save_app_config(cfg)
        except Exception:
            pass

    def _build_guide_page(self, parent: tk.Frame) -> None:
        container = tk.Frame(parent, bg=self.bg_canvas)
        container.pack(fill="both", expand=True, padx=14, pady=2)

        canvas = tk.Canvas(container, bg=self.bg_canvas, highlightthickness=0, bd=0)
        scrollbar = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
        scroll_frame = tk.Frame(canvas, bg=self.bg_canvas)

        scroll_frame.bind(
            "<Configure>",
            lambda _e: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        win_id = canvas.create_window((0, 0), window=scroll_frame, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(win_id, width=e.width))
        canvas.configure(yscrollcommand=scrollbar.set)

        scrollbar.pack(side="left", fill="y")
        canvas.pack(side="right", fill="both", expand=True)

        def _on_wheel(event: tk.Event) -> None:
            if canvas.winfo_exists():
                canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        canvas.bind("<Enter>", lambda _e: canvas.bind_all("<MouseWheel>", _on_wheel))
        canvas.bind("<Leave>", lambda _e: canvas.unbind_all("<MouseWheel>"))

        c_about = self._make_card(scroll_frame, "عن برنامج رقمنة وتحقيق الكتب العربية", pady=5)
        about_txt = (
            "أداة متكاملة لتحويل الكتب العربية والتراثية المصوّرة إلى نسخ رقمية ومطبوعة جاهزة للنشر. "
            "يحلّل البرنامج بنية كل صفحة تلقائياً ليفرّق بين العناوين الرئيسية والفرعية، ويُبرز الآيات "
            "والأحاديث والأبيات الشعرية، ويعزل الهوامش السفلية برقمها، ويدمج الفقرات المتصلة بين الصفحات "
            "ليخرج الكتاب بصيغ الكتب الإلكترونية المتدفقة والنسخ المهيأة للطباعة."
        )
        self._make_rtl_paragraph(
            c_about, about_txt, width_chars=74, padx=4, pady=2
        ).pack(fill="x")

        c_how = self._make_card(scroll_frame, "كيفية عمل البرنامج في أربع خطوات", pady=5)
        steps = [
            (
                "١ — اختيار الكتاب والمجلد:",
                "حدّد ملف الكتاب المصوّر ومجلد حفظ المخرجات من قسم الرقمنة والترجمة.",
            ),
            (
                "٢ — تقدير التوكنز والنطاق:",
                "اختر تحويل الكتاب كاملاً أو نطاقاً محدداً، واستعرض التقدير التقريبي للتوكنز والتكلفة قبل البدء.",
            ),
            (
                "٣ — ضبط التنسيق والإخراج:",
                "اختر مقاس الكتب القياسي أو الورق الكبير ونوع الخط وحجمه، وفعّل دمج الفقرات وتخطي الصفحات البيضاء.",
            ),
            (
                "٤ — التحويل والاستكمال الآمن:",
                "تُحفظ كل صفحة فور إنجازها، وتُعاد محاولة الصفحات المتعثرة تلقائياً دون فقدان أي تقدم.",
            ),
        ]
        for title_s, desc_s in steps:
            row = tk.Frame(c_how, bg=self.card_bg)
            row.pack(fill="x", pady=3)
            tk.Label(
                row,
                text=_ui_txt(title_s),
                font=(self.font_ui, 9, "bold"),
                bg=self.card_bg,
                fg=self.nav_bg,
                width=23,
                anchor="e",
            ).pack(side="right", anchor="n", pady=2)
            self._make_rtl_paragraph(
                row, desc_s, width_chars=54, padx=4, pady=1
            ).pack(side="right", fill="x", expand=True)

        c_diff = self._make_card(
            scroll_frame, "الفرق بين الوضع المباشر ونظام محفظة التوكنز", pady=5
        )
        tk.Label(
            c_diff,
            text=_ui_txt("دقة التفريغ وجودة التنسيق وسرعة المعالجة متطابقة تماماً في النظامين؛ والفرق إداري فقط في طريقة متابعة الرصيد."),
            font=(self.font_ui, 9, "bold"),
            bg=self.tint_mint,
            fg=self.nav_bg,
            anchor="e",
            padx=10,
            pady=6,
        ).pack(fill="x", pady=(0, 8))

        tbl = tk.Frame(c_diff, bg=self.card_border)
        tbl.pack(fill="x")
        tbl.grid_columnconfigure(0, weight=2)
        tbl.grid_columnconfigure(1, weight=2)
        tbl.grid_columnconfigure(2, weight=1)

        for col_i, h_txt in enumerate(
            ("الوضع المباشر بمفتاحك الشخصي", "نظام محفظة التوكنز", "وجه المقارنة")
        ):
            tk.Label(
                tbl,
                text=_ui_txt(h_txt),
                font=(self.font_ui, 9, "bold"),
                bg=self.nav_bg,
                fg="#FFFFFF",
                pady=6,
                padx=8,
                anchor="e",
            ).grid(row=0, column=col_i, sticky="nsew", padx=1, pady=1)

        rows_data = [
            ("متطابقة تماماً بنفس المحرك والتنسيق", "متطابقة تماماً بنفس المحرك والتنسيق", "دقة النص والإخراج"),
            ("يعمل مباشرة دون قيود رصيد محلية", "يتحقق من الرصيد ويطلب شحن باقة عند العجز", "آلية التشغيل"),
            ("عداد تقديري للمتبقي اليوم والتراكمي", "القدر المتيقن المضمون والتقدير المتوسط", "عرض السعة المتاحة"),
            ("الاستخدام الشخصي على مفتاحك الخاص", "الاستخدام التجاري وإدارة باقات العملاء", "الأنسب لمن"),
        ]
        for r_idx, (col_byok, col_wal, col_lbl) in enumerate(rows_data, start=1):
            bg_r = "#FFFFFF" if r_idx % 2 == 1 else self.tint_sand
            for c_i, val in enumerate((col_byok, col_wal, col_lbl)):
                f_w = "bold" if c_i == 2 else "normal"
                fg_c = self.nav_bg if c_i == 2 else self.ink
                tk.Label(
                    tbl,
                    text=_ui_txt(val),
                    font=(self.font_ui, 8, f_w),
                    bg=bg_r,
                    fg=fg_c,
                    pady=6,
                    padx=8,
                    anchor="e",
                ).grid(row=r_idx, column=c_i, sticky="nsew", padx=1, pady=1)

        c_ai = self._make_card(scroll_frame, "إرشادات الجودة والمعالجة الآلية", pady=5)
        self._make_rtl_paragraph(
            c_ai,
            AI_COMMERCIAL_NOTE,
            bg=self.notice_bg,
            fg=self.notice_fg,
            width_chars=74,
            padx=10,
            pady=8,
        ).pack(fill="x")

    def _append_log(self, msg: str) -> None:
        def _write() -> None:
            self.log_box.config(state="normal")
            self.log_box.insert("end", f"{_ui_txt(msg)}\n", "rtl")
            self.log_box.see("end")
            self.log_box.config(state="disabled")

        self.root.after(0, _write)

    def _refresh_wallet_display(self) -> None:
        w = load_wallet()
        cfg = load_app_config()
        bal = int(w.get("balance_tokens", 0))
        daily_p = int(w.get("daily_pages", 0))
        life_t = int(w.get("lifetime_used_tokens", 0))
        life_p = int(w.get("lifetime_pages", 0))

        if self.billing_mode.get() == "wallet":
            cap = _get_page_capacity(bal, life_t, life_p)
            self.kpi_pages_main.set(
                _ui_txt(f"القدر المتيقن: {cap['guaranteed_pages']:,} صفحة مضمونة")
            )
            self.kpi_pages_sub.set(
                _ui_txt(f"المتوسط التقديري: نحو {cap['estimated_pages']:,} صفحة")
            )
            self.kpi_tokens_main.set(_ui_txt(f"رصيد التوكنز: {bal:,} توكن"))
            self.kpi_tokens_sub.set(
                ""
            )
        else:
            daily_cap = int(cfg.get("free_daily_page_cap", 150))
            rem = max(0, daily_cap - daily_p)
            self.kpi_pages_main.set(_ui_txt(f"المتبقي التقديري اليوم: {rem} صفحة"))
            self.kpi_pages_sub.set(_ui_txt(f"السقف اليومي التقديري: {daily_cap} صفحة"))
            self.kpi_tokens_main.set(_ui_txt("الوضع المباشر بمفتاحك الشخصي"))
            self.kpi_tokens_sub.set(
                ""
            )

    def _save_all_settings(self) -> None:
        save_app_config(
            {
                "api_key": self.api_key_var.get().strip(),
                "billing_mode": "byok",
                "checkout_url": self.checkout_url_var.get().strip()
                or "https://aistudio.google.com/apikey",
                "workers": self.workers_var.get(),
                "pdf_page_size": self.pdf_size_var.get(),
                "font_family": self._get_internal_font_family(),
                "font_size_pt": int(self.font_size_var.get()),
                "stitch_paragraphs": self.stitch_var.get(),
                "skip_blank_pages": self.skip_blank_var.get(),
                "inline_page_markers": self.inline_pnum_var.get(),
            }
        )
        self._refresh_wallet_display()
        messagebox.showinfo("تم الحفظ", _ui_txt("تم حفظ جميع الإعدادات بنجاح."), parent=self.root)

    def _toggle_show_key(self) -> None:
        self.show_key = not self.show_key
        self.api_entry.config(show="" if self.show_key else "*")
        self.toggle_key_btn.config(text=_ui_txt("إخفاء" if self.show_key else "إظهار"))

    def _redeem_clicked(self) -> None:
        ok, msg, _ = redeem_voucher_code(self.voucher_var.get())
        self._refresh_wallet_display()
        if ok:
            self.voucher_var.set("")
            messagebox.showinfo("تم شحن التوكنز", _ui_txt(msg), parent=self.root)
        else:
            messagebox.showwarning("تنبيه", _ui_txt(msg), parent=self.root)

    def _generate_owner_code(self) -> None:
        serial = time.strftime("%H%M%S")
        code_500 = generate_voucher_code(500, serial)
        code_2000 = generate_voucher_code(2000, serial)
        self.root.clipboard_clear()
        self.root.clipboard_append(code_500)
        messagebox.showinfo(
            "أكواد الشحن للعملاء",
            _ui_txt(
                f"تم نسخ كود ٥٠٠ صفحة إلى الحافظة تلقائياً:\n\n"
                f"باقة ٥٠٠ صفحة:\n{code_500}\n\n"
                f"باقة ٢,٠٠٠ صفحة:\n{code_2000}"
            ),
            parent=self.root,
        )

    def _open_topup_dialog(self, shortage_tokens: int = 0, shortage_pages: int = 0) -> None:
        win = tk.Toplevel(self.root)
        win.title(_ui_txt("شحن التوكنز والباقات"))
        win.geometry("580x490")
        win.configure(bg=self.bg_canvas)
        win.transient(self.root)
        win.grab_set()

        tk.Label(
            win,
            text=_ui_txt("باقات شحن التوكنز لتحويل الكتب الكاملة"),
            font=(self.font_ui, 11, "bold"),
            bg=self.nav_bg,
            fg="#FCFBF9",
            pady=12,
        ).pack(fill="x")

        g100 = _get_100_pages_summary()
        tk.Label(
            win,
            text=_ui_txt(
                f"مرجع كل ١٠٠ صفحة: المتوسط نحو {g100['avg_tokens']:,} توكن — "
                f"القدر المتيقن {g100['safe_tokens']:,} توكن • القيمة {g100['retail_kwd']:.3f} د.ك ({g100['retail_usd']:.2f} دولار)"
            ),
            font=(self.font_ui, 8, "bold"),
            bg=self.tint_sand,
            fg=self.nav_bg,
            justify=tk.CENTER,
            pady=7,
        ).pack(fill="x", padx=16, pady=(10, 4))

        if shortage_tokens > 0:
            tk.Label(
                win,
                text=_ui_txt(
                    f"هذا الكتاب يتطلب رصيداً إضافياً قدره {shortage_tokens:,} توكن (نحو {shortage_pages:,} صفحة).\n"
                    f"اختر الباقة المناسبة ثم أدخل كود التفعيل لإكمال التحويل فوراً:"
                ),
                font=(self.font_ui, 9, "bold"),
                bg=self.notice_bg,
                fg=self.notice_fg,
                pady=7,
                justify=tk.CENTER,
            ).pack(fill="x", padx=16, pady=(4, 4))

        for pkg in _TOKEN_PACKAGES:
            row = tk.Frame(
                win,
                bg=self.card_bg,
                highlightbackground=self.card_border,
                highlightthickness=1,
            )
            row.pack(fill="x", padx=16, pady=4)
            info = (
                f"{pkg['name']}\n"
                f"{pkg['tokens']:,} توكن • {pkg['price_kwd']:.3f} د.ك ({pkg['price_usd']:.2f} دولار)"
            )
            tk.Label(
                row,
                text=_ui_txt(info),
                font=(self.font_ui, 9, "bold"),
                bg=self.card_bg,
                fg=self.ink,
                justify=tk.RIGHT,
                anchor="e",
            ).pack(side="right", padx=12, pady=7)
            tk.Button(
                row,
                text=_ui_txt("الانتقال للدفع"),
                command=lambda u=self.checkout_url_var.get().strip(): webbrowser.open(
                    u or "https://aistudio.google.com/apikey"
                ),
                bg=self.nav_bg,
                fg="#FFFFFF",
                relief="flat",
                font=(self.font_ui, 8, "bold"),
                padx=12,
                pady=5,
                cursor="hand2",
            ).pack(side="left", padx=12, pady=7)

        v_frame = tk.Frame(win, bg=self.bg_canvas)
        v_frame.pack(fill="x", padx=16, pady=12)
        v_entry_var = tk.StringVar()
        tk.Label(
            v_frame,
            text=_ui_txt("أدخل كود التفعيل بعد إتمام الدفع:"),
            font=(self.font_ui, 9, "bold"),
            bg=self.bg_canvas,
            fg=self.ink,
            anchor="e",
        ).pack(fill="x")

        r_in = tk.Frame(v_frame, bg=self.bg_canvas)
        r_in.pack(fill="x", pady=5)

        def _do_activate() -> None:
            ok, msg, _ = redeem_voucher_code(v_entry_var.get())
            self._refresh_wallet_display()
            if ok:
                messagebox.showinfo("تم الشحن", _ui_txt(msg), parent=win)
                win.destroy()
            else:
                messagebox.showwarning("تنبيه", _ui_txt(msg), parent=win)

        tk.Entry(
            r_in,
            textvariable=v_entry_var,
            justify="center",
            relief="solid",
            bd=1,
            font=(self.font_ui, 9, "bold"),
        ).pack(side="right", fill="x", expand=True, padx=(8, 0), ipady=3)
        tk.Button(
            r_in,
            text=_ui_txt("تفعيل واستكمال"),
            command=_do_activate,
            bg=self.gold,
            fg="#FFFFFF",
            relief="flat",
            font=(self.font_ui, 9, "bold"),
            width=15,
            cursor="hand2",
        ).pack(side="left")

    def _toggle_range_inputs(self) -> None:
        state = "normal" if self.range_mode.get() == "range" else "disabled"
        self.from_entry.config(state=state)
        self.to_entry.config(state=state)
        self._quick_update_estimate_label()

    def _quick_update_estimate_label(self) -> None:
        if self.total_doc_pages <= 0:
            return
        try:
            s, e = self._parse_page_range()
            first_p = 1 if s is None else s
            last_p = self.total_doc_pages if e is None else min(e, self.total_doc_pages)
            cnt = max(0, last_p - first_p + 1)
        except Exception:
            cnt = self.total_doc_pages
        est_tok = cnt * _DEFAULT_TOKENS_PER_PAGE
        est_usd = max(0.50, round((cnt / 500.0) * 3.00, 2))
        est_kwd = round(est_usd * _USD_TO_KWD, 3)
        self.estimate_banner_var.set(
            _ui_txt(
                f"المحدد: {cnt} صفحة • التقدير: {est_tok:,} توكن • القيمة: {est_kwd:.3f} د.ك ({est_usd:.2f} دولار)"
            )
        )

    def _run_estimate_clicked(self) -> None:
        pdf = self.pdf_var.get().strip()
        if not pdf or not Path(pdf).is_file():
            messagebox.showwarning("تنبيه", _ui_txt("يرجى اختيار ملف الكتاب أولاً."), parent=self.root)
            return
        try:
            start_p, end_p = self._parse_page_range()
        except ValueError as err:
            messagebox.showwarning("تنبيه", _ui_txt(str(err)), parent=self.root)
            return

        self.estimate_banner_var.set(_ui_txt("جاري فحص عيّنة من صفحات الكتاب لحساب التوكنز بدقة."))
        api_key = self.api_key_var.get().strip()

        def _worker() -> None:
            try:
                est = estimate_book_tokens(pdf, api_key, start_p, end_p)
                src = "قياس فعلي" if est["used_live_api"] else "تقدير محلي"
                msg = (
                    f"{est['pages_count']} صفحة ({src}): {est['total_tokens']:,} توكن "
                    f"• القيمة: {est['est_retail_kwd']:.3f} د.ك ({est['est_retail_usd']:.2f} دولار)"
                )
                self.root.after(0, lambda: self.estimate_banner_var.set(_ui_txt(msg)))
            except Exception as err:
                self.root.after(
                    0, lambda: self.estimate_banner_var.set(_ui_txt(f"تعذر الفحص: {err}"))
                )

        threading.Thread(target=_worker, daemon=True).start()

    def _pick_pdf(self) -> None:
        p = filedialog.askopenfilename(
            filetypes=[
                ("جميع الكتب المدعومة (PDF, DOCX, EPUB)", "*.pdf *.docx *.epub"),
                ("ملفات الكتب المصوّرة (PDF)", "*.pdf"),
                ("ملفات وورد منسقة (DOCX)", "*.docx"),
                ("كتب إلكترونية (EPUB)", "*.epub"),
                ("كل الملفات", "*.*"),
            ]
        )
        if not p:
            return
        self.pdf_var.set(p)
        ext = Path(p).suffix.lower()
        if not self.out_var.get():
            suffix = "_ترجمة" if ext in (".docx", ".epub") else "_رقمنة"
            self.out_var.set(str(Path(p).parent / f"{Path(p).stem}{suffix}"))

        if ext in (".docx", ".epub"):
            try:
                from translation_studio.parser_gate1 import parse_input_book
                parsed = parse_input_book(p)
                words = int(parsed.get("total_words") or 0)
                est_pages = max(1, round(words / 250))
                est_tokens = int(words * 3.2)
                self.total_doc_pages = est_pages
                self.total_pages_var.set(_ui_txt(f"كتاب جاهز للترجمة — ~{est_pages} صفحة ({words:,} كلمة)"))
                if hasattr(self, "est_var"):
                    self.est_var.set(_ui_txt(f"تقدير الترجمة: ~{est_tokens:,} توكن (~{est_pages} صفحة)"))
            except Exception:
                self.total_doc_pages = 0
                self.total_pages_var.set(_ui_txt("كتاب جاهز للترجمة (DOCX / EPUB)"))
            return

        try:
            doc = fitz.open(p)
            self.total_doc_pages = len(doc)
            doc.close()
            self.total_pages_var.set(_ui_txt(f"إجمالي الصفحات: {self.total_doc_pages}"))
            self.from_page_var.set(ui_modern_theme.to_english_digits("1"))
            self.to_page_var.set(
                ui_modern_theme.to_english_digits(str(min(self.total_doc_pages, 20)))
                if self.total_doc_pages > 0
                else ui_modern_theme.to_english_digits("1")
            )
            self._quick_update_estimate_label()
        except Exception:
            self.total_doc_pages = 0
            self.total_pages_var.set(_ui_txt("تعذر قراءة عدد الصفحات."))

    def _pick_out(self) -> None:
        d = filedialog.askdirectory()
        if d:
            self.out_var.set(d)

    def _open_pdf_folder(self) -> None:
        pdf_str = self.pdf_var.get().strip()
        if not pdf_str:
            messagebox.showwarning("تنبيه", _ui_txt("يرجى اختيار ملف الكتاب أولاً."), parent=self.root)
            return
        try:
            open_folder_in_explorer(Path(pdf_str).parent)
        except Exception as err:
            messagebox.showerror("خطأ", _ui_txt(str(err)), parent=self.root)

    def _open_out_folder(self) -> None:
        out_str = self.out_var.get().strip()
        if not out_str:
            messagebox.showwarning("تنبيه", _ui_txt("يرجى تحديد مجلد الحفظ أولاً."), parent=self.root)
            return
        try:
            Path(out_str).mkdir(parents=True, exist_ok=True)
            open_folder_in_explorer(out_str)
        except Exception as err:
            messagebox.showerror("خطأ", _ui_txt(str(err)), parent=self.root)


    def _eta_reset(self, running: bool) -> None:
        import time as _t
        now = _t.monotonic()
        self._eta_running = running
        self._eta_start_ts = now if running else None
        self._eta_pause_ts = None
        self._eta_paused_total = 0.0
        self._eta_done = 0
        self._eta_total = 0
        self._eta_last_done_ts = now if running else None
        self._eta_ema_sec_per_page = None
        self._eta_stage_export = False
        if hasattr(self, "eta_label"):
            if running:
                self.eta_label.config(text=_ui_txt("الوقت المنقضي: 00:00  |  المتبقي التقديري: جاري الحساب..."))
            else:
                self.eta_label.config(text="")
        if running:
            self._eta_schedule_tick()

    def _eta_on_pause(self) -> None:
        import time as _t
        if getattr(self, "_eta_running", False) and getattr(self, "_eta_pause_ts", None) is None:
            self._eta_pause_ts = _t.monotonic()
            if hasattr(self, "eta_label"):
                self.eta_label.config(text=_ui_txt("العداد متوقف مؤقتاً — سيُستأنف الحساب عند المتابعة."))

    def _eta_on_resume(self) -> None:
        import time as _t
        p_ts = getattr(self, "_eta_pause_ts", None)
        if p_ts is not None:
            self._eta_paused_total = getattr(self, "_eta_paused_total", 0.0) + max(0.0, _t.monotonic() - p_ts)
            self._eta_pause_ts = None
            self._eta_last_done_ts = _t.monotonic()

    def _eta_on_progress(self, val: int, msg: str) -> None:
        import time as _t
        if not getattr(self, "_eta_running", False):
            return
        now = _t.monotonic()
        clean_msg = _eta_to_ascii_digits(msg)
        if any(k in clean_msg for k in ("بناء PDF", "بناء EPUB", "تصدير", "دمج")):
            self._eta_stage_export = True
            self._eta_render(now)
            return

        m = re.search(r"\(\s*(\d+)\s+من\s+(\d+)\s*\)", clean_msg)
        if m:
            done = int(m.group(1))
            total = int(m.group(2))
            if total > 0:
                prev_done = getattr(self, "_eta_done", 0)
                if done > prev_done:
                    delta_pages = done - prev_done
                    last_ts = getattr(self, "_eta_last_done_ts", None) or self._eta_start_ts or now
                    step_sec = max(0.2, (now - last_ts) / delta_pages)
                    ema = getattr(self, "_eta_ema_sec_per_page", None)
                    # دمج المتوسط التراكمي مع المتوسط المتحرك ليكون التقدير واقعياً ومستقراً
                    self._eta_ema_sec_per_page = step_sec if ema is None else (0.35 * step_sec + 0.65 * ema)
                    self._eta_last_done_ts = now
                self._eta_done = done
                self._eta_total = total
                self._eta_stage_export = False
        self._eta_render(now)

    def _eta_render(self, now: float | None = None) -> None:
        import time as _t
        if not hasattr(self, "eta_label") or not getattr(self, "_eta_running", False):
            return
        if getattr(self, "_eta_pause_ts", None) is not None:
            return
        now = now or _t.monotonic()
        start_ts = getattr(self, "_eta_start_ts", None) or now
        active_elapsed = max(0.0, now - start_ts - getattr(self, "_eta_paused_total", 0.0))
        elapsed_str = _format_mmss(active_elapsed)

        if getattr(self, "_eta_stage_export", False):
            self.eta_label.config(text=_ui_txt(f"الوقت المنقضي: {elapsed_str}  |  جاري التصدير النهائي للملفات..."))
            return

        done = getattr(self, "_eta_done", 0)
        total = getattr(self, "_eta_total", 0)
        if done >= 1 and total > done:
            avg_all = active_elapsed / done
            ema = getattr(self, "_eta_ema_sec_per_page", None)
            sec_per_page = (0.5 * avg_all + 0.5 * ema) if ema else avg_all
            # خصم الوقت الذي مضى منذ آخر صفحة منجزة ليتحرك العداد بسلاسة كل ثانية
            since_last = max(0.0, now - (getattr(self, "_eta_last_done_ts", None) or now))
            rem_pages = total - done
            rem_sec = max(3.0, (rem_pages * sec_per_page) - min(since_last, sec_per_page * 0.85) + 4.0)
            rem_str = _format_duration_ar(rem_sec)
            self.eta_label.config(text=_ui_txt(f"الوقت المنقضي: {elapsed_str}  |  المتبقي التقديري: نحو {rem_str}"))
        elif done >= total and total > 0:
            self.eta_label.config(text=_ui_txt(f"الوقت المنقضي: {elapsed_str}  |  جاري إنهاء التصدير..."))
        else:
            self.eta_label.config(text=_ui_txt(f"الوقت المنقضي: {elapsed_str}  |  المتبقي التقديري: جاري الحساب..."))

    def _eta_schedule_tick(self) -> None:
        if not getattr(self, "_eta_running", False):
            return
        self._eta_render()
        self.root.after(1000, self._eta_schedule_tick)

    def _set_busy(self, busy: bool) -> None:
        self.btn.config(state="disabled" if busy else "normal")
        self.merge_btn.config(state="disabled" if busy else "normal")
        self.stop_btn.config(state="normal" if busy else "disabled")
        self.pause_btn.config(state="normal" if busy else "disabled")
        self.resume_btn.config(state="disabled")
        self._eta_reset(busy)

    def _request_pause(self) -> None:
        self.pause_event.set()
        self._eta_on_pause()
        self.status.config(text=_ui_txt("تم الإيقاف المؤقت — اضغط (استئناف ▶) للمتابعة من حيث توقفت."))
        self.pause_btn.config(state="disabled")
        self.resume_btn.config(state="normal")

    def _request_resume(self) -> None:
        self.pause_event.clear()
        self._eta_on_resume()
        self.status.config(text=_ui_txt("جاري الاستئناف من آخر صفحة متوقفة..."))
        self.resume_btn.config(state="disabled")
        self.pause_btn.config(state="normal")

    def _request_stop(self) -> None:
        self.pause_event.clear()
        self.cancel_event.set()
        self.status.config(text=_ui_txt("جاري الإيقاف الآمن وحفظ الصفحات المنجزة."))
        self.stop_btn.config(state="disabled")
        self.pause_btn.config(state="disabled")
        self.resume_btn.config(state="disabled")

    def _set_progress(self, val: int, msg: str) -> None:
        def _upd() -> None:
            self.bar.config(value=val)
            self.status.config(text=_ui_txt(msg))
            self._eta_on_progress(val, msg)
            self._refresh_wallet_display()

        self.root.after(0, _upd)

    def _parse_page_range(self) -> tuple[int | None, int | None]:
        if self.range_mode.get() == "all":
            return None, None
        try:
            start_p = int(self.from_page_var.get().strip())
            end_p = int(self.to_page_var.get().strip())
        except ValueError as exc:
            raise ValueError("يرجى إدخال أرقام صحيحة في خانتي (من) و(إلى).") from exc
        if start_p < 1 or end_p < 1 or start_p > end_p:
            raise ValueError(
                "نطاق الصفحات غير صحيح؛ تأكد أن البداية أقل من أو تساوي النهاية."
            )
        return start_p, end_p

    def _start(self) -> None:
        pdf = self.pdf_var.get().strip()
        out = self.out_var.get().strip()
        api_key = self.api_key_var.get().strip()

        if not pdf or not Path(pdf).is_file():
            messagebox.showwarning("تنبيه", _ui_txt("يرجى اختيار ملف كتاب صحيح."), parent=self.root)
            return
        if not out:
            messagebox.showwarning("تنبيه", _ui_txt("يرجى تحديد مجلد حفظ المخرجات."), parent=self.root)
            return
        if not api_key:
            messagebox.showwarning(
                "تنبيه",
                _ui_txt("يرجى إدخال مفتاح الاتصال السحابي من قسم (الرصيد والإعدادات)."),
                parent=self.root,
            )
            self._select_page(2)
            return
        if not (self.pdf_opt.get() or self.epub_opt.get() or self.kfx_opt.get()):
            messagebox.showwarning("تنبيه", _ui_txt("اختر صيغة تصدير واحدة على الأقل."), parent=self.root)
            return

        try:
            start_p, end_p = self._parse_page_range()
        except ValueError as err:
            messagebox.showwarning("تنبيه", _ui_txt(str(err)), parent=self.root)
            return

        if self.billing_mode.get() == "wallet":
            doc = fitz.open(pdf)
            doc_len = len(doc)
            doc.close()
            f_p = 1 if start_p is None else max(1, start_p)
            l_p = doc_len if end_p is None else min(doc_len, end_p)
            cache_dir = pbs.get_book_work_dir(out, pdf) / "json_cache"
            uncached_pages = sum(
                1
                for n in range(f_p, l_p + 1)
                if not (cache_dir / f"page_{n:04d}.json").is_file()
            )
            needed_tokens = uncached_pages * _DEFAULT_TOKENS_PER_PAGE
            wallet = load_wallet()
            bal = int(wallet.get("balance_tokens", 0))
            if needed_tokens > bal:
                shortage = needed_tokens - bal
                shortage_pages = max(1, shortage // _DEFAULT_TOKENS_PER_PAGE)
                self._open_topup_dialog(
                    shortage_tokens=shortage, shortage_pages=shortage_pages
                )
                return

        internal_font = self._get_internal_font_family()
        save_app_config(
            {
                "api_key": api_key,
                "billing_mode": "byok",
                "workers": self.workers_var.get(),
                "pdf_page_size": self.pdf_size_var.get(),
                "font_family": internal_font,
                "font_size_pt": int(self.font_size_var.get()),
                "stitch_paragraphs": self.stitch_var.get(),
                "skip_blank_pages": self.skip_blank_var.get(),
                "inline_page_markers": self.inline_pnum_var.get(),
            }
        )

        Path(out).mkdir(parents=True, exist_ok=True)
        self.cancel_event.clear()
        self.pause_event.clear()
        self._set_busy(True)
        self.bar["value"] = 0
        self.log_box.config(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.config(state="disabled")

        batch_limit = None
        if start_p is None and end_p is None:
            ds = pbs.get_daily_status()
            if ds["enforce"]:
                batch_limit = ds["remaining"]
                if batch_limit <= 0:
                    messagebox.showinfo(
                        "بلوغ الحد اليومي",
                        _ui_txt(
                            f"بلغت الحد اليومي المحدد ({ui_modern_theme.to_english_digits(str(ds['limit']))} صفحة جديدة اليوم).\n"
                            "حُفظ الكتاب في تبويب (كتب قيد الإنجاز) لاستكماله غداً."
                        ),
                        parent=self.root,
                    )
                    pbs.upsert_pending_book(pdf, out, status_note="بانتظار حصة اليوم التالي")
                    self._set_busy(False)
                    self._refresh_pending_tab()
                    return
            pbs.upsert_pending_book(pdf, out, status_note="جارٍ التحويل...")
            self._refresh_pending_tab()

        self._conv_active = True
        threading.Thread(
            target=self._worker,
            args=(pdf, out, api_key, start_p, end_p, internal_font, batch_limit),
            daemon=True,
        ).start()

    def _worker(
        self,
        pdf: str,
        out: str,
        api_key: str,
        start_p: int | None,
        end_p: int | None,
        internal_font: str,
        max_new_pages: int | None = None,
    ) -> None:
        is_full_book = (start_p is None and end_p is None)
        try:
            import json as _jc
            _wd = pbs.get_book_work_dir(out, pdf)
            _wd.mkdir(parents=True, exist_ok=True)
            (_wd / 'format_covers.json').write_text(_jc.dumps({'pdf': self.pdf_cover_var.get().strip(), 'epub': self.epub_cover_var.get().strip(), 'kfx': self.kfx_cover_var.get().strip()}, ensure_ascii=False), encoding='utf-8')
        except Exception:
            pass
        before_stats = pbs.scan_cache_stats(out, pdf)
        try:
            res = run_book_conversion(
                pdf_path=pdf,
                output_dir=out,
                engine="gemini",
                api_key=api_key,
                billing_mode=self.billing_mode.get(),
                workers=self.workers_var.get(),
                do_pdf=self.pdf_opt.get(),
                do_epub=self.epub_opt.get(),
                do_kfx=self.kfx_opt.get(),
                pdf_page_size=self.pdf_size_var.get(),
                font_family=internal_font,
                font_size_pt=int(self.font_size_var.get()),
                stitch_paragraphs=self.stitch_var.get(),
                skip_blank_pages=self.skip_blank_var.get(),
                inline_page_markers=self.inline_pnum_var.get(),
                start_page=start_p,
                end_page=end_p,
                cancel_event=self.cancel_event,
                pause_event=self.pause_event,
                on_progress=self._set_progress,
                on_log=self._append_log,
                max_new_pages=max_new_pages,
            )
            after_stats = pbs.scan_cache_stats(out, pdf)
            newly_api_pages = max(0, after_stats["api_cached"] - before_stats["api_cached"])
            if newly_api_pages > 0:
                pbs.add_today_usage(newly_api_pages)

            deferred = int(res.get("deferred_pages", 0))
            if is_full_book:
                if res["was_cancelled"]:
                    pbs.upsert_pending_book(
                        pdf,
                        out,
                        failed_count=len(res["failed_pages"]),
                        status_note="تم الإيقاف الآمن — جاهز للاستكمال",
                    )
                elif deferred > 0:
                    pbs.upsert_pending_book(
                        pdf,
                        out,
                        failed_count=len(res["failed_pages"]),
                        status_note=f"متوقف عند الحد اليومي (متبقٍ {deferred} صفحة)",
                    )
                elif res["failed_pages"]:
                    pbs.upsert_pending_book(
                        pdf,
                        out,
                        failed_count=len(res["failed_pages"]),
                        status_note=f"تعذرت {len(res['failed_pages'])} صفحة — جاهز للاستكمال",
                    )
                else:
                    pbs.remove_pending_book(out, pdf)

            if self.open_out_after.get():
                try:
                    open_folder_in_explorer(out)
                except Exception:
                    pass

            fail_note = ""
            if res["failed_pages"]:
                nums = "، ".join(ui_modern_theme.to_english_digits(str(p)) for p, _ in res["failed_pages"][:15])
                fail_note = f"\nتنبيه: تعذرت ({ui_modern_theme.to_english_digits(str(len(res['failed_pages'])))}) صفحات: [{nums}] — يمكنك إعادة التشغيل لاستكمالها وحدها."
            cancel_note = (
                "\n(تم الإيقاف الآمن وحفظ الصفحات المنجزة)."
                if res["was_cancelled"]
                else ""
            )
            defer_note = (
                f"\n(اكتملت دفعة اليوم وحُفظت الصفحات — متبقٍ {ui_modern_theme.to_english_digits(str(deferred))} صفحة يمكنك استكمالها من تبويب كتب قيد الإنجاز)."
                if deferred > 0
                else ""
            )
            kfx_note = f"\n{res['kfx_status']}" if res.get("kfx_status") else ""

            if deferred > 0:
                title_msg = "اكتملت دفعة اليوم"
                done_msg = (
                    f"تم إنجاز وحفظ ({ui_modern_theme.to_english_digits(str(newly_api_pages))}) صفحة جديدة في هذه الجلسة.\n"
                    f"مجلد الحفظ: {out}{defer_note}{fail_note}{cancel_note}{kfx_note}"
                )
            else:
                title_msg = "اكتمل الإخراج بنجاح"
                done_msg = (
                    f"اكتمل تجهيز ({res['pages_count']}) صفحة بإجمالي ({res['session_tokens']:,}) توكن.\n"
                    f"مجلد الحفظ: {out}{fail_note}{cancel_note}{kfx_note}\n\n"
                    f"{AI_COMMERCIAL_NOTE}"
                )
            self.root.after(
                0,
                lambda t=title_msg, m=done_msg: messagebox.showinfo(
                    t, _ui_txt(m), parent=self.root
                ),
            )
        except Exception as e:
            after_stats = pbs.scan_cache_stats(out, pdf)
            newly_api_pages = max(0, after_stats["api_cached"] - before_stats["api_cached"])
            if newly_api_pages > 0:
                pbs.add_today_usage(newly_api_pages)
            if is_full_book:
                pbs.upsert_pending_book(
                    pdf, out, status_note="توقف بسبب خطأ — جاهز للاستكمال"
                )
            tb_text = traceback.format_exc()
            print(tb_text)
            try:
                (Path(out) / "app_error.log").write_text(tb_text, encoding="utf-8")
            except Exception:
                pass
            err_msg = str(e) or "حدث خطأ غير متوقع."
            self.root.after(
                0, lambda msg=err_msg: messagebox.showerror("خطأ", _ui_txt(msg), parent=self.root)
            )
        finally:
            self._conv_active = False
            self.root.after(
                0,
                lambda: (
                    self._set_busy(False),
                    self._refresh_wallet_display(),
                    self._refresh_pending_tab(),
                ),
            )

    def _start_merge(self) -> None:
        if not (self.pdf_opt.get() or self.epub_opt.get() or self.kfx_opt.get()):
            messagebox.showwarning("تنبيه", _ui_txt("اختر صيغة تصدير واحدة على الأقل."), parent=self.root)
            return
        initial_dir = self.out_var.get().strip()
        if not initial_dir or not Path(initial_dir).is_dir():
            initial_dir = str(Path.home() / "Desktop")
        selected_dir = filedialog.askdirectory(
            initialdir=initial_dir, title=_ui_txt("اختر مجلد المخرجات لدمج الدفعات")
        )
        if not selected_dir:
            return
        self.out_var.set(selected_dir)
        preferred = (
            Path(self.pdf_var.get().strip()).stem if self.pdf_var.get().strip() else ""
        )
        internal_font = self._get_internal_font_family()
        self._set_busy(True)
        self.bar["value"] = 0

        def _m_worker() -> None:
            try:
                res = merge_book_batches(
                    batches_dir=selected_dir,
                    preferred_title=preferred,
                    do_pdf=self.pdf_opt.get(),
                    do_epub=self.epub_opt.get(),
                    do_kfx=self.kfx_opt.get(),
                    pdf_page_size=self.pdf_size_var.get(),
                    font_family=internal_font,
                    font_size_pt=int(self.font_size_var.get()),
                    stitch_paragraphs=self.stitch_var.get(),
                    inline_page_markers=self.inline_pnum_var.get(),
                    on_progress=self._set_progress,
                )
                if self.open_out_after.get():
                    try:
                        open_folder_in_explorer(selected_dir)
                    except Exception:
                        pass
                miss = res["missing_pages"]
                miss_txt = (
                    f"\nصفحات ناقصة ({ui_modern_theme.to_english_digits(str(len(miss)))}): {'، '.join(ui_modern_theme.to_english_digits(str(x)) for x in miss[:15])}"
                    if miss
                    else "\nتسلسل الكتاب مكتمل بلا نقص."
                )
                self.root.after(
                    0,
                    lambda: messagebox.showinfo(
                        "اكتمل دمج الكتاب",
                        _ui_txt(
                            f"تم دمج ({res['batches_count']}) دفعات بإجمالي ({res['pages_count']}) صفحة.{miss_txt}"
                        ),
                        parent=self.root,
                    ),
                )
            except Exception as err:
                self.root.after(
                    0,
                    lambda m=str(err): messagebox.showerror(
                        "خطأ في الدمج", _ui_txt(m), parent=self.root
                    ),
                )
            finally:
                self.root.after(0, lambda: self._set_busy(False))

        threading.Thread(target=_m_worker, daemon=True).start()

    def _on_close(self) -> None:
        self.cancel_event.set()
        self.root.quit()
        self.root.destroy()


def main() -> None:
    ui_modern_theme.set_app_user_model_id()
    try:
        root = tk.Tk()
        BookConverterGUI(root)
        # === ABS_TRANSLATION_STUDIO_SIDEBAR_HOOK ===
        # تم دمج زر (بدء الترجمة) مباشرة في الواجهة الرئيسية بجانب (بدء الرقمنة)
        # === END ABS_TRANSLATION_STUDIO_SIDEBAR_HOOK ===
        root.mainloop()
    except Exception:
        tb_text = traceback.format_exc()
        print(tb_text)
        try:
            (_app_dir() / "startup_error.log").write_text(tb_text, encoding="utf-8")
        except Exception:
            pass


# === V6: فرض RTL كامل على _make_rtl_paragraph وتنظيف عنوان النافذة الرئيسية ===
def _v6_fix_widget_rtl(widget: tk.Misc) -> None:
    try:
        cls = widget.winfo_class()
        if cls == "Label":
            tv = str(widget.cget("textvariable"))
            if not tv:
                txt = str(widget.cget("text") or "")
                if txt.strip():
                    widget.configure(
                        text=ui_modern_theme.format_rtl_text(txt),
                        anchor="e",
                        justify="right",
                    )
        elif cls == "Message":
            txt = str(widget.cget("text") or "")
            if txt.strip():
                widget.configure(text=ui_modern_theme.format_rtl_text(txt), justify="right")
    except Exception:
        pass
    for ch in widget.winfo_children():
        _v6_fix_widget_rtl(ch)


if "BookConverterGUI" in globals() and hasattr(BookConverterGUI, "_make_rtl_paragraph") and not getattr(BookConverterGUI._make_rtl_paragraph, "_is_v6_rtl", False):
    _prev_v6_make_rtl = BookConverterGUI._make_rtl_paragraph

    def _v6_make_rtl_paragraph(self, parent, text, *args, **kwargs):
        before = set(parent.winfo_children())
        res = _prev_v6_make_rtl(self, parent, text, *args, **kwargs)
        for ch in parent.winfo_children():
            if ch not in before:
                _v6_fix_widget_rtl(ch)
        if res is not None and isinstance(res, tk.Misc):
            _v6_fix_widget_rtl(res)
        return res

    _v6_make_rtl_paragraph._is_v6_rtl = True
    BookConverterGUI._make_rtl_paragraph = _v6_make_rtl_paragraph


# === V7: ضبط خانتَي من/إلى (0-9) وشريط التقدير والمحاذاة ===
def _v7_find_strvar(gui, entry: tk.Widget) -> tk.StringVar | None:
    try:
        tv_name = str(entry.cget("textvariable") or "")
    except Exception:
        return None
    if not tv_name:
        return None
    for val in vars(gui).values():
        if isinstance(val, tk.StringVar) and str(getattr(val, "_name", "")) == tv_name:
            return val
    return None


def _v7_force_entry_ascii_digits(gui, entry: tk.Widget) -> None:
    sv = _v7_find_strvar(gui, entry)
    if sv is None:
        return
    busy = {"on": False}

    def _clean(*_args) -> None:
        if busy["on"]:
            return
        cur = str(sv.get() or "")
        fixed = ui_modern_theme.to_english_digits(cur)
        if fixed != cur:
            busy["on"] = True
            try:
                sv.set(fixed)
            finally:
                busy["on"] = False

    _clean()
    sv.trace_add("write", _clean)


def _v7_split_estimate_text(raw: str) -> tuple[str, str]:
    clean = ui_modern_theme.to_english_digits(ui_modern_theme.strip_bidi_controls(raw)).strip()
    if "•" in clean:
        left_p, right_p = [pt.strip() for pt in clean.split("•", 1)]
        if left_p and right_p:
            return left_p, right_p
    return clean, ""


def _v7_polish_estimate_strip(gui) -> None:
    def _walk(w: tk.Misc):
        yield w
        for ch in w.winfo_children():
            yield from _walk(ch)

    for w in _walk(gui.root):
        if w.winfo_class() != "Label":
            continue
        try:
            raw = str(w.cget("text") or "")
        except Exception:
            continue
        clean_check = ui_modern_theme.strip_bidi_controls(raw)
        if ("تقدير كل" in clean_check and "القيمة التقديرية" in clean_check) or (
            "د.ك" in clean_check and "•" in clean_check and "توكن" in clean_check
        ):
            tv_name = str(w.cget("textvariable") or "")
            sv = None
            if tv_name:
                for val in vars(gui).values():
                    if isinstance(val, tk.StringVar) and str(getattr(val, "_name", "")) == tv_name:
                        sv = val
                        break
            if os.environ.get("ABS_V7_DIAG") == "1":
                print("DIAG_EST_LABEL_RAW:", repr(raw))
                print("DIAG_EST_TV:", repr(tv_name))

            if w.winfo_manager() != "pack":
                return
            p_info = dict(w.pack_info())
            parent = w.master
            p_info.pop("in", None)
            bg = w.cget("bg")
            fg = w.cget("fg")
            fnt = w.cget("font")

            row_est = tk.Frame(parent, bg=bg, bd=0)
            r_var = tk.StringVar(value="")
            l_var = tk.StringVar(value="")

            lbl_r = tk.Label(
                row_est, textvariable=r_var, bg=bg, fg=fg, font=fnt, anchor="e", justify="right"
            )
            lbl_r.pack(side="right", padx=(10, 4))
            lbl_l = tk.Label(
                row_est, textvariable=l_var, bg=bg, fg=fg, font=fnt, anchor="w", justify="right"
            )
            lbl_l.pack(side="left", padx=(4, 10))

            w.pack_forget()
            row_est.pack(**p_info)
            gui._v7_est_row = row_est
#             gui._v7_est_right_var = r_var
#             gui._v7_est_left_var = l_var

            def _update_est(*_a, src_sv=sv, fallback_txt=raw) -> None:
                cur_txt = str(src_sv.get() if src_sv is not None else fallback_txt)
                p1, p2 = _v7_split_estimate_text(cur_txt)
                r_var.set(ui_modern_theme.format_rtl_line(p1) if p1 else "")
                l_var.set(ui_modern_theme.format_rtl_line(p2) if p2 else "")

            _update_est()
            if sv is not None:
                sv.trace_add("write", _update_est)
            return


def _v7_polish_buttons_and_radios(gui) -> None:
    def _walk(w: tk.Misc):
        yield w
        for ch in w.winfo_children():
            yield from _walk(ch)

    for w in _walk(gui.root):
        cls = w.winfo_class()
        try:
            clean_t = ui_modern_theme.strip_bidi_controls(str(w.cget("text") or "")).strip()
        except Exception:
            clean_t = ""
        if cls == "Button":
            if clean_t in ("استعراض", "اختيار"):
                w.configure(width=9)
            elif clean_t == "فتح المجلد":
                w.configure(width=10)
        elif cls == "Radiobutton" and any(k in clean_t for k in ("الكتاب كاملاً", "نطاق صفحات")):
            if w.winfo_manager() == "pack":
                w.pack_configure(padx=(8, 18))


def _v7_apply_ui_polish(gui) -> None:
    if getattr(gui, "_v7_polished", False):
        return
    gui._v7_polished = True
    try:
        if hasattr(gui, "from_entry"):
            _v7_force_entry_ascii_digits(gui, gui.from_entry)
        if hasattr(gui, "to_entry"):
            _v7_force_entry_ascii_digits(gui, gui.to_entry)
        _v7_polish_estimate_strip(gui)
        _v7_polish_buttons_and_radios(gui)
    except Exception:
        pass


if "BookConverterGUI" in globals() and not getattr(BookConverterGUI.__init__, "_is_v7_wrapped", False):
    _prev_v7_init = BookConverterGUI.__init__

    def _v7_gui_init(self, *args, **kwargs):
        _prev_v7_init(self, *args, **kwargs)
        _v7_apply_ui_polish(self)

    _v7_gui_init._is_v7_wrapped = True
    BookConverterGUI.__init__ = _v7_gui_init


# === V10: تنظيف الواجهة الشامل + إزالة نظام الأكواد الوهمية + دليل الفوترة الواضح ===
_V10_GOOGLE_AI_KEYS_URL = "https://aistudio.google.com/api-keys"

_V10_FORBIDDEN_SNIPPETS = (
    "كود الشحن",
    "توليد كود",
    "نظام المحفظة",
    "شحن التوكنز",
    "باقات الشحن",
    "رابط الدفع",
    "محفظة التوكنز",
    "checkout_url",
)


def _v10_walk(widget: tk.Misc):
    yield widget
    for ch in widget.winfo_children():
        yield from _v10_walk(ch)


def _v10_widget_text(w: tk.Misc) -> str:
    parts = []
    for opt in ("text",):
        try:
            v = str(w.cget(opt) or "")
            if v:
                parts.append(v)
        except Exception:
            pass
    return ui_modern_theme.strip_bidi_controls(" ".join(parts)).strip()


def _v10_subtree_has_protected(gui, root_w: tk.Misc) -> bool:
    api_tv = str(gui.api_key_var) if hasattr(gui, "api_key_var") else ""
    wrk_tv = str(gui.workers_var) if hasattr(gui, "workers_var") else ""
    for w in _v10_walk(root_w):
        cls = w.winfo_class()
        try:
            tv = str(w.cget("textvariable") or "")
        except Exception:
            tv = ""
        try:
            vr = str(w.cget("variable") or "")
        except Exception:
            vr = ""
        if api_tv and tv == api_tv:
            return True
        if wrk_tv and (vr == wrk_tv or tv == wrk_tv):
            return True
        if cls == "Button" and any(k in _v10_widget_text(w) for k in ("حفظ الإعدادات", "حفظ الكل", "إظهار", "إخفاء", "اختبار الاتصال")):
            return True
    return False


def _v10_hide_widget(w: tk.Misc) -> None:
    for meth in ("pack_forget", "grid_forget", "place_forget"):
        try:
            getattr(w, meth)()
        except Exception:
            pass


def _v10_clean_billing_page(gui, parent: tk.Frame) -> None:
    """إزالة عناصر المحفظة والأكواد الوهمية مع الإبقاء الكامل على مفتاح API والسرعة والحفظ، وإضافة دليل مختصر."""
    bm_tv = str(gui.billing_mode) if hasattr(gui, "billing_mode") else ""
    cu_tv = str(gui.checkout_url_var) if hasattr(gui, "checkout_url_var") else ""

    # 1) فحص البطاقات المباشرة داخل صفحة الإعدادات
    for card in list(parent.winfo_children()):
        if _v10_subtree_has_protected(gui, card):
            # بطاقة تحتوي مفتاح API أو السرعة: ننظف فقط الصفوف الفرعية الخاصة بالمحفظة/الأكواد داخلها
            for sub in list(_v10_walk(card)):
                if sub is card:
                    continue
                if _v10_subtree_has_protected(gui, sub):
                    continue
                txt = _v10_widget_text(sub)
                try:
                    vr = str(sub.cget("variable") or "")
                except Exception:
                    vr = ""
                try:
                    tv = str(sub.cget("textvariable") or "")
                except Exception:
                    tv = ""
                if (
                    (bm_tv and vr == bm_tv)
                    or (cu_tv and tv == cu_tv)
                    or any(k in txt for k in _V10_FORBIDDEN_SNIPPETS)
                ):
                    _v10_hide_widget(sub)
        else:
            all_txt = " ".join(_v10_widget_text(w) for w in _v10_walk(card))
            has_bm = any(
                (bm_tv and str(getattr(w, "cget", lambda *_: "")("variable") or "") == bm_tv)
                for w in _v10_walk(card)
                if w.winfo_class() == "Radiobutton"
            )
            has_cu = any(
                (cu_tv and str(getattr(w, "cget", lambda *_: "")("textvariable") or "") == cu_tv)
                for w in _v10_walk(card)
                if w.winfo_class() == "Entry"
            )
            if has_bm or has_cu or any(k in all_txt for k in _V10_FORBIDDEN_SNIPPETS):
                _v10_hide_widget(card)

    # 2) إضافة بطاقة إرشادية واضحة لطريقة الحصول على المفتاح وتفعيل الفوترة
    help_card = gui._make_card(parent, "طريقة الحصول على المفتاح وتفعيل الفوترة (Google AI Studio)")
    steps = [
        "1) يعمل البرنامج مباشرة بمفتاحك الشخصي من Google AI Studio دون وسطاء أو أكواد شحن",
        "2) للاستخدام المجاني (Free tier): أنشئ مفتاحاً من صفحة API Keys والصقه بالأعلى ثم اضغط حفظ",
        "3) لرفع الحد اليومي والسرعة: لا توجد باقات مسبقة، بل اضغط Set up billing مقابل مفتاحك لربط بطاقتك (الدفع حسب الاستهلاك فقط)",
        "4) يمكنك متابعة استهلاكك والمبالغ الفعلية لحظياً من قسمَي Usage و Spend في القائمة اليسرى للموقع",
    ]
    for st in steps:
        gui._make_rtl_paragraph(
            help_card,
            st,
            bg=gui.card_bg,
            fg=gui.ink,
            font_size=9,
            width_chars=82,
            padx=2,
            pady=2,
        )

    btn_row = tk.Frame(help_card, bg=gui.card_bg)
    btn_row.pack(fill="x", pady=(8, 2))
    btn_open = tk.Button(
        btn_row,
        text=_ui_txt("فتح صفحة المفاتيح والفوترة في Google AI Studio"),
        command=lambda: webbrowser.open(_V10_GOOGLE_AI_KEYS_URL),
        bg=gui.gold,
        fg="#FFFFFF",
        activebackground=gui.gold_hover,
        activeforeground="#FFFFFF",
        relief="flat",
        font=(gui.font_ui, 9, "bold"),
        padx=14,
        pady=6,
        cursor="hand2",
    )
    btn_open.pack(side="right")


def _v10_build_clean_guide_page(gui, parent: tk.Frame) -> None:
    """إعادة بناء تبويب الدليل والإرشادات بشرح واضح ومفهوم للمستخدم بلا أي إشارة لأكواد الشحن."""
    for ch in list(parent.winfo_children()):
        ch.destroy()

    container = tk.Frame(parent, bg=gui.bg_canvas)
    container.pack(fill="both", expand=True)

    canvas = tk.Canvas(container, bg=gui.bg_canvas, highlightthickness=0, bd=0)
    sb = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
    inner = tk.Frame(canvas, bg=gui.bg_canvas)

    inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
    win_id = canvas.create_window((0, 0), window=inner, anchor="nw")
    canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win_id, width=e.width))
    canvas.configure(yscrollcommand=sb.set)

    sb.pack(side="left", fill="y")
    canvas.pack(side="right", fill="both", expand=True)

    def _on_wheel(ev):
        try:
            canvas.yview_scroll(int(-1 * (ev.delta / 120)), "units")
        except Exception:
            pass

    canvas.bind("<Enter>", lambda _e: canvas.bind_all("<MouseWheel>", _on_wheel))
    canvas.bind("<Leave>", lambda _e: canvas.unbind_all("<MouseWheel>"))

    sections = [
        (
            "أولاً: استخراج مفتاح Gemini API مجاناً",
            [
                "1) اضغط زر «إدارة المفتاح والفوترة» في الشريط الجانبي لفتح صفحة API Keys في Google AI Studio",
                "2) سجّل الدخول بحساب Google ثم اضغط الزر العلوي Create API key واختر مشروعاً ثم انسخ المفتاح",
                "3) انتقل إلى تبويب «مفتاح API والإعدادات» داخل البرنامج، الصق المفتاح، ثم اضغط حفظ",
            ],
        ),
        (
            "ثانياً: كيف تعمل الفوترة ورفع الحد اليومي (بدلاً من تعبئة الرصيد)",
            [
                "• في Google AI Studio لا يوجد شراء باقات مسبقة أو أكواد شحن؛ الخدمة تعمل بنظام الدفع حسب الاستخدام الفعلي (Pay-as-you-go)",
                "• يمكنك البدء مجاناً على الباقة المجانية (Free tier) لتجربة الكتب والصفحات دون ربط أي بطاقة",
                "• عندما ترغب برفع الحد اليومي وسرعة تحويل الكتب الطويلة: من صفحة API Keys اضغط رابط Set up billing مقابل المفتاح الذي تستخدمه في البرنامج",
                "• اربط بطاقتك البنكية (فيزا أو ماستركارد) وأكمل التفعيل؛ سيتحوّل المفتاح تلقائياً دون الحاجة لتغييره داخل البرنامج",
                "• لمتابعة الاستهلاك والتكلفة أولاً بأول: افتح قسم Usage أو Spend من القائمة اليسرى داخل Google AI Studio",
            ],
        ),
        (
            "ثالثاً: أفضل إعدادات لتحويل كتاب كامل بدقة عالية",
            [
                "• على الباقة المجانية (Free tier): اختر سرعة «متوازنة (2) - Recommended» لتجنب التوقف المؤقت بسبب حد الطلبات في الدقيقة",
                "• بعد تفعيل الفوترة: يمكنك اختيار سرعة «سريعة (4)» لإنجاز الكتب الكبيرة بسرعة واستقرار",
                "• جرّب أولاً نطاقاً صغيراً (مثلاً 10 صفحات) للتحقق من الخط والمقاس قبل تشغيل الكتاب كاملاً",
                "• بعد الانتهاء افتح ملف تقرير الأمانة العلمية (_audit_diff.html) وراجع القسم الخامس (فاحص الجودة الآلي) خلال دقائق بدل قراءة الكتاب كله",
            ],
        ),
        (
            "رابعاً: الأمان والاستكمال التلقائي ومنع السكون",
            [
                "• يمنع البرنامج دخول جهازك في وضع السكون تلقائياً طوال فترة الرقمنة، ويعيد النظام لوضعه الطبيعي فور الانتهاء",
                "• كل صفحة تُفرّغ وتُراجع تُحفظ فوراً في الذاكرة المحلية؛ فإذا أوقفت العملية أو انقطع الإنترنت يمكنك الاستكمال من تبويب «كتب قيد الإنجاز» دون إعادة استهلاك التوكنز",
            ],
        ),
    ]

    for sec_title, bullets in sections:
        card = gui._make_card(inner, sec_title)
        for line in bullets:
            gui._make_rtl_paragraph(
                card,
                line,
                bg=gui.card_bg,
                fg=gui.ink,
                font_size=9,
                width_chars=84,
                padx=2,
                pady=2,
            )

    cta_card = gui._make_card(inner, "وصول سريع")
    cta_row = tk.Frame(cta_card, bg=gui.card_bg)
    cta_row.pack(fill="x", pady=4)
    tk.Button(
        cta_row,
        text=_ui_txt("فتح صفحة المفاتيح والفوترة (Google AI Studio)"),
        command=lambda: webbrowser.open(_V10_GOOGLE_AI_KEYS_URL),
        bg=gui.gold,
        fg="#FFFFFF",
        activebackground=gui.gold_hover,
        activeforeground="#FFFFFF",
        relief="flat",
        font=(gui.font_ui, 9, "bold"),
        padx=14,
        pady=6,
        cursor="hand2",
    ).pack(side="right", padx=(0, 8))
    tk.Button(
        cta_row,
        text=_ui_txt("الانتقال إلى مفتاح API والإعدادات"),
        command=lambda: gui._select_page(2),
        bg=gui.nav_bg,
        fg="#FFFFFF",
        activebackground=gui.nav_active,
        activeforeground="#FFFFFF",
        relief="flat",
        font=(gui.font_ui, 9, "bold"),
        padx=14,
        pady=6,
        cursor="hand2",
    ).pack(side="right")


def _v10_polish_estimate_and_sidebar(gui) -> None:
    """تحديث زر الشريط الجانبي وتسمية التبويب وفصل شريط تقدير التوكنز والتكلفة بشكل نظيف."""
    # 1) تحديث اسم تبويب الإعدادات في القائمة الجانبية
    if hasattr(gui, "nav_buttons") and len(gui.nav_buttons) > 2:
        gui.nav_buttons[2].configure(text=_ui_txt("مفتاح API والإعدادات"))

    # 2) تحويل زر «شحن التوكنز والباقات» في الشريط الجانبي إلى زر فتح Google AI Studio
    for w in _v10_walk(gui.root):
        if w.winfo_class() == "Button":
            txt = _v10_widget_text(w)
            if any(k in txt for k in ("شحن التوكنز", "إدارة الرصيد")):
                w.configure(
                    text=_ui_txt("إدارة المفتاح والفوترة"),
                    command=lambda: webbrowser.open(_V10_GOOGLE_AI_KEYS_URL),
                )

    # 3) إصلاح شريط تقدير التوكنز والتكلفة في البطاقة الثانية (سواء عبر text أو textvariable)
    for w in _v10_walk(gui.root):
        if w.winfo_class() != "Label" or w.winfo_manager() != "pack":
            continue
        txt = _v10_widget_text(w)
        if ("تقدير كل" in txt and "القيمة التقديرية" in txt) or ("170,000" in txt and "250,000" in txt and "•" in txt):
            tv_name = str(w.cget("textvariable") or "")
            sv = None
            if tv_name:
                for val in vars(gui).values():
                    if isinstance(val, tk.StringVar) and str(getattr(val, "_name", "")) == tv_name:
                        sv = val
                        break
            p_info = dict(w.pack_info())
            parent = w.master
            p_info.pop("in", None)
            bg = w.cget("bg")
            fg = w.cget("fg")
            fnt = w.cget("font")

            row_est = tk.Frame(parent, bg=bg, bd=0)
            r_var = tk.StringVar(value="")
            l_var = tk.StringVar(value="")
            tk.Label(row_est, textvariable=r_var, bg=bg, fg=fg, font=fnt, anchor="e", justify="right").pack(side="right", padx=(10, 6))
            tk.Label(row_est, textvariable=l_var, bg=bg, fg=fg, font=fnt, anchor="w", justify="right").pack(side="left", padx=(6, 10))
            w.pack_forget()
            row_est.pack(**p_info)
            gui._v10_est_row = row_est

            def _sync_est(*_a, src_sv=sv, fallback=txt) -> None:
                raw = str(src_sv.get() if src_sv is not None else fallback)
                clean = ui_modern_theme.to_english_digits(ui_modern_theme.strip_bidi_controls(raw)).strip()
                if "•" in clean:
                    p1, p2 = [x.strip() for x in clean.split("•", 1)]
                else:
                    p1, p2 = clean, ""
                r_var.set(ui_modern_theme.format_rtl_line(p1) if p1 else "")
                l_var.set(ui_modern_theme.format_rtl_line(p2) if p2 else "")

            _sync_est()
            if sv is not None:
                sv.trace_add("write", _sync_est)
            break


if "BookConverterGUI" in globals() and not getattr(BookConverterGUI, "_is_v10_cleaned", False):
    _prev_v10_billing = BookConverterGUI._build_billing_page
    _prev_v10_init = BookConverterGUI.__init__

    def _v10_build_billing_page(self, parent: tk.Frame) -> None:
        _prev_v10_billing(self, parent)
        _v10_clean_billing_page(self, parent)

    def _v10_open_topup_dialog(self, shortage_tokens: int = 0, shortage_pages: int = 0) -> None:
        ans = messagebox.askyesno(
            "إدارة المفتاح والفوترة",
            "يعمل البرنامج مباشرة بمفتاحك الشخصي في Google AI Studio بنظام الدفع حسب الاستخدام (Pay-as-you-go).\n\nهل تريد فتح صفحة المفاتيح والفوترة (API Keys) الآن؟",
            parent=self.root,
        )
        if ans:
            webbrowser.open(_V10_GOOGLE_AI_KEYS_URL)

    def _v10_init(self, *args, **kwargs):
        _prev_v10_init(self, *args, **kwargs)
        try:
            self.billing_mode.set("byok")
            self._refresh_wallet_display()
        except Exception:
            pass
        _v10_polish_estimate_and_sidebar(self)

    BookConverterGUI._build_billing_page = _v10_build_billing_page
    BookConverterGUI._build_guide_page = _v10_build_clean_guide_page
    BookConverterGUI._open_topup_dialog = _v10_open_topup_dialog
    BookConverterGUI.__init__ = _v10_init
    BookConverterGUI._is_v10_cleaned = True


# === V11: إصلاح عرض فقرات الدليل والإعدادات + تلوينها مع الثيم الداكن/الفاتح + تدقيق الواجهة ===
def _v11_add_guide_label(gui, parent: tk.Widget, text: str, is_bullet: bool = True) -> tk.Label:
    """إنشاء فقرة إرشادية واضحة ومضمونة الظهور وتتجاوب تلقائياً مع الوضع الداكن والفاتح."""
    lbl = tk.Label(
        parent,
        text=ui_modern_theme.format_rtl_text(text),
        bg=gui.card_bg,
        fg=gui.ink,
        font=(gui.font_ui, 9),
        anchor="e",
        justify="right",
        wraplength=670,
    )
    lbl.pack(fill="x", padx=(14, 16), pady=(3, 4))
    if not hasattr(gui, "_v11_themed_labels"):
        gui._v11_themed_labels = []
    gui._v11_themed_labels.append(lbl)
    return lbl


def _v11_sync_theme_colors(gui) -> None:
    """تحديث ألوان فقرات الدليل والبطاقات والخط الذهبي بعد كل تغيير للثيم."""
    pal = getattr(ui_modern_theme, "ACTIVE_PALETTE", {}) or {}
    c_bg = pal.get("card_bg", getattr(gui, "card_bg", "#FFFFFF"))
    t_fg = pal.get("text_main", getattr(gui, "ink", "#142621"))
    for lbl in list(getattr(gui, "_v11_themed_labels", [])):
        try:
            if lbl.winfo_exists():
                lbl.configure(bg=c_bg, fg=t_fg)
        except Exception:
            pass
    swp = getattr(gui, "_top_sweep", None)
    if swp is not None:
        try:
            if swp.winfo_exists():
                swp.place(relx=0.0, y=0, anchor="nw", relwidth=1.0, height=2)
        except Exception:
            pass


def _v11_build_guide_page(gui, parent: tk.Frame) -> None:
    """بناء تبويب الدليل والإرشادات ببطاقات مفتوحة ومقروءة بالكامل دون الحاجة للضغط عليها."""
    for ch in list(parent.winfo_children()):
        ch.destroy()

    container = tk.Frame(parent, bg=gui.bg_canvas)
    container.pack(fill="both", expand=True)

    canvas = tk.Canvas(container, bg=gui.bg_canvas, highlightthickness=0, bd=0)
    sb = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
    inner = tk.Frame(canvas, bg=gui.bg_canvas)

    inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
    win_id = canvas.create_window((0, 0), window=inner, anchor="nw")
    canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win_id, width=e.width))
    canvas.configure(yscrollcommand=sb.set)

    sb.pack(side="left", fill="y")
    canvas.pack(side="right", fill="both", expand=True)

    def _on_wheel(ev):
        try:
            canvas.yview_scroll(int(-1 * (ev.delta / 120)), "units")
        except Exception:
            pass

    canvas.bind("<Enter>", lambda _e: canvas.bind_all("<MouseWheel>", _on_wheel))
    canvas.bind("<Leave>", lambda _e: canvas.unbind_all("<MouseWheel>"))

    sections = [
        (
            "أولاً: استخراج مفتاح Gemini API مجاناً",
            [
                "1) اضغط زر «إدارة المفتاح والفوترة» في الشريط الجانبي لفتح صفحة API Keys في Google AI Studio",
                "2) سجّل الدخول بحساب Google ثم اضغط Create API key واختر مشروعاً وانسخ المفتاح",
                "3) افتح تبويب «مفتاح API والإعدادات» داخل البرنامج، الصق المفتاح، ثم اضغط حفظ",
            ],
        ),
        (
            "ثانياً: كيف تعمل الفوترة ورفع الحد اليومي (بدلاً من تعبئة الرصيد)",
            [
                "• في Google AI Studio لا يوجد شراء باقات مسبقة أو أكواد شحن؛ الخدمة تعمل بنظام الدفع حسب الاستخدام الفعلي (Pay-as-you-go)",
                "• يمكنك البدء مجاناً على الباقة المجانية (Free tier) لتجربة الكتب والصفحات دون ربط أي بطاقة",
                "• لرفع الحد اليومي وسرعة تحويل الكتب الطويلة: من صفحة API Keys اضغط رابط Set up billing مقابل المفتاح الذي تستخدمه في البرنامج",
                "• اربط بطاقتك البنكية (فيزا أو ماستركارد) وأكمل التفعيل؛ سيتحوّل المفتاح تلقائياً دون الحاجة لتغييره داخل البرنامج",
                "• لمتابعة الاستهلاك والتكلفة أولاً بأول: افتح قسم Usage أو Spend من القائمة اليسرى داخل Google AI Studio",
            ],
        ),
        (
            "ثالثاً: أفضل إعدادات لتحويل كتاب كامل بدقة عالية",
            [
                "• على الباقة المجانية (Free tier): اختر سرعة «متوازنة (2)» لتجنب التوقف المؤقت بسبب حد الطلبات في الدقيقة",
                "• بعد تفعيل الفوترة: يمكنك اختيار سرعة «سريعة (4)» لإنجاز الكتب الكبيرة بسرعة واستقرار",
                "• جرّب أولاً نطاقاً صغيراً (مثلاً 10 صفحات) للتحقق من الخط والمقاس قبل تشغيل الكتاب كاملاً",
                "• بعد الانتهاء افتح ملف تقرير الأمانة العلمية (_audit_diff.html) وراجع القسم الخامس (فاحص الجودة الآلي) خلال دقائق بدل قراءة الكتاب كله",
            ],
        ),
        (
            "رابعاً: الأمان والاستكمال التلقائي ومنع السكون",
            [
                "• يمنع البرنامج دخول جهازك في وضع السكون تلقائياً طوال فترة الرقمنة، ويعيد النظام لوضعه الطبيعي فور الانتهاء",
                "• كل صفحة تُفرّغ وتُراجع تُحفظ فوراً في الذاكرة المحلية؛ فإذا أوقفت العملية أو انقطع الإنترنت يمكنك الاستكمال من تبويب «كتب قيد الإنجاز» دون إعادة استهلاك التوكنز",
            ],
        ),
    ]

    for sec_title, bullets in sections:
        card = gui._make_card(inner, sec_title)
        for line in bullets:
            _v11_add_guide_label(gui, card, line)
        tk.Frame(card, bg=gui.card_bg, height=6).pack(fill="x")

    cta_card = gui._make_card(inner, "وصول سريع")
    cta_row = tk.Frame(cta_card, bg=gui.card_bg)
    cta_row.pack(fill="x", padx=14, pady=(4, 10))
    tk.Button(
        cta_row,
        text=_ui_txt("فتح صفحة المفاتيح والفوترة (Google AI Studio)"),
        command=lambda: webbrowser.open(_V10_GOOGLE_AI_KEYS_URL),
        bg=gui.gold,
        fg="#FFFFFF",
        activebackground=gui.gold_hover,
        activeforeground="#FFFFFF",
        relief="flat",
        font=(gui.font_ui, 9, "bold"),
        padx=14,
        pady=6,
        cursor="hand2",
    ).pack(side="right", padx=(0, 8))
    tk.Button(
        cta_row,
        text=_ui_txt("الانتقال إلى مفتاح API والإعدادات"),
        command=lambda: gui._select_page(2),
        bg=gui.nav_bg,
        fg="#FFFFFF",
        activebackground=gui.nav_active,
        activeforeground="#FFFFFF",
        relief="flat",
        font=(gui.font_ui, 9, "bold"),
        padx=14,
        pady=6,
        cursor="hand2",
    ).pack(side="right")


if "BookConverterGUI" in globals() and not getattr(BookConverterGUI, "_is_v11_fixed", False):
    _prev_v11_billing = BookConverterGUI._build_billing_page
    _prev_v11_init = BookConverterGUI.__init__

    def _v11_build_billing_page(self, parent: tk.Frame) -> None:
        _prev_v11_billing(self, parent)
        # استبدال بطاقة الإرشاد المختصرة في تبويب الإعدادات ببطاقة مضمونة الظهور
        for ch in list(parent.winfo_children()):
            txt_all = " ".join(_v10_widget_text(w) for w in _v10_walk(ch))
            if "طريقة الحصول على المفتاح وتفعيل الفوترة" in txt_all:
                ch.destroy()
        help_card = self._make_card(parent, "طريقة الحصول على المفتاح وتفعيل الفوترة (Google AI Studio)")
        for st in (
            "1) يعمل البرنامج مباشرة بمفتاحك الشخصي من Google AI Studio دون وسطاء أو أكواد شحن",
            "2) للاستخدام المجاني (Free tier): أنشئ مفتاحاً من API Keys والصقه بالأعلى ثم اضغط حفظ",
            "3) لرفع الحد اليومي: اضغط Set up billing مقابل مفتاحك لربط بطاقتك (الدفع حسب الاستهلاك فقط)",
            "4) لمتابعة الاستهلاك والتكلفة: افتح قسمَي Usage و Spend في القائمة اليسرى للموقع",
        ):
            _v11_add_guide_label(self, help_card, st)
        btn_row = tk.Frame(help_card, bg=self.card_bg)
        btn_row.pack(fill="x", padx=14, pady=(6, 10))
        tk.Button(
            btn_row,
            text=_ui_txt("فتح صفحة المفاتيح والفوترة في Google AI Studio"),
            command=lambda: webbrowser.open(_V10_GOOGLE_AI_KEYS_URL),
            bg=self.gold,
            fg="#FFFFFF",
            activebackground=self.gold_hover,
            activeforeground="#FFFFFF",
            relief="flat",
            font=(self.font_ui, 9, "bold"),
            padx=14,
            pady=6,
            cursor="hand2",
        ).pack(side="right")

    def _v11_init(self, *args, **kwargs):
        _prev_v11_init(self, *args, **kwargs)
        self.root.after(140, lambda: _v11_sync_theme_colors(self))
        self.root.after(400, lambda: _v11_sync_theme_colors(self))

    # ربط تحديث ألوان فقرات الدليل مع دالة apply_dynamic_theme
    if hasattr(ui_modern_theme, "apply_dynamic_theme") and not getattr(ui_modern_theme.apply_dynamic_theme, "_is_v11_wrapped", False):
        _prev_v11_apply_theme = ui_modern_theme.apply_dynamic_theme

        def _v11_apply_dynamic_theme(gui, *args, **kwargs):
            res = _prev_v11_apply_theme(gui, *args, **kwargs)
            _v11_sync_theme_colors(gui)
            return res

        _v11_apply_dynamic_theme._is_v11_wrapped = True
        ui_modern_theme.apply_dynamic_theme = _v11_apply_dynamic_theme

    BookConverterGUI._build_guide_page = _v11_build_guide_page
    BookConverterGUI._build_billing_page = _v11_build_billing_page
    BookConverterGUI.__init__ = _v11_init
    BookConverterGUI._is_v11_fixed = True


# === V12: إصلاح اتجاه سطور الدليل والإعدادات + تنظيف النصوص القديمة + رفع الخط الذهبي ===
def _v12_add_row(gui, parent: tk.Widget, badge: str, text: str) -> None:
    """صف إرشادي نظيف: شارة مستقلة يميناً + نص عربي صافٍ دون wraplength لمنع الانقلاب والتقطيع."""
    row = tk.Frame(parent, bg=gui.card_bg)
    row.pack(fill="x", padx=(14, 16), pady=(3, 4))

    b_lbl = tk.Label(
        row,
        text=badge,
        bg=gui.card_bg,
        fg=gui.gold,
        font=(gui.font_ui, 9, "bold"),
        width=2,
        anchor="e",
    )
    b_lbl.pack(side="right", padx=(6, 0))

    t_lbl = tk.Label(
        row,
        text=ui_modern_theme.format_rtl_line(text),
        bg=gui.card_bg,
        fg=gui.ink,
        font=(gui.font_ui, 9),
        anchor="e",
        justify="right",
    )
    t_lbl.pack(side="right", fill="x", expand=True)

    if not hasattr(gui, "_v12_rows"):
        gui._v12_rows = []
    gui._v12_rows.append((row, b_lbl, t_lbl))


def _v12_sync_colors(gui) -> None:
    pal = getattr(ui_modern_theme, "ACTIVE_PALETTE", {}) or {}
    c_bg = pal.get("card_bg", getattr(gui, "card_bg", "#FFFFFF"))
    t_fg = pal.get("text_main", getattr(gui, "ink", "#142621"))
    g_fg = pal.get("gold", getattr(gui, "gold", "#C29553"))
    for row, b_lbl, t_lbl in list(getattr(gui, "_v12_rows", [])):
        try:
            if row.winfo_exists():
                row.configure(bg=c_bg)
                b_lbl.configure(bg=c_bg, fg=g_fg)
                t_lbl.configure(bg=c_bg, fg=t_fg)
        except Exception:
            pass
    swp = getattr(gui, "_top_sweep", None)
    if swp is not None:
        try:
            if swp.winfo_exists():
                swp.place(relx=0.0, y=0, anchor="nw", relwidth=1.0, height=2)
                swp.lift()
        except Exception:
            pass


def _v12_build_guide_page(gui, parent: tk.Frame) -> None:
    for ch in list(parent.winfo_children()):
        ch.destroy()

    container = tk.Frame(parent, bg=gui.bg_canvas)
    container.pack(fill="both", expand=True)

    canvas = tk.Canvas(container, bg=gui.bg_canvas, highlightthickness=0, bd=0)
    sb = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
    inner = tk.Frame(canvas, bg=gui.bg_canvas)

    inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
    win_id = canvas.create_window((0, 0), window=inner, anchor="nw")
    canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win_id, width=e.width))
    canvas.configure(yscrollcommand=sb.set)

    sb.pack(side="left", fill="y")
    canvas.pack(side="right", fill="both", expand=True)

    def _on_wheel(ev):
        try:
            canvas.yview_scroll(int(-1 * (ev.delta / 120)), "units")
        except Exception:
            pass

    canvas.bind("<Enter>", lambda _e: canvas.bind_all("<MouseWheel>", _on_wheel))
    canvas.bind("<Leave>", lambda _e: canvas.unbind_all("<MouseWheel>"))

    sections = [
        (
            "أولاً: استخراج مفتاح جيميناي المجاني",
            [
                ("1", "اضغط زر «إدارة المفتاح والفوترة» في الشريط الجانبي لفتح صفحة المفاتيح"),
                ("2", "سجّل الدخول بحساب قوقل ثم اضغط زر إنشاء مفتاح جديد وانسخه"),
                ("3", "افتح تبويب «مفتاح API والإعدادات» بالبرنامج، الصق المفتاح، ثم اضغط حفظ الكل"),
            ],
        ),
        (
            "ثانياً: كيف تعمل الفوترة ورفع الحد اليومي (بدلاً من تعبئة الرصيد)",
            [
                ("•", "لا يوجد شراء باقات مسبقة أو أكواد شحن؛ الخدمة تعمل بنظام الدفع حسب الاستهلاك الفعلي"),
                ("•", "يمكنك البدء مجاناً على الباقة المجانية لتجربة الكتب والصفحات دون ربط أي بطاقة"),
                ("•", "لرفع الحد اليومي والسرعة: اضغط رابط إعداد الفوترة مقابل مفتاحك في صفحة المفاتيح"),
                ("•", "اربط بطاقتك البنكية وأكمل التفعيل؛ سيتحوّل المفتاح تلقائياً دون الحاجة لتغييره بالبرنامج"),
                ("•", "لمتابعة الاستهلاك والمبالغ أولاً بأول: افتح قسم الاستهلاك والإنفاق في القائمة اليسرى للموقع"),
            ],
        ),
        (
            "ثالثاً: أفضل إعدادات لتحويل كتاب كامل بدقة عالية",
            [
                ("•", "على الباقة المجانية: اختر سرعة «متوازنة (2)» لتجنب التوقف المؤقت بسبب حد الطلبات"),
                ("•", "بعد تفعيل الفوترة: يمكنك اختيار سرعة «سريعة (4)» لإنجاز الكتب الكبيرة باستقرار"),
                ("•", "جرّب أولاً نطاقاً صغيراً من عشر صفحات للتحقق من الخط والمقاس قبل تشغيل الكتاب كاملاً"),
                ("•", "بعد الانتهاء افتح تقرير الفروقات وراجع القسم الخامس لفحص جودة النص خلال دقائق"),
            ],
        ),
        (
            "رابعاً: الأمان والاستكمال التلقائي ومنع السكون",
            [
                ("•", "يمنع البرنامج دخول جهازك في وضع السكون تلقائياً طوال الرقمنة ويعيده لوضعه الطبيعي بعدها"),
                ("•", "كل صفحة تُحفظ فور إنجازها؛ فإذا توقفت العملية يمكنك الاستكمال دون إعادة استهلاك التوكنز"),
            ],
        ),
    ]

    for sec_title, items in sections:
        card = gui._make_card(inner, sec_title)
        for badge, line in items:
            _v12_add_row(gui, card, badge, line)
        tk.Frame(card, bg=gui.card_bg, height=6).pack(fill="x")

    cta_card = gui._make_card(inner, "وصول سريع")
    cta_row = tk.Frame(cta_card, bg=gui.card_bg)
    cta_row.pack(fill="x", padx=14, pady=(4, 10))
    tk.Button(
        cta_row,
        text=_ui_txt("فتح صفحة المفاتيح والفوترة"),
        command=lambda: webbrowser.open(_V10_GOOGLE_AI_KEYS_URL),
        bg=gui.gold,
        fg="#FFFFFF",
        activebackground=gui.gold_hover,
        activeforeground="#FFFFFF",
        relief="flat",
        font=(gui.font_ui, 9, "bold"),
        padx=14,
        pady=6,
        cursor="hand2",
    ).pack(side="right", padx=(0, 8))
    tk.Button(
        cta_row,
        text=_ui_txt("الانتقال إلى الإعدادات"),
        command=lambda: gui._select_page(2),
        bg=gui.nav_bg,
        fg="#FFFFFF",
        activebackground=gui.nav_active,
        activeforeground="#FFFFFF",
        relief="flat",
        font=(gui.font_ui, 9, "bold"),
        padx=14,
        pady=6,
        cursor="hand2",
    ).pack(side="right")


if "BookConverterGUI" in globals() and not getattr(BookConverterGUI, "_is_v12_fixed", False):
    _prev_v12_billing = BookConverterGUI._build_billing_page
    _prev_v12_init = BookConverterGUI.__init__

    def _v12_build_billing_page(self, parent: tk.Frame) -> None:
        _prev_v12_billing(self, parent)

        # 1) تنظيف النصوص القديمة الخاصة بالنظامين وبوابة الدفع
        for w in list(_v10_walk(parent)):
            if w.winfo_class() == "Label":
                txt = _v10_widget_text(w)
                if "متطابقة تماماً في النظامين" in txt:
                    _v10_hide_widget(w)
                elif txt == "نظام الرصيد ومحرك المعالجة":
                    w.configure(text=_ui_txt("محرك المعالجة وسرعة التحويل"))
                elif txt == "مفتاح الاتصال وبوابة الدفع":
                    w.configure(text=_ui_txt("مفتاح الاتصال السحابي"))

        # 2) استبدال بطاقة الإرشاد المختصرة ببطاقة عربية صافية ومرتبة
        for ch in list(parent.winfo_children()):
            txt_all = " ".join(_v10_widget_text(w) for w in _v10_walk(ch))
            if "طريقة الحصول على المفتاح وتفعيل الفوترة" in txt_all:
                ch.destroy()

        help_card = self._make_card(parent, "طريقة الحصول على المفتاح وتفعيل الفوترة")
        for badge, st in (
            ("1", "يعمل البرنامج مباشرة بمفتاحك الشخصي من منصة قوقل دون وسطاء أو أكواد شحن"),
            ("2", "للاستخدام المجاني: أنشئ مفتاحاً من صفحة المفاتيح والصقه بالأعلى ثم اضغط حفظ الكل"),
            ("3", "لرفع الحد اليومي: اضغط رابط إعداد الفوترة مقابل مفتاحك لربط بطاقتك والدفع حسب الاستهلاك"),
            ("4", "لمتابعة الاستهلاك والتكلفة: افتح قسم الاستهلاك والإنفاق من القائمة اليسرى للموقع"),
        ):
            _v12_add_row(self, help_card, badge, st)

        btn_row = tk.Frame(help_card, bg=self.card_bg)
        btn_row.pack(fill="x", padx=14, pady=(6, 10))
        tk.Button(
            btn_row,
            text=_ui_txt("فتح صفحة المفاتيح والفوترة"),
            command=lambda: webbrowser.open(_V10_GOOGLE_AI_KEYS_URL),
            bg=self.gold,
            fg="#FFFFFF",
            activebackground=self.gold_hover,
            activeforeground="#FFFFFF",
            relief="flat",
            font=(self.font_ui, 9, "bold"),
            padx=14,
            pady=6,
            cursor="hand2",
        ).pack(side="right")

    def _v12_init(self, *args, **kwargs):
        _prev_v12_init(self, *args, **kwargs)
        self.root.after(150, lambda: _v12_sync_colors(self))
        self.root.after(450, lambda: _v12_sync_colors(self))

    if hasattr(ui_modern_theme, "apply_dynamic_theme") and not getattr(ui_modern_theme.apply_dynamic_theme, "_is_v12_wrapped", False):
        _prev_v12_apply_theme = ui_modern_theme.apply_dynamic_theme

        def _v12_apply_dynamic_theme(gui, *args, **kwargs):
            res = _prev_v12_apply_theme(gui, *args, **kwargs)
            _v12_sync_colors(gui)
            return res

        _v12_apply_dynamic_theme._is_v12_wrapped = True
        ui_modern_theme.apply_dynamic_theme = _v12_apply_dynamic_theme

    BookConverterGUI._build_guide_page = _v12_build_guide_page
    BookConverterGUI._build_billing_page = _v12_build_billing_page
    BookConverterGUI.__init__ = _v12_init
    BookConverterGUI._is_v12_fixed = True


# === V14: تحسين صياغة شريط التقدير ومنع تداخل الأقواس والأرقام ===
def _v14_rewrite_est_text(raw: str) -> tuple[str, str]:
    clean = ui_modern_theme.to_english_digits(ui_modern_theme.strip_bidi_controls(str(raw or ""))).strip()
    if not clean:
        return "", ""
    # الصيغة الافتراضية قبل اختيار كتاب
    if "170,000" in clean and "250,000" in clean:
        return (
            "التقدير لكل 100 صفحة — من 170,000 إلى 250,000 توكن",
            "التكلفة التقريبية — 0.184 د.ك أو 0.60 دولار",
        )
    # الصيغة الديناميكية بعد اختيار كتاب محدد
    if "•" in clean:
        p1, p2 = [x.strip() for x in clean.split("•", 1)]
    else:
        p1, p2 = clean, ""
    p1 = p1.replace(":", " —").replace("(", "").replace(")", "").strip()
    p2 = p2.replace(":", " —").replace("(", "").replace(")", "").strip()
    return p1, p2


if "BookConverterGUI" in globals() and not getattr(BookConverterGUI, "_is_v14_est_fixed", False):
    _prev_v14_init = BookConverterGUI.__init__

    def _v14_init(self, *args, **kwargs):
        _prev_v14_init(self, *args, **kwargs)
        row = getattr(self, "_v10_est_row", None)
        if row is not None and row.winfo_exists():
            lbls = [w for w in row.winfo_children() if w.winfo_class() == "Label"]
            if len(lbls) >= 2:
                r_lbl, l_lbl = lbls[0], lbls[1]
                r_lbl.configure(text=ui_modern_theme.format_rtl_line("التقدير لكل 100 صفحة — من 170,000 إلى 250,000 توكن"), textvariable="")
                l_lbl.configure(text=ui_modern_theme.format_rtl_line("التكلفة التقريبية — 0.184 د.ك أو 0.60 دولار"), textvariable="")
                # ربط أي تحديث لاحق لشريط التقدير عند اختيار كتاب
                for val in vars(self).values():
                    if isinstance(val, tk.StringVar):
                        cur = ui_modern_theme.strip_bidi_controls(str(val.get() or ""))
                        if "170,000" in cur or "القيمة التقديرية" in cur:
                            def _on_est_change(*_a, sv=val, rl=r_lbl, ll=l_lbl):
                                t1, t2 = _v14_rewrite_est_text(sv.get())
                                if rl.winfo_exists():
                                    rl.configure(text=ui_modern_theme.format_rtl_line(t1) if t1 else "")
                                if ll.winfo_exists():
                                    ll.configure(text=ui_modern_theme.format_rtl_line(t2) if t2 else "")
                            val.trace_add("write", _on_est_change)
                            break

    BookConverterGUI.__init__ = _v14_init
    BookConverterGUI._is_v14_est_fixed = True


# === V15: رصّ أجزاء شريط التقدير من اليمين لليسار لمنع انقلاب الأرقام نهائياً ===
_V15_TOKEN_RE = re.compile(r"(\d[\d.,]*|[:\-—/])")


def _v15_build_rtl_tokens(parent: tk.Frame, text: str, bg: str, fg: str, font) -> list[tk.Label]:
    """تقسيم النص إلى قطع مستقلة (عربي / أرقام / رموز) ورصّها من اليمين إلى اليسار."""
    for ch in list(parent.winfo_children()):
        ch.destroy()
    labels: list[tk.Label] = []
    parts = [p.strip() for p in _V15_TOKEN_RE.split(str(text or "")) if p and p.strip()]
    for p in parts:
        padx = (0, 2) if p == ":" else (3, 3)
        lbl = tk.Label(parent, text=p, bg=bg, fg=fg, font=font, bd=0, padx=0)
        lbl.pack(side="right", padx=padx)
        labels.append(lbl)
    return labels


def _v15_parse_est_segments(raw: str) -> tuple[str, str]:
    clean = ui_modern_theme.to_english_digits(ui_modern_theme.strip_bidi_controls(str(raw or ""))).strip()
    if not clean or ("170,000" in clean and "250,000" in clean):
        return (
            "تقدير استخدام التوكن لكل 100 صفحة 170.000 إلى 250.000 توكن",
            "التكلفة التقريبية: 0.6 دولار - 0.184 دك",
        )
    if "•" in clean:
        p1, p2 = [x.strip() for x in clean.split("•", 1)]
    else:
        p1, p2 = clean, ""
    p1 = p1.replace("(", "").replace(")", "").strip()
    p2 = p2.replace("(", "").replace(")", "").strip()
    return p1, p2


def _v15_sync_est_colors(gui) -> None:
    row = getattr(gui, "_v10_est_row", None)
    if row is None or not row.winfo_exists():
        return
    pal = getattr(ui_modern_theme, "ACTIVE_PALETTE", {}) or {}
    bg = pal.get("muted_bg", pal.get("card_bg", row.cget("bg")))
    fg = pal.get("text_main", getattr(gui, "ink", "#142621"))
    try:
        row.configure(bg=bg)
        for ch in row.winfo_children():
            ch.configure(bg=bg)
            for sub in ch.winfo_children():
                sub.configure(bg=bg, fg=fg)
    except Exception:
        pass


if "BookConverterGUI" in globals() and not getattr(BookConverterGUI, "_is_v15_est_rtl", False):
    _prev_v15_init = BookConverterGUI.__init__

    def _v15_init(self, *args, **kwargs):
        _prev_v15_init(self, *args, **kwargs)
        row = getattr(self, "_v10_est_row", None)
        if row is not None and row.winfo_exists():
            bg = row.cget("bg")
            fg = getattr(self, "ink", "#142621")
            fnt = (getattr(self, "font_ui", "Segoe UI"), 9, "bold")
            old_lbls = [w for w in row.winfo_children() if w.winfo_class() == "Label"]
            if old_lbls:
                try:
                    fg = old_lbls[0].cget("fg")
                    fnt = old_lbls[0].cget("font")
                except Exception:
                    pass
            for ch in list(row.winfo_children()):
                ch.destroy()

            right_box = tk.Frame(row, bg=bg, bd=0)
            right_box.pack(side="right", padx=(10, 6))
            left_box = tk.Frame(row, bg=bg, bd=0)
            left_box.pack(side="left", padx=(6, 10))
            self._v15_est_boxes = (right_box, left_box)

            def _render_est(raw_val: str = "") -> None:
                if not row.winfo_exists():
                    return
                cur_bg = row.cget("bg")
                pal = getattr(ui_modern_theme, "ACTIVE_PALETTE", {}) or {}
                cur_fg = pal.get("text_main", fg)
                t_right, t_left = _v15_parse_est_segments(raw_val)
                right_box.configure(bg=cur_bg)
                left_box.configure(bg=cur_bg)
                _v15_build_rtl_tokens(right_box, t_right, cur_bg, cur_fg, fnt)
                _v15_build_rtl_tokens(left_box, t_left, cur_bg, cur_fg, fnt)

            _render_est("")
            for val in vars(self).values():
                if isinstance(val, tk.StringVar):
                    cur = ui_modern_theme.strip_bidi_controls(str(val.get() or ""))
                    if "170,000" in cur or "القيمة التقديرية" in cur:
                        val.trace_add("write", lambda *_a, sv=val: _render_est(sv.get()))
                        break
            self.root.after(180, lambda: _v15_sync_est_colors(self))

    if hasattr(ui_modern_theme, "apply_dynamic_theme") and not getattr(ui_modern_theme.apply_dynamic_theme, "_is_v15_wrapped", False):
        _prev_v15_theme = ui_modern_theme.apply_dynamic_theme

        def _v15_apply_theme(gui, *args, **kwargs):
            res = _prev_v15_theme(gui, *args, **kwargs)
            _v15_sync_est_colors(gui)
            return res

        _v15_apply_theme._is_v15_wrapped = True
        ui_modern_theme.apply_dynamic_theme = _v15_apply_theme

    BookConverterGUI.__init__ = _v15_init
    BookConverterGUI._is_v15_est_rtl = True


# === V16: رابط وزر الدليل المصوّر لميزة رصيد 10$ الشهري (Google AI Pro) ===
def _v16_open_pro_credits_guide(gui) -> None:
    """فتح الدليل المصوّر المحلي في المتصفح الافتراضي."""
    candidates = [
        Path(__file__).resolve().parent / "guides" / "google_ai_pro_credits_guide.html",
        Path.cwd() / "guides" / "google_ai_pro_credits_guide.html",
    ]
    for p in candidates:
        if p.is_file():
            webbrowser.open(p.resolve().as_uri())
            return
    messagebox.showwarning(
        "الدليل المصوّر",
        "لم يتم العثور على ملف الدليل المصوّر (guides/google_ai_pro_credits_guide.html).",
        parent=getattr(gui, "root", None),
    )


def _v16_inject_guide_links(gui) -> None:
    """إضافة زر ورابط الدليل المصوّر في الشريط الجانبي وتبويبَي الإعدادات والدليل."""
    # 1) رابط احترافي أنيق في الشريط الجانبي أسفل زر «إدارة المفتاح والفوترة»
    for w in list(_v10_walk(gui.root)):
        if w.winfo_class() == "Button" and "إدارة المفتاح والفوترة" in _v10_widget_text(w):
            box = w.master
            if not getattr(box, "_v16_link_added", False):
                lnk = tk.Label(
                    box,
                    text=_ui_txt("دليل رصيد 10$ الشهري (بالصور)"),
                    bg=box.cget("bg"),
                    fg="#F2D08A",
                    font=(gui.font_ui, 8, "bold", "underline"),
                    cursor="hand2",
                    pady=4,
                )
                lnk.pack(fill="x", pady=(6, 0))
                lnk.bind("<Button-1>", lambda _e: _v16_open_pro_credits_guide(gui))
                lnk.bind("<Enter>", lambda _e, lbl=lnk: lbl.configure(fg="#FFFFFF"))
                lnk.bind("<Leave>", lambda _e, lbl=lnk: lbl.configure(fg="#F2D08A"))
                box._v16_link_added = True
                gui._v16_sidebar_link = lnk
            break

    # 2) زر داخل بطاقة الإرشاد في تبويب «مفتاح API والإعدادات» (تبويب 2)
    if hasattr(gui, "page_frames") and len(gui.page_frames) > 2:
        for w in list(_v10_walk(gui.page_frames[2])):
            if w.winfo_class() == "Button" and "فتح صفحة المفاتيح والفوترة" in _v10_widget_text(w):
                row = w.master
                if not getattr(row, "_v16_btn_added", False):
                    btn = tk.Button(
                        row,
                        text=_ui_txt("دليل رصيد 10$ الشهري (بالصور)"),
                        command=lambda: _v16_open_pro_credits_guide(gui),
                        bg=gui.nav_bg,
                        fg="#FFFFFF",
                        activebackground=gui.nav_active,
                        activeforeground="#FFFFFF",
                        relief="flat",
                        font=(gui.font_ui, 9, "bold"),
                        padx=14,
                        pady=6,
                        cursor="hand2",
                    )
                    btn.pack(side="right", padx=(0, 8))
                    row._v16_btn_added = True
                    gui._v16_billing_btn = btn
                break

    # 3) زر داخل بطاقة «وصول سريع» في تبويب «الدليل والإرشادات» (تبويب 3)
    if hasattr(gui, "page_frames") and len(gui.page_frames) > 3:
        for w in list(_v10_walk(gui.page_frames[3])):
            if w.winfo_class() == "Button" and "فتح صفحة المفاتيح والفوترة" in _v10_widget_text(w):
                row = w.master
                if not getattr(row, "_v16_btn_added", False):
                    btn = tk.Button(
                        row,
                        text=_ui_txt("دليل رصيد 10$ الشهري (بالصور)"),
                        command=lambda: _v16_open_pro_credits_guide(gui),
                        bg="#235C49",
                        fg="#FFFFFF",
                        activebackground=gui.nav_active,
                        activeforeground="#FFFFFF",
                        relief="flat",
                        font=(gui.font_ui, 9, "bold"),
                        padx=14,
                        pady=6,
                        cursor="hand2",
                    )
                    btn.pack(side="right", padx=(0, 8))
                    row._v16_btn_added = True
                    gui._v16_guide_btn = btn
                break


if "BookConverterGUI" in globals() and not getattr(BookConverterGUI, "_is_v16_guide_linked", False):
    _prev_v16_init = BookConverterGUI.__init__

    def _v16_init(self, *args, **kwargs):
        _prev_v16_init(self, *args, **kwargs)
        _v16_inject_guide_links(self)

    BookConverterGUI.__init__ = _v16_init
    BookConverterGUI._is_v16_guide_linked = True


# === V19: إضافة خانة اختيار تصدير Word (DOCX) في الواجهة ===
def _v19_inject_docx_checkbox(gui) -> None:
    if hasattr(gui, "var_export_docx"):
        return
    gui.var_export_docx = tk.BooleanVar(value=True)

    # البحث عن صف خيارات الصيغ (PDF / EPUB / KFX)
    target_row = None
    for w in list(_v10_walk(gui.root)):
        if w.winfo_class() == "Checkbutton":
            t = _v10_widget_text(w)
            if "KFX" in t or "EPUB" in t or "PDF" in t:
                target_row = w.master
                break

    if target_row is None or getattr(target_row, "_v19_docx_cb_added", False):
        return

    bg = target_row.cget("bg")
    fg = getattr(gui, "ink", "#142621")
    fnt = (getattr(gui, "font_ui", "Segoe UI"), 9, "bold")

    cb = tk.Checkbutton(
        target_row,
        text=_ui_txt("ملف وورد قابل للتعديل (DOCX)"),
        variable=gui.var_export_docx,
        bg=bg,
        fg=fg,
        activebackground=bg,
        activeforeground=fg,
        selectcolor=getattr(gui, "card_bg", "#FFFFFF"),
        font=fnt,
        cursor="hand2",
    )
    cb.pack(side="right", padx=(10, 4))
    target_row._v19_docx_cb_added = True
    gui._v19_docx_cb = cb


if "BookConverterGUI" in globals() and not getattr(BookConverterGUI, "_is_v19_docx_ui", False):
    _prev_v19_init = BookConverterGUI.__init__

    def _v19_init(self, *args, **kwargs):
        _prev_v19_init(self, *args, **kwargs)
        _v19_inject_docx_checkbox(self)

    # تمرير حالة الخانة لمحرك التحويل عبر متغير بيئة بسيط
    if hasattr(BookConverterGUI, "start_conversion"):
        _prev_v19_start = BookConverterGUI.start_conversion

        def _v19_start(self, *args, **kwargs):
            try:
                val = bool(self.var_export_docx.get()) if hasattr(self, "var_export_docx") else True
                os.environ["ABS_EXPORT_DOCX"] = "1" if val else "0"
            except Exception:
                os.environ["ABS_EXPORT_DOCX"] = "1"
            return _prev_v19_start(self, *args, **kwargs)

        BookConverterGUI.start_conversion = _v19_start

    BookConverterGUI.__init__ = _v19_init
    BookConverterGUI._is_v19_docx_ui = True


# === V21: محاكي EPUB المدمج وأزرار Thorium و Kindle Previewer ===
import html as _v21_html
import subprocess as _v21_subprocess
import tempfile as _v21_tempfile
import webbrowser as _v21_webbrowser
import zipfile as _v21_zipfile
from tkinter import filedialog as _v21_fd, messagebox as _v21_mb

_V21_KINDLE_PREVIEWER_URL = "https://www.amazon.com/Kindle-Previewer/b?ie=UTF8&node=21381691011"
_V21_THORIUM_URL = "https://www.edrlab.org/software/thorium-reader/"


def _v21_find_latest_output(gui, exts: tuple[str, ...]) -> Path | None:
    """البحث عن أحدث ملف ناتج في مجلد المخرجات المحدد بالبرنامج."""
    search_dirs: list[Path] = []
    for attr in ("var_out_dir", "out_dir_var", "output_dir_var"):
        v = getattr(gui, attr, None)
        if v is not None:
            try:
                p = Path(str(v.get()).strip())
                if p.is_dir():
                    search_dirs.append(p)
            except Exception:
                pass
    for attr in ("last_output_dir", "last_out_dir"):
        p = getattr(gui, attr, None)
        if p:
            try:
                pp = Path(str(p))
                if pp.is_dir():
                    search_dirs.append(pp)
            except Exception:
                pass

    candidates: list[Path] = []
    for d in search_dirs:
        for ext in exts:
            candidates.extend(d.glob(f"*{ext}"))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x.stat().st_mtime, reverse=True)
    return candidates[0]


def _v21_find_executable(candidates: list[Path]) -> Path | None:
    for p in candidates:
        if p.is_file():
            return p
    return None


def _v21_find_kindle_previewer() -> Path | None:
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    pf = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
    pfx86 = Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))
    return _v21_find_executable([
        local / "Amazon" / "Kindle Previewer 3" / "Kindle Previewer 3.exe",
        pf / "Amazon" / "Kindle Previewer 3" / "Kindle Previewer 3.exe",
        pfx86 / "Amazon" / "Kindle Previewer 3" / "Kindle Previewer 3.exe",
    ])


def _v21_find_thorium() -> Path | None:
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    pf = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
    pfx86 = Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))
    return _v21_find_executable([
        local / "Programs" / "Thorium" / "Thorium.exe",
        local / "Programs" / "thorium-reader" / "Thorium.exe",
        pf / "Thorium" / "Thorium.exe",
        pfx86 / "Thorium" / "Thorium.exe",
    ])


def _v21_build_epub_simulator_html(epub_path: Path) -> Path:
    """استخراج فصول EPUB وبناء محاكي HTML تفاعلي يحاكي القارئ الإلكتروني والهاتف والتابلت."""
    chapters: list[tuple[str, str]] = []
    with _v21_zipfile.ZipFile(epub_path, "r") as zf:
        names = [
            n for n in zf.namelist()
            if n.lower().endswith((".xhtml", ".html", ".htm"))
            and "nav." not in Path(n).name.lower()
            and "toc" not in Path(n).name.lower()
        ]
        names.sort()
        for idx, name in enumerate(names, start=1):
            raw = zf.read(name).decode("utf-8", errors="replace")
            m_body = re.search(r"<body[^>]*>(.*?)</body>", raw, flags=re.IGNORECASE | re.DOTALL)
            body_html = m_body.group(1) if m_body else raw
            m_title = re.search(r"<h[12][^>]*>(.*?)</h[12]>", body_html, flags=re.IGNORECASE | re.DOTALL)
            clean_title = re.sub(r"<[^>]+>", "", m_title.group(1)).strip() if m_title else Path(name).stem
            if not clean_title:
                clean_title = f"صفحة {idx}"
            chapters.append((clean_title, body_html))

    if not chapters:
        chapters = [("فارغ", "<p>لم يتم العثور على صفحات نصية داخل ملف EPUB.</p>")]

    book_name = _v21_html.escape(epub_path.stem)
    nav_items = "\n".join(
        f'<button class="nav-btn" onclick="showCh({i})">{_v21_html.escape(t[:60])}</button>'
        for i, (t, _) in enumerate(chapters)
    )
    sections_html = "\n".join(
        f'<section class="chapter" id="ch-{i}" style="display:{"block" if i == 0 else "none"};">{b}</section>'
        for i, (_, b) in enumerate(chapters)
    )

    sim_html = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8"/>
<title>محاكي EPUB — {book_name}</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; font-family: 'Segoe UI', Tahoma, Arial, sans-serif;
    background: #1b2421; color: #f0f2f1; display: flex; flex-direction: column; height: 100vh;
  }}
  header {{
    background: #10372c; padding: 10px 18px; display: flex; gap: 10px; align-items: center;
    border-bottom: 2px solid #c89b54; flex-wrap: wrap;
  }}
  header h1 {{ margin: 0 0 0 auto; font-size: 15px; color: #f3e0b5; }}
  .ctrl {{
    background: #1c4e3f; color: #fff; border: 1px solid #3c7362; border-radius: 6px;
    padding: 5px 10px; cursor: pointer; font-size: 12.5px;
  }}
  .ctrl:hover {{ background: #266552; }}
  .workspace {{ display: flex; flex: 1; overflow: hidden; }}
  aside {{
    width: 240px; background: #141c19; border-left: 1px solid #2b3833;
    overflow-y: auto; padding: 10px; display: flex; flex-direction: column; gap: 6px;
  }}
  .nav-btn {{
    text-align: right; background: #1e2925; color: #d6e2dc; border: 1px solid #2f3e38;
    border-radius: 6px; padding: 7px 10px; cursor: pointer; font-size: 12.5px;
  }}
  .nav-btn:hover {{ background: #294037; }}
  main {{
    flex: 1; display: flex; justify-content: center; align-items: flex-start;
    overflow-y: auto; padding: 24px;
  }}
  .device {{
    width: 480px; min-height: 680px; background: #fdfbf7; color: #191d1b;
    border: 12px solid #2d3330; border-radius: 22px; padding: 28px 26px;
    box-shadow: 0 18px 45px rgba(0,0,0,0.45); transition: width 0.25s ease;
    font-family: 'Traditional Arabic', 'Amiri', Tahoma, serif; font-size: 20px; line-height: 1.75; direction: rtl; text-align: right; unicode-bidi: isolate;
  }}
  .device.phone {{ width: 360px; border-radius: 30px; padding: 22px 18px; }}
  .device.ereader {{ width: 480px; border-radius: 18px; }}
  .device.tablet {{ width: 760px; border-radius: 16px; padding: 32px 42px; }}
  .device.dark {{ background: #171a18; color: #e8e6df; border-color: #0d100e; }}
  .device.sepia {{ background: #f4ead5; color: #3a2e1f; border-color: #4a3f30; }}
  .device p {{ text-align: justify; margin: 0 0 10px; }}
  .device h1, .device h2, .device h3 {{ text-align: center; color: inherit; margin: 14px 0 10px; }}
</style>
</head>
<body>
<header>
  <h1>محاكي الكتاب الإلكتروني (EPUB): {book_name}</h1>
  <button class="ctrl" onclick="setSize('phone')">هاتف</button>
  <button class="ctrl" onclick="setSize('ereader')">قارئ إلكتروني (6-7 بوصة)</button>
  <button class="ctrl" onclick="setSize('tablet')">تابلت</button>
  <button class="ctrl" onclick="changeFont(2)">A+</button>
  <button class="ctrl" onclick="changeFont(-2)">A-</button>
  <button class="ctrl" onclick="setTheme('')">فاتح</button>
  <button class="ctrl" onclick="setTheme('sepia')">ورقي</button>
  <button class="ctrl" onclick="setTheme('dark')">داكن</button>
</header>
<div class="workspace">
  <aside>{nav_items}</aside>
  <main>
    <div id="dev" class="device ereader">{sections_html}</div>
  </main>
</div>
<script>
  let fz = 20;
  function showCh(idx) {{
    document.querySelectorAll('.chapter').forEach((el, i) => {{
      el.style.display = (i === idx) ? 'block' : 'none';
    }});
    document.querySelector('main').scrollTop = 0;
  }}
  function setSize(cls) {{
    const d = document.getElementById('dev');
    d.classList.remove('phone', 'ereader', 'tablet');
    d.classList.add(cls);
  }}
  function setTheme(th) {{
    const d = document.getElementById('dev');
    d.classList.remove('dark', 'sepia');
    if (th) d.classList.add(th);
  }}
  function changeFont(delta) {{
    fz = Math.max(14, Math.min(34, fz + delta));
    document.getElementById('dev').style.fontSize = fz + 'px';
  }}
</script>
</body>
</html>
"""
    out_file = Path(_v21_tempfile.gettempdir()) / f"abs_epub_sim_{epub_path.stem}.html"
    out_file.write_text(sim_html, encoding="utf-8")
    return out_file


def _v21_open_epub_simulator(gui) -> None:
    p = _v21_find_latest_output(gui, (".epub",))
    if p is None:
        picked = _v21_fd.askopenfilename(
            title="اختر ملف EPUB للمعاينة",
            filetypes=[("EPUB Files", "*.epub"), ("All Files", "*.*")],
        )
        if not picked:
            return
        p = Path(picked)
    try:
        sim_html = _v21_build_epub_simulator_html(p)
        _v21_webbrowser.open(sim_html.as_uri())
    except Exception as exc:
        _v21_mb.showerror("خطأ في المحاكي", f"تعذّر فتح محاكي EPUB:\n{exc}")


def _v21_open_in_thorium(gui) -> None:
    exe = _v21_find_thorium()
    if exe is None:
        if _v21_mb.askyesno(
            "Thorium Reader غير مثبّت",
            "لم يتم العثور على Thorium Reader على جهازك.\nهل تريد فتح صفحة التحميل الرسمية؟",
        ):
            _v21_webbrowser.open(_V21_THORIUM_URL)
        return
    p = _v21_find_latest_output(gui, (".epub",))
    if p is None:
        picked = _v21_fd.askopenfilename(
            title="اختر ملف EPUB لفتحه في Thorium Reader",
            filetypes=[("EPUB Files", "*.epub"), ("All Files", "*.*")],
        )
        if not picked:
            return
        p = Path(picked)
    _v21_subprocess.Popen([str(exe), str(p)])


def _v21_open_in_kindle_previewer(gui) -> None:
    exe = _v21_find_kindle_previewer()
    if exe is None:
        if _v21_mb.askyesno(
            "Kindle Previewer غير مثبّت",
            "لم يتم العثور على Amazon Kindle Previewer على جهازك.\nهل تريد الانتقال إلى صفحة التحميل الرسمية؟",
        ):
            _v21_webbrowser.open(_V21_KINDLE_PREVIEWER_URL)
        return
    p = _v21_find_latest_output(gui, (".kfx", ".epub"))
    if p is None:
        picked = _v21_fd.askopenfilename(
            title="اختر ملف KFX أو EPUB لفتحه في Kindle Previewer",
            filetypes=[("Kindle / EPUB", "*.kfx *.epub"), ("All Files", "*.*")],
        )
        if not picked:
            return
        p = Path(picked)
    _v21_subprocess.Popen([str(exe), str(p)])


def _v21_inject_preview_bar(gui) -> None:
    if hasattr(gui, "_v21_preview_bar"):
        return
    target_parent = None
    pages = getattr(gui, "page_frames", [])
    if pages:
        target_parent = pages[0]
    else:
        target_parent = gui.root

    bg = target_parent.cget("bg") if hasattr(target_parent, "cget") else "#F5F2EB"
    fnt = (getattr(gui, "font_ui", "Segoe UI"), 9, "bold")

    bar = tk.Frame(target_parent, bg=bg)
    bar.pack(side="bottom", fill="x", padx=14, pady=(0, 8))

    btn_sim = tk.Button(
        bar,
        text=_ui_txt("معاينة EPUB (المحاكي)"),
        command=lambda: _v21_open_epub_simulator(gui),
        bg="#123d30",
        fg="#FFFFFF",
        activebackground="#1b5040",
        activeforeground="#FFFFFF",
        font=fnt,
        relief="flat",
        padx=12,
        pady=5,
        cursor="hand2",
    )
    btn_sim.pack(side="right", padx=(6, 0))

    btn_kp = tk.Button(
        bar,
        text=_ui_txt("فتح KFX في Kindle Previewer"),
        command=lambda: _v21_open_in_kindle_previewer(gui),
        bg="#C89B54",
        fg="#12211C",
        activebackground="#D7AC67",
        activeforeground="#12211C",
        font=fnt,
        relief="flat",
        padx=12,
        pady=5,
        cursor="hand2",
    )
    btn_kp.pack(side="right", padx=(6, 0))

    btn_th = tk.Button(
        bar,
        text=_ui_txt("فتح في Thorium Reader"),
        command=lambda: _v21_open_in_thorium(gui),
        bg="#E8E3D8",
        fg="#142621",
        activebackground="#DCD5C6",
        activeforeground="#142621",
        font=fnt,
        relief="flat",
        padx=12,
        pady=5,
        cursor="hand2",
    )
    btn_th.pack(side="right", padx=(6, 0))

    gui._v21_preview_bar = bar
    gui._v21_btn_sim = btn_sim
    gui._v21_btn_kp = btn_kp
    gui._v21_btn_th = btn_th


if "BookConverterGUI" in globals() and not getattr(BookConverterGUI, "_is_v21_sim_ui", False):
    _prev_v21_init = BookConverterGUI.__init__

    def _v21_init(self, *args, **kwargs):
        _prev_v21_init(self, *args, **kwargs)
        _v21_inject_preview_bar(self)

    BookConverterGUI.__init__ = _v21_init
    BookConverterGUI._is_v21_sim_ui = True


# === V24_TRUE_EPUB_SIM: شاشة صفحات/سلايدات + Pop-up للهوامش ===
import html as _v24_html
import tempfile as _v24_tempfile
import webbrowser as _v24_webbrowser
import zipfile as _v24_zipfile
from tkinter import filedialog as _v24_fd, messagebox as _v24_mb


def _v24_build_true_epub_viewer(epub_path: Path) -> Path:
    chapters: list[tuple[str, str]] = []
    css_parts: list[str] = []

    with _v24_zipfile.ZipFile(epub_path, "r") as zf:
        for n in zf.namelist():
            if n.lower().endswith(".css"):
                try:
                    css_parts.append(zf.read(n).decode("utf-8", errors="replace"))
                except Exception:
                    pass

        names = [
            n for n in zf.namelist()
            if n.lower().endswith((".xhtml", ".html", ".htm"))
            and "nav." not in Path(n).name.lower()
            and "toc" not in Path(n).name.lower()
        ]
        names.sort()
        for i, name in enumerate(names, 1):
            raw = zf.read(name).decode("utf-8", errors="replace")
            m_body = re.search(r"<body[^>]*>(.*?)</body>", raw, re.I | re.S)
            body = m_body.group(1) if m_body else raw
            m_t = re.search(r"<h[12][^>]*>(.*?)</h[12]>", body, re.I | re.S)
            title = _v24_html.unescape(re.sub(r"<[^>]+>", "", m_t.group(1)).strip()) if m_t else f"فصل {i}"
            chapters.append((title[:60] or f"فصل {i}", body))

    if not chapters:
        chapters = [("فارغ", "<p>لم يتم العثور على صفحات نصية داخل ملف EPUB.</p>")]

    book_name = _v24_html.escape(epub_path.stem)
    nav_btns = "\n".join(
        f'<button class="nav-btn" onclick="showCh({i})">{_v24_html.escape(t)}</button>'
        for i, (t, _) in enumerate(chapters)
    )
    sections = "\n".join(
        f'<section class="chapter" id="ch-{i}" style="display:{"block" if i == 0 else "none"};">{b}</section>'
        for i, (_, b) in enumerate(chapters)
    )
    embedded_css = "\n".join(css_parts)

    out_html = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8"/>
<title>محاكي EPUB الحقيقي — {book_name}</title>
<style>
  {embedded_css}
</style>
<style>
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; font-family: 'Segoe UI', Tahoma, Arial, sans-serif;
    background: #141C19; color: #F0F2F1; display: flex; flex-direction: column;
    height: 100vh; overflow: hidden; direction: rtl;
  }}
  header {{
    background: #10372C; padding: 8px 16px; display: flex; gap: 7px; align-items: center;
    border-bottom: 2px solid #C89B54; flex-wrap: wrap; flex-shrink: 0;
  }}
  header h1 {{ margin: 0 0 0 auto; font-size: 14px; color: #F3E0B5; }}
  .ctrl, select {{
    background: #1C4E3F; color: #FFFFFF; border: 1px solid #3C7362; border-radius: 6px;
    padding: 4px 10px; cursor: pointer; font-size: 12px; font-family: inherit;
  }}
  .ctrl:hover {{ background: #266552; }}
  .workspace {{ display: flex; flex: 1; overflow: hidden; }}
  aside.sim-sidebar {{
    width: 230px; background: #101815; border-left: 1px solid #2B3833;
    overflow-y: auto; padding: 10px; display: flex; flex-direction: column; gap: 6px;
    flex-shrink: 0;
  }}
  .nav-btn {{
    text-align: right; background: #1C2723; color: #D6E2DC; border: 1px solid #2F3E38;
    border-radius: 6px; padding: 7px 10px; cursor: pointer; font-size: 12.5px;
  }}
  .nav-btn:hover {{ background: #294037; }}
  main {{
    flex: 1; display: flex; flex-direction: column; justify-content: center;
    align-items: center; overflow: hidden; padding: 14px; gap: 10px;
  }}
  /* إطار الجهاز الفعلي */
  .device {{
    width: 520px; height: 68vh; min-height: 460px; max-height: 760px;
    background: #FDFBF7; color: #191D1B;
    border: 14px solid #262C29; border-radius: 22px;
    padding: 24px 26px; box-shadow: 0 20px 50px rgba(0,0,0,0.55);
    transition: width 0.25s ease; overflow: hidden; position: relative;
    direction: rtl; unicode-bidi: embed; text-align: right;
  }}
  .device.phone {{ width: 365px; border-radius: 30px; padding: 20px 18px; }}
  .device.ereader {{ width: 520px; border-radius: 20px; }}
  .device.tablet {{ width: 780px; border-radius: 16px; padding: 28px 36px; }}
  .device.dark {{ background: #171A18; color: #E8E6DF; border-color: #0B0E0C; }}
  .device.sepia {{ background: #F4EAD5; color: #3A2E1F; border-color: #463C2E; }}

  /* محرك تقليب الصفحات الدقيق (بدون إزاحة أو قص) */
  .page-viewport {{
    width: 100%; height: 100%; overflow: hidden; position: relative;
    padding: 0; margin: 0;
  }}
  .page-flow {{
    height: 100%; width: 100%;
    padding: 0; margin: 0;
    column-gap: 0px;
    column-fill: auto;
    font-family: 'Traditional Arabic', 'Amiri', Tahoma, serif;
    font-size: 21px; line-height: 1.75;
    transition: transform 0.22s ease;
    direction: rtl;
  }}
  .page-flow p, .page-flow h1, .page-flow h2, .page-flow h3, .page-flow div, .page-flow blockquote {{
    box-sizing: border-box;
    padding-left: 14px;
    padding-right: 14px;
  }}
  .page-flow p {{ text-align: justify; margin: 0 0 10px; direction: rtl; }}
  .page-flow h1, .page-flow h2, .page-flow h3 {{
    text-align: center; color: inherit; margin: 12px 0 8px;
  }}
  /* إصلاح مظهر الهوامش داخل المتن حتى لا تتداخل مع الشريط الجانبي */
  .page-flow aside, .page-flow .footnote, .page-flow .footnotes {{
    background: transparent !important;
    color: inherit !important;
    border-top: 1px solid #C8BFB0;
    margin-top: 14px; padding-top: 8px; font-size: 0.85em;
    display: block; width: auto;
  }}
  .page-flow a[href^="#"], .page-flow a.noteref, .page-flow sup a {{
    color: #0B5ED7; text-decoration: none; font-weight: bold; cursor: pointer;
  }}
  .device.dark .page-flow a[href^="#"] {{ color: #6EA8FE; }}

  /* شريط تقليب الصفحات */
  .pager {{
    display: flex; align-items: center; gap: 14px;
    background: #10372C; padding: 6px 16px; border-radius: 999px;
    border: 1px solid #356655; font-size: 13px; color: #F3E0B5;
  }}
  .pager button {{
    background: #C89B54; color: #12211C; border: none; border-radius: 999px;
    padding: 5px 14px; font-weight: bold; cursor: pointer; font-size: 12.5px;
  }}
  .pager button:disabled {{ opacity: 0.4; cursor: default; }}

  /* نافذة الهامش المنبثقة (Pop-up) */
  .fn-backdrop {{
    display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.45);
    z-index: 9999; justify-content: center; align-items: center;
  }}
  .fn-modal {{
    background: #FDFBF7; color: #1A221E; width: min(460px, 88vw);
    border-radius: 12px; border: 2px solid #C89B54; padding: 18px 20px;
    box-shadow: 0 20px 50px rgba(0,0,0,0.45); direction: rtl; text-align: right;
  }}
  .fn-modal-hdr {{
    display: flex; justify-content: space-between; align-items: center;
    border-bottom: 1px solid #DDD4C4; padding-bottom: 8px; margin-bottom: 10px;
    font-weight: bold; color: #10372C; font-size: 15px;
  }}
  .fn-close {{
    background: #10372C; color: #fff; border: none; border-radius: 6px;
    padding: 3px 10px; cursor: pointer; font-size: 12px;
  }}
  .fn-body {{
    font-family: 'Traditional Arabic', 'Amiri', Tahoma, serif;
    font-size: 20px; line-height: 1.75; color: #1A221E;
  }}
</style>
</head>
<body>
<header>
  <h1>محاكي EPUB: {book_name}</h1>
  <select id="fontSel" onchange="setFont(this.value)">
    <option value="'Traditional Arabic', serif">Traditional Arabic</option>
    <option value="'Amiri', serif">Amiri</option>
    <option value="'Segoe UI', sans-serif">Segoe UI</option>
    <option value="Tahoma, sans-serif">Tahoma</option>
  </select>
  <button class="ctrl" onclick="chgFont(2)">A+</button>
  <button class="ctrl" onclick="chgFont(-2)">A-</button>
  <button class="ctrl" onclick="setSize('phone')">هاتف</button>
  <button class="ctrl" onclick="setSize('ereader')">قارئ</button>
  <button class="ctrl" onclick="setSize('tablet')">تابلت</button>
  <button class="ctrl" onclick="setTheme('')">فاتح</button>
  <button class="ctrl" onclick="setTheme('sepia')">ورقي</button>
  <button class="ctrl" onclick="setTheme('dark')">داكن</button>
</header>
<div class="workspace">
  <aside class="sim-sidebar">{nav_btns}</aside>
  <main>
    <div id="dev" class="device ereader">
      <div id="vp" class="page-viewport">
        <div id="flow" class="page-flow">{sections}</div>
      </div>
    </div>
    <div class="pager">
      <button id="btnPrev" onclick="stepPage(-1)">السابق →</button>
      <span id="pgInfo">صفحة 1 من 1</span>
      <button id="btnNext" onclick="stepPage(1)">← التالي</button>
    </div>
  </main>
</div>

<!-- Pop-up الهامش -->
<div id="fnBackdrop" class="fn-backdrop" onclick="if(event.target===this) closeFn()">
  <div class="fn-modal">
    <div class="fn-modal-hdr">
      <span id="fnTitle">الهامش</span>
      <button class="fn-close" onclick="closeFn()">إغلاق</button>
    </div>
    <div id="fnBody" class="fn-body"></div>
  </div>
</div>

<script>
  // V39_SEAMLESS_EPUB_NAV
  let fz = 21;
  let curCh = 0;
  let curPage = 0;
  let totalPages = 1;
  let pageW = 460;
  let wheelLock = false;

  function getTotalCh() {{
    return document.querySelectorAll('.chapter').length;
  }}

  function highlightNav(i) {{
    const btns = document.querySelectorAll('.sim-sidebar button');
    btns.forEach((b, idx) => {{
      if (idx === i) {{
        b.style.outline = '2px solid #d4af37';
        b.style.background = '#1f4d3a';
        b.style.color = '#ffffff';
        try {{ b.scrollIntoView({{ block: 'nearest', behavior: 'smooth' }}); }} catch(e) {{}}
      }} else {{
        b.style.outline = '';
        b.style.background = '';
        b.style.color = '';
      }}
    }});
  }}

  function recalcPages(reset, goToEnd) {{
    const vp = document.getElementById('vp');
    const flow = document.getElementById('flow');
    pageW = Math.floor(vp.getBoundingClientRect().width);
    if (pageW < 180) pageW = 180;
    flow.style.width = pageW + 'px';
    flow.style.columnWidth = pageW + 'px';
    flow.style.columnGap = '0px';
    if (reset) curPage = 0;
    requestAnimationFrame(() => {{
      totalPages = Math.max(1, Math.round(flow.scrollWidth / pageW));
      if (goToEnd) {{
        curPage = totalPages - 1;
      }} else if (curPage >= totalPages) {{
        curPage = totalPages - 1;
      }}
      applySlide();
    }});
  }}

  function applySlide() {{
    const flow = document.getElementById('flow');
    const totalCh = getTotalCh();
    flow.style.transform = `translateX(${{curPage * pageW}}px)`;
    document.getElementById('pgInfo').textContent = `الفصل ${{curCh + 1}}/${{totalCh}} • صفحة ${{curPage + 1}} من ${{totalPages}}`;
    document.getElementById('btnPrev').disabled = (curCh <= 0 && curPage <= 0);
    document.getElementById('btnNext').disabled = (curCh >= totalCh - 1 && curPage >= totalPages - 1);
  }}

  function stepPage(delta) {{
    const next = curPage + delta;
    const totalCh = getTotalCh();
    if (next >= 0 && next < totalPages) {{
      curPage = next;
      applySlide();
    }} else if (delta > 0 && curCh < totalCh - 1) {{
      showCh(curCh + 1, false);
    }} else if (delta < 0 && curCh > 0) {{
      showCh(curCh - 1, true);
    }}
  }}

  function showCh(i, goToEnd) {{
    const chapters = document.querySelectorAll('.chapter');
    if (i < 0 || i >= chapters.length) return;
    curCh = i;
    chapters.forEach((el, idx) => {{
      el.style.display = (idx === i) ? 'block' : 'none';
    }});
    highlightNav(i);
    recalcPages(true, !!goToEnd);
  }}

  document.addEventListener('wheel', (e) => {{
    if (!e.target.closest('#vp')) return;
    e.preventDefault();
    if (wheelLock) return;
    wheelLock = true;
    setTimeout(() => {{ wheelLock = false; }}, 220);
    if (e.deltaY > 0) stepPage(1);
    else if (e.deltaY < 0) stepPage(-1);
  }}, {{ passive: false }});

  window.addEventListener('load', () => highlightNav(0));

  function setSize(cls) {{
    const d = document.getElementById('dev');
    d.classList.remove('phone', 'ereader', 'tablet');
    d.classList.add(cls);
    setTimeout(() => recalcPages(false), 260);
  }}

  function setTheme(th) {{
    const d = document.getElementById('dev');
    d.classList.remove('dark', 'sepia');
    if (th) d.classList.add(th);
  }}

  function setFont(f) {{
    document.getElementById('flow').style.fontFamily = f;
    recalcPages(false);
  }}

  function chgFont(delta) {{
    fz = Math.max(14, Math.min(34, fz + delta));
    document.getElementById('flow').style.fontSize = fz + 'px';
    recalcPages(false);
  }}

  // اعتراض النقر على أرقام الهوامش لعرضها في Pop-up أنيق
  document.addEventListener('click', (e) => {{
    const a = e.target.closest('a[href*="#"]');
    if (!a) return;
    const href = a.getAttribute('href') || '';
    const hashIdx = href.indexOf('#');
    if (hashIdx === -1) return;
    const targetId = href.slice(hashIdx + 1);
    const target = document.getElementById(targetId);
    if (!target) return;
    e.preventDefault();
    const label = a.textContent.trim() || 'هامش';
    document.getElementById('fnTitle').textContent = 'الهامش ' + label;
    document.getElementById('fnBody').innerHTML = target.innerHTML;
    document.getElementById('fnBackdrop').style.display = 'flex';
  }});

  function closeFn() {{
    document.getElementById('fnBackdrop').style.display = 'none';
  }}

  document.addEventListener('keydown', (e) => {{
    if (e.key === 'Escape') closeFn();
    if (e.key === 'ArrowLeft') stepPage(1);   // RTL: السهم الأيسر = الصفحة التالية
    if (e.key === 'ArrowRight') stepPage(-1); // RTL: السهم الأيمن = الصفحة السابقة
  }});

  window.addEventListener('resize', () => recalcPages(false));
  window.addEventListener('load', () => recalcPages(true));
</script>
</body>
</html>
"""
    out_file = Path(_v24_tempfile.gettempdir()) / f"abs_true_epub_{epub_path.stem}.html"
    out_file.write_text(out_html, encoding="utf-8")
    return out_file


def _v24_pick_and_open_epub(gui):
    picked = _v24_fd.askopenfilename(
        parent=gui.root,
        title="Import EPUB File — محاكي EPUB الحقيقي",
        filetypes=[("EPUB Files", "*.epub"), ("All Files", "*.*")],
    )
    if not picked:
        return
    try:
        html_path = _v24_build_true_epub_viewer(Path(picked))
        _v24_webbrowser.open(html_path.as_uri())
    except Exception as exc:
        _v24_mb.showerror("خطأ", f"تعذّر فتح محاكي EPUB:\n{exc}", parent=gui.root)


def _v24_attach_button(gui):
    if hasattr(gui, "_v24_btn"):
        return
    nav_parent = None
    for attr in ("nav_frame", "sidebar_frame", "sidebar", "nav_buttons_frame"):
        cand = getattr(gui, attr, None)
        if cand is not None:
            nav_parent = cand
            break
    if nav_parent is None:
        btns = getattr(gui, "nav_buttons", None)
        if isinstance(btns, list) and btns:
            nav_parent = btns[0].master
    if nav_parent is None:
        return
    fnt_ui = getattr(gui, "font_ui", "Segoe UI")
    btn = tk.Button(
        nav_parent,
        text=_ui_txt("محاكي EPUB"),
        command=lambda: _v24_pick_and_open_epub(gui),
        bg="#123D30",
        fg="#F3E0B5",
        activebackground="#1E5544",
        activeforeground="#FFFFFF",
        font=(fnt_ui, 10, "bold"),
        relief="flat",
        anchor="e",
        padx=18,
        pady=9,
        cursor="hand2",
    )
    btn.pack(fill="x", padx=6, pady=(6, 2))
    gui._v24_btn = btn


if "BookConverterGUI" in globals() and not getattr(BookConverterGUI, "_is_v24", False):
    _prev_init_24 = BookConverterGUI.__init__

    def _init_24(self, *a, **kw):
        _prev_init_24(self, *a, **kw)
        _v24_attach_button(self)

    BookConverterGUI.__init__ = _init_24
    BookConverterGUI._is_v24 = True


# === V25_FULL_FIX: حماية الأرقام و(هـ) + تنقية الفهرس + فحص DOCX ===
import re as _v25_re

_V25_BAD_TOC_PREFIXES = (
    "الجواب:", "الجواب :", "سؤال رقم", "السؤال رقم", "قال:", "أقول:",
    "ثم قال", "وفيه:", "ملاحظة:", "تنبيه:",
)


def _v25_normalize_text(text: str) -> str:
    """منع تحوّل حرف (هـ) بعد السنة الهجرية إلى الرقم ٥، وحماية الأرقام."""
    if not text:
        return text
    # إصلاح «١٣٤٤ ٥» أو «1344 5» بعد سنة هجرية لتعود «١٣٤٤ هـ»
    text = _v25_re.sub(
        r"([١٢][٠-٩]{3}|[12][0-9]{3})\s+[٥5](?=\s*[\(\)؛،.:\n]|$)",
        r"\1 هـ",
        text,
    )
    # إصلاح «ه» المنفردة الملتصقة أو المفصولة بعد السنة الهجرية
    text = _v25_re.sub(
        r"([١٢][٠-٩]{3}|[12][0-9]{3})\s+ه(?!ـ)",
        r"\1 هـ",
        text,
    )
    return text


def _v25_is_valid_toc_heading(title: str) -> bool:
    """تنقية الفهرس ومنع دخول الجمل العادية أو الأجوبة المصنفة خطأً كـ h1."""
    t = _v25_re.sub(r"\s+", " ", (title or "").strip())
    if not t or len(t) < 3 or len(t) > 90:
        return False
    for bad in _V25_BAD_TOC_PREFIXES:
        if t.startswith(bad):
            return False
    # الجملة التي تنتهي بـ «هو» أو «أن» أو «في» غالباً متن مقطوع وليست عنواناً
    if _v25_re.search(r"\s+(هو|هي|في|من|على|إلى|أن|إن|الذي|التي)$", t):
        return False
    return True


def _v25_check_docx_ready(gui=None) -> bool:
    """التحقق من مكتبة python-docx وإظهار رسالة واضحة في سجل العمليات إذا فشل."""
    try:
        import docx  # noqa: F401
        return True
    except Exception as exc:
        msg = (
            f"[تنبيه DOCX] تعذّر العثور على مكتبة python-docx ({exc}). "
            "لتفعيل تصدير DOCX نفّذ في cmd: python -m pip install python-docx"
        )
        print(msg)
        if gui is not None and hasattr(gui, "log"):
            try:
                gui.log(msg)
            except Exception:
                pass
        return False


# ربط دالة فحص DOCX والتطبيع عند بدء الواجهة
if "BookConverterGUI" in globals() and not getattr(BookConverterGUI, "_is_v25", False):
    _prev_init_25 = BookConverterGUI.__init__

    def _init_25(self, *a, **kw):
        _prev_init_25(self, *a, **kw)
        try:
            ok = _v25_check_docx_ready(self)
            if ok and hasattr(self, "log"):
                self.log("[V25] فحص DOCX جاهز + حماية الأرقام و(هـ) + تنقية الفهرس مفعّلة.")
        except Exception:
            pass

    BookConverterGUI.__init__ = _init_25
    BookConverterGUI._is_v25 = True


# === V26_AI_PRECISION_RULES ===
V26_AI_PRECISION_RULES = r'''
=== قواعد الدقة الصارمة الإلزامية (V26 AI Precision Rules) ===
1) تصنيف العناوين (Strict Headings):
   - لا تصنّف أي سطر كـ h1 أو h2 أو h3 إذا كان تكملة لفقرة من الصفحة السابقة، أو يبدأ بـ (الجواب:، سؤال رقم، السؤال رقم، قال:، أقول:، ثم قال)، أو ينتهي برقم هامش مثل (١)، أو يزيد طوله عن 12 كلمة.
   - العناوين الحقيقية فقط (اسم فصل، مبحث، عنوان فرعي مستقل واضح) تُعطى h1/h2.
2) حماية الأرقام والتواريخ:
   - انقل كل رقم مفرد أو مركب في المتن والهوامش بدقة تامة (مثل: سؤال رقم ٨، الآية ٩) ولا تحذف أي رقم أبداً.
   - اكتب رمز التاريخ الهجري دائماً «هـ» (لا تكتبه أبداً الرقم ٥)، ورمز الميلادي «م».
3) الآيات القرآنية والأقواس:
   - ضع كل آية قرآنية (type: "quran") بين قوسَي المصحف ﴿ ﴾ بدقة.
   - تأكد أن كل قوس تنصيص « له إغلاق » وكل قوس ( له إغلاق ) داخل نفس الفقرة.
4) تطابق الهوامش (100% Footnote Parity):
   - يجب أن يطابق عدد وأرقام الإحالات في المتن (١)، (٢)... قائمة footnote_items في نفس الصفحة تماماً دون تكرار أو خلط بين الصفحات.
5) الأمانة العلمية ورصد الكلمات المشكوكة:
   - لا تغيّر صياغة المؤلف، وأضف أي كلمة باهتة أو غير واضحة بصرياً في الصورة إلى flagged_words.
===============================================================
=== قواعد الشعر العمودي والتشكيل الدقيق (V27 Poetry & Tashkeel Rules) ===
6) الأبيات الشعرية العمودية (Classical Vertical Poetry):
   - ضع كل بيت شعري عمودي في كتلة مستقلة من نوع "type": "poetry" (لا تدمجه أبداً داخل paragraph).
   - افصل بين الشطر الأول (الصدر) والشطر الثاني (العجز) بفاصل موحّد هو " *** " داخل حقل text، مثال:
     "قِفا نَبكِ مِن ذِكرى حَبيبٍ وَمَنزِلِ *** بِسِقطِ اللِوى بَينَ الدَخولِ فَحَومَلِ"
   - لا تعكس ترتيب الصدر والعجز أبداً، ولا تقطع الشطر الواحد على سطرين.
   - إذا كان في الصفحة بيت واحد مستشهد به وسط فقرة، أفرده في كتلة poetry مستقلة بين الفقرتين.
7) أمانة ودقة التشكيل (Tashkeel Integrity):
   - انقل جميع الحركات والتشكيل الظاهر في الصورة الأصلية بدقة (الفتحة، الضمة، الكسرة، الشدة، التنوين، السكون)، ولا تحذف التشكيل الموجود في الأصل.
   - لا تضف تشكيلاً كاملاً من عندك إذا كانت الصفحة الأصلية غير مشكّلة؛ اكتفِ بما في الأصل فقط.
   - التزم بضبط التشكيل الحرج في الآيات القرآنية، والأبيات الشعرية (خصوصاً القافية)، والكلمات الملتبسة (مثل: مَن/مِن، أَنّ/إِنّ، عِلم/عَلم).
   - تجنّب وضع حركتين متعارضتين على نفس الحرف، وتأكد من سلامة الشدّة مع حركتها.
========================================================================
=== قواعد التنقية والهيكلية المتقدمة (V29 Precision & Cleanliness) ===
8) إزالة التطويل (الكشيدة) والرؤوس المتكررة:
   - احذف حرف التطويل الزخرفي (الكشيدة «ـ») من جميع الكلمات (مثلاً: «الإســـلام» تُكتب «الإسلام»).
   - تجاهل تماماً الرؤوس المتكررة أعلى الصفحات (اسم الكتاب أو الفصل المكرر في الترويسة) وأرقام الصفحات المطبوعة؛ لا تُدخلها أبداً ضمن blocks.
9) استمرارية الفقرات من الصفحة السابقة:
   - أضف الحقل "continues_from_prev": true إذا بدأت الصفحة بتكملة جملة من الصفحة السابقة، ولا تصنّف أول سطر فيها كعنوان h1/h2 أبداً.
10) فصل الكلمات الملتصقة وتمييز الكتل الخاصة:
   - افصل الكلمات الملتصقة بسبب الطباعة القديمة (مثل: «أبابكر» -> «أبا بكر»، «مالا» -> «ما لا» عند الاقتضاء).
   - ميّز الأحاديث النبوية/المرويات بـ "type": "hadith" والاقتباسات الطويلة المستقلة بـ "type": "quote" عند وضوحها.
======================================================================
'''

# === V27_POETRY_TASHKEEL_RULES ===
V27_POETRY_TASHKEEL_RULES = r'''
=== قواعد الشعر العمودي والتشكيل الدقيق (V27 Poetry & Tashkeel Rules) ===
6) الأبيات الشعرية العمودية (Classical Vertical Poetry):
   - ضع كل بيت شعري عمودي في كتلة مستقلة من نوع "type": "poetry" (لا تدمجه أبداً داخل paragraph).
   - افصل بين الشطر الأول (الصدر) والشطر الثاني (العجز) بفاصل موحّد هو " *** " داخل حقل text، مثال:
     "قِفا نَبكِ مِن ذِكرى حَبيبٍ وَمَنزِلِ *** بِسِقطِ اللِوى بَينَ الدَخولِ فَحَومَلِ"
   - لا تعكس ترتيب الصدر والعجز أبداً، ولا تقطع الشطر الواحد على سطرين.
   - إذا كان في الصفحة بيت واحد مستشهد به وسط فقرة، أفرده في كتلة poetry مستقلة بين الفقرتين.
7) أمانة ودقة التشكيل (Tashkeel Integrity):
   - انقل جميع الحركات والتشكيل الظاهر في الصورة الأصلية بدقة (الفتحة، الضمة، الكسرة، الشدة، التنوين، السكون)، ولا تحذف التشكيل الموجود في الأصل.
   - لا تضف تشكيلاً كاملاً من عندك إذا كانت الصفحة الأصلية غير مشكّلة؛ اكتفِ بما في الأصل فقط.
   - التزم بضبط التشكيل الحرج في الآيات القرآنية، والأبيات الشعرية (خصوصاً القافية)، والكلمات الملتبسة (مثل: مَن/مِن، أَنّ/إِنّ، عِلم/عَلم).
   - تجنّب وضع حركتين متعارضتين على نفس الحرف، وتأكد من سلامة الشدّة مع حركتها.
========================================================================
'''


# === V29_RULES_AND_POSTPROCESS ===
V29_EXTRA_AI_RULES = r"""
=== قواعد التنقية والهيكلية المتقدمة (V29 Precision & Cleanliness) ===
8) إزالة التطويل (الكشيدة) والرؤوس المتكررة:
   - احذف حرف التطويل الزخرفي (الكشيدة «ـ») من جميع الكلمات (مثلاً: «الإســـلام» تُكتب «الإسلام»).
   - تجاهل تماماً الرؤوس المتكررة أعلى الصفحات (اسم الكتاب أو الفصل المكرر في الترويسة) وأرقام الصفحات المطبوعة؛ لا تُدخلها أبداً ضمن blocks.
9) استمرارية الفقرات من الصفحة السابقة:
   - أضف الحقل "continues_from_prev": true إذا بدأت الصفحة بتكملة جملة من الصفحة السابقة، ولا تصنّف أول سطر فيها كعنوان h1/h2 أبداً.
10) فصل الكلمات الملتصقة وتمييز الكتل الخاصة:
   - افصل الكلمات الملتصقة بسبب الطباعة القديمة (مثل: «أبابكر» -> «أبا بكر»، «مالا» -> «ما لا» عند الاقتضاء).
   - ميّز الأحاديث النبوية/المرويات بـ "type": "hadith" والاقتباسات الطويلة المستقلة بـ "type": "quote" عند وضوحها.
======================================================================
"""

def _v29_clean_arabic_text(text: str) -> str:
    """تنظيف برمجي حتمي: حذف الكشيدة، ضبط مسافات الترقيم، وإزالة المسافات المزدوجة."""
    if not text:
        return text
    import re as _r
    # 1) حذف الكشيدة الزخرفية (مع الإبقاء على هـ بعد السنة الهجرية)
    text = _r.sub(r"(?<!ه)\u0640+", "", text)
    # 2) إزالة المسافة قبل علامات الترقيم العربية
    text = _r.sub(r"[ \t]+([،؛؟!.:])", r"\1", text)
    # 3) توحيد المسافات المزدوجة داخل السطر
    text = _r.sub(r"[ \t]{2,}", " ", text)
    # 4) فصل بعض الالتصاقات الشائعة في الكتب القديمة
    text = text.replace("أبابكر", "أبا بكر").replace("أبوبكر", "أبو بكر").replace("أبيبكر", "أبي بكر")
    return text.strip()



# === V29_SAFE_RULES_AND_CLEANER ===
V29_ALL_AI_RULES = """
=== قواعد الدقة الصارمة (V26 + V27 + V29) ===
1) العناوين: لا تصنّف أي سطر كـ h1/h2 إذا كان تكملة لفقرة سابقة، أو يبدأ بـ (الجواب:، سؤال رقم، قال:، أقول:)، أو ينتهي برقم هامش، أو يتجاوز 12 كلمة.
2) الأرقام والتواريخ: انقل كل رقم مفرد أو مركب بدقة، واكتب رمز الهجري دائماً «هـ» (وليس ٥) والميلادي «م».
3) الآيات والأقواس: ضع كل آية قرآنية (quran) بين ﴿ ﴾ وتأكد من توازن « » و ( ).
4) الهوامش: يجب أن تطابق إحالات المتن (١)، (٢)... قائمة footnote_items في نفس الصفحة تماماً.
5) الشعر والتشكيل: أفرد كل بيت شعري عمودي في كتلة "poetry" بفاصل " *** " بين الصدر والعجز، وانقل التشكيل الأصلي بأمانة دون زيادة أو حذف.
6) التنقية: احذف التطويل (الكشيدة «ـ»)، وتجاهل الرؤوس المتكررة وأرقام الصفحات، وأضف "continues_from_prev": true إذا بدأت الصفحة بتكملة جملة سابقة، وافصل الالتصاقات الشائعة مثل «أبا بكر».
=============================================
"""

def _v29_clean_arabic_text(text: str) -> str:
    if not text:
        return text
    import re as _r
    text = _r.sub(r"(?<!ه)\u0640+", "", text)
    text = _r.sub(r"[ \t]+([،؛؟!.:])", r"\1", text)
    text = _r.sub(r"[ \t]{2,}", " ", text)
    text = text.replace("أبابكر", "أبا بكر").replace("أبوبكر", "أبو بكر").replace("أبيبكر", "أبي بكر")
    return text.strip()



# === V38_FULL_POLISH ===
def _v38_walk_widgets(root):
    yield root
    try:
        for ch in root.winfo_children():
            yield from _v38_walk_widgets(ch)
    except Exception:
        pass


def _v38_set_label_text(lbl, text: str) -> None:
    try:
        tv_name = str(lbl.cget("textvariable") or "").strip()
        if tv_name:
            lbl.tk.globalsetvar(tv_name, text)
        lbl.configure(text=text)
    except Exception:
        try:
            lbl.configure(text=text)
        except Exception:
            pass


def _v38_read_daily_state(gui):
    """قراءة السقف اليومي والمستخدم وحالة التفعيل من الواجهة أو من pending_books.json."""
    enforce, limit, used = False, 300, 0
    got_from_ui = False
    try:
        if hasattr(gui, "pending_enforce_var") and hasattr(gui, "pending_limit_var"):
            enforce = bool(gui.pending_enforce_var.get())
            l_raw = str(gui.pending_limit_var.get() or "").strip()
            u_raw = str(gui.pending_used_var.get() or "0").strip() if hasattr(gui, "pending_used_var") else "0"
            if l_raw.isdigit():
                limit = max(1, int(l_raw))
            if u_raw.isdigit():
                used = max(0, int(u_raw))
            got_from_ui = True
    except Exception:
        pass

    if not got_from_ui:
        try:
            import json as _json
            cfg = Path(__file__).resolve().parent / "pending_books.json"
            if cfg.exists():
                d = _json.loads(cfg.read_text(encoding="utf-8"))
                if isinstance(d, dict):
                    enforce = bool(d.get("enforce", False))
                    limit = max(1, int(d.get("limit", 300)))
                    used = max(0, int(d.get("used", 0)))
        except Exception:
            pass
    return enforce, limit, used


def _v38_sync_sidebar(gui) -> None:
    """توحيد عدّاد الشريط الجانبي ومنع رجوعه إلى 150."""
    import tkinter as _tk

    root = getattr(gui, "root", None) or getattr(gui, "master", None)
    if root is None:
        return

    enforce, limit, used = _v38_read_daily_state(gui)
    if not enforce:
        rem_txt = f"المحوّل اليوم: {used} صفحة"
        cap_txt = "السقف اليومي: غير محدود"
    else:
        rem = max(0, limit - used)
        rem_txt = f"المتبقي اليوم: {rem} صفحة"
        cap_txt = f"السقف اليومي: {limit} صفحة"

    for w in _v38_walk_widgets(root):
        if isinstance(w, _tk.Label):
            try:
                cur = str(w.cget("text") or "")
                bg = str(w.cget("bg") or "").lower()
            except Exception:
                continue

            # استهداف بطاقة الشريط الجانبي الداكنة فقط
            is_sidebar = bg not in ("#ffffff", "#f5f5f0", "#faf8f5", "#fdfbf7", "white", "systembuttonface")
            if not is_sidebar:
                continue

            if ("المتبقي التقديري" in cur) or ("المتبقي اليوم:" in cur) or ("المحوّل اليوم:" in cur):
                if cur != rem_txt:
                    _v38_set_label_text(w, rem_txt)
            elif ("السقف اليومي التقديري" in cur) or ("السقف اليومي التقد" in cur) or cur.startswith("السقف اليومي:"):
                if cur != cap_txt:
                    _v38_set_label_text(w, cap_txt)


def _v38_is_worker_active(gui) -> bool:
    for attr in (
        "_worker_thread", "worker_thread", "convert_thread", "_convert_thread",
        "_job_thread", "job_thread", "_active_thread",
    ):
        t = getattr(gui, attr, None)
        if t is not None and hasattr(t, "is_alive"):
            try:
                if t.is_alive():
                    return True
            except Exception:
                pass
    for attr in ("is_converting", "_is_converting", "converting", "_converting", "running", "_running"):
        val = getattr(gui, attr, None)
        if isinstance(val, bool) and val:
            return True
    return False


def _v38_fix_card_statuses(gui) -> None:
    """تصحيح حالة بطاقات الكتب: مكتمل ✓ عند 100%، ومتوقف مؤقتاً عند عدم وجود تحويل نشط."""
    import tkinter as _tk

    host = getattr(gui, "pending_list_frame", None)
    if host is None:
        return

    active = _v38_is_worker_active(gui)
    for card in host.winfo_children():
        labels = [w for w in _v38_walk_widgets(card) if isinstance(w, _tk.Label)]
        card_texts = []
        for lbl in labels:
            try:
                card_texts.append(str(lbl.cget("text") or ""))
            except Exception:
                pass

        is_done = any(("(100%)" in t or "المتبقي: 0" in t or "المتبقي: ٠" in t) for t in card_texts)

        for lbl in labels:
            try:
                txt = str(lbl.cget("text") or "").strip()
            except Exception:
                continue
            norm = txt.replace("\u0650", "")  # إزالة الكسرة من "جارِ"
            is_running_lbl = (
                norm.startswith("جار الاستكمال")
                or norm.startswith("جار التحويل")
                or txt in ("التحويل متوقف مؤقتاً", "التحويل متوقف مؤقتا")
            )
            if not is_running_lbl:
                continue

            if is_done:
                lbl.configure(text="مكتمل ✓", fg="#1b5e20")
            elif not active:
                lbl.configure(text="التحويل متوقف مؤقتاً", fg="#b26a00")


def _v38_place_recommended_hint(gui) -> None:
    """إضافة سطر التوصية العربي المرتب في سطر مستقل أسفل صف الإعدادات."""
    import tkinter as _tk

    root = getattr(gui, "root", None) or getattr(gui, "master", None)
    if root is None:
        return

    row_frame = None
    for w in _v38_walk_widgets(root):
        if isinstance(w, _tk.Checkbutton):
            try:
                t = str(w.cget("text") or "")
            except Exception:
                continue
            if "إيقاف التحويل الكامل" in t:
                row_frame = w.master
                break

    if row_frame is None:
        return

    card_frame = getattr(row_frame, "master", None) or row_frame
    if getattr(card_frame, "_v38_hint_added", False):
        return

    try:
        hint_raw = "توصية: 200 صفحة يومياً للباقة المجانية، ويُترك غير محدود افتراضياً أو عند تفعيل الفوترة"
        hint_txt = _ui_txt(hint_raw) if "_ui_txt" in globals() else hint_raw
        lbl = _tk.Label(
            card_frame,
            text=hint_txt,
            fg="#1b5e20",
            bg=card_frame.cget("bg"),
            font=("Tahoma", 9, "bold"),
            justify="right",
            anchor="e",
            wraplength=820,
        )
        lbl.pack(fill="x", padx=12, pady=(4, 6), after=row_frame)
        card_frame._v38_hint_added = True
    except Exception:
        pass


def _v38_start_watchdog(gui) -> None:
    if getattr(gui, "_v38_watchdog_started", False):
        return
    gui._v38_watchdog_started = True
    root = getattr(gui, "root", None) or getattr(gui, "master", None)
    if root is None:
        return

    def _tick():
        try:
            _v38_sync_sidebar(gui)
            _v38_fix_card_statuses(gui)
        except Exception:
            pass
        try:
            root.after(2000, _tick)
        except Exception:
            pass

    root.after(300, _tick)


def _v38_bind_live_vars(gui) -> None:
    if getattr(gui, "_v38_vars_bound", False):
        return
    gui._v38_vars_bound = True

    def _on_change(*_args):
        try:
            _v38_sync_sidebar(gui)
        except Exception:
            pass

    for attr in ("pending_limit_var", "pending_used_var", "pending_enforce_var"):
        v = getattr(gui, attr, None)
        if v is not None and hasattr(v, "trace_add"):
            try:
                v.trace_add("write", _on_change)
            except Exception:
                pass


if "BookConverterGUI" in globals() and not getattr(BookConverterGUI, "_is_v38_polished", False):
    _prev_build_38 = getattr(BookConverterGUI, "_build_pending_page", None)
    _prev_save_38 = getattr(BookConverterGUI, "_save_pending_settings", None)
    _prev_refresh_38 = getattr(BookConverterGUI, "_refresh_pending_tab", None)

    if callable(_prev_build_38):
        def _build_pending_38(self, parent, *a, **kw):
            res = _prev_build_38(self, parent, *a, **kw)
            try:
                _v38_place_recommended_hint(self)
                _v38_bind_live_vars(self)
                _v38_sync_sidebar(self)
                _v38_fix_card_statuses(self)
                _v38_start_watchdog(self)
            except Exception:
                pass
            return res
        BookConverterGUI._build_pending_page = _build_pending_38

    if callable(_prev_save_38):
        def _save_pending_38(self, *a, **kw):
            res = _prev_save_38(self, *a, **kw)
            try:
                _v38_sync_sidebar(self)
            except Exception:
                pass
            return res
        BookConverterGUI._save_pending_settings = _save_pending_38

    if callable(_prev_refresh_38):
        def _refresh_pending_38(self, *a, **kw):
            res = _prev_refresh_38(self, *a, **kw)
            try:
                _v38_sync_sidebar(self)
                _v38_fix_card_statuses(self)
            except Exception:
                pass
            return res
        BookConverterGUI._refresh_pending_tab = _refresh_pending_38

    BookConverterGUI._is_v38_polished = True


if __name__ == "__main__":
    main()

