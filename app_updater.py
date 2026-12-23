import hashlib
import json
import re
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

# === إعدادات الإصدار ومستودع GitHub (عدّلها باسم حسابك ومستودعك) ===
CURRENT_VERSION = "2.4"
GITHUB_OWNER = "mmq89312-dev"
GITHUB_REPO = "ArabicBookStudio-Releases"

_USER_AGENT = "ArabicBookStudio-Updater"
_TIMEOUT_SEC = 10


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _is_configured() -> bool:
    owner = GITHUB_OWNER.strip()
    repo = GITHUB_REPO.strip()
    return bool(owner and repo and "YOUR_GITHUB" not in owner.upper())


def _parse_version(ver: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", str(ver or ""))
    return tuple(int(n) for n in nums) if nums else (0,)


def _is_newer_version(remote_ver: str, local_ver: str = CURRENT_VERSION) -> bool:
    r = _parse_version(remote_ver)
    l = _parse_version(local_ver)
    max_len = max(len(r), len(l))
    r_pad = r + (0,) * (max_len - len(r))
    l_pad = l + (0,) * (max_len - len(l))
    return r_pad > l_pad


def _pick_installer_asset(assets: list[dict]) -> dict | None:
    valid = [a for a in (assets or []) if a.get("browser_download_url")]
    exe_assets = [a for a in valid if str(a.get("name") or "").lower().endswith(".exe")]
    for a in exe_assets:
        if "setup" in str(a.get("name") or "").lower():
            return a
    if exe_assets:
        return exe_assets[0]
    zip_assets = [a for a in valid if str(a.get("name") or "").lower().endswith(".zip")]
    for a in zip_assets:
        if "portable" in str(a.get("name") or "").lower():
            return a
    return zip_assets[0] if zip_assets else None


def fetch_latest_release() -> dict:
    url = f"https://api.github.com/repos/{GITHUB_OWNER.strip()}/{GITHUB_REPO.strip()}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": _USER_AGENT,
        },
    )
    with urllib.request.urlopen(req, timeout=_TIMEOUT_SEC, context=_ssl_context()) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    tag = str(data.get("tag_name") or "").strip()
    asset = _pick_installer_asset(data.get("assets") or [])
    return {
        "tag": tag,
        "version": tag.lstrip("vV ").strip() or tag,
        "name": str(data.get("name") or tag).strip(),
        "notes": str(data.get("body") or "").strip(),
        "html_url": str(data.get("html_url") or "").strip(),
        "asset": asset,
    }


def _fmt_text(txt: str, ui_txt_fn) -> str:
    if callable(ui_txt_fn):
        try:
            return str(ui_txt_fn(txt))
        except Exception:
            pass
    return str(txt)


def _bind_hover(btn: tk.Button, normal_bg: str, hover_bg: str) -> None:
    btn.bind(
        "<Enter>",
        lambda _e: btn.config(bg=hover_bg) if str(btn.cget("state")) != "disabled" else None,
        add="+",
    )
    btn.bind(
        "<Leave>",
        lambda _e: btn.config(bg=normal_bg) if str(btn.cget("state")) != "disabled" else None,
        add="+",
    )


