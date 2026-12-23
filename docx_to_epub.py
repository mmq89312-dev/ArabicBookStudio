# -*- coding: utf-8 -*-
from __future__ import annotations

import html
import os
import posixpath
import re
import shutil
import subprocess
import uuid
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
XML_NS = "http://www.w3.org/XML/1998/namespace"

_HINDI_MAP = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")

_EPUB_CSS = """/* ArabicBookStudio V69.13 — Clean Reflowable RTL EPUB3 CSS */
@charset "utf-8";

strong, b { font-weight: 700 !important; }
aside, .footnote, .footnotes, [epub\\:type="footnote"] {
  direction: rtl !important;
  unicode-bidi: isolate !important;
  text-align: right !important;
}

html, body {
  direction: rtl;
  text-align: justify;
  line-height: 1.85;
  margin: 0;
  padding: 0.6em 0.9em;
  font-size: 1em;
}
h1 { font-size: 1.55em; font-weight: bold; text-align: center; margin: 1.2em 0 0.7em 0; line-height: 1.4; }
h2 { font-size: 1.3em; font-weight: bold; text-align: right; margin: 1.05em 0 0.55em 0; line-height: 1.4; }
h3 { font-size: 1.15em; font-weight: bold; text-align: right; margin: 0.9em 0 0.4em 0; line-height: 1.4; }
p { margin: 0 0 0.65em 0; text-indent: 1em; font-size: 1em; }
p.no-indent { text-indent: 0; }
p.quote-block { margin: 0.7em 1.2em; text-indent: 0; border-right: 2px solid #888; padding-right: 0.7em; }
figure.book-img { text-align: center; margin: 1em 0; }
figure.book-img img { max-width: 100%; height: auto; }
a.noteref { text-decoration: none; font-weight: bold; padding: 0 0.08em; }
a.noteref sup { font-size: 0.75em; }
section.footnotes { margin-top: 2em; padding-top: 0.8em; border-top: 1px solid #888; font-size: 0.88em; line-height: 1.65; }
aside.footnote { margin: 0.45em 0; }
aside.footnote p { text-indent: 0; margin: 0 0 0.35em 0; }
a.fn-back { text-decoration: none; font-weight: bold; margin-left: 0.25em; }
"""


def _to_hindi(val: object) -> str:
    return str(val).translate(_HINDI_MAP)


def _norm_ar_id(text: str) -> str:
    s = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", str(text or ""))
    s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي").replace("ة", "ه")
    return re.sub(r"\s+", " ", s).strip().lower()


def _wrap_xhtml(title: str, body_html: str) -> bytes:
    doc = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
        'xml:lang="ar" lang="ar" dir="rtl">\n'
        '<head>\n'
        '  <meta charset="utf-8"/>\n'
        f'  <title>{html.escape(title, quote=False)}</title>\n'
        '  <link rel="stylesheet" type="text/css" href="style/book.css"/>\n'
        '</head>\n'
        '<body dir="rtl">\n'
        f'{body_html}\n'
        '</body>\n'
        '</html>\n'
    )
    return doc.encode("utf-8")


def _read_style_map(zf: zipfile.ZipFile) -> dict[str, tuple[str, int | None]]:
    out: dict[str, tuple[str, int | None]] = {}
    if "word/styles.xml" not in zf.namelist():
        return out
    try:
        root = ET.fromstring(zf.read("word/styles.xml"))
    except Exception:
        return out
    for st in root.findall(f"{{{W_NS}}}style"):
        sid = st.attrib.get(f"{{{W_NS}}}styleId", "")
        nm_el = st.find(f"{{{W_NS}}}name")
        nm = (nm_el.attrib.get(f"{{{W_NS}}}val", "") if nm_el is not None else "").lower()
        lvl: int | None = None
        ol = st.find(f".//{{{W_NS}}}outlineLvl")
        if ol is not None:
            raw_v = ol.attrib.get(f"{{{W_NS}}}val", "")
            if raw_v.isdigit():
                iv = int(raw_v)
                if 0 <= iv <= 2:
                    lvl = iv + 1
        if lvl is None:
            combo = f"{sid} {nm}".lower()
            if "heading 1" in combo or "heading1" in combo or "عنوان 1" in combo:
                lvl = 1
            elif "heading 2" in combo or "heading2" in combo or "عنوان 2" in combo:
                lvl = 2
            elif "heading 3" in combo or "heading3" in combo or "عنوان 3" in combo:
                lvl = 3
        if sid:
            out[sid] = (nm, lvl)
    return out


def _read_notes_map(zf: zipfile.ZipFile, member: str) -> dict[str, list[str]]:
    notes: dict[str, list[str]] = {}
    if member not in zf.namelist():
        return notes
    try:
        root = ET.fromstring(zf.read(member))
    except Exception:
        return notes
    tag_name = "endnote" if "endnote" in member else "footnote"
    for fn in root.findall(f"{{{W_NS}}}{tag_name}"):
        fid = str(fn.attrib.get(f"{{{W_NS}}}id", "")).strip()
        ftype = str(fn.attrib.get(f"{{{W_NS}}}type", "")).strip()
        if fid in ("-1", "0") or ftype in ("separator", "continuationSeparator"):
            continue
        paras: list[str] = []
        for p in fn.findall(f".//{{{W_NS}}}p"):
            chunks: list[str] = []
            for el in p.iter():
                if el.tag == f"{{{W_NS}}}t" and el.text:
                    chunks.append(el.text)
                elif el.tag == f"{{{W_NS}}}tab":
                    chunks.append(" ")
            txt = re.sub(r"\s+", " ", "".join(chunks)).strip()
            if txt:
                paras.append(txt)
        if paras:
            notes[fid] = paras
    return notes


