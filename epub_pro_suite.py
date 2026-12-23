# -*- coding: utf-8 -*-
r"""
ArabicBookStudio V55 — Global Publishing Suite & Pro EPUB3 Simulator
Includes:
1. Metadata Dialog & OPF Injector
2. Built-in EPUB3 Validator (EPUBCheck-compatible)
3. Review Points Report Dialog
4. Pro Arabic EPUB3 Simulator (RTL, Pop-up Footnotes, TOC, Dark/Sepia/Light, Font Size)
"""
from __future__ import annotations

import html
import http.server
import json
import os
import re
import shutil
import socketserver
import subprocess
import tempfile
import threading
import webbrowser
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any


# ------------------------------------------------------------------------------
# 1) نافذة بيانات الكتاب (Metadata Dialog) وحقنها في OPF
# ------------------------------------------------------------------------------
def ask_metadata_dialog(parent, default_title: str = "") -> dict[str, str] | None:
    import tkinter as tk

    result: dict[str, str] | None = None
    dlg = tk.Toplevel(parent)
    dlg.title("بيانات الكتاب للنشر العالمي (Metadata)")
    dlg.geometry("460x390")
    dlg.resizable(False, False)
    dlg.configure(bg="#f8f6f0")
    dlg.transient(parent)
    dlg.grab_set()

    tk.Label(
        dlg,
        text="بيانات الكتاب (Metadata) للمنصات العالمية",
        bg="#1b4332",
        fg="white",
        font=("Segoe UI", 11, "bold"),
        pady=10,
    ).pack(fill="x")

    form = tk.Frame(dlg, bg="#f8f6f0", padx=18, pady=12)
    form.pack(fill="both", expand=True)

    fields = [
        ("title", "عنوان الكتاب:", default_title),
        ("author", "اسم المؤلف:", ""),
        ("publisher", "دار النشر:", ""),
        ("isbn", "رقم ISBN (اختياري):", ""),
    ]
    entries: dict[str, tk.Entry] = {}

    for key, label, init_val in fields:
        row = tk.Frame(form, bg="#f8f6f0")
        row.pack(fill="x", pady=4)
        tk.Label(row, text=label, bg="#f8f6f0", fg="#1b4332", font=("Segoe UI", 10, "bold"), anchor="e", width=18).pack(side="right")
        ent = tk.Entry(row, font=("Segoe UI", 10), justify="right", relief="solid", bd=1)
        if init_val:
            ent.insert(0, init_val)
        ent.pack(side="left", fill="x", expand=True, ipady=3)
        entries[key] = ent

    tk.Label(form, text="النبذة التعريفية (اختياري):", bg="#f8f6f0", fg="#1b4332", font=("Segoe UI", 10, "bold"), anchor="e").pack(fill="x", pady=(8, 2))
    desc_txt = tk.Text(form, height=4, font=("Segoe UI", 10), relief="solid", bd=1, wrap="word")
    desc_txt.pack(fill="x")

    btn_row = tk.Frame(dlg, bg="#f8f6f0", pady=10)
    btn_row.pack(fill="x")

    def _on_ok():
        nonlocal result
        result = {
            "title": entries["title"].get().strip() or default_title,
            "author": entries["author"].get().strip(),
            "publisher": entries["publisher"].get().strip(),
            "isbn": entries["isbn"].get().strip(),
            "description": desc_txt.get("1.0", "end").strip(),
        }
        dlg.destroy()

    def _on_cancel():
        dlg.destroy()

    tk.Button(btn_row, text="حفظ ومتابعة التحويل", bg="#1b4332", fg="white", font=("Segoe UI", 10, "bold"), relief="flat", padx=16, pady=6, cursor="hand2", command=_on_ok).pack(side="right", padx=18)
    tk.Button(btn_row, text="إلغاء", bg="#cccccc", fg="#222222", font=("Segoe UI", 10), relief="flat", padx=14, pady=6, cursor="hand2", command=_on_cancel).pack(side="left", padx=18)

    dlg.wait_window()
    return result


