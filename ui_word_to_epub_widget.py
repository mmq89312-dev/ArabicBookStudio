from __future__ import annotations
def _ask_and_apply_optional_cover(epub_path: str) -> str:
    """يسأل المستخدم اختيارياً عن صورة غلاف (JPG/PNG) لدمجها في EPUB3."""
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox
        from epub_cover_helper import apply_optional_cover_to_epub

        root = tk._default_root
        owns_root = False
        if root is None:
            root = tk.Tk()
            root.withdraw()
            owns_root = True

        add_cover = messagebox.askyesno(
            "غلاف الكتاب (اختياري)",
            "هل تريد إضافة صورة غلاف لهذا الكتاب ليظهر في المكتبات الرقمية؟\n(اختر 'لا' لإكمال الحفظ بدون غلاف)",
            parent=root
        )
        if not add_cover:
            if owns_root:
                root.destroy()
            return epub_path

        img = filedialog.askopenfilename(
            title="اختر صورة الغلاف (JPG أو PNG)",
            filetypes=[("Image Files", "*.jpg *.jpeg *.png")],
            parent=root
        )
        if owns_root:
            root.destroy()

        if img:
            return apply_optional_cover_to_epub(
                epub_path=epub_path,
                cover_image_path=img,
                output_epub_path=epub_path
            )
    except Exception as e:
        print(f"[OptionalCover] skipped: {e}")
    return epub_path

# -*- coding: utf-8 -*-
"""
ArabicBookStudio V50.6 — Non-intrusive GUI Button for Word (.docx) -> EPUB3
Supports Tkinter, CustomTkinter, PyQt5/6, and PySide6 without breaking existing layouts.
"""
# === ABS_W2E_SAVE_DIALOG ===
def _pick_and_move_epub(out_epub: str, docx_path: str) -> str:
    out_epub = _ask_and_apply_optional_cover(out_epub)
    import shutil, subprocess
    from pathlib import Path
    from tkinter import filedialog
    src_epub = Path(out_epub)
    if not src_epub.is_file():
        return out_epub
    default_name = Path(docx_path).stem + ".epub"
    default_dir = str(Path(docx_path).parent)
    chosen = filedialog.asksaveasfilename(
        title="اختر مكان حفظ ملف EPUB المحوّل",
        initialdir=default_dir,
        initialfile=default_name,
        defaultextension=".epub",
        filetypes=[("EPUB Files", "*.epub")],
    )
    if not chosen:
        return str(src_epub)
    dst_epub = Path(chosen)
    if dst_epub.resolve() != src_epub.resolve():
        dst_epub.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src_epub), str(dst_epub))
    try:
        subprocess.Popen(["explorer", "/select,", str(dst_epub)])
    except Exception:
        pass
    print(f"[Word->EPUB] تم الحفظ في: {dst_epub}")
    return str(dst_epub)
# === END ABS_W2E_SAVE_DIALOG ===


import os
import threading
from pathlib import Path


