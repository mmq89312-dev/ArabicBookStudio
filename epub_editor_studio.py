from __future__ import annotations
def _editor_ask_and_apply_optional_cover(epub_path) -> None:
    """يسأل المستخدم اختيارياً عن صورة غلاف (JPG/PNG) عند حفظ الكتاب من محرر EPUB."""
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
            "هل تريد إضافة أو تحديث صورة غلاف لهذا الكتاب ليظهر في المكتبات الرقمية؟\n(اختر 'لا' لإكمال الحفظ بدون تغيير الغلاف)",
            parent=root
        )
        if not add_cover:
            if owns_root:
                root.destroy()
            return

        img = filedialog.askopenfilename(
            title="اختر صورة الغلاف (JPG أو PNG)",
            filetypes=[("Image Files", "*.jpg *.jpeg *.png")],
            parent=root
        )
        if owns_root:
            root.destroy()

        if img:
            apply_optional_cover_to_epub(
                epub_path=str(epub_path),
                cover_image_path=img,
                output_epub_path=str(epub_path)
            )
    except Exception as e:
        print(f"[EditorOptionalCover] skipped: {e}")

# -*- coding: utf-8 -*-
r"""
ArabicBookStudio V63 — Interactive Two-Way EPUB Editor (HTML <-> Visual WYSIWYG)
Zero external dependencies: local loopback server + Edge/Chrome app window.
"""
import html
import json
import mimetypes
import re
import subprocess
import threading
import urllib.parse
import webbrowser
import xml.etree.ElementTree as ET
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import epub_pro_suite as _eps

_ACTIVE_SERVERS: list[ThreadingHTTPServer] = []