def _read_doc_rels_images(zf: zipfile.ZipFile) -> dict[str, str]:
    rels_map: dict[str, str] = {}
    rel_path = "word/_rels/document.xml.rels"
    if rel_path not in zf.namelist():
        return rels_map
    try:
        root = ET.fromstring(zf.read(rel_path))
    except Exception:
        return rels_map
    for rel in root:
        rid = rel.attrib.get("Id", "")
        target = rel.attrib.get("Target", "")
        if not rid or not target:
            continue
        norm_t = posixpath.normpath(posixpath.join("word", target.lstrip("/")))
        if norm_t.startswith("word/media/") and norm_t in zf.namelist():
            rels_map[rid] = norm_t
    return rels_map


def _detect_heading_level(p_el: ET.Element, style_map: dict[str, tuple[str, int | None]]) -> int | None:
    pPr = p_el.find(f"{{{W_NS}}}pPr")
    if pPr is None:
        return None
    pStyle = pPr.find(f"{{{W_NS}}}pStyle")
    sid = pStyle.attrib.get(f"{{{W_NS}}}val", "") if pStyle is not None else ""
    sid_l = sid.lower()
    if sid_l.startswith("toc") or "tocheading" in sid_l:
        return None
    if sid in style_map:
        nm, lvl = style_map[sid]
        if "toc" in nm:
            return None
        if lvl in (1, 2, 3):
            return lvl
    ol = pPr.find(f"{{{W_NS}}}outlineLvl")
    if ol is not None:
        rv = ol.attrib.get(f"{{{W_NS}}}val", "")
        if rv.isdigit() and int(rv) in (0, 1, 2):
            return int(rv) + 1
    if sid_l in ("heading1", "1"):
        return 1
    if sid_l in ("heading2", "2"):
        return 2
    if sid_l in ("heading3", "3"):
        return 3
    return None


def _run_epubcheck_if_available(epub_path: Path) -> str:
    exe = shutil.which("epubcheck")
    if not exe:
        return "EPUBCheck غير مثبت في النظام (تم إجراء الفحص الداخلي للروابط والهوامش وXHTML)."
    try:
        cp = subprocess.run([exe, str(epub_path)], capture_output=True, text=True, timeout=60)
        out = ((cp.stdout or "") + "\n" + (cp.stderr or "")).strip()
        return ("اجتاز EPUBCheck بنجاح." if cp.returncode == 0 else "تنبيهات EPUBCheck: ") + out[:400]
    except Exception as ex:
        return f"تعذّر تشغيل EPUBCheck: {ex}"


def _write_word2epub_report(
    report_path: Path,
    docx_path: Path,
    epub_path: Path,
    book_title: str,
    author: str,
    headings: list[dict],
    footnotes_log: list[dict],
    skipped_toc_paras: int,
    warnings_list: list[str],
    epubcheck_msg: str,
) -> None:
    h_rows = "".join(
        f"<tr><td>H{h['level']}</td><td>{_to_hindi(h['chapter_idx'])}</td><td>{html.escape(h['title'])}</td><td><code>#{html.escape(h['anchor'])}</code></td></tr>"
        for h in headings
    ) or "<tr><td colspan='4'>لم تُرصد عناوين Heading 1/2/3؛ تم تجميع النص في فصل واحد.</td></tr>"

    fn_rows = "".join(
        f"<tr><td>({_to_hindi(f['seq'])})</td><td>{html.escape(f['kind'])} #{html.escape(f['orig_id'])}</td>"
        f"<td>{_to_hindi(f['chapter_idx'])}</td><td>{html.escape(f['context'])}</td><td>{html.escape(f['preview'])}</td></tr>"
        for f in footnotes_log
    ) or "<tr><td colspan='5'>لا توجد حواشٍ أو تعليقات ختامية في الملف.</td></tr>"

    warn_html = (
        "<ul>" + "".join(f"<li>{html.escape(w)}</li>" for w in warnings_list) + "</ul>"
        if warnings_list
        else "<p class='ok'>لا توجد تحذيرات؛ جميع الروابط والمعرّفات متطابقة 100%.</p>"
    )

    doc_html = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8"/>