def _run_word_to_epub_tk(root, btn):
    from tkinter import filedialog, messagebox
    import docx_to_epub as d2e

    docx_file = filedialog.askopenfilename(
        parent=root,
        title="اختر ملف Word (.docx) لتحويله إلى EPUB3 عالمي",
        filetypes=[("Word Documents", "*.docx")],
    )
    if not docx_file:
        return

    import epub_pro_suite as _eps
    meta = _eps.ask_metadata_dialog(root, default_title=Path(docx_file).stem.replace("_", " "))
    if meta is None:
        return

    orig_text = "EPUB تحويل ملف وورد إلى"
    try:
        btn.configure(state="disabled", text="⏳ جاري التحويل والتنسيق...")
    except Exception:
        pass

    def _worker():
        try:
            out_epub = _pick_and_move_epub(d2e.convert_docx_to_epub(docx_file, book_title=meta.get("title", ""), author=meta.get("author", "")), docx_file)
            try:
                import docx_to_epub as _d2e_pf
                if hasattr(_d2e_pf, '_abs_postfix_epub_inplace'):
                    _d2e_pf._abs_postfix_epub_inplace(str(out_epub))
                    print('[POSTFIX] تم تنظيف الرموز وأقواس الهوامش تلقائياً.')
            except Exception as _pf_err:
                print(f'[POSTFIX_WARN] {_pf_err}')
            _eps.inject_metadata_into_epub(out_epub, meta)
            import ai_epub_formatter as _aif_pre
            _eps.inject_transparency_card(out_epub, audit_stats=dict(getattr(_aif_pre, "LAST_AUDIT_STATS", {})), meta=meta)
            val_res = _eps.validate_epub3(out_epub)
            import ai_epub_formatter as _aif
            audit_st = dict(getattr(_aif, "LAST_AUDIT_STATS", {}))
            def _on_ok():
                try:
                    btn.configure(state="normal", text=orig_text)
                except Exception:
                    pass
                _eps.show_review_report_dialog(root, out_epub, audit_stats=audit_st, validation_result=val_res)
            root.after(0, _on_ok)
        except Exception as err:
            err_msg = str(err)
            def _on_err():
                try:
                    btn.configure(state="normal", text=orig_text)
                except Exception:
                    pass
                messagebox.showerror("خطأ في التحويل", f"تعذّر تحويل الملف:\n{err_msg}", parent=root)
            root.after(0, _on_err)

    threading.Thread(target=_worker, daemon=True).start()


def _attach_to_tk_root(root):
    if getattr(root, "_v50_w2e_attached", False):
        return
    try:
        import windows_desktop_setup as _wds
        _wds.ensure_desktop_shortcut(force=False)
    except Exception:
        pass
    try:
        import settings_persistence as _sp
        _sp.attach_tk_persistence(root)
    except Exception:
        pass
    root._v50_w2e_attached = True
    _hook_pro_simulator(root)
    _remove_cramped_bottom_buttons(root)
    import epub_editor_studio as _ees
    _ees.hook_epub_editor_tab(root)
    _enforce_docx_epub_only(root)
    import ai_provider_dialog as _apd
    _apd.embed_claude_card_in_api_tab(root)
    try:
        import customtkinter as ctk
        if isinstance(root, ctk.CTk):
            btn = ctk.CTkButton(
                root,
                text="EPUB تحويل ملف وورد إلى",
                fg_color="#1b4332",
                hover_color="#2d6a4f",
                text_color="white",
                corner_radius=8,
                height=34,
                font=("Segoe UI", 13, "bold"),
            )
            btn.configure(command=lambda: _run_word_to_epub_tk(root, btn))
            btn.place(x=14, y=10)
            btn.lift()
            return
    except Exception:
        pass

    try:
        import tkinter as tk
        btn = tk.Button(
            root,
            text="EPUB تحويل ملف وورد إلى",
            bg="#1b4332",
            fg="white",
            activebackground="#2d6a4f",
            activeforeground="white",
            relief="flat",
            padx=12,
            pady=5,
            cursor="hand2",
            font=("Segoe UI", 10, "bold"),
        )
        btn.configure(command=lambda: _run_word_to_epub_tk(root, btn))
        target_parent = None
        def _find_sidebar(w):
            nonlocal target_parent
            for ch in w.winfo_children():
                try:
                    t = str(ch.cget('text'))
                    if 'دمج الدفعات' in t:
                        target_parent = ch.master
                        return
                except Exception:
                    pass
                _find_sidebar(ch)
                if target_parent:
                    return
        _find_sidebar(root)
        if target_parent is not None:
            btn.destroy()
            btn = tk.Button(target_parent, text='EPUB تحويل ملف وورد إلى', bg='#1d4d3a', fg='white', activebackground='#2d6a4f', activeforeground='white', relief='flat', pady=5, cursor='hand2', font=('Segoe UI', 10, 'bold'))
            btn.configure(command=lambda: _run_word_to_epub_tk(root, btn))
            btn.pack(side='left', padx=(10, 0), ipadx=10, ipady=1)
            pass

        else:
            btn.place(relx=0.22, y=540)
            btn.lift()
    except Exception as e:
        print("[V50_UI_WARN]", e)


