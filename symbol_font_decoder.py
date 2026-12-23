# -*- coding: utf-8 -*-
import re

SYMBOL_FONT_KEYWORDS = (
    "abo-thar", "abothar", "abo thar", "aga arabesque", "aga islamic",
    "aga ", "aga-", "islamic", "phrases", "phrase", "salawat", "tasbih",
    "arabesque", "mushaf", "qalam", "diwani phrase", "mohammad",
    "naskh symbol", "traditional islamic", "arabic symbol", "kufy symbol",
)

# قاموس افتراضي عام
COMMON_SYMBOL_MAP = {
    "f": "عجل الله تعالى فرجه الشريف",
    "F": "عجل الله تعالى فرجه الشريف",
    "e": "عليه السلام",
    "E": "عليها السلام",
    "u": "عليه السلام",
    "U": "عليهم السلام",
    "s": "صلى الله عليه وآله",
    "S": "صلى الله عليه وآله وسلم",
    "j": "جل جلاله",
    "J": "عز وجل",
    "r": "رضي الله عنه",
    "R": "رحمه الله",
    "a": "عليه السلام",
    "A": "عليها السلام",
    "q": "قدس سره",
    "Q": "قدس سره الشريف",
    "t": "تعالى",
    "T": "تبارك وتعالى",
    "w": "وآله وسلم",
    "z": "عز وجل",
    "h": "رحمه الله تعالى",
    "m": "عليهم السلام",
    "d": "دام ظله",
    "D": "دامت بركاته",
    # أقواس التنصيص المزخرفة في AGA Arabesque
    "p": "«",
    "P": "«",
    "i": "»",
}

# قاموس مخصّص لكل خط لمنع تداخل الحروف بين الخطوط المختلفة
FONT_SPECIFIC_MAP = {
    "aga arabesque": {
        "v": "كل الحقوق محفوظة",
    },
    "abo-thar": {
        "b": "عليهم السلام",
        "c": "عليهما السلام",
        "u": "عليه السلام",
        "s": "صلى الله عليه وآله",
    },
}

def is_symbol_font(font_name: str) -> bool:
    if not font_name:
        return False
    fn = font_name.strip().lower()
    return any(k in fn for k in SYMBOL_FONT_KEYWORDS)

def _lookup_font_specific(ch: str, font_name: str) -> str | None:
    fn = re.sub(r"\s+", " ", (font_name or "").strip().lower())
    fn_compact = fn.replace("-", "").replace(" ", "")
    for key, tbl in FONT_SPECIFIC_MAP.items():
        key_compact = key.replace("-", "").replace(" ", "")
        if key in fn or key_compact in fn_compact:
            if ch in tbl:
                return tbl[ch]
    return None

def decode_symbol_text(text: str, font_name: str) -> tuple[str, list[str]]:
    if not text or not is_symbol_font(font_name):
        return text, []
    unknown = []
    out = []
    for ch in text:
        code = ord(ch)
        ch_key = chr(code - 0xF000) if 0xF000 <= code <= 0xF0FF else ch
        spec_rep = _lookup_font_specific(ch_key, font_name)
        if spec_rep is not None:
            rep = spec_rep
        elif ch_key in COMMON_SYMBOL_MAP:
            rep = COMMON_SYMBOL_MAP[ch_key]
        elif ch_key.isascii() and ch_key.isalpha():
            unknown.append(f"{font_name}:{ch_key}")
            out.append(ch)
            continue
        else:
            out.append(ch)
            continue

        if rep == "":
            continue
        elif rep in ("«", "»"):
            out.append(rep)
        else:
            out.append(" " + rep + " ")
    res = re.sub(r"[ \t]{2,}", " ", "".join(out))
    return res, unknown

