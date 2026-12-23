# -*- coding: utf-8 -*-
r"""
ArabicBookStudio V62 — Universal Deterministic Cleaner, White-box Anchors & Heritage Glossary
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

_PUA_MAP = {
    "\ufdfa": "صلى الله عليه وآله",
    "\ufdfb": "جل جلاله",
    "\ufdf2": "الله",
    "\ufdf3": "أكبر",
    "\ufdf4": "محمد",
    "\u0610": "صلى الله عليه وآله",
    "\u0611": "عليه السلام",
    "\u0612": "رحمه الله",
    "\u0613": "رضي الله عنه",
    "\u0614": "تقدست أسماؤه",
}

# توحيد الأحرف الفارسية/الأردية الشائعة في الكتب العربية
_CHAR_NORM_MAP = str.maketrans({
    "ی": "ي",
    "ک": "ك",
    "ھ": "ه",
    "ە": "ه",
})

# أحرف خفية تكسر اتجاه RTL أو النسخ
_INVISIBLE_RE = re.compile(r"[\u200b\u200e\u200f\ufeff\u00ad]")
_PUA_RANGE_RE = re.compile(r"[\ue000-\uf8ff]")
_STANDALONE_PAGE_RE = re.compile(r"^\s*[-–—\[\(]?\s*[0-9٠-٩]{1,4}\s*[-–—\]\)]?\s*$")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_EXCESS_TATWEEL_RE = re.compile(r"ـ{2,}")

# توحيد المسافات داخل علامات التنصيص « ... »
_GUILLEMET_OPEN_RE = re.compile(r"«\s+")
_GUILLEMET_CLOSE_RE = re.compile(r"\s+»")

# توحيد رمز التاريخ الهجري: "٦٤٤ ه." أو "٦٤٤ه." -> "٦٤٤ هـ."
_HIJRI_DOT_RE = re.compile(r"([0-9٠-٩]{2,4})\s*ه\.(?=\s|$|[،؛:\)\]])")
# إصلاح التباس OCR الشهير في التواريخ: "٢٣ هـ هـ" أو "٦٤ هـ ه" -> "٢٣٥ هـ" / "٦٤٥ هـ"
_HIJRI_DOUBLE_HEH_RE = re.compile(r"([٠-٩]{2,3})\s*هـ?\s+هـ?(?=\s|$|[،.؛:\)\]\-])")

# Anchors: الآيات القرآنية ﴿...﴾ وأرقام الهوامش (١)، [2]
_ANCHOR_RE = re.compile(r"(﴿[^﴾]+﴾|[\(\[][0-9٠-٩]{1,3}[\)\]])")


def get_glossary_path() -> Path:
    base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
    d = base / "ArabicBookStudio"
    d.mkdir(parents=True, exist_ok=True)
    return d / "heritage_glossary.json"


def load_heritage_glossary() -> dict[str, Any]:
    gpath = get_glossary_path()
    if not gpath.exists():
        default_data = {
            "description": "المعجم التراكمي للمكتبة — أضف هنا التصحيحات المتكررة والمصطلحات المعتمدة",
            "replacements": {
                "صلي الله عليه وسلم": "صلى الله عليه وآله",
                "رضى الله عنه": "رضي الله عنه",
                "عزوجل": "عز وجل",
            },
            "verified_terms": [],
        }
        try:
            gpath.write_text(json.dumps(default_data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        return default_data
    try:
        data = json.loads(gpath.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {"replacements": {}, "verified_terms": []}


def clean_text_deterministic(text: str, glossary: dict[str, Any] | None = None) -> tuple[str, int]:
    """Layer 1: Strict deterministic cleaning before AI (universal across all Arabic books)."""
    if not text:
        return "", 0
    s = str(text)
    fixes = 0

    for k, v in _PUA_MAP.items():
        if k in s:
            s = s.replace(k, f" {v} ")
            fixes += 1

    new_s = _INVISIBLE_RE.sub("", s)
    new_s = _PUA_RANGE_RE.sub("", new_s)
    new_s = new_s.translate(_CHAR_NORM_MAP)
    new_s = _EXCESS_TATWEEL_RE.sub("", new_s)
    new_s = _GUILLEMET_OPEN_RE.sub("«", new_s)
    new_s = _GUILLEMET_CLOSE_RE.sub("»", new_s)
    new_s = _HIJRI_DOT_RE.sub(r"\1 هـ.", new_s)
    new_s = _HIJRI_DOUBLE_HEH_RE.sub(r"\1٥ هـ", new_s)
    new_s = _MULTI_SPACE_RE.sub(" ", new_s).strip()

    if new_s != s:
        fixes += 1
        s = new_s

    if glossary and isinstance(glossary.get("replacements"), dict):
        for wrong, right in glossary["replacements"].items():
            if wrong and wrong in s:
                s = s.replace(wrong, right)
                fixes += 1

    return s, fixes


def clean_blocks_layer1(blocks: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    glossary = load_heritage_glossary()
    cleaned: list[dict[str, Any]] = []
    total_fixes = 0
    for b in blocks:
        txt = str(b.get("text", "")).strip()
        if not txt or _STANDALONE_PAGE_RE.match(txt):
            total_fixes += 1
            continue
        new_txt, fcnt = clean_text_deterministic(txt, glossary=glossary)
        total_fixes += fcnt
        if new_txt:
            b_copy = dict(b)
            b_copy["text"] = new_txt
            cleaned.append(b_copy)
    return cleaned, total_fixes


def lock_critical_anchors(blocks: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Replaces Quranic verses & footnote refs with [[LOCK_n]] tokens before AI."""
    lock_map: dict[str, str] = {}
    locked_blocks: list[dict[str, Any]] = []
    counter = 0

    def _repl(m: re.Match) -> str:
        nonlocal counter
        token = f"[[LOCK_{counter}]]"
        lock_map[token] = m.group(0)
        counter += 1
        return token

    for b in blocks:
        b_copy = dict(b)
        b_copy["text"] = _ANCHOR_RE.sub(_repl, str(b.get("text", "")))
        locked_blocks.append(b_copy)
    return locked_blocks, lock_map


def unlock_critical_anchors(blocks: list[dict[str, Any]], lock_map: dict[str, str]) -> list[dict[str, Any]]:
    """Restores all [[LOCK_n]] tokens verbatim after AI."""
    if not lock_map:
        return blocks
    restored: list[dict[str, Any]] = []
    for b in blocks:
        b_copy = dict(b)
        txt = str(b.get("text", ""))
        for token, orig in lock_map.items():
            if token in txt:
                txt = txt.replace(token, orig)
        b_copy["text"] = txt
        restored.append(b_copy)
    return restored