def _attach_to_qt_app(app):
    if getattr(app, "_v50_w2e_attached", False):
        return
    try:
        import windows_desktop_setup as _wds
        _wds.ensure_desktop_shortcut(force=False)
    except Exception:
        pass
    try:
        import settings_persistence as _sp
        _sp.attach_qt_persistence(app)
    except Exception:
        pass
    app._v50_w2e_attached = True
    try:
        qt_widgets = None
        for mod_name in ("PySide6.QtWidgets", "PyQt6.QtWidgets", "PyQt5.QtWidgets"):
            try:
                qt_widgets = __import__(mod_name, fromlist=["QFileDialog", "QMessageBox", "QPushButton", "QMainWindow"])
                break
            except Exception:
                continue
        if qt_widgets is None:
            return

        wins = [w for w in app.topLevelWidgets() if w.isVisible()] or list(app.topLevelWidgets())
        if not wins:
            return
        win = wins[0]

        def _on_click():
            import docx_to_epub as d2e
            path, _ = qt_widgets.QFileDialog.getOpenFileName(
                win, "اختر ملف Word (.docx) لتحويله إلى EPUB3", "", "Word Documents (*.docx)"
            )
            if not path:
                return
            try:
                import importlib, shutil as _sh, tempfile as _tf, symbol_font_decoder as _sfd
                importlib.reload(_sfd); importlib.reload(d2e)
                _fd, _tmp_dx = _tf.mkstemp(suffix=".docx", prefix="abs_ui_sym_")
                os.close(_fd); _sh.copy2(path, _tmp_dx)
                _st = _sfd.sanitize_docx_runs_in_place(_tmp_dx)
                print(f"[UI_SYM] تم فك {_st.get(chr(114)+chr(101)+chr(112)+chr(108)+chr(97)+chr(99)+chr(101)+chr(100), 0)} رمز.")
                out_epub = _pick_and_move_epub(d2e.convert_docx_to_epub(_tmp_dx, book_title=Path(path).stem), path)
                os.remove(_tmp_dx) if os.path.exists(_tmp_dx) else None
                res = qt_widgets.QMessageBox.question(
                    win,
                    "اكتمل التحويل إلى EPUB3",
                    f"تم إنشاء ملف الكتاب بنجاح:\n{out_epub}\n\nهل تريد فتحه الآن؟",
                )
                if res == qt_widgets.QMessageBox.StandardButton.Yes or res == getattr(qt_widgets.QMessageBox, "Yes", -1):
                    os.startfile(str(out_epub))
            except Exception as err:
                qt_widgets.QMessageBox.critical(win, "خطأ في التحويل", f"تعذّر تحويل الملف:\n{err}")

        if isinstance(win, qt_widgets.QMainWindow):
            tb = win.addToolBar("WordToEPUB")
            act = tb.addAction("EPUB تحويل ملف وورد إلى")
            act.triggered.connect(_on_click)
        else:
            btn = qt_widgets.QPushButton("EPUB تحويل ملف وورد إلى", win)
            btn.setStyleSheet("background-color:#1b4332;color:white;font-weight:bold;padding:6px 12px;border-radius:6px;")
            btn.clicked.connect(_on_click)
            btn.move(14, 10)
            btn.show()
            btn.raise_()
    except Exception as e:
        print("[V50_QT_UI_WARN]", e)