def _show_update_dialog(app, release: dict, ui_txt_fn=None) -> None:
    root = app.root
    font_ui = getattr(app, "font_ui", "Segoe UI")
    bg_canvas = "#F4F6F5"
    card_bg = "#FFFFFF"
    card_border = "#DFE6E2"
    nav_bg = "#0F2922"
    nav_active = "#1D5E4C"
    gold = "#C29553"
    gold_hover = "#AB7E3E"
    muted = "#5E706A"

    asset = release.get("asset")
    remote_ver = release.get("version") or release.get("tag") or "جديد"

    dlg = tk.Toplevel(root)
    dlg.title("تحديث البرنامج")
    dlg.configure(bg=bg_canvas)
    dlg.resizable(False, False)
    dlg.transient(root)
    dlg.grab_set()

    w, h = 490, 390
    try:
        x = root.winfo_rootx() + (root.winfo_width() - w) // 2
        y = root.winfo_rooty() + (root.winfo_height() - h) // 2
        dlg.geometry(f"{w}x{h}+{max(40, x)}+{max(40, y)}")
    except Exception:
        dlg.geometry(f"{w}x{h}")

    header = tk.Frame(dlg, bg=nav_bg, padx=18, pady=14)
    header.pack(fill="x")
    tk.Label(
        header,
        text=_fmt_text(f"يتوفر تحديث جديد: الإصدار {remote_ver}", ui_txt_fn),
        font=(font_ui, 11, "bold"),
        bg=nav_bg,
        fg="#FFFFFF",
        anchor="e",
    ).pack(fill="x")
    tk.Label(
        header,
        text=_fmt_text(f"الإصدار المثبّت حالياً: {CURRENT_VERSION}", ui_txt_fn),
        font=(font_ui, 9),
        bg=nav_bg,
        fg="#E5CFA9",
        anchor="e",
    ).pack(fill="x", pady=(3, 0))

    body_card = tk.Frame(
        dlg,
        bg=card_bg,
        highlightbackground=card_border,
        highlightthickness=1,
        padx=14,
        pady=12,
    )
    body_card.pack(fill="both", expand=True, padx=16, pady=12)

    tk.Label(
        body_card,
        text=_fmt_text("ما الجديد في هذا الإصدار:", ui_txt_fn),
        font=(font_ui, 9, "bold"),
        bg=card_bg,
        fg=nav_bg,
        anchor="e",
    ).pack(fill="x", pady=(0, 6))

    notes_frame = tk.Frame(body_card, bg=card_bg)
    notes_frame.pack(fill="both", expand=True)

    notes_txt = tk.Text(
        notes_frame,
        height=7,
        wrap="word",
        font=(font_ui, 9),
        bg="#F8FAF9",
        fg="#142621",
        relief="flat",
        bd=0,
        highlightthickness=1,
        highlightbackground=card_border,
        padx=10,
        pady=8,
    )
    sb = tk.Scrollbar(notes_frame, orient="vertical", command=notes_txt.yview)
    notes_txt.configure(yscrollcommand=sb.set)
    notes_txt.tag_configure("rtl", justify="right")
    notes_raw = release.get("notes") or "تحسينات عامة وإصلاحات في الأداء والتنسيق."
    notes_txt.insert("1.0", notes_raw, "rtl")
    notes_txt.config(state="disabled")
    sb.pack(side="left", fill="y")
    notes_txt.pack(side="right", fill="both", expand=True)

    status_var = tk.StringVar(
        value=_fmt_text("سيُحدَّث البرنامج فوق النسخة الحالية دون حذف بياناتك.", ui_txt_fn)
    )
    status_lbl = tk.Label(
        body_card,
        textvariable=status_var,
        font=(font_ui, 8),
        bg=card_bg,
        fg=muted,
        anchor="e",
        wraplength=425,
        justify="right",
    )
    status_lbl.pack(fill="x", pady=(10, 4))

    pbar = ttk.Progressbar(body_card, mode="determinate", maximum=100)
    pbar.pack(fill="x", pady=(0, 2))

    cancel_event = threading.Event()
    downloading = {"active": False}

    btns = tk.Frame(dlg, bg=bg_canvas, padx=16, pady=10)
    btns.pack(fill="x", side="bottom")

    def on_close() -> None:
        if downloading["active"]:
            cancel_event.set()
        try:
            dlg.destroy()
        except Exception:
            pass

    dlg.protocol("WM_DELETE_WINDOW", on_close)

    later_btn = tk.Button(
        btns,
        text=_fmt_text("لاحقاً", ui_txt_fn),
        command=on_close,
        bg="#E9EFED",
        fg=nav_bg,
        relief="flat",
        font=(font_ui, 9, "bold"),
        padx=14,
        pady=7,
        cursor="hand2",
    )
    later_btn.pack(side="left")
    _bind_hover(later_btn, "#E9EFED", "#DAE4E0")

    if asset:
        size_mb = (int(asset.get("size") or 0)) / (1024 * 1024)
        btn_label = (
            f"تنزيل وتثبيت التحديث ({size_mb:.1f} MB)"
            if size_mb >= 0.5
            else "تنزيل وتثبيت التحديث"
        )

        def start_download() -> None:
            if downloading["active"]:
                return
            downloading["active"] = True
            action_btn.config(state="disabled", text=_fmt_text("جارٍ التنزيل...", ui_txt_fn))
            later_btn.config(text=_fmt_text("إلغاء التنزيل", ui_txt_fn))
            status_var.set(_fmt_text("جارٍ الاتصال بخادم GitHub لبدء التنزيل...", ui_txt_fn))
            pbar["value"] = 0

            def _dl_worker() -> None:
                dest = Path(tempfile.gettempdir()) / str(asset["name"])
                expected_size = int(asset.get("size") or 0)
                digest_field = str(asset.get("digest") or "").strip().lower()
                expected_sha256 = (
                    digest_field.split("sha256:", 1)[1].strip()
                    if digest_field.startswith("sha256:")
                    else ""
                )
                hasher = hashlib.sha256() if expected_sha256 else None
                try:
                    req = urllib.request.Request(
                        str(asset["browser_download_url"]),
                        headers={"User-Agent": _USER_AGENT},
                    )
                    with urllib.request.urlopen(
                        req, timeout=30, context=_ssl_context()
                    ) as resp:
                        total = expected_size or int(resp.headers.get("Content-Length") or 0)
                        downloaded = 0
                        last_ui = 0.0
                        with open(dest, "wb") as fh:
                            while True:
                                if cancel_event.is_set():
                                    raise InterruptedError("cancelled")
                                chunk = resp.read(65536)
                                if not chunk:
                                    break
                                fh.write(chunk)
                                if hasher:
                                    hasher.update(chunk)
                                downloaded += len(chunk)
                                now = time.monotonic()
                                if now - last_ui >= 0.08 or (total > 0 and downloaded >= total):
                                    last_ui = now
                                    if total > 0:
                                        pct = min(100, int(downloaded * 100 / total))
                                        msg = f"تم تنزيل {downloaded / (1024 * 1024):.1f} من {total / (1024 * 1024):.1f} MB ({pct}%)"
                                    else:
                                        pct = 0
                                        msg = f"تم تنزيل {downloaded / (1024 * 1024):.1f} MB..."
                                    root.after(
                                        0,
                                        lambda p=pct, m=msg: (
                                            pbar.config(value=p),
                                            status_var.set(_fmt_text(m, ui_txt_fn)),
                                        )
                                        if dlg.winfo_exists()
                                        else None,
                                    )

                    # التحقق من سلامة الملف قبل تشغيله
                    actual_size = dest.stat().st_size
                    if expected_size > 0 and actual_size != expected_size:
                        raise RuntimeError("حجم الملف المنزّل غير مطابق؛ يُرجى المحاولة مجدداً.")
                    with open(dest, "rb") as chk:
                        if chk.read(2) != b"MZ":
                            raise RuntimeError("الملف المنزّل ليس ملف تثبيت ويندوز صالحاً.")
                    if hasher and hasher.hexdigest().lower() != expected_sha256:
                        raise RuntimeError("فشل التحقق من بصمة الملف (SHA-256).")

                    def _launch() -> None:
                        if dlg.winfo_exists():
                            status_var.set(
                                _fmt_text("اكتمل التنزيل؛ جارٍ تشغيل المثبّت وإغلاق البرنامج...", ui_txt_fn)
                            )
                        try:
                            subprocess.Popen([str(dest), "/CLOSEAPPLICATIONS"])
                        except Exception as launch_err:
                            downloading["active"] = False
                            messagebox.showerror(
                                "خطأ",
                                _fmt_text(f"تعذر تشغيل ملف التثبيت:\n{launch_err}", ui_txt_fn),
                                parent=dlg if dlg.winfo_exists() else root,
                            )
                            return
                        root.after(400, root.destroy)

                    root.after(0, _launch)

                except InterruptedError:
                    try:
                        if dest.exists():
                            dest.unlink()
                    except Exception:
                        pass
                except Exception as exc:
                    try:
                        if dest.exists():
                            dest.unlink()
                    except Exception:
                        pass
                    err_txt = str(exc) or "تعذر تنزيل التحديث."

                    def _on_err() -> None:
                        downloading["active"] = False
                        if dlg.winfo_exists():
                            action_btn.config(
                                state="normal", text=_fmt_text("إعادة المحاولة", ui_txt_fn)
                            )
                            later_btn.config(text=_fmt_text("لاحقاً", ui_txt_fn))
                            status_var.set(_fmt_text(err_txt, ui_txt_fn))

                    root.after(0, _on_err)

            threading.Thread(target=_dl_worker, daemon=True).start()

        action_btn = tk.Button(
            btns,
            text=_fmt_text(btn_label, ui_txt_fn),
            command=start_download,
            bg=nav_active,
            fg="#FFFFFF",
            activebackground=nav_bg,
            activeforeground="#FFFFFF",
            relief="flat",
            font=(font_ui, 9, "bold"),
            padx=16,
            pady=7,
            cursor="hand2",
        )
        action_btn.pack(side="right")
        _bind_hover(action_btn, nav_active, nav_bg)
    else:
        url_to_open = release.get("html_url") or f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases"
        action_btn = tk.Button(
            btns,
            text=_fmt_text("فتح صفحة الإصدار", ui_txt_fn),
            command=lambda: (webbrowser.open(url_to_open), on_close()),
            bg=gold,
            fg="#FFFFFF",
            activebackground=gold_hover,
            activeforeground="#FFFFFF",
            relief="flat",
            font=(font_ui, 9, "bold"),
            padx=16,
            pady=7,
            cursor="hand2",
        )
        action_btn.pack(side="right")
        _bind_hover(action_btn, gold, gold_hover)