def inject_metadata_into_epub(epub_path: str | Path, meta: dict[str, str]) -> None:
    if not meta:
        return
    epub_p = Path(epub_path)
    if not epub_p.exists():
        return

    tmp_p = epub_p.with_suffix(".meta_tmp.epub")
    with zipfile.ZipFile(epub_p, "r") as zin:
        opf_name = next((n for n in zin.namelist() if n.lower().endswith(".opf")), None)
        if not opf_name:
            return
        opf_text = zin.read(opf_name).decode("utf-8", errors="replace")

        def _upsert_dc(xml_str: str, tag: str, val: str) -> str:
            if not val:
                return xml_str
            esc = html.escape(val)
            pat = re.compile(rf"<dc:{tag}[^>]*>.*?</dc:{tag}>", re.DOTALL | re.IGNORECASE)
            if pat.search(xml_str):
                return pat.sub(f"<dc:{tag}>{esc}</dc:{tag}>", xml_str, count=1)
            return xml_str.replace("</metadata>", f"    <dc:{tag}>{esc}</dc:{tag}>\n  </metadata>", 1)

        opf_text = _upsert_dc(opf_text, "title", meta.get("title", ""))
        opf_text = _upsert_dc(opf_text, "creator", meta.get("author", ""))
        opf_text = _upsert_dc(opf_text, "publisher", meta.get("publisher", ""))
        opf_text = _upsert_dc(opf_text, "description", meta.get("description", ""))
        if meta.get("isbn"):
            isbn_esc = html.escape(meta["isbn"])
            if "isbn" not in opf_text.lower():
                opf_text = opf_text.replace("</metadata>", f'    <dc:identifier id="isbn">urn:isbn:{isbn_esc}</dc:identifier>\n  </metadata>', 1)

        with zipfile.ZipFile(tmp_p, "w") as zout:
            # mimetype must remain first & uncompressed per EPUB3 spec
            if "mimetype" in zin.namelist():
                zout.writestr("mimetype", zin.read("mimetype"), compress_type=zipfile.ZIP_STORED)
            for item in zin.infolist():
                if item.filename == "mimetype":
                    continue
                if item.filename == opf_name:
                    zout.writestr(item.filename, opf_text.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
                else:
                    zout.writestr(item, zin.read(item.filename))

    tmp_p.replace(epub_p)


# ------------------------------------------------------------------------------
# 2) فحص EPUBCheck تلقائي (Built-in EPUB3 Validator + External EPUBCheck if installed)
# ------------------------------------------------------------------------------
def validate_epub3(epub_path: str | Path) -> tuple[bool, dict[str, Any], list[str]]:
    epub_p = Path(epub_path)
    issues: list[str] = []
    stats = {"xhtml_files": 0, "has_nav": False, "has_rtl": False, "external_epubcheck": False}

    if not epub_p.exists():
        return False, stats, ["الملف غير موجود."]

    try:
        with zipfile.ZipFile(epub_p, "r") as zf:
            names = zf.namelist()
            if not names or names[0] != "mimetype":
                issues.append("ملف mimetype ليس أول عنصر في الحزمة.")
            else:
                info = zf.getinfo("mimetype")
                if info.compress_type != zipfile.ZIP_STORED:
                    issues.append("ملف mimetype مضغوط (يجب أن يكون غير مضغوط STORED).")
                if zf.read("mimetype").decode("ascii", errors="ignore").strip() != "application/epub+zip":
                    issues.append("محتوى ملف mimetype غير مطابق للمعيار.")

            if "META-INF/container.xml" not in names:
                issues.append("ملف META-INF/container.xml مفقود.")
            else:
                try:
                    croot = ET.fromstring(zf.read("META-INF/container.xml"))
                    rf = next((el.attrib.get("full-path") for el in croot.iter() if el.tag.endswith("rootfile")), None)
                    if not rf or rf not in names:
                        issues.append("ملف OPF المشار إليه في container.xml مفقود.")
                    else:
                        opf_raw = zf.read(rf).decode("utf-8", errors="replace")
                        if 'page-progression-direction="rtl"' in opf_raw:
                            stats["has_rtl"] = True
                        opf_root = ET.fromstring(opf_raw.encode("utf-8"))
                        opf_dir = str(Path(rf).parent).replace("\\", "/")
                        if opf_dir == ".":
                            opf_dir = ""
                        for item in opf_root.iter():
                            if item.tag.endswith("item"):
                                href = item.attrib.get("href", "")
                                props = item.attrib.get("properties", "")
                                if "nav" in props:
                                    stats["has_nav"] = True
                                full_href = f"{opf_dir}/{href}".lstrip("/")
                                if href and full_href not in names:
                                    issues.append(f"ملف مفقود من الحزمة: {full_href}")
                except Exception as e:
                    issues.append(f"خطأ في قراءة container.xml أو OPF: {e}")

            for n in names:
                if n.lower().endswith((".xhtml", ".html")):
                    stats["xhtml_files"] += 1
                    try:
                        ET.fromstring(zf.read(n))
                    except Exception as e:
                        issues.append(f"خطأ XML في {n}: {e}")

            if not stats["has_nav"]:
                issues.append("ملف الفهرس القياسي (nav) غير معرّف في OPF.")
    except Exception as e:
        issues.append(f"تعذّر فتح ملف EPUB كأرشيف صالح: {e}")

    # Optional: Run system epubcheck if available
    epubcheck_bin = shutil.which("epubcheck")
    if epubcheck_bin:
        try:
            proc = subprocess.run([epubcheck_bin, str(epub_p)], capture_output=True, text=True, timeout=45)
            stats["external_epubcheck"] = True
            if proc.returncode != 0:
                for ln in (proc.stderr + "\n" + proc.stdout).splitlines():
                    if "ERROR" in ln or "FATAL" in ln:
                        issues.append(ln.strip())
        except Exception:
            pass

    return (len(issues) == 0), stats, issues


# ------------------------------------------------------------------------------
# 3) نافذة تقرير «نقاط المراجعة» بعد التحويل
# ------------------------------------------------------------------------------
def show_review_report_dialog(
    parent,
    epub_path: str | Path,
    audit_stats: dict[str, Any] | None = None,
    validation_result: tuple[bool, dict[str, Any], list[str]] | None = None,
) -> None:
    import tkinter as tk

    is_valid, vstats, issues = validation_result or validate_epub3(epub_path)
    audit = audit_stats or {}

    dlg = tk.Toplevel(parent)
    dlg.title("تقرير نقاط المراجعة وفحص EPUBCheck")
    dlg.geometry("540x430")
    dlg.configure(bg="#f8f6f0")
    dlg.transient(parent)

    badge_bg = "#1b4332" if is_valid else "#9b2226"
    badge_txt = "صالح للنشر العالمي ✅ (اجتاز فحص EPUB3)" if is_valid else "يحتاج مراجعة تقنية ⚠️ (توجد ملاحظات)"
    tk.Label(dlg, text=badge_txt, bg=badge_bg, fg="white", font=("Segoe UI", 12, "bold"), pady=12).pack(fill="x")

    body = tk.Frame(dlg, bg="#f8f6f0", padx=16, pady=12)
    body.pack(fill="both", expand=True)

    lines = [
        f"الملف: {Path(epub_path).name}",
        f"ملفات المحتوى (XHTML): {vstats.get('xhtml_files', 0)}  |  اتجاه عربي RTL: {'نعم' if vstats.get('has_rtl') else 'افتراضي'}",
    ]
    if audit:
        lines.append(
            f"التنسيق الذكي -> عناوين: {audit.get('headings', 0)}  |  أبيات شعرية: {audit.get('poetry', 0)}  |  مقاطع معتمدة 100%: {audit.get('verified_batches', 0)}"
        )
        fb = audit.get("fallback_points") or []
        if fb:
            lines.append(f"\n⚠️ نقاط المراجعة المقترحة ({len(fb)} مقطع تم حفظه بالأصل لحماية النص):")
            for pt in fb[:8]:
                lines.append(f"  • {pt}")
        else:
            lines.append("\n✅ ممتاز: لم يتم رصد أي مقاطع تحتاج مراجعة يدوية.")

    if issues:
        lines.append("\n⚠️ ملاحظات فحص EPUBCheck:")
        for iss in issues[:8]:
            lines.append(f"  • {iss}")

    txt = tk.Text(body, font=("Segoe UI", 10), bg="white", relief="solid", bd=1, wrap="word", height=13)
    txt.insert("1.0", "\n".join(lines))
    txt.tag_configure("rtl", justify="right")
    txt.tag_add("rtl", "1.0", "end")
    txt.configure(state="disabled")
    txt.pack(fill="both", expand=True)

    btns = tk.Frame(dlg, bg="#f8f6f0", pady=10)
    btns.pack(fill="x")

    tk.Button(
        btns,
        text="فتح في محاكي EPUB المطوّر",
        bg="#1b4332",
        fg="white",
        font=("Segoe UI", 10, "bold"),
        relief="flat",
        padx=14,
        pady=6,
        cursor="hand2",
        command=lambda: launch_pro_epub_simulator(epub_path),
    ).pack(side="right", padx=16)

    tk.Button(
        btns,
        text="إغلاق",
        bg="#cccccc",
        fg="#222222",
        font=("Segoe UI", 10),
        relief="flat",
        padx=14,
        pady=6,
        cursor="hand2",
        command=dlg.destroy,
    ).pack(side="left", padx=16)


# ------------------------------------------------------------------------------
# 4) محاكي EPUB المطوّر (بديل Thorium — يدعم العربية RTL، Pop-up، فهرس، ليلي، حجم الخط)
# ------------------------------------------------------------------------------
_SIM_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8"/>
<title>محاكي القارئ الإلكتروني — ArabicBookStudio</title>
<style>
  :root { --bg: #e9e6de; --screen-bg: #faf8f2; --fg: #1f1f1f; --bar: #1b4332; --border: #d5d0c3; --accent: #1b4332; --bezel: #22252a; }
  body.dark { --bg: #111317; --screen-bg: #1b1e24; --fg: #e6e6e6; --bar: #0f291e; --border: #333945; --accent: #52b788; --bezel: #0a0b0d; }
  body.sepia { --bg: #dfd6c3; --screen-bg: #f4ecd8; --fg: #3b2f1e; --bar: #5c4033; --border: #d6c8aa; --accent: #7f4f24; --bezel: #362820; }
  * { box-sizing: border-box; }
  html, body { height: 100%; overflow: hidden; }
  body { margin: 0; font-family: "Amiri", "Traditional Arabic", "Segoe UI", Tahoma, sans-serif; background: var(--bg); color: var(--fg); transition: background 0.2s, color 0.2s; display: flex; flex-direction: column; }
  header { flex-shrink: 0; z-index: 60; background: var(--bar); color: #fff; padding: 9px 16px; display: flex; align-items: center; justify-content: space-between; gap: 10px; box-shadow: 0 2px 8px rgba(0,0,0,0.22); flex-wrap: wrap; }
  .brand { font-weight: bold; font-size: 15px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 280px; }
  .controls { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
  .controls .sep { width: 1px; height: 20px; background: rgba(255,255,255,0.28); margin: 0 4px; }
  .controls button { background: rgba(255,255,255,0.14); color: #fff; border: 1px solid rgba(255,255,255,0.25); padding: 5px 10px; border-radius: 6px; cursor: pointer; font-family: "Segoe UI", sans-serif; font-size: 12.5px; }
  .controls button:hover { background: rgba(255,255,255,0.28); }
  .controls button.active-dev { background: #d4a373; color: #1b2a1f; font-weight: bold; border-color: #d4a373; }

  .layout { flex: 1; display: flex; min-height: 0; overflow: hidden; }

  /* Right-side TOC Sidebar outside the device frame (top to bottom) */
  #tocDrawer { width: 275px; flex-shrink: 0; background: var(--screen-bg); border-left: 1px solid var(--border); padding: 14px 12px; overflow-y: auto; display: flex; flex-direction: column; }
  #tocDrawer.hidden { display: none; }
  #tocDrawer h3 { margin: 0 0 10px; font-size: 15px; color: var(--accent); border-bottom: 1px solid var(--border); padding-bottom: 7px; font-family: "Segoe UI", sans-serif; }
  #tocList { display: flex; flex-direction: column; gap: 2px; }
  #tocList a { display: block; padding: 7px 10px; color: var(--fg); text-decoration: none; border-radius: 6px; font-size: 14px; line-height: 1.5; font-family: "Segoe UI", sans-serif; }
  #tocList a:hover, #tocList a.active { background: rgba(27,67,50,0.13); color: var(--accent); font-weight: bold; }

  main { flex: 1; padding: 18px 16px; display: flex; justify-content: center; align-items: center; overflow: hidden; }

  /* Device Frame Container */
  .device-shell { background: var(--bezel); border-radius: 28px; padding: 16px 16px 20px; box-shadow: 0 18px 45px rgba(0,0,0,0.32), inset 0 0 0 2px rgba(255,255,255,0.08); transition: width 0.25s ease, border-radius 0.25s ease; display: flex; flex-direction: column; align-items: center; max-height: 92vh; }
  .device-shell.ereader { width: 620px; height: 84vh; border-radius: 22px; padding: 18px 20px 24px; }
  .device-shell.tablet  { width: 800px; height: 86vh; border-radius: 26px; padding: 16px 18px 20px; }
  .device-shell.phone   { width: 390px; height: 82vh; border-radius: 36px; padding: 14px 12px 18px; }

  .device-top-bar { width: 100%; flex-shrink: 0; display: flex; justify-content: center; align-items: center; margin-bottom: 10px; }
  .device-speaker { width: 58px; height: 5px; background: rgba(255,255,255,0.18); border-radius: 4px; }
  .device-shell.ereader .device-speaker { width: 90px; height: 3px; opacity: 0.35; }

  /* Paginated Reader Screen — NO vertical scrollbar */
  #readerScreen { width: 100%; flex: 1; min-height: 0; background: var(--screen-bg); border-radius: 10px; overflow: hidden; padding: 26px 30px; font-size: 21px; line-height: 1.95; text-align: justify; border: 1px solid rgba(0,0,0,0.15); display: flex; }
  .device-shell.phone #readerScreen { padding: 16px 16px; font-size: 18px; border-radius: 22px; }
  .device-shell.ereader #readerScreen { box-shadow: inset 0 0 18px rgba(0,0,0,0.05); }

  #pageViewport { width: 100%; height: 100%; overflow: hidden; position: relative; }
  #chapterContent { height: 100%; column-fill: auto; column-gap: 40px; transition: transform 0.22s ease; will-change: transform; }
  #chapterContent h1, #chapterContent h2, #chapterContent h3 { color: var(--accent); text-align: center; margin: 0.8em 0 0.45em; break-after: avoid; }
  #chapterContent p { margin: 0 0 0.7em; padding-inline: 2px; box-sizing: border-box; }
  #chapterContent a[href^="#"] { color: var(--accent); text-decoration: none; font-weight: bold; padding: 0 2px; }
  #chapterContent table { width: 94%; margin: 0.8em auto; border-collapse: collapse; break-inside: avoid; }
  #chapterContent td { padding: 4px 8px; }

  .device-bottom-bar { width: 100%; flex-shrink: 0; display: flex; justify-content: space-between; align-items: center; margin-top: 12px; padding: 0 6px; color: #ddd; font-family: "Segoe UI", sans-serif; font-size: 13px; }
  .device-bottom-bar button { background: rgba(255,255,255,0.14); color: #fff; border: none; padding: 6px 14px; border-radius: 8px; cursor: pointer; font-size: 13px; }
  .device-bottom-bar button:hover { background: rgba(255,255,255,0.26); }
  .device-label { font-size: 12px; opacity: 0.8; }

  #fnOverlay { display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.38); z-index: 100; align-items: flex-end; justify-content: center; padding: 24px; }
  #fnOverlay.open { display: flex; }
  #fnCard { width: 100%; max-width: 680px; background: var(--screen-bg); color: var(--fg); border: 2px solid var(--accent); border-radius: 12px; padding: 16px 20px; box-shadow: 0 10px 30px rgba(0,0,0,0.35); font-size: 18px; line-height: 1.8; }
  #fnCardTop { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; border-bottom: 1px solid var(--border); padding-bottom: 6px; font-weight: bold; color: var(--accent); }
  #fnClose { background: #c1121f; color: #fff; border: none; border-radius: 5px; padding: 3px 10px; cursor: pointer; font-size: 13px; }

  /* V69.14-B Simulator Accreditation, Pop-up & Nested TOC */
  .v6914-qa-btn { border-radius:6px; padding:4px 10px; font-size:12.5px; font-weight:700; cursor:pointer; border:1px solid transparent; margin-right:6px; font-family:inherit; }
  .v6914-qa-pass { background:#e6f4ea; color:#123d30; border-color:#8ec5a3; }
  .v6914-qa-warn { background:#fff3cd; color:#7c4a03; border-color:#e5c068; }
  .v6914-qa-fail { background:#fdecea; color:#8b1d1d; border-color:#e59895; }
  #tocList a.v6914-lvl-2 { padding-right:22px; font-size:13.5px; opacity:0.93; }
  #tocList a.v6914-lvl-3 { padding-right:36px; font-size:13px; opacity:0.86; }
  .v6914-toc-bad { display:inline-block; background:#fdecea; color:#8b1d1d; border:1px solid #f1b0ad; border-radius:999px; padding:0 6px; font-size:11px; margin-right:5px; }
  .v6914-pulse { background:rgba(197,160,89,0.34) !important; border-radius:4px; transition:background 0.8s ease; }
  .v6914-ovl { position:fixed; inset:0; background:rgba(12,24,18,0.68); z-index:99999; display:none; align-items:center; justify-content:center; padding:16px; }
  .v6914-ovl.open { display:flex; }
  .v6914-card { width:620px; max-width:94vw; max-height:84vh; background:var(--screen-bg, #fff); color:var(--fg, #1f2421); border:1px solid var(--border, #d8d2c5); border-radius:12px; box-shadow:0 14px 40px rgba(0,0,0,.38); display:flex; flex-direction:column; overflow:hidden; direction:rtl; text-align:right; }
  .v6914-card-h { display:flex; align-items:center; justify-content:space-between; background:#123d30; color:#fff; padding:10px 16px; font-weight:700; font-size:14.5px; }
  .v6914-card-b { padding:14px 18px; overflow-y:auto; line-height:1.85; font-size:15px; }
  .v6914-card-b p { margin:0 0 0.65em 0; text-indent:0; }
  .v6914-card-b a.fn-back { display:none; }
  .v6914-card-f { padding:10px 16px; border-top:1px solid var(--border, #e5e0d5); display:flex; justify-content:flex-end; gap:8px; }
  .v6914-btn { background:#123d30; color:#fff; border:none; border-radius:6px; padding:6px 14px; font-size:13px; cursor:pointer; font-family:inherit; }
  .v6914-btn:hover { background:#1b5a47; }
  .v6914-qa-list { list-style:none; padding:0; margin:10px 0; }
  .v6914-qa-list li { padding:7px 10px; border:1px solid var(--border, #e0dad0); border-radius:6px; margin-bottom:6px; display:flex; justify-content:space-between; align-items:center; font-size:13.5px; }
  .v6914-ok-tag { color:#14532d; background:#e6f4ea; padding:2px 8px; border-radius:999px; font-weight:700; font-size:12px; }
  .v6914-err-tag { color:#8b1d1d; background:#fdecea; padding:2px 8px; border-radius:999px; font-weight:700; font-size:12px; }
  .v6914-stat-row { display:flex; flex-wrap:wrap; gap:8px; margin:8px 0 12px; }
  .v6914-stat-pill { background:rgba(18,61,48,0.08); border:1px solid var(--border, #d8d2c5); border-radius:8px; padding:5px 10px; font-size:12.5px; }

</style>
</head>
<body>
<header>
  <div class="brand" id="bookTitle">محاكي القارئ الإلكتروني</div>
  <div class="controls">
    <button id="btn-ereader" class="active-dev" onclick="setDevice('ereader')">قارئ إلكتروني</button>
    <button id="btn-tablet" onclick="setDevice('tablet')">تابلت</button>
    <button id="btn-phone" onclick="setDevice('phone')">هاتف</button>
    <span class="sep"></span>
    <button onclick="toggleToc()">الفهرس</button>
    <button onclick="changeFont(2)">A+</button>
    <button onclick="changeFont(-2)">A-</button>
    <button onclick="setTheme('')">نهاري</button>
    <button onclick="setTheme('sepia')">دافئ</button>
    <button onclick="setTheme('dark')">ليلي</button>
  </div>
</header>
<div class="layout">
  <aside id="tocDrawer">
    <h3>فهرس الموضوعات</h3>
    <div id="tocList"></div>
  </aside>
  <main>
    <div id="deviceShell" class="device-shell ereader">
      <div class="device-top-bar"><div class="device-speaker"></div></div>
      <article id="readerScreen">
        <div id="pageViewport">
          <div id="chapterContent">جاري تحميل الكتاب...</div>
        </div>
      </article>
      <div class="device-bottom-bar">
        <button onclick="prevPage()">السابق &rarr;</button>
        <span id="chapIndicator" class="device-label"></span>
        <button onclick="nextPage()">&larr; التالي</button>
      </div>
    </div>
  </main>
</div>
<div id="fnOverlay" onclick="if(event.target===this) closeFn()">
  <div id="fnCard">
    <div id="fnCardTop"><span>الهامش</span><button id="fnClose" onclick="closeFn()">إغلاق</button></div>
    <div id="fnBody"></div>
  </div>
</div>
<script>
const BOOK = __BOOK_JSON__;
let curIdx = 0;
let curPage = 0;
let totalPages = 1;
let fontSize = 21;
const COL_GAP = 40;

document.getElementById("bookTitle").textContent = BOOK.title || "محاكي القارئ الإلكتروني";

function setDevice(mode) {
  const shell = document.getElementById("deviceShell");
  shell.className = "device-shell " + mode;
  ["ereader", "tablet", "phone"].forEach(m => {
    const b = document.getElementById("btn-" + m);
    if (b) b.classList.toggle("active-dev", m === mode);
  });
  setTimeout(() => paginate(false), 260);
}

function renderToc() {
  const box = document.getElementById("tocList");
  box.innerHTML = "";
  const items = BOOK.toc.length ? BOOK.toc : BOOK.chapters.map((c, i) => ({title: c.title || ("القسم " + (i+1)), file: c.file, anchor: ""}));
  items.forEach((it) => {
    const a = document.createElement("a");
    a.href = "#";
    a.textContent = it.title;
    a.dataset.file = it.file || "";
    a.onclick = (e) => {
      e.preventDefault();
      const idx = BOOK.chapters.findIndex(c => c.file === it.file || c.file.endsWith("/" + it.file));
      if (idx >= 0) loadChapter(idx, it.anchor, false);
    };
    box.appendChild(a);
  });
}

function highlightToc(chFile) {
  document.querySelectorAll("#tocList a").forEach(a => {
    const f = a.dataset.file || "";
    a.classList.toggle("active", f && (chFile === f || chFile.endsWith("/" + f)));
  });
}

let _exactPageW = 0;

function paginate(goToLast) {
  const vp = document.getElementById("pageViewport");
  const content = document.getElementById("chapterContent");
  const rect = vp.getBoundingClientRect();
  const pageW = Math.floor(rect.width);
  const pageH = Math.floor(rect.height);
  if (!pageW || !pageH) return;
  _exactPageW = pageW;

  content.style.transform = "translateX(0px)";
  content.style.width = pageW + "px";
  content.style.columnWidth = pageW + "px";
  content.style.columnGap = COL_GAP + "px";
  content.style.height = pageH + "px";

  const scrollW = content.scrollWidth;
  totalPages = Math.max(1, Math.round((scrollW + COL_GAP) / (pageW + COL_GAP)));
  if (goToLast) {
    curPage = totalPages - 1;
  } else {
    curPage = Math.max(0, Math.min(curPage, totalPages - 1));
  }
  applyPageOffset();
}

function applyPageOffset() {
  const vp = document.getElementById("pageViewport");
  const content = document.getElementById("chapterContent");
  const pageW = _exactPageW || Math.floor(vp.getBoundingClientRect().width);
  // In RTL multi-column, subsequent columns flow to the left; positive translateX brings them into view
  const shiftX = curPage * (pageW + COL_GAP);
  content.style.transform = "translateX(" + shiftX + "px)";
  document.getElementById("chapIndicator").textContent =
    "القسم " + (curIdx + 1) + " / " + BOOK.chapters.length + "  —  صفحة " + (curPage + 1) + " / " + totalPages;
}

function loadChapter(idx, anchor, goToLast) {
  if (idx < 0 || idx >= BOOK.chapters.length) return;
  curIdx = idx;
  curPage = 0;
  const ch = BOOK.chapters[idx];
  const container = document.getElementById("chapterContent");
  container.innerHTML = ch.html;
  highlightToc(ch.file || "");

  container.querySelectorAll("a[href]").forEach(a => {
    const href = a.getAttribute("href") || "";
    const parts = href.split("#");
    const targetId = parts.length > 1 ? parts[1] : "";
    if (targetId && BOOK.footnotes[targetId]) {
      a.onclick = (e) => { e.preventDefault(); openFn(BOOK.footnotes[targetId]); };
    } else if (parts[0] && parts[0].endsWith(".xhtml")) {
      a.onclick = (e) => {
        e.preventDefault();
        const targetIdx = BOOK.chapters.findIndex(c => c.file.endsWith(parts[0]));
        if (targetIdx >= 0) loadChapter(targetIdx, targetId, false);
      };
    }
  });

  requestAnimationFrame(() => paginate(!!goToLast));
}

function nextPage() {
  if (curPage < totalPages - 1) {
    curPage++;
    applyPageOffset();
  } else if (curIdx < BOOK.chapters.length - 1) {
    loadChapter(curIdx + 1, "", false);
  }
}

function prevPage() {
  if (curPage > 0) {
    curPage--;
    applyPageOffset();
  } else if (curIdx > 0) {
    loadChapter(curIdx - 1, "", true);
  }
}

function openFn(htmlText) { document.getElementById("fnBody").innerHTML = htmlText; document.getElementById("fnOverlay").classList.add("open"); }
function closeFn() { document.getElementById("fnOverlay").classList.remove("open"); }
function toggleToc() { document.getElementById("tocDrawer").classList.toggle("hidden"); setTimeout(() => paginate(false), 60); }
function changeFont(d) { fontSize = Math.max(14, Math.min(36, fontSize + d)); document.getElementById("readerScreen").style.fontSize = fontSize + "px"; setTimeout(() => paginate(false), 40); }
function setTheme(cls) { document.body.className = cls; }

window.addEventListener("resize", () => paginate(false));
window.addEventListener("keydown", (e) => {
  if (e.key === "ArrowLeft") nextPage();
  else if (e.key === "ArrowRight") prevPage();
  else if (e.key === "Escape") closeFn();
});

renderToc();
loadChapter(0, "", false);
</script>

<!-- V69.14-B SIMULATOR UPGRADE -->
<script>
(function() {
  function toHindi(n) {
    return String(n).replace(/\d/g, function(d) { return "٠١٢٣٤٥٦٧٨٩"[Number(d)]; });
  }
  function createModal(id, title) {
    var ov = document.createElement("div");
    ov.id = id;
    ov.className = "v6914-ovl";
    ov.innerHTML =
      '<div class="v6914-card" role="dialog" aria-modal="true">' +
      '  <div class="v6914-card-h"><span class="v6914-mtitle">' + title + '</span>' +
      '    <button type="button" class="v6914-btn" data-close="1" style="padding:3px 10px;background:rgba(255,255,255,0.2);">✕</button></div>' +
      '  <div class="v6914-card-b"></div>' +
      '  <div class="v6914-card-f"><button type="button" class="v6914-btn" data-close="1">إغلاق</button></div>' +
      '</div>';
    document.body.appendChild(ov);
    ov.addEventListener("click", function(ev) {
      if (ev.target === ov || (ev.target && ev.target.getAttribute("data-close") === "1")) {
        ov.classList.remove("open");
      }
    });
    return ov;
  }

  function initV6914Sim() {
    if (typeof BOOK === "undefined" || !BOOK) return;

    var fnModal = createModal("v6914FnModal", "الحاشية / الهامش");
    var fnTitleEl = fnModal.querySelector(".v6914-mtitle");
    var fnBodyEl = fnModal.querySelector(".v6914-card-b");
    var fnFooterBtn = fnModal.querySelector(".v6914-card-f button");
    fnFooterBtn.textContent = "العودة إلى موضع الإحالة";
    var lastRefEl = null;

    function closeFnAndReturn() {
      fnModal.classList.remove("open");
      if (lastRefEl && document.body.contains(lastRefEl)) {
        try { lastRefEl.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" }); } catch (e) {}
        lastRefEl.classList.add("v6914-pulse");
        setTimeout(function() { if (lastRefEl) lastRefEl.classList.remove("v6914-pulse"); }, 1400);
      }
    }
    fnFooterBtn.addEventListener("click", function(ev) { ev.stopPropagation(); closeFnAndReturn(); });
    document.addEventListener("keydown", function(ev) {
      if (ev.key === "Escape") {
        if (fnModal.classList.contains("open")) closeFnAndReturn();
        var qm = document.getElementById("v6914QaModal");
        if (qm) qm.classList.remove("open");
      }
    });

    document.addEventListener("click", function(ev) {
      var a = ev.target && ev.target.closest ? ev.target.closest("a") : null;
      if (!a || a.closest("#tocDrawer") || a.closest(".v6914-ovl")) return;
      var href = a.getAttribute("href") || "";
      var etype = (a.getAttribute("epub:type") || a.getAttribute("role") || a.className || "").toLowerCase();
      var isNoteref = etype.indexOf("noteref") !== -1 || /#fn[_-]?\d+/i.test(href);
      if (!isNoteref) return;
      var frag = href.indexOf("#") !== -1 ? href.split("#")[1] : "";
      if (!frag) return;

      ev.preventDefault();
      ev.stopPropagation();
      lastRefEl = a;
      var lbl = (a.textContent || "").trim() || ("#" + frag);
      var fns = BOOK.footnotes || {};
      var htmlTxt = fns[frag];
      if (!htmlTxt) {
        var domFn = document.getElementById(frag);
        if (domFn) htmlTxt = domFn.innerHTML;
      }
      if (htmlTxt) {
        fnTitleEl.textContent = "حاشية " + lbl;
        fnBodyEl.innerHTML = htmlTxt;
      } else {
        fnTitleEl.textContent = "تنبيه: رابط حاشية مكسور (" + lbl + ")";
        fnBodyEl.innerHTML = '<p style="color:#8b1d1d;font-weight:700;">لم يُعثر على نص الحاشية بالمعرّف <code>#' + frag + '</code> داخل ملف EPUB. راجع الرابط في محرر EPUB.</p>';
      }
      fnModal.classList.add("open");
    }, true);

    var qaModal = createModal("v6914QaModal", "تقرير اعتماد حزمة EPUB3 (بديل Thorium)");
    var qaBody = qaModal.querySelector(".v6914-card-b");
    var qa = BOOK.qa || null;
    if (qa) {
      var tocBtn = document.querySelector("button[onclick*='toggleToc']");
      var qaBtn = document.createElement("button");
      qaBtn.type = "button";
      var hasWarns = (qa.warnings || []).length > 0;
      qaBtn.className = "v6914-qa-btn " + (!qa.passed ? "v6914-qa-fail" : (hasWarns ? "v6914-qa-warn" : "v6914-qa-pass"));
      qaBtn.textContent = !qa.passed
        ? ("اعتماد EPUB3: " + toHindi((qa.errors || []).length) + " أخطاء ✕")
        : (hasWarns ? ("اعتماد EPUB3: سليم مع " + toHindi(qa.warnings.length) + " تنبيه") : "اعتماد EPUB3: جاهز 100% ✓");

      qaBtn.addEventListener("click", function() {
        var st = qa.stats || {};
        var htmlParts = [];
        htmlParts.push(
          '<div class="v6914-stat-row">' +
          '<span class="v6914-stat-pill">الأقسام: <b>' + toHindi(st.chapters || 0) + '</b></span>' +
          '<span class="v6914-stat-pill">عناصر الفهرس: <b>' + toHindi(st.toc_items || 0) + '</b></span>' +
          '<span class="v6914-stat-pill">الهوامش: <b>' + toHindi(st.noterefs || 0) + ' / ' + toHindi(st.footnotes || 0) + '</b></span>' +
          '<span class="v6914-stat-pill">فواصل الصفحات: <b>' + toHindi(st.pagebreaks || 0) + '</b></span>' +
          '</div>'
        );
        htmlParts.push('<ul class="v6914-qa-list">');
        (qa.checks || []).forEach(function(ck) {
          htmlParts.push(
            '<li><span>' + ck.name + '</span>' +
            '<span class="' + (ck.ok ? 'v6914-ok-tag">اجتاز ✓' : 'v6914-err-tag">فشل ✕') + '</span></li>'
          );
        });
        htmlParts.push('</ul>');
        if ((qa.errors || []).length) {
          htmlParts.push('<h4 style="color:#8b1d1d;margin:10px 0 4px;">أخطاء تمنع الاعتماد:</h4><ul>');
          qa.errors.forEach(function(e) { htmlParts.push('<li style="color:#8b1d1d;">' + e + '</li>'); });
          htmlParts.push('</ul>');
        }
        if ((qa.warnings || []).length) {
          htmlParts.push('<h4 style="color:#7c4a03;margin:10px 0 4px;">تنبيهات للمراجعة:</h4><ul>');
          qa.warnings.forEach(function(w) { htmlParts.push('<li style="color:#7c4a03;">' + w + '</li>'); });
          htmlParts.push('</ul>');
        }
        if (qa.passed && !(qa.warnings || []).length) {
          htmlParts.push('<p style="color:#14532d;background:#e6f4ea;padding:10px 12px;border-radius:8px;">الحزمة المصدّرة سليمة بالكامل: البنية، الاتجاه RTL، روابط الفهرس، ونوافذ الهوامش المنبثقة كلها متطابقة وجاهزة للنشر.</p>');
        }
        qaBody.innerHTML = htmlParts.join("");
        qaModal.classList.add("open");
      });

      if (tocBtn && tocBtn.parentNode) {
        tocBtn.parentNode.insertBefore(qaBtn, tocBtn.nextSibling);
      }
    }

    setTimeout(function() {
      var tocLinks = Array.prototype.slice.call(document.querySelectorAll("#tocList a"));
      var items = (BOOK.toc && BOOK.toc.length) ? BOOK.toc : [];
      tocLinks.forEach(function(a, idx) {
        var it = items[idx];
        if (!it) return;
        if (it.level === 2) a.classList.add("v6914-lvl-2");
        if (it.level === 3) a.classList.add("v6914-lvl-3");
        if (it.ok === false && !a.querySelector(".v6914-toc-bad")) {
          var b = document.createElement("span");
          b.className = "v6914-toc-bad";
          b.textContent = "رابط مكسور";
          a.appendChild(b);
        }
        if (it.anchor) {
          a.addEventListener("click", function() {
            var targetAnchor = it.anchor;
            setTimeout(function() {
              var el = document.getElementById(targetAnchor);
              if (!el) return;
              try {
                var vp = el.closest("#viewport, .viewport, #reader, .reader-screen, #content");
                if (vp && vp.clientWidth > 0 && typeof goPage === "function") {
                  var vpRect = vp.getBoundingClientRect();
                  var elRect = el.getBoundingClientRect();
                  var step = Math.floor(vpRect.width);
                  if (step > 0) {
                    var deltaPx = Math.abs(vpRect.right - elRect.right);
                    var pgIdx = Math.floor(deltaPx / step);
                    if (pgIdx >= 0) goPage(pgIdx);
                  }
                } else {
                  el.scrollIntoView({ behavior: "smooth", block: "start" });
                }
              } catch (e) {
                try { el.scrollIntoView({ behavior: "smooth", block: "start" }); } catch (e2) {}
              }
              el.classList.add("v6914-pulse");
              setTimeout(function() { el.classList.remove("v6914-pulse"); }, 1600);
            }, 140);
          });
        }
      });
    }, 180);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initV6914Sim);
  } else {
    initV6914Sim();
  }
})();
</script>

</body>
</html>
"""


def _parse_epub_for_simulator(epub_path: Path) -> dict[str, Any]:
    title = epub_path.stem
    chapters: list[dict[str, str]] = []
    toc: list[dict[str, str]] = []
    footnotes: dict[str, str] = {}

    with zipfile.ZipFile(epub_path, "r") as zf:
        names = zf.namelist()
        opf_name = next((n for n in names if n.lower().endswith(".opf")), None)
        spine_files: list[str] = []
        nav_file: str | None = None

        if opf_name:
            opf_dir = str(Path(opf_name).parent).replace("\\", "/")
            if opf_dir == ".":
                opf_dir = ""
            opf_root = ET.fromstring(zf.read(opf_name))
            id_to_href: dict[str, str] = {}
            for el in opf_root.iter():
                if el.tag.endswith("title") and el.text and el.text.strip():
                    title = el.text.strip()
                elif el.tag.endswith("item"):
                    iid = el.attrib.get("id", "")
                    href = el.attrib.get("href", "")
                    full = f"{opf_dir}/{href}".lstrip("/")
                    id_to_href[iid] = full
                    if "nav" in el.attrib.get("properties", ""):
                        nav_file = full
                elif el.tag.endswith("itemref"):
                    idref = el.attrib.get("idref", "")
                    if idref in id_to_href:
                        spine_files.append(id_to_href[idref])

        if not spine_files:
            spine_files = sorted(n for n in names if n.lower().endswith((".xhtml", ".html")))

        # Extract TOC from nav.xhtml if present
        if nav_file and nav_file in names:
            nav_txt = zf.read(nav_file).decode("utf-8", errors="replace")
            for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', nav_txt, re.DOTALL | re.IGNORECASE):
                href, lbl = m.group(1), re.sub(r"<[^>]+>", "", m.group(2)).strip()
                if lbl:
                    fpart, apart = (href.split("#", 1) + [""])[:2]
                    toc.append({"title": lbl, "file": fpart, "anchor": apart})

        # Extract chapters & footnotes (<aside id="..."> or <li id="...">)
        body_re = re.compile(r"<body[^>]*>(.*?)</body>", re.DOTALL | re.IGNORECASE)
        aside_re = re.compile(r'<(?:aside|li|div|p)[^>]+id="([^"]+)"[^>]*>(.*?)</(?:aside|li|div|p)>', re.DOTALL | re.IGNORECASE)

        for sf in spine_files:
            if sf not in names:
                continue
            raw = zf.read(sf).decode("utf-8", errors="replace")
            bm = body_re.search(raw)
            inner = bm.group(1) if bm else raw
            for fm in aside_re.finditer(inner):
                fid, fhtml = fm.group(1), fm.group(2).strip()
                if fid and fhtml:
                    footnotes[fid] = fhtml
            chapters.append({"file": sf, "title": Path(sf).stem, "html": inner})

    return {"title": title, "chapters": chapters, "toc": toc, "footnotes": footnotes}


def launch_pro_epub_simulator(epub_path: str | Path | None = None, parent=None) -> None:
    if not epub_path:
        import tkinter as tk
        from tkinter import filedialog
        epub_path = filedialog.askopenfilename(
            parent=parent,
            title="اختر ملف EPUB لفتحه في المحاكي الاحترافي",
            filetypes=[("EPUB Books", "*.epub")],
        )
        if not epub_path:
            return

    epub_p = Path(epub_path)
    if not epub_p.exists():
        return

    book_data = _parse_epub_for_simulator(epub_p)
    html_page = _SIM_HTML_TEMPLATE.replace("__BOOK_JSON__", json.dumps(book_data, ensure_ascii=False))

    sim_dir = Path(tempfile.mkdtemp(prefix="abs_sim_"))
    (sim_dir / "index.html").write_text(html_page, encoding="utf-8")

    class _QuietHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(sim_dir), **kwargs)
        def log_message(self, format, *args):
            pass

    httpd = socketserver.TCPServer(("127.0.0.1", 0), _QuietHandler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    url = f"http://127.0.0.1:{port}/index.html"
    # Prefer Edge/Chrome --app mode so it looks like a native desktop reader window
    for browser in (
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    ):
        if browser.exists():
            try:
                subprocess.Popen([str(browser), f"--app={url}"])
                return
            except Exception:
                pass
    webbrowser.open(url)


def inject_transparency_card(epub_path: str | Path, audit_stats: dict[str, Any] | None = None, meta: dict[str, str] | None = None) -> None:
    """Appends an EPUB3-compliant Transparency & Audit Card at the end of the last content XHTML."""
    import datetime
    epub_p = Path(epub_path)
    if not epub_p.exists():
        return
    audit = audit_stats or {}
    fb_cnt = len(audit.get("fallback_points") or [])
    status_lbl = "مُدقّق آلياً بنجاح (نواة V56)" if fb_cnt == 0 else f"مُدقّق آلياً مع {fb_cnt} نقطة محمية بالأصل"
    today = datetime.date.today().isoformat()
    card_html = (
        '\n<section class="abs-transparency-card" dir="rtl" '
        'style="margin-top:2.5em;padding:1em 1.2em;border:1px solid #cbd5c0;border-radius:8px;font-size:0.85em;line-height:1.7;">'
        '<h3 style="margin:0 0 0.5em 0;text-align:center;">بطاقة التوثيق والشفافية</h3>'
        f'<p style="margin:0.2em 0;"><strong>أداة الإخراج:</strong> ArabicBookStudio (V56 — النواة الصارمة)</p>'
        f'<p style="margin:0.2em 0;"><strong>تاريخ التجهيز:</strong> {today}</p>'
        f'<p style="margin:0.2em 0;"><strong>حالة التدقيق:</strong> {html.escape(status_lbl)}</p>'
        f'<p style="margin:0.2em 0;"><strong>إحصاءات الحماية:</strong> رموز وآيات مقفلة: {audit.get("locked_anchors", 0)} | تصحيحات المعجم: {audit.get("glossary_fixes", 0)}</p>'
        '</section>\n'
    )
    tmp_p = epub_p.with_suffix(".card_tmp.epub")
    with zipfile.ZipFile(epub_p, "r") as zin:
        xhtmls = [n for n in zin.namelist() if n.lower().endswith(".xhtml") and "nav" not in n.lower()]
        if not xhtmls:
            return
        target = xhtmls[-1]
        with zipfile.ZipFile(tmp_p, "w") as zout:
            if "mimetype" in zin.namelist():
                zout.writestr("mimetype", zin.read("mimetype"), compress_type=zipfile.ZIP_STORED)
            for item in zin.infolist():
                if item.filename == "mimetype":
                    continue
                raw = zin.read(item.filename)
                if item.filename == target:
                    txt = raw.decode("utf-8", errors="replace")
                    if "abs-transparency-card" not in txt and "</body>" in txt:
                        txt = txt.replace("</body>", card_html + "</body>", 1)
                    zout.writestr(item.filename, txt.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
                else:
                    zout.writestr(item, raw)
    tmp_p.replace(epub_p)


# ------------------------------------------------------------------------------
# 5) واجهة مراجعة الفروق وتصدير التقرير (Diff Review & Export)
# ------------------------------------------------------------------------------
def _word_diff_html(orig: str, new: str) -> tuple[str, str]:
    import difflib
    o_words = orig.split()
    n_words = new.split()
    sm = difflib.SequenceMatcher(None, o_words, n_words, autojunk=False)
    o_out: list[str] = []
    n_out: list[str] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        o_seg = html.escape(" ".join(o_words[i1:i2]))
        n_seg = html.escape(" ".join(n_words[j1:j2]))
        if tag == "equal":
            if o_seg:
                o_out.append(o_seg)
                n_out.append(n_seg)
        elif tag == "delete":
            if o_seg:
                o_out.append(f'<del>{o_seg}</del>')
        elif tag == "insert":
            if n_seg:
                n_out.append(f'<ins>{n_seg}</ins>')
        elif tag == "replace":
            if o_seg:
                o_out.append(f'<del>{o_seg}</del>')
            if n_seg:
                n_out.append(f'<ins>{n_seg}</ins>')
    return " ".join(o_out), " ".join(n_out)


def generate_diff_report_html(
    epub_path: str | Path,
    diff_records: list[dict[str, Any]] | None = None,
    audit_stats: dict[str, Any] | None = None,
) -> Path:
    import datetime
    epub_p = Path(epub_path)
    out_html = epub_p.with_name(epub_p.stem + "_diff_report.html")

    if diff_records is None:
        try:
            import ai_epub_formatter as _aif
            diff_records = list(getattr(_aif, "LAST_DIFF_RECORDS", []))
        except Exception:
            diff_records = []

    audit = audit_stats or {}
    rows_html: list[str] = []
    for rec in diff_records:
        o_hl, n_hl = _word_diff_html(rec.get("orig_text", ""), rec.get("new_text", ""))
        kind = html.escape(rec.get("kind", "text_edit"))
        label = html.escape(rec.get("label", "تعديل"))
        pos = html.escape(str(rec.get("orig_pos", "")))
        otype = html.escape(str(rec.get("orig_type", "")))
        ntype = html.escape(str(rec.get("new_type", "")))
        rows_html.append(f"""
        <div class="diff-card" data-kind="{kind}">
          <div class="diff-meta">
            <span class="badge">الفقرة #{pos}</span>
            <span class="badge type-badge">{label}</span>
            <span class="types">{otype} &larr; {ntype}</span>
          </div>
          <div class="diff-grid">
            <div class="col orig">
              <div class="col-title">النص الأصلي</div>
              <div class="col-body">{o_hl or '<em>(محذوف)</em>'}</div>
            </div>
            <div class="col revised">
              <div class="col-title">النص المنقّح</div>
              <div class="col-body">{n_hl or '<em>(حُذف في التنظيف)</em>'}</div>
            </div>
          </div>
        </div>""")

    empty_msg = '<div class="empty-box">لا توجد فروق نصية أو بنيوية — النص طابق الأصل 100%.</div>'
    body_cards = "\n".join(rows_html) if rows_html else empty_msg
    today = datetime.date.today().isoformat()

    page = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8"/>
<title>تقرير مراجعة الفروق — {html.escape(epub_p.stem)}</title>
<style>
  body {{ margin: 0; font-family: "Segoe UI", Tahoma, "Amiri", sans-serif; background: #f6f4ee; color: #1f1f1f; }}
  header {{ background: #1b4332; color: #fff; padding: 16px 24px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; }}
  header h1 {{ margin: 0; font-size: 20px; }}
  .actions button {{ background: rgba(255,255,255,0.18); color: #fff; border: 1px solid rgba(255,255,255,0.3); padding: 7px 14px; border-radius: 6px; cursor: pointer; font-size: 14px; margin-right: 6px; }}
  .actions button:hover {{ background: rgba(255,255,255,0.3); }}
  .toolbar {{ background: #fff; border-bottom: 1px solid #ddd; padding: 12px 24px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; position: sticky; top: 0; z-index: 20; }}
  .filters button {{ background: #eee; border: none; padding: 6px 14px; border-radius: 20px; cursor: pointer; font-size: 13px; margin-left: 6px; }}
  .filters button.active {{ background: #1b4332; color: #fff; font-weight: bold; }}
  .stats {{ font-size: 14px; color: #444; }}
  main {{ max-width: 1120px; margin: 20px auto; padding: 0 18px 60px; }}
  .diff-card {{ background: #fff; border: 1px solid #dcd7c9; border-radius: 10px; margin-bottom: 16px; overflow: hidden; box-shadow: 0 2px 6px rgba(0,0,0,0.04); }}
  .diff-meta {{ background: #f0ede4; padding: 8px 14px; display: flex; align-items: center; gap: 10px; font-size: 13px; border-bottom: 1px solid #e2ddd0; }}
  .badge {{ background: #1b4332; color: #fff; padding: 2px 9px; border-radius: 12px; font-weight: bold; }}
  .type-badge {{ background: #bc6c25; }}
  .types {{ color: #555; margin-right: auto; font-family: monospace; }}
  .diff-grid {{ display: grid; grid-template-columns: 1fr 1fr; }}
  .col {{ padding: 14px 18px; line-height: 1.95; font-size: 18px; font-family: "Amiri", "Traditional Arabic", "Segoe UI", sans-serif; }}
  .col.orig {{ border-left: 1px solid #e6e2d6; background: #fffcf9; }}
  .col.revised {{ background: #f9fdfb; }}
  .col-title {{ font-family: "Segoe UI", sans-serif; font-size: 12px; font-weight: bold; color: #666; margin-bottom: 6px; }}
  del {{ background: #ffd6d6; color: #8c1d18; text-decoration: line-through; padding: 1px 3px; border-radius: 3px; }}
  ins {{ background: #d4f5dc; color: #14532d; text-decoration: none; padding: 1px 3px; border-radius: 3px; font-weight: bold; }}
  .empty-box {{ background: #fff; padding: 40px; text-align: center; border-radius: 10px; border: 1px solid #dcd7c9; font-size: 18px; color: #1b4332; }}
  @media print {{ .toolbar, .actions {{ display: none; }} .diff-card {{ break-inside: avoid; }} }}
</style>
</head>
<body>
<header>
  <div>
    <h1>تقرير مراجعة الفروق — {html.escape(epub_p.stem)}</h1>
    <div style="font-size:13px;opacity:0.85;margin-top:4px;">تاريخ التقرير: {today} | إجمالي التعديلات المرصودة: {len(diff_records)}</div>
  </div>
  <div class="actions">
    <button onclick="window.print()">طباعة / حفظ PDF</button>
  </div>
</header>
<div class="toolbar">
  <div class="filters">
    <button class="active" onclick="filterDiff('all', this)">الكل ({len(diff_records)})</button>
    <button onclick="filterDiff('text_edit', this)">تعديلات نصية</button>
    <button onclick="filterDiff('type_only', this)">تغيير تصنيف (شعر/عناوين)</button>
    <button onclick="filterDiff('removed', this)">شوائب محذوفة</button>
  </div>
  <div class="stats">
    رموز وآيات مقفلة: <strong>{audit.get('locked_anchors', 0)}</strong> |
    تصحيحات المعجم: <strong>{audit.get('glossary_fixes', 0)}</strong> |
    نقاط محمية بالأصل: <strong>{len(audit.get('fallback_points') or [])}</strong>
  </div>
</div>
<main>
{body_cards}
</main>
<script>
function filterDiff(kind, btn) {{
  document.querySelectorAll('.filters button').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  document.querySelectorAll('.diff-card').forEach(c => {{
    c.style.display = (kind === 'all' || c.dataset.kind === kind) ? '' : 'none';
  }});
}}
</script>
</body>
</html>
"""
    out_html.write_text(page, encoding="utf-8")
    return out_html


def launch_diff_review(
    epub_path: str | Path,
    diff_records: list[dict[str, Any]] | None = None,
    audit_stats: dict[str, Any] | None = None,
) -> None:
    report_html = generate_diff_report_html(epub_path, diff_records=diff_records, audit_stats=audit_stats)
    url = report_html.resolve().as_uri()
    for browser in (
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    ):
        if browser.exists():
            try:
                subprocess.Popen([str(browser), f"--app={url}"])
                return
            except Exception:
                pass
    webbrowser.open(url)


# === V69.14-B: فحص اعتماد حزمة EPUB3 + استخراج كامل للهوامش وتداخل الفهرس ===
def _v69_14_validate_epub_package(epub_path: Path) -> dict:
    import html as _h
    import posixpath as _pp
    import re as _re
    import shutil as _sh
    import subprocess as _sp
    import zipfile as _zf
    import xml.etree.ElementTree as _ET

    p = Path(epub_path)
    errors: list[str] = []
    warnings_l: list[str] = []
    checks: list[dict] = []
    stats = {
        "chapters": 0,
        "toc_items": 0,
        "broken_toc": 0,
        "noterefs": 0,
        "footnotes": 0,
        "broken_noterefs": 0,
        "orphan_footnotes": 0,
        "pagebreaks": 0,
        "images": 0,
    }
    toc_audit: list[dict] = []

    if not p.is_file():
        return {"passed": False, "errors": [f"الملف غير موجود: {p}"], "warnings": [], "checks": [], "stats": stats, "toc_audit": []}

    try:
        with _zf.ZipFile(p, "r") as z:
            names = z.namelist()
            infos = z.infolist()

            mt_ok = False
            if infos and infos[0].filename == "mimetype":
                mt_bytes = z.read("mimetype").strip()
                if mt_bytes == b"application/epub+zip" and infos[0].compress_type == _zf.ZIP_STORED:
                    mt_ok = True
                elif mt_bytes == b"application/epub+zip":
                    warnings_l.append("ملف mimetype مضغوط؛ المعيار يفضّل حفظه دون ضغط (ZIP_STORED).")
                    mt_ok = True
                else:
                    errors.append("محتوى ملف mimetype غير قياسي.")
            else:
                errors.append("ملف mimetype مفقود أو ليس أول عنصر في الحزمة.")
            checks.append({"name": "بنية الحزمة وملف mimetype", "ok": mt_ok})

            opf_path = ""
            if "META-INF/container.xml" in names:
                try:
                    c_root = _ET.fromstring(z.read("META-INF/container.xml"))
                    for el in c_root.iter():
                        if el.tag.endswith("rootfile") and el.attrib.get("full-path"):
                            opf_path = el.attrib["full-path"]
                            break
                except Exception as ex:
                    errors.append(f"تعذّر تحليل META-INF/container.xml: {ex}")
            else:
                errors.append("ملف META-INF/container.xml مفقود.")

            opf_base = _pp.dirname(opf_path) if opf_path else ""
            manifest_by_id: dict[str, str] = {}
            spine_files: list[str] = []
            nav_zip_path = ""
            rtl_ok = False
            opf_ok = False

            if opf_path and opf_path in names:
                try:
                    o_root = _ET.fromstring(z.read(opf_path))
                    opf_ok = True
                    missing_manifest = []
                    for item in o_root.iter():
                        if item.tag.endswith("item"):
                            iid = item.attrib.get("id", "")
                            href = item.attrib.get("href", "")
                            props = item.attrib.get("properties", "")
                            mtype = item.attrib.get("media-type", "")
                            full_h = _pp.normpath(_pp.join(opf_base, href)) if opf_base else _pp.normpath(href)
                            if iid:
                                manifest_by_id[iid] = full_h
                            if full_h not in names:
                                missing_manifest.append(full_h)
                            if "nav" in props.split():
                                nav_zip_path = full_h
                            if mtype.startswith("image/"):
                                stats["images"] += 1
                        elif item.tag.endswith("spine"):
                            rtl_ok = (item.attrib.get("page-progression-direction", "").lower() == "rtl")
                        elif item.tag.endswith("itemref"):
                            idref = item.attrib.get("idref", "")
                            if idref in manifest_by_id:
                                spine_files.append(manifest_by_id[idref])
                    if missing_manifest:
                        errors.append(f"ملفات مفقودة من الحزمة رغم ذكرها في OPF: {', '.join(missing_manifest[:5])}")
                    if not rtl_ok:
                        warnings_l.append("سمة الاتجاه RTL غير مفعّلة على spine.")
                    if not nav_zip_path:
                        errors.append("ملف الفهرس القياسي (nav.xhtml) غير معرّف في OPF.")
                except Exception as ex:
                    errors.append(f"خطأ في تحليل ملف OPF: {ex}")
            else:
                errors.append("ملف content.opf غير موجود داخل الحزمة.")
            checks.append({"name": "ملف OPF واتجاه القراءة العربي (RTL)", "ok": opf_ok and rtl_ok and not any("OPF" in e for e in errors)})

            ids_by_file: dict[str, set[str]] = {}
            xhtml_texts: dict[str, str] = {}
            all_noterefs: list[tuple[str, str, str]] = []
            all_fn_defs: dict[tuple[str, str], bool] = {}
            leaked_markers = 0
            persian_chars = 0
            latin_leaks: list[str] = []
            has_unmatched_file = False

            for nm in names:
                if nm.lower().endswith((".xhtml", ".html", ".htm")):
                    if "unmatched_notes" in nm.lower():
                        has_unmatched_file = True
                    raw_x = z.read(nm).decode("utf-8", errors="replace")
                    xhtml_texts[nm] = raw_x
                    ids_by_file[nm] = set(_re.findall(r'\bid\s*=\s*["\']([^"\']+)["\']', raw_x))
                    try:
                        _ET.fromstring(raw_x.encode("utf-8"))
                    except Exception as xex:
                        errors.append(f"خطأ بنية XHTML في {nm}: {xex}")

                    if nm in spine_files:
                        stats["chapters"] += 1
                    stats["pagebreaks"] += len(_re.findall(r'epub:type\s*=\s*["\'][^"\']*pagebreak', raw_x))
                    if "@@ABS_FN_" in raw_x:
                        leaked_markers += raw_x.count("@@ABS_FN_")

                    m_body = _re.search(r"<body[^>]*>([\s\S]*?)</body>", raw_x, flags=_re.IGNORECASE)
                    if m_body and nm != nav_zip_path:
                        body_src = m_body.group(1)
                        plain = _h.unescape(_re.sub(r"<[^>]+>", " ", body_src))
                        persian_chars += len(_re.findall(r"[\u06cc\u06a9]", plain))
                        lat = [w for w in _re.findall(r"\b[A-Za-z]{3,}\b", plain) if w.lower() not in ("pdf", "epub", "docx", "isbn", "http", "https", "www")]
                        if lat:
                            latin_leaks.extend(lat[:3])

                        for m_a in _re.finditer(r"<a\b([^>]+)>", body_src, flags=_re.IGNORECASE):
                            attrs = m_a.group(1)
                            is_nr = bool(_re.search(r'(?:epub:type\s*=\s*["\'][^"\']*noteref|role\s*=\s*["\']doc-noteref|class\s*=\s*["\'][^"\']*noteref)', attrs, flags=_re.IGNORECASE))
                            if not is_nr:
                                continue
                            m_href = _re.search(r'href\s*=\s*["\']([^"\']+)["\']', attrs, flags=_re.IGNORECASE)
                            if not m_href:
                                stats["broken_noterefs"] += 1
                                errors.append(f"إحالة هامش بلا رابط href في {nm}.")
                                continue
                            href_v = m_href.group(1)
                            if "#" in href_v:
                                f_part, frag = href_v.split("#", 1)
                                tgt_file = _pp.normpath(_pp.join(_pp.dirname(nm), f_part)) if f_part else nm
                                all_noterefs.append((nm, tgt_file, frag))
                            else:
                                stats["broken_noterefs"] += 1
                                errors.append(f"إحالة هامش بدون معرّف (#) في {nm}: {href_v}")

                        for m_fn in _re.finditer(r"<(?:aside|li)\b([^>]+)>", body_src, flags=_re.IGNORECASE):
                            attrs = m_fn.group(1)
                            m_id = _re.search(r'\bid\s*=\s*["\']([^"\']+)["\']', attrs)
                            if not m_id:
                                continue
                            fid = m_id.group(1)
                            is_fn_el = bool(_re.search(r'(?:epub:type\s*=\s*["\'][^"\']*footnote|role\s*=\s*["\']doc-footnote|class\s*=\s*["\'][^"\']*footnote)', attrs, flags=_re.IGNORECASE)) or fid.startswith("fn_")
                            if is_fn_el:
                                all_fn_defs[(nm, fid)] = False

            stats["noterefs"] = len(all_noterefs)
            stats["footnotes"] = len(all_fn_defs)
            for src_f, tgt_f, frag in all_noterefs:
                if (tgt_f, frag) in all_fn_defs:
                    all_fn_defs[(tgt_f, frag)] = True
                elif tgt_f in ids_by_file and frag in ids_by_file[tgt_f]:
                    pass
                else:
                    stats["broken_noterefs"] += 1
                    errors.append(f"رابط هامش مكسور في {src_f}: #{frag} غير موجود في {tgt_f}.")

            for (fn_f, fid), used in all_fn_defs.items():
                if not used:
                    stats["orphan_footnotes"] += 1
                    warnings_l.append(f"حاشية غير مُحال إليها في {fn_f}: #{fid}")

            checks.append({"name": f"تطابق الهوامش وروابط Pop-up ({stats['noterefs']}/{stats['footnotes']})", "ok": stats["broken_noterefs"] == 0})

            toc_ok = True
            if nav_zip_path and nav_zip_path in xhtml_texts:
                nav_base = _pp.dirname(nav_zip_path)
                try:
                    nav_root = _ET.fromstring(xhtml_texts[nav_zip_path].encode("utf-8"))

                    def _walk_ol(ol_el, lvl: int) -> None:
                        for li in ol_el:
                            if not li.tag.endswith("li"):
                                continue
                            a_el = next((c for c in li if c.tag.endswith("a")), None)
                            if a_el is not None:
                                href_v = a_el.attrib.get("href", "")
                                lbl = "".join(a_el.itertext()).strip()
                                f_part, frag = (href_v.split("#", 1) + [""])[:2]
                                tgt_file = _pp.normpath(_pp.join(nav_base, f_part)) if nav_base else _pp.normpath(f_part)
                                file_ok = tgt_file in names
                                anchor_ok = file_ok and (not frag or frag in ids_by_file.get(tgt_file, set()))
                                toc_audit.append({
                                    "title": lbl,
                                    "file": _pp.basename(tgt_file),
                                    "full_file": tgt_file,
                                    "anchor": frag,
                                    "level": min(3, max(1, lvl)),
                                    "ok": anchor_ok,
                                })
                                if not anchor_ok:
                                    stats["broken_toc"] += 1
                                    errors.append(f"رابط فهرس مكسور: «{lbl}» → {href_v}")
                            for sub_ol in li:
                                if sub_ol.tag.endswith("ol"):
                                    _walk_ol(sub_ol, lvl + 1)

                    toc_nav = None
                    for el in nav_root.iter():
                        if el.tag.endswith("nav"):
                            vals = " ".join(v for k, v in el.attrib.items() if k.endswith("type") or k == "role").lower()
                            if "toc" in vals or toc_nav is None:
                                toc_nav = el
                                if "toc" in vals:
                                    break
                    if toc_nav is not None:
                        for ch in toc_nav:
                            if ch.tag.endswith("ol"):
                                _walk_ol(ch, 1)
                except Exception as nex:
                    toc_ok = False
                    errors.append(f"تعذّر تحليل فهرس nav.xhtml: {nex}")
            else:
                toc_ok = False

            stats["toc_items"] = len(toc_audit)
            checks.append({"name": f"سلامة الفهرس ومعرّفات العناوين ({stats['toc_items']} بند)", "ok": toc_ok and stats["broken_toc"] == 0})

            clean_ok = True
            if has_unmatched_file:
                clean_ok = False
                errors.append("وُجد ملف مراجعة داخلي (unmatched_notes) داخل EPUB.")
            if leaked_markers > 0:
                clean_ok = False
                errors.append(f"تسرّب {leaked_markers} وسم @@ABS_FN_ داخل النص.")
            if persian_chars > 0:
                warnings_l.append(f"وُجد {persian_chars} حرف فارسي (ی/ک) داخل النص.")
            if latin_leaks:
                warnings_l.append(f"كلمات لاتينية في المتن: {', '.join(list(dict.fromkeys(latin_leaks))[:5])}")
            for nm in names:
                if nm.lower().endswith(".css"):
                    css_txt = z.read(nm).decode("utf-8", errors="replace")
                    if _re.search(r"body\s*\{[^}]*font-size\s*:\s*\d+\s*px", css_txt, flags=_re.IGNORECASE):
                        warnings_l.append(f"حجم خط ثابت بالبكسل (px) في {nm}؛ يُفضّل الوحدات النسبية (em).")
            checks.append({"name": "نظافة المحتوى وخلو الكتاب من ملاحظات المراجعة", "ok": clean_ok})

            ec_bin = _sh.which("epubcheck")
            if ec_bin:
                try:
                    cp = _sp.run([ec_bin, str(p)], capture_output=True, text=True, timeout=45)
                    ec_ok = (cp.returncode == 0)
                    checks.append({"name": "فحص EPUBCheck القياسي", "ok": ec_ok})
                    if not ec_ok:
                        warnings_l.append("ملاحظات EPUBCheck: " + ((cp.stdout or "") + " " + (cp.stderr or "")).strip()[:220])
                except Exception:
                    pass
    except Exception as ex:
        errors.append(f"تعذّر فتح حزمة EPUB كملف ZIP صالح: {ex}")

    return {
        "passed": len(errors) == 0,
        "errors": errors,
        "warnings": warnings_l,
        "checks": checks,
        "stats": stats,
        "toc_audit": toc_audit,
    }


def _v69_14_extract_all_footnotes(epub_path: Path) -> dict[str, str]:
    import re as _re
    import zipfile as _zf
    out: dict[str, str] = {}
    try:
        with _zf.ZipFile(epub_path, "r") as z:
            for nm in z.namelist():
                if not nm.lower().endswith((".xhtml", ".html", ".htm")):
                    continue
                raw = z.read(nm).decode("utf-8", errors="replace")
                for m in _re.finditer(r"<(aside|li)\b([^>]*\bid\s*=\s*[\"']([^\"']+)[\"'][^>]*)>([\s\S]*?)</\1>", raw, flags=_re.IGNORECASE):
                    attrs = m.group(2)
                    fid = m.group(3)
                    inner = m.group(4).strip()
                    if fid.startswith("fn_") or _re.search(r"(?:footnote|doc-footnote|endnote)", attrs, flags=_re.IGNORECASE):
                        out[fid] = inner
    except Exception:
        pass
    return out


if "_parse_epub_for_simulator" in globals() and not getattr(globals()["_parse_epub_for_simulator"], "_v69_14_wrapped", False):
    _v69_14_orig_parse_sim = _parse_epub_for_simulator

    def _parse_epub_for_simulator(epub_path: Path) -> dict:
        data = _v69_14_orig_parse_sim(epub_path)
        try:
            qa = _v69_14_validate_epub_package(Path(epub_path))
            data["qa"] = qa
            extra_fns = _v69_14_extract_all_footnotes(Path(epub_path))
            fns = data.get("footnotes")
            if not isinstance(fns, dict):
                fns = {}
                data["footnotes"] = fns
            for k, v in extra_fns.items():
                if k not in fns or len(v) > len(str(fns.get(k) or "")):
                    fns[k] = v
            ta = qa.get("toc_audit") or []
            if ta:
                data["toc"] = [
                    {
                        "title": it["title"],
                        "file": it["file"],
                        "anchor": it["anchor"],
                        "level": it["level"],
                        "ok": it["ok"],
                    }
                    for it in ta
                ]
        except Exception:
            pass
        return data

    _parse_epub_for_simulator._v69_14_wrapped = True
# === END V69.14-B PRO BACKEND ===