def install_ui_hook():
    # Hook Tkinter / CustomTkinter mainloop
    try:
        import tkinter as tk
        if not getattr(tk.Misc.mainloop, "_v50_wrapped", False):
            _orig_tk_loop = tk.Misc.mainloop

            def _wrapped_tk_loop(self, n=0):
                try:
                    _attach_to_tk_root(self.winfo_toplevel())
                except Exception:
                    pass
                return _orig_tk_loop(self, n)

            _wrapped_tk_loop._v50_wrapped = True
            tk.Misc.mainloop = _wrapped_tk_loop
    except Exception:
        pass

    # Hook Qt (PySide6 / PyQt6 / PyQt5) exec
    for mod_name in ("PySide6.QtWidgets", "PyQt6.QtWidgets", "PyQt5.QtWidgets"):
        try:
            qtw = __import__(mod_name, fromlist=["QApplication"])
            qapp_cls = qtw.QApplication
            for method_name in ("exec", "exec_"):
                if hasattr(qapp_cls, method_name):
                    orig = getattr(qapp_cls, method_name)
                    if not getattr(orig, "_v50_wrapped", False):
                        def _make_qt_wrap(_o=orig):
                            def _w(self, *args, **kwargs):
                                _attach_to_qt_app(self)
                                return _o(self, *args, **kwargs)
                            _w._v50_wrapped = True
                            return _w
                        setattr(qapp_cls, method_name, _make_qt_wrap())
            break
        except Exception:
            continue


def _hook_pro_simulator(root):
    def _walk(w):
        for ch in w.winfo_children():
            try:
                t = str(ch.cget("text"))
                if "محاكي EPUB" in t:
                    import epub_pro_suite as _eps
                    ch.configure(command=lambda r=root: _eps.launch_pro_epub_simulator(None, parent=r))
            except Exception:
                pass
            _walk(ch)
    try:
        root.after(500, lambda: _walk(root))
    except Exception:
        pass


def _enforce_docx_epub_only(root):
    def _hide_widget(w):
        for fn in ("pack_forget", "grid_forget", "place_forget"):
            try:
                getattr(w, fn)()
            except Exception:
                pass

    def _walk(w):
        for ch in list(w.winfo_children()):
            try:
                txt = str(ch.cget("text"))
                if any(k in txt for k in ("(PDF)", "نسخة طباعية", "(KFX)", "كتاب كيندل")):
                    # Uncheck variable if Checkbutton
                    try:
                        vname = ch.cget("variable")
                        if vname:
                            root.setvar(vname, 0)
                    except Exception:
                        pass
                    # Hide the checkbox and its container column if it only holds this option + cover button
                    parent = ch.master
                    _hide_widget(ch)
                    if parent is not None and parent != root:
                        siblings = [s for s in parent.winfo_children() if s != ch]
                        if len(siblings) <= 1 and all("غلاف" in str(getattr(s, "cget", lambda *_: "")("text")) for s in siblings):
                            _hide_widget(parent)
                elif any(k in txt for k in ("(DOCX)", "ملف وورد", "(EPUB)", "كتاب إلكتروني")):
                    try:
                        vname = ch.cget("variable")
                        if vname:
                            root.setvar(vname, 1)
                    except Exception:
                        pass
            except Exception:
                pass
            _walk(ch)

    try:
        root.after(450, lambda: _walk(root))
    except Exception:
        pass

