# -*- coding: utf-8 -*-
"""
ArabicBookStudio V67.4 — Publication-Grade A5 RTL DOCX & Reflowable EPUB3 Exporter
- Conditional TOC: Full original book TOC (Word native TOC + EPUB nav/toc_page) ONLY for full-book runs;
  omitted cleanly for partial page ranges (e.g. _p67-p75).
- Upgraded Arabic Word Typography: mirror margins, title page / range banner, running header & Arabic page
  numbers, true RTL styles (Normal, Headings, ABS_Hadith, ABS_Quran, borderless 2-col RTL poetry tables),
  native bottom-of-page footnotes (word/footnotes.xml) with strict ECMA-376 OOXML ordering.
- Enhanced footnote promotion, cross-page continuation stitching, and running-header stripping.
"""
from __future__ import annotations

import os

import copy
import difflib
import html
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
_EN_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_PERSIAN_CHAR_MAP = str.maketrans({
    "\u06cc": "\u064a",  # ی -> ي
    "\u06a9": "\u0643",  # ک -> ك
    "\u06d2": "\u064a",  # ے -> ي
    "\u06c0": "\u0629",  # ۀ -> ة
})
_CYRILLIC_AR_MAP = {
    "\u043c": "\u0645",  # м -> م
    "\u0430": "\u0627",  # а -> ا
}
_PRES_FORM_RE = re.compile(r"[\ufb50-\ufdff\ufe70-\ufefc]")
_FN_REF_TOKEN_RE = re.compile(r"(\([٠-٩0-9]{1,3}\)|(?<=[\u0600-\u06ff\w])\*(?!\*))")
_STAR_NOTE_BLOCK_RE = re.compile(r"^\s*\(\s*\*\s*\)\s*(.+)$", re.DOTALL)
_INLINE_FN_BLOCK_RE = re.compile(r"^\s*[\(\[]\s*([٠-٩0-9]{1,3})\s*[\)\]]\s+(.{25,})$", re.DOTALL)
_CORRUPTED_FIVE_RE = re.compile(r"([٠-٩0-9]{2,3})\s*هـ\s+هـ?(?=[\s،.\-؛:()\[\]«»]|$)")
_DIACRITICS_STRIP_RE = re.compile(r"[\u064b-\u065f\u0670\u0640]")
_WORD_TOKEN_RE = re.compile(r"[\u0621-\u064a]+")
_TOC_LINE_RE = re.compile(r"^(.*?)(?:[\.\u2026ـ\-\s]{2,}|\s+)([٠-٩0-9]{1,4})\s*$")

_CONT_SIGNALS = (
    "وهو في ", "انظر ", "أخرجه ", "ورواه ", "رواه ", "ورجاله ثقات", "بسنده",
    "في آخر الحديث", "مروي أيضاً", "جميع مصنفاته", "عن الأعمش",
    "كفاية الطالب", "مجمع الزوائد", "تذكرة الخواص", "فرائد السمطين",
    "ذخائر العقبى", "مرقاة المفاتيح", "رواية أمّ", "رواية أم ",
    "فيكون في حجرك", "إلى آخر الحديث", "عن ابن عباس",
    "وفي نور العين", "في تاريخ دمشق", "في مقتل الحسين", "في مصنفه",
    "في سيرته", "قال: فضج الناس", "قال: فقتل ", "قال: فقُتل ",
)
_CONT_STARTERS = (
    "حدثنا ", "حدثني ", "أخبرنا ", "أخبرني ", "أنبأنا ", "قال علي ",
    "أبو بكرة،", "أبو بكرة ", "هاشم،", "ثم القمي ", "الحافظ،", "الجريري،",
)
_FN_PROMOTE_CUES = (
    "قال ", "قالت ", "في ", "انظر ", "رواه ", "ورواه ", "حدثنا ", "أخبرنا ",
    "أنبأنا ", "هذا النص", "النص ", "الحديث ", "تتمة ", "تكملة ", "مقتل الحسين",
)
_SPLIT_FN_STARTERS = ("قال:", "قالت:", "وبعده ", "وفي رواية", "ثم قال", "ثمّ قال", "وهو في ")
_SAME_PAGE_FN_CUES = ("فسئل عن ذلك", "فقيل:", "فصعد المنبر", "قال: ثم", "قال: ثمّ")
_ISNAD_KEYWORDS = ("حدثنا", "حدثني", "أخبرنا", "أخبرني", "أنبأنا")

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
XML_NS = "http://www.w3.org/XML/1998/namespace"


def _to_en_int(s: str) -> str:
    return re.sub(r"[^\d]", "", str(s or "").translate(_EN_DIGITS))


def _to_ar_num(n: int | str) -> str:
    return str(n).translate(_AR_DIGITS)


def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _strip_diac(s: str) -> str:
    return _DIACRITICS_STRIP_RE.sub("", s)


def normalize_arabic_text(s: Any) -> str:
    t = _XML_ILLEGAL_RE.sub("", str(s or ""))
    t = t.translate(_PERSIAN_CHAR_MAP)

    if _PRES_FORM_RE.search(t):
        t = _PRES_FORM_RE.sub(lambda m: unicodedata.normalize("NFKC", m.group(0)), t)

    for bad_ch, good_ch in _CYRILLIC_AR_MAP.items():
        if bad_ch in t:
            t = re.sub(
                rf"(?<=[\u0600-\u06ff]){re.escape(bad_ch)}|{re.escape(bad_ch)}(?=[\u0600-\u06ff])",
                good_ch,
                t,
            )

    t = re.sub(r"«\s+", "«", t)
    t = re.sub(r"\s+»", "»", t)
    t = re.sub(r"﴿\s+", "﴿", t)
    t = re.sub(r"\s+﴾", "﴾", t)
    t = re.sub(r"([\u0600-\u06ff\]])(\([٠-٩0-9]{1,3}\))", r"\1 \2", t)
    t = re.sub(r"[ \t]{2,}", " ", t)
    return t.strip()


def repair_corrupted_hijri_five(text: str) -> tuple[str, int]:
    cnt = 0

    def _repl(m: re.Match) -> str:
        nonlocal cnt
        cnt += 1
        num = m.group(1)
        five = "5" if num.isascii() else "٥"
        return f"{num}{five} هـ"

    return _CORRUPTED_FIVE_RE.sub(_repl, text), cnt


def _find_best_audit_diff(folder: Path, book_stem: str) -> Path | None:
    if not folder.exists():
        return None
    base_stem = re.sub(r"_p\d+-p\d+$", "", book_stem)
    cands = [
        p for p in folder.glob("*audit_diff*.html")
        if book_stem in p.name or base_stem in p.name
    ]
    if not cands:
        return None
    cands.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return cands[0]


def _has_new_duplicate_phrase(orig: str, fixed: str) -> bool:
    dup_re = re.compile(r"\b([\u0621-\u064a]{2,}(?:\s+[\u0621-\u064a]{2,})?)\s+\1\b")
    o_dups = set(dup_re.findall(_strip_diac(orig)))
    f_dups = set(dup_re.findall(_strip_diac(fixed)))
    return bool(f_dups - o_dups)


def _has_wild_lexical_substitution(orig: str, fixed: str) -> bool:
    o_words = _WORD_TOKEN_RE.findall(_strip_diac(orig))
    f_words = _WORD_TOKEN_RE.findall(_strip_diac(fixed))
    sm = difflib.SequenceMatcher(None, o_words, f_words)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "replace" and (i2 - i1) == 1 and (j2 - j1) == 1:
            w1, w2 = o_words[i1], f_words[j1]
            if len(w1) >= 4 and len(w2) >= 4:
                if difflib.SequenceMatcher(None, w1, w2).ratio() < 0.58:
                    return True
    return False


def _audit_reject_reason(orig: str, fixed: str) -> str | None:
    if not orig or not fixed or orig == fixed:
        return "empty_or_same"
    if abs(len(fixed) - len(orig)) / max(1, len(orig)) > 0.14:
        return "len_ratio>14%"
    fn_pat = re.compile(r"\([٠-٩0-9]{1,3}\)")
    if len(fn_pat.findall(orig)) != len(fn_pat.findall(fixed)):
        return "fn_marker_count_changed"
    if orig.count("﴿") != fixed.count("﴿") or orig.count("﴾") != fixed.count("﴾"):
        return "quran_brackets_changed"
    if orig.count("[") == orig.count("]") and (orig.count("[") != fixed.count("[") or orig.count("]") != fixed.count("]")):
        return "editorial_square_brackets_altered"
    if orig.count("(") == orig.count(")") and (orig.count("(") != fixed.count("(") or orig.count(")") != fixed.count(")")):
        return "editorial_round_brackets_altered"
    o_nums = re.findall(r"[0-9]+", orig.translate(_EN_DIGITS))
    f_nums = re.findall(r"[0-9]+", fixed.translate(_EN_DIGITS))
    if o_nums != f_nums:
        return "numbers_or_year_changed"
    if _has_new_duplicate_phrase(orig, fixed):
        return "duplicate_word_hallucination"
    if _has_wild_lexical_substitution(orig, fixed):
        return "lexical_substitution_blocked"
    return None


def _safe_replace_in_text(target: str, orig: str, fixed: str) -> tuple[str, bool]:
    if _audit_reject_reason(orig, fixed) is not None:
        return target, False
    if orig in target:
        return target.replace(orig, fixed, 1), True
    if _norm_ws(target) == _norm_ws(orig):
        return fixed, True
    return target, False


def apply_audit_diff_fixes(
    pages_data: list[dict],
    diff_html_path: Path | None,
    blocked_log: list[dict] | None = None,
) -> int:
    if not diff_html_path or not diff_html_path.exists():
        return 0
    raw = diff_html_path.read_text(encoding="utf-8", errors="replace")
    row_re = re.compile(
        r"<tr>\s*<td>(.*?)</td>\s*<td>(.*?)</td>\s*<td[^>]*class=[\"']orig[\"'][^>]*>(.*?)</td>\s*<td[^>]*class=[\"']fixed[\"'][^>]*>(.*?)</td>\s*</tr>",
        re.IGNORECASE | re.DOTALL,
    )
    pages_by_num = {_to_en_int(str(p.get("page_number", ""))): p for p in pages_data}
    applied = 0

    for m in row_re.finditer(raw):
        pnum = _to_en_int(html.unescape(re.sub(r"<[^>]+>", "", m.group(1))))
        kind = html.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
        orig = html.unescape(re.sub(r"<[^>]+>", "", m.group(3))).strip()
        fixed = html.unescape(re.sub(r"<[^>]+>", "", m.group(4))).strip()

        pg = pages_by_num.get(pnum)
        if not pg:
            continue
        rej = _audit_reject_reason(orig, fixed)
        if rej is not None:
            if blocked_log is not None and rej != "empty_or_same":
                blocked_log.append({
                    "page": pnum,
                    "kind": kind,
                    "reason": rej,
                    "orig": orig[:110],
                    "fixed": fixed[:110],
                })
            continue

        if "هامش" in kind:
            fn_num = _to_en_int(kind)
            for fn in pg.get("footnote_items") or []:
                if fn_num and _to_en_int(str(fn.get("num", ""))) != fn_num:
                    continue
                new_t, ok = _safe_replace_in_text(str(fn.get("text", "")), orig, fixed)
                if ok:
                    fn["text"] = new_t
                    applied += 1
                    break
        else:
            for blk in pg.get("blocks") or []:
                new_t, ok = _safe_replace_in_text(str(blk.get("text", "")), orig, fixed)
                if ok:
                    blk["text"] = new_t
                    applied += 1
                    break

    return applied


def _ends_mid_sentence(text: str) -> bool:
    t = str(text or "").strip()
    if not t:
        return False
    return not t.endswith((".", "؟", "!", "»", "”", '"', "…", "﴾", "؛", ":"))


def _is_unpunctuated_fn_end(text: str) -> bool:
    t = str(text or "").strip()
    if not t:
        return False
    if re.search(r"بسنده\s+عن\.?$", t):
        return True
    if t.endswith(("،", ",", ":", "؛")):
        return True
    if re.search(r"(?:^|\s)(?:بن|ابن|عن|أخبرني|أخبرنا|حدثني|حدثنا|أنبأنا|قال|قالت|فقلتُ?|بابويه|أم|أبي|أبيه|اللهم|رأس|فاحتلز|فاحتاز|عبد الله)$", t):
        return True
    if not t.endswith((".", "؟", "!", "»", "”", '"', "…", ")")):
        return True
    return False


def _is_pure_isnad_block(text: str) -> bool:
    t = str(text or "").strip()
    if not t:
        return False
    hits = sum(1 for kw in _ISNAD_KEYWORDS if kw in t)
    return hits >= 2 and "عن " in t


def _looks_like_fn_continuation(text: str) -> bool:
    t = str(text or "").strip()
    if not t:
        return False
    if any(sig in t for sig in _CONT_SIGNALS):
        return True
    if any(t.startswith(st) for st in _CONT_STARTERS):
        return True
    if _is_pure_isnad_block(t):
        return True
    return False


def _detect_partial_range(pages: list[dict], stem: str) -> tuple[bool, int | None, int | None]:
    nums: list[int] = []
    for pg in pages:
        if pg.get("page_type") == "blank":
            continue
        ns = _to_en_int(str(pg.get("page_number", "")))
        if ns:
            nums.append(int(ns))
    p_min = min(nums) if nums else None
    p_max = max(nums) if nums else None
    by_name = bool(re.search(r"_p\d+-p\d+", stem, re.IGNORECASE))
    by_start = (p_min is not None and p_min > 5)
    return (by_name or by_start), p_min, p_max


def _extract_scanned_toc_entries(pages: list[dict]) -> list[dict[str, Any]]:
    """Extracts original printed Table of Contents entries from scanned page_type=='toc' pages."""
    entries: list[dict[str, Any]] = []
    skip_titles = {"الفهرس", "فهرس", "فهرس الموضوعات", "فهرس الكتاب", "المحتويات", "الموضوع", "الصفحة", "الموضوع الصفحة"}

    for pg in pages:
        if pg.get("page_type") != "toc":
            continue
        raw_lines: list[str] = []
        for blk in pg.get("blocks") or []:
            txt = str(blk.get("text", "")).strip()
            if not txt:
                continue
            for ln in txt.splitlines():
                ln_c = _norm_ws(ln)
                if ln_c:
                    raw_lines.append(ln_c)

        for ln in raw_lines:
            if ln in skip_titles:
                continue
            m = _TOC_LINE_RE.match(ln)
            if m:
                title = re.sub(r"[\.\u2026ـ\-]+$", "", m.group(1)).strip()
                p_en = _to_en_int(m.group(2))
                if title and title not in skip_titles and len(title) >= 2:
                    entries.append({"title": title, "page_num": p_en, "level": 1})
            elif len(ln) <= 75 and not ln.isdigit():
                entries.append({"title": ln, "page_num": "", "level": 1})

    return entries