def check_for_updates_async(app, ui_txt_fn=None, silent: bool = True) -> None:
    if not _is_configured():
        if not silent:
            messagebox.showinfo(
                "إعداد التحديثات",
                _fmt_text(
                    "يرجى تعيين GITHUB_OWNER و GITHUB_REPO داخل ملف app_updater.py أولاً.",
                    ui_txt_fn,
                ),
                parent=app.root,
            )
        return

    if getattr(app, "_update_checking", False):
        return
    app._update_checking = True

    def _worker() -> None:
        try:
            release = fetch_latest_release()
            remote_ver = release.get("version") or release.get("tag")
            if _is_newer_version(remote_ver, CURRENT_VERSION):
                app.root.after(0, lambda: _show_update_dialog(app, release, ui_txt_fn))
            elif not silent:
                app.root.after(
                    0,
                    lambda: messagebox.showinfo(
                        "التحديثات",
                        _fmt_text(
                            f"البرنامج محدّث بالفعل على آخر إصدار ({CURRENT_VERSION}).",
                            ui_txt_fn,
                        ),
                        parent=app.root,
                    ),
                )
        except urllib.error.HTTPError as err:
            if not silent:
                if err.code == 404:
                    msg = "لم يُعثر على إصدار منشور في المستودع (تأكد من أن المستودع عام وأنك نشرت Release)."
                elif err.code == 403:
                    msg = "تم تجاوز حد طلبات GitHub مؤقتاً؛ حاول لاحقاً."
                else:
                    msg = f"تعذر الوصول إلى GitHub (رمز HTTP {err.code})."
                app.root.after(
                    0,
                    lambda m=msg: messagebox.showwarning(
                        "التحقق من التحديثات", _fmt_text(m, ui_txt_fn), parent=app.root
                    ),
                )
        except Exception as err:
            if not silent:
                msg = f"تعذر التحقق من التحديثات حالياً؛ تحقق من اتصال الإنترنت.\n{err}"
                app.root.after(
                    0,
                    lambda m=msg: messagebox.showwarning(
                        "التحقق من التحديثات", _fmt_text(m, ui_txt_fn), parent=app.root
                    ),
                )
        finally:
            app._update_checking = False

    threading.Thread(target=_worker, daemon=True).start()