def _remove_cramped_bottom_buttons(root):
    # Activate V64 automatic verification & Tri-Sync once on startup
    if not getattr(root, "_v64_auto_attached", False):
        root._v64_auto_attached = True
        try:
            import pipeline_v64_auto_hook as _p64
            _p64.attach_auto_pipeline_watcher(root)
            import ui_modern_polish as _ump
            _ump.apply_modern_polish(root)
        except Exception:
            pass

    bad_keys = ("thorium", "kindle", "previewer", "epubcheck", "kfx", "فحص epub", "معاينة epub", "بوابات التحقق", "دمج الدفعات", "يجمع الصفحات المحوّلة", "يجمع الصفحات المحولة")

    def _safe_text(w):
        try:
            return str(w.cget("text")).strip().lower()
        except Exception:
            return ""

    def _destroy_widget(w):
        for fn in ("pack_forget", "grid_forget", "place_forget"):
            try:
                getattr(w, fn)()
            except Exception:
                pass

    def _find_log_texts(w, found):
        for ch in list(w.winfo_children()):
            try:
                if ch.winfo_class() == "Text":
                    found.append(ch)
            except Exception:
                pass
            if ch.winfo_exists():
                _find_log_texts(ch, found)

    def _scan_keywords(w):
        for ch in list(w.winfo_children()):
            txt = _safe_text(ch)
            if txt and any(k in txt for k in bad_keys):
                parent = ch.master
                _destroy_widget(ch)
                if parent is not None and parent != root:
                    rem = [s for s in parent.winfo_children() if s.winfo_exists() and s.winfo_ismapped()]
                    if not rem:
                        _destroy_widget(parent)
                continue
            if ch.winfo_exists():
                _scan_keywords(ch)

    def _remove_below_log():
        logs = []
        _find_log_texts(root, logs)
        for log_w in logs:
            try:
                if not log_w.winfo_exists() or not log_w.winfo_ismapped():
                    continue
                log_bottom = log_w.winfo_rooty() + log_w.winfo_height()
                cur = log_w
                for _ in range(3):
                    parent = cur.master
                    if parent is None or parent == root:
                        break
                    for sib in list(parent.winfo_children()):
                        if sib == cur or not sib.winfo_exists():
                            continue
                        try:
                            if sib.winfo_ismapped() and sib.winfo_rooty() >= log_bottom - 6:
                                _destroy_widget(sib)
                        except Exception:
                            pass
                    cur = parent
            except Exception:
                pass

    def _run():
        _scan_keywords(root)
        _remove_below_log()

    for delay in (250, 700, 1400, 2400):
        try:
            root.after(delay, _run)
        except Exception:
            pass


# === V69.13: تثبيت زر "تحويل ملف وورد إلى EPUB" في القائمة الجانبية وحمايته من الحذف ===
def _v69_13_ensure_sidebar_word2epub_button(root) -> None:
    try:
        import tkinter as _tk
        if getattr(root, "_v69_13_w2e_added", False):
            return
        sidebar = None
        stack = [root]
        while stack:
            w = stack.pop()
            try:
                txt = str(w.cget("text") or "")
            except Exception:
                txt = ""
            if "محرر EPUB" in txt and w.master is not None:
                sidebar = w.master
                break
            try:
                stack.extend(w.winfo_children())
            except Exception:
                pass
        if sidebar is None:
            return
        btn = _tk.Button(
            sidebar,
            text="تحويل وورد إلى EPUB",
            bg="#1b4332",
            fg="#ffffff",
            activebackground="#2d6a4f",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            padx=10,
            pady=8,
            cursor="hand2",
            command=lambda r=root: _run_word_to_epub_tk(r, None),
        )
        btn.pack(fill="x", padx=8, pady=(4, 6))
        btn._v69_13_keep = True
        root._v69_13_w2e_added = True
    except Exception:
        pass


_v69_13_orig_remove_bottom = globals().get("_remove_cramped_bottom_buttons")
if callable(_v69_13_orig_remove_bottom) and not getattr(_v69_13_orig_remove_bottom, "_v69_13_wrapped", False):
    def _remove_cramped_bottom_buttons(root):
        res = _v69_13_orig_remove_bottom(root)
        _v69_13_ensure_sidebar_word2epub_button(root)
        return res
    _remove_cramped_bottom_buttons._v69_13_wrapped = True


_v69_13_orig_attach_tk = globals().get("_attach_to_tk_root")
if callable(_v69_13_orig_attach_tk) and not getattr(_v69_13_orig_attach_tk, "_v69_13_wrapped", False):
    def _attach_to_tk_root(root):
        res = _v69_13_orig_attach_tk(root)
        _v69_13_ensure_sidebar_word2epub_button(root)
        return res
    _attach_to_tk_root._v69_13_wrapped = True
# === END V69.13 WIDGET ===