def prepare_and_clean_pages(
    raw_pages: list[dict],
    diff_html_path: Path | None = None,
) -> tuple[list[dict], dict[str, Any]]:
    pages = copy.deepcopy(raw_pages)
    blocked_audit_edits: list[dict] = []
    audit_applied = apply_audit_diff_fixes(pages, diff_html_path, blocked_log=blocked_audit_edits)

    # 1) Normalize text, repair corrupted 'هـ ه' dates, & extract (*) symbol notes
    star_moved = 0
    dates_repaired = 0
    for pg in pages:
        pg.setdefault("footnote_items", [])
        clean_blocks = []
        for blk in pg.get("blocks") or []:
            btype = str(blk.get("type", "paragraph")).lower()
            txt = normalize_arabic_text(blk.get("text", ""))
            txt, _dc1 = repair_corrupted_hijri_five(txt)
            dates_repaired += _dc1
            if not txt:
                continue
            m_star = _STAR_NOTE_BLOCK_RE.match(txt)
            if m_star and btype not in ("h1", "h2", "h3"):
                pg["footnote_items"].insert(0, {"num": "*", "text": normalize_arabic_text(m_star.group(1))})
                star_moved += 1
                continue
            blk["type"] = btype
            blk["text"] = txt
            clean_blocks.append(blk)
        pg["blocks"] = clean_blocks

        clean_fns = []
        for fn in pg.get("footnote_items") or []:
            ftxt = normalize_arabic_text(fn.get("text", ""))
            ftxt, _dc2 = repair_corrupted_hijri_five(ftxt)
            dates_repaired += _dc2
            fnum = str(fn.get("num", "")).strip()
            m_star_fn = _STAR_NOTE_BLOCK_RE.match(ftxt)
            if m_star_fn:
                fnum = "*"
                ftxt = normalize_arabic_text(m_star_fn.group(1))
            if ftxt:
                clean_fns.append({"num": fnum, "text": ftxt})
        pg["footnote_items"] = clean_fns

    # 1.2) V67.4: Promote leaked numbered footnote blocks (e.g. p68 "(٧) قال الطبراني...") into footnote_items
    inline_fns_promoted = 0
    for p_idx, pg in enumerate(pages):
        if pg.get("page_type") in ("blank", "toc", "cover", "cataloging"):
            continue
        existing_fn_nums = {_to_en_int(str(f.get("num", ""))) for f in (pg.get("footnote_items") or [])}
        # Collect body refs on this page and immediately preceding page
        nearby_refs: set[str] = set()
        for q_idx in (p_idx, p_idx - 1):
            if 0 <= q_idx < len(pages):
                for b in pages[q_idx].get("blocks") or []:
                    for rm in _FN_REF_TOKEN_RE.finditer(b.get("text", "")):
                        en = _to_en_int(rm.group(0))
                        if en:
                            nearby_refs.add(en)

        kept_blocks = []
        for blk in pg.get("blocks") or []:
            if blk.get("type") in ("h1", "h2", "h3", "poetry"):
                kept_blocks.append(blk)
                continue
            m_in = _INLINE_FN_BLOCK_RE.match(blk["text"])
            if m_in:
                raw_n = m_in.group(1).strip()
                en_n = _to_en_int(raw_n)
                rest_t = m_in.group(2).strip()
                has_cue = any(rest_t.startswith(c) or c in rest_t[:90] for c in _FN_PROMOTE_CUES)
                if en_n and en_n not in existing_fn_nums and (en_n in nearby_refs or has_cue):
                    pg["footnote_items"].append({"num": raw_n, "text": rest_t})
                    existing_fn_nums.add(en_n)
                    inline_fns_promoted += 1
                    continue
            kept_blocks.append(blk)
        pg["blocks"] = kept_blocks

    # 1.5) Drop body blocks that literally duplicate a footnote on the same page
    duplicate_blocks_removed = 0
    for pg in pages:
        fn_norms = [_norm_ws(_strip_diac(fn["text"])) for fn in (pg.get("footnote_items") or []) if len(fn.get("text", "")) >= 35]
        if not fn_norms:
            continue
        kept = []
        for blk in pg.get("blocks") or []:
            if blk.get("type") in ("h1", "h2", "h3"):
                kept.append(blk)
                continue
            b_norm = _norm_ws(_strip_diac(blk.get("text", "")))
            is_dup = False
            if len(b_norm) >= 35:
                for f_norm in fn_norms:
                    if b_norm == f_norm or b_norm in f_norm or difflib.SequenceMatcher(None, b_norm, f_norm).ratio() >= 0.85:
                        is_dup = True
                        break
            if is_dup:
                duplicate_blocks_removed += 1
            else:
                kept.append(blk)
        pg["blocks"] = kept

    # 2) Strip repeated running headers or mid-sentence headings (works in partial ranges too)
    known_meta_titles = {
        _norm_ws(str((pg.get("meta") or {}).get("book_title", "")))
        for pg in pages
        if str((pg.get("meta") or {}).get("book_title", "")).strip()
    }
    seen_headings: set[str] = set()
    headers_removed = 0
    prev_body_text = ""

    for pg in pages:
        if pg.get("page_type") == "blank":
            continue
        blocks = pg.get("blocks") or []
        if blocks and blocks[0].get("type") in ("h1", "h2", "h3"):
            h_txt = _norm_ws(blocks[0].get("text", ""))
            is_divider = len(blocks) == 1
            if not is_divider and pg.get("page_type") == "body":
                second_txt = str(blocks[1].get("text", "")).strip()
                is_new_major_start = second_txt.startswith(("بسم الله", "الحمد لله"))
                second_looks_mid = ("..." in second_txt[:22]) or second_txt.startswith("…")
                looks_running = (
                    h_txt in seen_headings
                    or h_txt in known_meta_titles
                    or (second_looks_mid and not is_new_major_start)
                    or (_ends_mid_sentence(prev_body_text) and not is_new_major_start)
                )
                if looks_running:
                    blocks.pop(0)
                    pg["blocks"] = blocks
                    headers_removed += 1
                else:
                    seen_headings.add(h_txt)
            else:
                seen_headings.add(h_txt)

        for blk in pg.get("blocks") or []:
            if blk.get("type") in ("h1", "h2", "h3"):
                seen_headings.add(_norm_ws(blk.get("text", "")))
        body_candidates = [b["text"] for b in (pg.get("blocks") or []) if b.get("type") not in ("h1", "h2", "h3")]
        if body_candidates:
            prev_body_text = body_candidates[-1]

    # 2.5) Deterministically attach explicit 'footnote_continuation' blocks
    explicit_conts = 0
    prev_fn_target = None
    for pg in pages:
        if pg.get("page_type") == "blank":
            continue
        kept_b = []
        for b in pg.get("blocks") or []:
            if b.get("type") == "footnote_continuation" and prev_fn_target is not None:
                prev_fn_target["text"] = (prev_fn_target["text"].rstrip() + " " + b["text"].lstrip()).strip()
                explicit_conts += 1
            else:
                kept_b.append(b)
        pg["blocks"] = kept_b
        if pg.get("footnote_items"):
            prev_fn_target = pg["footnote_items"][-1]

    # 3) Conservatively stitch overflowing footnote continuations across pages (and same-page leaked citation tails)
    stitched_conts = 0
    non_blank_indices = [i for i, pg in enumerate(pages) if pg.get("page_type") not in ("blank", "toc")]
    for pos in range(len(non_blank_indices) - 1):
        p_cur = pages[non_blank_indices[pos]]
        p_nxt = pages[non_blank_indices[pos + 1]]
        cur_fns = p_cur.get("footnote_items") or []
        if not cur_fns:
            continue
        last_fn = cur_fns[-1]
        fn_unpunct = _is_unpunctuated_fn_end(last_fn["text"])

        nxt_blocks = p_nxt.get("blocks") or []
        if len(nxt_blocks) < 2:
            continue

        last_ref_idx = -1
        for bi, b in enumerate(nxt_blocks):
            if _FN_REF_TOKEN_RE.search(b["text"]):
                last_ref_idx = bi

        kept_blocks = []
        for bi, b in enumerate(nxt_blocks):
            is_after_body = (last_ref_idx >= 0 and bi > last_ref_idx) or (last_ref_idx == -1 and bi == len(nxt_blocks) - 1)
            b_txt = b["text"]
            short_tail = fn_unpunct and (last_ref_idx >= 0 and bi > last_ref_idx) and (len(b_txt) <= 45)
            is_cont_content = (
                (fn_unpunct and (_looks_like_fn_continuation(b_txt) or short_tail))
                or (not fn_unpunct and _is_pure_isnad_block(b_txt))
            )
            can_move = (
                is_after_body
                and b.get("type") not in ("h1", "h2", "h3", "poetry")
                and not _FN_REF_TOKEN_RE.search(b_txt)
                and is_cont_content
            )
            if can_move:
                sep = " " if not last_fn["text"].endswith(" ") else ""
                last_fn["text"] = f"{last_fn['text']}{sep}{b_txt}".strip()
                stitched_conts += 1
            else:
                kept_blocks.append(b)
        p_nxt["blocks"] = kept_blocks

    # 3.5) V67.4: Catch leaked same-page footnote narration tail (e.g. p71 block "قال: ولما أتى... وقال: اللهم")
    for pg in pages:
        if pg.get("page_type") in ("blank", "toc"):
            continue
        fns = pg.get("footnote_items") or []
        blks = pg.get("blocks") or []
        if not fns or len(blks) < 2:
            continue
        last_ref_idx = -1
        for bi, b in enumerate(blks):
            if _FN_REF_TOKEN_RE.search(b["text"]):
                last_ref_idx = bi
        if last_ref_idx < 0 or not _ends_mid_sentence(blks[last_ref_idx]["text"]):
            continue
        kept_b = []
        for bi, b in enumerate(blks):
            b_txt = b["text"]
            if (
                bi > last_ref_idx
                and b.get("type") not in ("h1", "h2", "h3", "poetry")
                and not _FN_REF_TOKEN_RE.search(b_txt)
                and b_txt.startswith(("قال:", "قالت:"))
                and any(cue in b_txt for cue in _SAME_PAGE_FN_CUES)
            ):
                fns[-1]["text"] = fns[-1]["text"].rstrip() + " " + b_txt.lstrip()
                stitched_conts += 1
            else:
                kept_b.append(b)
        pg["blocks"] = kept_b

    # 4) Build unified sequential cross-page footnote registry
    all_fns: list[dict[str, Any]] = []
    for p_idx, pg in enumerate(pages):
        pnum = _to_en_int(str(pg.get("page_number", p_idx + 1)))
        for fn in pg.get("footnote_items") or []:
            raw_num = str(fn.get("num", "")).strip()
            # V69.6: دمج أي متمم/تتمة هامش بالهامش السابق حتى لو احتوى عنوانه على رقم (مثل: متمم الهامش ٣)
            if any(k in raw_num for k in ("متمم", "تتمة", "تابع")):
                fn_txt_c = str(fn.get("text", "")).strip()
                if fn_txt_c and all_fns and "text" in all_fns[-1]:
                    all_fns[-1]["text"] = (str(all_fns[-1].get("text", "")).rstrip() + " " + fn_txt_c).strip()
                continue
            is_star = raw_num == "*"
            en_num = "*" if is_star else _to_en_int(raw_num)
            if not en_num:
                # V68.9: دمج أي متمم/تتمة هامش بالهامش السابق بدلاً من تجاهله
                fn_txt_c = str(fn.get("text", "")).strip()
                if fn_txt_c and all_fns and "text" in all_fns[-1] and (
                    any(k in raw_num for k in ("متمم", "تتمة", "تابع"))
                    or fn_txt_c.startswith(("متمم", "تتمة"))
                ):
                    all_fns[-1]["text"] = (str(all_fns[-1].get("text", "")).rstrip() + " " + fn_txt_c).strip()
                continue
            all_fns.append({
                "p_idx": p_idx,
                "page_num": pnum,
                "raw_num": raw_num,
                "en_num": en_num,
                "is_star": is_star,
                "text": fn["text"],
                "matched": False,
                "merged_into_prev": False,
                "fn_id": 0,
                "disp_num": 0,
            })

    fn_counter = 0
    disp_counter = 0
    matched_registry: list[dict[str, Any]] = []

    for p_idx, pg in enumerate(pages):
        if pg.get("page_type") in ("blank", "toc"):
            continue
        for blk in pg.get("blocks") or []:
            txt = blk["text"]

            def _bind_marker(m: re.Match) -> str:
                nonlocal fn_counter, disp_counter
                tok = m.group(0)
                if tok == "*":
                    target = next(
                        (f for f in all_fns if not f["matched"] and f["is_star"] and p_idx <= f["p_idx"] <= p_idx + 1),
                        None,
                    )
                else:
                    en = _to_en_int(tok)
                    target = next(
                        (f for f in all_fns if not f["matched"] and not f["is_star"] and f["en_num"] == en and f["p_idx"] == p_idx),
                        None,
                    )
                    if target is None:
                        target = next(
                            (f for f in all_fns if not f["matched"] and not f["is_star"] and f["en_num"] == en and p_idx < f["p_idx"] <= p_idx + 2),
                            None,
                        )
                if target is None:
                    return tok

                fn_counter += 1
                target["matched"] = True
                target["fn_id"] = fn_counter
                if target["is_star"]:
                    target["disp_label"] = "*"
                else:
                    disp_counter += 1
                    target["disp_num"] = disp_counter
                    target["disp_label"] = _to_ar_num(disp_counter)
                matched_registry.append(target)
                return f"@@ABS_FN_{fn_counter}@@"

            blk["text_with_markers"] = _FN_REF_TOKEN_RE.sub(_bind_marker, txt)

    # 4.5) Merge falsely-split ASCII-numbered footnote paragraphs back into previous matched footnote on same page
    split_fns_merged = 0
    for i in range(1, len(all_fns)):
        cur_f = all_fns[i]
        prev_f = all_fns[i - 1]
        if (
            not cur_f["matched"]
            and not cur_f["is_star"]
            and prev_f["matched"]
            and cur_f["p_idx"] == prev_f["p_idx"]
            and cur_f["raw_num"].isascii()
            and not prev_f["raw_num"].isascii()
            and any(cur_f["text"].startswith(st) for st in _SPLIT_FN_STARTERS)
        ):
            prev_f["text"] = prev_f["text"].rstrip() + " " + cur_f["text"].lstrip()
            cur_f["merged_into_prev"] = True
            split_fns_merged += 1

    orphans = [f for f in all_fns if not f["matched"] and not f["merged_into_prev"]]
    effective_total = len(matched_registry) + len(orphans)
    scanned_toc = _extract_scanned_toc_entries(pages)

    stats = {
        "audit_fixes_applied": audit_applied,
        "audit_fixes_blocked": len(blocked_audit_edits),
        "dates_repaired": dates_repaired,
        "inline_fns_promoted": inline_fns_promoted,
        "duplicate_blocks_removed": duplicate_blocks_removed,
        "explicit_continuations": explicit_conts,
        "star_notes_moved": star_moved,
        "running_headers_removed": headers_removed,
        "stitched_continuations": stitched_conts,
        "split_footnotes_merged": split_fns_merged,
        "scanned_toc_entries": len(scanned_toc),
        "footnotes_total": effective_total,
        "footnotes_linked": len(matched_registry),
        "footnotes_orphan": len(orphans),
    }
    return pages, {
        "stats": stats,
        "registry": matched_registry,
        "orphans": orphans,
        "blocked_audit": blocked_audit_edits,
        "scanned_toc": scanned_toc,
    }


def _infer_book_meta(pages: list[dict], fallback_title: str = "") -> tuple[str, str, str]:
    title = ""
    author = ""
    publisher = ""
    for pg in pages[:6]:
        meta = pg.get("meta") or {}
        if not title and str(meta.get("book_title", "")).strip():
            title = normalize_arabic_text(meta["book_title"])
        if not author and str(meta.get("author", "")).strip():
            author = normalize_arabic_text(meta["author"])
        if not publisher and str(meta.get("publisher", "")).strip():
            publisher = normalize_arabic_text(meta["publisher"])
    return (title or fallback_title or "كتاب عربي"), author, publisher