def _load_style_fonts(items: dict, etree, w) -> dict[str, list[str]]:
    raw = items.get("word/styles.xml")
    if not raw:
        return {}
    try:
        st_root = etree.fromstring(raw)
    except Exception:
        return {}
    raw_styles: dict[str, tuple[list[str], str]] = {}
    for st in st_root.findall(f".//{w('style')}"):
        sid = st.get(w("styleId"), "")
        if not sid:
            continue
        rf = st.find(f"{w('rPr')}/{w('rFonts')}")
        fonts: list[str] = []
        if rf is not None:
            for k in ("ascii", "hAnsi", "cs", "eastAsia"):
                val = rf.get(w(k), "")
                if val and val not in fonts:
                    fonts.append(val)
        bo = st.find(w("basedOn"))
        parent = bo.get(w("val"), "") if bo is not None else ""
        raw_styles[sid] = (fonts, parent)

    def _resolve(sid: str, seen: set[str] | None = None) -> list[str]:
        if seen is None:
            seen = set()
        if sid in seen or sid not in raw_styles:
            return []
        seen.add(sid)
        fonts, parent = raw_styles[sid]
        res = list(fonts)
        if parent:
            for pf in _resolve(parent, seen):
                if pf not in res:
                    res.append(pf)
        return res

    out: dict[str, list[str]] = {}
    for sid in raw_styles:
        rf_list = _resolve(sid)
        if rf_list:
            out[sid] = rf_list
    return out

def sanitize_docx_runs_in_place(docx_path: str) -> dict:
    import zipfile
    from lxml import etree

    W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    w = lambda tag: f"{{{W_NS}}}{tag}"

    replaced_count = 0
    unknown_found = []

    with zipfile.ZipFile(docx_path, "r") as zin:
        items = {name: zin.read(name) for name in zin.namelist()}

    style_fonts = _load_style_fonts(items, etree, w)
    target_xmls = [n for n in items if n in ("word/document.xml", "word/footnotes.xml", "word/endnotes.xml")]
    for xml_name in target_xmls:
        try:
            root = etree.fromstring(items[xml_name])
        except Exception:
            continue
        modified = False
        for p in root.iter(w("p")):
            p_fonts: list[str] = []
            ps = p.find(f"{w('pPr')}/{w('pStyle')}")
            if ps is not None:
                p_fonts = list(style_fonts.get(ps.get(w("val"), ""), []))

            for r in p.findall(f".//{w('r')}"):
                rPr = r.find(w("rPr"))
                rFonts = rPr.find(w("rFonts")) if rPr is not None else None

                # 1) فك وسوم <w:sym> حتى لو لم يحمل الـ run نفسه rFonts
                for sym_el in list(r.findall(w("sym"))):
                    sf = sym_el.get(w("font"), "")
                    sc = sym_el.get(w("char"), "")
                    if not sf or not sc or not is_symbol_font(sf):
                        continue
                    try:
                        code = int(sc, 16)
                    except ValueError:
                        continue
                    ch = chr(code)
                    new_txt, unk = decode_symbol_text(ch, sf)
                    if new_txt != ch:
                        t_el = etree.Element(w("t"))
                        t_el.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                        t_el.text = new_txt
                        r.replace(sym_el, t_el)
                        replaced_count += 1
                        modified = True
                    unknown_found.extend(unk)

                # 2) تحديد خط الرموز من rFonts المباشر ثم وراثة rStyle/pStyle
                d_ascii = rFonts.get(w("ascii"), "") if rFonts is not None else ""
                d_hansi = rFonts.get(w("hAnsi"), "") if rFonts is not None else ""
                d_cs = rFonts.get(w("cs"), "") if rFonts is not None else ""
                d_ea = rFonts.get(w("eastAsia"), "") if rFonts is not None else ""
                sym_font = next((f for f in (d_ascii, d_hansi, d_cs, d_ea) if is_symbol_font(f)), "")
                if not sym_font and not (d_ascii and d_hansi):
                    inh: list[str] = []
                    if rPr is not None:
                        rs = rPr.find(w("rStyle"))
                        if rs is not None:
                            inh.extend(style_fonts.get(rs.get(w("val"), ""), []))
                    inh.extend(p_fonts)
                    sym_font = next((f for f in inh if is_symbol_font(f)), "")

                if not sym_font:
                    continue

                t_mod = False
                for t in r.findall(w("t")):
                    if not t.text:
                        continue
                    new_txt, unk = decode_symbol_text(t.text, sym_font)
                    if new_txt != t.text:
                        t.text = new_txt
                        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                        replaced_count += 1
                        t_mod = True
                        modified = True
                    unknown_found.extend(unk)
                if t_mod and rPr is not None and rFonts is not None:
                    rPr.remove(rFonts)

        if modified:
            items[xml_name] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone="yes")

    if replaced_count > 0:
        with zipfile.ZipFile(docx_path, "w", zipfile.ZIP_DEFLATED) as zout:
            for name, data in items.items():
                zout.writestr(name, data)

    return {"replaced": replaced_count, "unknown": sorted(set(unknown_found))}