def attach_updater_ui(app, ui_txt_fn=None) -> None:
    """إضافة زر فحص التحديثات في الشريط الجانبي وجدولة فحص تلقائي صامت عند التشغيل."""
    nav_buttons = getattr(app, "nav_buttons", None)
    if nav_buttons and not hasattr(app, "_update_check_btn"):
        sidebar = nav_buttons[0].master
        font_ui = getattr(app, "font_ui", "Segoe UI")
        btn = tk.Button(
            sidebar,
            text=_fmt_text(f"التحقق من التحديثات (v{CURRENT_VERSION})", ui_txt_fn),
            command=lambda: check_for_updates_async(app, ui_txt_fn, silent=False),
            bg="#163930",
            fg="#E5CFA9",
            activebackground="#1D5E4C",
            activeforeground="#FFFFFF",
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground="#245447",
            font=(font_ui, 8, "bold"),
            pady=6,
            cursor="hand2",
        )
        btn.pack(side="bottom", fill="x", padx=12, pady=(0, 8))
        _bind_hover(btn, "#163930", "#1D5E4C")
        app._update_check_btn = btn

    # فحص صامت تلقائي بعد فتح الواجهة بـ 2.5 ثانية
    app.root.after(2500, lambda: check_for_updates_async(app, ui_txt_fn, silent=True))