def _collect_original_book_toc(pages: list[dict], scanned_toc: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Returns TOC entries matching the original scanned book (prefers printed TOC page, else original headings)."""
    if len(scanned_toc) >= 2:
        return scanned_toc

    entries: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for pg in pages:
        ptype = pg.get("page_type", "body")
        if ptype in ("blank", "cover", "cataloging", "toc"):
            continue
        pnum = _to_en_int(str(pg.get("page_number", "")))
        for blk in pg.get("blocks") or []:
            bt = blk.get("type", "")
            if bt in ("h1", "h2", "h3"):
                txt = _norm_ws(blk.get("text", ""))
                if not txt or txt == "بسم الله الرحمن الرحيم":
                    continue
                if ptype == "title_page" and txt != "الإهداء":
                    continue
                key = (txt, pnum)
                if key not in seen_pairs:
                    seen_pairs.add(key)
                    entries.append({
                        "title": txt,
                        "page_num": pnum,
                        "level": int(bt[1]),
                    })
    return entries


def _inject_word_ooxml_enhancements(
    docx_path: Path,
    registry: list[dict[str, Any]],
    has_toc: bool = False,
) -> None:
    """
    Post-processes saved .docx cleanly with strict ECMA-376 schema order:
    - Native bottom-of-page footnotes (word/footnotes.xml)
    - Mirror margins & auto-updating TOC fields (word/settings.xml)
    - Correct sectPr order: headerReference/footerReference -> footnotePr -> pgSz/pgMar -> bidi -> docGrid
    """
    from lxml import etree as LET

    reg_by_id = {int(item["fn_id"]): item for item in registry}
    w = f"{{{W_NS}}}"
    xml_space = f"{{{XML_NS}}}space"

    def _make_fn_ref_run(item: dict[str, Any]) -> Any:
        r = LET.Element(f"{w}r")
        rPr = LET.SubElement(r, f"{w}rPr")
        rStyle = LET.SubElement(rPr, f"{w}rStyle")
        rStyle.set(f"{w}val", "FootnoteReference")
        rFonts = LET.SubElement(rPr, f"{w}rFonts")
        for attr in ("ascii", "hAnsi", "cs", "eastAsia"):
            rFonts.set(f"{w}{attr}", "Traditional Arabic")
        sz = LET.SubElement(rPr, f"{w}sz")
        sz.set(f"{w}val", "20")
        szCs = LET.SubElement(rPr, f"{w}szCs")
        szCs.set(f"{w}val", "20")
        vert = LET.SubElement(rPr, f"{w}vertAlign")
        vert.set(f"{w}val", "superscript")
        fnRef = LET.SubElement(r, f"{w}footnoteReference")
        if item["is_star"]:
            fnRef.set(f"{w}customMarkFollows", "1")
            fnRef.set(f"{w}id", str(item["fn_id"]))
            t_m = LET.SubElement(r, f"{w}t")
            t_m.text = "*"
        else:
            fnRef.set(f"{w}id", str(item["fn_id"]))
        return r

    updated: dict[str, bytes] = {}

    if registry:
        fn_root = LET.Element(f"{w}footnotes", nsmap={"w": W_NS, "r": R_NS})
        for sys_id, sys_type, tag_name in ((-1, "separator", "separator"), (0, "continuationSeparator", "continuationSeparator")):
            fn_el = LET.SubElement(fn_root, f"{w}footnote")
            fn_el.set(f"{w}type", sys_type)
            fn_el.set(f"{w}id", str(sys_id))
            p_el = LET.SubElement(fn_el, f"{w}p")
            pPr = LET.SubElement(p_el, f"{w}pPr")
            LET.SubElement(pPr, f"{w}bidi")
            sp = LET.SubElement(pPr, f"{w}spacing")
            sp.set(f"{w}after", "0")
            sp.set(f"{w}line", "240")
            sp.set(f"{w}lineRule", "auto")
            r_el = LET.SubElement(p_el, f"{w}r")
            LET.SubElement(r_el, f"{w}{tag_name}")

        for item in registry:
            fn_el = LET.SubElement(fn_root, f"{w}footnote")
            fn_el.set(f"{w}id", str(item["fn_id"]))
            p_el = LET.SubElement(fn_el, f"{w}p")
            pPr = LET.SubElement(p_el, f"{w}pPr")
            LET.SubElement(pPr, f"{w}bidi")
            sp = LET.SubElement(pPr, f"{w}spacing")
            sp.set(f"{w}before", "0")
            sp.set(f"{w}after", "40")
            sp.set(f"{w}line", "260")
            sp.set(f"{w}lineRule", "auto")
            jc = LET.SubElement(pPr, f"{w}jc")
            jc.set(f"{w}val", "both")

            r_mark = LET.SubElement(p_el, f"{w}r")
            rPr_m = LET.SubElement(r_mark, f"{w}rPr")
            rStyle_m = LET.SubElement(rPr_m, f"{w}rStyle")
            rStyle_m.set(f"{w}val", "FootnoteReference")
            rFonts_m = LET.SubElement(rPr_m, f"{w}rFonts")
            for attr in ("ascii", "hAnsi", "cs", "eastAsia"):
                rFonts_m.set(f"{w}{attr}", "Traditional Arabic")
            LET.SubElement(rPr_m, f"{w}b")
            LET.SubElement(rPr_m, f"{w}bCs")
            sz_m = LET.SubElement(rPr_m, f"{w}sz")
            sz_m.set(f"{w}val", "23")
            szCs_m = LET.SubElement(rPr_m, f"{w}szCs")
            szCs_m.set(f"{w}val", "23")
            col_m = LET.SubElement(rPr_m, f"{w}color")
            col_m.set(f"{w}val", "1B4332")
            LET.SubElement(rPr_m, f"{w}rtl")
            if item["is_star"]:
                t_star = LET.SubElement(r_mark, f"{w}t")
                t_star.text = "*"
            else:
                LET.SubElement(r_mark, f"{w}footnoteRef")

            r_txt = LET.SubElement(p_el, f"{w}r")
            rPr_t = LET.SubElement(r_txt, f"{w}rPr")
            rFonts_t = LET.SubElement(rPr_t, f"{w}rFonts")
            for attr in ("ascii", "hAnsi", "cs", "eastAsia"):
                rFonts_t.set(f"{w}{attr}", "Traditional Arabic")
            sz_t = LET.SubElement(rPr_t, f"{w}sz")
            sz_t.set(f"{w}val", "23")
            szCs_t = LET.SubElement(rPr_t, f"{w}szCs")
            szCs_t.set(f"{w}val", "23")
            col_t = LET.SubElement(rPr_t, f"{w}color")
            col_t.set(f"{w}val", "222222")
            LET.SubElement(rPr_t, f"{w}rtl")
            lang_t = LET.SubElement(rPr_t, f"{w}lang")
            lang_t.set(f"{w}bidi", "ar-KW")
            t_el = LET.SubElement(r_txt, f"{w}t")
            t_el.set(xml_space, "preserve")
            t_el.text = f" {item['text']}"

        footnotes_bytes = LET.tostring(fn_root, encoding="utf-8", xml_declaration=True, standalone=True)
        LET.fromstring(footnotes_bytes)
        updated["word/footnotes.xml"] = footnotes_bytes

    marker_split_re = re.compile(r"(@@ABS_FN_\d+@@)")

    with zipfile.ZipFile(docx_path, "r") as zin:
        doc_xml = LET.fromstring(zin.read("word/document.xml"))
        body = doc_xml.find(f"{w}body")
        if body is not None:
            if registry:
                for p_el in body.iter(f"{w}p"):
                    for r_el in list(p_el.findall(f"{w}r")):
                        t_el = r_el.find(f"{w}t")
                        if t_el is None or not t_el.text or "@@ABS_FN_" not in t_el.text:
                            continue
                        parts = marker_split_re.split(t_el.text)
                        orig_rPr = r_el.find(f"{w}rPr")
                        insert_at = p_el.index(r_el)
                        new_runs = []
                        for part in parts:
                            if not part:
                                continue
                            mm = re.fullmatch(r"@@ABS_FN_(\d+)@@", part)
                            if mm:
                                fid = int(mm.group(1))
                                item = reg_by_id.get(fid)
                                if item is not None:
                                    new_runs.append(_make_fn_ref_run(item))
                                    continue
                            nr = LET.Element(f"{w}r")
                            if orig_rPr is not None:
                                nr.append(copy.deepcopy(orig_rPr))
                            nt = LET.SubElement(nr, f"{w}t")
                            nt.set(xml_space, "preserve")
                            nt.text = part
                            new_runs.append(nr)
                        for offset, nr in enumerate(new_runs):
                            p_el.insert(insert_at + offset, nr)
                        p_el.remove(r_el)

            # Strict schema order inside sectPr: headerReference/footerReference -> footnotePr -> ... -> bidi -> docGrid
            sectPr = body.find(f"{w}sectPr")
            if sectPr is not None:
                if registry:
                    old_fp = sectPr.find(f"{w}footnotePr")
                    if old_fp is not None:
                        sectPr.remove(old_fp)
                    fp = LET.Element(f"{w}footnotePr")
                    pos = LET.SubElement(fp, f"{w}pos")
                    pos.set(f"{w}val", "pageBottom")
                    nf = LET.SubElement(fp, f"{w}numFmt")
                    nf.set(f"{w}val", "decimal")
                    nrst = LET.SubElement(fp, f"{w}numRestart")
                    nrst.set(f"{w}val", "continuous")
                    ins_idx = 0
                    for idx_c, ch in enumerate(list(sectPr)):
                        loc = ch.tag.split("}")[-1]
                        if loc in ("headerReference", "footerReference"):
                            ins_idx = idx_c + 1
                    sectPr.insert(ins_idx, fp)

                if sectPr.find(f"{w}bidi") is None:
                    bidi_s = LET.Element(f"{w}bidi")
                    doc_grid = sectPr.find(f"{w}docGrid")
                    if doc_grid is not None:
                        sectPr.insert(sectPr.index(doc_grid), bidi_s)
                    else:
                        sectPr.append(bidi_s)

        updated["word/document.xml"] = LET.tostring(doc_xml, encoding="utf-8", xml_declaration=True, standalone=True)
        LET.fromstring(updated["word/document.xml"])

        if registry and "word/styles.xml" in zin.namelist():
            st_xml = LET.fromstring(zin.read("word/styles.xml"))
            if not any(el.get(f"{w}styleId") == "FootnoteReference" for el in st_xml.findall(f"{w}style")):
                st_el = LET.SubElement(st_xml, f"{w}style")
                st_el.set(f"{w}type", "character")
                st_el.set(f"{w}styleId", "FootnoteReference")
                nm = LET.SubElement(st_el, f"{w}name")
                nm.set(f"{w}val", "footnote reference")
                up = LET.SubElement(st_el, f"{w}uiPriority")
                up.set(f"{w}val", "99")
                LET.SubElement(st_el, f"{w}semiHidden")
                LET.SubElement(st_el, f"{w}unhideWhenUsed")
                srpr = LET.SubElement(st_el, f"{w}rPr")
                sva = LET.SubElement(srpr, f"{w}vertAlign")
                sva.set(f"{w}val", "superscript")
                updated["word/styles.xml"] = LET.tostring(st_xml, encoding="utf-8", xml_declaration=True, standalone=True)

        # Configure word/settings.xml in strict ECMA-376 order: zoom -> mirrorMargins -> updateFields -> ... -> footnotePr -> compat
        if "word/settings.xml" in zin.namelist():
            set_xml = LET.fromstring(zin.read("word/settings.xml"))
            zoom_el = set_xml.find(f"{w}zoom")
            ins_early = (set_xml.index(zoom_el) + 1) if zoom_el is not None else 0

            if set_xml.find(f"{w}mirrorMargins") is None:
                set_xml.insert(ins_early, LET.Element(f"{w}mirrorMargins"))
                ins_early += 1
            if has_toc and set_xml.find(f"{w}updateFields") is None:
                uf = LET.Element(f"{w}updateFields")
                uf.set(f"{w}val", "true")
                set_xml.insert(ins_early, uf)
            if registry and set_xml.find(f"{w}footnotePr") is None:
                sfp = LET.Element(f"{w}footnotePr")
                for sid in ("-1", "0"):
                    f_el = LET.SubElement(sfp, f"{w}footnote")
                    f_el.set(f"{w}id", sid)
                compat_el = set_xml.find(f"{w}compat")
                if compat_el is not None:
                    set_xml.insert(set_xml.index(compat_el), sfp)
                else:
                    set_xml.append(sfp)
            updated["word/settings.xml"] = LET.tostring(set_xml, encoding="utf-8", xml_declaration=True, standalone=True)
            LET.fromstring(updated["word/settings.xml"])

        if registry:
            ct_xml = LET.fromstring(zin.read("[Content_Types].xml"))
            ct_ns = ct_xml.nsmap.get(None, "http://schemas.openxmlformats.org/package/2006/content-types")
            if not any(el.get("PartName") == "/word/footnotes.xml" for el in ct_xml.findall(f"{{{ct_ns}}}Override")):
                ov = LET.SubElement(ct_xml, f"{{{ct_ns}}}Override")
                ov.set("PartName", "/word/footnotes.xml")
                ov.set("ContentType", "application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml")
                updated["[Content_Types].xml"] = LET.tostring(ct_xml, encoding="utf-8", xml_declaration=True, standalone=True)

            rels_xml = LET.fromstring(zin.read("word/_rels/document.xml.rels"))
            rel_ns = rels_xml.nsmap.get(None, "http://schemas.openxmlformats.org/package/2006/relationships")
            fn_rel_type = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes"
            if not any(el.get("Type") == fn_rel_type for el in rels_xml.findall(f"{{{rel_ns}}}Relationship")):
                existing_ids = {el.get("Id", "") for el in rels_xml.findall(f"{{{rel_ns}}}Relationship")}
                rid_num = 1
                while f"rId{rid_num}" in existing_ids:
                    rid_num += 1
                rel = LET.SubElement(rels_xml, f"{{{rel_ns}}}Relationship")
                rel.set("Id", f"rId{rid_num}")
                rel.set("Type", fn_rel_type)
                rel.set("Target", "footnotes.xml")
                updated["word/_rels/document.xml.rels"] = LET.tostring(rels_xml, encoding="utf-8", xml_declaration=True, standalone=True)

    tmp_p = docx_path.with_suffix(".v67_tmp.docx")
    with zipfile.ZipFile(docx_path, "r") as zin, zipfile.ZipFile(tmp_p, "w", zipfile.ZIP_DEFLATED) as zout:
        written = set()
        for item in zin.infolist():
            if item.filename in updated:
                zout.writestr(item.filename, updated[item.filename])
                written.add(item.filename)
            else:
                zout.writestr(item, zin.read(item.filename))
        for fname, data in updated.items():
            if fname not in written:
                zout.writestr(fname, data)
    tmp_p.replace(docx_path)



# === V69.7: صفحة الهوية المشروطة والفهرس المطابق ===
def _v69_7_ex_get_engine_state(title_hint: str = "", path_hint: str = "") -> dict:
    import json as _json
    import hashlib as _hl
    import re as _re
    import sys as _sys

    def _clean_stem(raw: object) -> str:
        s = str(raw or "").strip()
        if not s:
            return ""
        if "\\" in s or "/" in s or s.lower().endswith((".pdf", ".docx", ".epub", ".html")):
            s = Path(s).stem
        s = _re.sub(r"_audit_diff(?:_\d+)?$", "", s, flags=_re.IGNORECASE)
        s = _re.sub(r"_p\d+-p\d+(?:_\d+)?$", "", s, flags=_re.IGNORECASE)
        return _re.sub(r'[\\/:*?"<>|]+', "_", s).strip(" _.")

    def _norm_key(raw: object) -> str:
        s = _clean_stem(raw)
        s = s.translate(str.maketrans({
            "\u06cc": "\u064a", "\u06a9": "\u0643", "\u06c1": "\u0647", "\u06d5": "\u0647",
            "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه",
        }))
        s = _re.sub(r"[\u064B-\u065F\u0670\u0640]", "", s)
        return _re.sub(r"[^\w\u0621-\u064A]+", "_", s).strip("_").lower()[:80]

    be = _sys.modules.get("book_engine")
    st = getattr(be, "_V69_7_BOOK_STATE", None) if be is not None else None
    hint_keys = {k for k in (_norm_key(path_hint), _norm_key(title_hint)) if k}

    if isinstance(st, dict):
        st_key = _norm_key(st.get("source_stem") or st.get("source_key") or "")
        has_data = bool((st.get("toc_audit") or {}).get("entries")) or (
            str((st.get("identity") or {}).get("source") or "") not in ("", "none")
        )
        if has_data and (not hint_keys or not st_key or st_key in hint_keys):
            return st

    import os as _os
    state_dir = Path(_os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "ArabicBookStudio" / "_v69_state"
    if state_dir.is_dir():
        for raw in (path_hint, title_hint):
            nk = _norm_key(raw)
            if not nk:
                continue
            h = _hl.sha1(nk.encode("utf-8", errors="replace")).hexdigest()[:12]
            safe = _re.sub(r"[^a-zA-Z0-9_\u0621-\u064A]+", "_", nk)[:40].strip("_") or "book"
            sf = state_dir / f"state_{safe}_{h}.json"
            if sf.is_file():
                try:
                    loaded = _json.loads(sf.read_text(encoding="utf-8", errors="replace"))
                    if isinstance(loaded, dict):
                        return loaded
                except Exception:
                    continue
    return st if isinstance(st, dict) else {}

def _v69_7_ex_clean_name(raw_name: str) -> str:
    import re as _re
    s = _re.sub(r"\s+", " ", str(raw_name or "")).strip()
    s = s.strip(" :-–—،؛.()[]«»\"'")
    s = _re.split(
        r"\s*(?:\||،\s*(?:الطبعة|الناشر|دار|مؤسسة|سنة|توزيع|الجزء|المجلد|الإصدار)|"
        r"\b(?:الطبعة|الناشر|دار النشر|سنة الطبع|مؤسسة|حقوق الطبع|جميع الحقوق|1[34]\d{2}|20\d{2})\b)",
        s,
        maxsplit=1,
    )[0].strip()
    s = s.strip(" :-–—،؛.()[]«»\"'")
    bad_starts = ("هذا ", "هذه ", "في ", "على ", "عن ", "من ", "الذي ", "التي ", "ان ", "أن ", "المسألة", "المساله", "الكلام", "الحديث", "الرواية")
    if any(s.startswith(b) for b in bad_starts) or len(s) < 3 or len(s) > 90:
        return ""
    if not _re.search(r"[\u0621-\u064A]{2,}", s):
        return ""
    return s


def _v69_7_ex_resolve_identity(pages: list[dict], book_meta_info: dict | None = None, publisher_hint: str = "", title_hint: str = "", path_hint: str = "") -> tuple[bool, str, str]:
    import re as _re
    st = _v69_7_ex_get_engine_state(title_hint=title_hint, path_hint=path_hint)
    eng_id = st.get("identity") if isinstance(st.get("identity"), dict) else None
    if eng_id and eng_id.get("source") in ("ai_front_matter", "front_matter_regex", "blueprint.investigator", "blueprint.muhaqqiq", "blueprint.editor", "blueprint.annotator", "blueprint.commentator", "blueprint.publisher"):
        if eng_id.get("has_tahqiq") and eng_id.get("name"):
            return True, str(eng_id.get("role") or "تحقيق"), str(eng_id["name"]).strip()

    bm = book_meta_info if isinstance(book_meta_info, dict) else {}
    for k, default_role in (("investigator", "تحقيق"), ("muhaqqiq", "تحقيق"), ("editor", "تحقيق"), ("annotator", "تحشية"), ("commentator", "تعليق")):
        val = str(bm.get(k) or "").strip()
        if val:
            nm = _v69_7_ex_clean_name(val)
            if nm:
                return True, default_role, nm

    role_re = _re.compile(
        r"(تحقيق\s*وتعليق|تحقيق\s*وتخريج|تحقيق\s*ودراسة|تحقيق\s*وضبط|ضبط\s*وتعليق|تخريج\s*وتعليق|"
        r"تحقيق\s*وتحشية|تحشية\s*وتعليق|تحقيق|حقّقه|حققه|تحشية|حاشية|تعليق|علّق\s*عليه|علق\s*عليه|"
        r"المحقّق|المحقق|المُحشّي|المحشّي|المحشي|المعلّق|المعلق)\s*[:\-–—]?\s*([^\n|]{2,110})"
    )

    def _norm_role(raw_r: str) -> str:
        r = _re.sub(r"\s+", " ", str(raw_r or "")).strip()
        if "تحقيق" in r and "تعليق" in r:
            return "تحقيق وتعليق"
        if "تحقيق" in r and "تخريج" in r:
            return "تحقيق وتخريج"
        if "تحقيق" in r and "دراسة" in r:
            return "تحقيق ودراسة"
        if "تحقيق" in r and "تحشية" in r:
            return "تحقيق وتحشية"
        if any(k in r for k in ("تحقيق", "حقّقه", "حققه", "محقّق", "محقق")):
            return "تحقيق"
        if any(k in r for k in ("تحشية", "حاشية", "محشّي", "محشي")):
            return "تحشية"
        if any(k in r for k in ("تعليق", "علّق", "علق", "معلّق", "معلق")):
            return "تعليق"
        return "تحقيق"

    if publisher_hint:
        mp = role_re.search(str(publisher_hint))
        if mp:
            nm = _v69_7_ex_clean_name(mp.group(2))
            if nm:
                return True, _norm_role(mp.group(1)), nm

    for pg in (pages or []):
        if not isinstance(pg, dict):
            continue
        ptype = str(pg.get("page_type") or "")
        p_raw = str(pg.get("page_number") or "").translate(str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789"))
        pnum = int(p_raw) if p_raw.isdigit() else 0
        if ptype in ("cover", "title_page", "cataloging") or (0 < pnum <= 3):
            blob = "\n".join(str(b.get("text") or "") for b in (pg.get("blocks") or []) if isinstance(b, dict))
            mf = role_re.search(blob)
            if mf:
                nm = _v69_7_ex_clean_name(mf.group(2))
                if nm:
                    return True, _norm_role(mf.group(1)), nm

    return False, "", ""


def _v69_7_ex_get_reconciled_toc(book_meta_info: dict | None, existing_scanned_toc: list | None, title_hint: str = "", path_hint: str = "") -> list:
    st = _v69_7_ex_get_engine_state(title_hint=title_hint, path_hint=path_hint)
    ta = st.get("toc_audit") if isinstance(st.get("toc_audit"), dict) else None
    entries = (ta or {}).get("entries") or []
    if not entries:
        return list(existing_scanned_toc or [])
    use_str_level = False
    if existing_scanned_toc and isinstance(existing_scanned_toc[0], dict):
        use_str_level = isinstance(existing_scanned_toc[0].get("level"), str)
    out = []
    for it in entries:
        if not isinstance(it, dict) or not str(it.get("title") or "").strip():
            continue
        lvl_i = int(it.get("level") or 1)
        lvl_val = f"h{max(1, min(3, lvl_i))}" if use_str_level else max(1, min(3, lvl_i))
        out.append({
            "title": str(it["title"]).strip(),
            "page": int(it.get("page") or it.get("pdf_page") or 1),
            "pdf_page": int(it.get("pdf_page") or it.get("page") or 1),
            "level": lvl_val,
        })
    return out if out else list(existing_scanned_toc or [])
# === END V69.7 EXPORTER HELPERS ===


def build_clean_a5_docx(
    pages: list[dict],
    out_docx: Path,
    book_meta_info: dict[str, Any],
    book_title: str = "",
    author: str = "",
    publisher: str = "",
    is_partial_range: bool = False,
    page_range: tuple[int | None, int | None] = (None, None),
) -> Path:
    from docx import Document
    from docx.enum.style import WD_STYLE_TYPE
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Mm, Pt, RGBColor

    doc = Document()

    def _set_p_border(p, edge: str = "bottom", color: str = "D8D2C5", sz: str = "6", space: str = "4"):
        pPr = p._p.get_or_add_pPr()
        pBdr = pPr.find(qn("w:pBdr"))
        if pBdr is None:
            pBdr = OxmlElement("w:pBdr")
            pPr.append(pBdr)
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), sz)
        el.set(qn("w:space"), space)
        el.set(qn("w:color"), color)
        pBdr.append(el)

    def _set_p_shading(p, fill_hex: str = "F7F5F0"):
        pPr = p._p.get_or_add_pPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), fill_hex)
        pPr.append(shd)

    def _apply_rtl_p(
        p,
        align=WD_ALIGN_PARAGRAPH.JUSTIFY,
        space_before: float = 0,
        space_after: float = 5,
        line_spacing: float = 1.38,
        first_line_cm: float = 0.0,
        keep_with_next: bool = False,
    ):
        pPr = p._p.get_or_add_pPr()
        if pPr.find(qn("w:bidi")) is None:
            pPr.insert(0, OxmlElement("w:bidi"))
        p.alignment = align
        p.paragraph_format.space_before = Pt(space_before)
        p.paragraph_format.space_after = Pt(space_after)
        p.paragraph_format.line_spacing = line_spacing
        p.paragraph_format.widow_control = True
        if keep_with_next:
            p.paragraph_format.keep_with_next = True
        if first_line_cm > 0:
            p.paragraph_format.first_line_indent = Cm(first_line_cm)

    def _style_run_ar(r, size_pt: float = 14.5, bold: bool = False, color: RGBColor | None = None):
        r.bold = bold
        r.font.name = "Traditional Arabic"
        r.font.size = Pt(size_pt)
        if color is not None:
            r.font.color.rgb = color
        rPr = r._r.get_or_add_rPr()
        rFonts = rPr.find(qn("w:rFonts"))
        if rFonts is None:
            rFonts = OxmlElement("w:rFonts")
            rPr.insert(0, rFonts)
        for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
            rFonts.set(qn(attr), "Traditional Arabic")
        half_pts = str(int(round(size_pt * 2)))
        szCs = rPr.find(qn("w:szCs"))
        if szCs is None:
            szCs = OxmlElement("w:szCs")
            rPr.append(szCs)
        szCs.set(qn("w:val"), half_pts)
        if bold and rPr.find(qn("w:bCs")) is None:
            rPr.append(OxmlElement("w:bCs"))
        if rPr.find(qn("w:rtl")) is None:
            rPr.append(OxmlElement("w:rtl"))
        lang = rPr.find(qn("w:lang"))
        if lang is None:
            lang = OxmlElement("w:lang")
            rPr.append(lang)
        lang.set(qn("w:bidi"), "ar-KW")
        return r

    def _add_ar_run(p, text: str, size_pt: float = 14.5, bold: bool = False, color: RGBColor | None = None):
        return _style_run_ar(p.add_run(text), size_pt=size_pt, bold=bold, color=color)

    # Configure A5 RTL page setup + mirror margins (20mm inside, 15mm outside)
    sec = doc.sections[0]
    sec.page_width = Mm(148)
    sec.page_height = Mm(210)
    sec.top_margin = Mm(18)
    sec.bottom_margin = Mm(18)
    sec.left_margin = Mm(15)
    sec.right_margin = Mm(20)
    sec.header_distance = Mm(9)
    sec.footer_distance = Mm(9)
    sec.different_first_page_header_footer = True

    # Running Header (Book Title)
    hdr = sec.header
    hp = hdr.paragraphs[0]
    _apply_rtl_p(hp, WD_ALIGN_PARAGRAPH.CENTER, space_before=0, space_after=2, line_spacing=1.0)
    short_hdr = book_title if len(book_title) <= 68 else (book_title[:65].rstrip() + "...")
    _add_ar_run(hp, short_hdr, size_pt=10.5, bold=False, color=RGBColor(0x66, 0x66, 0x66))
    _set_p_border(hp, edge="bottom", color="D8D2C5", sz="4", space="3")

    # Running Footer (Centered Arabic PAGE field)
    ftr = sec.footer
    fp = ftr.paragraphs[0]
    _apply_rtl_p(fp, WD_ALIGN_PARAGRAPH.CENTER, space_before=2, space_after=0, line_spacing=1.0)
    _add_ar_run(fp, "— ", size_pt=11, color=RGBColor(0x66, 0x66, 0x66))
    for part_kind, val in (("begin", None), ("instr", " PAGE "), ("separate", None), ("text", "1"), ("end", None)):
        rr = fp.add_run()
        _style_run_ar(rr, size_pt=11, color=RGBColor(0x33, 0x33, 0x33))
        if part_kind in ("begin", "separate", "end"):
            fc = OxmlElement("w:fldChar")
            fc.set(qn("w:fldCharType"), part_kind)
            rr._r.append(fc)
        elif part_kind == "instr":
            it = OxmlElement("w:instrText")
            it.set(qn("xml:space"), "preserve")
            it.text = val
            rr._r.append(it)
        else:
            tt = OxmlElement("w:t")
            tt.text = val
            rr._r.append(tt)
    _add_ar_run(fp, " —", size_pt=11, color=RGBColor(0x66, 0x66, 0x66))

    # Configure true Word RTL Styles for 1-click user editing
    normal = doc.styles["Normal"]
    normal.font.name = "Traditional Arabic"
    normal.font.size = Pt(14.5)
    n_pPr = normal.element.get_or_add_pPr()
    if n_pPr.find(qn("w:bidi")) is None:
        n_pPr.insert(0, OxmlElement("w:bidi"))

    def _ensure_para_style(name: str, left_cm: float = 0.0, right_cm: float = 0.0, border_right: bool = False):
        if name in doc.styles:
            return doc.styles[name]
        st = doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
        st.base_style = normal
        st.font.name = "Traditional Arabic"
        st.font.size = Pt(14.5)
        st.paragraph_format.left_indent = Cm(left_cm)
        st.paragraph_format.right_indent = Cm(right_cm)
        st_pPr = st.element.get_or_add_pPr()
        if st_pPr.find(qn("w:bidi")) is None:
            st_pPr.insert(0, OxmlElement("w:bidi"))
        if border_right:
            pBdr = OxmlElement("w:pBdr")
            rb = OxmlElement("w:right")
            rb.set(qn("w:val"), "single")
            rb.set(qn("w:sz"), "12")
            rb.set(qn("w:space"), "8")
            rb.set(qn("w:color"), "2E8B57")
            pBdr.append(rb)
            st_pPr.append(pBdr)
        return st

    st_hadith = _ensure_para_style("ABS_Hadith", left_cm=0.35, right_cm=0.55, border_right=True)
    st_quran = _ensure_para_style("ABS_Quran", left_cm=0.3, right_cm=0.3, border_right=False)

    # Opening: Elegant Title Page for Full Book OR Compact Range Banner for Partial Range
    if not is_partial_range:
        # V69.7: صفحة الهوية المشروطة — اسم الكتاب والمؤلف فقط، ومعهما المحقق فقط عند ثبوت تحقيق/تحشية/تعليق
        _v69_7_has_tq, _v69_7_inv_role, _v69_7_inv_name = _v69_7_ex_resolve_identity(
            pages, book_meta_info=book_meta_info, publisher_hint=publisher, title_hint=book_title, path_hint=str(out_docx)
        )
        sp_top = doc.add_paragraph()
        _apply_rtl_p(sp_top, WD_ALIGN_PARAGRAPH.CENTER, space_before=60, space_after=10, line_spacing=1.0)
        _add_ar_run(sp_top, "❖ ──────── ❖", size_pt=13, color=RGBColor(0x9A, 0x8A, 0x62))

        tp = doc.add_paragraph()
        _apply_rtl_p(tp, WD_ALIGN_PARAGRAPH.CENTER, space_before=16, space_after=12, line_spacing=1.35)
        _add_ar_run(tp, book_title, size_pt=23, bold=True, color=RGBColor(0x12, 0x3D, 0x30))

        if author:
            ap = doc.add_paragraph()
            _apply_rtl_p(ap, WD_ALIGN_PARAGRAPH.CENTER, space_before=8, space_after=6, line_spacing=1.25)
            _add_ar_run(ap, author, size_pt=15, bold=False, color=RGBColor(0x33, 0x33, 0x33))

        if _v69_7_has_tq and _v69_7_inv_name:
            ip = doc.add_paragraph()
            _apply_rtl_p(ip, WD_ALIGN_PARAGRAPH.CENTER, space_before=6, space_after=6, line_spacing=1.25)
            _add_ar_run(ip, f"{_v69_7_inv_role}: {_v69_7_inv_name}", size_pt=13.5, bold=False, color=RGBColor(0x44, 0x44, 0x44))

        sp_bot = doc.add_paragraph()
        _apply_rtl_p(sp_bot, WD_ALIGN_PARAGRAPH.CENTER, space_before=14, space_after=10, line_spacing=1.0)
        _add_ar_run(sp_bot, "❖ ──────── ❖", size_pt=13, color=RGBColor(0x9A, 0x8A, 0x62))
        doc.add_page_break()
    else:
        p1, p2 = page_range
        rng_lbl = f"نطاق الصفحات: {_to_ar_num(p1)} – {_to_ar_num(p2)}" if (p1 and p2) else "نطاق صفحات محدد"
        # V68.9: فصل عنوان الكتاب عن نطاق الصفحات بفقرتين مستقلتين
        bp = doc.add_paragraph()
        _apply_rtl_p(bp, WD_ALIGN_PARAGRAPH.CENTER, space_before=0, space_after=2, line_spacing=1.2)
        _set_p_shading(bp, "F2EFE8")
        _add_ar_run(bp, book_title, size_pt=15.5, bold=True, color=RGBColor(0x12, 0x3D, 0x30))
        bp_rng = doc.add_paragraph()
        _apply_rtl_p(bp_rng, WD_ALIGN_PARAGRAPH.CENTER, space_before=0, space_after=10, line_spacing=1.2)
        _set_p_shading(bp_rng, "F2EFE8")
        _set_p_border(bp_rng, edge="bottom", color="123D30", sz="8", space="4")
        _add_ar_run(bp_rng, rng_lbl, size_pt=11.5, color=RGBColor(0x44, 0x44, 0x44))

    marker_split_re = re.compile(r"(@@ABS_FN_\d+@@)")
    _v68_9_persian_map = str.maketrans({"\u06cc": "\u064a", "\u06a9": "\u0643", "\u06c1": "\u0647", "\u06d5": "\u0647"})

    def _add_text_with_markers(p, text: str, size_pt: float = 14.5, bold: bool = False, color: RGBColor | None = None):
        # V68.9: تنظيف المسافات حول إحالات الحواشي وعلامات الترقيم وتوحيد الحروف الفارسية
        if text:
            text = text.translate(_v68_9_persian_map)
            text = re.sub(r"[ \t]+(@@ABS_FN_\d+@@)", r"\1", text)
            text = re.sub(r"(@@ABS_FN_\d+@@)[ \t]+([،؛:.؟!])", r"\1\2", text)
            text = re.sub(r"[ \t]+([،؛:.؟!])", r"\1", text)
            text = re.sub(r"[ \t]{2,}", " ", text)
        for piece in marker_split_re.split(text):
            if not piece:
                continue
            if marker_split_re.fullmatch(piece):
                p.add_run(piece)
            else:
                _add_ar_run(p, piece, size_pt=size_pt, bold=bold, color=color)

    def _add_poetry_block(raw_text: str):
        if "***" in raw_text:
            sadr, ajuz = [x.strip() for x in raw_text.split("***", 1)]
            tbl = doc.add_table(rows=1, cols=2)
            tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
            tbl.autofit = False
            tblPr = tbl._tbl.tblPr
            if tblPr.find(qn("w:bidiVisual")) is None:
                tblPr.append(OxmlElement("w:bidiVisual"))
            borders = OxmlElement("w:tblBorders")
            for bname in ("top", "left", "bottom", "right", "insideH", "insideV"):
                be = OxmlElement(f"w:{bname}")
                be.set(qn("w:val"), "none")
                borders.append(be)
            tblPr.append(borders)
            trPr = tbl.rows[0]._tr.get_or_add_trPr()
            trPr.append(OxmlElement("w:cantSplit"))

            for ci, hemistich in enumerate((sadr, ajuz)):
                cell = tbl.rows[0].cells[ci]
                cell.width = Mm(55)
                cp = cell.paragraphs[0]
                _apply_rtl_p(cp, WD_ALIGN_PARAGRAPH.CENTER, space_before=2, space_after=2, line_spacing=1.3)
                _add_text_with_markers(cp, hemistich, size_pt=14.5)
        else:
            p = doc.add_paragraph()
            _apply_rtl_p(p, WD_ALIGN_PARAGRAPH.CENTER, space_before=4, space_after=4, line_spacing=1.35)
            _add_text_with_markers(p, raw_text, size_pt=14.5)

    scanned_toc = book_meta_info.get("scanned_toc") or []
    skip_raw_toc = (not is_partial_range) and (len(scanned_toc) >= 2)

    for pg in pages:
        ptype = pg.get("page_type", "body")
        if ptype == "blank":
            continue
        if skip_raw_toc and ptype == "toc":
            continue
        # Avoid duplicating raw cover text when we already generated a clean Title Page
        if (not is_partial_range) and ptype == "cover":
            continue

        for blk in pg.get("blocks") or []:
            btype = str(blk.get("type", "paragraph")).lower()
            btxt = blk.get("text_with_markers") or blk.get("text", "")
            if not str(btxt).strip():
                continue

            if btype == "h1":
                p = doc.add_heading("", level=1)
                _apply_rtl_p(p, WD_ALIGN_PARAGRAPH.CENTER, space_before=16, space_after=8, line_spacing=1.25, keep_with_next=True)
                _set_p_border(p, edge="bottom", color="D8D2C5", sz="6", space="4")
                _add_text_with_markers(p, btxt, 19, True, RGBColor(0x12, 0x3D, 0x30))
            elif btype == "h2":
                p = doc.add_heading("", level=2)
                _apply_rtl_p(p, WD_ALIGN_PARAGRAPH.CENTER, space_before=12, space_after=6, line_spacing=1.25, keep_with_next=True)
                _add_text_with_markers(p, btxt, 16.5, True, RGBColor(0x1B, 0x43, 0x32))
            elif btype == "h3":
                p = doc.add_heading("", level=3)
                _apply_rtl_p(p, WD_ALIGN_PARAGRAPH.RIGHT, space_before=9, space_after=4, line_spacing=1.25, keep_with_next=True)
                _add_text_with_markers(p, btxt, 15.5, True, RGBColor(0x1B, 0x43, 0x32))
            elif btype == "poetry":
                _add_poetry_block(str(btxt))
            elif btype == "quran":
                p = doc.add_paragraph(style=st_quran)
                _apply_rtl_p(p, WD_ALIGN_PARAGRAPH.CENTER, space_before=6, space_after=6, line_spacing=1.45)
                _add_text_with_markers(p, btxt, 15, True, RGBColor(0x11, 0x11, 0x11))
            elif btype == "hadith":
                p = doc.add_paragraph(style=st_hadith)
                _apply_rtl_p(p, WD_ALIGN_PARAGRAPH.JUSTIFY, space_before=4, space_after=6, line_spacing=1.4)
                _add_text_with_markers(p, btxt, 14.5)
            else:
                p = doc.add_paragraph()
                _apply_rtl_p(p, WD_ALIGN_PARAGRAPH.JUSTIFY, space_before=0, space_after=5, line_spacing=1.38, first_line_cm=0.55)
                _add_text_with_markers(p, btxt, 14.5)

    # V69.6: منع كتابة قسم هوامش المراجعة داخل ملف الوورد (تُحصر الملاحظات في التقرير فقط)
    orphans = []
    if orphans:
        hp_o = doc.add_heading("", level=2)
        _apply_rtl_p(hp_o, WD_ALIGN_PARAGRAPH.RIGHT, space_before=16, space_after=6, line_spacing=1.2, keep_with_next=True)
        _add_ar_run(hp_o, "هوامش تحتاج لمراجعة موضع إحالتها", 15, True, RGBColor(0x7A, 0x1C, 0x1C))
        for ofn in orphans:
            op = doc.add_paragraph()
            _apply_rtl_p(op, WD_ALIGN_PARAGRAPH.JUSTIFY, space_before=2, space_after=4, line_spacing=1.25)
            _set_p_shading(op, "FFF5F5")
            _add_ar_run(op, f"[ص {_to_ar_num(ofn['page_num'])} — ({ofn['raw_num']})] ", 11.5, True, RGBColor(0x7A, 0x1C, 0x1C))
            _add_ar_run(op, ofn["text"], 11.5, color=RGBColor(0x22, 0x22, 0x22))

    # Full Book TOC in Word (ONLY when converting the full book, NOT partial ranges)
    has_word_toc = False
    if not is_partial_range:
        toc_entries = _collect_original_book_toc(pages, scanned_toc)
        if toc_entries:
            has_word_toc = True
            doc.add_page_break()
            th = doc.add_paragraph()
            _apply_rtl_p(th, WD_ALIGN_PARAGRAPH.CENTER, space_before=8, space_after=12, line_spacing=1.25, keep_with_next=True)
            _set_p_border(th, edge="bottom", color="123D30", sz="8", space="5")
            _add_ar_run(th, "فهرس الكتاب", 19, True, RGBColor(0x12, 0x3D, 0x30))

            # Native auto-updating Word TOC field pre-populated with exact original scanned book entries
            for idx_t, item in enumerate(toc_entries):
                tp_row = doc.add_paragraph()
                indent_cm = max(0.0, (int(item.get("level", 1)) - 1) * 0.5)
                _apply_rtl_p(tp_row, WD_ALIGN_PARAGRAPH.RIGHT, space_before=1, space_after=3, line_spacing=1.25)
                if indent_cm > 0:
                    tp_row.paragraph_format.right_indent = Cm(indent_cm)

                if idx_t == 0:
                    for fk, fv in (("begin", None), ("instr", ' TOC \\o "1-3" \\h \\z \\u '), ("separate", None)):
                        r_f = tp_row.add_run()
                        _style_run_ar(r_f, 13)
                        if fk in ("begin", "separate"):
                            fc = OxmlElement("w:fldChar")
                            fc.set(qn("w:fldCharType"), fk)
                            r_f._r.append(fc)
                        else:
                            it = OxmlElement("w:instrText")
                            it.set(qn("xml:space"), "preserve")
                            it.text = fv
                            r_f._r.append(it)

                lbl = str(item["title"]).strip()
                pno_s = f"  —  ص {_to_ar_num(item['page_num'])}" if item.get("page_num") else ""
                is_top = int(item.get("level", 1)) == 1
                _add_ar_run(tp_row, lbl, size_pt=13.5 if is_top else 12.5, bold=is_top, color=RGBColor(0x12, 0x3D, 0x30) if is_top else RGBColor(0x22, 0x22, 0x22))
                if pno_s:
                    _add_ar_run(tp_row, pno_s, size_pt=12, color=RGBColor(0x66, 0x66, 0x66))

                if idx_t == len(toc_entries) - 1:
                    r_end = tp_row.add_run()
                    _style_run_ar(r_end, 13)
                    fc_e = OxmlElement("w:fldChar")
                    fc_e.set(qn("w:fldCharType"), "end")
                    r_end._r.append(fc_e)

    out_docx.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_docx))
    _inject_word_ooxml_enhancements(out_docx, book_meta_info.get("registry") or [], has_toc=has_word_toc)
    return out_docx


_EPUB_CSS = """/* ArabicBookStudio V67.4 — Clean Reflowable RTL EPUB3 CSS */
@charset "utf-8";
html, body {
  direction: rtl;
  text-align: justify;
  line-height: 1.85;
  margin: 0;
  padding: 0.6em 0.9em;
  font-size: 1em;
}
h1 { font-size: 1.55em; font-weight: bold; text-align: center; margin: 1.2em 0 0.7em 0; line-height: 1.4; }
h2 { font-size: 1.3em; font-weight: bold; text-align: center; margin: 1.0em 0 0.5em 0; line-height: 1.4; }
h3 { font-size: 1.15em; font-weight: bold; text-align: right; margin: 0.9em 0 0.4em 0; line-height: 1.4; }
p { margin: 0 0 0.65em 0; text-indent: 1em; font-size: 1em; }
p.poetry { text-align: center; text-indent: 0; margin: 0.45em 0; }
p.no-indent { text-indent: 0; }
.title-page { text-align: center; margin-top: 18%; }
.title-page p { text-align: center; text-indent: 0; }
.toc-list { list-style: none; padding-right: 0; margin: 1em 0; }
.toc-list li { margin: 0.45em 0; padding-bottom: 0.25em; border-bottom: 1px dotted #ccc; }
.toc-list li.lvl-2 { padding-right: 1.2em; }
.toc-list li.lvl-3 { padding-right: 2.2em; }
.toc-list a { text-decoration: none; color: inherit; }
strong, b { font-weight: 700 !important; }
aside.footnote, aside.footnote p { direction: rtl !important; text-align: right !important; unicode-bidi: embed !important; }
a.noteref { text-decoration: none; font-weight: bold; padding: 0 0.1em; }
a.noteref sup { font-size: 0.75em; }
section.footnotes { margin-top: 2em; padding-top: 0.8em; border-top: 1px solid #888; font-size: 0.88em; line-height: 1.65; }
aside.footnote { margin: 0.45em 0; }
aside.footnote p { text-indent: 0; margin: 0 0 0.35em 0; }
a.fn-back { text-decoration: none; font-weight: bold; margin-left: 0.25em; }
"""


def _render_epub_text_with_noterefs(text: str, reg_by_id: dict[int, dict], chapter_fns: list[dict]) -> str:
    marker_split_re = re.compile(r"(@@ABS_FN_\d+@@)")
    out_parts = []
    for piece in marker_split_re.split(text):
        if not piece:
            continue
        mm = re.fullmatch(r"@@ABS_FN_(\d+)@@", piece)
        if mm:
            fid = int(mm.group(1))
            item = reg_by_id.get(fid)
            if item is not None:
                lbl = "*" if item["is_star"] else f"({item['disp_label']})"
                out_parts.append(
                    f'<a epub:type="noteref" role="doc-noteref" id="fnref_{fid}" href="#fn_{fid}" class="noteref"><sup>{html.escape(lbl)}</sup></a>'
                )
                chapter_fns.append(item)
                continue
        out_parts.append(html.escape(piece, quote=False))
    return "".join(out_parts)


def build_clean_epub3(
    pages: list[dict],
    out_epub: Path,
    book_meta_info: dict[str, Any],
    book_title: str = "",
    author: str = "",
    is_partial_range: bool = False,
) -> Path:
    title, inferred_author, _pub = _infer_book_meta(pages, fallback_title=book_title)
    final_author = author or inferred_author
    reg_by_id = {int(f["fn_id"]): f for f in (book_meta_info.get("registry") or [])}
    orphans = book_meta_info.get("orphans") or []
    scanned_toc = book_meta_info.get("scanned_toc") or []
    # V69.7: اعتماد الفهرس المطابق للكتاب الكامل (Pass 1 & Pass 2)
    if not is_partial_range:
        scanned_toc = _v69_7_ex_get_reconciled_toc(book_meta_info, scanned_toc, title_hint=title, path_hint=str(out_epub))
    skip_raw_toc = (not is_partial_range) and (len(scanned_toc) >= 2)

    chapters: list[dict[str, Any]] = []
    cur_ch: dict[str, Any] | None = None
    heading_anchors: list[dict[str, Any]] = []
    page_to_ch_idx: dict[str, int] = {}
    h_seq = 0

    def _start_ch(ch_title: str) -> dict[str, Any]:
        c = {"title": ch_title or title, "body_parts": [], "fns": []}
        chapters.append(c)
        return c

    for pg in pages:
        ptype = pg.get("page_type", "body")
        if ptype == "blank":
            continue
        if skip_raw_toc and ptype == "toc":
            continue
        if (not is_partial_range) and ptype == "cover":
            continue

        pnum = _to_en_int(str(pg.get("page_number", "")))
        blocks = pg.get("blocks") or []
        if not blocks:
            continue

        first_is_real_h1 = (
            blocks[0].get("type") == "h1"
            and ptype in ("body", "title_page")
            and len(blocks[0].get("text", "")) <= 65
        )
        if cur_ch is None:
            init_title = blocks[0]["text"] if blocks[0].get("type") in ("h1", "h2") else title
            cur_ch = _start_ch(init_title)
        elif first_is_real_h1 and cur_ch["body_parts"]:
            cur_ch = _start_ch(blocks[0]["text"])

        ch_num = len(chapters)
        if pnum:
            page_to_ch_idx[pnum] = ch_num
            cur_ch["body_parts"].append(
                f'<span epub:type="pagebreak" role="doc-pagebreak" id="page_{pnum}" aria-label="{pnum}"></span>'
            )

        for blk in blocks:
            btype = blk.get("type", "paragraph")
            btxt = blk.get("text_with_markers") or blk.get("text", "")
            if btype == "poetry":
                btxt = str(btxt).replace("***", " — ")
            rendered = _render_epub_text_with_noterefs(btxt, reg_by_id, cur_ch["fns"])

            if btype in ("h1", "h2", "h3"):
                h_seq += 1
                hid = f"h_{h_seq}"
                cur_ch["body_parts"].append(f'<{btype} id="{hid}">{rendered}</{btype}>')
                plain_h = _norm_ws(blk.get("text", ""))
                if plain_h and plain_h != "بسم الله الرحمن الرحيم" and not (ptype == "title_page" and plain_h != "الإهداء"):
                    heading_anchors.append({
                        "title": plain_h,
                        "level": int(btype[1]),
                        "href": f"chapter_{ch_num:03d}.xhtml#{hid}",
                        "page_num": pnum,
                    })
            elif btype == "poetry":
                cur_ch["body_parts"].append(f'<p class="poetry">{rendered}</p>')
            else:
                cur_ch["body_parts"].append(f"<p>{rendered}</p>")

    if not chapters:
        chapters.append({"title": title, "body_parts": [f"<h1>{html.escape(title)}</h1>"], "fns": []})

    def _wrap_xhtml(doc_title: str, body_html: str) -> bytes:
        xhtml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<!DOCTYPE html>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
            'xml:lang="ar" lang="ar" dir="rtl">\n'
            '<head>\n'
            '  <meta charset="utf-8"/>\n'
            f'  <title>{html.escape(doc_title, quote=False)}</title>\n'
            '  <link rel="stylesheet" type="text/css" href="style/book.css"/>\n'
            '</head>\n'
            '<body dir="rtl">\n'
            f'{body_html}\n'
            '</body>\n'
            '</html>\n'
        )
        data = xhtml.encode("utf-8")
        ET.fromstring(data)
        return data

    author_html = f'<p class="no-indent">{html.escape(final_author, quote=False)}</p>' if final_author else ""
    # V69.7: صفحة الهوية المشروطة في EPUB3
    _v69_7_ep_tq, _v69_7_ep_role, _v69_7_ep_name = _v69_7_ex_resolve_identity(
        pages, book_meta_info=book_meta_info, publisher_hint=_pub, title_hint=title, path_hint=str(out_epub)
    )
    _tp_parts = [
        '<div style="text-align:center; margin-top:22%; padding:1.2em;">',
        '<p style="color:#9a8a62; margin-bottom:1.2em;">❖ ──────── ❖</p>',
        f'<h1 style="color:#123d30; margin:0.6em 0;">{html.escape(title, quote=False)}</h1>',
    ]
    if final_author:
        _tp_parts.append(f'<p style="margin:0.8em 0 0.4em; font-size:1.15em;">{html.escape(final_author, quote=False)}</p>')
    if _v69_7_ep_tq and _v69_7_ep_name:
        _tp_parts.append(
            f'<p style="margin:0.4em 0; font-size:1.0em;">{html.escape(_v69_7_ep_role + ": " + _v69_7_ep_name, quote=False)}</p>'
        )
    _tp_parts.append('<p style="color:#9a8a62; margin-top:1.4em;">❖ ──────── ❖</p>')
    _tp_parts.append('</div>')
    title_xhtml = _wrap_xhtml(title, "\n".join(_tp_parts))

    manifest_items = [
        '<item id="css" href="style/book.css" media-type="text/css"/>',
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="title" href="title_page.xhtml" media-type="application/xhtml+xml"/>',
    ]
    spine_items = ['<itemref idref="title"/>']
    epub_files: dict[str, bytes] = {
        "EPUB/style/book.css": _EPUB_CSS.encode("utf-8"),
        "EPUB/title_page.xhtml": title_xhtml,
    }

    for idx, ch in enumerate(chapters, 1):
        fname = f"chapter_{idx:03d}.xhtml"
        cid = f"ch{idx:03d}"
        parts = list(ch["body_parts"])
        if ch["fns"]:
            parts.append('<section class="footnotes" epub:type="footnotes" role="doc-endnotes">')
            for fn in ch["fns"]:
                fid = fn["fn_id"]
                lbl = "*" if fn["is_star"] else f"({fn['disp_label']})"
                _fn_clean_t = re.sub(r'^[\(\[]\s*[\)\]]\s*[-–—:.\s]*', '', str(fn["text"])).strip()
                parts.append(
                    f'<aside class="footnote" epub:type="footnote" role="doc-footnote" id="fn_{fid}" dir="rtl" style="direction:rtl;text-align:right;">'
                    f'<p dir="rtl" style="direction:rtl;text-align:right;unicode-bidi:embed;">&#x200F;<a class="fn-back" role="doc-backlink" href="#fnref_{fid}" aria-label="العودة إلى المتن">{html.escape(lbl)}</a> '
                    f'{html.escape(_fn_clean_t, quote=False)}</p>'
                    '</aside>'
                )
            parts.append("</section>")

        _ch_body_html = "\n".join(parts).replace("[[ABS_B]]", "<strong>").replace("[[/ABS_B]]", "</strong>")
        # [ABS_FIX_REVERSED_BRACKETS] قلب الأقواس المربعة المعكوسة ]نص عربي[ -> [نص عربي]
        def _abs_toggle_p_brackets(_m):
            _p = _m.group(0)
            if _p.count("[") + _p.count("]") < 2 or (_p.count("[") + _p.count("]")) % 2 != 0:
                return _p
            _state = [0]
            def _sw(_bm):
                _ch = "[" if _state[0] % 2 == 0 else "]"
                _state[0] += 1
                return _ch
            return re.sub(r"[\[\]]", _sw, _p)
        _ch_body_html = re.sub(r"<p\b[^>]*>.*?</p>", _abs_toggle_p_brackets, _ch_body_html, flags=re.S)
        _ch_body_html = re.sub(
            r'\((\s*(?:</?(?:strong|b|em|i|span)[^>]*>\s*)*)(<a[^>]*class="[^"]*noteref[^"]*"[^>]*>.*?</a>)((?:\s*</?(?:strong|b|em|i|span)[^>]*>)*)\)',
            r'\1\2\3',
            _ch_body_html,
            flags=re.S,
        )
        epub_files[f"EPUB/{fname}"] = _wrap_xhtml(ch["title"].replace("[[ABS_B]]", "").replace("[[/ABS_B]]", ""), _ch_body_html)
        manifest_items.append(f'<item id="{cid}" href="{fname}" media-type="application/xhtml+xml"/>')
        spine_items.append(f'<itemref idref="{cid}"/>')

    if False and orphans:  # V69.6: منع إنشاء unmatched_notes.xhtml في EPUB
        op_parts = ['<h1>هوامش تحتاج لمراجعة موضع إحالتها</h1>']
        for ofn in orphans:
            op_parts.append(
                f'<p class="no-indent">[ص {_to_ar_num(ofn["page_num"])} — ({html.escape(ofn["raw_num"], quote=False)})] '
                f'{html.escape(ofn["text"], quote=False)}</p>'
            )
        epub_files["EPUB/unmatched_notes.xhtml"] = _wrap_xhtml("هوامش للمراجعة", "\n".join(op_parts))
        manifest_items.append('<item id="unmatched" href="unmatched_notes.xhtml" media-type="application/xhtml+xml"/>')
        spine_items.append('<itemref idref="unmatched"/>')

    # Conditional TOC: Full Book gets full original TOC (nav.xhtml + visible toc_page.xhtml);
    # Partial page ranges get minimal EPUB3-valid nav.xhtml only (no visible toc_page.xhtml).
    nav_links: list[str] = []
    if not is_partial_range:
        resolved_toc: list[dict[str, Any]] = []
        if len(scanned_toc) >= 2:
            for st in scanned_toc:
                st_title = st["title"]
                st_pno = st.get("page_num", "")
                st_norm = _norm_ws(_strip_diac(st_title))
                href = ""
                for ha in heading_anchors:
                    ha_norm = _norm_ws(_strip_diac(ha["title"]))
                    if ha_norm == st_norm or st_norm in ha_norm or ha_norm in st_norm:
                        href = ha["href"]
                        break
                if not href and st_pno and st_pno in page_to_ch_idx:
                    href = f"chapter_{page_to_ch_idx[st_pno]:03d}.xhtml#page_{st_pno}"
                if not href:
                    href = "chapter_001.xhtml"
                resolved_toc.append({"title": st_title, "href": href, "level": int(st.get("level", 1))})
        elif heading_anchors:
            resolved_toc = heading_anchors
        else:
            for idx, ch in enumerate(chapters, 1):
                resolved_toc.append({"title": ch["title"], "href": f"chapter_{idx:03d}.xhtml", "level": 1})

        nav_links.append(f'<li><a href="title_page.xhtml">{html.escape(title, quote=False)}</a></li>')
        vis_toc_lis = []
        for rt in resolved_toc:
            nav_links.append(f'<li><a href="{rt["href"]}">{html.escape(rt["title"], quote=False)}</a></li>')
            lvl = int(rt.get("level", 1))
            vis_toc_lis.append(f'<li class="lvl-{lvl}"><a href="{rt["href"]}">{html.escape(rt["title"], quote=False)}</a></li>')

        if False and orphans:  # V69.6: منع إنشاء unmatched_notes.xhtml في EPUB
            nav_links.append('<li><a href="unmatched_notes.xhtml">هوامش للمراجعة</a></li>')

        if vis_toc_lis:
            toc_body = '<h1>فهرس الكتاب</h1>\n<ul class="toc-list">\n  ' + "\n  ".join(vis_toc_lis) + "\n</ul>"
            epub_files["EPUB/toc_page.xhtml"] = _wrap_xhtml("فهرس الكتاب", toc_body)
            manifest_items.append('<item id="toc_page" href="toc_page.xhtml" media-type="application/xhtml+xml"/>')
            spine_items.append('<itemref idref="toc_page"/>')
            nav_links.append('<li><a href="toc_page.xhtml">فهرس الكتاب</a></li>')
    else:
        nav_links.append(f'<li><a href="chapter_001.xhtml">{html.escape(title, quote=False)}</a></li>')

    nav_body = (
        '<nav epub:type="toc" id="toc" role="doc-toc">\n'
        '  <h1>فهرس الكتاب</h1>\n'
        '  <ol>\n    ' + "\n    ".join(nav_links) + '\n  </ol>\n'
        '</nav>'
    )
    epub_files["EPUB/nav.xhtml"] = _wrap_xhtml("فهرس الكتاب", nav_body)

    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    creator_xml = f'\n    <dc:creator>{html.escape(final_author, quote=False)}</dc:creator>' if final_author else ""
    safe_id = re.sub(r"[^a-zA-Z0-9]+", "-", out_epub.stem)[:24].strip("-") or "book"
    opf = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/opf" version="3.0" unique-identifier="bookid">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'    <dc:identifier id="bookid">urn:uuid:abs-v67-{safe_id}</dc:identifier>\n'
        f'    <dc:title>{html.escape(title, quote=False)}</dc:title>'
        f'{creator_xml}\n'
        '    <dc:language>ar</dc:language>\n'
        f'    <meta property="dcterms:modified">{modified}</meta>\n'
        '    <meta name="abs:pipeline" content="v67"/>\n'
        '  </metadata>\n'
        '  <manifest>\n    ' + "\n    ".join(manifest_items) + '\n  </manifest>\n'
        '  <spine page-progression-direction="rtl">\n    ' + "\n    ".join(spine_items) + '\n  </spine>\n'
        '</package>\n'
    )
    opf_bytes = opf.encode("utf-8")
    ET.fromstring(opf_bytes)
    epub_files["EPUB/content.opf"] = opf_bytes

    container_xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        '  <rootfiles>\n'
        '    <rootfile full-path="EPUB/content.opf" media-type="application/oebps-package+xml"/>\n'
        '  </rootfiles>\n'
        '</container>\n'
    ).encode("utf-8")

    out_epub.parent.mkdir(parents=True, exist_ok=True)
    tmp_p = out_epub.with_suffix(".v67_tmp.epub")
    with zipfile.ZipFile(tmp_p, "w") as zf:
        zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container_xml, compress_type=zipfile.ZIP_DEFLATED)
        for path_in_zip, data in epub_files.items():
            zf.writestr(path_in_zip, data, compress_type=zipfile.ZIP_DEFLATED)
    tmp_p.replace(out_epub)
    return out_epub


def convert_docx_with_footnotes_to_epub3(
    docx_path: str | Path,
    out_epub: str | Path | None = None,
    book_title: str = "",
    author: str = "",
) -> Path | None:
    dp = Path(docx_path)
    if not dp.exists():
        return None
    from lxml import etree as LET

    w = f"{{{W_NS}}}"
    fn_map: dict[str, str] = {}
    # [ABS_AUTO_SFD] فك رموز الخطوط الإسلامية تلقائياً على نسخة مؤقتة قبل القراءة
    _sfd_tmp = None
    try:
        import tempfile as _tf, shutil as _sh, symbol_font_decoder as _sfd
        _fd, _sfd_tmp = _tf.mkstemp(suffix=".docx", prefix="abs_sfd_")
        os.close(_fd)
        _sh.copy2(dp, _sfd_tmp)
        _sfd.sanitize_docx_runs_in_place(_sfd_tmp)
        dp = Path(_sfd_tmp)
    except Exception:
        pass
    with zipfile.ZipFile(dp, "r") as zin:
        if "word/footnotes.xml" not in zin.namelist():
            return None
        fn_xml = LET.fromstring(zin.read("word/footnotes.xml"))
        for fn_el in fn_xml.findall(f"{w}footnote"):
            fid = fn_el.get(f"{w}id", "")
            if fid in ("-1", "0", ""):
                continue
            txt = "".join(t.text or "" for t in fn_el.iter(f"{w}t")).strip()
            txt = re.sub(r'^[\(\[]\s*[\)\]]\s*[-–—:.\s]*', '', txt).strip()
            if txt:
                fn_map[fid] = normalize_arabic_text(txt)
        if not fn_map:
            return None
        doc_xml = LET.fromstring(zin.read("word/document.xml"))

    body = doc_xml.find(f"{w}body")
    if body is None:
        return None

    blocks: list[dict[str, Any]] = []
    fn_items: list[dict[str, Any]] = []
    disp_idx = 0

    for p_el in body.findall(f"{w}p"):
        style_el = p_el.find(f"{w}pPr/{w}pStyle")
        sval = (style_el.get(f"{w}val", "") if style_el is not None else "").lower()
        btype = "paragraph"
        if "heading1" in sval or "title" in sval:
            btype = "h1"
        elif "heading2" in sval:
            btype = "h2"
        elif "heading3" in sval:
            btype = "h3"

        parts = []
        for r_el in p_el.findall(f"{w}r"):
            _rpr = r_el.find(f"{w}rPr")
            _is_bold = False
            if _rpr is not None:
                for _bt in (f"{w}b", f"{w}bCs"):
                    _bel = _rpr.find(_bt)
                    if _bel is not None and (_bel.get(f"{w}val") or "1").lower() not in ("0", "false", "off"):
                        _is_bold = True
                        break
            for child in r_el:
                if child.tag == f"{w}t" and child.text:
                    parts.append(f"[[ABS_B]]{child.text}[[/ABS_B]]" if _is_bold else child.text)
                elif child.tag == f"{w}footnoteReference":
                    fid = child.get(f"{w}id", "")
                    if fid in fn_map:
                        is_star = child.get(f"{w}customMarkFollows") == "1"
                        if is_star:
                            parts.append("*")
                            fn_items.append({"num": "*", "text": re.sub(r"^\*\s*", "", fn_map[fid])})
                        else:
                            disp_idx += 1
                            ar_lbl = _to_ar_num(disp_idx)
                            parts.append(f"({ar_lbl})")
                            fn_items.append({"num": ar_lbl, "text": fn_map[fid]})
        _raw_joined = "".join(parts).replace("[[/ABS_B]][[ABS_B]]", "")
        _raw_joined = re.sub(r'\(\s*\(([0-9٠-٩]+)\)\s*\)', r'(\1)', _raw_joined)
        text = normalize_arabic_text(_raw_joined)
        if text and text != "فهرس الكتاب":
            blocks.append({"type": btype, "text": text})

    pages_synth = [{"page_number": 1, "page_type": "body", "meta": {"book_title": book_title or dp.stem, "author": author}, "blocks": blocks, "footnote_items": fn_items}]
    cleaned_pages, meta_info = prepare_and_clean_pages(pages_synth, diff_html_path=None)
    target_epub = Path(out_epub) if out_epub else dp.with_suffix(".epub")
    is_partial = bool(re.search(r"_p\d+-p\d+", dp.stem, re.IGNORECASE))
    return build_clean_epub3(cleaned_pages, target_epub, meta_info, book_title=book_title or dp.stem, author=author, is_partial_range=is_partial)


def write_v67_exceptions_report(
    pages: list[dict],
    meta_info: dict[str, Any],
    out_html: Path,
    book_title: str = "",
) -> Path:
    orphans = meta_info.get("orphans") or []
    blocked = meta_info.get("blocked_audit") or []
    stats = meta_info.get("stats") or {}

    failed_pages: list[tuple[str, str]] = []
    for pg in pages:
        pno = str(pg.get("page_number", ""))
        for b in (pg.get("blocks") or []):
            bt = str(b.get("text", ""))
            if "تعذر تفريغ الصفحة" in bt:
                failed_pages.append((pno, (bt[:90] + " — السبب: " + str(pg.get("error_reason", "غير محدد"))[:150])))
                break

    anomalies: list[tuple[str, str, str]] = []
    suspicious_hijri_re = re.compile(r"([٠-٩0-9]{4})\s*هـ")

    for pg in pages:
        pno = str(pg.get("page_number", ""))
        texts = [b.get("text", "") for b in (pg.get("blocks") or [])] + [f.get("text", "") for f in (pg.get("footnote_items") or [])]
        for t in texts:
            if "هـ ه" in t:
                anomalies.append((pno, "تاريخ مريب (هـ ه)", t[:110]))
            for hm in suspicious_hijri_re.finditer(t):
                yr = int(hm.group(1).translate(_EN_DIGITS))
                if yr > 1500:
                    anomalies.append((pno, f"سنة هجرية غير معتادة ({hm.group(0)})", t[max(0, hm.start() - 35): hm.end() + 35]))
            if t.count("«") != t.count("»"):
                anomalies.append((pno, "قوس اقتباس غير متوازن (« »)", t[:110]))
            if t.count("﴿") != t.count("﴾"):
                anomalies.append((pno, "قوس آية غير متوازن (﴿ ﴾)", t[:110]))

    def _tr(cols: list[str]) -> str:
        return "<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in cols) + "</tr>"

    orphan_rows = "".join(_tr([f"ص {o['page_num']}", o["raw_num"], o["text"][:180]]) for o in orphans)
    failed_rows = "".join(_tr([f"ص {p}", msg]) for p, msg in failed_pages)
    anom_rows = "".join(_tr([f"ص {p}", kind, sn]) for p, kind, sn in anomalies)
    blk_rows = "".join(_tr([f"ص {b['page']}", b["reason"], b["orig"], b["fixed"]]) for b in blocked)

    doc_html = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8"/>
<title>تقرير الاستثناءات السريع V67.4 — {html.escape(book_title)}</title>
<style>
  body {{ font-family: 'Segoe UI', Tahoma, sans-serif; background:#f7f5f0; color:#1f2421; margin:24px; line-height:1.7; }}
  .wrap {{ max-width:1100px; margin:auto; background:#fff; padding:24px 28px; border-radius:10px; box-shadow:0 2px 10px rgba(0,0,0,.06); }}
  h1 {{ color:#123d30; margin-top:0; border-bottom:2px solid #d8d2c5; padding-bottom:10px; }}
  h2 {{ color:#1d4e3e; margin-top:24px; }}
  .cards {{ display:flex; gap:10px; flex-wrap:wrap; margin:14px 0; }}
  .card {{ flex:1; min-width:130px; background:#f2efe8; padding:10px 14px; border-radius:8px; text-align:center; }}
  .card b {{ display:block; font-size:20px; color:#123d30; }}
  table {{ width:100%; border-collapse:collapse; margin-top:8px; font-size:13.5px; }}
  th, td {{ border:1px solid #dfd9cc; padding:7px 9px; vertical-align:top; text-align:right; }}
  th {{ background:#123d30; color:#fff; }}
  .ok {{ color:#14532d; background:#eef9f1; padding:10px 14px; border-radius:6px; }}
</style>
</head>
<body>
<div class="wrap">
  <h1>تقرير الاستثناءات السريع (V67.4) — {html.escape(book_title)}</h1>
  <div class="cards">
    <div class="card"><b>{stats.get('footnotes_linked', 0)} / {stats.get('footnotes_total', 0)}</b>هوامش مرتبطة</div>
    <div class="card"><b>{stats.get('dates_repaired', 0)}</b>تواريخ (٥ هـ) مُستعادة</div>
    <div class="card"><b>{stats.get('inline_fns_promoted', 0)}</b>هوامش مستخلصة</div>
    <div class="card"><b>{stats.get('stitched_continuations', 0)}</b>تكملات مدمجة</div>
    <div class="card"><b>{stats.get('audit_fixes_applied', 0)}</b>تصحيحات تدقيق آمنة</div>
    <div class="card"><b>{len(orphans)}</b>هوامش للمراجعة</div>
    <div class="card" style="background:{('#fde8e8' if failed_pages else '#eef9f1')};"><b style="color:{('#9b1c1c' if failed_pages else '#14532d')};">{len(failed_pages)}</b>صفحات تعذر تفريغها</div>
  </div>
  <h2>٠) صفحات تعذر تفريغها ({len(failed_pages)})</h2>
  {f"<table><thead><tr><th>الصفحة</th><th>رسالة التعذر</th></tr></thead><tbody>{failed_rows}</tbody></table>" if failed_rows else "<p class='ok'>تم تفريغ جميع الصفحات بنجاح دون أي تعذر ✅</p>"}
  <h2>١) الهوامش غير المرتبطة ({len(orphans)})</h2>
  {f"<table><thead><tr><th>الصفحة</th><th>الرقم</th><th>النص</th></tr></thead><tbody>{orphan_rows}</tbody></table>" if orphan_rows else "<p class='ok'>جميع الهوامش مرتبطة بنجاح ✅</p>"}
  <h2>٢) تنبيهات التواريخ والأقواس ({len(anomalies)})</h2>
  {f"<table><thead><tr><th>الصفحة</th><th>النوع</th><th>المقتطف</th></tr></thead><tbody>{anom_rows}</tbody></table>" if anom_rows else "<p class='ok'>لا توجد تنبيهات تواريخ أو أقواس ✅</p>"}
  <h2>٣) تعديلات التدقيق المحجوبة بحارس الأمان ({len(blocked)})</h2>
  {f"<table><thead><tr><th>الصفحة</th><th>سبب الحجب</th><th>النص الأصلي المحفوظ</th><th>اقتراح التدقيق المحجوب</th></tr></thead><tbody>{blk_rows}</tbody></table>" if blk_rows else "<p class='ok'>لم يُحجب أي تعديل.</p>"}
</div>
</body>
</html>"""
    out_html.write_text(doc_html, encoding="utf-8")
    return out_html


def rebuild_from_review_flags(
    flags_json_path: Path,
    out_docx: Path | None = None,
    out_epub: Path | None = None,
    diff_html_path: Path | None = None,
    export_docx: bool = True,
) -> dict[str, Any]:
    raw_pages = json.loads(flags_json_path.read_text(encoding="utf-8"))
    if not isinstance(raw_pages, list) or not raw_pages:
        return {"ok": False, "error": "empty review_flags.json"}

    stem = flags_json_path.name.replace("_review_flags.json", "")
    if diff_html_path is None:
        diff_html_path = _find_best_audit_diff(flags_json_path.parent, stem)

    cleaned_pages, meta_info = prepare_and_clean_pages(raw_pages, diff_html_path=diff_html_path)
    title, author, publisher = _infer_book_meta(cleaned_pages, fallback_title=stem)
    is_partial, p_min, p_max = _detect_partial_range(cleaned_pages, stem)
    meta_info["stats"]["is_partial_range"] = is_partial

    res: dict[str, Any] = {
        "ok": True,
        "title": title,
        "is_partial_range": is_partial,
        "diff_used": str(diff_html_path.name) if diff_html_path else None,
        "stats": meta_info["stats"],
    }

    if export_docx and out_docx is not None:
        build_clean_a5_docx(
            cleaned_pages,
            out_docx,
            meta_info,
            book_title=title,
            author=author,
            publisher=publisher,
            is_partial_range=is_partial,
            page_range=(p_min, p_max),
        )
        res["docx_path"] = str(out_docx)

    if out_epub is not None:
        build_clean_epub3(
            cleaned_pages,
            out_epub,
            meta_info,
            book_title=title,
            author=author,
            is_partial_range=is_partial,
        )
        res["epub_path"] = str(out_epub)

    exc_target = (out_epub or out_docx or flags_json_path).with_name(f"{stem}_v67_exceptions.html")
    write_v67_exceptions_report(cleaned_pages, meta_info, exc_target, book_title=title)
    res["exceptions_report"] = str(exc_target)
    return res


def epub_has_v66_marker(epub_path: Path) -> bool:
    try:
        with zipfile.ZipFile(epub_path, "r") as zf:
            for name in zf.namelist():
                if name.lower().endswith(".opf"):
                    txt = zf.read(name).decode("utf-8", errors="replace")
                    return 'name="abs:pipeline" content="v66"' in txt or 'name="abs:pipeline" content="v67"' in txt
    except Exception:
        pass
    return False

# === V69.15 FULL QA FIXES: المصادر + التحقق البصري + تنظيف النص + فهرس EPUB الحتمي ===
_V69_15_ACTIVE_DIFF_HTML: Path | None = None

_V69_15_AR_TO_EN_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_V69_15_EN_TO_AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")

_V69_15_LATIN_IN_AR_MAP = {
    "b": "ب", "B": "ب",
    "t": "ت", "T": "ت",
    "n": "ن", "N": "ن",
    "s": "س", "S": "س",
    "y": "ي", "Y": "ي",
    "r": "ر", "R": "ر",
    "f": "ف", "F": "ف",
    "k": "ك", "K": "ك",
    "h": "ه", "H": "ه",
}

_V69_15_BIB_HEAD_RE = re.compile(
    r"(?:مصادر\s+(?:الكتاب|المقتل|البحث|الدراسة)|المصادر\s+والمراجع|فهرس\s+المصادر|تراجم\s+مؤلفيها)"
)
_V69_15_BIB_END_RE = re.compile(
    r"(?:مراكز\s+التوزيع|فهرس\s+الكتاب|فهرس\s+الموضوعات|المحتويات|الخاتمة)"
)
_V69_15_BIB_ENTRY_TEXT_RE = re.compile(
    r"(?:^.{2,130}:\s*(?:لـ|لأبي|لأبى|لمحب|لحافظ|للحافظ|لملا|لشيخ|للشيخ|لجمال|لعلاء|لأحمد|لمحمد|لعبد|لابن|للأستاذ|للطبراني|للفقيه|للسيد|للإمام|لإمام|للمؤلف)"
    r"|(?:المتوفّ?ى\s+سنة|طبع\s+(?:دار|مكتبة|مؤسسة|المطبعة)|الطبعة\s+(?:الأولى|الثانية|الثالثة|الرابعة)|بتحقيق\s+))"
)
_V69_15_SRC_NUM_RE = re.compile(r"^\s*([0-9٠-٩۰-۹]{1,3})\s*[-–ـ.]?\s+.{4,}")
_V69_15_SKIP_TOC_RE = re.compile(r"^(?:بسم\s+الله\s+الرحمن\s+الرحيم|ترجمته)\s*[:.]?$")


def _v69_15_to_int(val: object, default: int = 0) -> int:
    s = str(val or "").translate(_V69_15_AR_TO_EN_DIGITS)
    m = re.search(r"\d+", s)
    return int(m.group(0)) if m else default


def _v69_15_norm_cmp(text: str) -> str:
    s = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", str(text or ""))
    s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ٱ", "ا").replace("ى", "ي").replace("ة", "ه")
    s = re.sub(r"[^\u0621-\u064A0-9٠-٩۰-۹\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip().lower()


def _v69_15_apply_vis_pair(text: str, old_s: str, new_s: str) -> str:
    """يطبق تصحيحاً بصرياً بدقة مع مرونة هـ/ه في التواريخ المزدوجة مثل: ٧٣ هـ هـ ↔ ٧٣ هـ ه."""
    if not text or not old_s:
        return text
    if old_s in text:
        return text.replace(old_s, new_s)
    m_yr = re.match(r"^([0-9٠-٩]{1,4})\s*هـ?\s*هـ?$", old_s)
    if m_yr:
        dig = re.escape(m_yr.group(1))
        pat = re.compile(rf"(?<![0-9٠-٩]){dig}\s*هـ?\s+هـ?(?=[\s.,،؛:)\]]|$)")
        return pat.sub(new_s, text)
    return text


def _v69_15_sanitize_text(text: str) -> str:
    """منظّف عربي حتمي آمن لا يُسقط أي سنة هجرية مزدوجة غير محقَّقة."""
    if not text:
        return ""
    s = str(text)

    def _fix_mixed_lat(m: re.Match) -> str:
        tok = m.group(0)
        if any(sep in tok for sep in ("@", "http", "www", ".com", ".net", ".org")):
            return tok
        ch_l = m.group(1)
        if ch_l in _V69_15_LATIN_IN_AR_MAP:
            return _V69_15_LATIN_IN_AR_MAP[ch_l] + m.group(2)
        return tok

    s = re.sub(r"(?<![A-Za-z0-9._/@-])([A-Za-z])([\u0621-\u064A\u064B-\u065F]{2,})", _fix_mixed_lat, s)
    s = s.replace("ةين", "يّن").replace("ةون", "يّون")
    s = re.sub(r"\b(الشيخ|السيد|الأستاذ|الدكتور|الإمام)(قيس|محمد|أحمد|علي|حسن|حسين|جعفر|موسى|عبد)\b", r"\1 \2", s)
    s = re.sub(r"«\s+", "«", s)
    s = re.sub(r"\s+»", "»", s)
    if s.count("«") == 0 and s.count("»") == 2:
        s = s.replace("»", "«", 1)
    s = re.sub(r"(?<!\S)ب(?=«)", "بـ", s)
    return s


def _v69_15_parse_visual_checks(diff_html_path: Path | None) -> list[tuple[int, str, str]]:
    if diff_html_path is None:
        return []
    dp = Path(diff_html_path)
    if not dp.is_file():
        return []
    try:
        import html as _h
        raw = dp.read_text(encoding="utf-8", errors="replace")
        m_sec2 = re.search(r"<h2>٢\)\s*التحقق البصري المزدوج[\s\S]*?</h2>\s*<ul>([\s\S]*?)</ul>", raw)
        if not m_sec2:
            return []
        fixes: list[tuple[int, str, str]] = []
        for li in re.findall(r"<li>([\s\S]*?)</li>", m_sec2.group(1)):
            plain = _h.unescape(re.sub(r"<[^>]+>", "", li)).strip()
            m_p = re.search(r"ص\s*([0-9٠-٩۰-۹]+)", plain)
            m_pair = re.search(r"«([^»]+)»\s*←\s*«([^»]+)»", plain)
            if not m_p or not m_pair:
                continue
            pnum = _v69_15_to_int(m_p.group(1), 0)
            old_s = m_pair.group(1).strip()
            new_s = m_pair.group(2).strip()
            if pnum > 0 and old_s and new_s and old_s != new_s:
                if re.sub(r"\s+", "", old_s) == re.sub(r"\s+", "", new_s) and "..." in old_s:
                    continue
                fixes.append((pnum, old_s, new_s))
        return fixes
    except Exception:
        return []


def _v69_15_fix_bibliography_and_pages(pages: list[dict], diff_html_path: Path | None = None) -> list[dict]:
    if not isinstance(pages, list) or not pages:
        return pages

    vis_fixes = _v69_15_parse_visual_checks(diff_html_path)
    vis_by_page: dict[int, list[tuple[str, str]]] = {}
    for pn, old_s, new_s in vis_fixes:
        vis_by_page.setdefault(pn, []).append((old_s, new_s))

    def _apply_page_text_fixes(txt: str, pn: int) -> str:
        out = str(txt or "")
        for old_s, new_s in vis_by_page.get(pn, []):
            out = _v69_15_apply_vis_pair(out, old_s, new_s)
        for _all_pn, old_s, new_s in vis_fixes:
            if ("هـ ه" in old_s or old_s == "bكر" or old_s.endswith("*")):
                out = _v69_15_apply_vis_pair(out, old_s, new_s)
        return _v69_15_sanitize_text(out)

    in_sources = False
    for idx, pg in enumerate(pages):
        if not isinstance(pg, dict):
            continue
        pn = _v69_15_to_int(pg.get("page_number"), 0)
        blocks = pg.get("blocks")
        if not isinstance(blocks, list):
            blocks = []
            pg["blocks"] = blocks
        fns = pg.get("footnote_items")
        if not isinstance(fns, list):
            fns = []
            pg["footnote_items"] = fns

        for b in blocks:
            if not isinstance(b, dict):
                continue
            btype = str(b.get("type") or "").lower()
            btxt = str(b.get("text") or "").strip()
            if btype in ("h1", "h2", "h3") and _V69_15_BIB_HEAD_RE.search(btxt):
                in_sources = True
            elif btype in ("h1", "h2") and _V69_15_BIB_END_RE.search(btxt):
                in_sources = False

            if in_sources:
                if re.match(r"^ترجمته\s*[:.]?$", btxt):
                    b["type"] = "paragraph"
                    b["text"] = "ترجمته:"
                elif btype in ("h1", "h2", "h3") and _V69_15_SRC_NUM_RE.match(btxt):
                    b["type"] = "h2"

        if in_sources and fns:
            kept_fns: list[dict] = []
            promoted_blocks: list[dict] = []
            for fn in fns:
                if not isinstance(fn, dict):
                    continue
                ftxt = str(fn.get("text") or "").strip()
                fnum_raw = str(fn.get("num") or "").strip()
                fnum_int = _v69_15_to_int(fnum_raw, 0)
                if fnum_int > 0 and _V69_15_BIB_ENTRY_TEXT_RE.search(ftxt):
                    num_ar = str(fnum_int).translate(_V69_15_EN_TO_AR_DIGITS)
                    ref_pat = re.compile(rf"\s*[\(\[]\s*(?:{re.escape(fnum_raw)}|{fnum_int}|{num_ar})\s*[\)\]]")
                    for b in blocks:
                        if isinstance(b, dict) and b.get("text"):
                            b["text"] = ref_pat.sub("", str(b["text"]))
                    if pg.get("body"):
                        pg["body"] = ref_pat.sub("", str(pg["body"]))
                    full_src_txt = f"{num_ar} - {ftxt}"
                    if idx + 1 < len(pages) and isinstance(pages[idx + 1], dict):
                        nxt_blocks = pages[idx + 1].get("blocks") or []
                        if nxt_blocks and isinstance(nxt_blocks[0], dict):
                            nt = str(nxt_blocks[0].get("text") or "").strip()
                            if re.match(r"^(?:[0-9٠-٩]{3,4}\s*[مـ]|بتحقيق|طبع\s+|الطبعة\s+)", nt) and len(nt) < 160:
                                full_src_txt = full_src_txt.rstrip() + " " + nt
                                nxt_blocks.pop(0)
                    promoted_blocks.append({"type": "h2", "text": _apply_page_text_fixes(full_src_txt, pn)})
                else:
                    kept_fns.append(fn)
            if promoted_blocks:
                blocks.extend(promoted_blocks)
                pg["footnote_items"] = kept_fns
                if isinstance(pg.get("headings"), list):
                    for pb in promoted_blocks:
                        pg["headings"].append({"level": "h2", "title": pb["text"]})
                pg["footnotes"] = "\n".join(
                    f"[{fn.get('num', '')}] {fn.get('text', '')}" for fn in kept_fns if isinstance(fn, dict)
                )

        if isinstance(pg.get("headings"), list):
            new_hs = []
            for h in pg["headings"]:
                if not isinstance(h, dict):
                    continue
                ht = _apply_page_text_fixes(str(h.get("title") or "").strip(), pn)
                if re.match(r"^ترجمته\s*[:.]?$", ht):
                    continue
                lvl = str(h.get("level") or "h2").lower()
                if in_sources and _V69_15_SRC_NUM_RE.match(ht):
                    lvl = "h2"
                new_hs.append({"level": lvl, "title": ht})
            pg["headings"] = new_hs

        for b in blocks:
            if isinstance(b, dict) and b.get("text"):
                b["text"] = _apply_page_text_fixes(str(b["text"]), pn)
        for fn in pg.get("footnote_items") or []:
            if isinstance(fn, dict) and fn.get("text"):
                fn["text"] = _apply_page_text_fixes(str(fn["text"]), pn)
        if pg.get("body"):
            pg["body"] = _apply_page_text_fixes(str(pg["body"]), pn)
        if pg.get("footnotes"):
            pg["footnotes"] = _apply_page_text_fixes(str(pg["footnotes"]), pn)

    return pages


def _v69_15_shorten_toc_label(raw_title: str, max_len: int = 85) -> str:
    t = re.sub(r"\s+", " ", str(raw_title or "")).strip()
    if len(t) <= max_len:
        return t
    if _V69_15_SRC_NUM_RE.match(t):
        head = t.split(":", 1)[0].strip() if ":" in t else t
        for sep in ("، ويعرف", "، المعروف", "، الشهير"):
            if sep in head and len(head.split(sep, 1)[0].strip()) >= 8:
                head = head.split(sep, 1)[0].strip()
        if 5 <= len(head) <= max_len:
            return head
    cut = t[:max_len].rsplit(" ", 1)[0].strip()
    return (cut or t[:max_len]).rstrip("،؛:.") + "…"


def _v69_15_postprocess_epub_and_rebuild_toc(epub_path: Path, book_title: str = "", diff_html_path: Path | None = None) -> None:
    import html as _h
    import zipfile as _zf
    import xml.etree.ElementTree as _ET

    ep = Path(epub_path)
    if not ep.is_file():
        return

    vis_fixes = _v69_15_parse_visual_checks(diff_html_path)
    global_safe_fixes = [
        (old_s, new_s) for _pn, old_s, new_s in vis_fixes
        if ("هـ ه" in old_s or old_s == "bكر" or old_s.endswith("*"))
    ]

    with _zf.ZipFile(ep, "r") as zin:
        entries = {nm: zin.read(nm) for nm in zin.namelist()}

    opf_name = "EPUB/content.opf"
    if opf_name not in entries:
        for nm in entries:
            if nm.lower().endswith(".opf"):
                opf_name = nm
                break
    opf_txt = entries[opf_name].decode("utf-8", errors="replace")
    opf_base = opf_name.rsplit("/", 1)[0] + "/" if "/" in opf_name else ""

    manifest_map: dict[str, str] = {}
    spine_ids: list[str] = []
    try:
        o_root = _ET.fromstring(opf_txt.encode("utf-8"))
        for el in o_root.iter():
            if el.tag.endswith("item"):
                iid = el.attrib.get("id", "")
                href = el.attrib.get("href", "")
                if iid and href:
                    manifest_map[iid] = href
            elif el.tag.endswith("itemref"):
                idref = el.attrib.get("idref", "")
                if idref:
                    spine_ids.append(idref)
    except Exception:
        return

    toc_entries: list[dict] = []
    in_sources_ch = False
    norm_book_title = _v69_15_norm_cmp(book_title)
    h_re = re.compile(r"<h([1-3])([^>]*)>([\s\S]*?)</h\1>", re.IGNORECASE)

    for idref in spine_ids:
        href = manifest_map.get(idref, "")
        if not href or href.lower() in ("title_page.xhtml", "toc_page.xhtml", "nav.xhtml"):
            continue
        zip_nm = opf_base + href
        if zip_nm not in entries or not zip_nm.lower().endswith(".xhtml"):
            continue
        raw_x = entries[zip_nm].decode("utf-8", errors="replace")

        def _clean_text_nodes(x_str: str) -> str:
            parts = re.split(r"(<[^>]+>)", x_str)
            for pi in range(0, len(parts), 2):
                seg = parts[pi]
                if not seg.strip():
                    continue
                for old_s, new_s in global_safe_fixes:
                    seg = _v69_15_apply_vis_pair(seg, old_s, new_s)
                seg = _v69_15_sanitize_text(seg)
                parts[pi] = seg
            return "".join(parts)

        raw_x = _clean_text_nodes(raw_x)

        m_body = re.search(r"<body[^>]*>([\s\S]*?)</body>", raw_x, re.IGNORECASE)
        body_plain = _h.unescape(re.sub(r"<[^>]+>", " ", m_body.group(1))) if m_body else ""
        word_cnt = len(body_plain.split())

        def _rewrite_heading(m: re.Match) -> str:
            nonlocal in_sources_ch
            lvl = int(m.group(1))
            attrs = m.group(2) or ""
            inner = m.group(3) or ""
            plain_t = re.sub(r"\s+", " ", _h.unescape(re.sub(r"<[^>]+>", " ", inner))).strip()
            norm_t = _v69_15_norm_cmp(plain_t)
            m_id = re.search(r'\bid\s*=\s*["\']([^"\']+)["\']', attrs)
            hid = m_id.group(1) if m_id else ""

            if _V69_15_BIB_HEAD_RE.search(plain_t):
                in_sources_ch = True
                lvl = 1
            elif _V69_15_BIB_END_RE.search(plain_t):
                in_sources_ch = False
                lvl = 1

            if re.match(r"^ترجمته\s*[:.]?$", plain_t):
                id_attr = f' id="{hid}"' if hid else ""
                return f'<p{id_attr} class="no-indent"><strong>ترجمته:</strong></p>'

            skip_toc = bool(_V69_15_SKIP_TOC_RE.match(plain_t))
            is_catalog_pg = bool(re.search(r"ISBN|جميع\s+الحقوق|الطبعة\s+الأولى\s*/\s*[0-9٠-٩]+\s*نسخة", body_plain))
            bt_words = set(norm_book_title.split()) if norm_book_title else set()
            t_words = set(norm_t.split()) if norm_t else set()
            is_title_dup = bool(bt_words and t_words and (norm_t == norm_book_title or norm_t in norm_book_title or norm_book_title in norm_t or (len(t_words) >= 2 and t_words <= bt_words)))
            if is_title_dup and (word_cnt < 120 or is_catalog_pg):
                skip_toc = True
            if is_catalog_pg and word_cnt < 120:
                skip_toc = True
            if in_sources_ch and _V69_15_SRC_NUM_RE.match(plain_t):
                lvl = 2

            if not skip_toc and hid and plain_t:
                toc_entries.append({
                    "level": lvl,
                    "title": _v69_15_shorten_toc_label(plain_t, max_len=85),
                    "href": f"{href}#{hid}",
                })

            return f"<h{lvl}{attrs}>{inner}</h{lvl}>"

        new_x = h_re.sub(_rewrite_heading, raw_x)
        entries[zip_nm] = new_x.encode("utf-8")

    if toc_entries:
        title_label = book_title.strip() if book_title else "بداية الكتاب"
        nav_lines = [
            '<?xml version="1.0" encoding="utf-8"?>',
            '<!DOCTYPE html>',
            '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="ar" lang="ar" dir="rtl">',
            '<head>',
            '  <meta charset="utf-8"/>',
            '  <title>فهرس الكتاب</title>',
            '  <link rel="stylesheet" type="text/css" href="style/book.css"/>',
            '</head>',
            '<body dir="rtl">',
            '<nav epub:type="toc" id="toc" role="doc-toc">',
            '  <h1>فهرس الكتاب</h1>',
            '  <ol>',
            f'    <li><a href="title_page.xhtml">{_h.escape(title_label, quote=False)}</a></li>',
        ]
        open_l1 = False
        open_l2 = False
        for ent in toc_entries:
            lvl = ent["level"]
            esc_t = _h.escape(ent["title"], quote=False)
            esc_h = _h.escape(ent["href"], quote=True)
            if lvl == 1:
                if open_l2:
                    nav_lines.append("      </ol></li>")
                    open_l2 = False
                if open_l1:
                    nav_lines.append("    </ol></li>")
                    open_l1 = False
                nav_lines.append(f'    <li><a href="{esc_h}">{esc_t}</a>')
                nav_lines.append("      <ol>")
                open_l1 = True
            elif lvl == 2:
                if not open_l1:
                    nav_lines.append(f'    <li><a href="{esc_h}">{esc_t}</a><ol>')
                    open_l1 = True
                    continue
                if open_l2:
                    nav_lines.append("      </ol></li>")
                    open_l2 = False
                nav_lines.append(f'      <li><a href="{esc_h}">{esc_t}</a>')
                nav_lines.append("        <ol>")
                open_l2 = True
            else:
                if not open_l1:
                    nav_lines.append(f'    <li><a href="{esc_h}">{esc_t}</a><ol>')
                    open_l1 = True
                    continue
                if not open_l2:
                    nav_lines.append(f'      <li><a href="{esc_h}">{esc_t}</a><ol>')
                    open_l2 = True
                    continue
                nav_lines.append(f'        <li><a href="{esc_h}">{esc_t}</a></li>')
        if open_l2:
            nav_lines.append("      </ol></li>")
        if open_l1:
            nav_lines.append("    </ol></li>")
        if (opf_base + "toc_page.xhtml") in entries:
            nav_lines.append('    <li><a href="toc_page.xhtml">فهرس الكتاب</a></li>')
        nav_lines.extend(["  </ol>", "</nav>", "</body>", "</html>", ""])
        nav_final = re.sub(r"\s*<ol>\s*</ol>", "", "\n".join(nav_lines))
        entries[opf_base + "nav.xhtml"] = nav_final.encode("utf-8")

        if (opf_base + "toc_page.xhtml") in entries:
            tp_lines = [
                '<?xml version="1.0" encoding="utf-8"?>',
                '<!DOCTYPE html>',
                '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="ar" lang="ar" dir="rtl">',
                '<head>',
                '  <meta charset="utf-8"/>',
                '  <title>فهرس الكتاب</title>',
                '  <link rel="stylesheet" type="text/css" href="style/book.css"/>',
                '</head>',
                '<body dir="rtl">',
                '<h1>فهرس الكتاب</h1>',
                '<ul class="toc-list">',
            ]
            for ent in toc_entries:
                tp_lines.append(f'  <li class="lvl-{ent["level"]}"><a href="{_h.escape(ent["href"], quote=True)}">{_h.escape(ent["title"], quote=False)}</a></li>')
            tp_lines.extend(["</ul>", "</body>", "</html>", ""])
            entries[opf_base + "toc_page.xhtml"] = "\n".join(tp_lines).encode("utf-8")

    if 'name="abs:fix" content="v69.15"' not in opf_txt and "</metadata>" in opf_txt:
        opf_txt = opf_txt.replace("</metadata>", '    <meta name="abs:fix" content="v69.15"/>\n  </metadata>', 1)
        entries[opf_name] = opf_txt.encode("utf-8")

    tmp_ep = ep.with_suffix(".epub.v6915.tmp")
    with _zf.ZipFile(tmp_ep, "w") as zout:
        if "mimetype" in entries:
            zi = _zf.ZipInfo("mimetype")
            zi.compress_type = _zf.ZIP_STORED
            zout.writestr(zi, entries["mimetype"])
        for nm, payload in entries.items():
            if nm == "mimetype":
                continue
            zout.writestr(nm, payload, compress_type=_zf.ZIP_DEFLATED)
    tmp_ep.replace(ep)


if "prepare_and_clean_pages" in globals() and not getattr(globals()["prepare_and_clean_pages"], "_v69_15_wrapped", False):
    _v69_15_orig_prep = prepare_and_clean_pages

    def prepare_and_clean_pages(*args, **kwargs):
        diff_p = kwargs.get("diff_html_path") or _V69_15_ACTIVE_DIFF_HTML
        raw_p = args[0] if args else kwargs.get("raw_pages") or kwargs.get("pages")
        if isinstance(raw_p, list):
            try:
                _v69_15_fix_bibliography_and_pages(raw_p, diff_html_path=Path(diff_p) if diff_p else None)
            except Exception:
                pass
        cleaned, meta = _v69_15_orig_prep(*args, **kwargs)
        try:
            _v69_15_fix_bibliography_and_pages(cleaned, diff_html_path=Path(diff_p) if diff_p else None)
        except Exception:
            pass
        return cleaned, meta

    prepare_and_clean_pages._v69_15_wrapped = True


if "build_clean_epub3" in globals() and not getattr(globals()["build_clean_epub3"], "_v69_15_wrapped", False):
    _v69_15_orig_epub = build_clean_epub3

    def build_clean_epub3(*args, **kwargs):
        out_p = _v69_15_orig_epub(*args, **kwargs)
        try:
            bt = str(kwargs.get("book_title") or "")
            _v69_15_postprocess_epub_and_rebuild_toc(
                Path(out_p),
                book_title=bt,
                diff_html_path=_V69_15_ACTIVE_DIFF_HTML,
            )
        except Exception:
            pass
        return out_p

    build_clean_epub3._v69_15_wrapped = True


if "rebuild_from_review_flags" in globals() and not getattr(globals()["rebuild_from_review_flags"], "_v69_15_wrapped", False):
    _v69_15_orig_rebuild = rebuild_from_review_flags

    def rebuild_from_review_flags(flags_json_path: Path, *args, **kwargs):
        global _V69_15_ACTIVE_DIFF_HTML
        fp = Path(flags_json_path)
        diff_cand = kwargs.get("diff_html_path")
        if diff_cand is None and callable(globals().get("_find_best_audit_diff")):
            try:
                stem = fp.name.replace("_review_flags.json", "")
                diff_cand = _find_best_audit_diff(fp.parent, stem)
            except Exception:
                diff_cand = None
        if diff_cand is None:
            stem = fp.name.replace("_review_flags.json", "")
            cands = sorted(fp.parent.glob(f"{stem}_audit_diff*.html"), key=lambda x: x.stat().st_size, reverse=True)
            if cands:
                diff_cand = cands[0]
        _V69_15_ACTIVE_DIFF_HTML = Path(diff_cand) if diff_cand else None
        try:
            return _v69_15_orig_rebuild(flags_json_path, *args, **kwargs)
        finally:
            _V69_15_ACTIVE_DIFF_HTML = None

    rebuild_from_review_flags._v69_15_wrapped = True
# === END V69.15 EXPORTER ===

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
