# -*- coding: utf-8 -*-
"""
ArabicBookStudio V67.3 — Fast Selective Visual Verification & Model Escalation
Uses verified fast Gemini models only (no dead/slow model retries) and ignores split footnote paragraphs.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

_EN_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_FN_REF_RE = re.compile(r"\(([٠-٩0-9]{1,3})\)")
_CORRUPT_FIVE_RE = re.compile(r"[٠-٩0-9]{2,3}\s*هـ?\s+هـ?")
_MIXED_SCRIPT_RE = re.compile(
    r"[\u0600-\u06ff]+[A-Za-z\u0400-\u04ff]+[\u0600-\u06ff]*|"
    r"[\u0600-\u06ff]*[A-Za-z\u0400-\u04ff]+[\u0600-\u06ff]+"
)
_BENIGN_FLAG_RE = re.compile(r"(@|https?://|isbn|www\.|^\(\*\)$|^[+\-\d٠-٩\s]{7,}$)", re.IGNORECASE)
_SPLIT_FN_STARTERS = ("قال:", "قالت:", "وبعده ", "وفي رواية", "ثم قال", "ثمّ قال", "وهو في ")

# Verified fast vision models only (eliminates 18-min timeout stalls)
_ESCALATION_MODELS = (
    "gemini-3-flash-preview",
    "gemini-2.5-flash",
)


def _to_en_num(s: str) -> str:
    return re.sub(r"[^\d]", "", str(s or "").translate(_EN_DIGITS))


def _page_fn_sets(page_obj: dict) -> tuple[set[str], set[str]]:
    in_text: set[str] = set()
    for blk in page_obj.get("blocks") or []:
        if str(blk.get("type", "")).lower() == "footnote_continuation":
            continue
        for m in _FN_REF_RE.finditer(str(blk.get("text", ""))):
            en = _to_en_num(m.group(1))
            if en:
                in_text.add(en)

    fn_nums: set[str] = set()
    items = page_obj.get("footnote_items") or []
    for idx, fn in enumerate(items):
        raw_t = str(fn.get("text", "")).strip()
        raw_n = str(fn.get("num", "")).strip()
        if raw_t.startswith("(*)"):
            continue
        # Ignore obvious ASCII-numbered split paragraph of the previous footnote
        if idx > 0 and raw_n.isascii() and not str(items[idx - 1].get("num", "")).strip().isascii():
            if any(raw_t.startswith(st) for st in _SPLIT_FN_STARTERS):
                continue
        en = _to_en_num(raw_n)
        if en:
            fn_nums.add(en)

    return in_text, fn_nums


def detect_true_footnote_mismatches(pages_data: list[dict]) -> list[dict[str, Any]]:
    per_page: list[dict[str, Any]] = []
    for idx, pg in enumerate(pages_data):
        if not isinstance(pg, dict) or pg.get("page_type") in ("blank", "cover", "cataloging", "toc"):
            per_page.append({"idx": idx, "missing": set(), "orphan": set()})
            continue
        in_t, fn_s = _page_fn_sets(pg)
        per_page.append({
            "idx": idx,
            "page": int(pg.get("page_number", 0) or 0),
            "missing": set(in_t - fn_s),
            "orphan": set(fn_s - in_t),
        })

    n = len(per_page)
    for i in range(n):
        if not per_page[i]["missing"]:
            continue
        for step in (1, 2):
            if i + step < n and per_page[i + step]["orphan"]:
                shared = per_page[i]["missing"] & per_page[i + step]["orphan"]
                if shared:
                    per_page[i]["missing"] -= shared
                    per_page[i + step]["orphan"] -= shared

    issues: list[dict[str, Any]] = []
    for entry in per_page:
        if entry["missing"] or entry["orphan"]:
            issues.append({
                "idx": entry["idx"],
                "page": entry.get("page", 0),
                "missing": sorted(entry["missing"], key=lambda x: int(x)),
                "orphan": sorted(entry["orphan"], key=lambda x: int(x)),
            })
    return issues


def enrich_uncertain_words(pages_data: list[dict]) -> int:
    enriched_pages = 0
    for pg in pages_data:
        if not isinstance(pg, dict) or pg.get("page_type") in ("blank", "cover", "cataloging"):
            continue
        existing = [str(w).strip() for w in (pg.get("_uncertain_words") or []) if str(w).strip()]
        found: list[str] = list(existing)

        for fw in pg.get("flagged_words") or []:
            w = str(fw).strip()
            if w and not _BENIGN_FLAG_RE.search(w) and w not in found:
                found.append(w)

        all_texts = [str(b.get("text", "")) for b in (pg.get("blocks") or [])] + [
            str(f.get("text", "")) for f in (pg.get("footnote_items") or [])
        ]
        for t in all_texts:
            for m in _CORRUPT_FIVE_RE.finditer(t):
                s = m.group(0).strip()
                if s not in found:
                    found.append(s)
            for m in _MIXED_SCRIPT_RE.finditer(t):
                s = m.group(0).strip()
                if s not in found:
                    found.append(s)

        if len(found) > len(existing):
            pg["_uncertain_words"] = found[:8]
            enriched_pages += 1
    return enriched_pages


def _call_gemini_vision_json(api_key: str, model: str, prompt: str, img_b64: str, timeout: int = 45) -> tuple[dict | None, int]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        "contents": [{
            "parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": "image/png", "data": img_b64}},
            ]
        }],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    tokens = int((data.get("usageMetadata") or {}).get("totalTokenCount", 0) or 0)
    cands = data.get("candidates") or []
    if not cands:
        return None, tokens
    parts = (cands[0].get("content") or {}).get("parts") or []
    raw_txt = "".join(str(pt.get("text", "")) for pt in parts).strip()
    raw_txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_txt, flags=re.IGNORECASE | re.DOTALL).strip()
    if not raw_txt:
        return None, tokens
    parsed = json.loads(raw_txt)
    return (parsed if isinstance(parsed, dict) else None), tokens


def escalate_footnote_mismatch_pages(
    pdf_path: str,
    pages_data: list[dict],
    review_cache: dict,
    api_key: str,
    cancel_event: threading.Event | None = None,
    pause_event: threading.Event | None = None,
    on_log: Callable[[str], None] | None = None,
    visual_checks_list: list | None = None,
    max_pages: int = 10,
) -> tuple[int, bool, int]:
    if not pdf_path or not Path(pdf_path).is_file() or not api_key or not api_key.strip():
        return 0, False, 0

    true_issues = detect_true_footnote_mismatches(pages_data)
    if not true_issues:
        return 0, False, 0

    try:
        import fitz
    except Exception:
        return 0, False, 0

    targets = true_issues[:max_pages]
    if on_log:
        p_list = "، ".join(str(x["page"]) for x in targets)
        on_log(f"[التصعيد البصري V67.3] رُصدت {len(true_issues)} صفحة بخلل هوامش حقيقي (ص {p_list})؛ جاري التحقق السريع بالصورة (300 DPI)...")

    fixed_count = 0
    dirty = False
    total_tokens = 0

    doc = fitz.open(pdf_path)
    try:
        for item in targets:
            if cancel_event is not None and cancel_event.is_set():
                break
            while pause_event is not None and pause_event.is_set():
                if cancel_event is not None and cancel_event.is_set():
                    break
                time.sleep(0.25)

            pg = pages_data[item["idx"]]
            p_num = int(item["page"])
            if p_num <= 0 or p_num - 1 >= len(doc):
                continue

            old_err_count = len(item["missing"]) + len(item["orphan"])
            old_body_len = sum(len(str(b.get("text", ""))) for b in (pg.get("blocks") or []))

            cache_key = "v67_3_fn_esc_" + hashlib.sha1(
                json.dumps({"p": p_num, "m": item["missing"], "o": item["orphan"]}, ensure_ascii=False).encode("utf-8")
            ).hexdigest()[:14]

            cached = review_cache.get(cache_key)
            used_model = "cache"
            if isinstance(cached, dict) and cached.get("blocks"):
                parsed = cached
            else:
                pix = doc[p_num - 1].get_pixmap(dpi=300, colorspace=fitz.csRGB)
                img_b64 = base64.b64encode(pix.tobytes("png")).decode("ascii")

                hint_parts = []
                if item["missing"]:
                    hint_parts.append("إحالات بلا هامش: " + "، ".join(f"({x})" for x in item["missing"]))
                if item["orphan"]:
                    hint_parts.append("هوامش بلا إحالة ظاهرة: " + "، ".join(f"({x})" for x in item["orphan"]))
                hint_str = " | ".join(hint_parts)

                prompt = (
                    "أنت محقق كتب عربية ومخرج مطبعي فائق الدقة. أعد قراءة صورة هذه الصفحة بدقة 100%.\n"
                    f"تنبيه: {hint_str}.\n"
                    "القواعد:\n"
                    "1. دقّق في أرقام إحالات الهوامش الصغيرة داخل المتن (١) (٢)... ولا تُسقط أي رقم.\n"
                    "2. افصل الحواشي السفلية تحت الخط الفاصل في footnote_items فقط (لا تكررها في المتن).\n"
                    "3. أي نص تحت الخط الفاصل بلا رقم هامش جديد صُنّفه في blocks بنوع \"footnote_continuation\".\n"
                    "4. ميّز بين الرقم «٥» وحرف «هـ» (لا تكتب هـ ه)، واحفظ أقواس [ ] و( ) و﴿ ﴾ وحوّل ی/ک إلى ي/ك.\n"
                    "أعد JSON صالحاً حصراً:\n"
                    '{"blocks": [{"type": "paragraph|h1|h2|h3|poetry|hadith|quran|footnote_continuation", "text": "..."}], '
                    '"footnote_items": [{"num": "١", "text": "..."}]}'
                )

                parsed = None
                for model in _ESCALATION_MODELS:
                    try:
                        parsed, tok = _call_gemini_vision_json(api_key, model, prompt, img_b64, timeout=45)
                        total_tokens += tok
                        if parsed and isinstance(parsed.get("blocks"), list):
                            used_model = model
                            review_cache[cache_key] = parsed
                            dirty = True
                            break
                    except urllib.error.HTTPError as he:
                        if he.code in (400, 404, 429, 503):
                            continue
                        break
                    except Exception:
                        continue

            if not parsed or not isinstance(parsed.get("blocks"), list):
                continue

            cand_pg = {
                "blocks": parsed.get("blocks") or [],
                "footnote_items": parsed.get("footnote_items") or [],
            }
            new_body_len = sum(len(str(b.get("text", ""))) for b in cand_pg["blocks"])
            if old_body_len > 80 and new_body_len < int(old_body_len * 0.72):
                continue

            in_t, fn_s = _page_fn_sets(cand_pg)
            new_missing = set(in_t - fn_s)
            new_orphan = set(fn_s - in_t)
            if item["idx"] + 1 < len(pages_data):
                nxt_in, nxt_fn = _page_fn_sets(pages_data[item["idx"] + 1])
                new_missing -= (nxt_fn - nxt_in)
            if item["idx"] - 1 >= 0:
                prv_in, prv_fn = _page_fn_sets(pages_data[item["idx"] - 1])
                new_orphan -= (prv_in - prv_fn)

            new_err_count = len(new_missing) + len(new_orphan)
            if new_err_count < old_err_count:
                pg["blocks"] = cand_pg["blocks"]
                pg["body"] = "\n".join(str(b.get("text", "")) for b in cand_pg["blocks"] if str(b.get("text", "")).strip())
                pg["footnote_items"] = cand_pg["footnote_items"]
                pg["footnotes"] = "\n".join(
                    f"[{f.get('num', '')}] {f.get('text', '')}"
                    for f in cand_pg["footnote_items"]
                    if str(f.get("text", "")).strip()
                )
                pg["model_used"] = f"{used_model}+v67_3"
                fixed_count += 1
                if visual_checks_list is not None:
                    visual_checks_list.append({
                        "page": p_num,
                        "model": used_model,
                        "reason": f"إصلاح تطابق الهوامش ({old_err_count} ← {new_err_count})",
                    })
                if on_log:
                    on_log(f"[التصعيد البصري V67.3] ✅ ص {p_num}: تم إصلاح الهوامش ({old_err_count} ← {new_err_count}) عبر {used_model}")
    finally:
        doc.close()

    return fixed_count, dirty, total_tokens
