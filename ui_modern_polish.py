# -*- coding: utf-8 -*-
r"""
ArabicBookStudio V65.1 — Modern UI Polish, RTL Bottom Note & Animated Green Progressbar
Zero layout changes: preserves exact tab/button positions and order.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

_COMPLETE_BOTTOM_NOTE = (
    'ملاحظة: التفريغ والتنسيق آلياً، ويمكنك المراجعة والتعديل في وورد والمحرر قبل النشر'
)

# Balanced medium emerald green (not too light, not too dark)
_GREEN_BASE = "#2e8b57"
_GREEN_SHIMMER_STEPS = (
    "#2e8b57",
    "#32945e",
    "#379e65",
    "#3ca86c",
    "#379e65",
    "#32945e",
)
_TROUGH_BG = "#e8e3d7"


def _hex_to_rgb(root, color: str) -> tuple[int, int, int] | None:
    try:
        r, g, b = root.winfo_rgb(color)
        return (r >> 8, g >> 8, b >> 8)
    except Exception:
        return None


def _rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    return f"#{max(0, min(255, rgb[0])):02x}{max(0, min(255, rgb[1])):02x}{max(0, min(255, rgb[2])):02x}"


def _shift_color(rgb: tuple[int, int, int], delta: int) -> tuple[int, int, int]:
    lum = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
    d = delta if lum < 140 else -delta
    return (
        max(0, min(255, rgb[0] + d)),
        max(0, min(255, rgb[1] + d)),
        max(0, min(255, rgb[2] + d)),
    )


def _animate_bg(widget, start_rgb: tuple[int, int, int], end_rgb: tuple[int, int, int], steps: int = 6, step: int = 1) -> None:
    if not widget.winfo_exists():
        return
    job = getattr(widget, "_v65_anim_job", None)
    if job and step == 1:
        try:
            widget.after_cancel(job)
        except Exception:
            pass

    ratio = step / float(steps)
    cur = (
        int(start_rgb[0] + (end_rgb[0] - start_rgb[0]) * ratio),
        int(start_rgb[1] + (end_rgb[1] - start_rgb[1]) * ratio),
        int(start_rgb[2] + (end_rgb[2] - start_rgb[2]) * ratio),
    )
    try:
        widget.configure(bg=_rgb_to_hex(cur))
    except Exception:
        return

    if step < steps:
        try:
            widget._v65_anim_job = widget.after(18, lambda: _animate_bg(widget, start_rgb, end_rgb, steps, step + 1))
        except Exception:
            pass


def _attach_button_hover(root, btn: tk.Widget) -> None:
    try: btn.configure(relief="flat", bd=0, highlightthickness=1, highlightbackground="#365C4E", highlightcolor="#C29553", cursor="hand2")
    except Exception: pass
    if getattr(btn, "_v65_hover_bound", False):
        return
    try:
        orig_bg = str(btn.cget("bg"))
        base_rgb = _hex_to_rgb(root, orig_bg)
        if base_rgb is None:
            return
        hover_rgb = _shift_color(base_rgb, 36)
        btn._v65_hover_bound = True
        btn.configure(cursor="hand2")

        def _on_enter(_e):
            cur_rgb = _hex_to_rgb(root, str(btn.cget("bg"))) or base_rgb
            _animate_bg(btn, cur_rgb, hover_rgb, steps=5, step=1)
            try: btn.configure(highlightthickness=1, highlightbackground="#C29553")
            except Exception: pass

        def _on_leave(_e):
            cur_rgb = _hex_to_rgb(root, str(btn.cget("bg"))) or hover_rgb
            try: btn.configure(highlightthickness=1, highlightbackground="#285D4D")
            except Exception: pass
            _animate_bg(btn, cur_rgb, base_rgb, steps=6, step=1)

        btn.bind("<Enter>", _on_enter, add="+")
        btn.bind("<Leave>", _on_leave, add="+")
    except Exception:
        pass


def _attach_entry_focus(ent: tk.Widget) -> None:
    if getattr(ent, "_v65_focus_bound", False):
        return
    try:
        ent._v65_focus_bound = True
        ent.configure(highlightthickness=1, highlightbackground="#cfc8b8", highlightcolor="#2e8b57")
    except Exception:
        pass


def _style_and_animate_progressbar(root, pb: ttk.Progressbar) -> None:
    if getattr(pb, "_v65_1_pb_styled", False):
        return
    pb._v65_1_pb_styled = True

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass

    st_name = "ABSGreen.Horizontal.TProgressbar"
    style.configure(
        st_name,
        troughcolor=_TROUGH_BG,
        background=_GREEN_BASE,
        bordercolor="#d6d0c2",
        lightcolor="#3ca86c",
        darkcolor="#246e45",
        thickness=16,
    )
    try:
        pb.configure(style=st_name)
    except Exception:
        pass

    # Subtle animated shimmer highlight sliding across the active green fill
    shimmer = tk.Frame(pb, bg="#63c78d", bd=0, highlightthickness=0)
    state = {"phase": 0, "pos": 0.0}

    def _tick():
        if not pb.winfo_exists():
            return
        try:
            val = float(pb.cget("value"))
            mx = float(pb.cget("maximum")) or 100.0
            frac = max(0.0, min(1.0, val / mx))
            w = pb.winfo_width()
            h = pb.winfo_height()

            if 0.0 < frac < 0.999 and w > 20 and h > 4:
                # 1) Gentle emerald pulse on the bar color
                c = _GREEN_SHIMMER_STEPS[state["phase"] % len(_GREEN_SHIMMER_STEPS)]
                style.configure(st_name, background=c)
                state["phase"] += 1

                # 2) Smooth gliding light-sheen inside the filled portion
                fill_w = max(12, int(w * frac))
                band_w = max(24, min(70, int(fill_w * 0.25)))
                state["pos"] = (state["pos"] + 0.055) % 1.0
                x = int(state["pos"] * max(1, fill_w - band_w))
                shimmer.place(x=x, y=2, width=band_w, height=max(2, h - 4))
            else:
                shimmer.place_forget()
                style.configure(st_name, background=_GREEN_BASE)
        except Exception:
            try:
                shimmer.place_forget()
            except Exception:
                pass

        try:
            pb.after(75, _tick)
        except Exception:
            pass

    try:
        pb.after(200, _tick)
    except Exception:
        pass


def _fix_bottom_note_and_polish_tree(root, widget) -> None:
    for ch in list(widget.winfo_children()):
        if not ch.winfo_exists():
            continue
        cls = ch.winfo_class()

        # 1) Fix the bottom note text & force RTL (right-aligned)
        if cls in ("Label", "TLabel"):
            try:
                txt = str(ch.cget("text"))
                if "تتم عملية التفريغ والتنسيق" in txt or "لتوفير الوقت والجهد" in txt:
                    ch.configure(
                        text=_COMPLETE_BOTTOM_NOTE,
                        anchor="e",
                        justify="right",
                    )
                    try:
                        ch.pack_configure(fill="x", anchor="e", padx=10)
                    except Exception:
                        pass
            except Exception:
                pass

        # 2) Balanced green + smooth shimmer animation for Progressbar
        elif cls == "TProgressbar":
            _style_and_animate_progressbar(root, ch)

        # 3) Smooth hover animation for tk.Button
        elif cls == "Button":
            _attach_button_hover(root, ch)

        # 4) Modern focus border for tk.Entry
        elif cls == "Entry":
            _attach_entry_focus(ch)

        # 5) Hand cursor on Checkbutton / Radiobutton
        elif cls in ("Checkbutton", "Radiobutton"):
            try:
                ch.configure(cursor="hand2")
            except Exception:
                pass

        _fix_bottom_note_and_polish_tree(root, ch)


def _fade_in_window(root) -> None:
    if getattr(root, "_v65_faded", False):
        return
    root._v65_faded = True
    try:
        root.attributes("-alpha", 0.90)

        def _step(a: float):
            if not root.winfo_exists():
                return
            nxt = min(1.0, a + 0.025)
            try:
                root.attributes("-alpha", nxt)
            except Exception:
                return
            if nxt < 1.0:
                root.after(18, lambda: _step(nxt))

        root.after(20, lambda: _step(0.90))
    except Exception:
        pass



def _keep_only_epub_cover_button(root) -> None:
    """Hides extra 'إضافة غلاف' buttons safely (without destroy), keeping only the EPUB one."""
    cover_btns = []
    epub_cbs = []

    def _walk(w):
        for ch in list(w.winfo_children()):
            if not ch.winfo_exists():
                continue
            cls = ch.winfo_class()
            try:
                txt = str(ch.cget("text")).strip()
            except Exception:
                txt = ""

            if cls in ("Button", "TButton") and "إضافة غلاف" in txt:
                cover_btns.append(ch)
            elif cls in ("Checkbutton", "TCheckbutton") and ("epub" in txt.lower() or "كتاب إلكتروني" in txt):
                epub_cbs.append(ch)
            _walk(ch)

    _walk(root)
    mapped_covers = [b for b in cover_btns if b.winfo_ismapped()]
    if len(mapped_covers) <= 1:
        return

    keep_btn = None
    epub_cb = next((c for c in epub_cbs if c.winfo_ismapped()), None)

    if epub_cb is not None:
        # 1) Prefer button sharing the same immediate parent as the EPUB checkbox
        for b in mapped_covers:
            if b.master == epub_cb.master:
                keep_btn = b
                break
        # 2) Otherwise choose the button horizontally closest to the EPUB checkbox
        if keep_btn is None:
            try:
                epub_cx = epub_cb.winfo_rootx() + epub_cb.winfo_width() / 2.0
                keep_btn = min(
                    mapped_covers,
                    key=lambda b: abs((b.winfo_rootx() + b.winfo_width() / 2.0) - epub_cx),
                )
            except Exception:
                keep_btn = None

    if keep_btn is None:
        # Fallback: keep the middle button horizontally
        mapped_covers.sort(key=lambda b: b.winfo_rootx())
        keep_btn = mapped_covers[len(mapped_covers) // 2]

    for b in mapped_covers:
        if b is keep_btn:
            continue
        for fn in ("pack_forget", "grid_forget", "place_forget"):
            try:
                getattr(b, fn)()
            except Exception:
                pass



_ABS_LOCKED_WORKERS = 1
_ABS_SPEED_LOCK_TEXT = (
    f"السرعة المستخدمة: ({_ABS_LOCKED_WORKERS}) — صفحة بصفحة لأعلى دقة"
    if _ABS_LOCKED_WORKERS == 1
    else f"السرعة المستخدمة: ({_ABS_LOCKED_WORKERS}) — معالجة ثابتة وموحّدة"
)
_ABS_STRIP_CHARS = dict.fromkeys(
    map(ord, "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff\xa0\u0640"),
    None,
)


def _abs_clean_core(txt: str) -> str:
    s = str(txt or "").translate(_ABS_STRIP_CHARS)
    # إزالة التشكيل والنقطتين والفراغات الزائدة للمطابقة الدقيقة
    s = "".join(ch for ch in s if not ("\u064b" <= ch <= "\u065f" or ch == "\u0670"))
    s = s.replace(":", "").replace("：", "").strip()
    return " ".join(s.split())


def _lock_single_speed_ui(root) -> None:
    """يخفي خيارات السرعة ويعرض رقم السرعة الثابت الفعلي مكان وسم السرعة."""
    try:
        root._abs_v67_5_pending = False
    except Exception:
        pass

    def _walk(w):
        for ch in list(w.winfo_children()):
            try:
                if not ch.winfo_exists():
                    continue
                cls = ch.winfo_class()
            except Exception:
                continue

            try:
                txt = str(ch.cget("text"))
            except Exception:
                txt = ""
            core = _abs_clean_core(txt)
            low = core.lower()

            # 1) تنظيف عنوان القسم إلى "محرك المعالجة"
            if cls in ("Labelframe", "TLabelframe", "Label", "TLabel") and "وسرعة التحويل" in core:
                try:
                    cleaned = txt.replace(" وسرعة التحويل", "").replace("وسرعة التحويل", "").strip()
                    if cleaned != txt:
                        ch.configure(text=cleaned)
                except Exception:
                    pass

            # 2) استبدال وسم "السرعة:" برقم السرعة المستخدم فعلياً
            elif cls in ("Label", "TLabel") and (
                core == "السرعة"
                or core == "المعالجة ثابتة وموحدة لأعلى دقة واستقرار"
                or core == "المعالجة ثابتة وموحدة على الوضع المتوازن"
                or core.startswith("السرعة المستخدمة")
            ):
                try:
                    if str(ch.cget("text")).strip() != _ABS_SPEED_LOCK_TEXT:
                        ch.configure(text=_ABS_SPEED_LOCK_TEXT)
                except Exception:
                    pass

            # 3) إخفاء أزرار اختيار السرعة فقط (مع إبقاء Gemini وClaude)
            elif cls in ("Radiobutton", "TRadiobutton"):
                is_speed_rb = any(k in core for k in ("متوازنة", "سريعة", "فائقة"))
                is_engine_rb = any(g in low for g in ("claude", "gemini", "anthropic", "google"))
                if is_speed_rb and not is_engine_rb:
                    try:
                        vname = str(ch.cget("variable"))
                        if vname:
                            cur_val = str(root.getvar(vname)).strip()
                            if cur_val == "" or cur_val.isdigit():
                                root.setvar(vname, _ABS_LOCKED_WORKERS)
                    except Exception:
                        pass
                    for fn in ("pack_forget", "grid_forget", "place_forget"):
                        try:
                            getattr(ch, fn)()
                        except Exception:
                            pass

            _walk(ch)

    _walk(root)

    if not getattr(root, "_abs_v67_5_bound", False):
        def _schedule(_ev=None, r=root):
            try:
                if getattr(r, "_abs_v67_5_pending", False):
                    return
                r._abs_v67_5_pending = True
                r.after(140, lambda: _lock_single_speed_ui(r))
            except Exception:
                pass

        try:
            root.bind_all("<<NotebookTabChanged>>", _schedule, add="+")
            root.bind_all("<ButtonRelease-1>", _schedule, add="+")
            root._abs_v67_5_bound = True
        except Exception:
            pass

def apply_modern_polish(root) -> None:
    """Applies smooth fade-in, RTL bottom note, animated green progressbar, and hover transitions."""
    _fade_in_window(root)
    for delay in (300, 900, 1800):
        try:
            root.after(delay, lambda r=root: (_fix_bottom_note_and_polish_tree(r, r), _keep_only_epub_cover_button(r), _lock_single_speed_ui(r), _attach_book_hint(r, r), _attach_translation_counter(r, r)))
        except Exception:
            pass


_HINT_TEXT = "\u202bاختر ملف \u200ePDF\u200f مصوّراً للرقمنة والتنسيق (\u200eDOCX / EPUB\u200f)، أو ملف \u200eDOCX / EPUB\u200f للترجمة بين العربية والإنجليزية.\u202c"

def _attach_book_hint(root, widget):
    try:
        for ch in widget.winfo_children():
            if ch.winfo_class() == "Label":
                txt = str(ch.cget("text") or "")
                if "لم يُختر كتاب بعد" in txt or "لم يختر كتاب بعد" in txt:
                    parent = ch.master
                    if not getattr(parent, "_book_hint_added", False):
                        parent._book_hint_added = True
                        p_bg = str(parent.cget("bg"))
                        rgb = _hex_to_rgb(root, p_bg) or (25, 34, 31)
                        lum = 0.299*rgb[0] + 0.587*rgb[1] + 0.114*rgb[2]
                        hint_fg = "#F2E3B6" if lum < 140 else "#4D3C15"
                        lbl = tk.Label(parent, text=_HINT_TEXT, bg=p_bg, fg=hint_fg, font=("Segoe UI", 8), anchor="e", justify="right")
                        lbl.pack(side="right", padx=(8, 14))
                        parent._book_hint_lbl = lbl
                    else:
                        lbl = parent._book_hint_lbl
                        p_bg = str(parent.cget("bg"))
                        rgb = _hex_to_rgb(root, p_bg) or (25, 34, 31)
                        lum = 0.299*rgb[0] + 0.587*rgb[1] + 0.114*rgb[2]
                        lbl.configure(bg=p_bg, fg="#F2E3B6" if lum < 140 else "#4D3C15")
            _attach_book_hint(root, ch)
    except Exception:
        pass
import pathlib


def _attach_translation_counter(root, widget):
    try:
        for ch in widget.winfo_children():
            if ch.winfo_class()=="Label":
                txt=str(ch.cget("text") or "")
                bg=str(ch.cget("bg") or "").lower()
                if ("المتبقي اليوم:" in txt or "المحوّل اليوم:" in txt) and bg not in ("#ffffff","#f5f5f0","#faf8f5","#fdfbf7","white","systembuttonface"):
                    parent=ch.master
                    if not getattr(parent,"_trans_counter_added",False):
                        parent._trans_counter_added=True
                        fg=ch.cget("fg"); fnt=ch.cget("font"); t_used=0
                        try:
                            import sqlite3, datetime
                            today=datetime.date.today().isoformat()
                            base=pathlib.Path(__file__).resolve().parent
                            for db in base.rglob("cache.sqlite"):
                                try:
                                    with sqlite3.connect(str(db)) as con:
                                        row=con.execute("SELECT requests_count FROM daily_usage WHERE day = ?",(today,)).fetchone()
                                        if row and row[0]: t_used+=int(row[0])
                                except Exception: pass
                        except Exception: pass
                        hdr_t=tk.Label(parent,text="\u202b\u25cf عداد الترجمة اليومي\u202c",bg=ch.cget("bg"),fg="#F2E3B6",font=("Segoe UI",8,"bold"),anchor="e")
                        lbl_tr=tk.Label(parent,text=f"\u202bالمترجَم اليوم: {t_used} مقطع\u202c",bg=ch.cget("bg"),fg=fg,font=fnt,anchor="e")
                        sep=tk.Frame(parent,bg="#285D4D",height=1)
                        hdr_d=tk.Label(parent,text="\u202b\u25cf عداد الرقمنة اليومي\u202c",bg=ch.cget("bg"),fg="#F2E3B6",font=("Segoe UI",8,"bold"),anchor="e")
                        for w in (hdr_t,lbl_tr,sep,hdr_d):
                            if w is sep: w.pack(before=ch,fill="x",padx=4,pady=(5,4))
                            else: w.pack(before=ch,fill="x",padx=2,pady=(1,0))
            _attach_translation_counter(root, ch)
    except Exception:
        pass