_EDITOR_HTML = r"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8"/>
<title>محرر EPUB التفاعلي — ArabicBookStudio</title>
<style>
  :root {
    --bar: #123d30; --bar2: #1b4332; --accent: #bc6c25;
    --bg: #f4f1ea; --panel: #ffffff; --border: #d8d2c5;
    --code-bg: #1e222a; --code-fg: #e6edf3; --fg: #1f2421;
  }
  * { box-sizing: border-box; }
  html, body { height: 100%; margin: 0; overflow: hidden; font-family: "Segoe UI", Tahoma, sans-serif; background: var(--bg); color: var(--fg); }
  body { display: flex; flex-direction: column; }

  header {
    background: var(--bar); color: #fff; padding: 9px 16px;
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
    flex-shrink: 0; box-shadow: 0 2px 8px rgba(0,0,0,0.2);
  }
  .title-box { display: flex; align-items: center; gap: 10px; min-width: 0; }
  .title-box h1 { margin: 0; font-size: 15.5px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 340px; }
  .badge { background: rgba(255,255,255,0.16); padding: 3px 9px; border-radius: 12px; font-size: 12px; }
  .badge.dirty { background: #e07a5f; color: #fff; font-weight: bold; }

  .top-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .btn {
    border: none; border-radius: 6px; padding: 7px 14px; cursor: pointer;
    font-family: "Segoe UI", sans-serif; font-size: 13px; font-weight: bold;
    transition: opacity 0.15s;
  }
  .btn:hover { opacity: 0.9; }
  .btn-save { background: #2d9d67; color: #fff; }
  .btn-sub { background: rgba(255,255,255,0.16); color: #fff; border: 1px solid rgba(255,255,255,0.25); }

  .workspace { flex: 1; display: flex; min-height: 0; overflow: hidden; }

  /* 1) قائمة ملفات الكتاب (أقصى اليمين) */
  .sidebar {
    width: 225px; flex-shrink: 0; background: #faf8f3;
    border-left: 1px solid var(--border); display: flex; flex-direction: column; min-height: 0;
  }
  .sidebar.hidden { display: none; }
  .sidebar-head {
    padding: 10px 12px; font-size: 13.5px; font-weight: bold; color: var(--bar);
    border-bottom: 1px solid var(--border); background: #f1ede3;
  }
  .file-list { flex: 1; overflow-y: auto; padding: 6px; display: flex; flex-direction: column; gap: 3px; }
  .file-item {
    padding: 7px 9px; border-radius: 6px; cursor: pointer; font-size: 13px;
    display: flex; align-items: center; justify-content: space-between; gap: 6px;
    border: 1px solid transparent;
  }
  .file-item:hover { background: #ebe6da; }
  .file-item.active { background: #dceee4; border-color: #84bfa0; color: #0f3b28; font-weight: bold; }
  .file-item .dot { width: 8px; height: 8px; border-radius: 50%; background: #e07a5f; display: none; flex-shrink: 0; }
  .file-item.modified .dot { display: inline-block; }
  .file-tag { font-size: 10.5px; opacity: 0.65; font-family: Consolas, monospace; }

  /* 2) منطقة التحرير المقسومة (يمين: كود HTML | يسار: النص الظاهر) */
  .split-area { flex: 1; display: grid; grid-template-columns: 1fr 1fr; min-width: 0; min-height: 0; }
  .pane { display: flex; flex-direction: column; min-width: 0; min-height: 0; overflow: hidden; }
  .pane-code { border-left: 2px solid var(--border); background: var(--code-bg); }
  .pane-visual { background: var(--panel); }

  .pane-bar {
    padding: 7px 12px; font-size: 12.5px; font-weight: bold;
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    flex-shrink: 0; border-bottom: 1px solid var(--border);
  }
  .pane-code .pane-bar { background: #161920; color: #c9d1d9; border-bottom-color: #2d333f; }
  .pane-visual .pane-bar { background: #f7f4ec; color: var(--bar); }

  .fmt-tools { display: flex; gap: 4px; flex-wrap: wrap; align-items: center; }
  .fmt-tools button {
    background: #fff; color: #222; border: 1px solid #cfc8b8; border-radius: 4px;
    padding: 3px 8px; cursor: pointer; font-size: 12px; font-weight: bold;
  }
  .fmt-tools button:hover { background: #e7efe9; border-color: var(--bar2); color: var(--bar2); }

  #codeEditor {
    flex: 1; width: 100%; border: none; outline: none; resize: none;
    background: var(--code-bg); color: var(--code-fg);
    font-family: Consolas, "Cascadia Code", "Courier New", monospace;
    font-size: 13.5px; line-height: 1.65; padding: 14px;
    direction: ltr; text-align: left; tab-size: 2; white-space: pre-wrap;
  }

  #visualWrapper {
    flex: 1; overflow-y: auto; padding: 24px 30px; background: #faf8f2;
  }
  #visualEditor {
    min-height: 100%; outline: none; direction: rtl; text-align: justify;
    font-family: "Amiri", "Traditional Arabic", "Segoe UI", serif;
    font-size: 20px; line-height: 2.0; color: #1f1f1f;
  }
  #visualEditor h1, #visualEditor h2, #visualEditor h3 { color: #1b4332; text-align: center; }
  #visualEditor p { margin: 0 0 0.75em; }
  #visualEditor a { color: #1b4332; text-decoration: underline; }

  .status-bar {
    background: #eae5d9; border-top: 1px solid var(--border);
    padding: 5px 14px; font-size: 12.5px; color: #333;
    display: flex; justify-content: space-between; align-items: center; gap: 12px;
    flex-shrink: 0;
  }
  .status-ok { color: #14532d; font-weight: bold; }
  .status-err { color: #9b1c1c; font-weight: bold; }

  /* V69.14-B Editor Search Bar, ID Guard & Live Simulator Controls */
  .v6914-ed-btn { background:#1b4332; color:#fff; border:1px solid rgba(255,255,255,0.22); border-radius:6px; padding:6px 12px; font-size:13px; cursor:pointer; font-family:inherit; margin-right:6px; }
  .v6914-ed-btn:hover { background:#2d6a4f; }
  .v6914-ed-sim { background:#c5a059; color:#123d30; font-weight:700; border-color:#b28c45; }
  .v6914-ed-sim:hover { background:#d6b26d; }
  .v6914-ed-qa-ok { background:#14532d; color:#fff; }
  .v6914-ed-qa-err { background:#8b1d1d; color:#fff; }
  .v6914-sbar { position:fixed; top:56px; left:20px; z-index:99990; background:#fff; border:2px solid #123d30; border-radius:10px; box-shadow:0 10px 30px rgba(0,0,0,.22); padding:10px 12px; width:460px; max-width:92vw; display:none; direction:rtl; }
  .v6914-sbar.open { display:block; }
  .v6914-srow { display:flex; gap:6px; align-items:center; flex-wrap:wrap; }
  .v6914-sinput { flex:1; min-width:170px; padding:6px 10px; border:1px solid #c9c3b6; border-radius:6px; font-family:inherit; font-size:13.5px; }
  .v6914-sbtn { background:#123d30; color:#fff; border:none; border-radius:6px; padding:6px 10px; font-size:12.5px; cursor:pointer; font-family:inherit; }
  .v6914-sbtn:hover { background:#1e5c48; }
  .v6914-sbtn-alt { background:#f2efe8; color:#123d30; border:1px solid #c9c3b6; }
  .v6914-scount { font-size:12px; color:#4b5550; font-weight:600; min-width:48px; text-align:center; }
  .v6914-sres { margin-top:8px; max-height:220px; overflow-y:auto; border-top:1px solid #e6e2d8; padding-top:6px; display:none; }
  .v6914-sitem { padding:6px 8px; border-radius:6px; cursor:pointer; font-size:12.5px; border:1px solid #ebe6dc; margin-bottom:5px; background:#faf9f5; }
  .v6914-sitem:hover { background:#e6f4ea; border-color:#9dc6b2; }
  .v6914-sitem b { color:#123d30; display:block; margin-bottom:2px; }
  mark.v6914-hl { background:#ffe066; color:#111; padding:0 1px; border-radius:2px; }
  mark.v6914-hl-cur { background:#ff922b; color:#fff; outline:2px solid #d9480f; }
  .v6914-ed-modal { position:fixed; inset:0; background:rgba(12,24,18,0.68); z-index:99998; display:none; align-items:center; justify-content:center; padding:16px; }
  .v6914-ed-modal.open { display:flex; }
  .v6914-ed-mcard { width:620px; max-width:94vw; max-height:84vh; background:#fff; color:#1f2421; border-radius:10px; overflow:hidden; display:flex; flex-direction:column; direction:rtl; text-align:right; box-shadow:0 12px 36px rgba(0,0,0,.35); }
  .v6914-ed-mhdr { background:#123d30; color:#fff; padding:10px 16px; display:flex; justify-content:space-between; align-items:center; font-weight:700; }
  .v6914-ed-mbdy { padding:14px 18px; overflow-y:auto; line-height:1.7; font-size:14px; }

</style>
<style id="bookDynamicCss"></style>
</head>
<body>
<header>
  <div class="title-box">
    <h1 id="bookName">محرر EPUB التفاعلي</h1>
    <span id="dirtyBadge" class="badge">محفوظ</span>
  </div>
  <div class="top-actions">
    <button class="btn btn-sub" onclick="toggleFiles()">ملفات الكتاب</button>
    <button class="btn btn-save" onclick="saveBook()">حفظ التعديلات في EPUB (Ctrl+S)</button> <button type="button" class="btn btn-sub" onclick="addOptionalCover()" style="background:#7c5a10;border-color:#a57c1f;color:#fff;">إضافة غلاف (اختياري)</button>  <button type="button" class="btn v6914-ed-btn" id="v6914BtnSearch" onclick="window.__v6914OpenSearch && window.__v6914OpenSearch()">بحث (Ctrl+F)</button> <button type="button" class="btn v6914-ed-btn" id="v6914BtnQa" onclick="window.__v6914RunQa && window.__v6914RunQa()">فحص الحزمة (QA)</button> <button type="button" class="btn v6914-ed-btn v6914-ed-sim" id="v6914BtnSim" onclick="window.__v6914OpenSim && window.__v6914OpenSim()">معاينة في المحاكي</button>
  </div>
</header>

<div class="workspace">
  <aside id="fileSidebar" class="sidebar">
    <div class="sidebar-head">ملفات الكتاب (HTML / CSS)</div>
    <div id="fileList" class="file-list"></div>
  </aside>

  <div class="split-area">
    <!-- القسم الأيمن: كود HTML القابل للتحرير -->
    <section class="pane pane-code">
      <div class="pane-bar">
        <span>كود HTML / XHTML (تحرير مباشر)</span>
        <span id="curFileLabel" style="font-family:Consolas,monospace;font-size:11.5px;opacity:0.8;"></span>
      </div>
      <textarea id="codeEditor" spellcheck="false" placeholder="اختر ملفاً من القائمة..."></textarea>
    </section>

    <!-- القسم الأيسر المقابل: النص الظاهر من الـ HTML (تحرير مرئي مباشر) -->
    <section class="pane pane-visual">
      <div class="pane-bar">
        <span>النص الظاهر في الكتاب (تحرير مباشر)</span>
        <div class="fmt-tools">
          <button title="عريض" onclick="fmt('bold')">B</button>
          <button title="مائل" onclick="fmt('italic')"><i>I</i></button>
          <button title="عنوان رئيسي" onclick="fmtBlock('h1')">H1</button>
          <button title="عنوان فرعي" onclick="fmtBlock('h2')">H2</button>
          <button title="عنوان جزئي" onclick="fmtBlock('h3')">H3</button>
          <button title="فقرة عادية" onclick="fmtBlock('p')">فقرة</button>
          <button title="توسيط" onclick="fmt('justifyCenter')">توسيط</button>
          <button title="يمين" onclick="fmt('justifyRight')">يمين</button>
          <button title="تراجع" onclick="fmt('undo')">تراجع</button>
          <button title="إدراج هامش جديد بعد الكلمة المحددة" onclick="insertFootnoteAtCursor()" style="background:#123d30;color:#fff;">+ هامش</button>
          <button title="إعادة ترقيم جميع هوامش الفصل تلقائياً" onclick="renumberCurrentFootnotes()">ترقيم الهوامش</button>
        </div>
      </div>
      <div id="visualWrapper">
        <div id="visualEditor" contenteditable="true" spellcheck="true"></div>
      </div>
    </section>
  </div>
</div>

<div class="status-bar">
  <span id="statusText">جاهز للتحرير — التعديل في النص الظاهر أو كود HTML يتزامن فوراً.</span>
  <span id="syncModeInfo">مزامنة ثنائية: HTML &harr; النص الظاهر</span>
</div>

<script>
let bookFiles = [];
let currentPath = "";
let currentKind = "xhtml";
let fileCache = {};      // path -> latest content
let dirtyPaths = new Set();
let bodyPrefix = "";
let bodySuffix = "";
let isSyncing = false;
let codeTimer = null;
let visualTimer = null;

const codeEl = document.getElementById("codeEditor");
const visualEl = document.getElementById("visualEditor");
const statusEl = document.getElementById("statusText");
const dirtyBadge = document.getElementById("dirtyBadge");

function setStatus(msg, cls) {
  statusEl.textContent = msg;
  statusEl.className = cls || "";
}

function updateDirtyUI() {
  if (dirtyPaths.size > 0) {
    dirtyBadge.textContent = "تعديلات غير محفوظة (" + dirtyPaths.size + ")";
    dirtyBadge.className = "badge dirty";
  } else {
    dirtyBadge.textContent = "محفوظ";
    dirtyBadge.className = "badge";
  }
  document.querySelectorAll(".file-item").forEach(el => {
    el.classList.toggle("modified", dirtyPaths.has(el.dataset.path));
  });
}

function splitXhtmlBody(fullText) {
  const m = fullText.match(/^([\s\S]*?<body[^>]*>)([\s\S]*?)(<\/body>[\s\S]*)$/i);
  if (m) {
    return { prefix: m[1], inner: m[2], suffix: m[3], hasBody: true };
  }
  return { prefix: "", inner: fullText, suffix: "", hasBody: false };
}

function domToCleanXhtml(container) {
  const ser = new XMLSerializer();
  const out = [];
  container.childNodes.forEach(node => {
    if (node.nodeType === 3) {
      const t = node.nodeValue || "";
      if (t.trim()) {
        out.push(t.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"));
      }
    } else if (node.nodeType === 1) {
      let s = ser.serializeToString(node);
      s = s.replace(/\s+xmlns="http:\/\/www\.w3\.org\/1999\/xhtml"/g, "");
      out.push(s);
    }
  });
  return out.join("\n");
}

function syncVisualToCode() {
  if (isSyncing || currentKind !== "xhtml") return;
  isSyncing = true;
  try {
    const innerXhtml = domToCleanXhtml(visualEl);
    const fullXhtml = bodyPrefix ? (bodyPrefix + "\n" + innerXhtml + "\n" + bodySuffix) : innerXhtml;
    codeEl.value = fullXhtml;
    fileCache[currentPath] = fullXhtml;
    dirtyPaths.add(currentPath);
    updateDirtyUI();
    setStatus("تمت مزامنة تعديل النص إلى كود HTML.", "");
  } finally {
    isSyncing = false;
  }
}

function syncCodeToVisual() {
  if (isSyncing) return;
  isSyncing = true;
  try {
    const raw = codeEl.value;
    fileCache[currentPath] = raw;
    dirtyPaths.add(currentPath);
    updateDirtyUI();

    if (currentKind === "xhtml") {
      const parts = splitXhtmlBody(raw);
      bodyPrefix = parts.prefix;
      bodySuffix = parts.suffix;
      visualEl.innerHTML = parts.inner;
      setStatus("تمت مزامنة تعديل كود HTML إلى النص الظاهر.", "");
    } else if (currentKind === "css") {
      document.getElementById("bookDynamicCss").textContent = scopeCss(raw);
      setStatus("تم تحديث معاينة التنسيق (CSS).", "");
    }
  } finally {
    isSyncing = false;
  }
}

function scopeCss(cssText) {
  // Strip @charset and keep rules safe inside #visualEditor
  return (cssText || "").replace(/@charset[^;]+;/gi, "");
}

visualEl.addEventListener("input", () => {
  if (isSyncing || currentKind !== "xhtml") return;
  clearTimeout(visualTimer);
  visualTimer = setTimeout(syncVisualToCode, 80);
});

codeEl.addEventListener("input", () => {
  if (isSyncing) return;
  clearTimeout(codeTimer);
  codeTimer = setTimeout(syncCodeToVisual, 160);
});

function fmt(cmd) {
  if (currentKind !== "xhtml") return;
  visualEl.focus();
  document.execCommand(cmd, false, null);
  syncVisualToCode();
}

function fmtBlock(tag) {
  if (currentKind !== "xhtml") return;
  visualEl.focus();
  document.execCommand("formatBlock", false, "<" + tag + ">");
  syncVisualToCode();
}

function toggleFiles() {
  document.getElementById("fileSidebar").classList.toggle("hidden");
}

async function openFile(path, kind) {
  currentPath = path;
  currentKind = kind;
  document.getElementById("curFileLabel").textContent = path;
  document.querySelectorAll(".file-item").forEach(el => {
    el.classList.toggle("active", el.dataset.path === path);
  });

  let content = fileCache[path];
  if (content === undefined) {
    setStatus("جاري تحميل " + path + " ...", "");
    const res = await fetch("/api/file?path=" + encodeURIComponent(path));
    const data = await res.json();
    content = data.content || "";
    fileCache[path] = content;
  }

  isSyncing = true;
  try {
    codeEl.value = content;
    if (kind === "xhtml") {
      visualEl.setAttribute("contenteditable", "true");
      const parts = splitXhtmlBody(content);
      bodyPrefix = parts.prefix;
      bodySuffix = parts.suffix;
      visualEl.innerHTML = parts.inner;
      setStatus("جاهز لتحرير: " + path, "");
    } else {
      visualEl.setAttribute("contenteditable", "false");
      setStatus("وضع تحرير الكود فقط للملف: " + path, "");
    }
  } finally {
    isSyncing = false;
  }
}


async function addOptionalCover() {
  setStatus("جاري فتح نافذة اختيار صورة الغلاف (JPG / PNG)...", "");
  try {
    const res = await fetch("/api/add_cover", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({})
    });
    const data = await res.json();
    if (data && data.ok) {
      setStatus("تم دمج صورة الغلاف بنجاح داخل الكتاب (" + (data.cover || "") + ").", "ok");
      alert("تم إضافة صورة الغلاف بنجاح!\nأغلق الكتاب وأعد فتحه في المكتبة الرقمية لرؤية الغلاف.");
    } else if (data && data.cancelled) {
      setStatus("تم إلغاء اختيار الغلاف.", "");
    } else {
      setStatus("تعذر إضافة الغلاف: " + (data && data.error ? data.error : "خطأ غير معروف"), "err");
    }
  } catch (e) {
    setStatus("خطأ اتصال أثناء إضافة الغلاف: " + e, "err");
  }
}

async function saveBook() {
  if (dirtyPaths.size === 0) {
    setStatus("لا توجد تعديلات جديدة للحفظ.", "status-ok");
    return;
  }
  const changes = {};
  dirtyPaths.forEach(p => { changes[p] = fileCache[p]; });
  setStatus("جاري التحقق من سلامة XHTML وحفظ التعديلات في EPUB...", "");
  try {
    const res = await fetch("/api/save", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ changes })
    });
    const data = await res.json();
    if (!data.ok) {
      setStatus("خطأ قبل الحفظ: " + (data.error || "تعذر الحفظ"), "status-err");
      alert("تعذر الحفظ بسبب خطأ في كود HTML/XML:\n\n" + (data.error || ""));
      return;
    }
    dirtyPaths.clear();
    updateDirtyUI();
    const ecMsg = data.epubcheck_passed
      ? "تم الحفظ بنجاح واجتاز فحص EPUBCheck ✅"
      : ("تم الحفظ مع " + (data.issues ? data.issues.length : 0) + " ملاحظة في EPUBCheck");
    setStatus(ecMsg, data.epubcheck_passed ? "status-ok" : "status-err");
  } catch (err) {
    setStatus("فشل الاتصال بخادم المحرر: " + err, "status-err");
  }
}

window.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
    e.preventDefault();
    saveBook();
  }
});

async function init() {
  const res = await fetch("/api/book");
  const data = await res.json();
  document.getElementById("bookName").textContent = "محرر EPUB — " + (data.book_name || "");
  document.getElementById("bookDynamicCss").textContent = scopeCss(data.css_combined || "");
  bookFiles = data.files || [];

  const listEl = document.getElementById("fileList");
  listEl.innerHTML = "";
  bookFiles.forEach(f => {
    const div = document.createElement("div");
    div.className = "file-item";
    div.dataset.path = f.path;
    div.innerHTML = '<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + f.label + '</span>'
      + '<span style="display:flex;align-items:center;gap:5px;"><span class="file-tag">' + f.kind + '</span><span class="dot"></span></span>';
    div.onclick = () => openFile(f.path, f.kind);
    listEl.appendChild(div);
  });

  const firstXhtml = bookFiles.find(f => f.kind === "xhtml" && !f.path.toLowerCase().includes("nav")) || bookFiles[0];
  if (firstXhtml) {
    await openFile(firstXhtml.path, firstXhtml.kind);
  }
}

init();

/* === V68.5: القائمة السياقية للفصول + إدراج هامش وترقيم تلقائي شامل === */
(function () {
  const _arDigits = ["٠","١","٢","٣","٤","٥","٦","٧","٨","٩"];
  function toArNum(n) {
    return String(n).replace(/\d/g, d => _arDigits[Number(d)]);
  }

  function getVisualRoot() {
    return (
      document.getElementById("visualEditor") ||
      document.getElementById("visual") ||
      document.querySelector("[contenteditable='true']")
    );
  }

  window.renumberCurrentFootnotes = function () {
    const root = getVisualRoot();
    if (!root) return;
    const refs = Array.from(root.querySelectorAll('a.noteref, a[epub\\:type="noteref"], a[href^="#fn"]'));
    if (!refs.length) {
      if (typeof setStatus === "function") setStatus("لا توجد هوامش لإعادة ترقيمها في هذا الفصل.", "");
      return;
    }

    const oldToNew = new Map();
    refs.forEach((a, idx) => {
      const n = idx + 1;
      const ar = toArNum(n);
      const oldHref = (a.getAttribute("href") || "").replace(/^#/, "");
      const newId = "fn-" + n;
      if (oldHref) oldToNew.set(oldHref, { n, ar, newId });
      a.setAttribute("href", "#" + newId);
      a.setAttribute("id", "ref-" + n);
      a.setAttribute("epub:type", "noteref");
      a.classList.add("noteref");
      a.textContent = "(" + ar + ")";
    });

    const asides = Array.from(root.querySelectorAll('aside[epub\\:type="footnote"], aside.footnote, aside[id^="fn"]'));
    asides.forEach((as, idx) => {
      const oldId = as.getAttribute("id") || "";
      const info = oldToNew.get(oldId) || { n: idx + 1, ar: toArNum(idx + 1), newId: "fn-" + (idx + 1) };
      as.setAttribute("id", info.newId);
      as.setAttribute("epub:type", "footnote");
      as.classList.add("footnote");
      const p = as.querySelector("p") || as;
      p.innerHTML = p.innerHTML.replace(/^\s*[\(\[]?[٠-٩0-9\*]+[\)\]\.\-:\s]*/, "(" + info.ar + ") ");
    });

    if (typeof syncVisualToCode === "function") syncVisualToCode();
    if (typeof setStatus === "function") setStatus("تمت إعادة ترقيم " + refs.length + " هامش تلقائياً ✅", "ok");
  };

  window.insertFootnoteAtCursor = function () {
    const root = getVisualRoot();
    if (!root) {
      alert("افتح فصلاً في المحرر المرئي أولاً.");
      return;
    }
    const fnText = prompt("أدخل نص الهامش الجديد:");
    if (!fnText || !fnText.trim()) return;

    const uid = "fn-tmp-" + Date.now();
    const a = document.createElement("a");
    a.className = "noteref";
    a.setAttribute("epub:type", "noteref");
    a.setAttribute("href", "#" + uid);
    a.textContent = "(*)";

    const sel = window.getSelection();
    if (sel && sel.rangeCount > 0 && root.contains(sel.anchorNode)) {
      const range = sel.getRangeAt(0);
      range.collapse(false);
      range.insertNode(a);
      range.setStartAfter(a);
      range.collapse(true);
      sel.removeAllRanges();
      sel.addRange(range);
    } else {
      const lastP = root.querySelector("p:last-of-type") || root;
      lastP.appendChild(document.createTextNode(" "));
      lastP.appendChild(a);
    }

    let sec = root.querySelector('section.footnotes, section[epub\\:type="footnotes"]');
    if (!sec) {
      sec = document.createElement("section");
      sec.className = "footnotes";
      sec.setAttribute("epub:type", "footnotes");
      sec.innerHTML = "<hr/>";
      root.appendChild(sec);
    }
    const aside = document.createElement("aside");
    aside.id = uid;
    aside.className = "footnote";
    aside.setAttribute("epub:type", "footnote");
    const p = document.createElement("p");
    p.textContent = "(*) " + fnText.trim();
    aside.appendChild(p);
    sec.appendChild(aside);

    window.renumberCurrentFootnotes();
  };

  // قائمة كلك يمين لإضافة فصل قبل / بعد
  const ctx = document.createElement("div");
  ctx.id = "v68CtxMenu";
  ctx.style.cssText =
    "position:fixed;display:none;z-index:99999;background:#fff;border:1px solid #d8d2c5;" +
    "border-radius:8px;box-shadow:0 6px 20px rgba(0,0,0,.18);min-width:210px;padding:6px 0;direction:rtl;font-size:13px;";
  ctx.innerHTML =
    '<div data-pos="before" style="padding:8px 14px;cursor:pointer;">➕ إضافة فصل جديد قبل هذا الفصل</div>' +
    '<div data-pos="after" style="padding:8px 14px;cursor:pointer;">➕ إضافة فصل جديد بعد هذا الفصل</div>';
  document.body.appendChild(ctx);

  let targetRefPath = null;

  ctx.querySelectorAll("div[data-pos]").forEach(item => {
    item.addEventListener("mouseenter", () => (item.style.background = "#eef5f1"));
    item.addEventListener("mouseleave", () => (item.style.background = "transparent"));
    item.addEventListener("click", async () => {
      ctx.style.display = "none";
      if (!targetRefPath) return;
      const pos = item.getAttribute("data-pos");
      const title = prompt(pos === "before" ? "عنوان الفصل الجديد (قبل):" : "عنوان الفصل الجديد (بعد):", "فصل جديد");
      if (!title || !title.trim()) return;
      try {
        if (typeof setStatus === "function") setStatus("جارٍ إنشاء الفصل وتحديث الفهرس...", "");
        const resp = await fetch("/api/add_chapter", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ref_path: targetRefPath, position: pos, title: title.trim() }),
        });
        const data = await resp.json();
        if (!data.ok) {
          alert("تعذر إضافة الفصل: " + (data.error || "خطأ غير معروف"));
          return;
        }
        if (typeof init === "function") await init();
        if (typeof openFile === "function" && data.path) await openFile(data.path, "xhtml");
        if (typeof setStatus === "function") setStatus("تمت إضافة الفصل «" + data.title + "» بنجاح ✅", "ok");
      } catch (err) {
        alert("خطأ أثناء إضافة الفصل: " + err);
      }
    });
  });

  document.addEventListener("click", () => (ctx.style.display = "none"));

  document.addEventListener("contextmenu", ev => {
    const fl = document.getElementById("fileList");
    if (!fl || !fl.contains(ev.target)) return;
    const row = ev.target.closest("[data-path], .file-item, li, button, div");
    if (!row || row === fl) return;
    const p =
      row.getAttribute("data-path") ||
      row.getAttribute("title") ||
      (row.getAttribute("onclick") || "").match(/openFile\(['"]([^'"]+)['"]/)?.[1];
    if (!p || !/\.x?html?$/i.test(p)) return;
    ev.preventDefault();
    targetRefPath = p;
    ctx.style.left = Math.min(ev.clientX, window.innerWidth - 230) + "px";
    ctx.style.top = Math.min(ev.clientY, window.innerHeight - 90) + "px";
    ctx.style.display = "block";
  });
})();

</script>

<!-- V69.14-B EDITOR CTRL+F, ID GUARD, QA & LIVE SIMULATOR -->
<script>
(function() {
  function toHindi(n) {
    return String(n).replace(/\d/g, function(d) { return "٠١٢٣٤٥٦٧٨٩"[Number(d)]; });
  }
  function buildArRegex(query) {
    var q = (query || "").trim();
    if (!q) return null;
    q = q.replace(/[\u064B-\u065F\u0670\u0640]/g, "");
    var parts = [];
    for (var i = 0; i < q.length; i++) {
      var ch = q[i];
      if (/\s/.test(ch)) {
        parts.push("\\s+");
      } else if ("أإآاٱ".indexOf(ch) !== -1) {
        parts.push("[أإآاٱ][\\u064B-\\u065F\\u0670\\u0640]*");
      } else if ("يىی".indexOf(ch) !== -1) {
        parts.push("[يىی][\\u064B-\\u065F\\u0670\\u0640]*");
      } else if ("ةه".indexOf(ch) !== -1) {
        parts.push("[ةه][\\u064B-\\u065F\\u0670\\u0640]*");
      } else if ("كک".indexOf(ch) !== -1) {
        parts.push("[كک][\\u064B-\\u065F\\u0670\\u0640]*");
      } else if (/[.*+?^${}()|[\]\\]/.test(ch)) {
        parts.push("\\" + ch);
      } else {
        parts.push(ch + "[\\u064B-\\u065F\\u0670\\u0640]*");
      }
    }
    try { return new RegExp(parts.join(""), "gi"); } catch (e) { return null; }
  }

  function unwrapHighlights() {
    var ve = document.getElementById("visualEditor");
    if (!ve) return;
    var marks = Array.prototype.slice.call(ve.querySelectorAll("mark.v6914-hl"));
    marks.forEach(function(m) {
      var p = m.parentNode;
      if (!p) return;
      while (m.firstChild) p.insertBefore(m.firstChild, m);
      p.removeChild(m);
    });
    try { ve.normalize(); } catch (e) {}
  }

  var origFetch = window.fetch.bind(window);
  window.fetch = async function(input, init) {
    var url = typeof input === "string" ? input : (input && input.url ? input.url : "");
    if (url.indexOf("/api/save") !== -1) {
      unwrapHighlights();
      var resp = await origFetch(input, init);
      try {
        var cloned = resp.clone();
        var data = await cloned.json();
        if (data && data.needs_id_confirm) {
          var listTxt = (data.missing_ids || []).slice(0, 8).join(" ، ");
          var okForce = window.confirm(
            "تنبيه حماية المعرّفات (V69.14):\n" +
            (data.error || "تم حذف أو تعديل معرّفات روابط هوامش أو عناوين.") +
            (listTxt ? ("\n\nالمعرّفات المتأثرة: " + listTxt) : "") +
            "\n\nاضغط OK للمتابعة والحفظ، أو Cancel للإلغاء وحماية الروابط."
          );
          if (okForce && init && typeof init.body === "string") {
            var bodyObj = JSON.parse(init.body);
            bodyObj.force = true;
            var init2 = Object.assign({}, init, { body: JSON.stringify(bodyObj) });
            var resp2 = await origFetch(input, init2);
            try {
              var d2 = await resp2.clone().json();
              if (d2 && d2.v6914_qa) updateQaBtn(d2.v6914_qa);
            } catch (e2) {}
            return resp2;
          }
          return new Response(JSON.stringify({ ok: false, error: "تم إلغاء الحفظ لحماية معرّفات الهوامش والعناوين." }), {
            status: 200,
            headers: { "Content-Type": "application/json" }
          });
        }
        if (data && data.v6914_qa) updateQaBtn(data.v6914_qa);
      } catch (e) {}
      return resp;
    }
    return origFetch(input, init);
  };

  function updateQaBtn(qa) {
    var btn = document.getElementById("v6914BtnQa");
    if (!btn || !qa) return;
    btn.classList.remove("v6914-ed-qa-ok", "v6914-ed-qa-err");
    if (qa.passed) {
      btn.classList.add("v6914-ed-qa-ok");
      btn.textContent = "فحص الحزمة: سليم ✓";
    } else {
      btn.classList.add("v6914-ed-qa-err");
      btn.textContent = "فحص الحزمة: " + toHindi((qa.errors || []).length) + " أخطاء ✕";
    }
  }

  document.addEventListener("DOMContentLoaded", function() {
    var bar = document.createElement("div");
    bar.id = "v6914SearchBar";
    bar.className = "v6914-sbar";
    bar.innerHTML =
      '<div class="v6914-srow">' +
      '  <input type="text" id="v6914SearchIn" class="v6914-sinput" placeholder="ابحث هنا (يتجاهل التشكيل والهمزات)..."/>' +
      '  <span class="v6914-scount" id="v6914SearchCnt">٠ / ٠</span>' +
      '  <button type="button" class="v6914-sbtn" id="v6914SPrev" title="السابق (Shift+Enter)">▲</button>' +
      '  <button type="button" class="v6914-sbtn" id="v6914SNext" title="التالي (Enter)">▼</button>' +
      '  <button type="button" class="v6914-sbtn v6914-sbtn-alt" id="v6914SBook">كامل الكتاب</button>' +
      '  <button type="button" class="v6914-sbtn v6914-sbtn-alt" id="v6914SClose">✕</button>' +
      '</div>' +
      '<div class="v6914-sres" id="v6914BookRes"></div>';
    document.body.appendChild(bar);

    var qaMod = document.createElement("div");
    qaMod.id = "v6914EdQaModal";
    qaMod.className = "v6914-ed-modal";
    qaMod.innerHTML =
      '<div class="v6914-ed-mcard">' +
      '  <div class="v6914-ed-mhdr"><span>فحص اعتماد حزمة EPUB3 على القرص</span>' +
      '    <button type="button" class="v6914-sbtn" id="v6914QaClose" style="background:rgba(255,255,255,0.2);">✕</button></div>' +
      '  <div class="v6914-ed-mbdy" id="v6914EdQaBody">جاري الفحص...</div>' +
      '</div>';
    document.body.appendChild(qaMod);
    document.getElementById("v6914QaClose").addEventListener("click", function() { qaMod.classList.remove("open"); });
    qaMod.addEventListener("click", function(ev) { if (ev.target === qaMod) qaMod.classList.remove("open"); });

    var sIn = document.getElementById("v6914SearchIn");
    var sCnt = document.getElementById("v6914SearchCnt");
    var sRes = document.getElementById("v6914BookRes");
    var visualMatches = [];
    var codeMatches = [];
    var curIdx = -1;

    function isCodeMode() {
      var ce = document.getElementById("codeEditor");
      if (!ce) return false;
      var st = window.getComputedStyle(ce);
      return st.display !== "none" && ce.offsetParent !== null;
    }

    function runLocalSearch(jumpFirst) {
      unwrapHighlights();
      visualMatches = [];
      codeMatches = [];
      curIdx = -1;
      var q = (sIn.value || "").trim();
      var rx = buildArRegex(q);
      if (!rx) {
        sCnt.textContent = "٠ / ٠";
        return;
      }

      if (isCodeMode()) {
        var ce = document.getElementById("codeEditor");
        var txt = ce.value || "";
        var m;
        while ((m = rx.exec(txt)) !== null) {
          if (m[0].length === 0) { rx.lastIndex++; continue; }
          codeMatches.push([m.index, m.index + m[0].length]);
          if (codeMatches.length >= 400) break;
        }
        sCnt.textContent = codeMatches.length ? ("١ / " + toHindi(codeMatches.length)) : "٠ / ٠";
        if (jumpFirst && codeMatches.length) goMatch(0);
        return;
      }

      var ve = document.getElementById("visualEditor");
      if (!ve) return;
      var walker = document.createTreeWalker(ve, NodeFilter.SHOW_TEXT, null);
      var textNodes = [];
      var n;
      while ((n = walker.nextNode())) {
        if (n.nodeValue && n.nodeValue.trim()) textNodes.push(n);
      }
      textNodes.forEach(function(tn) {
        var val = tn.nodeValue;
        rx.lastIndex = 0;
        var hits = [];
        var m;
        while ((m = rx.exec(val)) !== null) {
          if (m[0].length === 0) { rx.lastIndex++; continue; }
          hits.push([m.index, m.index + m[0].length]);
        }
        if (!hits.length) return;
        var frag = document.createDocumentFragment();
        var last = 0;
        hits.forEach(function(h) {
          if (h[0] > last) frag.appendChild(document.createTextNode(val.slice(last, h[0])));
          var mk = document.createElement("mark");
          mk.className = "v6914-hl";
          mk.textContent = val.slice(h[0], h[1]);
          frag.appendChild(mk);
          visualMatches.push(mk);
          last = h[1];
        });
        if (last < val.length) frag.appendChild(document.createTextNode(val.slice(last)));
        if (tn.parentNode) tn.parentNode.replaceChild(frag, tn);
      });
      sCnt.textContent = visualMatches.length ? ("١ / " + toHindi(visualMatches.length)) : "٠ / ٠";
      if (jumpFirst && visualMatches.length) goMatch(0);
    }

    function goMatch(idx) {
      if (isCodeMode()) {
        if (!codeMatches.length) return;
        curIdx = ((idx % codeMatches.length) + codeMatches.length) % codeMatches.length;
        var ce = document.getElementById("codeEditor");
        var span = codeMatches[curIdx];
        ce.focus();
        ce.setSelectionRange(span[0], span[1]);
        var ratio = span[0] / Math.max(1, ce.value.length);
        ce.scrollTop = Math.max(0, Math.floor(ce.scrollHeight * ratio) - 120);
        sCnt.textContent = toHindi(curIdx + 1) + " / " + toHindi(codeMatches.length);
        return;
      }
      if (!visualMatches.length) return;
      visualMatches.forEach(function(m) { m.classList.remove("v6914-hl-cur"); });
      curIdx = ((idx % visualMatches.length) + visualMatches.length) % visualMatches.length;
      var el = visualMatches[curIdx];
      el.classList.add("v6914-hl-cur");
      try { el.scrollIntoView({ behavior: "smooth", block: "center" }); } catch (e) {}
      sCnt.textContent = toHindi(curIdx + 1) + " / " + toHindi(visualMatches.length);
    }

    function openFileByPath(fpath) {
      if (typeof window.loadFile === "function") return window.loadFile(fpath);
      if (typeof window.openFile === "function") return window.openFile(fpath);
      var candidates = Array.prototype.slice.call(document.querySelectorAll("[data-path], .file-item, li"));
      for (var i = 0; i < candidates.length; i++) {
        var c = candidates[i];
        var dp = c.getAttribute("data-path") || "";
        var oc = c.getAttribute("onclick") || "";
        if (dp === fpath || oc.indexOf(fpath) !== -1) {
          c.click();
          return Promise.resolve();
        }
      }
      return Promise.resolve();
    }

    window.__v6914OpenSearch = function() {
      bar.classList.add("open");
      sIn.focus();
      sIn.select();
    };
    function closeSearch() {
      bar.classList.remove("open");
      sRes.style.display = "none";
      unwrapHighlights();
    }

    document.getElementById("v6914SClose").addEventListener("click", closeSearch);
    document.getElementById("v6914SNext").addEventListener("click", function() {
      if (curIdx < 0) runLocalSearch(true); else goMatch(curIdx + 1);
    });
    document.getElementById("v6914SPrev").addEventListener("click", function() {
      if (curIdx < 0) runLocalSearch(true); else goMatch(curIdx - 1);
    });
    sIn.addEventListener("input", function() { runLocalSearch(true); });
    sIn.addEventListener("keydown", function(ev) {
      if (ev.key === "Enter") {
        ev.preventDefault();
        if (curIdx < 0) runLocalSearch(true);
        else goMatch(curIdx + (ev.shiftKey ? -1 : 1));
      } else if (ev.key === "Escape") {
        ev.preventDefault();
        closeSearch();
      }
    });

    document.getElementById("v6914SBook").addEventListener("click", async function() {
      var q = (sIn.value || "").trim();
      if (!q) return;
      sRes.style.display = "block";
      sRes.innerHTML = "<div style='padding:6px;color:#555;'>جاري البحث في جميع فصول الكتاب...</div>";
      try {
        var r = await origFetch("/api/search", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ q: q })
        });
        var d = await r.json();
        var hits = d.results || [];
        if (!hits.length) {
          sRes.innerHTML = "<div style='padding:6px;color:#7a1c1c;'>لم يُعثر على تطابق في أي فصل من الكتاب.</div>";
          return;
        }
        sRes.innerHTML = "";
        hits.forEach(function(item) {
          var div = document.createElement("div");
          div.className = "v6914-sitem";
          div.innerHTML = "<b>" + item.title + " (" + toHindi(item.count) + " تطابق)</b><span>" + item.snippet + "</span>";
          div.addEventListener("click", async function() {
            await openFileByPath(item.path);
            setTimeout(function() { runLocalSearch(true); }, 280);
          });
          sRes.appendChild(div);
        });
      } catch (e) {
        sRes.innerHTML = "<div style='padding:6px;color:#8b1d1d;'>تعذّر البحث في كامل الكتاب.</div>";
      }
    });

    document.addEventListener("keydown", function(ev) {
      if ((ev.ctrlKey || ev.metaKey) && (ev.key === "f" || ev.key === "F" || ev.key === "ب")) {
        ev.preventDefault();
        window.__v6914OpenSearch();
      } else if (ev.key === "Escape" && qaMod.classList.contains("open")) {
        qaMod.classList.remove("open");
      }
    });

    window.__v6914RunQa = async function() {
      var body = document.getElementById("v6914EdQaBody");
      body.innerHTML = "جاري فحص حزمة EPUB3 على القرص...";
      qaMod.classList.add("open");
      try {
        var r = await origFetch("/api/qa_check", { method: "POST" });
        var qa = await r.json();
        updateQaBtn(qa);
        var st = qa.stats || {};
        var htmlP = [];
        htmlP.push(
          "<p><b>الملخص:</b> الأقسام " + toHindi(st.chapters || 0) +
          " | الفهرس " + toHindi(st.toc_items || 0) +
          " | الهوامش " + toHindi(st.noterefs || 0) + "/" + toHindi(st.footnotes || 0) +
          " | فواصل الصفحات " + toHindi(st.pagebreaks || 0) + "</p>"
        );
        htmlP.push("<ul style='list-style:none;padding:0;'>");
        (qa.checks || []).forEach(function(ck) {
          htmlP.push("<li style='padding:6px 10px;border:1px solid #e0dad0;border-radius:6px;margin-bottom:5px;display:flex;justify-content:space-between;'>" +
            "<span>" + ck.name + "</span><b style='color:" + (ck.ok ? "#14532d" : "#8b1d1d") + ";'>" + (ck.ok ? "اجتاز ✓" : "فشل ✕") + "</b></li>");
        });
        htmlP.push("</ul>");
        if ((qa.errors || []).length) {
          htmlP.push("<h4 style='color:#8b1d1d;'>أخطاء:</h4><ul>" + qa.errors.map(function(x) { return "<li style='color:#8b1d1d;'>" + x + "</li>"; }).join("") + "</ul>");
        }
        if ((qa.warnings || []).length) {
          htmlP.push("<h4 style='color:#7c4a03;'>تنبيهات:</h4><ul>" + qa.warnings.map(function(x) { return "<li style='color:#7c4a03;'>" + x + "</li>"; }).join("") + "</ul>");
        }
        if (qa.passed && !(qa.warnings || []).length) {
          htmlP.push("<p style='background:#e6f4ea;color:#14532d;padding:10px;border-radius:6px;'>الملف سليم بالكامل ومطابق لمعيار EPUB3.</p>");
        }
        body.innerHTML = htmlP.join("");
      } catch (e) {
        body.innerHTML = "<p style='color:#8b1d1d;'>تعذّر تنفيذ الفحص: " + e + "</p>";
      }
    };

    window.__v6914OpenSim = async function() {
      unwrapHighlights();
      if (typeof window.saveBook === "function") {
        try { await window.saveBook(); } catch (e) {}
      }
      try {
        var r = await origFetch("/api/open_simulator", { method: "POST" });
        var d = await r.json();
        if (typeof window.setStatus === "function") {
          window.setStatus(d.ok ? "تم فتح النسخة المحفوظة في محاكي EPUB ✓" : ("تعذّر فتح المحاكي: " + (d.error || "")), d.ok ? "status-ok" : "status-err");
        }
      } catch (e) {}
    };
  });
})();
</script>

</body>
</html>
"""


def _extract_title_from_xhtml(raw_text: str, fallback: str) -> str:
    m = re.search(r"<h[1-3][^>]*>(.*?)</h[1-3]>", raw_text, re.IGNORECASE | re.DOTALL)
    if m:
        txt = re.sub(r"<[^>]+>", "", m.group(1)).strip()
        if txt:
            return html.unescape(txt)[:42]
    m2 = re.search(r"<title[^>]*>(.*?)</title>", raw_text, re.IGNORECASE | re.DOTALL)
    if m2:
        txt = re.sub(r"<[^>]+>", "", m2.group(1)).strip()
        if txt:
            return html.unescape(txt)[:42]
    return fallback


def _inspect_epub_files(epub_path: Path) -> dict[str, Any]:
    files_meta: list[dict[str, str]] = []
    css_parts: list[str] = []
    with zipfile.ZipFile(epub_path, "r") as zf:
        names = zf.namelist()
        # Order: XHTML content files first, then CSS, then OPF
        xhtmls = [n for n in names if n.lower().endswith((".xhtml", ".html", ".htm"))]
        csses = [n for n in names if n.lower().endswith(".css")]
        opfs = [n for n in names if n.lower().endswith(".opf")]

        for n in xhtmls:
            raw = zf.read(n).decode("utf-8", errors="replace")
            short_name = Path(n).name
            label = _extract_title_from_xhtml(raw, short_name)
            files_meta.append({"path": n, "label": label, "kind": "xhtml"})

        for n in csses:
            raw = zf.read(n).decode("utf-8", errors="replace")
            css_parts.append(raw)
            files_meta.append({"path": n, "label": Path(n).name, "kind": "css"})

        for n in opfs:
            files_meta.append({"path": n, "label": Path(n).name, "kind": "opf"})

    return {
        "book_name": epub_path.stem,
        "epub_path": str(epub_path),
        "files": files_meta,
        "css_combined": "\n".join(css_parts),
    }



_BROWSER_JUNK_STYLE_RE = re.compile(
    r"(?:background-color\s*:\s*transparent|color\s*:\s*inherit|font-size\s*:\s*1em|text-indent\s*:|font-family\s*:|caret-color\s*:)",
    re.IGNORECASE,
)
_STYLE_ONLY_SPAN_RE = re.compile(
    r'<span\s+style="([^"]*)"\s*>((?:(?!<span\b).)*?)</span>',
    re.IGNORECASE | re.DOTALL,
)
_BARE_SPAN_RE = re.compile(
    r'<span>((?:(?!<span\b).)*?)</span>',
    re.IGNORECASE | re.DOTALL,
)


def _clean_browser_spans(xhtml_text: str) -> str:
    """Unwraps browser-injected contenteditable <span> tags while preserving structural spans (id/class/epub:type)."""
    txt = xhtml_text
    for _ in range(6):
        prev = txt

        def _unwrap_style(m: re.Match) -> str:
            st = (m.group(1) or "").strip()
            inner = m.group(2)
            if not st or _BROWSER_JUNK_STYLE_RE.search(st):
                return inner
            return m.group(0)

        txt = _STYLE_ONLY_SPAN_RE.sub(_unwrap_style, txt)
        txt = _BARE_SPAN_RE.sub(r"\1", txt)
        if txt == prev:
            break
    return txt


def _save_epub_changes(epub_path: Path, changes: dict[str, str]) -> dict[str, Any]:
    # 1) Normalize & validate XML for all edited XHTML/OPF files before touching the archive
    cleaned_changes: dict[str, bytes] = {}
    for rel_path, content in changes.items():
        txt = str(content)
        if rel_path.lower().endswith((".xhtml", ".html", ".htm", ".opf", ".ncx")):
            txt = txt.replace("&nbsp;", "&#160;")
            if rel_path.lower().endswith((".xhtml", ".html", ".htm")):
                txt = _clean_browser_spans(txt)
            try:
                ET.fromstring(txt.encode("utf-8"))
            except ET.ParseError as exc:
                return {"ok": False, "error": f"خطأ XML في الملف {rel_path}: {exc}"}
        cleaned_changes[rel_path] = txt.encode("utf-8")

    # 2) Atomic rewrite preserving uncompressed mimetype as first entry
    tmp_path = epub_path.with_suffix(".edit_tmp.epub")
    with zipfile.ZipFile(epub_path, "r") as zin:
        with zipfile.ZipFile(tmp_path, "w") as zout:
            if "mimetype" in zin.namelist():
                zout.writestr("mimetype", zin.read("mimetype"), compress_type=zipfile.ZIP_STORED)
            for item in zin.infolist():
                if item.filename == "mimetype":
                    continue
                if item.filename in cleaned_changes:
                    zout.writestr(item.filename, cleaned_changes[item.filename], compress_type=zipfile.ZIP_DEFLATED)
                else:
                    zout.writestr(item, zin.read(item.filename))
    tmp_path.replace(epub_path)

    # 3) Run EPUBCheck validation
    is_valid, _stats, issues = _eps.validate_epub3(epub_path)
    _editor_ask_and_apply_optional_cover(epub_path)
    return {"ok": True, "epubcheck_passed": is_valid, "issues": issues}



# === V68.5: إضافة فصل جديد قبل/بعد الفصل المحدد داخل ملف EPUB مباشرة ===
def _v68_5_add_chapter_to_epub(
    epub_path: Path, ref_path: str, position: str, title: str
) -> dict[str, Any]:
    import os as _os
    import tempfile as _tempfile

    title = (title or "فصل جديد").strip()
    position = "before" if position == "before" else "after"

    with zipfile.ZipFile(epub_path, "r") as zin:
        names = zin.namelist()
        data_map = {n: zin.read(n) for n in names}

    opf_name = next((n for n in names if n.lower().endswith(".opf")), None)
    if not opf_name:
        return {"ok": False, "error": "لم يتم العثور على ملف content.opf داخل الكتاب."}

    opf_dir = opf_name.rsplit("/", 1)[0] if "/" in opf_name else ""
    prefix = f"{opf_dir}/" if opf_dir else ""

    # توليد اسم ملف فصل جديد غير مكرر
    idx = 1
    while True:
        cand_rel = f"chapter_{idx:03d}.xhtml"
        cand_full = f"{prefix}{cand_rel}"
        if cand_full not in data_map:
            break
        idx += 1

    chap_id = f"ch_{idx:03d}"
    safe_title = html.escape(title)
    new_xhtml = f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="ar" xml:lang="ar" dir="rtl">
<head>
  <meta charset="utf-8"/>
  <title>{safe_title}</title>
  <link rel="stylesheet" type="text/css" href="style/book.css"/>
</head>
<body>
  <section epub:type="chapter">
    <h1>{safe_title}</h1>
    <p>اكتب نص الفصل هنا...</p>
  </section>
</body>
</html>
"""
    data_map[cand_full] = new_xhtml.encode("utf-8")

    # تحديث content.opf (manifest + spine)
    opf_txt = data_map[opf_name].decode("utf-8", errors="replace")
    ref_rel = ref_path[len(prefix):] if (prefix and ref_path.startswith(prefix)) else ref_path

    # البحث عن idref للملف المرجعي
    ref_id = None
    m_item = re.search(
        r'<item\b[^>]*\bhref=["\']' + re.escape(ref_rel) + r'["\'][^>]*>',
        opf_txt,
        flags=re.IGNORECASE,
    )
    if m_item:
        m_id = re.search(r'\bid=["\']([^"\']+)["\']', m_item.group(0))
        if m_id:
            ref_id = m_id.group(1)

    manifest_item = f'    <item id="{chap_id}" href="{cand_rel}" media-type="application/xhtml+xml"/>'
    if "</manifest>" in opf_txt:
        opf_txt = opf_txt.replace("</manifest>", f"{manifest_item}\n  </manifest>", 1)

    spine_item = f'    <itemref idref="{chap_id}"/>'
    inserted_spine = False
    if ref_id:
        pat_ref = re.compile(
            r'([ \t]*<itemref\b[^>]*\bidref=["\']' + re.escape(ref_id) + r'["\'][^>]*/?>)',
            flags=re.IGNORECASE,
        )
        if pat_ref.search(opf_txt):
            if position == "before":
                opf_txt = pat_ref.sub(lambda m: f"{spine_item}\n{m.group(1)}", opf_txt, count=1)
            else:
                opf_txt = pat_ref.sub(lambda m: f"{m.group(1)}\n{spine_item}", opf_txt, count=1)
            inserted_spine = True
    if not inserted_spine and "</spine>" in opf_txt:
        opf_txt = opf_txt.replace("</spine>", f"{spine_item}\n  </spine>", 1)

    data_map[opf_name] = opf_txt.encode("utf-8")

    # تحديث nav.xhtml (الفهرس)
    nav_name = next((n for n in names if n.lower().endswith("nav.xhtml")), None)
    if nav_name and nav_name in data_map:
        nav_txt = data_map[nav_name].decode("utf-8", errors="replace")
        li_html = f'      <li><a href="{cand_rel}">{safe_title}</a></li>'
        pat_li = re.compile(
            r'([ \t]*<li\b[^>]*>[\s\S]*?href=["\']' + re.escape(ref_rel) + r'(?:#[^"\']*)?["\'][\s\S]*?</li>)',
            flags=re.IGNORECASE,
        )
        if pat_li.search(nav_txt):
            if position == "before":
                nav_txt = pat_li.sub(lambda m: f"{li_html}\n{m.group(1)}", nav_txt, count=1)
            else:
                nav_txt = pat_li.sub(lambda m: f"{m.group(1)}\n{li_html}", nav_txt, count=1)
        elif "</ol>" in nav_txt:
            nav_txt = nav_txt.replace("</ol>", f"{li_html}\n    </ol>", 1)
        data_map[nav_name] = nav_txt.encode("utf-8")

    # إعادة كتابة ملف EPUB بأمان مع إبقاء mimetype أولاً بدون ضغط
    fd, tmp_path = _tempfile.mkstemp(suffix=".epub", dir=str(epub_path.parent))
    _os.close(fd)
    try:
        with zipfile.ZipFile(tmp_path, "w") as zout:
            if "mimetype" in data_map:
                zout.writestr("mimetype", data_map["mimetype"], compress_type=zipfile.ZIP_STORED)
            for k, v in data_map.items():
                if k == "mimetype":
                    continue
                zout.writestr(k, v, compress_type=zipfile.ZIP_DEFLATED)
        _os.replace(tmp_path, str(epub_path))
    except Exception:
        try:
            _os.unlink(tmp_path)
        except OSError:
            pass
        raise

    return {"ok": True, "path": cand_full, "title": title}



# === V68.6: حماية التعديلات في EPUB (نسخة احتياطية + كشف التعارض الخارجي) ===
_V68_6_MTIME_TRACKER: dict[str, float] = {}


def _v68_6_get_mtime(epub_path: Path) -> float:
    try:
        return epub_path.stat().st_mtime
    except OSError:
        return 0.0


def _v68_6_backup_epub(epub_path: Path) -> str:
    import datetime as _dt
    bdir = epub_path.parent / "_epub_backups"
    bdir.mkdir(parents=True, exist_ok=True)
    ts = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = bdir / f"{epub_path.stem}.bak_{ts}.epub"
    shutil.copy2(epub_path, dst)
    return str(dst)


def _v68_6_safe_save_epub(epub_path: Path, changes: dict, force: bool = False) -> dict:
    key = str(epub_path.resolve())
    cur_mtime = _v68_6_get_mtime(epub_path)
    last_mtime = _V68_6_MTIME_TRACKER.get(key)

    if (not force) and last_mtime and abs(cur_mtime - last_mtime) > 1.5:
        return {
            "ok": False,
            "conflict": True,
            "error": "تم تعديل ملف EPUB خارجياً (مثل Calibre أو Sigil) منذ فتحه. أعد الحفظ للتأكيد أو أعد تحميل الكتاب.",
        }

    backup_path = _v68_6_backup_epub(epub_path)
    res = _save_epub_changes(epub_path, changes)
    if res.get("ok"):
        _V68_6_MTIME_TRACKER[key] = _v68_6_get_mtime(epub_path)
        res["backup_path"] = backup_path
        res["summary"] = f"تم حفظ {len(changes)} ملف مع نسخة احتياطية تلقائية."
    return res
# === END V68.6 EPUB GUARD ===


def start_editor_server(epub_path: str | Path) -> tuple[ThreadingHTTPServer, str]:
    epub_p = Path(epub_path).resolve()
    if not epub_p.exists():
        raise FileNotFoundError(f"لم يتم العثور على الملف: {epub_p}")

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, obj: dict[str, Any], code: int = 200) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/":
                raw = _EDITOR_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if parsed.path == "/api/book":
                self._send_json(_inspect_epub_files(epub_p))
                return

            if parsed.path == "/api/file":
                qs = urllib.parse.parse_qs(parsed.query)
                rel = (qs.get("path") or [""])[0]
                try:
                    with zipfile.ZipFile(epub_p, "r") as zf:
                        txt = zf.read(rel).decode("utf-8", errors="replace")
                    self._send_json({"ok": True, "path": rel, "content": txt})
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, code=404)
                return

            # Serve embedded images/fonts if referenced
            rel_asset = urllib.parse.unquote(parsed.path.lstrip("/"))
            try:
                with zipfile.ZipFile(epub_p, "r") as zf:
                    match = next((n for n in zf.namelist() if n == rel_asset or n.endswith("/" + rel_asset)), None)
                    if match:
                        raw = zf.read(match)
                        ctype = mimetypes.guess_type(match)[0] or "application/octet-stream"
                        self.send_response(200)
                        self.send_header("Content-Type", ctype)
                        self.send_header("Content-Length", str(len(raw)))
                        self.end_headers()
                        self.wfile.write(raw)
                        return
            except Exception:
                pass
            self.send_error(404)

        def do_POST(self) -> None:
            if self.path == "/api/search":
                try:
                    ln = int(self.headers.get("Content-Length", "0") or 0)
                    raw_b = self.rfile.read(ln) if ln > 0 else b"{}"
                    q_txt = str((json.loads(raw_b.decode("utf-8", errors="replace")) or {}).get("q") or "")
                    return self._send_json(_v69_14_editor_search_book(epub_p, q_txt))
                except Exception as ex:
                    return self._send_json({"ok": False, "results": [], "error": str(ex)}, code=500)
            if self.path == "/api/qa_check":
                return self._send_json(_v69_14_editor_run_qa(epub_p))
            if self.path == "/api/open_simulator":
                return self._send_json(_v69_14_editor_open_simulator(epub_p))
            if self.path == "/api/add_cover":
                try:
                    import json as _json
                    import tkinter as _tk
                    from tkinter import filedialog as _fd
                    from epub_cover_helper import apply_optional_cover_to_epub

                    _root = _tk._default_root
                    _owns = False
                    if _root is None:
                        _root = _tk.Tk()
                        _root.withdraw()
                        _owns = True
                    try:
                        _img = _fd.askopenfilename(
                            title="اختر صورة الغلاف (JPG أو PNG)",
                            filetypes=[("Image Files", "*.jpg *.jpeg *.png")],
                            parent=_root
                        )
                    finally:
                        if _owns:
                            _root.destroy()

                    if not _img:
                        _payload = _json.dumps({"ok": False, "cancelled": True}, ensure_ascii=False).encode("utf-8")
                    else:
                        apply_optional_cover_to_epub(
                            epub_path=str(epub_path),
                            cover_image_path=_img,
                            output_epub_path=str(epub_path)
                        )
                        _payload = _json.dumps({"ok": True, "cover": Path(_img).name}, ensure_ascii=False).encode("utf-8")
                except Exception as _e:
                    import json as _json
                    _payload = _json.dumps({"ok": False, "error": str(_e)}, ensure_ascii=False).encode("utf-8")

                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(_payload)))
                self.end_headers()
                self.wfile.write(_payload)
                return

            if self.path == "/api/save":
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                try:
                    payload = json.loads(body.decode("utf-8"))
                    changes = payload.get("changes") or {}
                    force = bool(payload.get("force", False))
                    res = _v68_6_safe_save_epub(epub_p, changes, force=force)
                    self._send_json(res, code=200 if res.get("ok") else 400)
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, code=500)
                return
            if self.path == "/api/add_chapter":
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                try:
                    payload = json.loads(body.decode("utf-8"))
                    res = _v68_5_add_chapter_to_epub(
                        epub_p,
                        str(payload.get("ref_path") or ""),
                        str(payload.get("position") or "after"),
                        str(payload.get("title") or "فصل جديد"),
                    )
                    self._send_json(res, code=200 if res.get("ok") else 400)
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, code=500)
                return
            self.send_error(404)

    _V68_6_MTIME_TRACKER[str(epub_p.resolve())] = _v68_6_get_mtime(epub_p)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    _ACTIVE_SERVERS.append(server)
    return server, f"http://127.0.0.1:{port}/"


def launch_epub_editor(epub_path: str | Path) -> None:
    _, url = start_editor_server(epub_path)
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


def open_epub_editor_picker(parent) -> None:
    from tkinter import filedialog, messagebox
    chosen = filedialog.askopenfilename(
        parent=parent,
        title="اختر كتاب EPUB لفتحه في المحرر التفاعلي",
        filetypes=[("EPUB Books", "*.epub")],
    )
    if not chosen:
        return
    try:
        launch_epub_editor(chosen)
    except Exception as exc:
        messagebox.showerror("خطأ", f"تعذر فتح الكتاب في المحرر:\n{exc}", parent=parent)


def hook_epub_editor_tab(root) -> None:
    """Adds a clear, unclipped 'محرر EPUB' tab in the sidebar directly under 'محاكي EPUB'."""
    import tkinter as tk

    def _find_sim_btn(w):
        for ch in w.winfo_children():
            try:
                txt = str(ch.cget("text"))
                if "محاكي" in txt and "EPUB" in txt:
                    return ch
            except Exception:
                pass
            found = _find_sim_btn(ch)
            if found is not None:
                return found
        return None

    def _inject():
        if getattr(root, "_v63_epub_editor_hooked", False):
            return
        sim_btn = _find_sim_btn(root)
        if sim_btn is None:
            return
        root._v63_epub_editor_hooked = True
        parent = sim_btn.master

        # Tighten vertical spacing of existing sidebar items so nothing gets clipped by the bottom quota box
        for sibling in parent.winfo_children():
            try:
                pinfo = sibling.pack_info()
                if pinfo.get("side") in ("top", None):
                    sibling.pack_configure(pady=2)
                try:
                    cur_py = int(sibling.cget("pady"))
                    if cur_py > 5:
                        sibling.configure(pady=4)
                except Exception:
                    pass
            except Exception:
                pass

        try:
            fnt = sim_btn.cget("font")
        except Exception:
            fnt = ("Segoe UI", 10, "bold")

        ed_btn = tk.Button(
            parent,
            text="محرر EPUB",
            bg="#2d6a4f",
            fg="white",
            activebackground="#40916c",
            activeforeground="white",
            relief="flat",
            bd=0,
            cursor="hand2",
            font=fnt,
            pady=5,
            command=lambda r=root: open_epub_editor_picker(r),
        )
        try:
            pinfo = sim_btn.pack_info()
            ed_btn.pack(
                after=sim_btn,
                fill=pinfo.get("fill", "x"),
                padx=pinfo.get("padx", 10),
                pady=(3, 4),
            )
        except Exception:
            ed_btn.pack(fill="x", padx=10, pady=(3, 4))

    try:
        root.after(500, _inject)
    except Exception:
        pass


# === V68: إضافة فصل جديد (قبل/بعد) عبر كلك يمين + إضافة هامش وإعادة الترقيم التلقائي ===
_V68_PER_CHAPTER_NUMBERING = False
_V68_AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
_V68_EN_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def _v68_to_int(val: str) -> int:
    digits = re.sub(r"[^\d]", "", str(val or "").translate(_V68_EN_DIGITS))
    return int(digits) if digits else 0


def _v68_to_ar(n: int) -> str:
    return str(n).translate(_V68_AR_DIGITS)


def _v68_find_extracted_root(editor) -> Path | None:
    for attr in ("work_dir", "extract_dir", "extracted_dir", "epub_dir", "temp_dir", "book_dir", "root_dir"):
        val = getattr(editor, attr, None)
        if val:
            p = Path(val)
            if p.is_dir() and (p / "META-INF" / "container.xml").exists():
                return p
            if p.is_dir():
                for sub in p.rglob("content.opf"):
                    return sub.parent.parent if sub.parent.name.upper() == "EPUB" else sub.parent
    for d in getattr(editor, "__dict__", {}).values():
        if isinstance(d, (str, os.PathLike)):
            p = Path(d)
            if p.is_dir() and (p / "META-INF" / "container.xml").exists():
                return p
    return None


def _v68_find_opf_and_base(root_dir: Path) -> tuple[Path | None, Path]:
    opf = root_dir / "EPUB" / "content.opf"
    if opf.exists():
        return opf, opf.parent
    for cand in root_dir.rglob("content.opf"):
        return cand, cand.parent
    return None, root_dir


def _v68_next_chapter_filename(opf_parent: Path) -> str:
    existing = []
    for p in opf_parent.rglob("*.xhtml"):
        m = re.match(r"^chapter_(\d+)\.xhtml$", p.name, re.IGNORECASE)
        if m:
            existing.append(int(m.group(1)))
    nxt = (max(existing) + 1) if existing else 1
    while (opf_parent / f"chapter_{nxt:03d}.xhtml").exists():
        nxt += 1
    return f"chapter_{nxt:03d}.xhtml"


def _v68_register_chapter_in_opf_and_nav(opf_path: Path, rel_href: str, title: str, ref_href: str | None, position: str) -> None:
    import xml.etree.ElementTree as ET

    raw = opf_path.read_text(encoding="utf-8", errors="replace")
    ET.register_namespace("", "http://www.idpf.org/2007/opf")
    ET.register_namespace("dc", "http://purl.org/dc/elements/1.1/")
    root = ET.fromstring(raw.encode("utf-8"))
    ns = {"opf": "http://www.idpf.org/2007/opf"}

    manifest = root.find("opf:manifest", ns)
    spine = root.find("opf:spine", ns)
    if manifest is None or spine is None:
        return

    base_id = re.sub(r"[^a-zA-Z0-9_]", "_", Path(rel_href).stem)
    item_id = base_id
    existing_ids = {el.get("id", "") for el in manifest.findall("opf:item", ns)}
    k = 2
    while item_id in existing_ids:
        item_id = f"{base_id}_{k}"
        k += 1

    # Map existing href -> idref
    href_to_idref = {}
    for it in manifest.findall("opf:item", ns):
        h = (it.get("href") or "").replace("\\", "/")
        iid = it.get("id") or ""
        if h and iid:
            href_to_idref[h] = iid

    item_el = ET.Element("{http://www.idpf.org/2007/opf}item")
    item_el.set("id", item_id)
    item_el.set("href", rel_href.replace("\\", "/"))
    item_el.set("media-type", "application/xhtml+xml")
    manifest.append(item_el)

    itemref_el = ET.Element("{http://www.idpf.org/2007/opf}itemref")
    itemref_el.set("idref", item_id)

    target_idref = href_to_idref.get((ref_href or "").replace("\\", "/"))
    spine_children = list(spine)
    inserted = False
    if target_idref:
        for idx, ch in enumerate(spine_children):
            if ch.get("idref") == target_idref:
                pos_idx = idx if position == "before" else idx + 1
                spine.insert(pos_idx, itemref_el)
                inserted = True
                break
    if not inserted:
        spine.append(itemref_el)

    opf_path.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))

    # Update nav.xhtml if present
    nav_item = None
    for it in manifest.findall("opf:item", ns):
        if "nav" in (it.get("properties") or "").split():
            nav_item = it.get("href")
            break
    nav_path = (opf_path.parent / nav_item) if nav_item else (opf_path.parent / "nav.xhtml")
    if nav_path.exists():
        nraw = nav_path.read_text(encoding="utf-8", errors="replace")
        li_html = f'<li><a href="{rel_href.replace(chr(92), "/")}">{title}</a></li>'
        if li_html not in nraw and "</ol>" in nraw:
            nraw = nraw.replace("</ol>", "  " + li_html + "\n</ol>", 1)
            nav_path.write_text(nraw, encoding="utf-8")


def _v68_insert_chapter(editor, rel_target: str | None, position: str = "after") -> None:
    import tkinter as tk
    from tkinter import messagebox, simpledialog

    root_dir = _v68_find_extracted_root(editor)
    if not root_dir:
        messagebox.showwarning("تنبيه", "تعذر تحديد مجلد فك ضغط الكتاب الحالي.")
        return

    opf_path, opf_parent = _v68_find_opf_and_base(root_dir)
    if not opf_path:
        messagebox.showwarning("تنبيه", "تعذر العثور على ملف content.opf.")
        return

    pos_ar = "قبل" if position == "before" else "بعد"
    win = tk.Toplevel(getattr(editor, "master", None) or getattr(editor, "root", None))
    win.title(f"إضافة فصل جديد ({pos_ar} الفصل المحدد)")
    win.geometry("620x420")
    try:
        win.configure(bg="#f7f5f0")
    except Exception:
        pass

    tk.Label(win, text="عنوان الفصل الجديد:", anchor="e", bg="#f7f5f0", font=("Tahoma", 10, "bold")).pack(fill="x", padx=12, pady=(10, 2))
    title_var = tk.StringVar(value="فصل جديد")
    tk.Entry(win, textvariable=title_var, justify="right", font=("Tahoma", 10)).pack(fill="x", padx=12)

    body_frame = tk.Frame(win, bg="#f7f5f0")
    body_frame.pack(fill="both", expand=True, padx=12, pady=10)

    # Right: HTML/XHTML source | Left: Plain text
    left_box = tk.Frame(body_frame, bg="#f7f5f0")
    left_box.pack(side="left", fill="both", expand=True, padx=(0, 6))
    tk.Label(left_box, text="نص عادي (يسار):", anchor="e", bg="#f7f5f0", font=("Tahoma", 9, "bold")).pack(fill="x")
    plain_txt = tk.Text(left_box, wrap="word", font=("Traditional Arabic", 13))
    plain_txt.pack(fill="both", expand=True)

    right_box = tk.Frame(body_frame, bg="#f7f5f0")
    right_box.pack(side="right", fill="both", expand=True, padx=(6, 0))
    tk.Label(right_box, text="أو كود HTML / XHTML (يمين):", anchor="e", bg="#f7f5f0", font=("Tahoma", 9, "bold")).pack(fill="x")
    html_txt = tk.Text(right_box, wrap="word", font=("Consolas", 10))
    html_txt.pack(fill="both", expand=True)

    def _do_save():
        title = title_var.get().strip() or "فصل جديد"
        raw_html_in = html_txt.get("1.0", "end").strip()
        raw_plain_in = plain_txt.get("1.0", "end").strip()

        if raw_html_in:
            if "<html" in raw_html_in.lower():
                xhtml_content = raw_html_in
            else:
                xhtml_content = (
                    '<?xml version="1.0" encoding="utf-8"?>\n'
                    '<!DOCTYPE html>\n'
                    '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="ar" lang="ar" dir="rtl">\n'
                    '<head><meta charset="utf-8"/><title>' + title + '</title><link rel="stylesheet" type="text/css" href="style/book.css"/></head>\n'
                    '<body dir="rtl">\n' + raw_html_in + '\n</body>\n</html>\n'
                )
        else:
            paras = [ln.strip() for ln in raw_plain_in.splitlines() if ln.strip()]
            body_html = f"<h1>{title}</h1>\n" + "\n".join(f"<p>{p}</p>" for p in paras)
            xhtml_content = (
                '<?xml version="1.0" encoding="utf-8"?>\n'
                '<!DOCTYPE html>\n'
                '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="ar" lang="ar" dir="rtl">\n'
                '<head><meta charset="utf-8"/><title>' + title + '</title><link rel="stylesheet" type="text/css" href="style/book.css"/></head>\n'
                '<body dir="rtl">\n' + body_html + '\n</body>\n</html>\n'
            )

        fname = _v68_next_chapter_filename(opf_parent)
        new_file = opf_parent / fname
        new_file.write_text(xhtml_content, encoding="utf-8")

        ref_href = None
        if rel_target:
            rt = rel_target.replace("\\", "/")
            ref_href = rt[5:] if rt.lower().startswith("epub/") else rt
        _v68_register_chapter_in_opf_and_nav(opf_path, fname, title, ref_href, position)

        win.destroy()
        for fn_name in ("reload_files", "refresh_tree", "_load_files", "load_book_files", "refresh_file_list"):
            cb = getattr(editor, fn_name, None)
            if callable(cb):
                try:
                    cb()
                    break
                except Exception:
                    pass

    btn_row = tk.Frame(win, bg="#f7f5f0")
    btn_row.pack(fill="x", padx=12, pady=(0, 10))
    tk.Button(btn_row, text="إدراج الفصل", bg="#123d30", fg="#fff", relief="flat", padx=16, pady=5, command=_do_save).pack(side="right")
    tk.Button(btn_row, text="إلغاء", relief="flat", padx=12, pady=5, command=win.destroy).pack(side="left")


def _v68_renumber_footnotes_in_xhtml(xhtml: str, per_chapter: bool = _V68_PER_CHAPTER_NUMBERING) -> str:
    """Two-pass collision-free renumbering of noterefs and <aside epub:type="footnote"> blocks."""
    ref_pat = re.compile(
        r'(<a\b[^>]*epub:type="noteref"[^>]*href="#([^"]+)"[^>]*>)\s*<sup>\s*\(?[٠-٩0-9*]+\)?\s*</sup>\s*(</a>)',
        re.IGNORECASE,
    )
    matches = list(ref_pat.finditer(xhtml))
    if not matches:
        return xhtml

    # Extract existing aside blocks in order
    aside_pat = re.compile(
        r'(<aside\b[^>]*epub:type="footnote"[^>]*id="([^"]+)"[^>]*>)([\s\S]*?)(</aside>)',
        re.IGNORECASE,
    )
    asides_map: dict[str, tuple[str, str]] = {}
    for am in aside_pat.finditer(xhtml):
        asides_map[am.group(2)] = (am.group(3), am.group(4))

    ordered_ids: list[str] = []
    for m in matches:
        tid = m.group(2)
        if tid not in ordered_ids:
            ordered_ids.append(tid)

    # Pass 1: temporary non-colliding IDs
    temp_xhtml = xhtml
    for idx, old_id in enumerate(ordered_ids, 1):
        new_ref_id = f"fnref_tmp_{idx}"
        new_fn_id = f"fn_tmp_{idx}"
        temp_xhtml = re.sub(rf'id="{re.escape("fnref_" + old_id.replace("fn_", ""))}"', f'id="{new_ref_id}"', temp_xhtml)
        temp_xhtml = re.sub(rf'href="#{re.escape(old_id)}"', f'href="#{new_fn_id}"', temp_xhtml)
        temp_xhtml = re.sub(rf'id="{re.escape(old_id)}"', f'id="{new_fn_id}"', temp_xhtml)

    # Pass 2: final sequential IDs & labels
    final_xhtml = temp_xhtml
    reordered_asides: list[str] = []
    for idx, old_id in enumerate(ordered_ids, 1):
        lbl = f"({_v68_to_ar(idx)})"
        tmp_ref = f"fnref_tmp_{idx}"
        tmp_fn = f"fn_tmp_{idx}"
        fin_ref = f"fnref_{idx}"
        fin_fn = f"fn_{idx}"

        final_xhtml = re.sub(
            rf'(<a\b[^>]*href="#{re.escape(tmp_fn)}"[^>]*>)\s*<sup>[\s\S]*?</sup>\s*(</a>)',
            rf'\1<sup>{lbl}</sup>\2',
            final_xhtml,
            flags=re.IGNORECASE,
        )
        final_xhtml = final_xhtml.replace(f'id="{tmp_ref}"', f'id="{fin_ref}"').replace(f'id="{tmp_fn}"', f'id="{fin_fn}"').replace(f'href="#{tmp_fn}"', f'href="#{fin_fn}"')

        if old_id in asides_map:
            inner, close_tag = asides_map[old_id]
            inner_upd = re.sub(r'href="#[^"]+"', f'href="#{fin_ref}"', inner, count=1)
            inner_upd = re.sub(r'(<a\b[^>]*class="[^"]*fn-back[^"]*"[^>]*>)[^<]*(</a>)', rf'\g<1>{lbl}\2', inner_upd, count=1)
            reordered_asides.append(f'<aside class="footnote" epub:type="footnote" role="doc-footnote" id="{fin_fn}">{inner_upd}{close_tag}')

    if reordered_asides:
        sec_pat = re.compile(r'(<section\b[^>]*class="[^"]*footnotes[^"]*"[^>]*>)([\s\S]*?)(</section>)', re.IGNORECASE)
        if sec_pat.search(final_xhtml):
            final_xhtml = sec_pat.sub(lambda m: m.group(1) + "\n" + "\n".join(reordered_asides) + "\n" + m.group(3), final_xhtml, count=1)

    return final_xhtml


def _v68_add_footnote_dialog(editor) -> None:
    import tkinter as tk
    from tkinter import messagebox, simpledialog

    parent = getattr(editor, "master", None) or getattr(editor, "root", None)
    num_raw = simpledialog.askstring("إضافة هامش جديد", "أدخل رقم الهامش (مثال: 4 أو ٤):", initialvalue="1", parent=parent)
    if not num_raw:
        return
    target_pos = max(1, _v68_to_int(num_raw))
    note_txt = simpledialog.askstring("نص الهامش", "أدخل نص الهامش الجديد:", parent=parent)
    if not note_txt or not note_txt.strip():
        return
    note_txt = note_txt.strip()

    # Locate active HTML/Text widget
    html_widget = None
    for attr in ("html_text", "code_text", "editor_text", "txt_html", "text_html"):
        w = getattr(editor, attr, None)
        if w is not None and hasattr(w, "get") and hasattr(w, "insert"):
            html_widget = w
            break

    if html_widget is None:
        # Fallback: find first Tk Text widget
        def _find_txt(w):
            for ch in getattr(w, "winfo_children", lambda: [])():
                if getattr(ch, "winfo_class", lambda: "")() == "Text":
                    return ch
                r = _find_txt(ch)
                if r is not None:
                    return r
            return None
        html_widget = _find_txt(parent)

    if html_widget is None:
        messagebox.showwarning("تنبيه", "تعذر العثور على محرر الكود HTML.")
        return

    content = html_widget.get("1.0", "end-1c")
    ref_pat = re.compile(r'<a\b[^>]*epub:type="noteref"[^>]*href="#([^"]+)"[^>]*>[\s\S]*?</a>', re.IGNORECASE)
    refs = list(ref_pat.finditer(content))

    insert_idx = min(target_pos - 1, len(refs))
    ins_id = f"fn_insert_{target_pos}"
    ins_ref_id = f"fnref_insert_{target_pos}"
    new_ref_html = f'<a epub:type="noteref" role="doc-noteref" id="{ins_ref_id}" href="#{ins_id}" class="noteref"><sup>({_v68_to_ar(target_pos)})</sup></a>'

    if refs:
        if insert_idx < len(refs):
            pos_char = refs[insert_idx].end()
        else:
            pos_char = refs[-1].end()
        content = content[:pos_char] + new_ref_html + content[pos_char:]
    else:
        m_p = re.search(r"</p>", content, re.IGNORECASE)
        pos_char = m_p.start() if m_p else len(content)
        content = content[:pos_char] + new_ref_html + content[pos_char:]

    new_aside = (
        f'<aside class="footnote" epub:type="footnote" role="doc-footnote" id="{ins_id}">'
        f'<p><a class="fn-back" role="doc-backlink" href="#{ins_ref_id}">({_v68_to_ar(target_pos)})</a> {note_txt}</p>'
        f'</aside>'
    )

    sec_close = re.search(r"</section>", content, re.IGNORECASE)
    if sec_close:
        content = content[:sec_close.start()] + "\n" + new_aside + "\n" + content[sec_close.start():]
    else:
        sec_block = f'\n<section class="footnotes" epub:type="footnotes" role="doc-endnotes">\n{new_aside}\n</section>\n'
        b_close = re.search(r"</body>", content, re.IGNORECASE)
        if b_close:
            content = content[:b_close.start()] + sec_block + content[b_close.start():]
        else:
            content = content + sec_block

    content = _v68_renumber_footnotes_in_xhtml(content)
    html_widget.delete("1.0", "end")
    html_widget.insert("1.0", content)

    for fn_name in ("sync_from_html", "_sync_html_to_preview", "refresh_preview", "on_html_changed"):
        cb = getattr(editor, fn_name, None)
        if callable(cb):
            try:
                cb()
                break
            except Exception:
                pass


def _v68_attach_editor_features(editor) -> None:
    if getattr(editor, "_v68_attached", False):
        return
    editor._v68_attached = True

    import tkinter as tk

    # 1) Add "+ هامش" button to toolbar if present
    for attr in ("toolbar", "top_bar", "btn_bar", "tool_frame"):
        bar = getattr(editor, attr, None)
        if bar is not None and hasattr(bar, "winfo_children"):
            try:
                tk.Button(
                    bar,
                    text="+ هامش",
                    bg="#1b4332",
                    fg="#fff",
                    relief="flat",
                    padx=8,
                    pady=2,
                    command=lambda e=editor: _v68_add_footnote_dialog(e),
                ).pack(side="right", padx=3)
                break
            except Exception:
                pass

    # 2) Attach right-click context menu to file tree if present
    tree = None
    for attr in ("file_tree", "tree", "files_tree", "toc_tree"):
        w = getattr(editor, attr, None)
        if w is not None and hasattr(w, "bind"):
            tree = w
            break

    if tree is not None:
        def _on_tree_right_click(ev):
            try:
                row_id = tree.identify_row(ev.y)
                if row_id:
                    tree.selection_set(row_id)
                vals = tree.item(row_id, "values") if row_id else ()
                rel_target = str(vals[0]) if vals else ""
                if rel_target and not rel_target.lower().endswith((".xhtml", ".html")):
                    return
                menu = tk.Menu(tree, tearoff=0)
                menu.add_command(
                    label="إضافة فصل جديد قبل هذا الفصل",
                    command=lambda rt=rel_target: _v68_insert_chapter(editor, rt, "before"),
                )
                menu.add_command(
                    label="إضافة فصل جديد بعد هذا الفصل",
                    command=lambda rt=rel_target: _v68_insert_chapter(editor, rt, "after"),
                )
                menu.add_separator()
                menu.add_command(
                    label="إضافة هامش وإعادة الترقيم",
                    command=lambda: _v68_add_footnote_dialog(editor),
                )
                menu.tk_popup(ev.x_root, ev.y_root)
            except Exception:
                pass

        try:
            tree.bind("<Button-3>", _on_tree_right_click, add="+")
        except Exception:
            pass


# === V69.12: Ctrl+F Search Helper (متاح لربط شريط البحث في محرر EPUB) ===
def _v69_12_normalize_search_ar(s: str) -> str:
    s = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", str(s or ""))
    return s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي").replace("ة", "ه").lower()
# === END V69.12 SEARCH HELPER ===


# === V69.14-B: بحث كامل الكتاب + حماية معرّفات الهوامش والعناوين + فحص QA + فتح المحاكي ===
def _v69_14_strip_hl_marks(xhtml_text: str) -> str:
    return re.sub(r'<mark\b[^>]*class=["\'][^"\']*v6914-hl[^"\']*["\'][^>]*>([\s\S]*?)</mark>', r"\1", str(xhtml_text or ""), flags=re.IGNORECASE)


def _v69_14_extract_protected_ids(xhtml_text: str) -> set[str]:
    ids = set(re.findall(r'\bid\s*=\s*["\']((?:fn_|fnref_|h_)[^"\']+)["\']', str(xhtml_text or "")))
    hrefs = set(re.findall(r'href\s*=\s*["\'][^"\']*#((?:fn_|fnref_|h_)[^"\']+)["\']', str(xhtml_text or "")))
    return ids | {f"href:#{h}" for h in hrefs}


def _v69_14_editor_search_book(epub_path: Path, query: str) -> dict:
    import html as _h
    import zipfile as _zf
    norm_fn = globals().get("_v69_12_normalize_search_ar")
    q_norm = norm_fn(query).strip() if callable(norm_fn) else re.sub(r"[\u064B-\u065F\u0670\u0640]", "", str(query or "")).strip().lower()
    if not q_norm:
        return {"ok": True, "results": []}

    parts: list[str] = []
    for ch in q_norm:
        if ch.isspace():
            parts.append(r"\s+")
        elif ch == "ا":
            parts.append(r"[أإآاٱ][\u064B-\u065F\u0670\u0640]*")
        elif ch == "ي":
            parts.append(r"[يىی][\u064B-\u065F\u0670\u0640]*")
        elif ch == "ه":
            parts.append(r"[ةه][\u064B-\u065F\u0670\u0640]*")
        elif ch == "ك":
            parts.append(r"[كک][\u064B-\u065F\u0670\u0640]*")
        else:
            parts.append(re.escape(ch) + r"[\u064B-\u065F\u0670\u0640]*")
    rx = re.compile("".join(parts), flags=re.IGNORECASE)

    results: list[dict] = []
    try:
        with _zf.ZipFile(epub_path, "r") as z:
            for nm in z.namelist():
                if not nm.lower().endswith((".xhtml", ".html", ".htm")):
                    continue
                raw = z.read(nm).decode("utf-8", errors="replace")
                m_b = re.search(r"<body[^>]*>([\s\S]*?)</body>", raw, flags=re.IGNORECASE)
                plain = _h.unescape(re.sub(r"<[^>]+>", " ", m_b.group(1) if m_b else raw))
                plain = re.sub(r"\s+", " ", plain).strip()
                matches = list(rx.finditer(plain))
                if not matches:
                    continue
                first = matches[0]
                s0 = max(0, first.start() - 35)
                s1 = min(len(plain), first.end() + 55)
                snip = ("..." if s0 > 0 else "") + plain[s0:s1] + ("..." if s1 < len(plain) else "")
                title_fn = globals().get("_extract_title_from_xhtml")
                ttl = title_fn(raw, Path(nm).name) if callable(title_fn) else Path(nm).name
                results.append({
                    "path": nm,
                    "title": str(ttl or Path(nm).name),
                    "count": len(matches),
                    "snippet": _h.escape(snip, quote=False),
                })
    except Exception as ex:
        return {"ok": False, "results": [], "error": str(ex)}
    return {"ok": True, "results": results}


def _v69_14_editor_run_qa(epub_path: Path) -> dict:
    try:
        import epub_pro_suite as _eps
        fn = getattr(_eps, "_v69_14_validate_epub_package", None)
        if callable(fn):
            return fn(Path(epub_path))
    except Exception as ex:
        return {"passed": False, "errors": [f"تعذّر تحميل فاحص الحزمة: {ex}"], "warnings": [], "checks": [], "stats": {}}
    return {"passed": False, "errors": ["لم يتم تثبيت دالة الفحص في epub_pro_suite.py بعد."], "warnings": [], "checks": [], "stats": {}}


def _v69_14_editor_open_simulator(epub_path: Path) -> dict:
    import threading as _th
    try:
        import epub_pro_suite as _eps
        launcher = getattr(_eps, "launch_pro_epub_simulator", None)
        if not callable(launcher):
            return {"ok": False, "error": "محاكي EPUB المطوّر غير متاح."}
        _th.Thread(target=launcher, args=(Path(epub_path),), daemon=True).start()
        return {"ok": True}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


if "_clean_browser_spans" in globals() and not getattr(globals()["_clean_browser_spans"], "_v69_14_wrapped", False):
    _v69_14_orig_clean_spans = _clean_browser_spans

    def _clean_browser_spans(xhtml_text: str) -> str:
        return _v69_14_orig_clean_spans(_v69_14_strip_hl_marks(xhtml_text))

    _clean_browser_spans._v69_14_wrapped = True


if "_v68_6_safe_save_epub" in globals() and not getattr(globals()["_v68_6_safe_save_epub"], "_v69_14_wrapped", False):
    _v69_14_orig_safe_save = _v68_6_safe_save_epub

    def _v68_6_safe_save_epub(epub_path: Path, changes: dict, force: bool = False) -> dict:
        import zipfile as _zf
        clean_changes: dict = {}
        for k, v in (changes or {}).items():
            clean_changes[k] = _v69_14_strip_hl_marks(v) if isinstance(v, str) else v

        if not force and Path(epub_path).is_file():
            missing_all: list[str] = []
            try:
                with _zf.ZipFile(epub_path, "r") as z:
                    znames = set(z.namelist())
                    for fpath, new_txt in clean_changes.items():
                        if not isinstance(new_txt, str) or not fpath.lower().endswith((".xhtml", ".html", ".htm")):
                            continue
                        if fpath not in znames:
                            continue
                        old_txt = z.read(fpath).decode("utf-8", errors="replace")
                        lost = sorted(_v69_14_extract_protected_ids(old_txt) - _v69_14_extract_protected_ids(new_txt))
                        for lid in lost:
                            missing_all.append(f"{Path(fpath).name}:{lid}")
            except Exception:
                missing_all = []

            if missing_all:
                return {
                    "ok": False,
                    "needs_id_confirm": True,
                    "missing_ids": missing_all[:15],
                    "error": f"تم رصد حذف {len(missing_all)} معرّف رابط هامش أو عنوان (fn_/fnref_/h_) أثناء التعديل.",
                }

        res = _v69_14_orig_safe_save(epub_path, clean_changes, force=force)
        if isinstance(res, dict) and res.get("ok"):
            res["v6914_qa"] = _v69_14_editor_run_qa(Path(epub_path))
        return res

    _v68_6_safe_save_epub._v69_14_wrapped = True
# === END V69.14-B EDITOR BACKEND ===