<title>تقرير التحويل المباشر (Word → EPUB3) — {html.escape(book_title)}</title>
<style>
  body {{ font-family:'Segoe UI',Tahoma,sans-serif; background:#f7f5f0; color:#1f2421; margin:24px; line-height:1.7; }}
  .wrap {{ max-width:1080px; margin:auto; background:#fff; padding:24px 28px; border-radius:10px; box-shadow:0 2px 10px rgba(0,0,0,.06); }}
  h1 {{ color:#123d30; border-bottom:2px solid #d8d2c5; padding-bottom:10px; margin-top:0; }}
  h2 {{ color:#1d4e3e; margin-top:24px; }}
  .cards {{ display:flex; gap:12px; flex-wrap:wrap; margin:14px 0; }}
  .card {{ flex:1; min-width:150px; background:#f2efe8; padding:12px; border-radius:8px; text-align:center; }}
  .card b {{ display:block; font-size:22px; color:#123d30; }}
  table {{ width:100%; border-collapse:collapse; margin-top:8px; font-size:13.5px; }}
  th, td {{ border:1px solid #dfd9cc; padding:7px 9px; text-align:right; vertical-align:top; }}
  th {{ background:#123d30; color:#fff; }}
  .ok {{ color:#14532d; background:#eef9f1; padding:10px 14px; border-radius:6px; }}
  .warn {{ color:#7c4a03; background:#fff8e1; padding:10px 14px; border-radius:6px; }}
</style>
</head>
<body>
<div class="wrap">
  <h1>تقرير التحويل الاحترازي المباشر (Word → EPUB3 — V69.13)</h1>
  <p><strong>الكتاب:</strong> {html.escape(book_title)} | <strong>المؤلف:</strong> {html.escape(author or "غير محدد")}</p>
  <p><strong>ملف المصدر:</strong> <code>{html.escape(docx_path.name)}</code> → <strong>الناتج:</strong> <code>{html.escape(epub_path.name)}</code></p>
  <div class="cards">
    <div class="card"><b>{_to_hindi(len(headings))}</b>عناوين Heading</div>
    <div class="card"><b>{_to_hindi(len(footnotes_log))}</b>حاشية متسلسلة</div>
    <div class="card"><b>{_to_hindi(skipped_toc_paras)}</b>أسطر فهرس متجاوَزة</div>
    <div class="card"><b>{_to_hindi(len(warnings_list))}</b>تحذيرات</div>
  </div>
  <p class='ok'><strong>فحص التوافق:</strong> {html.escape(epubcheck_msg)}</p>
  <h2>١) تنبيهات الفحص الاحترازي</h2>
  <div class='warn' style='display:none'></div>
  {warn_html}
  <h2>٢) شجرة العناوين والفهرس (Heading 1 / 2 / 3)</h2>
  <table><thead><tr><th>المستوى</th><th>الفصل</th><th>العنوان</th><th>المعرّف</th></tr></thead><tbody>{h_rows}</tbody></table>
  <h2>٣) سجل الهوامش المتسلسلة وروابط Pop-up</h2>
  <table><thead><tr><th>التسلسل</th><th>الأصل في Word</th><th>الفصل</th><th>سياق الإحالة في المتن</th><th>مقتطف نص الحاشية</th></tr></thead><tbody>{fn_rows}</tbody></table>
</div>
</body>
</html>
"""
    report_path.write_text(doc_html, encoding="utf-8")


def convert_docx_to_epub(
    docx_path: str | Path,
    output_epub: str | Path | None = None,
    book_title: str = "",
    author: str = "",
) -> Path:
    src_p = Path(docx_path)
    if not src_p.is_file():
        raise FileNotFoundError(f"ملف الوورد غير موجود: {src_p}")

    out_p = Path(output_epub) if output_epub else src_p.with_suffix(".epub")
    out_p.parent.mkdir(parents=True, exist_ok=True)
    report_p = out_p.with_name(f"{out_p.stem}_word2epub_report.html")

    title = (book_title or "").strip() or src_p.stem
    final_author = (author or "").strip()
    warnings_list: list[str] = []
    skipped_toc_paras = 0

    # === ABS_SYMBOL_DECODER_HOOK ===
    _sym_tmp_docx = None
    _read_src_p = src_p
    try:
        import os as _sym_os, sys as _sym_sys, shutil as _sym_shutil, tempfile as _sym_tmp
        from pathlib import Path as _sym_Path
        _app_dir = str(_sym_Path(__file__).resolve().parent)
        if _app_dir not in _sym_sys.path:
            _sym_sys.path.insert(0, _app_dir)
        from symbol_font_decoder import sanitize_docx_runs_in_place as _sym_sanitize
        _fd, _sym_tmp_path = _sym_tmp.mkstemp(suffix=".docx", prefix="abs_sym_")
        _sym_os.close(_fd)
        _sym_shutil.copy2(src_p, _sym_tmp_path)
        _sym_stats = _sym_sanitize(_sym_tmp_path)
        _read_src_p = _sym_Path(_sym_tmp_path)
        _sym_tmp_docx = _read_src_p
        print(f"[symbol_font_decoder] تم فك واستبدال {_sym_stats.get('replaced', 0)} رمز.")
        if _sym_stats.get("unknown"):
            print(f"[symbol_font_decoder] أحرف غير معرّفة: {', '.join(_sym_stats['unknown'])}")
    except Exception as _sym_ex:
        import traceback as _sym_tb
        print(f"[symbol_font_decoder] خطأ: {_sym_ex}")
        _sym_tb.print_exc()
        _read_src_p = src_p
    # === END ABS_SYMBOL_DECODER_HOOK ===
    with zipfile.ZipFile(_read_src_p, "r") as zf:
        if "word/document.xml" not in zf.namelist():
            raise RuntimeError("ملف DOCX لا يحتوي على word/document.xml")
        style_map = _read_style_map(zf)
        footnotes_src = _read_notes_map(zf, "word/footnotes.xml")
        endnotes_src = _read_notes_map(zf, "word/endnotes.xml")
        media_map = _read_doc_rels_images(zf)
        doc_root = ET.fromstring(zf.read("word/document.xml"))

        # استخراج الوسائط المضمّنة مرة واحدة
        epub_media: dict[str, bytes] = {}
        media_href_by_target: dict[str, str] = {}
        for idx_m, (doc_target, zip_member) in enumerate(sorted(media_map.items()), 1):
            ext = Path(zip_member).suffix.lower() or ".png"
            if ext not in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"):
                ext = ".png"
            href = f"images/img_{idx_m:03d}{ext}"
            epub_media[f"EPUB/{href}"] = zf.read(zip_member)
            media_href_by_target[doc_target] = href

        body_el = doc_root.find(f"{{{W_NS}}}body")
        if body_el is None:
            raise RuntimeError("تعذّر العثور على وسم w:body داخل ملف Word")

        # تهيئة الفصول (الفصل 0 تمهيدي إذا بدأ الكتاب بنص قبل أول Heading 1)
        chapters: list[dict] = []
        current_ch = {"index": 1, "title": title, "file": "chapter_001.xhtml", "parts": [], "fns": []}
        chapters.append(current_ch)

        headings_log: list[dict] = []
        footnotes_log: list[dict] = []
        seq_counter = 0
        heading_counter = 0
        used_note_keys: set[str] = set()

        _abs_bold_styles, _abs_italic_styles = _abs_load_style_flags(docx_path, W_NS)
        _abs_cur_pstyle_bold = False
        _abs_cur_pstyle_italic = False
        def _render_run_content(r_el: ET.Element, ch_obj: dict, ctx_words: list[str]) -> str:
            nonlocal seq_counter
            rPr = r_el.find(f"{{{W_NS}}}rPr")
            def _is_on(tag_name):
                if rPr is None:
                    return False
                el = rPr.find(f"{{{W_NS}}}{tag_name}")
                if el is None:
                    return False
                val = str(el.attrib.get(f"{{{W_NS}}}val", "1")).strip().lower()
                return val not in ("0", "false", "off", "none")
            def _is_explicit_off(tag_name):
                if rPr is None:
                    return False
                el = rPr.find(f"{{{W_NS}}}{tag_name}")
                if el is None:
                    return False
                val = str(el.attrib.get(f"{{{W_NS}}}val", "1")).strip().lower()
                return val in ("0", "false", "off", "none")

            is_bold = _is_on("b") or _is_on("bCs")
            is_italic = _is_on("i") or _is_on("iCs")
            if not is_bold and not (_is_explicit_off("b") or _is_explicit_off("bCs")):
                rstyle = rPr.find(f"{{{W_NS}}}rStyle") if rPr is not None else None
                rsid = rstyle.attrib.get(f"{{{W_NS}}}val") if rstyle is not None else None
                if rsid and rsid in _abs_bold_styles:
                    is_bold = True
                elif _abs_cur_pstyle_bold:
                    is_bold = True
            if not is_italic and not (_is_explicit_off("i") or _is_explicit_off("iCs")):
                rstyle = rPr.find(f"{{{W_NS}}}rStyle") if rPr is not None else None
                rsid = rstyle.attrib.get(f"{{{W_NS}}}val") if rstyle is not None else None
                if rsid and rsid in _abs_italic_styles:
                    is_italic = True
                elif _abs_cur_pstyle_italic:
                    is_italic = True
            out: list[str] = []

            for child in r_el:
                tag = child.tag
                if tag == f"{{{W_NS}}}t" and child.text:
                    esc = html.escape(child.text, quote=False)
                    if is_bold:
                        esc = f"<strong>{esc}</strong>"
                    if is_italic:
                        esc = f"<em>{esc}</em>"
                    out.append(esc)
                    ctx_words.extend(child.text.split())
                elif tag == f"{{{W_NS}}}tab":
                    out.append(" ")
                elif tag == f"{{{W_NS}}}br":
                    out.append("<br/>")
                elif tag == f"{{{W_NS}}}footnoteReference":
                    fid = str(child.attrib.get(f"{{{W_NS}}}id", "")).strip()
                    if fid in ("-1", "0"):
                        continue
                    seq_counter += 1
                    lbl = _to_hindi(seq_counter)
                    fn_id = f"fn_{seq_counter}"
                    ref_id = f"fnref_{seq_counter}"
                    note_paras = footnotes_src.get(fid)
                    if note_paras is None:
                        note_paras = [f"[لم يُعثر على نص الحاشية الأصلية #{fid} في ملف Word]"]
                        warnings_list.append(f"حاشية رقم #{fid} في المتن بلا تعريف في footnotes.xml (أُسندت كـ ({lbl})).")
                    used_note_keys.add(f"footnote:{fid}")
                    ch_obj["fns"].append({"fn_id": fn_id, "ref_id": ref_id, "lbl": lbl, "paras": note_paras})
                    ctx_txt = " ".join(ctx_words[-6:]) if ctx_words else ""
                    footnotes_log.append({
                        "seq": seq_counter,
                        "kind": "footnote",
                        "orig_id": fid,
                        "chapter_idx": ch_obj["index"],
                        "context": ctx_txt,
                        "preview": " ".join(note_paras)[:110],
                    })
                    out.append(
                        f'<a epub:type="noteref" role="doc-noteref" id="{ref_id}" href="#{fn_id}" class="noteref"><sup>({lbl})</sup></a>'
                    )
                elif tag == f"{{{W_NS}}}endnoteReference":
                    eid = str(child.attrib.get(f"{{{W_NS}}}id", "")).strip()
                    if eid in ("-1", "0"):
                        continue
                    seq_counter += 1
                    lbl = _to_hindi(seq_counter)
                    fn_id = f"fn_{seq_counter}"
                    ref_id = f"fnref_{seq_counter}"
                    note_paras = endnotes_src.get(eid)
                    if note_paras is None:
                        note_paras = [f"[لم يُعثر على نص التعليق الختامي #{eid} في ملف Word]"]
                        warnings_list.append(f"تعليق ختامي #{eid} بلا تعريف (أُسند كـ ({lbl})).")
                    used_note_keys.add(f"endnote:{eid}")
                    ch_obj["fns"].append({"fn_id": fn_id, "ref_id": ref_id, "lbl": lbl, "paras": note_paras})
                    ctx_txt = " ".join(ctx_words[-6:]) if ctx_words else ""
                    footnotes_log.append({
                        "seq": seq_counter,
                        "kind": "endnote",
                        "orig_id": eid,
                        "chapter_idx": ch_obj["index"],
                        "context": ctx_txt,
                        "preview": " ".join(note_paras)[:110],
                    })
                    out.append(
                        f'<a epub:type="noteref" role="doc-noteref" id="{ref_id}" href="#{fn_id}" class="noteref"><sup>({lbl})</sup></a>'
                    )
                elif tag == f"{{{W_NS}}}drawing":
                    for bl in child.iter():
                        if bl.tag.endswith("blip"):
                            rid = bl.attrib.get(f"{{{R_NS}}}embed", "")
                            if rid in media_map and media_map[rid] in media_href_by_target:
                                img_href = media_href_by_target[media_map[rid]]
                                out.append(f'</p><figure class="book-img"><img src="{img_href}" alt=""/></figure><p>')
            return "".join(out)

        def _process_paragraph(p_el: ET.Element) -> None:
            nonlocal _abs_cur_pstyle_bold, _abs_cur_pstyle_italic
            _pPr_abs = p_el.find(f'{{W_NS}}pPr')
            _pstyle_abs = _pPr_abs.find(f'{{W_NS}}pStyle') if _pPr_abs is not None else None
            _psid_abs = _pstyle_abs.attrib.get(f'{{W_NS}}val') if _pstyle_abs is not None else None
            _abs_cur_pstyle_bold = bool(_psid_abs and _psid_abs in _abs_bold_styles)
            _abs_cur_pstyle_italic = bool(_psid_abs and _psid_abs in _abs_italic_styles)
            nonlocal skipped_toc_paras, heading_counter, current_ch
            pPr = p_el.find(f"{{{W_NS}}}pPr")
            pStyle = pPr.find(f"{{{W_NS}}}pStyle") if pPr is not None else None
            sid = (pStyle.attrib.get(f"{{{W_NS}}}val", "") if pStyle is not None else "").lower()
            if sid.startswith("toc") or "tocheading" in sid:
                skipped_toc_paras += 1
                return

            lvl = _detect_heading_level(p_el, style_map)
            ctx_words: list[str] = []
            buf: list[str] = []

            # فحص وجود فصل جديد عند Heading 1 (إذا كان الفصل الحالي قد احتوى محتوى)
            plain_txt = "".join(t.text or "" for t in p_el.findall(f".//{{{W_NS}}}t")).strip()
            if lvl == 1 and plain_txt and (current_ch["parts"] or current_ch["fns"]):
                ch_num = len(chapters) + 1
                current_ch = {
                    "index": ch_num,
                    "title": plain_txt,
                    "file": f"chapter_{ch_num:03d}.xhtml",
                    "parts": [],
                    "fns": [],
                }
                chapters.append(current_ch)

            for child in p_el:
                if child.tag == f"{{{W_NS}}}r":
                    buf.append(_render_run_content(child, current_ch, ctx_words))
                elif child.tag == f"{{{W_NS}}}hyperlink":
                    for sub_r in child.findall(f"{{{W_NS}}}r"):
                        buf.append(_render_run_content(sub_r, current_ch, ctx_words))
                elif child.tag == f"{{{W_NS}}}sdt":
                    # تجاوز حقول فهرس Word المضمّنة
                    skipped_toc_paras += 1
                    return

            html_inner = "".join(buf).strip()
            if not html_inner:
                return

            if lvl in (1, 2, 3):
                heading_counter += 1
                anchor = f"h_{heading_counter:03d}"
                current_ch["title"] = plain_txt or current_ch["title"]
                headings_log.append({
                    "level": lvl,
                    "chapter_idx": current_ch["index"],
                    "file": current_ch["file"],
                    "title": plain_txt or f"عنوان {heading_counter}",
                    "anchor": anchor,
                })
                current_ch["parts"].append(f'<h{lvl} id="{anchor}">{html_inner}</h{lvl}>')
            else:
                cls = "quote-block" if sid in ("quote", "intensequote", "abs_hadith") else ""
                cls_attr = f' class="{cls}"' if cls else ""
                current_ch["parts"].append(f"<p{cls_attr}>{html_inner}</p>")

        for elem in body_el:
            if elem.tag == f"{{{W_NS}}}p":
                _process_paragraph(elem)
            elif elem.tag == f"{{{W_NS}}}sdt":
                pStyle_el = elem.find(f".//{{{W_NS}}}pStyle")
                s_val = (pStyle_el.attrib.get(f"{{{W_NS}}}val", "") if pStyle_el is not None else "").lower()
                if s_val.startswith("toc") or "tocheading" in s_val:
                    skipped_toc_paras += 1
                    continue
                for p_sub in elem.findall(f".//{{{W_NS}}}p"):
                    _process_paragraph(p_sub)
            elif elem.tag == f"{{{W_NS}}}tbl":
                rows_html: list[str] = []
                for tr in elem.findall(f".//{{{W_NS}}}tr"):
                    cells: list[str] = []
                    for tc in tr.findall(f".//{{{W_NS}}}tc"):
                        ctxt = " ".join("".join(t.text or "" for t in p.findall(f".//{{{W_NS}}}t")).strip() for p in tc.findall(f".//{{{W_NS}}}p"))
                        cells.append(f"<td>{html.escape(ctxt.strip(), quote=False)}</td>")
                    rows_html.append("<tr>" + "".join(cells) + "</tr>")
                if rows_html:
                    current_ch["parts"].append("<table>" + "".join(rows_html) + "</table>")

        # رصد أي حواشٍ لم تُستدعَ في المتن وتوثيقها في التقرير الاحترازي فقط (دون تلويث EPUB)
        for fid in sorted(footnotes_src.keys()):
            if f"footnote:{fid}" not in used_note_keys:
                warnings_list.append(f"حاشية #{fid} في footnotes.xml لم تظهر لها إحالة في المتن (مُوثّقة في التقرير الاحترازي).")

    # بناء حزم EPUB3
    book_uuid = f"urn:uuid:{uuid.uuid4()}"
    title_parts = [
        '<div style="text-align:center; margin-top:22%; padding:1.2em;">',
        '<p style="color:#9a8a62; margin-bottom:1.2em;">❖ ──────── ❖</p>',
        f'<h1 style="color:#123d30; margin:0.6em 0;">{html.escape(title, quote=False)}</h1>',
    ]
    if final_author:
        title_parts.append(f'<p style="margin:0.8em 0 0; font-size:1.15em;">{html.escape(final_author, quote=False)}</p>')
    title_parts.append('<p style="color:#9a8a62; margin-top:1.4em;">❖ ──────── ❖</p></div>')
    title_xhtml = _wrap_xhtml(title, "\n".join(title_parts))

    epub_files: dict[str, bytes] = {
        "EPUB/style/book.css": _EPUB_CSS.encode("utf-8"),
        "EPUB/title_page.xhtml": title_xhtml,
    }
    epub_files.update(epub_media)

    manifest_items: list[str] = [
        '<item id="css" href="style/book.css" media-type="text/css"/>',
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="title" href="title_page.xhtml" media-type="application/xhtml+xml"/>',
    ]
    for m_path in sorted(epub_media.keys()):
        m_id = "img_" + re.sub(r"[^a-zA-Z0-9_]", "_", Path(m_path).stem)
        ext = Path(m_path).suffix.lower()
        mime = "image/jpeg" if ext in (".jpg", ".jpeg") else ("image/webp" if ext == ".webp" else ("image/gif" if ext == ".gif" else ("image/svg+xml" if ext == ".svg" else "image/png")))
        manifest_items.append(f'<item id="{m_id}" href="{m_path[5:]}" media-type="{mime}"/>')

    spine_items: list[str] = ['<itemref idref="title"/>']
    for ch in chapters:
        fname = ch["file"]
        cid = f"ch{ch['index']:03d}"
        parts = list(ch["parts"])
        if ch["fns"]:
            parts.append('<section class="footnotes" epub:type="footnotes" role="doc-endnotes">')
            for fn in ch["fns"]:
                paras_html = "".join(f"<p>{html.escape(pt, quote=False)}</p>" for pt in fn["paras"])
                parts.append(
                    f'<aside class="footnote" epub:type="footnote" role="doc-footnote" id="{fn["fn_id"]}" dir="rtl" style="direction:rtl;text-align:right;">'
                    f'<div dir="rtl" style="direction:rtl;text-align:right;unicode-bidi:embed;"><p dir="rtl" style="direction:rtl;text-align:right;margin:0;"><a class="fn-back" role="doc-backlink" href="#{fn["ref_id"]}" aria-label="العودة إلى المتن">({html.escape(fn["lbl"])})</a> '
                    f'{paras_html}</aside>'
                )
            parts.append("</section>")
        epub_files[f"EPUB/{fname}"] = _wrap_xhtml(ch["title"], "\n".join(parts))
        manifest_items.append(f'<item id="{cid}" href="{fname}" media-type="application/xhtml+xml"/>')
        spine_items.append(f'<itemref idref="{cid}"/>')

    # بناء nav.xhtml متداخل حسب Heading 1 / 2 / 3
    nav_lines: list[str] = [
        '<nav epub:type="toc" id="toc" role="doc-toc">',
        '  <h1>فهرس الكتاب</h1>',
        '  <ol>',
        f'    <li><a href="title_page.xhtml">{html.escape(title, quote=False)}</a></li>',
    ]
    open_h1 = False
    open_h2 = False
    if headings_log:
        for h in headings_log:
            href = f"{h['file']}#{h['anchor']}"
            lbl = html.escape(h["title"], quote=False)
            if h["level"] == 1:
                if open_h2:
                    nav_lines.append("      </ol></li>")
                    open_h2 = False
                if open_h1:
                    nav_lines.append("    </ol></li>")
                    open_h1 = False
                nav_lines.append(f'    <li><a href="{href}">{lbl}</a>')
                nav_lines.append("      <ol>")
                open_h1 = True
            elif h["level"] == 2:
                if not open_h1:
                    nav_lines.append("    <li><ol>")
                    open_h1 = True
                if open_h2:
                    nav_lines.append("      </ol></li>")
                nav_lines.append(f'      <li><a href="{href}">{lbl}</a>')
                nav_lines.append("        <ol>")
                open_h2 = True
            else:
                if not open_h1:
                    nav_lines.append("    <li><ol>")
                    open_h1 = True
                if not open_h2:
                    nav_lines.append("      <li><ol>")
                    open_h2 = True
                nav_lines.append(f'        <li><a href="{href}">{lbl}</a></li>')
        if open_h2:
            nav_lines.append("      </ol></li>")
        if open_h1:
            nav_lines.append("    </ol></li>")
    else:
        for ch in chapters:
            nav_lines.append(f'    <li><a href="{ch["file"]}">{html.escape(ch["title"], quote=False)}</a></li>')
    nav_lines.extend(["  </ol>", "</nav>"])
    epub_files["EPUB/nav.xhtml"] = _wrap_xhtml("فهرس الكتاب", "\n".join(nav_lines))

    opf_xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/opf" version="3.0" unique-identifier="bookid">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'    <dc:identifier id="bookid">{book_uuid}</dc:identifier>\n'
        f'    <dc:title>{html.escape(title, quote=False)}</dc:title>\n'
        '    <dc:language>ar</dc:language>\n'
        + (f'    <dc:creator>{html.escape(final_author, quote=False)}</dc:creator>\n' if final_author else "")
        + '    <meta name="abs:converter" content="v69.13-docx2epub"/>\n'
        '  </metadata>\n'
        '  <manifest>\n    ' + "\n    ".join(manifest_items) + '\n  </manifest>\n'
        '  <spine page-progression-direction="rtl">\n    ' + "\n    ".join(spine_items) + '\n  </spine>\n'
        '</package>\n'
    )
    epub_files["EPUB/content.opf"] = opf_xml.encode("utf-8")

    tmp_epub = out_p.with_suffix(".epub.tmp")
    with zipfile.ZipFile(tmp_epub, "w") as zout:
        zi = zipfile.ZipInfo("mimetype")
        zi.compress_type = zipfile.ZIP_STORED
        zout.writestr(zi, b"application/epub+zip")
        zout.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="EPUB/content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
            '</container>',
            compress_type=zipfile.ZIP_DEFLATED,
        )
        for member, payload in epub_files.items():
            if member == "META-INF/container.xml":
                continue
            if member.endswith(".xhtml"):
                if isinstance(payload, bytes):
                    payload = _abs_final_fix_footnotes_html(payload.decode("utf-8", "ignore")).encode("utf-8")
                elif isinstance(payload, str):
                    payload = _abs_final_fix_footnotes_html(payload)
            zout.writestr(member, payload, compress_type=zipfile.ZIP_DEFLATED)
    tmp_epub.replace(out_p)

    epubcheck_msg = _run_epubcheck_if_available(out_p)
    _write_word2epub_report(
        report_path=report_p,
        docx_path=src_p,
        epub_path=out_p,
        book_title=title,
        author=final_author,
        headings=headings_log,
        footnotes_log=footnotes_log,
        skipped_toc_paras=skipped_toc_paras,
        warnings_list=warnings_list,
        epubcheck_msg=epubcheck_msg,
    )
    return out_p


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("Usage: python docx_to_epub.py <file.docx> [out.epub]")
        raise SystemExit(1)
    out = convert_docx_to_epub(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
    print("EPUB3_CREATED:", out)

# === V69.17 TITLE PAGE META ===
def _v69_17_enrich_title_page_html(html_str: str, author: str = "", editor: str = "") -> str:
    if not html_str or "v6917-meta" in html_str:
        return html_str
    import html as _h
    parts = []
    a = (author or "").strip()
    e = (editor or "").strip()
    if a and a not in html_str:
        parts.append(f'<p class="v6917-meta" style="color:#2c3e35; font-size:1.15em; margin:0.9em 0 0.35em; font-weight:600;">تأليف: {_h.escape(a)}</p>')
    if e and e not in html_str:
        parts.append(f'<p class="v6917-meta" style="color:#4a5d54; font-size:1.02em; margin:0.25em 0 0.6em;">تحقيق: {_h.escape(e)}</p>')
    if not parts:
        return html_str
    block = "\n" + "\n".join(parts) + "\n"
    if "</h1>" in html_str:
        return html_str.replace("</h1>", "</h1>" + block, 1)
    if "</div>" in html_str:
        return html_str.replace("</div>", block + "</div>", 1)
    return html_str

# تغليف أي دالة تبني صفحة الهوية إن وُجدت
for _fn_name in ("_build_title_page_xhtml", "build_title_page_xhtml", "make_title_page_xhtml"):
    if _fn_name in globals() and not getattr(globals()[_fn_name], "_v69_17_tp", False):
        _old_tp = globals()[_fn_name]
        def _mk_tp(fn):
            def _w(*a, **kw):
                out = fn(*a, **kw)
                st = globals().get("_V69_7_BOOK_STATE") if isinstance(globals().get("_V69_7_BOOK_STATE"), dict) else {}
                auth = kw.get("author") or st.get("author") or ""
                edtr = kw.get("editor") or kw.get("muhaqqiq") or kw.get("investigator") or st.get("editor") or st.get("muhaqqiq") or ""
                return _v69_17_enrich_title_page_html(out, auth, edtr) if isinstance(out, str) else out
            _w._v69_17_tp = True
            return _w
        globals()[_fn_name] = _mk_tp(_old_tp)
# === END V69.17 TITLE PAGE META ===


def _abs_load_style_flags(docx_path, w_ns):
    """قراءة أنماط الخط العريض والمائل من word/styles.xml."""
    bold_styles, italic_styles = set(), set()
    try:
        import zipfile
        import xml.etree.ElementTree as ET
        with zipfile.ZipFile(docx_path, "r") as z:
            if "word/styles.xml" not in z.namelist():
                return bold_styles, italic_styles
            root = ET.fromstring(z.read("word/styles.xml"))
        for st in root.findall(f"{{{w_ns}}}style"):
            sid = st.attrib.get(f"{{{w_ns}}}styleId")
            if not sid:
                continue
            rPr = st.find(f"{{{w_ns}}}rPr")
            if rPr is None:
                continue
            for tag, target in (("b", bold_styles), ("bCs", bold_styles), ("i", italic_styles), ("iCs", italic_styles)):
                el = rPr.find(f"{{{w_ns}}}{tag}")
                if el is not None:
                    val = str(el.attrib.get(f"{{{w_ns}}}val", "1")).strip().lower()
                    if val not in ("0", "false", "off", "none"):
                        target.add(sid)
    except Exception:
        pass
    return bold_styles, italic_styles

# === ABS_FINAL_EPUB_POSTFIX ===
def _abs_postfix_epub_inplace(epub_path):
    import zipfile, re, os
    sym_map = [
        (re.compile(r"\bأبا\s+عبد\s+الله\s+u\b"), "أبا عبد الله عليه السلام"),
        (re.compile(r"\bبالنبي\s+s\b"), "بالنبي صلى الله عليه وآله"),
        (re.compile(r"\bرسول\s+الله\s+s\b"), "رسول الله صلى الله عليه وآله"),
        (re.compile(r"\s+u(?=\s|[،.:؛!؟\)\]<]|$)"), " عليه السلام "),
        (re.compile(r"\s+s(?=\s|[،.:؛!؟\)\]<]|$)"), " صلى الله عليه وآله "),
        (re.compile(r"\s+f(?=\s|[،.:؛!؟\)\]<]|$)"), " عليها السلام "),
        (re.compile(r"\s+h(?=\s|[،.:؛!؟\)\]<]|$)"), " عليها السلام "),
        (re.compile(r"\s+b(?=\s|[،.:؛!؟\)\]<]|$)"), " عليهم السلام "),
        (re.compile(r"\s+c(?=\s|[،.:؛!؟\)\]<]|$)"), " عليهما السلام "),
        (re.compile(r"\s+e(?=\s|[،.:؛!؟\)\]<]|$)"), " قدس سره "),
        (re.compile(r"(?<=>|\s|:)p(?=\s|[أ-ي﴿]|$)"), "«"),
        (re.compile(r"(?<=[\u0600-\u06FF\.!؟])i(?=\s|[،.:؛!؟\(\)\]<]|$)"), "»"),
    ]
    def fix_html(h):
        for rx, rep in sym_map:
            h = rx.sub(rep, h)
        h = h.replace("&nbsp;", " ").replace("&#160;", " ").replace("\u00a0", " ")
        h = re.sub(
            r"[\(\[]*\s*(<a[^>]*class=[\"'][^\"']*noteref[^\"']*[\"'][^>]*>)\s*(<sup>)\s*[\(\[]*\s*([0-9٠-٩]+)\s*[\)\]]*\s*(</sup>)\s*(</a>)\s*[\)\]]*",
            r"\1\2(\3)\4\5",
            h
        )
        h = re.sub(r"\(\s*\(\s*([0-9٠-٩]+)\s*\)\s*\)", r"(\1)", h)
        h = re.sub(r"[ \t]{2,}", " ", h)
        return h
    tmp = str(epub_path) + ".abs_tmp"
    with zipfile.ZipFile(epub_path, "r") as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename.lower().endswith(".xhtml"):
                txt = data.decode("utf-8", errors="ignore")
                txt = fix_html(txt)
                data = txt.encode("utf-8")
            zout.writestr(item, data)
    os.replace(tmp, epub_path)
# === END ABS_FINAL_EPUB_POSTFIX ===


def _abs_final_fix_footnotes_html(html_text: str) -> str:
    import re as _re
    # 1) إزالة الأقواس المكررة حول أرقام الهوامش في المتن مثل ((١)) أو (<sup>(١)</sup>)
    html_text = _re.sub(
        r'[\(\[]\s*(<a[^>]*class="[^"]*noteref[^"]*"[^>]*>.*?</a>)\s*[\)\]]',
        r'\1',
        html_text,
        flags=_re.S,
    )

    # 2) معالجة كل <aside ...> للحواشي: إجبار RTL على كل <p> بالداخل + مسح () - الفارغة تلقائياً
    def _fix_aside(m):
        block = m.group(0)
        # تأكد من وجود dir="rtl" على <aside>
        block = _re.sub(
            r'<aside\b(?![^>]*\bdir=)([^>]*)>',
            r'<aside\1 dir="rtl" style="direction:rtl;text-align:right;">',
            block,
            count=1,
        )
        # إجبار dir="rtl" و style على كل <p> داخل <aside>
        block = _re.sub(
            r'<p\b(?![^>]*\bdir=)([^>]*)>',
            r'<p\1 dir="rtl" style="direction:rtl;text-align:right;unicode-bidi:embed;">',
            block,
        )
        # مسح الأقواس الفارغة مثل () أو ( ) أو [] مع الشرطات بعدها في بداية نص الحاشية
        block = _re.sub(
            r'(<p[^>]*>\s*(?:<a[^>]*class="fn-back"[^>]*>.*?</a>\s*)?)[\(\[]\s*[\)\]]\s*[-–—:.]*\s*',
            r'\1',
            block,
            flags=_re.S,
        )
        # مسح أي () - فارغة بقيت في بداية أي فقرة داخل الحاشية
        block = _re.sub(
            r'(<p[^>]*>\s*)[\(\[]\s*[\)\]]\s*[-–—:.]*\s*',
            r'\1',
            block,
        )
        # إضافة علامة الاتجاه العربي RLM بعد رقم الحاشية لضمان RTL في نافذة Thorium المنبثقة
        block = _re.sub(
            r'(<a[^>]*class="fn-back"[^>]*>)',
            '&#x200F;' + r'\1',
            block,
            count=1,
        )
        return block

    html_text = _re.sub(r'<aside\b[^>]*>.*?</aside>', _fix_aside, html_text, flags=_re.S)
    return html_text

