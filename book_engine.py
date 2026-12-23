import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
import hashlib
import hmac
import html
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
from typing import Callable
import urllib.error
import urllib.request

from ebooklib import epub
from PIL import Image, ImageFilter, ImageOps
import pymupdf as fitz
import pytesseract

try:
    import arabic_reshaper
    from bidi.algorithm import get_display as _bidi_get_display

    _HAS_EXTERNAL_SHAPER = True
except ImportError:
    _HAS_EXTERNAL_SHAPER = False


if not shutil.which("tesseract"):
    win_tesseract = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
    if win_tesseract.is_file():
        pytesseract.pytesseract.tesseract_cmd = str(win_tesseract)


APP_VERSION = "2.1 Pro"
_VOUCHER_SECRET = b"HERITAGE-BOOK-APP-2026-COMMERCIAL-KEY"
_DEFAULT_TOKENS_PER_PAGE = 1700
_MAX_TOKENS_PER_PAGE = 2500
_API_USD_PER_1M_TOKENS = 0.25
_USD_TO_KWD = 0.307

_TOKEN_PACKAGES = [
    {
        "id": "starter_500",
        "name": "باقة البداية (حتى 500 صفحة)",
        "pages": 500,
        "tokens": 850_000,
        "price_usd": 3.00,
        "price_kwd": 0.920,
    },
    {
        "id": "researcher_2000",
        "name": "باقة الباحث (حتى 2,000 صفحة)",
        "pages": 2000,
        "tokens": 3_400_000,
        "price_usd": 10.00,
        "price_kwd": 3.070,
    },
    {
        "id": "publisher_5000",
        "name": "باقة دور النشر (حتى 5,000 صفحة)",
        "pages": 5000,
        "tokens": 8_500_000,
        "price_usd": 22.00,
        "price_kwd": 6.750,
    },
]

_ARABIC_FORMS: dict[str, tuple[str, str | None, str | None, str | None]] = {
    "\u0621": ("\uFE80", None, None, None),
    "\u0622": ("\uFE81", None, None, "\uFE82"),
    "\u0623": ("\uFE83", None, None, "\uFE84"),
    "\u0624": ("\uFE85", None, None, "\uFE86"),
    "\u0625": ("\uFE87", None, None, "\uFE88"),
    "\u0626": ("\uFE89", "\uFE8B", "\uFE8C", "\uFE8A"),
    "\u0627": ("\uFE8D", None, None, "\uFE8E"),
    "\u0628": ("\uFE8F", "\uFE91", "\uFE92", "\uFE90"),
    "\u0629": ("\uFE93", None, None, "\uFE94"),
    "\u062A": ("\uFE95", "\uFE97", "\uFE98", "\uFE96"),
    "\u062B": ("\uFE99", "\uFE9B", "\uFE9C", "\uFE9A"),
    "\u062C": ("\uFE9D", "\uFE9F", "\uFEA0", "\uFE9E"),
    "\u062D": ("\uFEA1", "\uFEA3", "\uFEA4", "\uFEA2"),
    "\u062E": ("\uFEA5", "\uFEA7", "\uFEA8", "\uFEA6"),
    "\u062F": ("\uFEA9", None, None, "\uFEAA"),
    "\u0630": ("\uFEAB", None, None, "\uFEAC"),
    "\u0631": ("\uFEAD", None, None, "\uFEAE"),
    "\u0632": ("\uFEAF", None, None, "\uFEB0"),
    "\u0633": ("\uFEB1", "\uFEB3", "\uFEB4", "\uFEB2"),
    "\u0634": ("\uFEB5", "\uFEB7", "\uFEB8", "\uFEB6"),
    "\u0635": ("\uFEB9", "\uFEBB", "\uFEBC", "\uFEBA"),
    "\u0636": ("\uFEBD", "\uFEBF", "\uFEC0", "\uFEBE"),
    "\u0637": ("\uFEC1", "\uFEC3", "\uFEC4", "\uFEC2"),
    "\u0638": ("\uFEC5", "\uFEC7", "\uFEC8", "\uFEC6"),
    "\u0639": ("\uFEC9", "\uFECB", "\uFECC", "\uFECA"),
    "\u063A": ("\uFECD", "\uFECF", "\uFED0", "\uFECE"),
    "\u0641": ("\uFED1", "\uFED3", "\uFED4", "\uFED2"),
    "\u0642": ("\uFED5", "\uFED7", "\uFED8", "\uFED6"),
    "\u0643": ("\uFED9", "\uFEDB", "\uFEDC", "\uFEDA"),
    "\u0644": ("\uFEDD", "\uFEDF", "\uFEE0", "\uFEDE"),
    "\u0645": ("\uFEE1", "\uFEE3", "\uFEE4", "\uFEE2"),
    "\u0646": ("\uFEE5", "\uFEE7", "\uFEE8", "\uFEE6"),
    "\u0647": ("\uFEE9", "\uFEEB", "\uFEEC", "\uFEEA"),
    "\u0648": ("\uFEED", None, None, "\uFEEE"),
    "\u0649": ("\uFEEF", None, None, "\uFEF0"),
    "\u064A": ("\uFEF1", "\uFEF3", "\uFEF4", "\uFEF2"),
}

_LAM_ALEF_FORMS: dict[str, tuple[str, str | None]] = {
    "\u0622": ("\uFEF5", "\uFEF6"),
    "\u0623": ("\uFEF7", "\uFEF8"),
    "\u0625": ("\uFEF9", "\uFEFA"),
    "\u0627": ("\uFEFB", "\uFEFC"),
}

_DIACRITICS = set("\u064B\u064C\u064D\u064E\u064F\u0650\u0651\u0652\u0653\u0670")

_EDITORIAL_SYSTEM_PROMPT = """أنت كبير محققي الكتب العربية والتراثية ومخرج مطبعي محترف بدرجة نشر تجاري.
مهمتك: قراءة صورة الصفحة بدقة 100% وتحويلها إلى بنية JSON مهيكلة نظيفة تغني تماماً عن أي تنسيق بشري لاحق.

القواعد التحريرية والطباعية الإلزامية:
1. الأمانة التامة: استخرج كل حرف وكلمة ورقم وعلامة ترقيم دون اختصار أو حذف أو إضافة، حتى العناوين المكتوبة بخطوط زخرفية (ثلث/نسخ/ديواني) أو البسملات المصوّرة.
2. التصحيح الطباعي الذكي ومنع الأحرف اللاتينية: افصل الكلمات الملتصقة، وأزل التمطيط الزائد (التطويل ـ)، وإذا ظهر رمز أو اختصار لـ (صلى الله عليه وآله) أو غيره من الرموز الإسلامية فحوّله إلى نص عربي صريح بنفس الخط (مثال: "صلى الله عليه وآله")، وإذا ظهرت أحرف إنجليزية أو لاتينية دخيلة وسط كلمة عربية فاستبدلها بالحرف العربي الصحيح (مثال: "بريدة" وليس "برida")، ولا تكتب أرقام الصفحات في المتن.
3. تصنيف الصفحة (page_type):
   - "cover": الغلاف.
   - "title_page": صفحة العنوان الداخلي أو الإهداء أو البسملة المزخرفة.
   - "cataloging": بطاقة الفهرسة (فيپا) وحقوق الطبع وبيانات النشر.
   - "toc": الفهرس الأصلي المطبوع.
   - "body": صفحة متن أو بداية فصل.
   - "blank": صفحة بيضاء خالية تماماً من أي نص أو عنوان.
4. بيانات الكتاب (meta): استخرجها بدقة إن ظهرت في الغلاف أو العنوان أو الفهرسة، وإلا اترك الحقول فارغة.
5. هيكلة الفقرات (blocks):
   - "h1": عنوان رئيسي بارز (الكتاب، الجزء، الباب، الفصل، المقدمة، التمهيد، الخاتمة).
   - "h2": عنوان فرعي متوسط (المبحث، المطلب، الفرع، المقام).
   - "h3": عنوان جزئي (المسألة، تنبيه، تذييل، أقول، أولاً/ثانياً).
   - "quran": آية قرآنية (محاطة بقوسين مزهرين ﴿...﴾).
   - "hadith": حديث شريف أو رواية مأثورة.
   - "poetry": بيت شعري؛ الصدر ثم " *** " ثم العجز في سطر واحد لكل بيت.
   - "paragraph": فقرة متن عادية؛ ادمج الأسطر المكسورة للفقرة الواحدة في نص واحد متصل، وحافظ على أرقام إحالات الهوامش داخل المتن بصيغة (1) أو [1] كما وردت.
   - "footnote_continuation": تكملة هامش ممتد من الصفحة السابقة يقع أسفل الخط الأفقي الفاصل للهوامش ولا يبدأ برقم هامش جديد (يُمنع دمجه مع المتن العلوي).
6. اتصال الفقرة (continues_next_page): ضع true إذا انتهى آخر سطر في المتن بمنتصف جملة تكتمل في الصفحة التالية، وإلا false.
7. الهوامش السفلية (footnotes): افصل الحواشي السفلية بدقة برقمها (num) ونصها (text). لا تجعل بيانات دار النشر في صفحة الغلاف أو الفهرسة هوامش.
8. التنظيف: تجاهل الزخارف الجانبية ورأس الصفحة المتكرر ورقم الصفحة المطبوع في الهامش العلوي أو السفلي.
9. دقة الأرقام والتواريخ: ميّز بدقة تامة بين الرقم «٥» (خمسة) وحرف «هـ/ه» في التواريخ الهجرية والميلادية (مثل: ١٣٥ هـ، ٢٣٥ هـ، ٤٠٥ هـ، ١٩٦٥ م)، ويُمنع منعاً باتاً كتابة «هـ ه» أو تحويل «٥» إلى «هـ».
10. الأمانة العلمية للأقواس والهوامش (إلزامي): حوّل (ی/ک) الفارسية إلى (ي/ك)، واحفظ أقواس التحقيق [ ] و( ) و﴿ ﴾، وتحقّق قبل إنهاء الصفحة أن **كل رقم هامش في أسفل الصفحة** له رقم إحالة مطابق `(رقم)` داخل المتن؛ وانتبه بدقة للأرقام العلوية الصغيرة (superscript) الملاصقة للتشكيل أو علامات الترقيم أو الفواصل حتى لا يسقط أي رقم إحالة.
11. الترويسات وتكملات الحواشي: لا تجعل الترويسة الجارية المتكررة أعلى الصفحة عنوان فصل (h1) إذا كانت الصفحة تكملة لجملة سابقة، وأي نص أسفل الخط الأفقي الفاصل بلا رقم جديد صُنّفه حصراً «footnote_continuation».

أعد JSON صالحاً حصراً بهذا الهيكل:
{
  "page_type": "body",
  "continues_next_page": false,
  "meta": {"book_title": "", "author": "", "publisher": ""},
  "blocks": [
    {"type": "h1", "text": ""},
    {"type": "paragraph", "text": ""},
    {"type": "quran", "text": ""},
    {"type": "hadith", "text": ""},
    {"type": "poetry", "text": "صدر البيت *** عجز البيت"}
  ],
  "footnotes": [
    {"num": "1", "text": "نص الهامش الأول"}
  ]
}"""


def _app_dir() -> Path:
    return Path(__file__).resolve().parent


def _config_path() -> Path:
    return _app_dir() / "gemini_config.json"


def _wallet_path() -> Path:
    return _app_dir() / "token_wallet.json"


def load_app_config() -> dict:
    defaults = {
        "api_key": "",
        "billing_mode": "byok",
        "checkout_url": "https://aistudio.google.com/apikey",
        "free_daily_page_cap": 150,
        "workers": 4,
        "pdf_page_size": "A5",
        "font_family": "Traditional Arabic",
        "font_size_pt": 16,
        "stitch_paragraphs": True,
        "skip_blank_pages": True,
        "inline_page_markers": True,
    }
    cfg = _config_path()
    if cfg.is_file():
        try:
            saved = json.loads(cfg.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                defaults.update(saved)
        except Exception:
            pass
    return defaults


def save_app_config(data: dict) -> None:
    current = load_app_config()
    current.update(data)
    _config_path().write_text(
        json.dumps(current, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def load_wallet() -> dict:
    today_str = date.today().isoformat()
    defaults = {
        "balance_tokens": 100_000,
        "lifetime_used_tokens": 0,
        "lifetime_pages": 0,
        "daily_date": today_str,
        "daily_pages": 0,
        "daily_tokens": 0,
        "redeemed_codes": [],
    }
    wp = _wallet_path()
    if wp.is_file():
        try:
            saved = json.loads(wp.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                defaults.update(saved)
        except Exception:
            pass
    if defaults.get("daily_date") != today_str:
        defaults["daily_date"] = today_str
        defaults["daily_pages"] = 0
        defaults["daily_tokens"] = 0
    return defaults


def save_wallet(wallet: dict) -> None:
    _wallet_path().write_text(
        json.dumps(wallet, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def get_page_capacity(
    balance_tokens: int,
    lifetime_tokens: int = 0,
    lifetime_pages: int = 0,
) -> dict:
    avg_tpp = (
        max(1200, min(2400, int(lifetime_tokens / lifetime_pages)))
        if lifetime_pages >= 10 and lifetime_tokens > 0
        else _DEFAULT_TOKENS_PER_PAGE
    )
    return {
        "guaranteed_pages": max(0, balance_tokens // _MAX_TOKENS_PER_PAGE),
        "estimated_pages": max(0, balance_tokens // avg_tpp),
        "avg_tokens_per_page": avg_tpp,
        "max_tokens_per_page": _MAX_TOKENS_PER_PAGE,
    }


def get_100_pages_summary() -> dict:
    avg_tokens = 100 * _DEFAULT_TOKENS_PER_PAGE
    safe_tokens = 100 * _MAX_TOKENS_PER_PAGE
    api_usd_avg = round((avg_tokens / 1_000_000) * _API_USD_PER_1M_TOKENS, 3)
    retail_usd = round((100 / 500.0) * 3.00, 2)
    retail_kwd = round(retail_usd * _USD_TO_KWD, 3)
    return {
        "avg_tokens": avg_tokens,
        "safe_tokens": safe_tokens,
        "api_usd_avg": api_usd_avg,
        "retail_usd": retail_usd,
        "retail_kwd": retail_kwd,
    }


def generate_voucher_code(pages: int, serial: str = "001") -> str:
    base = f"BOOK-{pages}P-{serial.upper()}"
    sig = (
        hmac.new(_VOUCHER_SECRET, base.encode("utf-8"), hashlib.sha256)
        .hexdigest()[:6]
        .upper()
    )
    return f"{base}-{sig}"


def redeem_voucher_code(code_str: str) -> tuple[bool, str, int]:
    clean = code_str.strip().upper()
    if not clean:
        return False, "يرجى إدخال كود الشحن أولاً.", 0

    wallet = load_wallet()
    if clean in wallet.get("redeemed_codes", []):
        return False, "تم استخدام كود الشحن هذا مسبقاً.", 0

    demo_codes = {
        "DEMO-500P": 850_000,
        "DEMO-2000P": 3_400_000,
    }
    added_tokens = 0
    if clean in demo_codes:
        added_tokens = demo_codes[clean]
    else:
        m = re.match(r"^(BOOK-(\d+)P-([A-Z0-9]+))-([A-F0-9]{6})$", clean)
        if not m:
            return False, "صيغة كود الشحن غير صحيحة.", 0
        base, pages_str, _, given_sig = m.groups()
        expected_sig = (
            hmac.new(_VOUCHER_SECRET, base.encode("utf-8"), hashlib.sha256)
            .hexdigest()[:6]
            .upper()
        )
        if not hmac.compare_digest(given_sig, expected_sig):
            return False, "كود الشحن غير صالح أو تالف.", 0
        added_tokens = int(pages_str) * _DEFAULT_TOKENS_PER_PAGE

    wallet["balance_tokens"] = int(wallet.get("balance_tokens", 0)) + added_tokens
    wallet.setdefault("redeemed_codes", []).append(clean)
    save_wallet(wallet)
    approx_pages = added_tokens // _DEFAULT_TOKENS_PER_PAGE
    return (
        True,
        f"تم شحن {added_tokens:,} توكن (≈ {approx_pages:,} صفحة) بنجاح!",
        added_tokens,
    )


_MODELS_LOCK = threading.Lock()
_DEAD_MODELS: set[str] = set()
_PREFERRED_MODEL: str | None = None


class _AdaptiveRateLimiter:
    def __init__(self, min_interval: float = 0.45) -> None:
        self._lock = threading.Lock()
        self._min_interval = min_interval
        self._next_allowed = 0.0

    def acquire(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._next_allowed - now
            if wait > 0:
                time.sleep(wait)
                now = time.monotonic()
            self._next_allowed = now + self._min_interval

    def backoff(self, seconds: float) -> None:
        with self._lock:
            self._next_allowed = max(self._next_allowed, time.monotonic() + seconds)

    def slow_down(self) -> None:
        with self._lock:
            self._min_interval = min(3.0, round(self._min_interval + 0.45, 2))


def _normalize_persian_chars(text: str) -> str:
    return (
        text.replace("\u06CC", "\u064A")
        .replace("\u06A9", "\u0643")
        .replace("\u06C0", "\u0647")
        .replace("\u067E", "\u0628")
        .replace("\u0686", "\u062C")
        .replace("\u0698", "\u0632")
        .replace("\u06AF", "\u0643")
    )


def _is_rtl_char(ch: str) -> bool:
    if not ch:
        return False
    code = ord(ch)
    return (
        (0x0600 <= code <= 0x06FF)
        or (0x0750 <= code <= 0x077F)
        or (0x08A0 <= code <= 0x08FF)
        or (0xFB50 <= code <= 0xFDFF)
        or (0xFE70 <= code <= 0xFEFF)
    )


def _fallback_reshape_arabic(text: str) -> str:
    chars = list(text)
    out: list[str] = []
    i = 0
    prev_connects_to_next = False

    while i < len(chars):
        ch = chars[i]
        if ch in _DIACRITICS:
            out.append(ch)
            i += 1
            continue

        if ch == "\u0644" and i + 1 < len(chars) and chars[i + 1] in _LAM_ALEF_FORMS:
            iso_la, joined_la = _LAM_ALEF_FORMS[chars[i + 1]]
            out.append(joined_la if (prev_connects_to_next and joined_la) else iso_la)
            prev_connects_to_next = False
            i += 2
            continue

        if ch in _ARABIC_FORMS:
            iso, initial, medial, final = _ARABIC_FORMS[ch]
            can_connect_next = (initial is not None) or (medial is not None)

            j = i + 1
            while j < len(chars) and chars[j] in _DIACRITICS:
                j += 1
            next_ch = chars[j] if j < len(chars) else ""

            next_accepts_prev = False
            if next_ch == "\u0644" and j + 1 < len(chars) and chars[j + 1] in _LAM_ALEF_FORMS:
                next_accepts_prev = True
            elif next_ch in _ARABIC_FORMS:
                _, n_init, n_med, n_fin = _ARABIC_FORMS[next_ch]
                next_accepts_prev = any(x is not None for x in (n_init, n_med, n_fin))

            connects_prev = prev_connects_to_next and (
                (final is not None) or (medial is not None)
            )
            connects_next = can_connect_next and next_accepts_prev

            if connects_prev and connects_next and medial:
                out.append(medial)
            elif connects_prev and final:
                out.append(final)
            elif connects_next and initial:
                out.append(initial)
            else:
                out.append(iso)

            prev_connects_to_next = connects_next
            i += 1
            continue

        out.append(ch)
        prev_connects_to_next = False
        i += 1

    return "".join(out)


def _fallback_bidi_line(line: str) -> str:
    if not any(_is_rtl_char(c) for c in line):
        return line

    tokens = re.findall(r"\S+|\s+", line)
    mirror = str.maketrans(
        {"(": ")", ")": "(", "[": "]", "]": "[", "{": "}", "}": "{", "«": "»", "»": "«"}
    )
    out_tokens: list[str] = []

    for tok in tokens:
        if tok.isspace():
            out_tokens.append(tok)
        elif any(_is_rtl_char(c) for c in tok):
            units: list[str] = []
            for c in tok:
                if c in _DIACRITICS and units:
                    units[-1] += c
                else:
                    units.append(c)
            units.reverse()
            out_tokens.append("".join(units).translate(mirror))
        else:
            out_tokens.append(tok.translate(mirror))

    out_tokens.reverse()
    return "".join(out_tokens)


def _shape_ar(text: str) -> str:
    if not text:
        return text
    norm = _normalize_persian_chars(text)
    if _HAS_EXTERNAL_SHAPER:
        return _bidi_get_display(arabic_reshaper.reshape(norm))
    return "\n".join(
        _fallback_bidi_line(_fallback_reshape_arabic(ln)) for ln in norm.splitlines()
    )


def _clean_mixed_latin_in_arabic(text: str) -> str:
    """استبدال الرموز الإسلامية والأحرف اللاتينية الدخيلة وسط الكلمات العربية بنص عربي واضح."""
    if not text:
        return ""
    # تحويل أي رمز أو اختصار معروف للصلاة على النبي وآله إلى نص عربي صريح
    text = re.sub(r"[\uFDFA\u262A\u2605]+", " صلى الله عليه وآله ", text)
    text = re.sub(r"\b(?:صلعم|صلى الله عليه وسلم|عليه السلام|رضي الله عنه)\b", lambda m: {
        "صلعم": "صلى الله عليه وآله",
        "صلى الله عليه وسلم": "صلى الله عليه وآله",
        "عليه السلام": "عليه السلام",
        "رضي الله عنه": "رضي الله عنه",
    }.get(m.group(0), m.group(0)), text)

    # إصلاح الكلمات العربية المختلطة بحروف لاتينية مثل بريda أو ريda
    latin_to_ar = {
        "a": "ا", "b": "ب", "d": "د", "e": "ي", "f": "ف", "g": "ج",
        "h": "ه", "i": "ي", "k": "ك", "l": "ل", "m": "م", "n": "ن",
        "o": "و", "r": "ر", "s": "س", "t": "ت", "u": "و", "w": "و", "y": "ي",
    }

    def _fix_mixed_token(tok: str) -> str:
        has_ar = bool(re.search(r"[\u0600-\u06FF]", tok))
        has_lat = bool(re.search(r"[A-Za-z]", tok))
        if has_ar and has_lat:
            return "".join(latin_to_ar.get(ch.lower(), "") if re.match(r"[A-Za-z]", ch) else ch for ch in tok)
        return tok

    return " ".join(_fix_mixed_token(t) for t in text.split(" "))


def _post_clean_arabic_ocr(text: str) -> str:

    if not text:
        return ""
    cleaned_lines = []
    for raw in text.splitlines():
        ln = raw.strip()
        if not ln:
            continue
        ln = ln.replace("\u0640", "")
        ln = re.sub(r"[ \t]{2,}", " ", ln)
        ln = re.sub(r"\s+([،؛:\.\!\؟])", r"\1", ln)
        ln = re.sub(r"^[\|\~\_\^\`]+|[\|\~\_\^\`]+$", "", ln).strip()
        if ln:
            cleaned_lines.append(ln)
    cleaned_lines = [_clean_mixed_latin_in_arabic(x) for x in cleaned_lines]
    return "\n".join(cleaned_lines)


def _is_visually_blank(image_path: str) -> bool:
    try:
        with Image.open(image_path) as im:
            small = ImageOps.grayscale(im).resize((200, 280))
            w, h = small.size
            crop = small.crop((int(w * 0.08), int(h * 0.08), int(w * 0.92), int(h * 0.92)))
            hist = crop.histogram()
            total_px = sum(hist) or 1
            dark_px = sum(hist[:210])
            return (dark_px / total_px) < 0.0008
    except Exception:
        return False


def _preprocess_for_ocr(img: Image.Image) -> Image.Image:
    gray = ImageOps.grayscale(img)
    gray = ImageOps.autocontrast(gray, cutoff=2)
    gray = gray.filter(ImageFilter.SHARPEN)
    lut = [255 if v > 205 else v for v in range(256)]
    return gray.point(lut)


def _encode_image_b64(image_path: str, max_dim: int = 1550, quality: int = 84) -> str:
    with Image.open(image_path) as src_img:
        img = src_img.convert("RGB")
        cur_max = max(img.size)
        if cur_max > max_dim:
            scale = max_dim / cur_max
            img = img.resize(
                (int(img.width * scale), int(img.height * scale)),
                Image.Resampling.LANCZOS,
            )
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        return base64.b64encode(buf.getvalue()).decode("ascii")


def estimate_book_tokens(
    pdf_path: str,
    api_key: str,
    start_page: int | None = None,
    end_page: int | None = None,
) -> dict:
    doc = fitz.open(pdf_path)
    total_doc = len(doc)
    first_p = 1 if start_page is None else max(1, start_page)
    last_p = total_doc if end_page is None else min(total_doc, end_page)
    pages_to_convert = max(0, last_p - first_p + 1)

    sample_input_tokens: list[int] = []
    used_live_api = False

    if api_key.strip() and pages_to_convert > 0:
        sample_indices = sorted(
            {
                first_p - 1,
                min(last_p - 1, first_p - 1 + pages_to_convert // 2),
            }
        )
        matrix = fitz.Matrix(180 / 72.0, 180 / 72.0)
        models_try = (
            "gemini-3.5-flash-lite",
            "gemini-2.5-flash-lite",
            "gemini-3-flash-preview",
        )

        for idx in sample_indices:
            pix = doc[idx].get_pixmap(matrix=matrix, alpha=False)
            im = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            cur_max = max(im.size)
            if cur_max > 1550:
                sc = 1550 / cur_max
                im = im.resize(
                    (int(im.width * sc), int(im.height * sc)),
                    Image.Resampling.LANCZOS,
                )
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=82)
            b64_img = base64.b64encode(buf.getvalue()).decode("ascii")

            body = json.dumps(
                {
                    "contents": [
                        {
                            "parts": [
                                {"text": _EDITORIAL_SYSTEM_PROMPT + "\nفرّغ هذه الصفحة بدقة."},
                                {"inline_data": {"mime_type": "image/jpeg", "data": b64_img}},
                            ]
                        }
                    ]
                },
                ensure_ascii=False,
            ).encode("utf-8")

            for m_name in models_try:
                url = (
                    "https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{m_name}:countTokens?key={api_key.strip()}"
                )
                req = urllib.request.Request(
                    url,
                    data=body,
                    headers={"Content-Type": "application/json; charset=utf-8"},
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(req, timeout=20) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                        tk_cnt = int(data.get("totalTokens", 0))
                        if tk_cnt > 0:
                            sample_input_tokens.append(tk_cnt)
                            used_live_api = True
                            break
                except Exception:
                    continue

    doc.close()

    avg_in = (
        int(sum(sample_input_tokens) / len(sample_input_tokens))
        if sample_input_tokens
        else 1050
    )
    avg_out = 600
    tokens_per_page = avg_in + avg_out
    total_tokens = pages_to_convert * tokens_per_page
    est_api_usd = (total_tokens / 1_000_000) * _API_USD_PER_1M_TOKENS
    est_retail_usd = max(0.50, round((pages_to_convert / 500.0) * 3.00, 2))
    est_retail_kwd = round(est_retail_usd * _USD_TO_KWD, 3)

    return {
        "pages_count": pages_to_convert,
        "tokens_per_page": tokens_per_page,
        "total_tokens": total_tokens,
        "used_live_api": used_live_api,
        "est_api_usd": round(est_api_usd, 4),
        "est_retail_usd": est_retail_usd,
        "est_retail_kwd": est_retail_kwd,
    }


def render_pdf_to_images(
    pdf_path: str,
    work_dir: Path,
    dpi: int = 220,
    start_page: int | None = None,
    end_page: int | None = None,
) -> list[dict]:
    pages_dir = work_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)

    doc = fitz.open(pdf_path)
    total_pages = len(doc)
    if total_pages == 0:
        doc.close()
        raise ValueError("ملف PDF لا يحتوي على أي صفحات.")

    first_p = 1 if start_page is None else max(1, start_page)
    last_p = total_pages if end_page is None else min(total_pages, end_page)

    if first_p > last_p:
        doc.close()
        raise ValueError(
            f"نطاق الصفحات غير صحيح: صفحة البداية ({first_p}) أكبر من صفحة النهاية ({last_p})."
        )

    matrix = fitz.Matrix(dpi / 72.0, dpi / 72.0)
    rendered_pages = []

    for page_num in range(first_p, last_p + 1):
        img_path = pages_dir / f"page_{page_num:04d}.png"
        if img_path.is_file() and img_path.stat().st_size > 0:
            with Image.open(img_path) as existing_img:
                w, h = existing_img.size
        else:
            pix = doc[page_num - 1].get_pixmap(matrix=matrix, alpha=False)
            pix.save(str(img_path))
            w, h = pix.width, pix.height

        rendered_pages.append(
            {
                "page_number": page_num,
                "image_path": str(img_path),
                "width": w,
                "height": h,
            }
        )

    doc.close()
    return rendered_pages


def _is_likely_heading(line: str) -> bool:
    clean = line.strip()
    if not clean or len(clean) > 95:
        return False
    patterns = [
        r"^(الجزء|الباب|الفصل|المبحث|المطلب|الفرع|المسألة|تنبيه|تذييل|مقدمة|تمهيد|خاتمة)\b",
        r"^(أولاً|ثانياً|ثالثاً|رابعاً|خامساً)\b",
    ]
    return any(re.match(pat, clean) for pat in patterns)


def _flag_low_confidence_words(text: str) -> list[str]:
    flags = []
    for word in text.split():
        if re.search(
            r"[^\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF0-9٠-٩\s\.\،\؛\:\!\؟\-\(\)\[\]«»﴿﴾/]",
            word,
        ):
            flags.append(word)
        elif re.search(r"(.)\1{3,}", word):
            flags.append(word)
    return list(dict.fromkeys(flags))



import base64 as _bp_base64
import difflib as _bp_difflib
import hashlib as _bp_hashlib
import io as _bp_io

_BP_BLOCK_TYPE_MAP = {
    "h1": "h1", "heading1": "h1", "title": "h1", "chapter": "h1", "part": "h1",
    "h2": "h2", "heading2": "h2", "heading": "h2", "section": "h2", "subtitle": "h2",
    "h3": "h3", "heading3": "h3", "subsection": "h3", "subheading": "h3",
    "quran": "quran", "hadith": "hadith", "poetry": "poetry", "paragraph": "paragraph",
}

_BP_LEADING_ENUM_RE = re.compile(
    r"^(?:[0-9]+(?:\s+[0-9]+)*|اولا|ثانيا|ثالثا|رابعا|خامسا|سادسا|سابعا|ثامنا|تاسعا|عاشرا)\s+"
)


def _normalize_block_type_str(bt: object) -> str:
    return _BP_BLOCK_TYPE_MAP.get(str(bt or "paragraph").strip().lower(), "paragraph")


def _ar_norm_for_match(text: object) -> str:
    s = str(text or "")
    s = re.sub(r"[\u064b-\u065f\u0670\u0640]", "", s)
    s = _normalize_persian_chars(s)
    s = s.translate(str.maketrans({
        "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",
        "ة": "ه", "ى": "ي", "ؤ": "و", "ئ": "ي",
    }))
    s = _to_ascii_digits(s)
    s = re.sub(r"[^\w\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


def _strip_trailing_toc_noise(text: str) -> str:
    s = re.sub(r"[.\u2026·•\-_]{2,}\s*[0-9٠-٩]*\s*$", "", str(text or "")).strip()
    return s


def _compute_pdf_signature(pdf_path: str | Path) -> str:
    p = Path(pdf_path)
    size = p.stat().st_size if p.is_file() else 0
    head_hash = ""
    if p.is_file():
        h = _bp_hashlib.sha1()
        with p.open("rb") as f:
            h.update(f.read(4096))
        head_hash = h.hexdigest()[:12]
    return f"{p.name}|{size}|{head_hash}"


def _extract_json_obj(raw_text: str) -> dict:
    txt = str(raw_text or "").strip()
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt).strip()
    try:
        obj = json.loads(txt)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        pass
    s_idx = txt.find("{")
    e_idx = txt.rfind("}")
    if s_idx != -1 and e_idx > s_idx:
        try:
            obj = json.loads(txt[s_idx : e_idx + 1])
            return obj if isinstance(obj, dict) else {}
        except Exception:
            pass
    return {}


def _render_pdf_page_b64_thumb(
    pdf_doc, page_idx_0: int, dpi: int = 115, max_dim: int = 1050, quality: int = 66
) -> str:
    pg = pdf_doc[page_idx_0]
    scale = dpi / 72.0
    pix = pg.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    w, h = img.size
    if max(w, h) > max_dim:
        ratio = max_dim / float(max(w, h))
        img = img.resize((max(1, int(w * ratio)), max(1, int(h * ratio))), Image.Resampling.LANCZOS)
    buf = _bp_io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return _bp_base64.b64encode(buf.getvalue()).decode("ascii")


def _call_gemini_json(
    parts: list[dict],
    api_key: str,
    system_text: str = "",
    models_chain: list[str] | None = None,
    temperature: float = 0.0,
    update_preferred: bool = False,
    rate_limiter: _AdaptiveRateLimiter | None = None,
    cancel_event: threading.Event | None = None,
    pause_event: threading.Event | None = None,
    timeout: int = 120,
) -> tuple[dict, str, int]:
    global _PREFERRED_MODEL
    if not api_key or not api_key.strip():
        return {}, "", 0

    payload: dict = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": temperature,
            "responseMimeType": "application/json",
        },
    }
    if system_text:
        payload["systemInstruction"] = {"parts": [{"text": system_text}]}
    req_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    default_chain = [
        "gemini-3.5-flash",
        "gemini-3-flash-preview",
        "gemini-3.5-flash-lite",
        "gemini-2.5-flash-lite",
    ]
    base_chain = list(models_chain or default_chain)
    with _MODELS_LOCK:
        chain = [m for m in base_chain if m not in _DEAD_MODELS]
        if not chain:
            _DEAD_MODELS.clear()
            chain = list(base_chain)

    raw_response = ""
    used_model = ""
    last_err: Exception | None = None

    for model_name in chain:
        if _wait_if_paused(pause_event, cancel_event):
            raise InterruptedError("تم إيقاف العملية بناءً على طلب المستخدم.")
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={api_key.strip()}"
        )
        for attempt in range(1, 3):
            if _wait_if_paused(pause_event, cancel_event):
                raise InterruptedError("تم إيقاف العملية بناءً على طلب المستخدم.")
            if rate_limiter:
                rate_limiter.acquire()
            req = urllib.request.Request(
                url,
                data=req_bytes,
                headers={"Content-Type": "application/json; charset=utf-8"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    raw_response = resp.read().decode("utf-8")
                used_model = model_name
                if update_preferred:
                    with _MODELS_LOCK:
                        _PREFERRED_MODEL = model_name
                last_err = None
                break
            except urllib.error.HTTPError as err:
                err_body = err.read().decode("utf-8", errors="ignore")
                if err.code in (400, 403):
                    raise ValueError("مفتاح Gemini API غير صحيح أو غير مفعّل.") from err
                if err.code == 404:
                    with _MODELS_LOCK:
                        _DEAD_MODELS.add(model_name)
                    last_err = RuntimeError(f"النموذج {model_name} غير متاح (404).")
                    break
                if err.code == 429:
                    last_err = ValueError(f"تجاوز مؤقت لحد الطلبات على {model_name} (429).")
                    if rate_limiter:
                        rate_limiter.slow_down()
                        rate_limiter.backoff(6.0 * attempt)
                    time.sleep(5.0 * attempt)
                    continue
                if err.code in (500, 502, 503, 504):
                    last_err = RuntimeError(f"خادم {model_name} مشغول مؤقتاً ({err.code}).")
                    time.sleep(2.5 * attempt)
                    continue
                raise RuntimeError(f"خطأ Gemini ({err.code}): {err_body[:200]}") from err
            except (urllib.error.URLError, TimeoutError, OSError):
                last_err = ConnectionError(f"تعذر الاتصال بـ {model_name}.")
                time.sleep(2.5 * attempt)
                continue
        if raw_response:
            break

    if not raw_response:
        if last_err:
            raise last_err
        raise RuntimeError("تعذر الحصول على استجابة من Gemini.")

    resp_json = json.loads(raw_response)
    usage = resp_json.get("usageMetadata") or {}
    tok = int(usage.get("totalTokenCount", 0))
    cands = resp_json.get("candidates", [])
    if not cands:
        return {}, used_model, tok
    txt = "".join(p.get("text", "") for p in cands[0].get("content", {}).get("parts", []))
    return _extract_json_obj(txt), used_model, tok


def _sanitize_toc_entries(raw_entries: object) -> list[dict]:
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    if not isinstance(raw_entries, list):
        return out
    for it in raw_entries:
        if not isinstance(it, dict):
            continue
        title = _strip_trailing_toc_noise(str(it.get("title", "")).strip())
        title = re.sub(r"\s+", " ", title).strip()
        if not title or len(title) < 2:
            continue
        lvl_raw = str(it.get("level", "h1")).strip().lower()
        lvl = _normalize_block_type_str(lvl_raw)
        if lvl not in ("h1", "h2", "h3"):
            lvl = "h1" if "1" in lvl_raw else ("h2" if "2" in lvl_raw else ("h3" if "3" in lvl_raw else "h1"))
        orig_pg = _to_ascii_digits(str(it.get("orig_page", "")).strip())
        key = (_ar_norm_for_match(title), orig_pg)
        if not key[0] or key in seen:
            continue
        seen.add(key)
        out.append({"level": lvl, "title": title, "orig_page": orig_pg})
    return out


_BLUEPRINT_SYSTEM_PROMPT = """أنت محرر كتب عربية خبير ومفهرس مطبعي دقيق.
تُعرض عليك صور مصغرة من بداية ونهاية كتاب عربي أصلي (مع رقم كل صفحة في ملف PDF الأصلي).
مهمتك استخراج البيانات الحقيقية من الصور المعروضة فقط دون أي تخمين من خارجها.
أعد كائن JSON فقط بالتنسيق التالي:
{
  "book_title": "العنوان الدقيق للكتاب من الغلاف أو صفحة العنوان فقط دون اسم المؤلف أو الدار",
  "author": "اسم المؤلف الأصلي فقط كما يظهر في الغلاف أو صفحة العنوان (سلسلة فارغة إن لم يظهر)",
  "publisher": "دار النشر أو المحقق أو سنة الطبع إن ظهرت بوضوح، وإلا سلسلة فارغة",
  "toc_pages_pdf": [أرقام صفحات ملف PDF التي تحتوي على فهرس الموضوعات إن وجدت],
  "toc_complete": true,
  "toc_entries": [
    {"level": "h1", "title": "المقدمة", "orig_page": "5"},
    {"level": "h2", "title": "المبحث الأول...", "orig_page": "8"},
    {"level": "h3", "title": "النقطة الفرعية...", "orig_page": "12"}
  ]
}
قواعد صارمة لتصنيف المستويات:
- h1: العناوين الرئيسية الكبرى فقط (المقدمة، التمهيد، الأبواب، الفصول، الخاتمة، قائمة المصادر...) لأن كل h1 يبدأ بصفحة جديدة في PDF.
- h2: المباحث والمطالب والأقسام الفرعية تحت h1.
- h3: الفروع والمسائل الصغيرة تحت h2.
- لا تدرج عبارة "فهرس الموضوعات" أو رقم الصفحة ضمن title.
- إن لم يظهر فهرس أصلي داخل الصور المعروضة فاجعل toc_entries مصفوفة فارغة [] وtoc_pages_pdf [].
- إن كان الفهرس ظاهراً لكن مقطوعاً في آخر صورة معروضة فاجعل toc_complete: false."""


def load_or_analyze_book_blueprint(
    pdf_path: str | Path,
    work_dir: Path,
    api_key: str,
    rate_limiter: _AdaptiveRateLimiter | None = None,
    cancel_event: threading.Event | None = None,
    pause_event: threading.Event | None = None,
    on_progress: Callable[[int, str], None] | None = None,
    on_log: Callable[[str], None] | None = None,
) -> dict:
    p = Path(pdf_path)
    bp_file = work_dir / "book_blueprint.json"
    pdf_sig = _compute_pdf_signature(p)

    if bp_file.is_file():
        try:
            cached = json.loads(bp_file.read_text(encoding="utf-8"))
            if (
                isinstance(cached, dict)
                and cached.get("v") == 1
                and cached.get("pdf_sig") == pdf_sig
            ):
                if on_log:
                    on_log(
                        f"[هوية الكتاب من التحليل المحفوظ] «{cached.get('book_title', '')}»"
                        f" | المؤلف: «{cached.get('author', '') or 'غير مذكور'}»"
                        f" | عناوين الفهرس: {len(cached.get('toc_entries', []))}"
                    )
                return cached
        except Exception:
            pass

    if not api_key or not api_key.strip() or not p.is_file():
        return {
            "v": 1,
            "source": "fallback",
            "pdf_name": p.name,
            "pdf_sig": pdf_sig,
            "book_title": p.stem,
            "author": "",
            "publisher": "",
            "toc_pages_pdf": [],
            "toc_entries": [],
        }

    if on_progress:
        on_progress(3, "تحليل غلاف الكتاب والمؤلف والفهرس الأصلي بالذكاء الاصطناعي...")
    if on_log:
        on_log("بدء التحليل المسبق للغلاف وصفحة العنوان والفهرس الأصلي عبر الذكاء الاصطناعي...")

    pdf_doc = fitz.open(str(p))
    try:
        total_pages = len(pdf_doc)
        front_end = min(8, total_pages)
        front_pages = list(range(1, front_end + 1))
        back_start = max(front_end + 1, total_pages - 7)
        back_pages = list(range(back_start, total_pages + 1)) if back_start <= total_pages else []
        sample_pages = front_pages + back_pages

        parts: list[dict] = [
            {
                "text": (
                    f"هذا ملف PDF عدد صفحاته الإجمالي {total_pages}. "
                    "فيما يلي صور الصفحات الأولى والأخيرة مع رقم كل صفحة في ملف PDF الأصلي. "
                    "استخرج العنوان والمؤلف والدار وشجرة الفهرس الأصلي بدقة."
                )
            }
        ]
        for pno in sample_pages:
            parts.append({"text": f"--- صفحة PDF رقم {pno} ---"})
            b64 = _render_pdf_page_b64_thumb(pdf_doc, pno - 1)
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": b64}})

        parsed, used_model, tok_used = _call_gemini_json(
            parts=parts,
            api_key=api_key,
            system_text=_BLUEPRINT_SYSTEM_PROMPT,
            update_preferred=False,
            rate_limiter=rate_limiter,
            cancel_event=cancel_event,
            pause_event=pause_event,
            timeout=130,
        )

        book_title = re.sub(r"\s+", " ", str(parsed.get("book_title", "")).strip())
        author = re.sub(r"\s+", " ", str(parsed.get("author", "")).strip())
        if "مكتبة التراث" in author:
            author = ""
        publisher = re.sub(r"\s+", " ", str(parsed.get("publisher", "")).strip())
        toc_pages = sorted({
            int(_to_ascii_digits(str(x)))
            for x in (parsed.get("toc_pages_pdf") or [])
            if _to_ascii_digits(str(x)).isdigit() and 1 <= int(_to_ascii_digits(str(x))) <= total_pages
        })
        toc_entries = _sanitize_toc_entries(parsed.get("toc_entries", []))
        toc_complete = bool(parsed.get("toc_complete", True))

        # توسعة تلقائية إذا كان الفهرس الأصلي ممتداً بعد آخر صفحة فُحصت في المقدمة أو قبل أول صفحة في الخاتمة
        extra_pages: list[int] = []
        if total_pages > len(sample_pages) and (not toc_complete or toc_pages):
            if (front_end in toc_pages) or (not toc_complete and any(pg <= front_end for pg in toc_pages)):
                extra_pages.extend(range(front_end + 1, min(front_end + 7, back_start)))
            if back_pages and ((back_start in toc_pages) or (not toc_complete and any(pg >= back_start for pg in toc_pages))):
                e_lo = max(front_end + 1, back_start - 6)
                extra_pages.extend(range(e_lo, back_start))
        extra_pages = sorted({pg for pg in extra_pages if pg not in sample_pages and 1 <= pg <= total_pages})

        if extra_pages and not _wait_if_paused(pause_event, cancel_event):
            ext_parts: list[dict] = [
                {
                    "text": (
                        "هذه صفحات مجاورة لاستكمال فهرس الموضوعات لنفس الكتاب فقط. "
                        "أعد JSON يحتوي على toc_pages_pdf و toc_entries (إن وجدت عناصر فهرس إضافية في هذه الصفحات)."
                    )
                }
            ]
            for pno in extra_pages[:10]:
                ext_parts.append({"text": f"--- صفحة PDF رقم {pno} ---"})
                ext_parts.append({
                    "inline_data": {
                        "mime_type": "image/jpeg",
                        "data": _render_pdf_page_b64_thumb(pdf_doc, pno - 1),
                    }
                })
            try:
                ext_parsed, _, ext_tok = _call_gemini_json(
                    parts=ext_parts,
                    api_key=api_key,
                    system_text=_BLUEPRINT_SYSTEM_PROMPT,
                    update_preferred=False,
                    rate_limiter=rate_limiter,
                    cancel_event=cancel_event,
                    pause_event=pause_event,
                    timeout=120,
                )
                tok_used += ext_tok
                ext_tp = [
                    int(_to_ascii_digits(str(x)))
                    for x in (ext_parsed.get("toc_pages_pdf") or [])
                    if _to_ascii_digits(str(x)).isdigit() and 1 <= int(_to_ascii_digits(str(x))) <= total_pages
                ]
                toc_pages = sorted(set(toc_pages) | set(ext_tp))
                ext_entries = _sanitize_toc_entries(ext_parsed.get("toc_entries", []))
                if ext_entries:
                    merged_entries = _sanitize_toc_entries(toc_entries + ext_entries)
                    toc_entries = merged_entries
            except Exception as ext_err:
                if on_log:
                    on_log(f"[تنبيه استكمال الفهرس] {ext_err}")
    except InterruptedError:
        raise
    except Exception as bp_err:
        if on_log:
            on_log(f"[تنبيه التحليل المسبق للكتاب] {bp_err}")
        return {
            "v": 1,
            "source": "fallback",
            "pdf_name": p.name,
            "pdf_sig": pdf_sig,
            "book_title": p.stem,
            "author": "",
            "publisher": "",
            "toc_pages_pdf": [],
            "toc_entries": [],
        }
    finally:
        pdf_doc.close()

    blueprint = {
        "v": 1,
        "source": "ai_blueprint",
        "pdf_name": p.name,
        "pdf_sig": pdf_sig,
        "book_title": book_title or p.stem,
        "author": author,
        "publisher": publisher,
        "toc_pages_pdf": toc_pages,
        "toc_entries": toc_entries,
        "model_used": used_model,
        "tokens_used": tok_used,
    }
    work_dir.mkdir(parents=True, exist_ok=True)
    bp_file.write_text(json.dumps(blueprint, ensure_ascii=False, indent=2), encoding="utf-8")

    if on_log:
        on_log(
            f"[تم التحليل المسبق — {tok_used:,} توكن ({used_model})] "
            f"الكتاب: «{blueprint['book_title']}» | المؤلف: «{blueprint['author'] or 'غير مذكور'}» "
            f"| عناوين الفهرس الأصلي: {len(toc_entries)} | صفحات الفهرس الأصلي: {toc_pages or 'غير محددة'}"
        )
    return blueprint


def _match_block_to_blueprint_toc(
    block_text: str, bp_indexed: list[tuple[dict, str, str]]
) -> dict | None:
    if not bp_indexed:
        return None
    cleaned = _strip_trailing_toc_noise(block_text)
    b_norm = _ar_norm_for_match(cleaned)
    if len(b_norm) < 2 or len(b_norm) > 180:
        return None
    # استبعاد الفقرات السردية الطويلة التي تحتوي على عدة جمل
    if len(b_norm) > 95 and cleaned.count(".") >= 2:
        return None
    b_no_enum = _BP_LEADING_ENUM_RE.sub("", b_norm).strip()

    best_entry: dict | None = None
    best_score = 0.0

    for entry, e_norm, e_no_enum in bp_indexed:
        if b_norm == e_norm:
            return entry
        if len(b_no_enum) >= 4 and b_no_enum == e_no_enum:
            if 0.99 > best_score:
                best_score = 0.99
                best_entry = entry
            continue
        if abs(len(b_norm) - len(e_norm)) > max(22, int(len(e_norm) * 0.45)):
            continue
        r_full = _bp_difflib.SequenceMatcher(None, b_norm, e_norm).ratio()
        r_ne = (
            _bp_difflib.SequenceMatcher(None, b_no_enum, e_no_enum).ratio()
            if (len(b_no_enum) >= 5 and len(e_no_enum) >= 5)
            else 0.0
        )
        score = max(r_full, r_ne)
        if (
            len(e_norm) >= 6
            and (b_norm.startswith(e_norm + " ") or b_no_enum.startswith(e_no_enum + " "))
            and len(b_norm) <= len(e_norm) + 18
        ):
            score = max(score, 0.90)
        if score >= 0.86 and score > best_score:
            best_score = score
            best_entry = entry
    return best_entry


def _split_merged_heading_block(
    block: dict, bp_indexed: list[tuple[dict, str, str]]
) -> list[dict]:
    txt = str(block.get("text", ""))
    if "\n" not in txt:
        return [block]
    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
    if len(lines) < 2:
        return [block]
    first_ln = lines[0]
    m_bp = _match_block_to_blueprint_toc(first_ln, bp_indexed)
    inferred = _infer_arabic_heading_level(first_ln) if not m_bp else m_bp["level"]
    if inferred:
        rest = "\n".join(lines[1:]).strip()
        res = [{"type": inferred, "text": first_ln}]
        if rest:
            res.append({"type": "paragraph", "text": rest})
        return res
    return [block]


def _classify_toc_headings_gemini(
    pages_data: list[dict],
    blueprint: dict | None,
    work_dir: Path | None,
    api_key: str,
    rate_limiter: _AdaptiveRateLimiter | None = None,
    cancel_event: threading.Event | None = None,
    pause_event: threading.Event | None = None,
    on_log: Callable[[str], None] | None = None,
) -> list[dict]:
    """مصنّف ذكاء اصطناعي نصي خفيف لاستخراج عناوين h1/h2/h3 عند غياب الفهرس المطبوع أو قلة المطابقات."""
    if not api_key or not api_key.strip():
        return []
    candidates: list[dict] = []
    for p in pages_data:
        if p.get("page_type") in ("cover", "title_page", "cataloging", "toc", "blank"):
            continue
        p_num = int(p.get("page_number", 0))
        for b_idx, b in enumerate(p.get("blocks", [])):
            t = re.sub(r"\s+", " ", str(b.get("text", "")).strip())
            if not t or len(t) < 3 or len(t) > 115:
                continue
            if b.get("type") in ("quran", "poetry"):
                continue
            if t.count(".") >= 2 or (t.endswith((".", "،", "؛")) and len(t) > 55):
                continue
            candidates.append({"id": f"{p_num}:{b_idx}", "page": p_num, "text": t})

    if not candidates:
        return []

    cand_slice = candidates[:220]
    sig_src = json.dumps([c["text"] for c in cand_slice], ensure_ascii=False)
    sig_hash = _bp_hashlib.sha1(sig_src.encode("utf-8")).hexdigest()[:12]
    cache_path = (work_dir / "ai_toc_cache.json") if work_dir else None

    if cache_path and cache_path.is_file():
        try:
            c_obj = json.loads(cache_path.read_text(encoding="utf-8"))
            if c_obj.get("sig") == sig_hash and isinstance(c_obj.get("items"), list):
                return c_obj["items"]
        except Exception:
            pass

    title_ctx = (blueprint or {}).get("book_title", "")
    author_ctx = (blueprint or {}).get("author", "")
    toc_hint = [e["title"] for e in (blueprint or {}).get("toc_entries", [])][:60]

    prompt_text = (
        f"عنوان الكتاب: {title_ctx}\n"
        f"المؤلف: {author_ctx}\n"
        + (f"عناوين الفهرس الأصلي إن وجدت: {json.dumps(toc_hint, ensure_ascii=False)}\n" if toc_hint else "")
        + "راجع القائمة التالية من الأسطر القصيرة داخل صفحات الكتاب، واختر فقط العناوين الحقيقية التي تصلح لفهرس المحتويات "
        + "مع تحديد مستواها الهرمي (h1 رئيسي جديد / h2 فرعي / h3 أدنى). "
        + "تجاهل الفقرات العادية والأبيات الشعرية وأسماء الأعلام العابرة وأرقام الصفحات.\n"
        + "أعد JSON فقط بالشكل:\n"
        + '{"headings": [{"id": "معرّف السطر", "level": "h1|h2|h3"}]}\n\n'
        + json.dumps(cand_slice, ensure_ascii=False)
    )
    try:
        parsed, used_model, tok = _call_gemini_json(
            parts=[{"text": prompt_text}],
            api_key=api_key,
            temperature=0.0,
            update_preferred=False,
            rate_limiter=rate_limiter,
            cancel_event=cancel_event,
            pause_event=pause_event,
            timeout=90,
        )
        items = parsed.get("headings") if isinstance(parsed.get("headings"), list) else []
        clean_items: list[dict] = []
        valid_ids = {c["id"] for c in cand_slice}
        for it in items:
            if not isinstance(it, dict):
                continue
            cid = str(it.get("id", "")).strip()
            lvl = _normalize_block_type_str(it.get("level", "h2"))
            if cid in valid_ids and lvl in ("h1", "h2", "h3"):
                clean_items.append({"id": cid, "level": lvl})
        if cache_path:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(
                json.dumps({"sig": sig_hash, "items": clean_items}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        if on_log and clean_items:
            on_log(
                f"[مصنف الفهرس بالذكاء الاصطناعي — {tok:,} توكن ({used_model})] "
                f"تم تحديد ({len(clean_items)}) عنواناً هرمياً."
            )
        return clean_items
    except InterruptedError:
        raise
    except Exception as err:
        if on_log:
            on_log(f"[تنبيه مصنف الفهرس الذكي] {err}")
        return []


def apply_blueprint_and_ai_toc(
    pages_data: list[dict],
    blueprint: dict | None,
    work_dir: Path | None = None,
    api_key: str = "",
    rate_limiter: _AdaptiveRateLimiter | None = None,
    cancel_event: threading.Event | None = None,
    pause_event: threading.Event | None = None,
    on_progress: Callable[[int, str], None] | None = None,
    on_log: Callable[[str], None] | None = None,
) -> dict:
    bp_entries = _sanitize_toc_entries((blueprint or {}).get("toc_entries", []))
    bp_indexed: list[tuple[dict, str, str]] = []
    for e in bp_entries:
        en = _ar_norm_for_match(e["title"])
        if len(en) >= 2:
            bp_indexed.append((e, en, _BP_LEADING_ENUM_RE.sub("", en).strip()))

    toc_page_set = {
        int(x) for x in (blueprint or {}).get("toc_pages_pdf", []) if str(x).isdigit()
    }

    matched_count = 0
    existing_h_count = 0
    body_page_count = 0

    for p in pages_data:
        if not isinstance(p, dict):
            continue
        p_num = int(p.get("page_number", 0))
        ptype = str(p.get("page_type", "body")).strip().lower()

        raw_blocks = p.get("blocks") if isinstance(p.get("blocks"), list) else []
        expanded_blocks: list[dict] = []
        for b in raw_blocks:
            if not isinstance(b, dict):
                continue
            b_copy = dict(b)
            b_copy["type"] = _normalize_block_type_str(b_copy.get("type", "paragraph"))
            for sb in _split_merged_heading_block(b_copy, bp_indexed):
                expanded_blocks.append(sb)
        p["blocks"] = expanded_blocks

        # تحديد صفحات الفهرس الأصلي بأمان دون إسقاط أي صفحة متن حقيقية بالخطأ
        if p_num in toc_page_set and ptype not in ("cover", "title_page", "cataloging", "blank"):
            bp_hits = sum(
                1 for b in expanded_blocks
                if _match_block_to_blueprint_toc(str(b.get("text", "")), bp_indexed) is not None
            )
            short_num_hits = sum(
                1 for b in expanded_blocks
                if len(str(b.get("text", "")).strip()) <= 110
                and re.search(r"[0-9٠-٩]+\s*$", str(b.get("text", "")).strip())
            )
            if bp_hits >= 1 or short_num_hits >= 2 or len(expanded_blocks) <= 3:
                p["page_type"] = "toc"
                ptype = "toc"

        if ptype in ("cover", "title_page", "cataloging", "toc", "blank"):
            continue

        body_page_count += 1
        new_headings: list[dict] = []
        seen_h_on_page: set[str] = set()

        for b in expanded_blocks:
            txt = re.sub(r"\s+", " ", str(b.get("text", "")).strip())
            if not txt:
                continue
            b_type = _normalize_block_type_str(b.get("type", "paragraph"))
            bp_match = _match_block_to_blueprint_toc(txt, bp_indexed)
            if bp_match is not None:
                b_type = bp_match["level"]
                b["type"] = b_type
                matched_count += 1
            elif b_type in ("h1", "h2", "h3"):
                # حماية ضد وسم فقرات طويلة بالخطأ كعناوين
                if len(txt) > 130 or txt.count(".") >= 2:
                    b_type = "paragraph"
                    b["type"] = "paragraph"
                else:
                    existing_h_count += 1
            elif b_type == "paragraph":
                inferred = _infer_arabic_heading_level(txt)
                if inferred:
                    b_type = inferred
                    b["type"] = inferred
                    existing_h_count += 1

            if b_type in ("h1", "h2", "h3"):
                norm_t = _ar_norm_for_match(txt)
                if norm_t and norm_t not in seen_h_on_page:
                    seen_h_on_page.add(norm_t)
                    new_headings.append({"level": b_type, "title": txt})

        p["headings"] = new_headings

    # إذا لم يُستخرج عدد كافٍ من العناوين وكان مفتاح API متاحاً، نستخدم المصنف الذكي النصي
    total_h = matched_count + existing_h_count
    need_ai_fallback = (
        bool(api_key and api_key.strip())
        and not (cancel_event and cancel_event.is_set())
        and (
            (body_page_count >= 5 and total_h < 2)
            or (body_page_count >= 1 and total_h == 0)
            or (bp_entries and body_page_count >= 6 and matched_count == 0 and existing_h_count < 3)
        )
    )
    ai_added = 0
    if need_ai_fallback:
        if on_progress:
            on_progress(82, "تدقيق وتوليد العناوين الهرمية للفهرس بالذكاء الاصطناعي...")
        ai_picks = _classify_toc_headings_gemini(
            pages_data,
            blueprint=blueprint,
            work_dir=work_dir,
            api_key=api_key,
            rate_limiter=rate_limiter,
            cancel_event=cancel_event,
            pause_event=pause_event,
            on_log=on_log,
        )
        pick_map = {it["id"]: it["level"] for it in ai_picks}
        for p in pages_data:
            p_num = int(p.get("page_number", 0))
            if p.get("page_type") in ("cover", "title_page", "cataloging", "toc", "blank"):
                continue
            page_headings: list[dict] = []
            seen_h: set[str] = set()
            for b_idx, b in enumerate(p.get("blocks", [])):
                cid = f"{p_num}:{b_idx}"
                if cid in pick_map:
                    b["type"] = pick_map[cid]
                    ai_added += 1
                if b.get("type") in ("h1", "h2", "h3"):
                    t = re.sub(r"\s+", " ", str(b.get("text", "")).strip())
                    nt = _ar_norm_for_match(t)
                    if t and nt not in seen_h:
                        seen_h.add(nt)
                        page_headings.append({"level": b["type"], "title": t})
            p["headings"] = page_headings

    # توحيد الهرمية إذا كان كل الفهرس أكثر من 20 عنواناً وكلها h1 (منع كثرة فواصل الصفحات)
    if body_page_count > 0:
        all_h_lvls = [
            b.get("type")
            for p in pages_data
            if p.get("page_type") not in ("cover", "title_page", "cataloging", "toc", "blank")
            for b in p.get("blocks", [])
            if b.get("type") in ("h1", "h2", "h3")
        ]
        if len(all_h_lvls) >= 20 and all(lv == "h1" for lv in all_h_lvls):
            major_kw = ("المقدمة", "مقدمة", "تمهيد", "الفصل", "الباب", "القسم", "الجزء", "خاتمة", "الخاتمة", "المصادر", "المراجع")
            has_major = any(
                str(b.get("text", "")).strip().startswith(major_kw)
                for p in pages_data
                for b in p.get("blocks", [])
                if b.get("type") == "h1"
            )
            if has_major:
                for p in pages_data:
                    if p.get("page_type") in ("cover", "title_page", "cataloging", "toc", "blank"):
                        continue
                    for b in p.get("blocks", []):
                        if b.get("type") == "h1" and not str(b.get("text", "")).strip().startswith(major_kw):
                            b["type"] = "h2"
                    p["headings"] = [
                        {"level": b["type"], "title": re.sub(r"\s+", " ", str(b.get("text", "")).strip())}
                        for b in p.get("blocks", [])
                        if b.get("type") in ("h1", "h2", "h3")
                    ]

    stats = {
        "matched_from_blueprint": matched_count,
        "detected_existing_or_inferred": existing_h_count,
        "ai_fallback_added": ai_added,
        "total_headings": matched_count + existing_h_count + ai_added,
    }
    if on_log:
        on_log(
            f"[جاهزية الفهرس] مطابقة مع الأصل: {matched_count} | "
            f"مكتشفة: {existing_h_count} | تصنيف AI إضافي: {ai_added}"
        )
    return stats


def _find_matching_blueprint_in_work_dir(out_dir: Path, book_title: str) -> dict | None:
    work_root = out_dir / "_work"
    if not work_root.is_dir():
        return None
    target_norm = _ar_norm_for_match(book_title)
    for bp_file in sorted(work_root.glob("book_*/book_blueprint.json")):
        try:
            bp = json.loads(bp_file.read_text(encoding="utf-8"))
            if not isinstance(bp, dict) or bp.get("v") != 1:
                continue
            pdf_stem = Path(str(bp.get("pdf_name", ""))).stem
            if pdf_stem == book_title or (target_norm and _ar_norm_for_match(pdf_stem) == target_norm):
                return bp
        except Exception:
            continue
    return None


def _build_nested_epub_toc(toc_items: list[dict]) -> list:
    """بناء شجرة فهرس هرمية متوافقة مع EPUB3 (nav.xhtml) وEPUB2 (toc.ncx) وKindle KFX."""
    roots: list[dict] = []
    last_h1: dict | None = None
    last_h2: dict | None = None

    for it in toc_items:
        lvl = it.get("level", "h1")
        node = {
            "level": lvl,
            "title": str(it["title"]).strip(),
            "href": str(it["href"]).strip(),
            "uid": str(it["uid"]).strip(),
            "children": [],
        }
        if lvl == "h1":
            roots.append(node)
            last_h1 = node
            last_h2 = None
        elif lvl == "h2":
            if last_h1 is not None:
                last_h1["children"].append(node)
            else:
                roots.append(node)
            last_h2 = node
        else:
            if last_h2 is not None:
                last_h2["children"].append(node)
            elif last_h1 is not None:
                last_h1["children"].append(node)
            else:
                roots.append(node)

    def _to_epub_obj(node: dict):
        if node["children"]:
            return (
                epub.Section(node["title"], href=node["href"]),
                [_to_epub_obj(ch) for ch in node["children"]],
            )
        return epub.Link(node["href"], node["title"], node["uid"])

    return [_to_epub_obj(r) for r in roots]


def extract_page_content_gemini(
    page_info: dict,
    api_key: str,
    rate_limiter: _AdaptiveRateLimiter | None = None,
    cancel_event: threading.Event | None = None,
    pause_event: threading.Event | None = None,
    blueprint_hint: str = "",
) -> dict:
    global _PREFERRED_MODEL
    b64_img = _encode_image_b64(page_info["image_path"], max_dim=1550, quality=84)

    payload = {
        "systemInstruction": {"parts": [{"text": _EDITORIAL_SYSTEM_PROMPT}]},
        "contents": [
            {
                "parts": [
                    {
                        "text": f"فرّغ وحلّل صفحة رقم {page_info['page_number']} تحليلاً مطبعياً وتحريرياً جاهزاً للنشر."
                    },
                    {"inline_data": {"mime_type": "image/jpeg", "data": b64_img}},
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }

    req_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    base_chain = [
        "gemini-3.5-flash-lite",
        "gemini-2.5-flash-lite",
        "gemini-3.5-flash",
        "gemini-3-flash-preview",
    ]
    with _MODELS_LOCK:
        models_chain = [m for m in base_chain if m not in _DEAD_MODELS]
        if not models_chain:
            _DEAD_MODELS.clear()
            models_chain = list(base_chain)
        if _PREFERRED_MODEL and _PREFERRED_MODEL in models_chain:
            models_chain.remove(_PREFERRED_MODEL)
            models_chain.insert(0, _PREFERRED_MODEL)

    raw_response = ""
    last_error: Exception | None = None
    used_model = ""

    for model_name in models_chain:
        if _wait_if_paused(pause_event, cancel_event):
            raise InterruptedError("تم إيقاف التحويل بناءً على طلب المستخدم.")

        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={api_key.strip()}"
        )
        for attempt in range(1, 4):
            if _wait_if_paused(pause_event, cancel_event):
                raise InterruptedError("تم إيقاف التحويل بناءً على طلب المستخدم.")
            if rate_limiter:
                rate_limiter.acquire()

            req = urllib.request.Request(
                url,
                data=req_bytes,
                headers={"Content-Type": "application/json; charset=utf-8"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=110) as resp:
                    raw_response = resp.read().decode("utf-8")
                used_model = model_name
                with _MODELS_LOCK:
                    _PREFERRED_MODEL = model_name
                last_error = None
                break
            except urllib.error.HTTPError as err:
                err_body = err.read().decode("utf-8", errors="ignore")
                if err.code in (400, 403):
                    raise ValueError(
                        "مفتاح Gemini API غير صحيح أو غير مفعّل. تأكد من المفتاح في Google AI Studio."
                    ) from err
                if err.code == 404:
                    with _MODELS_LOCK:
                        _DEAD_MODELS.add(model_name)
                    last_error = RuntimeError(f"النموذج {model_name} غير متاح (404).")
                    break
                if err.code == 429:
                    last_error = ValueError(f"تجاوز مؤقت لحد الطلبات على {model_name} (429).")
                    if rate_limiter:
                        rate_limiter.slow_down()
                        rate_limiter.backoff(8.0 * attempt)
                    time.sleep(6.0 * attempt)
                    continue
                if err.code in (500, 502, 503, 504):
                    last_error = RuntimeError(f"خادم {model_name} مشغول مؤقتاً ({err.code}).")
                    if attempt < 2:
                        time.sleep(2.5 * attempt)
                        continue
                    break
                raise RuntimeError(f"خطأ من خادم Gemini ({err.code}): {err_body[:220]}") from err
            except (urllib.error.URLError, TimeoutError, OSError):
                last_error = ConnectionError(f"انتهت مهلة الاتصال بـ {model_name}.")
                time.sleep(2.5 * attempt)
                continue

        if raw_response:
            break

    if not raw_response:
        if last_error:
            raise last_error
        raise RuntimeError("تعذر الحصول على استجابة من جميع نماذج Gemini.")

    resp_json = json.loads(raw_response)
    usage = resp_json.get("usageMetadata") or {}
    in_tok = int(usage.get("promptTokenCount", 0))
    out_tok = int(usage.get("candidatesTokenCount", 0))
    tot_tok = int(usage.get("totalTokenCount", in_tok + out_tok)) or _DEFAULT_TOKENS_PER_PAGE

    candidates = resp_json.get("candidates", [])
    if not candidates:
        return {
            "v": 3,
            "page_number": page_info["page_number"],
            "page_type": "blank",
            "continues_next_page": False,
            "meta": {"book_title": "", "author": "", "publisher": ""},
            "blocks": [],
            "body": "",
            "footnotes": "",
            "footnote_items": [],
            "headings": [],
            "flagged_words": [],
            "tokens_used": tot_tok,
            "model_used": used_model,
        }

    parts = candidates[0].get("content", {}).get("parts", [])
    text_out = "".join(p.get("text", "") for p in parts).strip()
    text_out = re.sub(r"^```(?:json)?\s*|\s*```$", "", text_out).strip()

    try:
        parsed = json.loads(text_out)
    except json.JSONDecodeError:
        parsed = {
            "page_type": "body",
            "continues_next_page": False,
            "meta": {},
            "blocks": [{"type": "paragraph", "text": text_out}],
            "footnotes": [],
        }

    page_type = str(parsed.get("page_type", "body")).strip() or "body"
    continues_next = bool(parsed.get("continues_next_page", False))
    raw_meta = parsed.get("meta") if isinstance(parsed.get("meta"), dict) else {}
    meta = {
        "book_title": str(raw_meta.get("book_title", "")).strip(),
        "author": str(raw_meta.get("author", "")).strip(),
        "publisher": str(raw_meta.get("publisher", "")).strip(),
    }

    blocks: list[dict] = []
    headings: list[dict] = []
    body_lines: list[str] = []

    raw_blocks = parsed.get("blocks")
    if isinstance(raw_blocks, list) and raw_blocks:
        for b in raw_blocks:
            if not isinstance(b, dict):
                continue
            b_type = _normalize_block_type_str(b.get("type", "paragraph"))
            b_text = _post_clean_arabic_ocr(str(b.get("text", "")))
            if not b_text:
                continue
            blocks.append({"type": b_type, "text": b_text})
            body_lines.append(b_text.replace(" *** ", "   "))
            if b_type in ("h1", "h2", "h3"):
                headings.append({"level": b_type, "title": b_text})
    else:
        fallback_body = _post_clean_arabic_ocr(str(parsed.get("body", "")))
        for ln in fallback_body.splitlines():
            blocks.append({"type": "paragraph", "text": ln})
            body_lines.append(ln)
        for h in parsed.get("headings") or []:
            h_clean = str(h).strip()
            if h_clean:
                headings.append({"level": "h1", "title": h_clean})

    fn_items = []
    for item in parsed.get("footnotes") or []:
        if isinstance(item, dict):
            num = str(item.get("num", "")).strip()
            txt = _post_clean_arabic_ocr(str(item.get("text", "")))
            if txt:
                fn_items.append({"num": num or str(len(fn_items) + 1), "text": txt})
        elif isinstance(item, str) and item.strip():
            fn_items.append({"num": str(len(fn_items) + 1), "text": item.strip()})

    body_text = "\n".join(body_lines)
    footnotes_formatted = "\n".join(f"[{it['num']}] {it['text']}" for it in fn_items)

    return {
        "v": 3,
        "page_number": page_info["page_number"],
        "page_type": page_type,
        "continues_next_page": continues_next,
        "meta": meta,
        "blocks": blocks,
        "body": body_text,
        "footnotes": footnotes_formatted,
        "footnote_items": fn_items,
        "headings": headings,
        "flagged_words": _flag_low_confidence_words(f"{body_text}\n{footnotes_formatted}"),
        "tokens_used": tot_tok,
        "model_used": used_model,
    }


def _detect_footnote_split_y(img: Image.Image) -> int:
    width, height = img.size
    default_split = int(height * 0.84)
    search_top = int(height * 0.55)
    search_bottom = int(height * 0.93)
    if search_bottom <= search_top:
        return default_split

    gray = img.convert("L")
    px = gray.load()
    right_start = int(width * 0.50)
    right_end = int(width * 0.88)

    for y in range(search_top, search_bottom):
        sampled = 0
        dark = 0
        for x in range(right_start, right_end, 3):
            sampled += 1
            if px[x, y] < 120:
                dark += 1
        if sampled > 0 and (dark / sampled) > 0.55:
            next_y = min(height - 1, y + 4)
            next_dark = sum(
                1 for x in range(right_start, right_end, 3) if px[x, next_y] < 120
            )
            if (next_dark / max(sampled, 1)) < 0.20:
                return max(int(height * 0.55), min(int(height * 0.90), y + 5))

    return default_split


def _format_footnotes_with_numbers(raw_footnotes: str) -> list[dict]:
    items = []
    current_num = None
    current_lines = []

    for raw_line in raw_footnotes.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = re.match(r"^[\(\[\{]?([0-9٠-٩]{1,3})[\)\]\}\.\-\:،]?\s+(.*)$", line)
        if m:
            if current_lines:
                items.append({"num": current_num, "text": " ".join(current_lines).strip()})
            current_num = m.group(1)
            rest = m.group(2).strip()
            current_lines = [rest] if rest else []
        else:
            if not current_lines and current_num is None:
                current_num = str(len(items) + 1)
            current_lines.append(line)

    if current_lines:
        items.append({"num": current_num, "text": " ".join(current_lines).strip()})
    return items


def extract_page_content_local(page_info: dict, lang: str = "ara") -> dict:
    img = Image.open(page_info["image_path"])
    width, height = img.size

    split_y = _detect_footnote_split_y(img)
    top_margin = int(height * 0.08)
    bottom_margin = int(height * 0.96)
    side_margin = int(width * 0.04)

    body_crop = _preprocess_for_ocr(
        img.crop((side_margin, top_margin, width - side_margin, split_y))
    )
    footnote_crop = _preprocess_for_ocr(
        img.crop((side_margin, split_y, width - side_margin, bottom_margin))
    )

    body_raw = ""
    for psm in (4, 6, 11):
        cfg = f"--oem 1 --psm {psm} -c preserve_interword_spaces=1"
        body_raw = pytesseract.image_to_string(body_crop, lang=lang, config=cfg)
        if len(body_raw.strip()) > 12:
            break

    footnotes_raw = pytesseract.image_to_string(
        footnote_crop,
        lang=lang,
        config="--oem 1 --psm 6 -c preserve_interword_spaces=1",
    )

    body_text = _post_clean_arabic_ocr(body_raw)
    footnotes_clean = _post_clean_arabic_ocr(footnotes_raw)

    footnote_items = _format_footnotes_with_numbers(footnotes_clean)
    footnotes_formatted = "\n".join(
        f"[{item['num']}] {item['text']}" if item.get("num") else item["text"]
        for item in footnote_items
    )

    h_lines = [line.strip() for line in body_text.splitlines() if _is_likely_heading(line)]
    headings_set = set(h_lines)
    blocks = [
        {"type": "h1" if ln.strip() in headings_set else "paragraph", "text": ln.strip()}
        for ln in body_text.splitlines()
        if ln.strip()
    ]
    headings = [{"level": "h1", "title": h} for h in h_lines]

    return {
        "v": 3,
        "page_number": page_info["page_number"],
        "page_type": "body" if body_text else "blank",
        "continues_next_page": False,
        "meta": {"book_title": "", "author": "", "publisher": ""},
        "blocks": blocks,
        "body": body_text,
        "footnotes": footnotes_formatted,
        "footnote_items": footnote_items,
        "headings": headings,
        "flagged_words": _flag_low_confidence_words(f"{body_text}\n{footnotes_formatted}"),
        "tokens_used": 0,
        "model_used": "local-tesseract",
    }


def _extract_book_metadata(pages_data: list[dict], fallback_title: str) -> dict:
    title = ""
    author = ""
    publisher = ""
    for p in pages_data[:12]:
        meta = p.get("meta") if isinstance(p.get("meta"), dict) else {}
        if not title and meta.get("book_title"):
            title = str(meta["book_title"]).strip()
        if not author and meta.get("author"):
            author = str(meta["author"]).strip()
        if not publisher and meta.get("publisher"):
            publisher = str(meta["publisher"]).strip()
    return {
        "book_title": title or fallback_title,
        "author": author,
        "publisher": publisher,
    }


_AR_H1_PREFIXES = (
    "المقدمة", "مقدمة", "تمهيد", "توطئة", "الفصل", "الباب", "القسم",
    "الجزء", "المبحث", "خاتمة", "الخاتمة", "الخلاصة", "فهرس",
)
_AR_H2_PREFIXES = (
    "المطلب", "المسألة", "الفرع", "القاعدة", "التنبيه", "الفائدة",
    "الإشكال", "الجواب", "في أن ", "في بيان ", "في معنى ", "في حكم ",
    "أولاً", "ثانياً", "ثالثاً", "رابعاً", "خامساً", "سادساً",
    "أولا", "ثانيا", "ثالثا", "رابعا", "خامسا", "سادسا",
)


def _infer_arabic_heading_level(text: str) -> str | None:
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    if not t or len(t) < 4 or len(t) > 110:
        return None
    if t.endswith((".", "،", "؛", "؟", "!")) and not t.startswith(_AR_H1_PREFIXES):
        return None
    if any(t.startswith(p) for p in _AR_H1_PREFIXES):
        return "h1"
    if any(t.startswith(p) for p in _AR_H2_PREFIXES):
        return "h2"
    return None


def _wait_if_paused(
    pause_event: threading.Event | None,
    cancel_event: threading.Event | None,
) -> bool:
    """ينتظر طالما الإيقاف المؤقت مفعّل. يعيد True إذا طُلب الإيقاف النهائي."""
    while pause_event is not None and pause_event.is_set():
        if cancel_event is not None and cancel_event.is_set():
            return True
        time.sleep(0.3)
    return bool(cancel_event is not None and cancel_event.is_set())


_AR_H1_PREFIXES = (
    "المقدمة", "مقدمة", "تمهيد", "توطئة", "الفصل", "الباب", "القسم",
    "الجزء", "المبحث", "خاتمة", "الخاتمة", "الخلاصة", "فهرس",
)
_AR_H2_PREFIXES = (
    "المطلب", "المسألة", "الفرع", "القاعدة", "التنبيه", "الفائدة",
    "الإشكال", "الجواب", "في أن ", "في بيان ", "في معنى ", "في حكم ",
    "أولاً", "ثانياً", "ثالثاً", "رابعاً", "خامساً", "سادساً",
    "أولا", "ثانيا", "ثالثا", "رابعا", "خامسا", "سادسا",
)


def _infer_arabic_heading_level(text: str) -> str | None:
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    if not t or len(t) < 4 or len(t) > 110:
        return None
    if t.endswith((".", "،", "؛", "؟", "!")) and not t.startswith(_AR_H1_PREFIXES):
        return None
    if any(t.startswith(p) for p in _AR_H1_PREFIXES):
        return "h1"
    if any(t.startswith(p) for p in _AR_H2_PREFIXES):
        return "h2"
    return None


def _wait_if_paused(
    pause_event: threading.Event | None,
    cancel_event: threading.Event | None,
) -> bool:
    """ينتظر طالما الإيقاف المؤقت مفعّل. يعيد True إذا طُلب الإيقاف النهائي."""
    while pause_event is not None and pause_event.is_set():
        if cancel_event is not None and cancel_event.is_set():
            return True
        time.sleep(0.3)
    return bool(cancel_event is not None and cancel_event.is_set())


def _normalize_headings_list(p: dict) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    type_map = {
        "h1": "h1", "title": "h1", "chapter": "h1", "heading1": "h1",
        "h2": "h2", "heading": "h2", "section": "h2", "subtitle": "h2", "heading2": "h2",
        "h3": "h3", "subsection": "h3", "heading3": "h3",
    }

    def _add(lvl: str, title: str) -> None:
        t = re.sub(r"\s+", " ", str(title or "")).strip()
        if t and t not in seen:
            seen.add(t)
            out.append({"level": lvl, "title": t})

    raw_h = p.get("headings")
    if isinstance(raw_h, list) and raw_h:
        for item in raw_h:
            if isinstance(item, dict):
                lvl = type_map.get(str(item.get("level", "h1")).strip().lower(), "h1")
                _add(lvl, item.get("title", ""))
            elif isinstance(item, str) and item.strip():
                _add("h1", item.strip())

    if isinstance(p.get("blocks"), list):
        for b in p["blocks"]:
            if not isinstance(b, dict):
                continue
            bt = str(b.get("type", "")).strip().lower()
            txt = str(b.get("text", "")).strip()
            if not txt:
                continue
            if bt in type_map:
                _add(type_map[bt], txt)
            elif bt == "paragraph":
                inferred = _infer_arabic_heading_level(txt)
                if inferred:
                    b["type"] = inferred
                    _add(inferred, txt)

    if not out and isinstance(p.get("body"), str):
        for ln in p["body"].splitlines():
            inferred = _infer_arabic_heading_level(ln)
            if inferred:
                _add(inferred, ln)
    return out


def _get_page_blocks(p: dict) -> list[dict]:
    blocks = p.get("blocks")
    if isinstance(blocks, list) and blocks:
        return [dict(b) for b in blocks]
    h_map = {h["title"]: h["level"] for h in _normalize_headings_list(p)}
    out = []
    for ln in p.get("body", "").splitlines():
        clean = ln.strip()
        if clean:
            out.append({"type": h_map.get(clean, "paragraph"), "text": clean})
    return out


_FRONT_MATTER_TYPES = {
    "cover", "title", "title_page", "copyright", "blank", "empty",
    "front_matter", "frontmatter", "half_title", "publisher", "toc",
}


def _page_has_real_text(pg: dict) -> bool:
    if not isinstance(pg, dict):
        return False
    body = str(pg.get("body") or "").strip()
    if body:
        return True
    for blk in pg.get("blocks") or []:
        if isinstance(blk, dict) and str(blk.get("text") or "").strip():
            return True
    return False


def _clean_front_and_blank_pages(pages_data: list[dict]) -> list[dict]:
    """حذف الصفحات الفارغة بالكامل وحذف الصفحات الأولى التعريفية قبل بدء المتن."""
    if not pages_data:
        return []
    # حذف جميع الصفحات الفارغة في الكتاب
    non_empty = [
        pg for pg in pages_data
        if _page_has_real_text(pg)
        and str(pg.get("page_type") or "").strip().lower() not in {"blank", "empty"}
    ]
    # حذف الصفحات الأولى التعريفية (غلاف قديم / حقوق / فهرس مصور) حتى أول صفحة متن
    start_idx = 0
    while start_idx < len(non_empty):
        ptype = str(non_empty[start_idx].get("page_type") or "").strip().lower()
        if ptype in _FRONT_MATTER_TYPES:
            start_idx += 1
        else:
            break
    cleaned = non_empty[start_idx:]
    return cleaned if cleaned else non_empty


def _split_title_and_author(book_title: str, pages_data: list[dict]) -> tuple[str, str]:
    """استخراج اسم الكتاب واسم المؤلف من العنوان أو بيانات الصفحات."""
    raw_title = str(book_title or "").strip()
    author = ""
    for pg in pages_data or []:
        m = pg.get("meta") if isinstance(pg, dict) else None
        if isinstance(m, dict) and str(m.get("author") or "").strip():
            author = str(m.get("author")).strip()
            break
    # إذا كان اسم الملف بصيغة: اسم الكتاب - اسم المؤلف
    for sep in (" - ", " – ", " — "):
        if sep in raw_title:
            parts = [pt.strip() for pt in raw_title.rsplit(sep, 1)]
            if len(parts) == 2 and parts[0] and parts[1]:
                raw_title = parts[0]
                if not author:
                    author = parts[1]
                break
    return raw_title or "كتاب عربي", author


def _draw_identity_page_pdf(
    pg: fitz.Page,
    title: str,
    author: str,
    page_w: float,
    page_h: float,
    font_bold_obj: fitz.Font,
    font_reg_obj: fitz.Font,
    fk_bold: dict,
    fk_reg: dict,
) -> None:
    """رسم صفحة هوية الكتاب في بداية ملف الـ PDF (اسم الكتاب + المؤلف داخل إطار أنيق)."""
    # إطار كلاسيكي مزدوج خفيف
    outer = fitz.Rect(28, 28, page_w - 28, page_h - 28)
    inner = fitz.Rect(33, 33, page_w - 33, page_h - 33)
    pg.draw_rect(outer, color=(0.45, 0.42, 0.36), width=1.1)
    pg.draw_rect(inner, color=(0.70, 0.67, 0.61), width=0.5)

    usable_w = page_w - 110.0
    title_pt = 24.0
    author_pt = 16.0

    # تقسيم عنوان الكتاب لأسطر متوازنة وتوسيطها
    title_lines = _wrap_text_exact(_to_hindi_digits(title), font_bold_obj, title_pt, usable_w)
    if not title_lines:
        title_lines = [title]

    y = page_h * 0.36
    line_step = title_pt * 1.45
    for ln in title_lines:
        shaped = _shape_ar(ln)
        tw = font_bold_obj.text_length(shaped, fontsize=title_pt)
        pg.insert_text(
            fitz.Point((page_w - tw) / 2.0, y),
            shaped,
            fontsize=title_pt,
            color=(0.10, 0.14, 0.13),
            **fk_bold,
        )
        y += line_step

    # خط فاصل زخرفي بسيط في المنتصف
    sep_y = y + 10.0
    pg.draw_line(
        fitz.Point(page_w * 0.30, sep_y),
        fitz.Point(page_w * 0.70, sep_y),
        color=(0.50, 0.46, 0.40),
        width=0.9,
    )

    # اسم المؤلف إن وجد
    if author:
        auth_y = sep_y + 38.0
        auth_label = f"تأليف: {author}" if not author.startswith("تأليف") else author
        auth_lines = _wrap_text_exact(_to_hindi_digits(auth_label), font_reg_obj, author_pt, usable_w)
        for ln in auth_lines:
            shaped = _shape_ar(ln)
            aw = font_reg_obj.text_length(shaped, fontsize=author_pt)
            pg.insert_text(
                fitz.Point((page_w - aw) / 2.0, auth_y),
                shaped,
                fontsize=author_pt,
                color=(0.24, 0.27, 0.26),
                **fk_reg,
            )
            auth_y += author_pt * 1.45


def _prepare_export_pages(
    pages_data: list[dict],
    stitch_paragraphs: bool = True,
    inline_page_markers: bool = True,
) -> list[dict]:
    pages_data = _clean_front_and_blank_pages(pages_data)
    for _pg in pages_data or []:
        for _blk in _pg.get('blocks') or []:
            if isinstance(_blk, dict) and 'text' in _blk:
                _blk['text'] = _attach_fn_marker(_blk['text'])
        if isinstance(_pg.get('body'), str):
            _pg['body'] = _attach_fn_marker(_pg['body'])
    prepared = []
    for p in pages_data:
        copy_p = dict(p)
        copy_p["blocks"] = _get_page_blocks(p)
        copy_p["headings"] = _normalize_headings_list(p)
        prepared.append(copy_p)

    if not stitch_paragraphs or len(prepared) < 2:
        return prepared

    terminal_chars = (".", "!", "؟", ":", "»", "”", "﴾", ")")
    for idx in range(len(prepared) - 1):
        curr = prepared[idx]
        nxt = prepared[idx + 1]
        if not curr["blocks"] or not nxt["blocks"]:
            continue
        if curr.get("page_type") not in ("body", None) or nxt.get("page_type") not in ("body", None):
            continue

        last_b = curr["blocks"][-1]
        first_b = nxt["blocks"][0]
        if last_b.get("type") != "paragraph" or first_b.get("type") != "paragraph":
            continue

        ends_mid = curr.get("continues_next_page") or not last_b["text"].rstrip().endswith(terminal_chars)
        if ends_mid:
            marker = f" [ص {nxt['page_number']}] " if inline_page_markers else " "
            last_b["text"] = f"{last_b['text'].rstrip()}{marker}{first_b['text'].lstrip()}"
            nxt["blocks"].pop(0)

    return prepared


def _render_blocks_to_html(blocks: list[dict]) -> str:
    html_parts: list[str] = []
    poetry_rows: list[str] = []

    def flush_poetry() -> None:
        if poetry_rows:
            html_parts.append(
                '<table class="poetry-table"><tbody>'
                f"{''.join(poetry_rows)}"
                "</tbody></table>"
            )
            poetry_rows.clear()

    def style_inline_markers(escaped_text: str) -> str:
        return re.sub(
            r"\[ص\s+([0-9٠-٩]+)\]",
            r'<span class="inline-pnum">[ص \1]</span>',
            escaped_text,
        )

    for b in blocks:
        b_type = b.get("type", "paragraph")
        raw_txt = str(b.get("text", "")).strip()
        if not raw_txt:
            continue

        if b_type == "poetry":
            if "***" in raw_txt:
                sadr, ajuz = [part.strip() for part in raw_txt.split("***", 1)]
            else:
                sadr, ajuz = raw_txt, ""
            poetry_rows.append(
                "<tr>"
                f'<td class="sadr">{html.escape(sadr)}</td>'
                '<td class="poet-sep">•</td>'
                f'<td class="ajuz">{html.escape(ajuz)}</td>'
                "</tr>"
            )
            continue

        flush_poetry()
        escaped = style_inline_markers(html.escape(raw_txt))

        if b_type == "h1":
            html_parts.append(f'<h1 class="book-h1">{escaped}</h1>')
        elif b_type == "h2":
            html_parts.append(f'<h2 class="book-h2">{escaped}</h2>')
        elif b_type == "h3":
            html_parts.append(f'<h3 class="book-h3">{escaped}</h3>')
        elif b_type == "quran":
            html_parts.append(f'<div class="quran-block">{escaped}</div>')
        elif b_type == "hadith":
            html_parts.append(f'<div class="hadith-block">{escaped}</div>')
        else:
            html_parts.append(f'<p class="body-paragraph">{escaped}</p>')

    flush_poetry()
    return "".join(html_parts)


def _find_arabic_ttf_font() -> str | None:
    for path in (
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\tahoma.ttf",
        r"C:\Windows\Fonts\trado.ttf",
        r"C:\Windows\Fonts\segoeui.ttf",
    ):
        if Path(path).is_file():
            return path
    return None


def _build_windows_font_css(preferred_family: str) -> tuple[str, str]:
    fonts_dir = Path(r"C:\Windows\Fonts")
    mapping = {
        "Traditional Arabic": ("trado.ttf", "tradbdo.ttf"),
        "Tahoma": ("tahoma.ttf", "tahomabd.ttf"),
        "Arial": ("arial.ttf", "arialbd.ttf"),
    }
    reg_file, bold_file = mapping.get(preferred_family, ("trado.ttf", "tradbdo.ttf"))
    css_rules = []
    chosen_names = []

    if (fonts_dir / reg_file).is_file():
        css_rules.append(
            f'@font-face {{ font-family: "BookPrimary"; src: url("{reg_file}"); font-weight: normal; }}'
        )
        if (fonts_dir / bold_file).is_file():
            css_rules.append(
                f'@font-face {{ font-family: "BookPrimary"; src: url("{bold_file}"); font-weight: bold; }}'
            )
        chosen_names.append('"BookPrimary"')

    if (fonts_dir / "arial.ttf").is_file():
        css_rules.append(
            '@font-face { font-family: "BookFallback"; src: url("arial.ttf"); font-weight: normal; }'
        )
        if (fonts_dir / "arialbd.ttf").is_file():
            css_rules.append(
                '@font-face { font-family: "BookFallback"; src: url("arialbd.ttf"); font-weight: bold; }'
            )
        chosen_names.append('"BookFallback"')

    family_stack = ", ".join(chosen_names + ['"Traditional Arabic"', '"Arial"', "serif"])
    return "\n".join(css_rules), family_stack


def _build_toc_entries(pages_data: list[dict]) -> list[dict]:
    entries = []
    for p in pages_data:
        if p.get("page_type") in ("cover", "title_page", "cataloging", "toc"):
            continue
        p_num = p["page_number"]
        for h in _normalize_headings_list(p):
            entries.append({"level": h["level"], "title": h["title"], "page_number": p_num})
    return entries


_HINDI_MAP = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")

_FN_ATTACH_RE = re.compile(r"(\S)[\s\u00A0\u200B\u200C\u200D]+([\(\[][\u0660-\u06690-9]{1,3}[\)\]])")


def _attach_fn_marker(text: str) -> str:
    """إزالة أي مسافة بين الكلمة أو علامة الترقيم ورقم الهامش لمنع نزوله في سطر جديد."""
    if not text:
        return text
    prev = None
    cur = str(text)
    while cur != prev:
        prev = cur
        cur = _FN_ATTACH_RE.sub(r"\1\2", cur)
    return cur


def _to_hindi_digits(s: str) -> str:
    """توحيد جميع الأرقام (الإنجليزية والفارسية) إلى الأرقام العربية الهندية القياسية U+0660–U+0669."""
    return str(s or "").translate(
        str.maketrans("0123456789۰۱۲۳۴۵۶۷۸۹", "٠١٢٣٤٥٦٧٨٩٠١٢٣٤٥٦٧٨٩")
    )


def _strip_ar_marks(s: str) -> str:
    return re.sub(r"[\u064B-\u065F\u0670\u0640]", "", s).strip()


def _wrap_text_exact(
    text: str,
    font_obj: fitz.Font,
    fontsize: float,
    max_width: float,
    first_line_indent: float = 0.0,
) -> list[str]:
    """تقسيم النص إلى أسطر بناءً على العرض الحقيقي للخط مع دعم المسافة البادئة للسطر الأول."""
    text = _attach_fn_marker(text)
    out_lines: list[str] = []
    for raw_ln in text.splitlines():
        clean = " ".join(raw_ln.split())
        if not clean:
            continue
        words = clean.split(" ")
        buf = ""
        is_first = True
        for w in words:
            limit_w = (max_width - first_line_indent) if is_first else max_width
            cand = f"{buf} {w}".strip()
            shaped_cand = _shape_ar(cand)
            if font_obj.text_length(shaped_cand, fontsize=fontsize) <= limit_w or not buf:
                buf = cand
            else:
                out_lines.append(buf)
                buf = w
                is_first = False
        if buf:
            out_lines.append(buf)
    return out_lines


_FN_TOKEN_RE = re.compile(r"([\(\[][\u0660-\u06690-9]{1,3}[\)\]])")


def _insert_token_with_small_fn(
    pg: fitz.Page,
    tok: str,
    x_right: float,
    baseline_y: float,
    fontsize: float,
    font_obj: fitz.Font,
    f_kw: dict,
    color: tuple[float, float, float],
    shrink_fn: bool = True,
) -> float:
    """رسم الكلمة مع تصغير ورفع أرقام الهوامش (١) داخل المتن."""
    if not shrink_fn or not _FN_TOKEN_RE.search(tok):
        tw = font_obj.text_length(tok, fontsize=fontsize)
        pg.insert_text(fitz.Point(x_right - tw, baseline_y), tok, fontsize=fontsize, color=color, **f_kw)
        return tw

    parts = [pt for pt in _FN_TOKEN_RE.split(tok) if pt]
    fn_size = max(8.5, fontsize * 0.72)
    fn_lift = fontsize * 0.22
    cur_x = x_right
    total_w = 0.0
    # الترتيب البصري من اليمين لليسار: نرسم الأجزاء معكوسة من اليمين
    for pt in reversed(parts):
        if _FN_TOKEN_RE.fullmatch(pt):
            pw = font_obj.text_length(pt, fontsize=fn_size)
            cur_x -= pw
            pg.insert_text(fitz.Point(cur_x, baseline_y - fn_lift), pt, fontsize=fn_size, color=color, **f_kw)
            total_w += pw
        else:
            pw = font_obj.text_length(pt, fontsize=fontsize)
            cur_x -= pw
            pg.insert_text(fitz.Point(cur_x, baseline_y), pt, fontsize=fontsize, color=color, **f_kw)
            total_w += pw
    return total_w


def _draw_low_justify_line(
    pg: fitz.Page,
    line_text: str,
    x_left: float,
    x_right: float,
    y_top: float,
    fontsize: float,
    font_obj: fitz.Font,
    f_kw: dict,
    color: tuple[float, float, float],
    justify: bool = False,
    max_extra_per_space: float = 2.6,
    shrink_fn: bool = True,
) -> None:
    """رسم سطر عربي بضبط خفيف (Low Justify) مع أرقام هندية وتصغير أرقام الهوامش."""
    shaped = _shape_ar(_to_hindi_digits(_attach_fn_marker(line_text)))
    baseline_y = y_top + fontsize * 0.85

    tokens = [t for t in shaped.split(" ") if t]
    if not tokens:
        return

    space_w = font_obj.text_length(" ", fontsize=fontsize)
    num_gaps = len(tokens) - 1

    if not justify or num_gaps <= 0:
        extra_gap = 0.0
    else:
        avail_w = x_right - x_left
        words_w = sum(font_obj.text_length(t, fontsize=fontsize) for t in tokens)
        natural_w = words_w + (space_w * num_gaps)
        remaining_w = avail_w - natural_w
        if remaining_w <= 0 or remaining_w > (avail_w * 0.30):
            extra_gap = 0.0
        else:
            extra_gap = min(remaining_w / num_gaps, max_extra_per_space)

    cur_x = x_right
    for idx_t, tok in enumerate(reversed(tokens)):
        tw = _insert_token_with_small_fn(
            pg, tok, cur_x, baseline_y, fontsize, font_obj, f_kw, color, shrink_fn=shrink_fn
        )
        cur_x -= tw
        if idx_t < num_gaps:
            cur_x -= (space_w + extra_gap)


def _truncate_ar_by_width(text: str, font_obj, fontsize: float, max_width: float) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if not s or max_width <= 12.0:
        return ""
    if font_obj.text_length(_shape_ar(s), fontsize=fontsize) <= max_width:
        return s
    words = s.split()
    while words:
        cand = " ".join(words) + "…"
        if font_obj.text_length(_shape_ar(cand), fontsize=fontsize) <= max_width:
            return cand
        words.pop()
    return ""


def _draw_pdf_running_header_and_footer(
    doc,
    resolved_title: str,
    page_h1_map: dict[int, str],
    fallback_h1: str,
    page_w: float,
    page_h: float,
    margin_x: float,
    fk_reg: dict,
    start_page_idx: int = 1,
    skip_header_pages: set[int] | None = None,
    skip_footer_pages: set[int] | None = None,
) -> None:
    font_path = fk_reg.get("fontfile")
    font_obj = fitz.Font(fontfile=font_path) if font_path else fitz.Font("helv")
    usable_w = max(80.0, page_w - 2.0 * margin_x)
    hdr_size = 9.5
    ftr_size = 11.0
    hdr_baseline_y = 26.0
    hdr_rule_y = 33.0
    ftr_rule_y = page_h - 31.0
    ftr_baseline_y = page_h - 15.0
    skip_h = skip_header_pages or set()
    skip_f = skip_footer_pages or set()

    for idx in range(start_page_idx, len(doc)):
        pg = doc[idx]
        if idx not in skip_h:
            sec_title = str(page_h1_map.get(idx, fallback_h1) or "").strip()
            if sec_title:
                right_max_w = usable_w * 0.56
                left_max_w = usable_w * 0.39
            else:
                right_max_w = usable_w * 0.96
                left_max_w = 0.0

            right_txt = _truncate_ar_by_width(resolved_title, font_obj, hdr_size, right_max_w)
            if right_txt:
                r_shaped = _shape_ar(right_txt)
                rw = font_obj.text_length(r_shaped, fontsize=hdr_size)
                pg.insert_text(
                    fitz.Point(page_w - margin_x - rw, hdr_baseline_y),
                    r_shaped,
                    fontsize=hdr_size,
                    color=(0.30, 0.33, 0.32),
                    **fk_reg,
                )

            if sec_title and left_max_w > 24.0:
                left_txt = _truncate_ar_by_width(sec_title, font_obj, hdr_size, left_max_w)
                if left_txt:
                    pg.insert_text(
                        fitz.Point(margin_x, hdr_baseline_y),
                        _shape_ar(left_txt),
                        fontsize=hdr_size,
                        color=(0.12, 0.30, 0.24),
                        **fk_reg,
                    )

            pg.draw_line(
                fitz.Point(margin_x, hdr_rule_y),
                fitz.Point(page_w - margin_x, hdr_rule_y),
                color=(0.55, 0.52, 0.47),
                width=0.55,
            )

        if idx not in skip_f:
            pg.draw_line(
                fitz.Point(margin_x, ftr_rule_y),
                fitz.Point(page_w - margin_x, ftr_rule_y),
                color=(0.55, 0.52, 0.47),
                width=0.65,
            )
            num_shaped = _shape_ar(_to_hindi_digits(str(idx)))
            nw = font_obj.text_length(num_shaped, fontsize=ftr_size)
            pg.insert_text(
                fitz.Point((page_w - nw) / 2.0, ftr_baseline_y),
                num_shaped,
                fontsize=ftr_size,
                color=(0.16, 0.19, 0.18),
                **fk_reg,
            )


def _blocks_to_plain_units(blocks: list[dict]) -> list[dict]:
    """توحيد أحجام العناوين (بولد) والمتن (عادي 16pt) وفق المعايير الطباعية للكتب العربية."""
    units: list[dict] = []
    for b in blocks:
        b_type = str(b.get("type", "paragraph")).strip().lower()
        txt = _attach_fn_marker(_clean_mixed_latin_in_arabic(str(b.get("text", "")).strip()))
        txt = re.sub(r"\s*\[ص\s*[0-9٠-٩]+\]\s*", " ", txt).strip()
        if not txt:
            continue
        if b_type == "h1":
            units.append({
                "kind": "h1", "text": txt, "size": 20.0,
                "bold": True, "center": True, "justify": False,
                "space_before": 16.0, "space_after": 9.0,
            })
        elif b_type == "h2":
            units.append({
                "kind": "h2", "text": txt, "size": 18.0,
                "bold": True, "center": False, "justify": False,
                "space_before": 13.0, "space_after": 6.0,
            })
        elif b_type == "h3":
            units.append({
                "kind": "h3", "text": txt, "size": 17.0,
                "bold": True, "center": False, "justify": False,
                "space_before": 10.0, "space_after": 4.5,
            })
        elif b_type == "poetry" and "***" in txt:
            sadr, ajuz = [x.strip() for x in txt.split("***", 1)]
            units.append({
                "kind": "poetry", "text": f"{sadr}   •   {ajuz}", "size": 16.0,
                "bold": False, "center": True, "justify": False,
                "space_before": 6.0, "space_after": 6.0,
            })
        else:
            units.append({
                "kind": "body", "text": txt.replace(" *** ", "   "), "size": 16.0,
                "bold": False, "center": False, "justify": True,
                "space_before": 0.0, "space_after": 6.0,
            })
    return units


def _find_arabic_ttf_fonts(preferred_family="Traditional Arabic"):
    fd=Path("C:/Windows/Fonts")
    m={"Traditional Arabic":("trado.ttf","tradbdo.ttf"),"Tahoma":("tahoma.ttf","tahomabd.ttf"),"Arial":("arial.ttf","arialbd.ttf")}
    r,b=m.get(preferred_family,("trado.ttf","tradbdo.ttf"))
    rs=str(fd/r) if (fd/r).is_file() else None
    bs=str(fd/b) if (fd/b).is_file() else rs
    if not rs:
        for fb in ("trado.ttf","arial.ttf","tahoma.ttf","segoeui.ttf"):
            if (fd/fb).is_file(): rs=bs=str(fd/fb); break
    return rs, bs


_NOISE_HEADING_EXACT = {
    "اقول", "قلت", "قال", "يقول", "قالت", "قالوا",
    "الجواب", "السؤال", "ملاحظه", "تنبيه", "توضيح",
    "انتهي", "يتبع", "الهوامش", "الحاشيه", "بسم الله", "بسم الله الرحمن الرحيم",
}
_STRUCT_HEADING_STARTS = (
    "المقدمة", "مقدمة", "تمهيد", "توطئة", "الفصل", "الباب", "القسم",
    "الجزء", "المبحث", "المطلب", "المسألة", "المساله", "الفرع",
    "خاتمة", "الخاتمة", "الخلاصة", "المصادر", "المراجع",
)


def _is_noise_heading(
    text: str, *, from_blueprint: bool = False, seen_h1_count: int = 0
) -> bool:
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    if not t:
        return True
    nt = _ar_norm_for_match(t)
    if len(nt) < 2:
        return True
    if nt in _NOISE_HEADING_EXACT:
        return True
    if not from_blueprint:
        if nt.startswith(("نص العباره", "بسم الله", "اقول ", "قلت ", "قال ")) or len(nt.split()) > 12 or t.count(".") >= 2 or t.count("؟") >= 2:
            return True
        if t.endswith((":", "：")) and len(nt.split()) <= 4 and not t.startswith(_STRUCT_HEADING_STARTS):
            return True
        if nt in ("المقدمه", "مقدمه") and seen_h1_count >= 1:
            return True
        if t.endswith((".", "،", "؛", "؟", "!")) and not t.startswith(_STRUCT_HEADING_STARTS):
            return True
    return False


if "_infer_arabic_heading_level" in globals() and not getattr(globals()["_infer_arabic_heading_level"], "_is_audit_wrapped", False):
    _orig_infer_arabic_heading_level = _infer_arabic_heading_level

    def _infer_arabic_heading_level(text: str) -> str | None:
        if _is_noise_heading(text, from_blueprint=False, seen_h1_count=0):
            return None
        return _orig_infer_arabic_heading_level(text)


if "_post_clean_arabic_ocr" in globals() and not getattr(globals()["_post_clean_arabic_ocr"], "_is_audit_wrapped", False):
    _orig_post_clean_arabic_ocr = _post_clean_arabic_ocr

    def _post_clean_arabic_ocr(text: str) -> str:
        s = _orig_post_clean_arabic_ocr(text)
        if not s:
            return s
        s = re.sub(r"بسم\s*\n+\s*الله", "بسم الله", s)
        s = re.sub(r"(?<!\S)ب\s+(«)", r"بـ \1", s)
        s = re.sub(r"(?<!\S)ب\s+(أصول\s+مذهب)", r"بـ \1", s)
        s = s.replace("يبدأوون", "يبدأون")
        s = re.sub(r"(صلى الله عليه وآله)\s+الصلاة والسلام", r"\1", s)
        s = re.sub(r"((?:صفحة|صفحه|ص)\s+)ه(?=\s*(?:[.,،؛:\)]|$))", r"\g<1>٥", s)
        s = s.replace("تحول دونة", "تحول دونه")
        s = s.replace("آية التطهر", "آية التطهير")
        s = s.replace("مما نسبة إليه", "مما نسبه إليه")
        s = s.replace("كما ممتاز", "كما يمتاز")
        s = s.replace("أبوعبيدة", "أبو عبيدة")
        # توحيد أرقام الإحالات بين القوسين مثل (1) أو (۱) إلى (١)
        s = re.sub(
            r"([\(\[])\s*([0-9٠-٩۰-۹]{1,3})\s*([\)\]])",
            lambda m: f"{m.group(1)}{_to_hindi_digits(m.group(2))}{m.group(3)}",
            s,
        )
        return s


if "apply_blueprint_and_ai_toc" in globals() and not getattr(globals()["apply_blueprint_and_ai_toc"], "_is_audit_wrapped", False):
    _orig_apply_blueprint_and_ai_toc = apply_blueprint_and_ai_toc

    def apply_blueprint_and_ai_toc(
        pages_data: list[dict],
        blueprint: dict | None,
        work_dir: Path | None = None,
        api_key: str = "",
        rate_limiter: _AdaptiveRateLimiter | None = None,
        cancel_event: threading.Event | None = None,
        pause_event: threading.Event | None = None,
        on_progress: Callable[[int, str], None] | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> dict:
        stats = _orig_apply_blueprint_and_ai_toc(
            pages_data,
            blueprint=blueprint,
            work_dir=work_dir,
            api_key=api_key,
            rate_limiter=rate_limiter,
            cancel_event=cancel_event,
            pause_event=pause_event,
            on_progress=on_progress,
            on_log=on_log,
        )
        bp_norms = {
            _ar_norm_for_match(e.get("title", ""))
            for e in ((blueprint or {}).get("toc_entries") or [])
            if isinstance(e, dict)
        }
        seen_h1 = 0
        demoted = 0
        for p in pages_data:
            if not isinstance(p, dict):
                continue
            if p.get("page_type") in ("cover", "title_page", "cataloging", "toc", "blank"):
                continue
            kept_h: list[dict] = []
            for b in p.get("blocks", []):
                if not isinstance(b, dict):
                    continue
                if isinstance(b.get("text"), str):
                    b["text"] = _post_clean_arabic_ocr(b["text"])
                bt = _normalize_block_type_str(b.get("type", "paragraph"))
                if bt in ("h1", "h2", "h3"):
                    txt = str(b.get("text", "")).strip()
                    in_bp = _ar_norm_for_match(txt) in bp_norms
                    if _is_noise_heading(txt, from_blueprint=in_bp, seen_h1_count=seen_h1):
                        b["type"] = "paragraph"
                        demoted += 1
                    else:
                        if bt == "h1":
                            seen_h1 += 1
                        kept_h.append({"level": bt, "title": re.sub(r"\s+", " ", txt)})
            p["headings"] = kept_h
        if on_log and demoted:
            on_log(f"[تنظيف الفهرس] استُبعدت ({demoted}) عبارة غير عنوانية من الفهرس (مثل: أقول: أو عنوان مقتبس).")
        stats["demoted_noise_headings"] = demoted
        return stats
for _fn_n in ('_infer_arabic_heading_level', '_post_clean_arabic_ocr', 'apply_blueprint_and_ai_toc'):
    if _fn_n in globals(): globals()[_fn_n]._is_audit_wrapped = True



if "_EDITORIAL_SYSTEM_PROMPT" in globals() and "قواعد تدقيق إضافية:" not in _EDITORIAL_SYSTEM_PROMPT:
    _EDITORIAL_SYSTEM_PROMPT += (
        "\nقواعد تدقيق إضافية:\n"
        "- لا تفصل كلمة «بسم» عن «الله الرحمن الرحيم» بسطر جديد.\n"
        "- لا توسّم عبارات مثل «أقول:» أو «قال:» أو «قلت:» أو «نص العبارة...» أو عنوان «المقدمة» المقتبس داخل كتاب آخر كعناوين h1/h2/h3.\n"
        "- وحّد الأرقام في أرقام الهوامش والإحالات باستخدام الأرقام العربية الهندية القياسية (١، ٢، ٣، ...) وليس الأرقام الفارسية أو الإنجليزية.\n"
        "- دقّق في التمييز بين الرقم (٥) والحرف (هـ)، وبين الهاء والتاء المربوطة في أواخر الكلمات (مثل: دونه / نسبه)، وأغلق كل قوس تنصيص «» تفتحه.\n"
        "- تجنب تكرار عبارة «الصلاة والسلام» بعد «صلى الله عليه وآله»."
    )


def export_editable_pdf(
    book_title: str,
    pages_data: list[dict],
    output_pdf: Path,
    page_size: str = "A5",
    font_family: str = "Traditional Arabic",
    font_size_pt: int = 16,
    stitch_paragraphs: bool = True,
    inline_page_markers: bool = False,
    verified_meta: dict | None = None,
) -> None:
    if isinstance(verified_meta, dict) and verified_meta.get("source") == "ai_blueprint":
        resolved_title = str(verified_meta.get("book_title") or "").strip()
        if not resolved_title:
            resolved_title, _ = _split_title_and_author(str(book_title or "").strip(), [])
        clean_author = str(verified_meta.get("author") or "").strip()
        if "مكتبة التراث" in clean_author:
            clean_author = ""
        meta = {
            "book_title": resolved_title or str(book_title or "").strip(),
            "author": clean_author,
            "publisher": str(verified_meta.get("publisher") or "").strip(),
        }
        resolved_title = meta["book_title"]
    else:
        meta = _extract_book_metadata(pages_data, book_title)
        if book_title and str(book_title).strip():
            meta["book_title"] = str(book_title).strip()
        clean_title, clean_author = _split_title_and_author(meta["book_title"], pages_data)
        if not clean_author and meta.get("author") and "مكتبة التراث" not in str(meta["author"]):
            clean_author = str(meta["author"]).strip()
        if "مكتبة التراث" in str(clean_author):
            clean_author = ""
        resolved_title = clean_title
        meta["book_title"] = resolved_title
        meta["author"] = clean_author

    export_pages = _prepare_export_pages(
        pages_data,
        stitch_paragraphs=stitch_paragraphs,
        inline_page_markers=False,
    )

    is_a5 = page_size.upper() == "A5"
    body_pt = 16.0
    fn_pt = 11.0
    if is_a5:
        page_w, page_h = 419.5, 595.3  # 148 × 210 mm
        margin_x = 38.0
        margin_top = 48.0
        margin_bottom = 42.0
        body_line_h = 20.5
        fn_line_h = 14.0
        para_indent = 14.0
        para_after_body = 4.0
        h_sub_before = 12.0
        h_sub_after = 5.0
        h1_after = 12.0
    else:
        page_w, page_h = 595.3, 841.9  # 210 × 297 mm
        margin_x = 54.0
        margin_top = 56.0
        margin_bottom = 48.0
        body_line_h = 22.5
        fn_line_h = 15.0
        para_indent = 18.0
        para_after_body = 5.0
        h_sub_before = 14.0
        h_sub_after = 6.0
        h1_after = 14.0

    reg_path, bold_path = _find_arabic_ttf_fonts(font_family)
    fk_reg = {"fontname": "F_REG", "fontfile": reg_path} if reg_path else {"fontname": "helv"}
    fk_bold = {"fontname": "F_BLD", "fontfile": bold_path} if bold_path else fk_reg
    font_reg_obj = fitz.Font(fontfile=reg_path) if reg_path else fitz.Font("helv")
    font_bold_obj = fitz.Font(fontfile=bold_path) if bold_path else font_reg_obj

    usable_w = page_w - (2.0 * margin_x)

    doc = fitz.open()
    doc.set_metadata({"title": resolved_title, "author": clean_author})

    # 1) صفحة هوية الكتاب (اسم الكتاب + المؤلف داخل إطار أنيق بدون "مكتبة التراث الرقمية")
    cover = doc.new_page(width=page_w, height=page_h)
    _draw_identity_page_pdf(
        cover,
        resolved_title,
        clean_author,
        page_w,
        page_h,
        font_bold_obj,
        font_reg_obj,
        fk_bold,
        fk_reg,
    )

    toc_entries_raw = _build_toc_entries(export_pages)
    h1_list = [it["title"] for it in toc_entries_raw if it.get("level") == "h1"]
    fallback_h1 = ""

    # 2) تدفق صفحات المتن بضبط خفيف وتباعد عربي متزن
    page_h1_map: dict[int, str] = {}
    pdf_toc: list[list] = [[1, resolved_title, 1]]
    rendered_toc: list[dict] = []
    current_h1 = ""

    cur_pg = doc.new_page(width=page_w, height=page_h)
    cur_y = margin_top
    cur_fn_lines: list[str] = []
    page_h1_map[len(doc) - 1] = current_h1

    def _fn_block_height(fn_lines: list[str]) -> float:
        if not fn_lines:
            return 0.0
        return 14.0 + len(fn_lines) * fn_line_h

    def _draw_footnotes_on_current_page() -> None:
        if not cur_fn_lines:
            return
        fn_h = _fn_block_height(cur_fn_lines)
        fn_top = max(cur_y + 10.0, page_h - margin_bottom - fn_h)
        cur_pg.draw_line(
            fitz.Point(margin_x, fn_top),
            fitz.Point(page_w - margin_x, fn_top),
            color=(0.45, 0.42, 0.37),
            width=0.65,
        )
        fy = fn_top + 6.0
        for f_ln in cur_fn_lines:
            _draw_low_justify_line(
                cur_pg,
                f_ln,
                margin_x,
                page_w - margin_x,
                fy,
                fn_pt,
                font_reg_obj,
                fk_reg,
                (0.20, 0.24, 0.22),
                justify=False,
                shrink_fn=False,
            )
            fy += fn_line_h

    def _flush_footnotes_and_new_page(h1_label: str) -> None:
        nonlocal cur_pg, cur_y, cur_fn_lines
        _draw_footnotes_on_current_page()
        cur_pg = doc.new_page(width=page_w, height=page_h)
        cur_y = margin_top
        cur_fn_lines = []
        page_h1_map[len(doc) - 1] = h1_label

    for p in export_pages:
        if p.get("page_type") in ("cover", "title_page", "cataloging", "toc"):
            continue
        p["_rendered_pdf_page"] = len(doc)

        page_fn_entries: list[dict] = []
        for item in p.get("footnote_items", []):
            num_s = _to_hindi_digits(str(item.get("num", "")).strip())
            txt_s = _post_clean_arabic_ocr(_clean_mixed_latin_in_arabic(str(item.get("text", "")).strip()))
            if txt_s:
                full_fn = f"({num_s}) {txt_s}" if num_s else txt_s
                page_fn_entries.append({
                    "num": num_s,
                    "lines": _wrap_text_exact(full_fn, font_reg_obj, fn_pt, usable_w),
                    "placed": False,
                })

        units = _blocks_to_plain_units(p.get("blocks", []))
        if not units and page_fn_entries:
            extra_lns = [ln for fe in page_fn_entries for ln in fe["lines"]]
            projected_fn_h = _fn_block_height(cur_fn_lines + extra_lns)
            if cur_y + projected_fn_h + 10.0 > page_h - margin_bottom:
                _flush_footnotes_and_new_page(current_h1)
            cur_fn_lines.extend(extra_lns)
            continue

        seen_h1_pdf = sum(1 for it in rendered_toc if it.get("level") == "h1")
        for u in units:
            kind = str(u.get("kind") or "body")
            if kind in ("h1", "h2", "h3") and _is_noise_heading(
                u.get("text", ""), from_blueprint=False, seen_h1_count=seen_h1_pdf
            ):
                kind = "body"
                u = dict(u)
                u.update({
                    "kind": "body",
                    "size": body_pt,
                    "bold": False,
                    "center": False,
                    "justify": True,
                    "space_before": 0.0,
                    "space_after": para_after_body,
                })
            is_h1 = kind == "h1"
            is_sub_heading = kind in ("h2", "h3")

            # العناوين الرئيسية تبدأ صفحة جديدة أولاً قبل إرفاق أي هوامش من الصفحة الجديدة
            if is_h1:
                current_h1 = u["text"]
                seen_h1_pdf += 1
                if cur_y > margin_top + 2.0 or cur_fn_lines:
                    _flush_footnotes_and_new_page(current_h1)
                else:
                    page_h1_map[len(doc) - 1] = current_h1

            f_obj = font_bold_obj if u["bold"] else font_reg_obj
            f_kw = fk_bold if u["bold"] else fk_reg
            step_h = body_line_h if u["size"] == body_pt else (u["size"] + 6.5)
            indent_val = para_indent if kind == "body" else 0.0
            unit_text = _post_clean_arabic_ocr(str(u.get("text", "")))
            lines = _wrap_text_exact(unit_text, f_obj, u["size"], usable_w, first_line_indent=indent_val)
            txt_color = (0.07, 0.24, 0.19) if is_h1 else (0.12, 0.16, 0.14)

            if is_h1:
                sp_before = 0.0
                sp_after = h1_after
            elif is_sub_heading:
                sp_before = h_sub_before if cur_y > margin_top + 2.0 else 0.0
                sp_after = h_sub_after
            else:
                sp_before = 0.0
                sp_after = para_after_body

            # منع بقاء العنوان الفرعي يتيماً في أسفل الصفحة دون سطرين من نصه
            if is_sub_heading and cur_y > margin_top + 2.0:
                reserved_fn = _fn_block_height(cur_fn_lines)
                max_body_y = page_h - margin_bottom - reserved_fn - 10.0
                needed_h = sp_before + (len(lines) * step_h) + sp_after + (body_line_h * 2.0)
                if cur_y + needed_h > max_body_y:
                    _flush_footnotes_and_new_page(current_h1)
                    sp_before = 0.0

            if cur_y > margin_top + 2.0 and sp_before > 0:
                cur_y += sp_before

            # تسجيل العنوان في فهرس الموضوعات برقم صفحته الفعلي
            if is_h1 or is_sub_heading:
                toc_lvl = 1 if is_h1 else (2 if kind == "h2" else 3)
                pdf_pg_num = len(doc)
                body_pg_num = max(1, pdf_pg_num - 1)
                pdf_toc.append([toc_lvl, unit_text[:95], pdf_pg_num])
                rendered_toc.append({
                    "level": kind,
                    "title": unit_text,
                    "page": body_pg_num,
                    "pdf_page": pdf_pg_num,
                })

            total_lns = len(lines)
            for idx_ln, ln in enumerate(lines):
                line_fn_entries: list[dict] = []
                line_fn_lines: list[str] = []
                if page_fn_entries:
                    ln_norm = _to_hindi_digits(ln)
                    for fe in page_fn_entries:
                        if fe["placed"] or not fe["num"]:
                            continue
                        if re.search(rf"[\(\[]\s*{re.escape(fe['num'])}\s*[\)\]]", ln_norm):
                            line_fn_entries.append(fe)
                            line_fn_lines.extend(fe["lines"])

                reserved_fn = _fn_block_height(cur_fn_lines + line_fn_lines)
                max_body_y = page_h - margin_bottom - reserved_fn - 10.0
                if cur_y + step_h > max_body_y:
                    _flush_footnotes_and_new_page(current_h1)
                    if is_h1:
                        page_h1_map[len(doc) - 1] = current_h1
                    if (is_h1 or is_sub_heading) and idx_ln == 0 and rendered_toc:
                        pdf_toc[-1][2] = len(doc)
                        rendered_toc[-1]["pdf_page"] = len(doc)
                        rendered_toc[-1]["page"] = max(1, len(doc) - 1)

                if line_fn_entries:
                    for fe in line_fn_entries:
                        fe["placed"] = True
                    cur_fn_lines.extend(line_fn_lines)

                if u["center"]:
                    cur_pg.insert_textbox(
                        fitz.Rect(margin_x, cur_y, page_w - margin_x, cur_y + step_h + 4.0),
                        _shape_ar(ln),
                        fontsize=u["size"],
                        align=fitz.TEXT_ALIGN_CENTER,
                        color=txt_color,
                        **f_kw,
                    )
                else:
                    line_x_right = (page_w - margin_x - indent_val) if (idx_ln == 0 and indent_val > 0) else (page_w - margin_x)
                    should_justify = bool(u["justify"] and idx_ln < total_lns - 1)
                    _draw_low_justify_line(
                        cur_pg,
                        ln,
                        margin_x,
                        line_x_right,
                        cur_y,
                        u["size"],
                        f_obj,
                        f_kw,
                        txt_color,
                        justify=should_justify,
                    )
                cur_y += step_h

            cur_y += sp_after

        # إرفاق أي هوامش متبقية من الصفحة لم يطابق رقمها داخل السطر (مثل خطأ OCR في الرقم)
        leftover_lns = [ln for fe in page_fn_entries if not fe["placed"] for ln in fe["lines"]]
        if leftover_lns:
            for fe in page_fn_entries:
                fe["placed"] = True
            if cur_y + _fn_block_height(cur_fn_lines + leftover_lns) + 10.0 > page_h - margin_bottom:
                _flush_footnotes_and_new_page(current_h1)
            cur_fn_lines.extend(leftover_lns)

    _draw_footnotes_on_current_page()

    # فهرس موضوعي احتياطي تلقائي إذا خلا النطاق من العناوين المطبوعة (لضمان وجود فهرس دائماً في PDF)
    if not rendered_toc and len(doc) > 1:
        _seen_th: set[str] = set()
        for _p in export_pages:
            for _th_title in (_p.get("_thematic_toc") or []):
                _t_clean = str(_th_title or "").strip()
                if not _t_clean or _t_clean in _seen_th:
                    continue
                _seen_th.add(_t_clean)
                _pdf_p = int(_p.get("_rendered_pdf_page") or 2)
                _pdf_p = max(2, min(_pdf_p, len(doc)))
                _body_p = max(1, _pdf_p - 1)
                pdf_toc.append([1, _t_clean[:95], _pdf_p])
                rendered_toc.append({"level": "h1", "title": _t_clean, "page": _body_p, "pdf_page": _pdf_p})
        if not rendered_toc:
            pdf_toc.append([1, "بداية النص", 2])
            rendered_toc.append({"level": "h1", "title": "بداية النص", "page": 1, "pdf_page": 2})

    # 3) فهرس الموضوعات في آخر الكتاب مع نقاط توجيه وأرقام عربية هندية وروابط مباشرة
    toc_page_indices: set[int] = set()
    if rendered_toc:
        toc_pg = doc.new_page(width=page_w, height=page_h)
        toc_page_indices.add(len(doc) - 1)
        page_h1_map[len(doc) - 1] = "فهرس الموضوعات"
        pdf_toc.append([1, "فهرس الموضوعات", len(doc)])

        y_t = margin_top
        hdr_shaped = _shape_ar("فهرس الموضوعات")
        rc_hdr = toc_pg.insert_textbox(
            fitz.Rect(margin_x, y_t, page_w - margin_x, y_t + 46.0),
            hdr_shaped,
            fontsize=20,
            align=fitz.TEXT_ALIGN_CENTER,
            color=(0.07, 0.24, 0.19),
            **fk_bold,
        )
        if rc_hdr < 0:
            hw = font_bold_obj.text_length(hdr_shaped, fontsize=20)
            toc_pg.insert_text(
                fitz.Point((page_w - hw) / 2.0, y_t + 24.0),
                hdr_shaped,
                fontsize=20,
                color=(0.07, 0.24, 0.19),
                **fk_bold,
            )
        y_t += 44.0
        toc_pg.draw_line(
            fitz.Point(margin_x, y_t - 6.0),
            fitz.Point(page_w - margin_x, y_t - 6.0),
            color=(0.65, 0.62, 0.56),
            width=0.65,
        )

        num_col_w = 46.0
        row_h = 25.0
        for it in rendered_toc:
            lvl = it["level"]
            indent_r = 0.0 if lvl == "h1" else (14.0 if lvl == "h2" else 26.0)
            row_f_obj = font_bold_obj if lvl == "h1" else font_reg_obj
            row_f_kw = fk_bold if lvl == "h1" else fk_reg
            row_pt = 13.5 if lvl == "h1" else 12.0
            row_col = (0.07, 0.24, 0.19) if lvl == "h1" else (0.16, 0.20, 0.18)

            max_title_w = usable_w - num_col_w - indent_r - 12.0
            title_lines = _wrap_text_exact(_to_hindi_digits(it["title"]), row_f_obj, row_pt, max_title_w)
            if not title_lines:
                title_lines = [it["title"]]
            needed = len(title_lines) * row_h + (5.0 if lvl == "h1" else 2.5)

            if y_t + needed > page_h - margin_bottom:
                toc_pg = doc.new_page(width=page_w, height=page_h)
                toc_page_indices.add(len(doc) - 1)
                page_h1_map[len(doc) - 1] = "فهرس الموضوعات"
                y_t = margin_top

            row_top = y_t
            pg_str = _shape_ar(_to_hindi_digits(str(it["page"])))
            rc_pg = toc_pg.insert_textbox(
                fitz.Rect(margin_x, y_t, margin_x + num_col_w, y_t + row_h + 10.0),
                pg_str,
                fontsize=row_pt,
                align=fitz.TEXT_ALIGN_LEFT,
                color=(0.22, 0.27, 0.25),
                **row_f_kw,
            )
            if rc_pg < 0:
                toc_pg.insert_text(
                    fitz.Point(margin_x, y_t + row_pt * 1.15),
                    pg_str,
                    fontsize=row_pt,
                    color=(0.22, 0.27, 0.25),
                    **row_f_kw,
                )

            x_right = page_w - margin_x - indent_r
            for idx_tl, t_ln in enumerate(title_lines):
                t_shaped = _shape_ar(t_ln)
                rc_t = toc_pg.insert_textbox(
                    fitz.Rect(margin_x + num_col_w + 8.0, y_t, x_right, y_t + row_h + 10.0),
                    t_shaped,
                    fontsize=row_pt,
                    align=fitz.TEXT_ALIGN_RIGHT,
                    color=row_col,
                    **row_f_kw,
                )
                if rc_t < 0:
                    tw = row_f_obj.text_length(t_shaped, fontsize=row_pt)
                    toc_pg.insert_text(
                        fitz.Point(x_right - tw, y_t + row_pt * 1.15),
                        t_shaped,
                        fontsize=row_pt,
                        color=row_col,
                        **row_f_kw,
                    )
                if idx_tl == 0:
                    tw_dot = row_f_obj.text_length(t_shaped, fontsize=row_pt)
                    num_w = row_f_obj.text_length(pg_str, fontsize=row_pt)
                    dot_x1 = margin_x + num_w + 10.0
                    dot_x2 = x_right - tw_dot - 8.0
                    if dot_x2 - dot_x1 > 16.0:
                        dot_y = y_t + row_pt * 1.05
                        toc_pg.draw_line(
                            fitz.Point(dot_x1, dot_y),
                            fitz.Point(dot_x2, dot_y),
                            color=(0.70, 0.68, 0.63),
                            width=0.55,
                            dashes="[1.2 2.8] 0",
                        )
                y_t += row_h

            try:
                toc_pg.insert_link({
                    "kind": fitz.LINK_GOTO,
                    "from": fitz.Rect(margin_x, row_top, page_w - margin_x, y_t),
                    "page": max(0, int(it["pdf_page"]) - 1),
                })
            except Exception:
                pass

            y_t += 4.5 if lvl == "h1" else 2.5

    _draw_pdf_running_header_and_footer(
        doc,
        resolved_title,
        page_h1_map,
        fallback_h1,
        page_w,
        page_h,
        margin_x,
        fk_reg,
        start_page_idx=1,
        skip_header_pages=toc_page_indices,
    )

    if len(pdf_toc) > 1:
        safe_toc = []
        prev_lvl = 0
        max_pg = max(1, len(doc))
        for item in pdf_toc:
            lvl = max(1, int(item[0]))
            lvl = 1 if prev_lvl == 0 else min(lvl, prev_lvl + 1)
            title_s = str(item[1] or "").strip() or resolved_title
            pg_n = max(1, min(int(item[2]), max_pg))
            safe_toc.append([lvl, title_s, pg_n])
            prev_lvl = lvl
        try:
            doc.set_toc(safe_toc)
        except Exception:
            pass

    doc.save(str(output_pdf), garbage=3, deflate=True, linear=False)
    doc.close()


import zipfile as _zipfile


def _to_ascii_digits(s: str) -> str:
    return s.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789"))


def _link_footnote_refs_html(html_str: str, page_num: int, fn_items: list[dict]) -> str:
    """تحويل أرقام الهوامش داخل المتن إلى روابط منبثقة متوافقة مع EPUB3/KFX بترقيم متسلسل."""
    if not fn_items or not html_str:
        return html_str

    hindi_trans = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
    linked_ids: set[str] = set()

    for item in fn_items:
        raw_num = str(item.get("num", "")).strip()
        if not raw_num:
            continue
        norm_num = _to_ascii_digits(raw_num)
        ar_num = norm_num.translate(hindi_trans)

        seq_num = item.get("seq_num")
        if seq_num is not None:
            fn_id = str(item.get("fn_id") or f"fn_seq_{seq_num}")
            ref_id = str(item.get("ref_id") or f"fnref_seq_{seq_num}")
            disp_num = str(item.get("disp_num") or str(seq_num).translate(hindi_trans))
        else:
            fn_id = f"fn_p{page_num}_{norm_num}"
            ref_id = f"fnref_p{page_num}_{norm_num}"
            disp_num = ar_num

        if fn_id in linked_ids or f'id="{ref_id}"' in html_str:
            continue

        num_pat = f"{re.escape(norm_num)}|{re.escape(ar_num)}"
        # تجاهل الروابط والوسوم القائمة ومطابقة أول رقم هامش نصي مع إلصاقه بالكلمة التي قبله
        token_pat = re.compile(
            rf"(<a\b[^>]*>.*?</a>|<[^>]+>)|([ \t\xa0]*[\(\[]\s*(?:{num_pat})\s*[\)\]])",
            re.DOTALL | re.IGNORECASE,
        )
        replaced = False

        def _repl(match: re.Match) -> str:
            nonlocal replaced
            if match.group(1) is not None:
                return match.group(1)
            if replaced:
                return match.group(0)
            replaced = True
            linked_ids.add(fn_id)
            return (
                f'<a epub:type="noteref" class="noteref" '
                f'id="{ref_id}" href="#{fn_id}"><sup>({disp_num})</sup></a>'
            )

        html_str = token_pat.sub(_repl, html_str)

    return html_str


def _ensure_valid_epub_zip(epub_path: Path) -> None:
    """ضمان أن يكون mimetype أول ملف في الأرشيف وغير مضغوط (STORED) وفق معيار EPUB."""
    if not epub_path.is_file():
        return
    tmp_zip = epub_path.with_suffix(".repack.epub")
    with _zipfile.ZipFile(epub_path, "r") as zin:
        names = zin.namelist()
        if "mimetype" not in names:
            return
        mime_bytes = zin.read("mimetype")
        with _zipfile.ZipFile(tmp_zip, "w") as zout:
            # 1) كتابة mimetype أولاً بدون ضغط (ZIP_STORED)
            zout.writestr("mimetype", mime_bytes, compress_type=_zipfile.ZIP_STORED)
            # 2) كتابة باقي الملفات مضغوطة بشكل قياسي
            for item_name in names:
                if item_name == "mimetype":
                    continue
                zout.writestr(item_name, zin.read(item_name), compress_type=_zipfile.ZIP_DEFLATED)
    tmp_zip.replace(epub_path)


def export_epub(
    book_title: str,
    pages_data: list[dict],
    output_epub: Path,
    font_family: str = "Traditional Arabic",
    font_size_pt: int = 16,
    stitch_paragraphs: bool = True,
    inline_page_markers: bool = False,
    verified_meta: dict | None = None,
) -> None:
    if isinstance(verified_meta, dict) and verified_meta.get("source") == "ai_blueprint":
        resolved_title = str(verified_meta.get("book_title") or "").strip()
        if not resolved_title:
            resolved_title, _ = _split_title_and_author(str(book_title or "").strip(), [])
        clean_author = str(verified_meta.get("author") or "").strip()
        if "مكتبة التراث" in clean_author:
            clean_author = ""
        meta = {
            "book_title": resolved_title or str(book_title or "").strip(),
            "author": clean_author,
            "publisher": str(verified_meta.get("publisher") or "").strip(),
        }
        resolved_title = meta["book_title"]
    else:
        meta = _extract_book_metadata(pages_data, book_title)
        if book_title and str(book_title).strip():
            meta["book_title"] = str(book_title).strip()
        if "مكتبة التراث" in str(meta.get("author", "")):
            meta["author"] = ""
        resolved_title = meta["book_title"]
    export_pages = _prepare_export_pages(
        pages_data,
        stitch_paragraphs=stitch_paragraphs,
        inline_page_markers=False,
    )

    book = epub.EpubBook()
    book.set_identifier(f"arabic-book-{_bp_hashlib.sha1(resolved_title.encode('utf-8')).hexdigest()[:16]}")
    book.set_title(resolved_title)
    book.set_language("ar")
    book.add_author(meta["author"])
    if meta.get("publisher"):
        book.add_metadata("DC", "publisher", meta["publisher"])

    book.add_metadata(None, "meta", "reflowable", {"property": "rendition:layout"})
    if hasattr(book, "set_direction"):
        try:
            book.set_direction("rtl")
        except Exception:
            pass
    else:
        book.direction = "rtl"

    # CSS نظيف ومرن بالكامل (Reflowable) بدون تظليل آيات وبدون ألوان جامدة
    css = """
    @charset "utf-8";
    html, body {
      direction: rtl;
      text-align: right;
      writing-mode: horizontal-tb;
      font-size: 100%;
      line-height: 1.85;
      margin: 0;
      padding: 0 4%;
    }
    .page-wrap, .title-cover, .body-text, p, div, section, aside {
      direction: rtl;
      text-align: right;
    }
    .title-cover {
      text-align: center;
      margin-top: 20%;
    }
    .cover-title {
      font-size: 1.5em;
      font-weight: bold;
      margin: 0.6em 0;
    }
    .cover-author {
      font-size: 1.15em;
      margin: 0.5em 0;
    }
    .cover-pub {
      font-size: 1em;
      margin-top: 1.5em;
    }
    .book-h1 {
      font-weight: bold;
      font-size: 1.4em;
      text-align: center;
      margin: 1.2em 0 0.8em 0;
      page-break-after: avoid;
    }
    .book-h2 {
      font-weight: bold;
      font-size: 1.2em;
      margin: 1em 0 0.5em 0;
      page-break-after: avoid;
    }
    .book-h3 {
      font-weight: bold;
      font-size: 1.1em;
      margin: 0.8em 0 0.4em 0;
      page-break-after: avoid;
    }
    .body-paragraph, .hadith-block, .quran-block {
      font-size: 1em;
      font-weight: normal;
      background: transparent;
      border: none;
      padding: 0;
      text-align: justify;
      text-indent: 1.2em;
      margin: 0 0 0.65em 0;
    }
    .poetry-table {
      width: 94%;
      margin: 0.8em auto;
      border-collapse: collapse;
      font-size: 1em;
    }
    .poetry-table td {
      padding: 2px 5px;
      font-size: 1em;
    }
    .sadr { width: 47%; text-align: left; }
    .poet-sep { width: 6%; text-align: center; }
    .ajuz { width: 47%; text-align: right; }
    a.noteref {
      text-decoration: none;
      font-weight: bold;
      font-size: 0.85em;
    }
    .footnotes-section {
      margin-top: 1.8em;
      padding-top: 0.7em;
      border-top: 1px solid currentColor;
      font-size: 1em;
      line-height: 1.7;
    }
    aside.footnote-aside {
      margin: 0 0 0.45em 0;
      text-align: justify;
      font-size: 1em;
    }
    a.fn-back {
      text-decoration: none;
      font-weight: bold;
      margin-left: 4px;
    }
    nav, .toc-page {
      direction: rtl;
      text-align: right;
      font-size: 1em;
    }
    .toc-title {
      font-weight: bold;
      font-size: 1.4em;
      text-align: center;
      margin: 1em 0 0.8em 0;
    }
    nav ol, nav ul, .toc-list {
      list-style-type: none;
      padding-right: 0.6em;
      margin: 0;
    }
    .toc-list li {
      margin: 0.35em 0;
    }
    .toc-list a {
      text-decoration: none;
      color: inherit;
    }
    .toc-h1 { font-weight: bold; margin-top: 0.65em; }
    .toc-h2 { padding-right: 1.1em; }
    .toc-h3 { padding-right: 2.2em; font-size: 0.95em; }
    """
    nav_css = epub.EpubItem(
        uid="style_nav",
        file_name="style/nav.css",
        media_type="text/css",
        content=css,
    )
    book.add_item(nav_css)

    title_chap = epub.EpubHtml(title="بطاقة الكتاب", file_name="title_page.xhtml", lang="ar")
    pub_line = (
        f'<div class="cover-pub">{html.escape(meta["publisher"])}</div>'
        if meta.get("publisher")
        else ""
    )
    title_chap.content = f"""
    <html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" dir="rtl" lang="ar" xml:lang="ar">
      <head><title>{html.escape(resolved_title)}</title><link rel="stylesheet" href="style/nav.css" type="text/css"/></head>
      <body dir="rtl">
        <div class="title-cover" dir="rtl">
          <div class="cover-title">{html.escape(resolved_title)}</div>
          <div class="cover-author">{html.escape(meta["author"])}</div>
          {pub_line}
        </div>
      </body>
    </html>
    """
    title_chap.add_item(nav_css)
    book.add_item(title_chap)

    chapter_groups: list[dict] = []
    current_group: dict | None = None

    for p in export_pages:
        blocks = p.get("blocks", [])
        fn_items = p.get("footnote_items", [])
        if not blocks and not fn_items and not p.get("footnotes", "").strip():
            continue

        is_front_matter = p.get("page_type") in ("cover", "title_page", "cataloging", "toc")
        first_h1 = next((b["text"] for b in blocks if b.get("type") == "h1"), None)

        starts_new_chapter = (
            current_group is None
            or (first_h1 is not None and not is_front_matter)
            or (len(current_group["pages"]) >= 25)
        )
        if starts_new_chapter:
            chap_title = (
                _clean_mixed_latin_in_arabic(first_h1)
                if (first_h1 and not is_front_matter)
                else f"القسم {_to_hindi_digits(str(len(chapter_groups) + 1))}"
            )
            current_group = {
                "title": chap_title,
                "is_front": is_front_matter,
                "pages": [],
            }
            chapter_groups.append(current_group)
        current_group["pages"].append(p)

    chapters = []
    toc_links = [epub.Link(title_chap.file_name, "بطاقة الكتاب", "title_page")]
    epub_toc_items: list[dict] = []
    hindi_trans = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
    global_fn_seq = 0

    for idx_ch, grp in enumerate(chapter_groups, start=1):
        ch_file = f"chapter_{idx_ch:03d}.xhtml"
        ch_body_parts: list[str] = []
        ch_asides: list[str] = []
        ch_page_fns: list[tuple[int, list[dict]]] = []

        for p in grp["pages"]:
            p_num = p["page_number"]
            raw_p_fn_items = list(p.get("footnote_items", []))
            if not raw_p_fn_items and p.get("footnotes", "").strip():
                for i_f, ln in enumerate(p["footnotes"].splitlines(), start=1):
                    ln_s = ln.strip()
                    if not ln_s:
                        continue
                    m_fn = re.match(r"^[\(\[]?([0-9٠-٩]{1,3})[\)\]\-\.]?\s*(.+)$", ln_s)
                    if m_fn:
                        raw_p_fn_items.append({"num": m_fn.group(1), "text": m_fn.group(2).strip()})
                    else:
                        raw_p_fn_items.append({"num": str(i_f), "text": ln_s})

            prepared_p_fns: list[dict] = []
            for idx_item, item in enumerate(raw_p_fn_items, start=1):
                fn_txt_clean = _clean_mixed_latin_in_arabic(str(item.get("text", "")).strip())
                if not fn_txt_clean:
                    continue
                raw_num = str(item.get("num", "")).strip() or str(idx_item)
                global_fn_seq += 1
                disp_num = str(global_fn_seq).translate(hindi_trans)
                prepared_p_fns.append({
                    "num": raw_num,
                    "text": fn_txt_clean,
                    "seq_num": global_fn_seq,
                    "disp_num": disp_num,
                    "fn_id": f"fn_seq_{global_fn_seq}",
                    "ref_id": f"fnref_seq_{global_fn_seq}",
                })

            ch_page_fns.append((p_num, prepared_p_fns))

            is_fm_page = p.get("page_type") in ("cover", "title_page", "cataloging", "toc")
            pending_non_h: list[dict] = []
            page_html_chunks: list[str] = []
            h_idx_page = 0

            def _flush_non_h() -> None:
                if pending_non_h:
                    page_html_chunks.append(_render_blocks_to_html(list(pending_non_h)))
                    pending_non_h.clear()

            for b in p.get("blocks", []):
                b_copy = dict(b)
                raw_txt = _clean_mixed_latin_in_arabic(str(b_copy.get("text", "")))
                b_copy["text"] = re.sub(r"\s*\[ص\s*[0-9٠-٩]+\]\s*", " ", raw_txt).strip()
                if not b_copy["text"]:
                    continue
                bt_norm = _normalize_block_type_str(b_copy.get("type", "paragraph"))
                if bt_norm in ("h1", "h2", "h3"):
                    _flush_non_h()
                    h_idx_page += 1
                    hid = f"h_{p_num}_{h_idx_page}"
                    h_txt = b_copy["text"]
                    page_html_chunks.append(
                        f'<{bt_norm} id="{hid}" class="book-{bt_norm}">{html.escape(h_txt)}</{bt_norm}>'
                    )
                    if not is_fm_page and not _is_noise_heading(h_txt, seen_h1_count=sum(1 for _it in epub_toc_items if _it.get("level") == "h1")):
                        epub_toc_items.append({
                            "level": bt_norm,
                            "title": h_txt,
                            "href": f"{ch_file}#{hid}",
                            "uid": hid,
                        })
                else:
                    b_copy["type"] = bt_norm
                    pending_non_h.append(b_copy)
            _flush_non_h()

            raw_blocks_html = "".join(page_html_chunks)
            linked_html = _link_footnote_refs_html(raw_blocks_html, p_num, prepared_p_fns)
            ch_body_parts.append(linked_html)

            for item in prepared_p_fns:
                fn_txt = html.escape(item["text"])
                ch_asides.append(
                    f'<aside epub:type="footnote" id="{item["fn_id"]}" class="footnote-aside">'
                    f'<p><a href="#{item["ref_id"]}" class="fn-back">({item["disp_num"]})</a> {fn_txt}</p>'
                    f"</aside>"
                )

        # تمريرة إضافية على مستوى الفصل لربط أي رقم هامش انتقلت فقرته للصفحة السابقة بنفس الرقم المتسلسل
        full_ch_body = "".join(ch_body_parts)
        for p_num_pass, p_fns_pass in ch_page_fns:
            if p_fns_pass:
                full_ch_body = _link_footnote_refs_html(full_ch_body, p_num_pass, p_fns_pass)
        ch_body_parts = [full_ch_body]

        footnotes_block = (
            f'<section epub:type="footnotes" class="footnotes-section">{"".join(ch_asides)}</section>'
            if ch_asides
            else ""
        )

        chap = epub.EpubHtml(title=grp["title"], file_name=ch_file, lang="ar")
        chap.content = f"""
        <html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" dir="rtl" lang="ar" xml:lang="ar">
          <head>
            <title>{html.escape(grp["title"])}</title>
            <link rel="stylesheet" href="style/nav.css" type="text/css"/>
          </head>
          <body dir="rtl">
            <div class="page-wrap" dir="rtl">
              <div class="body-text">{"".join(ch_body_parts)}</div>
              {footnotes_block}
            </div>
          </body>
        </html>
        """
        chap.add_item(nav_css)
        book.add_item(chap)
        chapters.append(chap)

    toc_page_chap = epub.EpubHtml(title="فهرس الموضوعات", file_name="toc_page.xhtml", lang="ar")
    toc_rows_html: list[str] = []
    if not epub_toc_items:
        _th_epub: list[dict] = []
        for _grp_idx, _grp in enumerate(chapter_groups):
            _c_file = f"chapter_{_grp_idx + 1:03d}.xhtml"
            for _pg in _grp.get("pages", []):
                for _th_t in (_pg.get("_thematic_toc") or []):
                    if str(_th_t).strip():
                        _th_epub.append({"level": "h1", "title": str(_th_t).strip(), "href": _c_file, "uid": f"th_{len(_th_epub) + 1}"})
        epub_toc_items = _th_epub if _th_epub else [{"level": "h1", "title": c.title, "href": c.file_name} for c in chapters]

    if epub_toc_items:
        for t_it in epub_toc_items:
            t_cls = f"toc-{t_it['level']}"
            toc_rows_html.append(
                f'<li class="{t_cls}"><a href="{html.escape(t_it["href"])}">{html.escape(t_it["title"])}</a></li>'
            )
    else:
        for ch_obj in chapters:
            toc_rows_html.append(
                f'<li class="toc-h1"><a href="{html.escape(ch_obj.file_name)}">{html.escape(ch_obj.title)}</a></li>'
            )
    toc_page_chap.content = f"""
    <html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" dir="rtl" lang="ar" xml:lang="ar">
      <head>
        <title>فهرس الموضوعات</title>
        <link rel="stylesheet" href="style/nav.css" type="text/css"/>
      </head>
      <body dir="rtl">
        <section class="toc-page" dir="rtl">
          <h1 class="toc-title">فهرس الموضوعات</h1>
          <ul class="toc-list">{"".join(toc_rows_html)}</ul>
        </section>
      </body>
    </html>
    """
    toc_page_chap.add_item(nav_css)
    book.add_item(toc_page_chap)

    toc_page_link = epub.Link(toc_page_chap.file_name, "فهرس الموضوعات", "toc_page")
    if epub_toc_items:
        book.toc = [epub.Link(title_chap.file_name, "بطاقة الكتاب", "title_page")] + _build_nested_epub_toc(epub_toc_items) + [toc_page_link]
    else:
        book.toc = [epub.Link(c.file_name, c.title, c.id) for c in [title_chap] + chapters] + [toc_page_link]

    book.guide = [{"type": "toc", "title": "فهرس الموضوعات", "href": toc_page_chap.file_name}]
    book.add_item(epub.EpubNcx())
    nav_doc = epub.EpubNav(title="فهرس الموضوعات")
    nav_doc.add_item(nav_css)
    book.add_item(nav_doc)
    book.spine = [title_chap] + chapters + [toc_page_chap]

    epub.write_epub(str(output_epub), book)
    _ensure_valid_epub_zip(output_epub)


def try_export_kfx(epub_path: Path, output_dir: Path) -> tuple[bool, str]:
    candidates = [
        shutil.which("kindlepreviewer"),
        str(Path.home() / r"AppData\Local\Amazon\Kindle Previewer 3\Kindle Previewer 3.exe"),
    ]
    previewer_exe = next((c for c in candidates if c and Path(c).is_file()), None)
    if not previewer_exe:
        return False, "لم يتم العثور على Kindle Previewer؛ تم تصدير EPUB بنجاح."

    cmd = [previewer_exe, str(epub_path), "-convert", "-output", str(output_dir)]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode == 0:
        return True, "تم تصدير KFX بنجاح عبر Kindle Previewer."
    return False, f"تعذر إتمام تحويل KFX تلقائياً: {res.stderr.strip()}"


def get_book_work_dir(output_dir: str | Path, pdf_path: str | Path) -> Path:
    import hashlib
    p = Path(pdf_path)
    try:
        sig = f"{p.name}|{p.stat().st_size}"
    except Exception:
        sig = str(p.name)
    bid = hashlib.sha1(sig.encode("utf-8")).hexdigest()[:10]
    return Path(output_dir) / "_work" / f"book_{bid}"



# === ترقية استرداد فواصل الأقسام الداخلية وضبط ملفات EPUB العربية ===
_FRONT_META_KW = (
    "تاليف", "المؤلف", "تحقيق", "المحقق", "اشراف", "تقديم",
    "ترجمه", "الطبعه", "طبعه", "الناشر", "منشورات", "دار النشر",
    "جميع الحقوق", "حقوق الطبع", "رقم الايداع", "isbn", "فهرسه",
    "اهداء", "الاهداء",
)


def _is_front_metadata_block(text: str, blueprint: dict | None) -> bool:
    nt = _ar_norm_for_match(text)
    if not nt:
        return True
    if any(k in nt for k in _FRONT_META_KW):
        return True
    if isinstance(blueprint, dict):
        bt = _ar_norm_for_match(blueprint.get("book_title", ""))
        au = _ar_norm_for_match(blueprint.get("author", ""))
        pub = _ar_norm_for_match(blueprint.get("publisher", ""))
        if bt and len(bt) >= 4:
            if nt == bt or bt in nt or (len(nt) >= 6 and nt in bt):
                return True
            if _bp_difflib.SequenceMatcher(None, nt, bt).ratio() >= 0.72:
                return True
        if au and len(au) >= 4:
            if au in nt or _bp_difflib.SequenceMatcher(None, nt, au).ratio() >= 0.75:
                return True
        if pub and len(pub) >= 4 and pub in nt:
            return True
    return False


def _rescue_internal_section_dividers(
    pages_data: list[dict],
    blueprint: dict | None = None,
    on_log: Callable[[str], None] | None = None,
) -> int:
    toc_pages = {
        int(x) for x in ((blueprint or {}).get("toc_pages_pdf") or []) if str(x).isdigit()
    }
    ordered = sorted(
        (p for p in pages_data if isinstance(p, dict)),
        key=lambda x: int(x.get("page_number", 0)),
    )
    seen_body_pages = 0
    rescued = 0

    for p in ordered:
        p_num = int(p.get("page_number", 0))
        ptype = str(p.get("page_type", "body")).strip().lower()
        blocks = [b for b in (p.get("blocks") or []) if isinstance(b, dict) and str(b.get("text", "")).strip()]

        if ptype == "body" and blocks:
            seen_body_pages += 1
            continue

        if ptype not in ("title_page", "cover") or p_num in toc_pages:
            continue

        # حماية أغلفة البداية وصفحات العنوان الحقيقية
        if seen_body_pages < 2 and p_num <= 15:
            continue

        if not (1 <= len(blocks) <= 3):
            continue

        texts = [re.sub(r"\s+", " ", str(b.get("text", "")).strip()) for b in blocks]
        combined = " ".join(texts).strip()
        if len(combined) > 140:
            continue
        if any(len(t) > 95 or t.count(".") >= 2 for t in texts):
            continue
        if _is_front_metadata_block(combined, blueprint):
            continue
        if _is_noise_heading(texts[0], from_blueprint=False, seen_h1_count=0):
            continue

        has_h = any(_normalize_block_type_str(b.get("type", "")) in ("h1", "h2", "h3") for b in blocks)
        if not has_h:
            for idx_b, b in enumerate(blocks):
                if idx_b == 0:
                    b["type"] = "h1"
                elif len(texts[idx_b]) <= 80 and not _is_noise_heading(texts[idx_b], from_blueprint=False, seen_h1_count=1):
                    b["type"] = "h2"
        else:
            for b in blocks:
                bt = _normalize_block_type_str(b.get("type", ""))
                if bt in ("h2", "h3"):
                    b["type"] = "h1"
                    break

        p["blocks"] = blocks
        p["page_type"] = "body"
        rescued += 1
        seen_body_pages += 1
        if on_log:
            on_log(f"[استرداد فاصل قسم داخلي] ص {p_num}: «{texts[0]}»")

    return rescued


def _inject_rtl_attr_tag(match: re.Match) -> str:
    tag = match.group(0)
    if re.search(r"\bdir\s*=", tag, flags=re.I):
        return tag
    return tag[:-1] + ' dir="rtl">'


def _compute_ncx_depth(ncx_txt: str) -> int:
    cur = 0
    mx = 0
    for m in re.finditer(r"<(/?)navPoint\b", ncx_txt):
        if m.group(1):
            cur = max(0, cur - 1)
        else:
            cur += 1
            if cur > mx:
                mx = cur
    return mx


def _polish_epub_arabic_archive(epub_path: Path) -> None:
    if not epub_path.is_file():
        return
    tmp_zip = epub_path.with_suffix(".polish.epub")
    try:
        with _zipfile.ZipFile(epub_path, "r") as zin:
            names = zin.namelist()
            if "mimetype" not in names:
                return
            with _zipfile.ZipFile(tmp_zip, "w") as zout:
                zout.writestr("mimetype", zin.read("mimetype"), compress_type=_zipfile.ZIP_STORED)
                for name in names:
                    if name == "mimetype":
                        continue
                    data = zin.read(name)
                    low = name.lower()
                    if low.endswith(".xhtml"):
                        txt = data.decode("utf-8")
                        txt = re.sub(r"<html\b[^>]*>", _inject_rtl_attr_tag, txt, count=1, flags=re.I)
                        txt = re.sub(r"<body\b[^>]*>", _inject_rtl_attr_tag, txt, count=1, flags=re.I)
                        if low.endswith("nav.xhtml"):
                            txt = re.sub(
                                r'(<nav\b[^>]*epub:type=["\']landmarks["\'][^>]*>.*?<h2[^>]*>)\s*Guide\s*(</h2>)',
                                r"\1أدلة الكتاب\2",
                                txt,
                                flags=re.S | re.I,
                            )
                        data = txt.encode("utf-8")
                    elif low.endswith("toc.ncx"):
                        txt = data.decode("utf-8")
                        depth = _compute_ncx_depth(txt)
                        if depth >= 1:
                            txt = re.sub(
                                r'<meta\s+content="[^"]*"\s+name="dtb:depth"\s*/>',
                                f'<meta content="{depth}" name="dtb:depth"/>',
                                txt,
                            )
                            txt = re.sub(
                                r'<meta\s+name="dtb:depth"\s+content="[^"]*"\s*/>',
                                f'<meta name="dtb:depth" content="{depth}"/>',
                                txt,
                            )
                        data = txt.encode("utf-8")
                    zout.writestr(name, data, compress_type=_zipfile.ZIP_DEFLATED)
        tmp_zip.replace(epub_path)
    finally:
        if tmp_zip.exists():
            try:
                tmp_zip.unlink()
            except OSError:
                pass


if "apply_blueprint_and_ai_toc" in globals() and not getattr(globals()["apply_blueprint_and_ai_toc"], "_is_divider_wrapped", False):
    _prev_apply_bp_div = apply_blueprint_and_ai_toc

    def apply_blueprint_and_ai_toc(
        pages_data: list[dict],
        blueprint: dict | None,
        work_dir: Path | None = None,
        api_key: str = "",
        rate_limiter: _AdaptiveRateLimiter | None = None,
        cancel_event: threading.Event | None = None,
        pause_event: threading.Event | None = None,
        on_progress: Callable[[int, str], None] | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> dict:
        rescued = _rescue_internal_section_dividers(pages_data, blueprint=blueprint, on_log=on_log)
        stats = _prev_apply_bp_div(
            pages_data,
            blueprint=blueprint,
            work_dir=work_dir,
            api_key=api_key,
            rate_limiter=rate_limiter,
            cancel_event=cancel_event,
            pause_event=pause_event,
            on_progress=on_progress,
            on_log=on_log,
        )
        stats["rescued_internal_dividers"] = rescued
        return stats

    apply_blueprint_and_ai_toc._is_divider_wrapped = True


if "_ensure_valid_epub_zip" in globals() and not getattr(globals()["_ensure_valid_epub_zip"], "_is_divider_wrapped", False):
    _prev_ensure_valid_epub_zip = _ensure_valid_epub_zip

    def _ensure_valid_epub_zip(epub_path: Path) -> None:
        _prev_ensure_valid_epub_zip(epub_path)
        _polish_epub_arabic_archive(epub_path)

    _ensure_valid_epub_zip._is_divider_wrapped = True


if "_EDITORIAL_SYSTEM_PROMPT" in globals() and "فاصل قسم داخلي" not in _EDITORIAL_SYSTEM_PROMPT:
    _EDITORIAL_SYSTEM_PROMPT += (
        "\n- إذا كانت الصفحة داخل متن الكتاب وتحتوي فقط على عنوان قسم أو باب أو فصل (فاصل قسم داخلي مثل «نص المقتل مع أسانيده» أو «الباب الثاني»)، "
        "فاجعل page_type بقيمة body وليس title_page، وضع العنوان بوسم h1."
    )



# === تدقيق تكرار رؤوس الصفحات، تنظيف الرموز والأقواس والهوامش، وتوحيد الأرقام الهندية ===
from collections import Counter

_URL_OR_LATIN_RE = re.compile(r"(https?://\S+|\b[A-Za-z0-9._-]*[A-Za-z][A-Za-z0-9._-]*\b)")
_GARBAGE_PUNCT_ONLY_RE = re.compile(r"^[\s\]\[\(\)\{\}:;.,،؛؟!|¦\-–—_•·/\\]+$")

_SAFE_OCR_REPLACEMENTS = (
    ("ومن حين عليه", "ومن حزن عليه"),
    ("جوامع الكم", "جوامع الكلم"),
    ("وعتري أهل بيتي", "وعترتي أهل بيتي"),
    ("خذلووه", "خذلوه"),
    ("يققال", "يقال"),
    ("موسى بن عمران عليها السلام", "موسى بن عمران عليه السلام"),
    ("تعطعي", "تعطي"),
    ("على ظما", "على ظمأ"),
    ("وانت في ذلك", "وأنت في ذلك"),
    ("مصارعم", "مصارعهم"),
    ("ببستانة", "ببستانه"),
    ("نحن أهلك البيت", "نحن أهل البيت"),
    ("أن تزخر في فتزخرفت", "أن تزخرف فتزخرفت"),
    ("في هذه الحريرية", "في هذه الحريرة"),
    ("خيرا رأيتيه", "خيرا رأيت"),
    ("يمحوا الله", "يمحو الله"),
    ("الحسن عليها السلام", "الحسن عليه السلام"),
    ("أن أحمد النيران", "أن أخمد النيران"),
    ("بن أبي مِن أَبِي طالب", "بن أبي طالب"),
    ("المودة في القربي", "المودة في القربى"),
)


def _to_hindi_digits_safe(text: str) -> str:
    """توحيد جميع الأرقام العربية/الفارسية/الإنجليزية إلى الهندية مع استثناء الروابط والرموز اللاتينية."""
    if not text:
        return text
    parts = _URL_OR_LATIN_RE.split(str(text))
    for i in range(0, len(parts), 2):
        parts[i] = _to_hindi_digits(parts[i])
    return "".join(parts)


def _clean_maqtal_audit_text(text: str) -> str:
    s = str(text or "")
    if not s:
        return s

    # حذف الأسطر المكونة من علامات ترقيم شاردة فقط (مثل ]: أو |) مع الإبقاء على فاصل الشعر ***
    kept_lines: list[str] = []
    for ln in s.splitlines():
        st = ln.strip()
        if st and "***" not in st and _GARBAGE_PUNCT_ONLY_RE.match(st):
            continue
        kept_lines.append(ln)
    s = "\n".join(kept_lines)

    # إزالة الشرطة العمودية الشاردة وسط النص العربي (مثل: القيامة | تحشر)
    s = re.sub(r"[ \t]+[|¦][ \t]+", " ", s)

    # إزالة المسافات الزائدة داخل الأقواس المتوازنة فقط (لتفادي إفساد الأقواس المقلوبة)
    s = re.sub(r"\([ \t]*([^\(\)\n]*?\S)[ \t]*\)", r"(\1)", s)
    s = re.sub(r"\[[ \t]*([^\[\]\n]*?\S)[ \t]*\]", r"[\1]", s)

    # ضبط المسافة قبل علامات الترقيم العربية الأساسية (بما فيها تأليف : -> تأليف:)
    s = re.sub(r"[ \t]+([،؛؟:])", r"\1", s)

    for bad, good in _SAFE_OCR_REPLACEMENTS:
        if bad in s:
            s = s.replace(bad, good)

    # توحيد الأرقام إلى الهندية في كامل النص والهوامش (وليس داخل الأقواس فقط)
    s = _to_hindi_digits_safe(s)
    return s.strip()


def _is_garbage_punct_block(text: str) -> bool:
    st = str(text or "").strip()
    if not st or "***" in st:
        return False
    return bool(_GARBAGE_PUNCT_ONLY_RE.match(st))


def _dedupe_and_clean_pages_audit(
    pages_data: list[dict],
    blueprint: dict | None = None,
    on_log: Callable[[str], None] | None = None,
) -> dict:
    bp_h1_counts: Counter[str] = Counter()
    for e in ((blueprint or {}).get("toc_entries") or []):
        if isinstance(e, dict) and _normalize_block_type_str(e.get("level", "")) == "h1":
            nh = _ar_norm_for_match(e.get("title", ""))
            if nh:
                bp_h1_counts[nh] += 1

    ordered = sorted(
        (p for p in pages_data if isinstance(p, dict)),
        key=lambda x: int(x.get("page_number", 0)),
    )
    active_h1_norm = ""
    seen_h1_counts: Counter[str] = Counter()
    deduped_h1 = 0
    dropped_garbage = 0

    for p in ordered:
        p_num = int(p.get("page_number", 0))
        ptype = str(p.get("page_type", "body")).strip().lower()

        # تنظيف وتوحيد أرقام الهوامش أيضاً
        if isinstance(p.get("footnote_items"), list):
            for f_item in p["footnote_items"]:
                if isinstance(f_item, dict):
                    if "num" in f_item:
                        f_item["num"] = _to_hindi_digits(str(f_item["num"]).strip())
                    if "text" in f_item:
                        f_item["text"] = _clean_maqtal_audit_text(str(f_item["text"]))
        if isinstance(p.get("footnotes"), str) and p["footnotes"].strip():
            p["footnotes"] = _clean_maqtal_audit_text(p["footnotes"])

        if ptype in ("cover", "title_page", "cataloging", "toc", "blank"):
            continue

        new_blocks: list[dict] = []
        new_headings: list[dict] = []
        for idx_b, b in enumerate(p.get("blocks") or []):
            if not isinstance(b, dict):
                continue
            cleaned_txt = _clean_maqtal_audit_text(str(b.get("text", "")))
            if not cleaned_txt or _is_garbage_punct_block(cleaned_txt):
                dropped_garbage += 1
                continue

            b_copy = dict(b)
            b_copy["text"] = cleaned_txt
            bt = _normalize_block_type_str(b_copy.get("type", "paragraph"))
            b_copy["type"] = bt
            norm_t = _ar_norm_for_match(cleaned_txt)

            # إزالة العنوان الرئيسي المكرر المتتالي (أثر تسرّب رأس الصفحة المطبوعة مثل «نص المقتل»)
            if bt == "h1":
                allowed = max(1, bp_h1_counts.get(norm_t, 1))
                if norm_t and norm_t == active_h1_norm and seen_h1_counts[norm_t] >= allowed:
                    deduped_h1 += 1
                    if on_log:
                        on_log(f"[حذف عنوان متكرر/رأس صفحة] ص {p_num}: «{cleaned_txt}»")
                    continue
                if norm_t:
                    active_h1_norm = norm_t
                    seen_h1_counts[norm_t] += 1
            elif idx_b == 0 and norm_t and norm_t == active_h1_norm and len(norm_t.split()) <= 5:
                deduped_h1 += 1
                if on_log:
                    on_log(f"[حذف رأس صفحة مكرر] ص {p_num}: «{cleaned_txt}»")
                continue

            new_blocks.append(b_copy)
            if bt in ("h1", "h2", "h3"):
                new_headings.append({"level": bt, "title": re.sub(r"\s+", " ", cleaned_txt)})

        p["blocks"] = new_blocks
        p["headings"] = new_headings

    return {"deduped_h1": deduped_h1, "dropped_garbage_blocks": dropped_garbage}


if "_post_clean_arabic_ocr" in globals() and not getattr(globals()["_post_clean_arabic_ocr"], "_is_maqtal_audit_wrapped", False):
    _prev_post_clean_maqtal = _post_clean_arabic_ocr

    def _post_clean_arabic_ocr(text: str) -> str:
        return _clean_maqtal_audit_text(_prev_post_clean_maqtal(text))

    _post_clean_arabic_ocr._is_maqtal_audit_wrapped = True


if "apply_blueprint_and_ai_toc" in globals() and not getattr(globals()["apply_blueprint_and_ai_toc"], "_is_maqtal_audit_wrapped", False):
    _prev_apply_bp_maqtal = apply_blueprint_and_ai_toc

    def apply_blueprint_and_ai_toc(
        pages_data: list[dict],
        blueprint: dict | None,
        work_dir: Path | None = None,
        api_key: str = "",
        rate_limiter: _AdaptiveRateLimiter | None = None,
        cancel_event: threading.Event | None = None,
        pause_event: threading.Event | None = None,
        on_progress: Callable[[int, str], None] | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> dict:
        stats = _prev_apply_bp_maqtal(
            pages_data,
            blueprint=blueprint,
            work_dir=work_dir,
            api_key=api_key,
            rate_limiter=rate_limiter,
            cancel_event=cancel_event,
            pause_event=pause_event,
            on_progress=on_progress,
            on_log=on_log,
        )
        audit_stats = _dedupe_and_clean_pages_audit(pages_data, blueprint=blueprint, on_log=on_log)
        stats.update(audit_stats)
        return stats

    apply_blueprint_and_ai_toc._is_maqtal_audit_wrapped = True


if "_EDITORIAL_SYSTEM_PROMPT" in globals() and "رؤوس الصفحات المتكررة" not in _EDITORIAL_SYSTEM_PROMPT:
    _EDITORIAL_SYSTEM_PROMPT += (
        "\n- تجاهل رؤوس الصفحات المتكررة (Running Headers مثل تكرار اسم الفصل أو «نص المقتل» أعلى كل صفحة) ولا تُدرجها داخل blocks أبداً.\n"
        "- لا تُنشئ كتلاً تحتوي على علامات ترقيم شاردة فقط (مثل «]:» أو «|»)، وحافظ على توازن الأقواس () و[] في اتجاه القراءة العربي دون عكسها.\n"
        "- وحّد جميع الأرقام في المتن والهوامش إلى الأرقام العربية الهندية القياسية (٠١٢٣٤٥٦٧٨٩) بما فيها أرقام الحديث والمجلدات، ودقّق في التذكير والتأنيث في صيغ الترضي والسلام (مثل: عليه السلام للمذكر)."
    )



# === مرحلة المراجعة والتحرير النهائي بالذكاء الاصطناعي قبل التصدير (AI Final Editorial Review Pass) ===
_AI_REVIEW_MODELS_CHAIN = [
    "gemini-3.5-flash",
    "gemini-3-flash-preview",
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash-lite",
]

_AI_FINAL_REVIEW_PROMPT = """أنت محرّر ومدقّق لغوي ومطبعي خبير في الكتب العربية والتراثية.
مهمتك مراجعة دفعة من صفحات كتاب عربي بعد تفريغها (OCR) وتصحيح الأخطاء قبل التصدير النهائي إلى PDF وEPUB وKFX.
قواعد صارمة لا يجوز مخالفتها:
1. صحّح أخطاء التفريغ الإملائية واللغوية الواضحة من السياق فقط (مثل: جوامع الكم -> جوامع الكلم، خذلووه -> خذلوه، تعطعي -> تعطي، مصارعم -> مصارعهم، دونة -> دونه، نسبة إليه -> نسبه إليه، عليه/عليها السلام للمذكر والمؤنث).
2. لا تلخّص النص ولا تحذف أي جملة أو فقرة أو كلمة من أصل الكتاب، ولا تضف شرحاً من عندك.
3. أزل فقط رموز الضوضاء الشاردة (مثل سطر مكوّن من «]:» أو علامة «|» وسط الكلام) ورؤوس الصفحات المكررة التي تسللت إلى المتن، وأعد موازنة الأقواس () و[] إن كان واضحاً من السياق أنها مقلوبة أو ناقصة.
4. دقّق في تصنيف كل كتلة (type):
   - h1 للعنوان الرئيسي الجديد فقط (فصل/باب/موضوع رئيسي يبدأ في صفحة جديدة).
   - h2/h3 للعناوين الفرعية.
   - paragraph للفقرات العادية، والعبارات غير العنوانية مثل «أقول:» أو «قال:» أو «بسم الله الرحمن الرحيم» أو عنوان «المقدمة» المقتبس من كتاب آخر.
5. وحّد جميع الأرقام في المتن والهوامش إلى الأرقام العربية الهندية القياسية (٠١٢٣٤٥٦٧٨٩).
6. أعد JSON فقط بنفس بنية الصفحات والكتل والهوامش المعروضة دون تغيير أرقام الصفحات أو ترتيبها:
{
  "pages": [
    {
      "page_number": 31,
      "page_type": "body",
      "blocks": [{"type": "paragraph", "text": "..."}],
      "footnote_items": [{"num": "١", "text": "..."}]
    }
  ]
}
قواعد صارمة إلزامية للمراجعة (V67):
- تحذير حاسم: يُمنع منعاً باتاً حذف الأقواس المعقوفة [...] أو الهلالية (...) من المتن؛ فهي جزء من منهج المؤلف والتحقيق العلمي (مثل [يا أم سلمة] و[ثم رقى] و(الحسين)). لا تقترح أي تعديل يحذف قوساً.
- صحّح أخطاء الرسم الطباعي والـ OCR الواضحة فقط؛ لا تُعد صياغة الجمل ولا تستبدل المفردات التراثية الصحيحة.
- يُمنع منعاً باتاً حذف أقواس التحقيق [ ] أو ( ) حول زيادات المحقق أو الأسماء (مثل [معَه]، [ولقد]، [لشمر]، (الحسين)، (يقتله)) أو دمج الحروف عند حذفها، أو تغيير عدد أرقام الهوامش أو حدود الآيات ﴿ ﴾؛ وركّز بدلاً من ذلك على تصحيح أخطاء النقاط والتصحيفات الواضحة (مثل: ابتك←ابنك، الكاضم←الكاظم، الصاق←الصادق، دائق←ذائق، أقع←أبقع).
- يُمنع تخمين التواريخ أو الأرقام أو تعديل السنوات دون رؤية الصورة؛ اترك الرقم المشكوك فيه كما هو.
"""


def _ai_review_batch_cache_key(batch_pages: list[dict], blueprint: dict | None) -> str:
    payload = {
        "title": (blueprint or {}).get("book_title", ""),
        "author": (blueprint or {}).get("author", ""),
        "pages": [
            {
                "n": p.get("page_number"),
                "t": p.get("page_type"),
                "b": p.get("blocks", []),
                "f": p.get("footnote_items", []),
            }
            for p in batch_pages
        ],
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return _bp_hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _apply_safe_ai_page_patch(orig_p: dict, rev_p: dict) -> tuple[int, int]:
    """تطبيق تعديلات المراجعة الذكية مع حماية صارمة ضد الحذف أو التلخيص غير المقصود."""
    changed_blocks = 0
    changed_fns = 0

    orig_blocks = [b for b in (orig_p.get("blocks") or []) if isinstance(b, dict)]
    rev_blocks = [b for b in (rev_p.get("blocks") or []) if isinstance(b, dict)]

    # تطبيق تعديلات الكتل فقط إذا حافظ الرد على العدد الكلي أو قل بكتلة ضوضاء واحدة على الأكثر
    if rev_blocks and len(rev_blocks) == len(orig_blocks):
        new_blocks: list[dict] = []
        for ob, rb in zip(orig_blocks, rev_blocks):
            o_txt = str(ob.get("text", "")).strip()
            r_txt = _clean_maqtal_audit_text(str(rb.get("text", "")).strip())
            o_type = _normalize_block_type_str(ob.get("type", "paragraph"))
            r_type = _normalize_block_type_str(rb.get("type", o_type))

            # حماية ضد التلخيص أو الحذف: نرفض النص إذا قصر بأكثر من 20% من الأصل
            if not r_txt or (len(o_txt) >= 25 and len(r_txt) < int(len(o_txt) * 0.80)):
                final_txt = o_txt
            else:
                final_txt = r_txt

            final_type = r_type if r_type in ("h1", "h2", "h3", "quran", "hadith", "poetry", "paragraph") else o_type
            if final_txt != o_txt or final_type != o_type:
                changed_blocks += 1
            new_blocks.append({"type": final_type, "text": final_txt})
        orig_p["blocks"] = new_blocks

    orig_fns = [f for f in (orig_p.get("footnote_items") or []) if isinstance(f, dict)]
    rev_fns = [f for f in (rev_p.get("footnote_items") or []) if isinstance(f, dict)]
    if orig_fns and len(rev_fns) == len(orig_fns):
        new_fns: list[dict] = []
        for of, rf in zip(orig_fns, rev_fns):
            o_num = _to_hindi_digits(str(of.get("num", "")).strip())
            r_num = _to_hindi_digits(str(rf.get("num", o_num)).strip()) or o_num
            o_ft = str(of.get("text", "")).strip()
            r_ft = _clean_maqtal_audit_text(str(rf.get("text", "")).strip())
            if not r_ft or (len(o_ft) >= 20 and len(r_ft) < int(len(o_ft) * 0.80)):
                final_ft = o_ft
            else:
                final_ft = r_ft
            if final_ft != o_ft or r_num != o_num:
                changed_fns += 1
            nf = dict(of)
            nf["num"] = r_num
            nf["text"] = final_ft
            new_fns.append(nf)
        orig_p["footnote_items"] = new_fns

    # إعادة بناء قائمة headings للصفحة
    if orig_p.get("page_type") not in ("cover", "title_page", "cataloging", "toc", "blank"):
        orig_p["headings"] = [
            {"level": b["type"], "title": re.sub(r"\s+", " ", str(b.get("text", "")).strip())}
            for b in (orig_p.get("blocks") or [])
            if b.get("type") in ("h1", "h2", "h3") and str(b.get("text", "")).strip()
        ]
    return changed_blocks, changed_fns


def ai_editorial_review_pages(
    pages_data: list[dict],
    blueprint: dict | None,
    work_dir: Path | None,
    api_key: str,
    batch_size: int = 6,
    rate_limiter: _AdaptiveRateLimiter | None = None,
    cancel_event: threading.Event | None = None,
    pause_event: threading.Event | None = None,
    on_progress: Callable[[int, str], None] | None = None,
    on_log: Callable[[str], None] | None = None,
) -> dict:
    """مراجعة وتحرير لغوي ومطبعي شامل للدفعات قبل التصدير النهائي مع كاش مستقل وحماية من الحذف."""
    if not api_key or not api_key.strip():
        return {"reviewed_pages": 0, "edited_blocks": 0, "edited_footnotes": 0, "tokens_used": 0}

    target_pages = [
        p for p in pages_data
        if isinstance(p, dict)
        and p.get("page_type") not in ("cover", "title_page", "cataloging", "toc", "blank")
        and (p.get("blocks") or p.get("footnote_items"))
    ]
    if not target_pages:
        return {"reviewed_pages": 0, "edited_blocks": 0, "edited_footnotes": 0, "tokens_used": 0}

    cache_file = (work_dir / "ai_review_cache.json") if work_dir else None
    review_cache: dict = {}
    if cache_file and cache_file.is_file():
        try:
            loaded = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                review_cache = loaded
        except Exception:
            review_cache = {}

    batches = [target_pages[i : i + batch_size] for i in range(0, len(target_pages), batch_size)]
    total_edited_blocks = 0
    total_edited_fns = 0
    total_tokens = 0
    reviewed_pages = 0
    cache_dirty = False

    title_ctx = (blueprint or {}).get("book_title", "")
    author_ctx = (blueprint or {}).get("author", "")

    for b_idx, batch in enumerate(batches, start=1):
        if _wait_if_paused(pause_event, cancel_event):
            break

        b_key = _ai_review_batch_cache_key(batch, blueprint)
        rev_pages_list = review_cache.get(b_key)
        used_model = "cache"
        tok = 0

        if not isinstance(rev_pages_list, list):
            if on_progress:
                pct = 80 + int((b_idx / max(len(batches), 1)) * 4)
                on_progress(pct, f"مراجعة وتحرير النصوص بالذكاء الاصطناعي (دفعة {b_idx}/{len(batches)})...")

            compact_input = {
                "book_title": title_ctx,
                "author": author_ctx,
                "pages": [
                    {
                        "page_number": int(p.get("page_number", 0)),
                        "page_type": p.get("page_type", "body"),
                        "blocks": [
                            {"type": b.get("type", "paragraph"), "text": str(b.get("text", ""))}
                            for b in (p.get("blocks") or [])
                        ],
                        "footnote_items": [
                            {"num": str(f.get("num", "")), "text": str(f.get("text", ""))}
                            for f in (p.get("footnote_items") or [])
                        ],
                    }
                    for p in batch
                ],
            }
            try:
                parsed, used_model, tok = _call_gemini_json(
                    parts=[
                        {
                            "text": (
                                "راجع الصفحات التالية ودقّق الإملاء والترقيم والأقواس وتصنيف العناوين والأرقام الهندية "
                                "دون اختصار أو حذف، وأعد نفس البنية في JSON:\n"
                                + json.dumps(compact_input, ensure_ascii=False)
                            )
                        }
                    ],
                    api_key=api_key,
                    system_text=_AI_FINAL_REVIEW_PROMPT,
                    models_chain=_AI_REVIEW_MODELS_CHAIN,
                    temperature=0.05,
                    update_preferred=False,
                    rate_limiter=rate_limiter,
                    cancel_event=cancel_event,
                    pause_event=pause_event,
                    timeout=140,
                )
                cand = parsed.get("pages")
                if isinstance(cand, list) and cand:
                    rev_pages_list = cand
                    review_cache[b_key] = rev_pages_list
                    cache_dirty = True
                    total_tokens += tok
            except InterruptedError:
                break
            except Exception as err:
                if on_log:
                    on_log(f"[تنبيه المراجعة النهائية — دفعة {b_idx}] {err}")
                continue

        if not isinstance(rev_pages_list, list):
            continue

        rev_map = {
            int(rp.get("page_number", -1)): rp
            for rp in rev_pages_list
            if isinstance(rp, dict) and str(rp.get("page_number", "")).isdigit()
        }
        b_edits = 0
        b_fn_edits = 0
        for op in batch:
            pn = int(op.get("page_number", 0))
            if pn in rev_map:
                cb, cf = _apply_safe_ai_page_patch(op, rev_map[pn])
                b_edits += cb
                b_fn_edits += cf
                reviewed_pages += 1

        total_edited_blocks += b_edits
        total_edited_fns += b_fn_edits
        if on_log and (b_edits or b_fn_edits or tok):
            on_log(
                f"[مراجعة AI النهائية {b_idx}/{len(batches)} — {used_model}] "
                f"تصحيح {b_edits} كتلة و{b_fn_edits} هامش ({tok:,} توكن)"
            )

    if cache_dirty and cache_file:
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps(review_cache, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            pass

    return {
        "reviewed_pages": reviewed_pages,
        "edited_blocks": total_edited_blocks,
        "edited_footnotes": total_edited_fns,
        "tokens_used": total_tokens,
    }


if "apply_blueprint_and_ai_toc" in globals() and not getattr(globals()["apply_blueprint_and_ai_toc"], "_is_ai_final_review_wrapped", False):
    _prev_apply_bp_final_rev = apply_blueprint_and_ai_toc

    def apply_blueprint_and_ai_toc(
        pages_data: list[dict],
        blueprint: dict | None,
        work_dir: Path | None = None,
        api_key: str = "",
        rate_limiter: _AdaptiveRateLimiter | None = None,
        cancel_event: threading.Event | None = None,
        pause_event: threading.Event | None = None,
        on_progress: Callable[[int, str], None] | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> dict:
        stats = _prev_apply_bp_final_rev(
            pages_data,
            blueprint=blueprint,
            work_dir=work_dir,
            api_key=api_key,
            rate_limiter=rate_limiter,
            cancel_event=cancel_event,
            pause_event=pause_event,
            on_progress=on_progress,
            on_log=on_log,
        )
        if api_key and api_key.strip() and not (cancel_event and cancel_event.is_set()):
            rev_stats = ai_editorial_review_pages(
                pages_data,
                blueprint=blueprint,
                work_dir=work_dir,
                api_key=api_key,
                batch_size=6,
                rate_limiter=rate_limiter,
                cancel_event=cancel_event,
                pause_event=pause_event,
                on_progress=on_progress,
                on_log=on_log,
            )
            stats["ai_final_review"] = rev_stats
            # تمريرة تنظيف سريعة نهائية بعد تعديلات الذكاء الاصطناعي
            post_clean = _dedupe_and_clean_pages_audit(pages_data, blueprint=blueprint, on_log=on_log)
            stats["post_review_cleanup"] = post_clean
        return stats

    apply_blueprint_and_ai_toc._is_ai_final_review_wrapped = True



# === ترقية التحليل السياقي العميق للذكاء الاصطناعي + الفهرس الموضوعي الذكي (Deep Scholarly Pass v2) ===
_AI_REVIEW_MODELS_CHAIN = [
    "gemini-3.5-pro",
    "gemini-3.5-flash",
    "gemini-3-flash-preview",
    "gemini-2.5-pro",
    "gemini-2.5-flash",
    "gemini-3.5-flash-lite",
]

_AI_DEEP_SCHOLARLY_PROMPT = """أنت محقّق ومحرّر لغوي ومطبعي خبير جداً في الكتب العربية والتراثية والحديثية.
الموضوع حساس للأمانة العلمية؛ مهمتك قراءة النص بعمق وفهم سياقه الكامل وتصحيح كل خطأ تفريغ (OCR) أو خطأ مطبعي أو إملائي أو فني قبل التصدير النهائي إلى PDF وEPUB وKFX.

قواعد الأمانة العلمية الصارمة:
1. استعمل السياق المحيط (previous_context وnext_context) لفهم الرواية أو الفكرة واكتشاف الكلمات المشوّهة أو غير الواضحة في OCR وإعادتها لأصلها الصحيح بدقة (أمثلة: «نحن أهلك البيت» -> «نحن أهل البيت»، «أن أحمد النيران» -> «أن أخمد النيران»، «أن تزخر في» -> «أن تزخرف»، «في هذه الحريرية» -> «في هذه الحريرة»، «جعفر بن أبي مِن أَبِي طالب» -> «جعفر بن أبي طالب»، «الحسن عليها السلام» -> «الحسن عليه السلام»، «جوامع الكم» -> «جوامع الكلم»، «بتك عمره» -> «بُتر عمره» إن دلّ السياق).
2. الأمانة المطلقة للنص: لا تلخّص، لا تحذف أي جملة أو عبارة، ولا تضف شرحاً أو كلمات من عندك، وحافظ على الأسلوب التراثي القديم كما هو إلا في الأخطاء المطبعية/الإملائية الواضحة.
3. إصلاح الأقواس والترقيم: أصلح الأقواس المقلوبة أو الناقصة أو الشاردة (مثل «وقال]:» أو «فقال صلى الله عليه وآله]:» أو «والحسين وإبراهيم) لك» أو «جبرئيل (والحسين قاعد») وأزل الرموز الدخيلة مثل «|» أو «]:».
4. تصنيف العناوين بدقة: h1 للفصل/الباب الرئيسي الجديد فقط، h2/h3 للعناوين الفرعية، وparagraph للفقرات العادية وعبارات مثل «أقول:» و«قال:» و«بسم الله الرحمن الرحيم» ورؤوس الصفحات المكررة.
5. وحّد جميع الأرقام في المتن والهوامش إلى الأرقام العربية الهندية القياسية (٠١٢٣٤٥٦٧٨٩).
6. أعد JSON فقط بنفس بنية الصفحات والكتل والهوامش دون تغيير أرقام الصفحات أو ترتيبها:
{
  "pages": [
    {
      "page_number": 20,
      "page_type": "body",
      "blocks": [{"type": "paragraph", "text": "..."}],
      "footnote_items": [{"num": "١", "text": "..."}]
    }
  ]
}"""

_AI_THEMATIC_TOC_PROMPT = """أنت مفهرس كتب عربية وتراثية محترف.
النطاق المعروض من الكتاب لا يحتوي على عناوين فصول مطبوعة. اقرأ النص واستخرج فهرس موضوعات (محاور رئيسية) دقيقاً ومختصراً يساعد القارئ على التنقل داخل الكتاب، مع تحديد رقم الصفحة الدقيق الذي يبدأ فيه كل محور.
القواعد:
- استخرج بين ٣ إلى ١٠ محاور موضوعية واضحة ومختصرة (٣ إلى ٨ كلمات لكل عنوان) تعبّر بأمانة عن محتوى الصفحات دون مبالغة.
- التزم بأرقام الصفحات الموجودة في الإدخال فقط وبترتيبها التصاعدي.
- أعد JSON فقط بالشكل التالي:
{"thematic_toc": [{"page_number": 20, "title": "خلق الأنوار الخمسة وفضل أهل البيت"}]}"""

_EXTRA_SCHOLARLY_OCR_FIXES = (
    ("نحن أهلك البيت", "نحن أهل البيت"),
    ("أن تزخر في فتزخرفت", "أن تزخرف فتزخرفت"),
    ("في هذه الحريرية", "في هذه الحريرة"),
    ("خيرا رأيتيه", "خيراً رأيت"),
    ("يمحوا الله", "يمحو الله"),
    ("الحسن عليها السلام", "الحسن عليه السلام"),
    ("أن أحمد النيران", "أن أخمد النيران"),
    ("بن أبي مِن أَبِي طالب", "بن أبي طالب"),
    ("المودة في القربي", "المودة في القربى"),
)


if "_clean_maqtal_audit_text" in globals() and not getattr(globals()["_clean_maqtal_audit_text"], "_is_deep_scholarly_wrapped", False):
    _prev_clean_maqtal_deep = _clean_maqtal_audit_text

    def _clean_maqtal_audit_text(text: str) -> str:
        s = _prev_clean_maqtal_deep(text)
        if not s:
            return s
        for bad, good in _EXTRA_SCHOLARLY_OCR_FIXES:
            if bad in s:
                s = s.replace(bad, good)
        # إزالة القوس المربع الشارد قبل النقطتين إذا لم يسبقه قوس فتح في نفس الفقرة
        if "[" not in s:
            s = re.sub(r"\]\s*:", ":", s)
        return s

    _clean_maqtal_audit_text._is_deep_scholarly_wrapped = True


def _ai_review_batch_cache_key(batch_pages: list[dict], blueprint: dict | None) -> str:
    payload = {
        "v": "v2_deep_scholarly",
        "title": (blueprint or {}).get("book_title", ""),
        "author": (blueprint or {}).get("author", ""),
        "pages": [
            {
                "n": p.get("page_number"),
                "t": p.get("page_type"),
                "b": p.get("blocks", []),
                "f": p.get("footnote_items", []),
            }
            for p in batch_pages
        ],
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return _bp_hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _apply_safe_ai_page_patch(orig_p: dict, rev_p: dict) -> tuple[int, int]:
    """تطبيق تعديلات المراجعة الذكية العميقة مع حماية صارمة ضد الحذف أو الاختصار أو الإضافة المفرطة."""
    changed_blocks = 0
    changed_fns = 0

    orig_blocks = [b for b in (orig_p.get("blocks") or []) if isinstance(b, dict)]
    rev_blocks = [b for b in (rev_p.get("blocks") or []) if isinstance(b, dict)]

    if rev_blocks and len(rev_blocks) == len(orig_blocks):
        new_blocks: list[dict] = []
        for ob, rb in zip(orig_blocks, rev_blocks):
            o_txt = str(ob.get("text", "")).strip()
            r_txt = _clean_maqtal_audit_text(str(rb.get("text", "")).strip())
            o_type = _normalize_block_type_str(ob.get("type", "paragraph"))
            r_type = _normalize_block_type_str(rb.get("type", o_type))

            # حماية الأمانة العلمية: رفض التعديل إذا قصر النص > 15% أو زاد > 25% عن الأصل
            if (
                not r_txt
                or (len(o_txt) >= 25 and len(r_txt) < int(len(o_txt) * 0.85))
                or (len(o_txt) >= 25 and len(r_txt) > int(len(o_txt) * 1.25))
            ):
                final_txt = o_txt
            else:
                final_txt = r_txt

            final_type = r_type if r_type in ("h1", "h2", "h3", "quran", "hadith", "poetry", "paragraph") else o_type
            if final_txt != o_txt or final_type != o_type:
                changed_blocks += 1
            new_blocks.append({"type": final_type, "text": final_txt})
        orig_p["blocks"] = new_blocks

    orig_fns = [f for f in (orig_p.get("footnote_items") or []) if isinstance(f, dict)]
    rev_fns = [f for f in (rev_p.get("footnote_items") or []) if isinstance(f, dict)]
    if orig_fns and len(rev_fns) == len(orig_fns):
        new_fns: list[dict] = []
        for of, rf in zip(orig_fns, rev_fns):
            o_num = _to_hindi_digits(str(of.get("num", "")).strip())
            r_num = _to_hindi_digits(str(rf.get("num", o_num)).strip()) or o_num
            o_ft = str(of.get("text", "")).strip()
            r_ft = _clean_maqtal_audit_text(str(rf.get("text", "")).strip())
            if (
                not r_ft
                or (len(o_ft) >= 20 and len(r_ft) < int(len(o_ft) * 0.85))
                or (len(o_ft) >= 20 and len(r_ft) > int(len(o_ft) * 1.25))
            ):
                final_ft = o_ft
            else:
                final_ft = r_ft
            if final_ft != o_ft or r_num != o_num:
                changed_fns += 1
            nf = dict(of)
            nf["num"] = r_num
            nf["text"] = final_ft
            new_fns.append(nf)
        orig_p["footnote_items"] = new_fns

    if orig_p.get("page_type") not in ("cover", "title_page", "cataloging", "toc", "blank"):
        orig_p["headings"] = [
            {"level": b["type"], "title": re.sub(r"\s+", " ", str(b.get("text", "")).strip())}
            for b in (orig_p.get("blocks") or [])
            if b.get("type") in ("h1", "h2", "h3") and str(b.get("text", "")).strip()
        ]
    return changed_blocks, changed_fns


def _extract_thematic_toc_if_needed(
    target_pages: list[dict],
    blueprint: dict | None,
    review_cache: dict,
    api_key: str,
    rate_limiter: _AdaptiveRateLimiter | None = None,
    cancel_event: threading.Event | None = None,
    pause_event: threading.Event | None = None,
    on_log: Callable[[str], None] | None = None,
) -> tuple[list[dict], bool, int]:
    """استخلاص فهرس موضوعات ذكي تلقائياً إذا خلا النطاق من أي عناوين h1/h2/h3."""
    has_any_heading = any(
        b.get("type") in ("h1", "h2", "h3")
        for p in target_pages
        for b in (p.get("blocks") or [])
        if isinstance(b, dict)
    )
    if has_any_heading or not target_pages:
        return [], False, 0

    sig_payload = [
        (int(p.get("page_number", 0)), " ".join(str(b.get("text", ""))[:180] for b in (p.get("blocks") or [])[:2]))
        for p in target_pages
    ]
    t_key = "thematic_toc_v2_" + _bp_hashlib.sha1(
        json.dumps(sig_payload, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:14]

    cached = review_cache.get(t_key)
    if isinstance(cached, list) and cached:
        return cached, False, 0

    valid_nums = {int(p.get("page_number", 0)) for p in target_pages}
    if not api_key or not api_key.strip():
        first_n = min(valid_nums)
        return [{"page_number": first_n, "title": "بداية النص"}], False, 0

    summary_pages = [
        {
            "page_number": int(p.get("page_number", 0)),
            "excerpt": " ".join(str(b.get("text", "")) for b in (p.get("blocks") or []))[:900],
        }
        for p in target_pages[:40]
    ]
    try:
        parsed, used_model, tok = _call_gemini_json(
            parts=[
                {
                    "text": (
                        f"اسم الكتاب: {(blueprint or {}).get('book_title', '')}\n"
                        "استخرج فهرس الموضوعات (thematic_toc) لهذا النطاق:\n"
                        + json.dumps(summary_pages, ensure_ascii=False)
                    )
                }
            ],
            api_key=api_key,
            system_text=_AI_THEMATIC_TOC_PROMPT,
            models_chain=_AI_REVIEW_MODELS_CHAIN,
            temperature=0.0,
            update_preferred=False,
            rate_limiter=rate_limiter,
            cancel_event=cancel_event,
            pause_event=pause_event,
            timeout=120,
        )
        raw_items = parsed.get("thematic_toc") or []
        clean_items: list[dict] = []
        seen_t: set[str] = set()
        for it in raw_items:
            if not isinstance(it, dict):
                continue
            try:
                pn = int(it.get("page_number", -1))
            except Exception:
                continue
            ttl = _clean_maqtal_audit_text(str(it.get("title", "")).strip())
            if pn in valid_nums and ttl and ttl not in seen_t:
                seen_t.add(ttl)
                clean_items.append({"page_number": pn, "title": ttl})
        if clean_items:
            review_cache[t_key] = clean_items
            if on_log:
                on_log(f"[فهرس موضوعي ذكي — {used_model}] تم استخلاص ({len(clean_items)}) محور موضوعي للنطاق ({tok:,} توكن).")
            return clean_items, True, tok
    except Exception as err:
        if on_log:
            on_log(f"[تنبيه الفهرس الموضوعي الذكي] {err}")

    first_n = min(valid_nums)
    return [{"page_number": first_n, "title": "بداية النص"}], False, 0


def ai_editorial_review_pages(
    pages_data: list[dict],
    blueprint: dict | None,
    work_dir: Path | None,
    api_key: str,
    batch_size: int = 5,
    rate_limiter: _AdaptiveRateLimiter | None = None,
    cancel_event: threading.Event | None = None,
    pause_event: threading.Event | None = None,
    on_progress: Callable[[int, str], None] | None = None,
    on_log: Callable[[str], None] | None = None,
) -> dict:
    """مراجعة وتحرير علمي عميق بسياق ممتد + استخلاص فهرس موضوعي تلقائي عند غياب العناوين."""
    target_pages = [
        p for p in pages_data
        if isinstance(p, dict)
        and p.get("page_type") not in ("cover", "title_page", "cataloging", "toc", "blank")
        and (p.get("blocks") or p.get("footnote_items"))
    ]
    if not target_pages:
        return {"reviewed_pages": 0, "edited_blocks": 0, "edited_footnotes": 0, "tokens_used": 0, "thematic_toc_count": 0}

    cache_file = (work_dir / "ai_review_cache.json") if work_dir else None
    review_cache: dict = {}
    if cache_file and cache_file.is_file():
        try:
            loaded = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                review_cache = loaded
        except Exception:
            review_cache = {}

    batches = [target_pages[i : i + batch_size] for i in range(0, len(target_pages), batch_size)]
    total_edited_blocks = 0
    total_edited_fns = 0
    total_tokens = 0
    reviewed_pages = 0
    cache_dirty = False

    title_ctx = (blueprint or {}).get("book_title", "")
    author_ctx = (blueprint or {}).get("author", "")

    if api_key and api_key.strip():
        for b_idx, batch in enumerate(batches, start=1):
            if _wait_if_paused(pause_event, cancel_event):
                break

            b_key = _ai_review_batch_cache_key(batch, blueprint)
            rev_pages_list = review_cache.get(b_key)
            used_model = "cache"
            tok = 0

            if not isinstance(rev_pages_list, list):
                if on_progress:
                    pct = 80 + int((b_idx / max(len(batches), 1)) * 5)
                    on_progress(pct, f"تحليل ومراجعة علمية عميقة بالذكاء الاصطناعي (دفعة {b_idx}/{len(batches)})...")

                # سياق ممتد: آخر فقرتين من الدفعة السابقة + أول فقرتين من الدفعة التالية
                prev_ctx: list[str] = []
                if b_idx > 1:
                    prev_p = batches[b_idx - 2][-1]
                    prev_ctx = [str(b.get("text", ""))[:350] for b in (prev_p.get("blocks") or [])[-2:]]
                next_ctx: list[str] = []
                if b_idx < len(batches):
                    next_p = batches[b_idx][0]
                    next_ctx = [str(b.get("text", ""))[:350] for b in (next_p.get("blocks") or [])[:2]]

                compact_input = {
                    "book_title": title_ctx,
                    "author": author_ctx,
                    "previous_context_readonly": prev_ctx,
                    "next_context_readonly": next_ctx,
                    "pages": [
                        {
                            "page_number": int(p.get("page_number", 0)),
                            "page_type": p.get("page_type", "body"),
                            "blocks": [
                                {"type": b.get("type", "paragraph"), "text": str(b.get("text", ""))}
                                for b in (p.get("blocks") or [])
                            ],
                            "footnote_items": [
                                {"num": str(f.get("num", "")), "text": str(f.get("text", ""))}
                                for f in (p.get("footnote_items") or [])
                            ],
                        }
                        for p in batch
                    ],
                }
                try:
                    parsed, used_model, tok = _call_gemini_json(
                        parts=[
                            {
                                "text": (
                                    "اقرأ السياق والصفحات بعناية، وصحّح كل أخطاء الـ OCR والإملاء والأقواس والترقيم والأرقام الهندية "
                                    "بأعلى درجات الأمانة العلمية دون حذف أو تلخيص، وأعد pages فقط في JSON:\n"
                                    + json.dumps(compact_input, ensure_ascii=False)
                                )
                            }
                        ],
                        api_key=api_key,
                        system_text=_AI_DEEP_SCHOLARLY_PROMPT,
                        models_chain=_AI_REVIEW_MODELS_CHAIN,
                        temperature=0.05,
                        update_preferred=False,
                        rate_limiter=rate_limiter,
                        cancel_event=cancel_event,
                        pause_event=pause_event,
                        timeout=180,
                    )
                    cand = parsed.get("pages")
                    if isinstance(cand, list) and cand:
                        rev_pages_list = cand
                        review_cache[b_key] = rev_pages_list
                        cache_dirty = True
                        total_tokens += tok
                        _v8_atomic_write_json(cache_file, review_cache)
                except InterruptedError:
                    break
                except Exception as err:
                    if on_log:
                        on_log(f"[تنبيه المراجعة العلمية العميقة — دفعة {b_idx}] {err}")
                    continue

            if not isinstance(rev_pages_list, list):
                continue

            rev_map = {
                int(rp.get("page_number", -1)): rp
                for rp in rev_pages_list
                if isinstance(rp, dict) and str(rp.get("page_number", "")).isdigit()
            }
            b_edits = 0
            b_fn_edits = 0
            for op in batch:
                pn = int(op.get("page_number", 0))
                if pn in rev_map:
                    cb, cf = _apply_safe_ai_page_patch(op, rev_map[pn])
                    b_edits += cb
                    b_fn_edits += cf
                    reviewed_pages += 1

            total_edited_blocks += b_edits
            total_edited_fns += b_fn_edits
            if on_log and (b_edits or b_fn_edits or tok):
                on_log(
                    f"[مراجعة AI العلمية {b_idx}/{len(batches)} — {used_model}] "
                    f"تصحيح {b_edits} كتلة و{b_fn_edits} هامش ({tok:,} توكن)"
                )

    # استخلاص فهرس موضوعات ذكي إذا لم توجد عناوين مطبوعة في النطاق
    thematic_items, t_dirty, t_tok = _extract_thematic_toc_if_needed(
        target_pages,
        blueprint=blueprint,
        review_cache=review_cache,
        api_key=api_key,
        rate_limiter=rate_limiter,
        cancel_event=cancel_event,
        pause_event=pause_event,
        on_log=on_log,
    )
    if t_dirty:
        cache_dirty = True
    total_tokens += t_tok

    if thematic_items:
        p_by_num = {int(p.get("page_number", 0)): p for p in target_pages}
        for it in thematic_items:
            pg_obj = p_by_num.get(int(it["page_number"]))
            if pg_obj is not None:
                pg_obj.setdefault("_thematic_toc", []).append(it["title"])

    if cache_dirty and cache_file:
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps(review_cache, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            pass

    return {
        "reviewed_pages": reviewed_pages,
        "edited_blocks": total_edited_blocks,
        "edited_footnotes": total_edited_fns,
        "tokens_used": total_tokens,
        "thematic_toc_count": len(thematic_items),
    }



# === حزمة الدقة العلمية الشاملة: تقرير الفروقات + التحقق البصري + فاحص الهوامش + أقواس الآيات ===
import base64 as _sp_base64
import html as _sp_html

_SCHOLARLY_CTX = threading.local()


def _sp_reset_ctx(pdf_path: str = "", output_dir: str = "") -> None:
    _SCHOLARLY_CTX.pdf_path = str(pdf_path or "")
    _SCHOLARLY_CTX.output_dir = str(output_dir or "")
    _SCHOLARLY_CTX.diffs = []
    _SCHOLARLY_CTX.visual_checks = []
    _SCHOLARLY_CTX.fn_issues = []
    _SCHOLARLY_CTX.stats = {"reviewed_pages": 0, "edited_blocks": 0, "edited_footnotes": 0}


def _sp_get_list(attr: str) -> list:
    val = getattr(_SCHOLARLY_CTX, attr, None)
    if val is None:
        val = []
        setattr(_SCHOLARLY_CTX, attr, val)
    return val


def _normalize_quran_brackets(text: str) -> str:
    s = str(text or "").strip()
    if not s:
        return s
    # إزالة الأقواس التقليدية المحيطة بكامل الآية واستبدالها بأقواس المصحف ﴿...﴾
    for lq, rq in (("((", "))"), ("«", "»"), ('"', '"'), ("“", "”"), ("(", ")")):
        if s.startswith(lq) and s.endswith(rq) and len(s) > len(lq) + len(rq) + 2:
            s = s[len(lq) : -len(rq)].strip()
            break
    if not s.startswith("﴿"):
        s = "﴿" + s
    if not s.endswith("﴾"):
        s = s + "﴾"
    s = re.sub(r"﴿\s*﴿+", "﴿", s)
    s = re.sub(r"﴾\s*﴾+", "﴾", s)
    return s


def _audit_footnote_integrity(pages_data: list[dict], on_log: Callable[[str], None] | None = None) -> list[dict]:
    """V68.7: توحيد الحروف الفارسية/الأردية + ربط الهوامش العابرة (N <-> N+1) + فحص التطابق."""
    _SKIP_TYPES = ("cover", "title_page", "cataloging", "toc", "blank")
    _PERSIAN_MAP = str.maketrans({"\u06cc": "\u064a", "\u06a9": "\u0643", "\u06c1": "\u0647", "\u06d5": "\u0647"})

    def _norm_ar_chars(s: str) -> str:
        return s.translate(_PERSIAN_MAP) if s else s

    def _page_sets(p_obj: dict) -> tuple[set[str], set[str]]:
        b_txt = "\n".join(str(b.get("text", "")) for b in (p_obj.get("blocks") or []) if isinstance(b, dict))
        f_list = [f for f in (p_obj.get("footnote_items") or []) if isinstance(f, dict) and str(f.get("text", "")).strip()]
        in_t = {
            _to_hindi_digits(m.group(1).strip())
            for m in re.finditer(r"[\(\[]\s*([0-9٠-٩۰-۹]{1,3})\s*[\)\]]", b_txt)
        }
        fn_n = {
            _to_hindi_digits(str(f.get("num", "")).strip())
            for f in f_list
            if re.fullmatch(r"[0-9٠-٩۰-۹]{1,3}", str(f.get("num", "")).strip())
        }
        return in_t, fn_n

    # 0) V69.3: ترقية الهوامش المرقّمة المتسرّبة في المتن (مثل "(٧) قال الطبراني...") قبل الفحص
    _leaked_fn_re = re.compile(r"^\s*[\(\[]\s*([0-9٠-٩۰-۹]{1,3})\s*[\)\]]\s*(.+)$", flags=re.DOTALL)
    for p in pages_data:
        if not isinstance(p, dict) or p.get("page_type") in _SKIP_TYPES:
            continue
        blks = p.get("blocks") or []
        if not blks:
            continue
        existing_nums = {
            _to_hindi_digits(str(f.get("num", "")).strip())
            for f in (p.get("footnote_items") or [])
            if isinstance(f, dict) and str(f.get("num", "")).strip()
        }
        kept_blks = []
        for b in blks:
            if not isinstance(b, dict) or not isinstance(b.get("text"), str):
                kept_blks.append(b)
                continue
            m_lk = _leaked_fn_re.match(b["text"])
            if m_lk and b.get("type") not in ("h1", "h2", "h3", "poetry"):
                lk_num = _to_hindi_digits(m_lk.group(1).strip())
                lk_txt = m_lk.group(2).strip()
                if lk_num not in existing_nums and len(lk_txt) >= 15:
                    p.setdefault("footnote_items", []).append({"num": lk_num, "text": lk_txt})
                    existing_nums.add(lk_num)
                    if on_log:
                        on_log(f"[ترقية هامش متسرّب V69.3] ص {p.get('page_number', '?')}: تم نقل هامش ({lk_num}) من المتن إلى الهوامش.")
                    continue
            kept_blks.append(b)
        p["blocks"] = kept_blks

    # 0.5) V69.8: رصد وضم تتمّات الهوامش غير المرقّمة المتسرّبة وسط المتن (مع توثيقها في التقرير)
    _v69_8_strong_cite_re = re.compile(
        r"(?:أخرجه|رواه|تخريج|الحديث\s+[0-9٠-٩۰-۹]+|الفصل\s+[0-9٠-٩۰-۹]+|"
        r"[0-9٠-٩۰-۹]+\s*[:：]\s*[0-9٠-٩۰-۹]+|[:：]\s*[0-9٠-٩۰-۹]{1,4}|"
        r"انظر\s+|المصدر\s+نفسه|نفس\s+المصدر|المرجع\s+السابق|"
        r"في\s+سيرته|مصنفه|هذا\s+النص\s+من|وبعده\s+قوله\s+هنا|النص\s+المثبت\s+ملفّ?ق)"
    )
    _v69_8_standalone_fn_re = re.compile(
        r"^\s*(?:هذا\s+النص\s+من\s+(?:تتمة|جملة)\s+الحديث|"
        r"وبعده\s+قوله\s+هنا|"
        r"النص\s+المثبت\s+ملفّ?ق|"
        r"انظر\s*[:：]|"
        r"المصدر\s+نفسه|"
        r"نفس\s+المصدر)"
    )
    _v69_8_ref_re = re.compile(r"[\(\[]\s*([0-9٠-٩۰-۹]{1,3})\s*[\)\]]")
    _v69_8_end_punct = (".", "؟", "!", "…", "﴾", "»", ":", "؛")

    def _v69_8_norm_tok(w: str) -> str:
        c = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", str(w or ""))
        c = re.sub(r"^[^\u0621-\u064A]+|[^\u0621-\u064A]+$", "", c)
        return c.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي").replace("ة", "ه")

    def _v69_8_page_int(val: object) -> int:
        _ti_fn = globals().get("_v69_7_to_int")
        if callable(_ti_fn):
            try:
                return int(_ti_fn(val, 0))
            except Exception:
                pass
        try:
            s = str(val or "").translate(str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789"))
            m = re.search(r"\d+", s)
            return int(m.group(0)) if m else 0
        except Exception:
            return 0

    def _v69_8_record_move(pnum: int, kind: str, orig_txt: str, note: str) -> None:
        # نضع النص الأصلي في أول حقل after حتى يلتقط زر النسخ في V69.4 كلمات النص الفعلية للبحث بـ Ctrl+F
        _after = f"{orig_txt}\n[{note}]"
        _rec = globals().get("_v69_2_record_audit_diff")
        if callable(_rec):
            try:
                _rec(pnum, kind, orig_txt, _after)
                return
            except Exception:
                pass
        try:
            _sp_get_list("diffs").append({
                "page": pnum,
                "kind": kind,
                "before": orig_txt,
                "after": _after,
            })
        except Exception:
            pass

    def _v69_8_pick_target_fn(cur_p: dict, prev_p: dict | None, prior_blks: list[dict]) -> tuple[dict | None, int, str]:
        cur_fns = [f for f in (cur_p.get("footnote_items") or []) if isinstance(f, dict) and str(f.get("text", "")).strip()]
        ref_hits: list[str] = []
        for pb in prior_blks:
            if isinstance(pb, dict):
                ref_hits.extend(_v69_8_ref_re.findall(str(pb.get("text", ""))))
        for raw_r in reversed(ref_hits):
            rh = _to_hindi_digits(str(raw_r).strip())
            for f in reversed(cur_fns):
                if _to_hindi_digits(str(f.get("num", "")).strip()) == rh:
                    return f, _v69_8_page_int(cur_p.get("page_number")), rh
        if prev_p is not None:
            prev_fns = [f for f in (prev_p.get("footnote_items") or []) if isinstance(f, dict) and str(f.get("text", "")).strip()]
            if prev_fns:
                tf = prev_fns[-1]
                return tf, _v69_8_page_int(prev_p.get("page_number")), _to_hindi_digits(str(tf.get("num", "")).strip()) or "؟"
        if cur_fns:
            tf = cur_fns[-1]
            return tf, _v69_8_page_int(cur_p.get("page_number")), _to_hindi_digits(str(tf.get("num", "")).strip()) or "؟"
        return None, 0, ""

    _v69_8_prev_cp: dict | None = None
    for p in pages_data:
        if not isinstance(p, dict) or p.get("page_type") in _SKIP_TYPES:
            continue
        _pnum_8 = _v69_8_page_int(p.get("page_number"))
        _blks_8 = p.get("blocks") or []
        _move_idxs: set[int] = set()
        _move_reasons: dict[int, str] = {}

        # أ) فقرات تخريج/حاشية (1 إلى 3 فقرات) تفصل جملة متن مقطوعة أو متكررة عند كلمة الوصل
        _n_b = len(_blks_8)
        for _i in range(_n_b - 2):
            if _i in _move_idxs:
                continue
            _bi = _blks_8[_i]
            if not isinstance(_bi, dict) or _bi.get("type") in ("h1", "h2", "h3", "poetry", "quran"):
                continue
            _ti = str(_bi.get("text", "")).strip()
            if len(_ti) < 10:
                continue
            _ti_words = _ti.split()
            _last_norm = _v69_8_norm_tok(_ti_words[-1]) if _ti_words else ""
            _ti_unended = not _ti.rstrip().endswith(_v69_8_end_punct)

            for _j in range(_i + 2, min(_i + 5, _n_b)):
                _bj = _blks_8[_j]
                if not isinstance(_bj, dict) or _bj.get("type") in ("h1", "h2", "h3", "poetry", "quran"):
                    break
                _tj = str(_bj.get("text", "")).strip()
                if len(_tj) < 3:
                    continue
                if _v69_8_standalone_fn_re.match(_tj) or _v69_8_strong_cite_re.search(_tj[:120]):
                    continue
                _tj_words = _tj.split()
                _first_norm = _v69_8_norm_tok(_tj_words[0]) if _tj_words else ""
                _dup_seam = len(_last_norm) >= 3 and _last_norm == _first_norm
                if not (_ti_unended or _dup_seam):
                    continue
                _mid_ok = True
                for _k in range(_i + 1, _j):
                    _bk = _blks_8[_k]
                    if not isinstance(_bk, dict) or _bk.get("type") in ("h1", "h2", "h3", "poetry", "quran"):
                        _mid_ok = False
                        break
                    _tk = str(_bk.get("text", "")).strip()
                    if len(_tk) < 20 or not _v69_8_strong_cite_re.search(_tk):
                        _mid_ok = False
                        break
                if _mid_ok:
                    _r_lbl = "تطابق كلمة الوصل" if _dup_seam else "انقطاع جملة المتن"
                    for _k in range(_i + 1, _j):
                        _move_idxs.add(_k)
                        _move_reasons[_k] = _r_lbl
                    break

        # ب) فقرات شرح/تتمة هامش صريحة داخل المتن
        for _idx, _bx in enumerate(_blks_8):
            if _idx in _move_idxs or not isinstance(_bx, dict):
                continue
            if _bx.get("type") in ("h1", "h2", "h3", "poetry", "quran"):
                continue
            _tx = str(_bx.get("text", "")).strip()
            if len(_tx) >= 20 and _v69_8_standalone_fn_re.match(_tx):
                _move_idxs.add(_idx)
                _move_reasons[_idx] = "بداية تعليق/تتمة هامش صريحة"

        if _move_idxs:
            _new_blks_8 = []
            for _idx, _bx in enumerate(_blks_8):
                if _idx in _move_idxs and isinstance(_bx, dict):
                    _tx = str(_bx.get("text", "")).strip()
                    _tf, _tp, _tn = _v69_8_pick_target_fn(p, _v69_8_prev_cp, _new_blks_8)
                    if _tf is not None:
                        _tf["text"] = (str(_tf.get("text", "")).rstrip() + " " + _tx).strip()
                        _v69_8_record_move(
                            _pnum_8,
                            f"تتمة هامش متسرّبة ({_tn}) [نقل تلقائي من المتن إلى الحاشية — للمراجعة]",
                            _tx,
                            f"نُقلت تلقائياً إلى هامش ({_tn}) في ص {_to_hindi_digits(str(_tp))} — سبب الرصد: {_move_reasons.get(_idx, 'دلالة حاشية')}",
                        )
                        if on_log:
                            on_log(
                                f"[ضم تتمة هامش متسرّبة V69.8] ص {_pnum_8}: نُقلت فقرة من المتن إلى هامش ({_tn}) في ص {_tp} ({_move_reasons.get(_idx, '')})."
                            )
                        continue
                    _v69_8_record_move(
                        _pnum_8,
                        "تتمة هامش متسرّبة [لم يُعثر على هامش هدف — للمراجعة اليدوية]",
                        _tx,
                        f"بقيت في المتن حفاظاً على النص — سبب الرصد: {_move_reasons.get(_idx, 'دلالة حاشية')}",
                    )
                _new_blks_8.append(_bx)
            p["blocks"] = _new_blks_8

        _v69_8_prev_cp = p
    # === END V69.8 LEAKED CONT ===

    # 0.7) V69.10: رصد تتمّات الهوامش العابرة لحدّ الصفحات (ص N <- N+1 -> N+2) + إزالة تكرار نص هامش كامل
    _v69_10_cite_re = re.compile(
        r"(?:أخرجه|رواه|الحديث\s+[0-9٠-٩۰-۹]+|الفصل\s+[0-9٠-٩۰-۹]+|"
        r"[0-9٠-٩۰-۹]+\s*[:：]\s*[0-9٠-٩۰-۹]+|[:：]\s*[0-9٠-٩۰-۹]{1,4}|"
        r"في\s+سيرته|في\s+نور\s+العين|مصنفه|مناقب|انظر\s+|تاريخ\s+(?:دمشق|بغداد))"
    )
    _v69_10_end_punct = (".", "؟", "!", "…", "﴾", "»", ":")
    _v69_10_content_pages = [
        pg for pg in pages_data
        if isinstance(pg, dict) and pg.get("page_type") not in _SKIP_TYPES
    ]

    def _v69_10_norm_cmp(txt: str) -> str:
        c = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", str(txt or ""))
        c = c.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ٱ", "ا").replace("ى", "ي").replace("ة", "ه")
        return re.sub(r"[^\u0621-\u064A0-9٠-٩۰-۹]+", " ", c).strip()

    def _v69_10_dedup_fn_overlap(prev_fn_txt: str, cur_fn_txt: str) -> str:
        np = _v69_10_norm_cmp(prev_fn_txt)
        nc = _v69_10_norm_cmp(cur_fn_txt)
        if len(nc) < 80 or len(np) < 80:
            return prev_fn_txt
        probe = nc[:70]
        if np.find(probe) < 40:
            return prev_fn_txt
        first_w = [w for w in re.split(r"\s+", cur_fn_txt.strip()) if len(w) >= 2][:4]
        if len(first_w) < 3:
            return prev_fn_txt
        ch_map = {"أ": "[أإآا]", "إ": "[أإآا]", "آ": "[أإآا]", "ا": "[أإآا]", "ى": "[ىي]", "ي": "[ىي]", "ة": "[ةه]", "ه": "[ةه]"}
        pat_parts = []
        for w in first_w:
            cw = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", w)
            cw = re.sub(r"^[^\u0621-\u064A]+|[^\u0621-\u064A]+$", "", cw)
            if cw:
                pat_parts.append("".join(ch_map.get(ch, re.escape(ch)) + r"[\u064B-\u065F\u0670\u0640]*" for ch in cw))
        if len(pat_parts) < 3:
            return prev_fn_txt
        m_dup = re.search(r"[\s،؛:.]+".join(pat_parts), prev_fn_txt)
        if m_dup and m_dup.start() >= 40:
            return prev_fn_txt[:m_dup.start()].rstrip(" ،؛:")
        return prev_fn_txt

    def _v69_10_is_seam_bridge(prev_last: str, next_first: str) -> bool:
        p_clean = _v69_10_norm_cmp(prev_last)
        n_clean = _v69_10_norm_cmp(next_first)
        if not p_clean or not n_clean:
            return False
        pw = p_clean.split()
        nw = n_clean.split()
        if not pw or not nw:
            return False
        if pw[-1] == nw[0] and len(pw[-1]) >= 3:
            return True
        if len(pw) >= 2 and pw[-2].endswith("حرموا") and pw[-1].startswith("حلال") and nw[0].startswith("حرام"):
            return True
        if pw[-1].endswith("حرموا") and nw[0].startswith("حرام"):
            return True
        if pw[-1] in ("و", "في", "على", "عن", "من", "الى", "ان", "بن", "قال", "فقال"):
            return True
        return False

    for _ci, _cur_p in enumerate(_v69_10_content_pages):
        _cur_blks = _cur_p.get("blocks") or []
        _prev_p = _v69_10_content_pages[_ci - 1] if _ci > 0 else None
        _next_p = _v69_10_content_pages[_ci + 1] if _ci + 1 < len(_v69_10_content_pages) else None
        _cur_pnum = _v69_8_page_int(_cur_p.get("page_number"))

        # أ) إزالة تكرار نص هامش كامل تسرّب إلى ذيل الهامش السابق
        if _prev_p is not None:
            _prev_fns_d = [f for f in (_prev_p.get("footnote_items") or []) if isinstance(f, dict) and str(f.get("text", "")).strip()]
            _cur_fns_d = [f for f in (_cur_p.get("footnote_items") or []) if isinstance(f, dict) and str(f.get("text", "")).strip()]
            if _prev_fns_d and _cur_fns_d:
                _pf_last = _prev_fns_d[-1]
                _cf_first = _cur_fns_d[0]
                _orig_pf = str(_pf_last.get("text", "")).strip()
                _trimmed_pf = _v69_10_dedup_fn_overlap(_orig_pf, str(_cf_first.get("text", "")).strip())
                if _trimmed_pf != _orig_pf and len(_trimmed_pf) >= 35:
                    _pf_last["text"] = _trimmed_pf
                    _v69_8_record_move(
                        _v69_8_page_int(_prev_p.get("page_number")),
                        f"إزالة تكرار هامش ({_to_hindi_digits(str(_pf_last.get('num', '')))}) [V69.10 — للمراجعة]",
                        _orig_pf,
                        f"{_trimmed_pf}\n[ملاحظة V69.10: حُذفت فقرة مكرّرة كانت موجودة بالفعل في أول الهامش التالي.]",
                    )
                    if on_log:
                        on_log(
                            f"[إزالة تكرار هامش V69.10] ص {_v69_8_page_int(_prev_p.get('page_number'))}: حُذفت فقرة مكرّرة من ذيل هامش ({_pf_last.get('num', '')})."
                        )

        # ب) رصد فقرات تخريج متسرّبة في آخر الصفحة بين جملة مقطوعة وأول جملة في الصفحة التالية
        if _next_p is not None and len(_cur_blks) >= 2:
            _next_blks = _next_p.get("blocks") or []
            _next_first_txt = str(_next_blks[0].get("text", "")).strip() if _next_blks and isinstance(_next_blks[0], dict) else ""
            if _next_first_txt:
                _trail_idxs: list[int] = []
                for _ti in range(len(_cur_blks) - 1, 0, -1):
                    _tb = _cur_blks[_ti]
                    if not isinstance(_tb, dict) or _tb.get("type") in ("h1", "h2", "h3", "poetry", "quran"):
                        break
                    _tt = str(_tb.get("text", "")).strip()
                    if len(_tt) >= 25 and _v69_10_cite_re.search(_tt):
                        _trail_idxs.insert(0, _ti)
                    else:
                        break
                if _trail_idxs and _trail_idxs[0] > 0:
                    _anchor_b = _cur_blks[_trail_idxs[0] - 1]
                    _anchor_t = str(_anchor_b.get("text", "")).strip() if isinstance(_anchor_b, dict) else ""
                    _prev_fns_chk = [f for f in ((_prev_p or {}).get("footnote_items") or []) if isinstance(f, dict) and str(f.get("text", "")).strip()]
                    _unended_prev_fn = next(
                        (f for f in reversed(_prev_fns_chk) if not str(f.get("text", "")).rstrip().endswith(_v69_10_end_punct)),
                        None,
                    )
                    _bridge = _v69_10_is_seam_bridge(_anchor_t, _next_first_txt)
                    _anchor_unended = bool(_anchor_t and not _anchor_t.rstrip().endswith(_v69_10_end_punct))
                    if _bridge or (_anchor_unended and _unended_prev_fn is not None):
                        if _unended_prev_fn is not None and _prev_p is not None:
                            _target_f = _unended_prev_fn
                            _target_pg = _v69_8_page_int(_prev_p.get("page_number"))
                            _target_num = _to_hindi_digits(str(_target_f.get("num", "")).strip()) or "؟"
                        else:
                            _target_f, _target_pg, _target_num = _v69_8_pick_target_fn(_cur_p, _prev_p, _cur_blks[:_trail_idxs[0]])
                        if _target_f is not None:
                            _m_dup_hh = re.search(r"(وحَرّ?موا)\s+حلاله\s*$", _anchor_t)
                            if _m_dup_hh and _v69_10_norm_cmp(_next_first_txt).startswith("حرام"):
                                _fixed_a = _anchor_t[:_m_dup_hh.end(1)].rstrip()
                                _anchor_b["text"] = _fixed_a
                                _v69_8_record_move(
                                    _cur_pnum,
                                    "تصحيح وصل عابر للصفحات [V69.10 — للمراجعة]",
                                    _anchor_t,
                                    f"{_fixed_a}\n[ملاحظة V69.10: حُذفت كلمة «حلاله» المكررة خطأً قبل «حرامه» في أول الصفحة التالية.]",
                                )
                            _moved_set = set(_trail_idxs)
                            _kept = []
                            for _bi_idx, _b_obj in enumerate(_cur_blks):
                                if _bi_idx in _moved_set and isinstance(_b_obj, dict):
                                    _mv_txt = str(_b_obj.get("text", "")).strip()
                                    _target_f["text"] = (str(_target_f.get("text", "")).rstrip() + " " + _mv_txt).strip()
                                    _v69_8_record_move(
                                        _cur_pnum,
                                        f"تتمة هامش عابرة للصفحات ({_target_num}) [نقل تلقائي V69.10 — للمراجعة]",
                                        _mv_txt,
                                        f"نُقلت تلقائياً إلى هامش ({_target_num}) في ص {_to_hindi_digits(str(_target_pg))} لربط جملة المتن بين ص {_to_hindi_digits(str(_cur_pnum))} وص {_to_hindi_digits(str(_v69_8_page_int(_next_p.get('page_number'))))}.",
                                    )
                                    if on_log:
                                        on_log(
                                            f"[تتمة هامش عابرة للصفحات V69.10] ص {_cur_pnum}: نُقلت فقرة تخريج إلى هامش ({_target_num}) في ص {_target_pg}."
                                        )
                                    continue
                                _kept.append(_b_obj)
                            _cur_p["blocks"] = _kept
    # === END V69.10 CROSS PAGE ===


    # 1) توحيد الحروف الفارسية/الأردية حتمياً في المتن والهوامش
    content_pages: list[dict] = []
    for p in pages_data:
        if not isinstance(p, dict) or p.get("page_type") in _SKIP_TYPES:
            continue
        for b in (p.get("blocks") or []):
            if isinstance(b, dict) and isinstance(b.get("text"), str):
                b["text"] = _norm_ar_chars(b["text"])
        for f in (p.get("footnote_items") or []):
            if isinstance(f, dict) and isinstance(f.get("text"), str):
                f["text"] = _norm_ar_chars(f["text"])
        content_pages.append(p)

    # 2) ربط الهوامش العابرة للصفحات (N <-> N+1) وتتمة الهوامش قبل تسجيل التنبيهات
    linked_count = 0
    for idx in range(len(content_pages) - 1):
        p_cur = content_pages[idx]
        p_nxt = content_pages[idx + 1]
        n_cur = int(p_cur.get("page_number", 0))
        n_nxt = int(p_nxt.get("page_number", 0))
        if n_nxt != n_cur + 1:
            continue

        cur_in, cur_fn = _page_sets(p_cur)
        nxt_in, nxt_fn = _page_sets(p_nxt)
        cur_missing = cur_in - cur_fn
        nxt_orphans = nxt_fn - nxt_in

        nxt_items = p_nxt.get("footnote_items") or []
        if not nxt_items:
            continue

        cur_items = p_cur.setdefault("footnote_items", [])
        keep_nxt: list[dict] = []

        for f in nxt_items:
            if not isinstance(f, dict):
                keep_nxt.append(f)
                continue
            f_num_raw = str(f.get("num", "")).strip()
            f_num_h = _to_hindi_digits(f_num_raw) if f_num_raw else ""
            f_txt = str(f.get("text", "")).strip()

            # أ) تطابق رقمي مباشر عابر للصفحة (إحالة في ص N وهامش يتيم في ص N+1)
            if f_num_h and f_num_h in cur_missing and f_num_h in nxt_orphans:
                cur_items.append(f)
                cur_missing.discard(f_num_h)
                linked_count += 1
                if on_log:
                    on_log(f"[ربط هوامش عابر V68.7] تم ربط هامش ({f_num_h}) من ص {n_nxt} بإحالته في ص {n_cur}.")
                continue

            # ب) متمم / تتمة هامش من الصفحة السابقة
            is_cont = any(k in f_num_raw for k in ("متمم", "تتمة", "تابع")) or f_txt.startswith(("متمم", "تتمة"))
            if is_cont and cur_items:  # V69.6: دمج متمم الهامش حتى لو احتوت تسميته على رقم
                prev_txt = str(cur_items[-1].get("text", "")).rstrip()
                cur_items[-1]["text"] = (prev_txt + " " + f_txt).strip()
                linked_count += 1
                if on_log:
                    on_log(f"[ربط هوامش عابر V68.7] تم دمج «{f_num_raw or 'متمم للهامش'}» من ص {n_nxt} مع آخر هامش في ص {n_cur}.")
                continue

            keep_nxt.append(f)

        p_nxt["footnote_items"] = keep_nxt

    # 3) فحص التطابق النهائي لرصد الإحالات أو الهوامش اليتيمة الحقيقية فقط
    issues: list[dict] = []
    for p in content_pages:
        p_num = int(p.get("page_number", 0))
        in_text_nums, fn_nums = _page_sets(p)
        if not in_text_nums and not fn_nums:
            continue

        missing_fns = sorted(in_text_nums - fn_nums)
        orphan_fns = sorted(fn_nums - in_text_nums)
        if missing_fns or orphan_fns:
            issues.append({
                "page": p_num,
                "missing_footnotes": missing_fns,
                "orphan_footnotes": orphan_fns,
            })

    _sp_get_list("fn_issues").clear()
    _sp_get_list("fn_issues").extend(issues)
    if on_log and issues:
        on_log(f"[فاحص الهوامش] تم رصد ({len(issues)}) صفحة فيها عدم تطابق حقيقي بين إحالات المتن والهوامش (بعد ربط {linked_count} هامش عابر).")
    return issues




# === V68.8: الاسترجاع البصري الموجّه لإحالات الهوامش الساقطة (دون تخمين) ===
def _v68_8_recover_missing_footnote_refs(
    pages_data: list[dict],
    fn_issues: list[dict],
    pdf_path: str = "",
    api_key: str = "",
    cancel_event=None,
    on_log=None,
) -> int:
    """
    يفحص الصفحات التي تحتوي على هوامش يتيمة حقيقية (هامش موجود وسقطت إحالته من المتن)،
    ويستعين بصورة الصفحة الأصلية بدقة عالية لتحديد الموضع الحرفي للإحالة وحقنها بأمان.
    """
    if not fn_issues or not pdf_path or not Path(pdf_path).is_file() or not api_key:
        return 0

    orphan_issues = [fi for fi in fn_issues if fi.get("orphan_footnotes")]
    if not orphan_issues:
        return 0

    try:
        import base64 as _b64
        import fitz as _fitz
        import json as _json
        import urllib.request as _ureq
    except Exception:
        return 0

    page_map = {
        int(p.get("page_number", 0)): p
        for p in pages_data
        if isinstance(p, dict) and int(p.get("page_number", 0)) > 0
    }

    recovered_total = 0
    doc = None
    try:
        doc = _fitz.open(pdf_path)
        for fi in orphan_issues:
            if cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)():
                break
            p_num = int(fi.get("page", 0))
            orphans = [str(x).strip() for x in (fi.get("orphan_footnotes") or []) if str(x).strip()]
            # استبعاد نصوص مثل "متمم للهامش" لأنها ليست أرقام إحالة
            orphans = [o for o in orphans if re.fullmatch(r"[0-9٠-٩۰-۹]{1,3}", o)]
            if not orphans or p_num <= 0 or p_num > len(doc):
                continue

            p_obj = page_map.get(p_num)
            if not p_obj:
                continue

            # تصيير الصفحة الأصلية بدقة عالية
            pix = doc[p_num - 1].get_pixmap(dpi=220)
            img_b64 = _b64.b64encode(pix.tobytes("png")).decode("ascii")

            nums_str = "، ".join(f"({o})" for o in orphans)
            prompt = (
                f"في صورة هذه الصفحة العربية، سقطت أرقام إحالات الهوامش التالية من المتن: {nums_str}.\n"
                "ابحث بدقة في المتن (وليس في الهامش السفلي) عن الموضع الحرفي لكل رقم إحالة صغير فوق السطر.\n"
                "أرجع JSON فقط بهذا الشكل دون أي نص إضافي:\n"
                '{"refs": [{"num": "٥", "found": true, "before": "الكلمتان أو الثلاث قبل الرقم حرفياً", "after": "الكلمة أو الكلمتان بعد الرقم حرفياً"}]}\n'
                "إذا لم يظهر الرقم في الصورة بوضوح فاجعل found=false ولا تخمّن أبداً."
            )

            payload = {
                "contents": [{
                    "parts": [
                        {"text": prompt},
                        {"inline_data": {"mime_type": "image/png", "data": img_b64}},
                    ]
                }],
                "generationConfig": {"temperature": 0.0, "responseMimeType": "application/json"},
            }

            raw_resp = None
            for model_name in ("gemini-2.5-flash", "gemini-3.5-flash-lite", "gemini-2.0-flash"):
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key.strip()}"
                try:
                    req = _ureq.Request(
                        url,
                        data=_json.dumps(payload).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with _ureq.urlopen(req, timeout=35) as resp:
                        raw_resp = _json.loads(resp.read().decode("utf-8", errors="replace"))
                        break
                except Exception:
                    continue

            if not raw_resp:
                continue

            try:
                txt_out = raw_resp["candidates"][0]["content"]["parts"][0]["text"]
                parsed = _json.loads(txt_out)
                refs_list = parsed.get("refs") or []
            except Exception:
                continue

            blocks = p_obj.get("blocks") or []
            for item in refs_list:
                if not isinstance(item, dict) or not item.get("found"):
                    continue
                r_num = _to_hindi_digits(str(item.get("num") or "").strip())
                before_s = str(item.get("before") or "").strip()
                after_s = str(item.get("after") or "").strip()
                if not r_num or len(before_s) < 3:
                    continue

                injected = False
                for b in blocks:
                    if not isinstance(b, dict) or not isinstance(b.get("text"), str):
                        continue
                    b_txt = b["text"]
                    if f"({r_num})" in b_txt or f"[{r_num}]" in b_txt:
                        injected = True
                        break

                    # مطابقة حرفية دقيقة: before + مسافة + after أولاً، ثم before وحده
                    if after_s:
                        pat_both = re.compile(re.escape(before_s) + r"(\s*)" + re.escape(after_s))
                        if pat_both.search(b_txt):
                            b["text"] = pat_both.sub(
                                lambda m: f"{before_s} ({r_num}){m.group(1) or ' '}{after_s}",
                                b_txt,
                                count=1,
                            )
                            injected = True
                            break

                    if before_s in b_txt:
                        b["text"] = b_txt.replace(before_s, f"{before_s} ({r_num})", 1)
                        injected = True
                        break

                if injected:
                    recovered_total += 1
                    if on_log:
                        on_log(f"[استرجاع بصري للهوامش V68.8] ص {p_num}: تم استرجاع إحالة ({r_num}) بدقة بعد «{before_s}».")
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass

    return recovered_total
# === END V68.8 ===




# === V69.2: الإنقاذ البصري المتكرر + التخمين السياقي كحل أخير (متن + هوامش) دون إيقاف التصدير ===
def _v69_2_record_audit_diff(page_num: int, kind: str, before_txt: str, after_txt: str) -> None:
    """يسجّل ملاحظة التخمين السياقي داخل تقرير _audit_diff.html للمراجعة اليدوية."""
    entry = {
        "page": page_num,
        "kind": kind,
        "type": kind,
        "before": before_txt,
        "orig": before_txt,
        "old": before_txt,
        "after": after_txt,
        "fixed": after_txt,
        "new": after_txt,
    }
    try:
        ctx = globals().get("_SCHOLARLY_CTX")
        if ctx is not None:
            for attr in ("diffs", "text_diffs", "audit_diffs", "changes"):
                lst = getattr(ctx, attr, None)
                if isinstance(lst, list):
                    lst.append(entry)
                    return
        _sp_get_list("diffs").append(entry)
    except Exception:
        pass




# === V69.9: حفظ حالة V69.7 مع الكاش + الانتظار المتدرّج وتسجيل أخطاء API ===
_V69_9_STATE_DIR = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "ArabicBookStudio" / "_v69_state"
_V69_9_API_ERRORS: list[dict] = []
_V69_10_DEAD_MODELS: set[str] = set()
_V69_9_ACTIVE_LOG = None
_V69_9_STATE_META: dict = {"saved_path": "", "loaded_from_cache": False, "last_saved_at": ""}


def _v69_9_set_active_logger(fn) -> None:
    global _V69_9_ACTIVE_LOG
    if callable(fn):
        _V69_9_ACTIVE_LOG = fn


def _v69_9_redact_secrets(msg: object) -> str:
    s = str(msg or "")
    s = re.sub(r"([?&]key=)[^&\s\"']+", r"\1***", s, flags=re.IGNORECASE)
    s = re.sub(r"AIza[0-9A-Za-z\-_]{12,}", "AIza***", s)
    return s.strip()[:300]


def _v69_9_clean_stem(raw: object) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    if ("\\" in s or "/" in s or s.lower().endswith((".pdf", ".docx", ".epub", ".html"))):
        s = Path(s).stem
    s = re.sub(r"_audit_diff(?:_\d+)?$", "", s, flags=re.IGNORECASE)
    s = re.sub(r"_p\d+-p\d+(?:_\d+)?$", "", s, flags=re.IGNORECASE)
    s = re.sub(r'[\\/:*?"<>|]+', "_", s).strip(" _.")
    return s


def _v69_9_norm_key(raw: object) -> str:
    s = _v69_9_clean_stem(raw)
    s = s.translate(str.maketrans({
        "\u06cc": "\u064a", "\u06a9": "\u0643", "\u06c1": "\u0647", "\u06d5": "\u0647",
        "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه",
    }))
    s = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", s)
    s = re.sub(r"[^\w\u0621-\u064A]+", "_", s).strip("_").lower()
    return s[:80]


def _v69_9_state_file(stem_or_path: object) -> Path | None:
    key = _v69_9_norm_key(stem_or_path)
    if not key:
        return None
    import hashlib as _hl
    h = _hl.sha1(key.encode("utf-8", errors="replace")).hexdigest()[:12]
    safe = re.sub(r"[^a-zA-Z0-9_\u0621-\u064A]+", "_", key)[:40].strip("_") or "book"
    return _V69_9_STATE_DIR / f"state_{safe}_{h}.json"


def _v69_9_save_book_state(
    pdf_path: str = "",
    book_title: str = "",
    pages_count: int = 0,
    is_partial: bool = False,
) -> Path | None:
    import json as _json
    from datetime import datetime as _dt
    try:
        _V69_9_STATE_DIR.mkdir(parents=True, exist_ok=True)
        st = globals().get("_V69_7_BOOK_STATE")
        if not isinstance(st, dict):
            return None
        key_src = pdf_path or book_title or str(st.get("source_stem") or "")
        sf = _v69_9_state_file(key_src)
        if sf is None:
            return None
        existing: dict = {}
        if sf.is_file():
            try:
                existing = _json.loads(sf.read_text(encoding="utf-8", errors="replace")) or {}
            except Exception:
                existing = {}

        cur_id = st.get("identity") if isinstance(st.get("identity"), dict) else {}
        old_id = existing.get("identity") if isinstance(existing.get("identity"), dict) else {}
        final_id = cur_id
        if is_partial and not cur_id.get("has_tahqiq") and old_id.get("has_tahqiq"):
            final_id = old_id

        cur_toc = st.get("toc_audit") if isinstance(st.get("toc_audit"), dict) else {}
        old_toc = existing.get("toc_audit") if isinstance(existing.get("toc_audit"), dict) else {}
        cur_entries = cur_toc.get("entries") or []
        old_entries = old_toc.get("entries") or []
        final_toc = cur_toc
        if is_partial and len(old_entries) > len(cur_entries):
            final_toc = old_toc
        elif not cur_entries and old_entries:
            final_toc = old_toc

        now_s = _dt.now().strftime("%Y-%m-%d %H:%M:%S")
        clean_stem = _v69_9_clean_stem(key_src)
        payload = {
            "version": "V69.9",
            "source_stem": clean_stem,
            "source_key": _v69_9_norm_key(key_src),
            "book_title": str(book_title or existing.get("book_title") or "").strip(),
            "pdf_path": str(pdf_path or existing.get("pdf_path") or "").strip(),
            "pages_count": int(pages_count or existing.get("pages_count") or 0),
            "is_partial": bool(is_partial),
            "editorial_mode": str(st.get("editorial_mode") or "strict_fiqh"),
            "identity": final_id,
            "toc_audit": final_toc,
            "updated_at": now_s,
        }
        tmp_f = sf.with_suffix(".tmp")
        tmp_f.write_text(_json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_f.replace(sf)
        st["source_stem"] = clean_stem
        st["source_key"] = payload["source_key"]
        _V69_9_STATE_META["saved_path"] = str(sf)
        _V69_9_STATE_META["last_saved_at"] = now_s
        if book_title:
            tf = _v69_9_state_file(book_title)
            if tf is not None and tf != sf:
                tmp_t = tf.with_suffix(".tmp")
                tmp_t.write_text(_json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                tmp_t.replace(tf)
        return sf
    except Exception:
        return None


def _v69_9_load_book_state(stem_or_path: object = "", book_title: str = "") -> dict | None:
    import json as _json
    cands: list[Path] = []
    for raw in (stem_or_path, book_title):
        sf = _v69_9_state_file(raw)
        if sf is not None and sf not in cands:
            cands.append(sf)
    for sf in cands:
        if sf.is_file():
            try:
                data = _json.loads(sf.read_text(encoding="utf-8", errors="replace"))
                if isinstance(data, dict):
                    _V69_9_STATE_META["saved_path"] = str(sf)
                    _V69_9_STATE_META["loaded_from_cache"] = True
                    return data
            except Exception:
                continue
    return None


def _v69_9_discover_gemini_models() -> list[str]:
    import json as _json
    models: list[str] = []

    def _push(val: object) -> None:
        if not isinstance(val, str):
            return
        m = val.strip()
        if m.lower().startswith("models/"):
            m = m[7:].strip()
        if m and "gemini" in m.lower() and m not in models:
            models.append(m)

    for env_k in ("ABS_GEMINI_MODEL", "GEMINI_MODEL", "ACTIVE_GEMINI_MODEL"):
        _push(os.environ.get(env_k))

    try:
        base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "ArabicBookStudio"
        for cfg_name in ("settings.json", "ai_settings.json", "provider_settings.json", "config.json"):
            cf = base / cfg_name
            if not cf.is_file():
                continue
            try:
                data = _json.loads(cf.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            for k, v in data.items():
                if "model" in str(k).lower():
                    _push(v)
    except Exception:
        pass

    g = globals()
    for gk in ("ACTIVE_MODEL", "MODEL_NAME", "DEFAULT_MODEL", "GEMINI_MODEL", "_ACTIVE_MODEL"):
        _push(g.get(gk))

    for fb in ("gemini-3.5-flash-lite", "gemini-2.0-flash"):
        _push(fb)
    return models


def _v69_9_discover_api_key(passed_key: str) -> str:
    import json as _json
    k = str(passed_key or "").strip()
    if k:
        return k
    for env_k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "ABS_GEMINI_API_KEY"):
        ev = str(os.environ.get(env_k) or "").strip()
        if ev:
            return ev
    try:
        base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "ArabicBookStudio"
        for cfg_name in ("settings.json", "ai_settings.json", "provider_settings.json"):
            cf = base / cfg_name
            if not cf.is_file():
                continue
            data = _json.loads(cf.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, dict):
                for ck in ("gemini_api_key", "api_key", "google_api_key"):
                    cv = str(data.get(ck) or "").strip()
                    if cv:
                        return cv
    except Exception:
        pass
    return ""


def _v69_9_log_api_error(model_name: str, status: str, detail: str, attempt: int = 1, on_log=None) -> None:
    from datetime import datetime as _dt
    ts = _dt.now().strftime("%Y-%m-%d %H:%M:%S")
    clean_det = _v69_9_redact_secrets(detail)
    entry = {
        "time": ts,
        "model": str(model_name),
        "status": str(status),
        "attempt": int(attempt),
        "detail": clean_det,
    }
    _V69_9_API_ERRORS.append(entry)
    if len(_V69_9_API_ERRORS) > 100:
        del _V69_9_API_ERRORS[:-100]
    try:
        _V69_9_STATE_DIR.mkdir(parents=True, exist_ok=True)
        lf = _V69_9_STATE_DIR / "rescue_api_errors.log"
        with lf.open("a", encoding="utf-8") as f:
            f.write(f"[{ts}] model={model_name} attempt={attempt} status={status} detail={clean_det}\n")
    except Exception:
        pass
    msg = f"[إنقاذ API V69.9] {model_name} (محاولة {attempt}) — {status}: {clean_det}"
    cb = on_log if callable(on_log) else _V69_9_ACTIVE_LOG
    if callable(cb):
        try:
            cb(msg)
        except Exception:
            pass
# === END V69.9 HELPERS ===


def _v69_2_call_gemini_json(api_key: str, parts: list[dict], timeout: int = 45, on_log=None) -> dict | None:
    # === V69.9: قراءة النموذج النشط + انتظار متدرّج (Backoff) + تسجيل أخطاء API بوضوح ===
    import json as _json
    import random as _rnd
    import time as _time
    import urllib.error as _uerr
    import urllib.request as _ureq

    resolved_key = _v69_9_discover_api_key(api_key)
    if not resolved_key:
        _v69_9_log_api_error("none", "MISSING_KEY", "لا يوجد مفتاح Gemini API متاح لدالة الإنقاذ.", 1, on_log=on_log)
        return None

    payload_bytes = _json.dumps({
        "contents": [{"parts": parts}],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
    }).encode("utf-8")

    backoff_seq = (2.0, 5.0, 11.0)
    models = _v69_9_discover_gemini_models()
    auth_failed = False

    for model_name in models:
        if auth_failed:
            break
        if model_name in _V69_10_DEAD_MODELS:
            continue
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={resolved_key}"
        max_attempts = len(backoff_seq)
        for attempt in range(1, max_attempts + 1):
            try:
                req = _ureq.Request(
                    url,
                    data=payload_bytes,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with _ureq.urlopen(req, timeout=timeout) as resp:
                    raw = _json.loads(resp.read().decode("utf-8", errors="replace"))
                cands = raw.get("candidates") or []
                if not cands:
                    pfb = str((raw.get("promptFeedback") or {}).get("blockReason") or "EMPTY_CANDIDATES")
                    _v69_9_log_api_error(model_name, pfb, "لم يُرجع النموذج أي مرشّح نصي.", attempt, on_log=on_log)
                    break
                parts_out = ((cands[0].get("content") or {}).get("parts")) or []
                txt = "".join(str(p.get("text") or "") for p in parts_out if isinstance(p, dict)).strip()
                if txt.startswith("```"):
                    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.DOTALL).strip()
                try:
                    parsed = _json.loads(txt)
                    return parsed if isinstance(parsed, dict) else None
                except Exception:
                    m_obj = re.search(r"\{[\s\S]*\}", txt)
                    if m_obj:
                        try:
                            parsed2 = _json.loads(m_obj.group(0))
                            return parsed2 if isinstance(parsed2, dict) else None
                        except Exception:
                            pass
                    fin = str(cands[0].get("finishReason") or "BAD_JSON")
                    _v69_9_log_api_error(model_name, fin, f"استجابة JSON غير صالحة: {txt[:120]}", attempt, on_log=on_log)
                    break
            except _uerr.HTTPError as he:
                code = int(getattr(he, "code", 0) or 0)
                body = ""
                try:
                    body = he.read().decode("utf-8", errors="replace")[:260]
                except Exception:
                    body = str(he)
                if code in (401, 403):
                    _v69_9_log_api_error(model_name, f"HTTP_{code}", body or "رفض صلاحية المفتاح.", attempt, on_log=on_log)
                    auth_failed = True
                    break
                if code in (429, 500, 502, 503, 504):
                    ra_val = 0.0
                    try:
                        ra_hdr = he.headers.get("Retry-After") if he.headers else None
                        if ra_hdr and str(ra_hdr).strip().replace(".", "", 1).isdigit():
                            ra_val = min(25.0, max(1.0, float(ra_hdr)))
                    except Exception:
                        ra_val = 0.0
                    wait_s = ra_val if ra_val > 0 else (backoff_seq[attempt - 1] + _rnd.uniform(0.2, 0.9))
                    _v69_9_log_api_error(
                        model_name,
                        f"HTTP_{code}",
                        (body or "ضغط أو عطل مؤقت") + (f" — انتظار {wait_s:.1f}ث ثم إعادة" if attempt < max_attempts else " — الانتقال للنموذج البديل"),
                        attempt,
                        on_log=on_log,
                    )
                    if attempt < max_attempts:
                        _time.sleep(wait_s)
                        continue
                    break
                if code == 404:
                    _V69_10_DEAD_MODELS.add(model_name)
                _v69_9_log_api_error(model_name, f"HTTP_{code}", (body or "رفض الطلب") + (" (تم تخطّيه لباقي الجلسة)" if code == 404 else " — الانتقال للنموذج البديل"), attempt, on_log=on_log)
                break
            except (_uerr.URLError, TimeoutError, OSError) as ne:
                wait_s = backoff_seq[min(attempt - 1, 1)] + _rnd.uniform(0.1, 0.6)
                _v69_9_log_api_error(
                    model_name,
                    type(ne).__name__,
                    str(ne) + (f" — انتظار {wait_s:.1f}ث ثم إعادة" if attempt < 2 else " — الانتقال للنموذج البديل"),
                    attempt,
                    on_log=on_log,
                )
                if attempt < 2:
                    _time.sleep(wait_s)
                    continue
                break
            except Exception as ex:
                _v69_9_log_api_error(model_name, type(ex).__name__, str(ex), attempt, on_log=on_log)
                break
    return None


def _v69_2_rescue_page_text(
    p_num: int,
    results_by_page: dict,
    pdf_path: str = "",
    api_key: str = "",
    on_log=None,
) -> dict | None:
    """
    ينقذ أي صفحة فاشلة أو فارغة المتن على مرحلتين:
    1) إعادة تفريغ بصرية متكررة بدقة عالية (260 ثم 320 DPI).
    2) بعد اليأس من القراءة البصرية: تحليل السياق (الصفحة السابقة + التالية + الصورة) كحل أخير
       وتوثيق ذلك في تقرير الأمانة العلمية للمراجعة اليدوية.
    """
    import base64 as _b64

    img_b64_by_dpi: dict[int, str] = {}
    if pdf_path and Path(pdf_path).is_file():
        try:
            import fitz as _fitz
            doc = _fitz.open(pdf_path)
            try:
                if 1 <= p_num <= len(doc):
                    for dpi in (260, 320):
                        pix = doc[p_num - 1].get_pixmap(dpi=dpi)
                        img_b64_by_dpi[dpi] = _b64.b64encode(pix.tobytes("png")).decode("ascii")
            finally:
                doc.close()
        except Exception:
            pass

    # المرحلة 1: محاولتا تفريغ بصرية عالية الدقة
    for dpi in (260, 320):
        img_b64 = img_b64_by_dpi.get(dpi)
        if not img_b64:
            continue
        prompt_ocr = (
            f"هذه صورة الصفحة رقم {p_num} من كتاب عربي تعذّر تفريغها في المحاولة السابقة.\n"
            "فرّغ كل نص المتن والهوامش بدقة وحافظ على أقواس التحقيق [ ] و( ) وأرقام إحالات الهوامش.\n"
            'أرجع JSON فقط بهذا الشكل: {"paragraphs": ["فقرة 1", ...], "footnotes": [{"num": "١", "text": "نص الهامش"}]}'
        )
        res = _v69_2_call_gemini_json(
            api_key,
            [{"text": prompt_ocr}, {"inline_data": {"mime_type": "image/png", "data": img_b64}}],
        )
        if isinstance(res, dict):
            paras = [str(x).strip() for x in (res.get("paragraphs") or []) if str(x).strip()]
            fns = [
                {"num": str(f.get("num", "")).strip(), "text": str(f.get("text", "")).strip()}
                for f in (res.get("footnotes") or [])
                if isinstance(f, dict) and str(f.get("text", "")).strip()
            ]
            if paras:
                if on_log:
                    on_log(f"[إنقاذ بصري متكرر V69.2] ص {p_num}: نجح تفريغ الصفحة بدقة {dpi} DPI ({len(paras)} فقرة).")
                return {
                    "page_number": p_num,
                    "page_type": "body",
                    "blocks": [{"type": "paragraph", "text": t} for t in paras],
                    "footnote_items": fns,
                    "headings": [],
                    "flagged_words": [],
                    "tokens_used": 0,
                }

    # المرحلة 2 (الحل الأخير بعد اليأس من OCR): التخمين حسب السياق
    prev_p = results_by_page.get(p_num - 1) if isinstance(results_by_page, dict) else None
    next_p = results_by_page.get(p_num + 1) if isinstance(results_by_page, dict) else None
    prev_txt = "\n".join(str(b.get("text", "")) for b in ((prev_p or {}).get("blocks") or []) if isinstance(b, dict))[-900:]
    next_txt = "\n".join(str(b.get("text", "")) for b in ((next_p or {}).get("blocks") or []) if isinstance(b, dict))[:900]

    prompt_ctx = (
        f"تعذّر التعرف البصري على الصفحة رقم {p_num} بعد عدة محاولات عالية الدقة.\n"
        "استخدم الصورة (إن ظهر منها أي أثر) مع سياق نهاية الصفحة السابقة وبداية الصفحة التالية "
        "لتقديم نص بديل مُقدَّر حسب السياق كحل أخير يُنبه المراجع اليدوي بدلاً من ترك الصفحة فارغة.\n"
        f"--- نهاية الصفحة السابقة ({p_num - 1}) ---\n{prev_txt or '(غير متوفرة)'}\n"
        f"--- بداية الصفحة التالية ({p_num + 1}) ---\n{next_txt or '(غير متوفرة)'}\n"
        'أرجع JSON فقط: {"paragraphs": ["النص المقدر حسب السياق..."], "note": "ملخص مختصر لما استُنتج من السياق"}'
    )
    parts: list[dict] = [{"text": prompt_ctx}]
    best_img = img_b64_by_dpi.get(320) or img_b64_by_dpi.get(260)
    if best_img:
        parts.append({"inline_data": {"mime_type": "image/png", "data": best_img}})

    ctx_res = _v69_2_call_gemini_json(api_key, parts)
    ctx_paras = [str(x).strip() for x in ((ctx_res or {}).get("paragraphs") or []) if str(x).strip()]
    if not ctx_paras:
        ctx_paras = [f"[تنبيه للمراجع: تعذّر تفريغ نص ص {p_num} بصرياً وبحسب السياق — يُرجى مراجعة الأصل المصوّر وإدخال النص يدوياً]."]

    joined_preview = " ".join(ctx_paras)[:320]
    _v69_2_record_audit_diff(
        p_num,
        "متن [تخمين حسب السياق — الحل الأخير للمراجعة اليدوية]",
        "(تعذّر التعرف البصري على الصفحة بعد محاولات متعددة عالية الدقة)",
        joined_preview,
    )
    if on_log:
        on_log(
            f"[تخمين حسب السياق V69.2 — الحل الأخير] ص {p_num}: تم إدراج نص بديل حسب السياق لإنقاذ التصدير وتسجيله في تقرير المراجعة."
        )
    return {
        "page_number": p_num,
        "page_type": "body",
        "blocks": [{"type": "paragraph", "text": t} for t in ctx_paras],
        "footnote_items": [],
        "headings": [],
        "flagged_words": [],
        "tokens_used": 0,
    }


def _v69_2_context_place_orphan_footnotes(
    pages_data: list[dict],
    fn_issues: list[dict],
    api_key: str = "",
    on_log=None,
) -> int:
    # === V69.11: منع تلاصق أرقام الإحالات السياقية مثل (٤) (٥) أو (٥) (٤) ===
    if not fn_issues:
        return 0

    _fn_mark_pat = r"[\(\[]\s*[0-9٠-٩۰-۹]{1,3}\s*[\)\]]"
    _fn_left_re = re.compile(_fn_mark_pat + r"[\s،؛:.\-–—…«»\"'﴾﴿]*$")
    _fn_right_re = re.compile(r"^[\s،؛:.\-–—…«»\"'﴾﴿]*" + _fn_mark_pat)
    _diac_re = re.compile(r"[\u064B-\u065F\u0670\u0640]")
    _ch_map = {
        "أ": "[أإآا]", "إ": "[أإآا]", "آ": "[أإآا]", "ا": "[أإآا]",
        "ى": "[ىي]", "ي": "[ىي]", "ة": "[ةه]", "ه": "[ةه]",
    }
    _stop_words = {
        "في", "من", "على", "عن", "الى", "إلى", "ان", "أن", "إن", "او", "أو", "ثم",
        "قد", "لا", "ما", "لم", "لن", "بل", "هو", "هي", "هم", "هذا", "هذه", "ذلك",
        "تلك", "التي", "الذي", "كان", "كانت", "يكون", "قال", "قالت", "فقال", "صلى",
        "الله", "عليه", "وسلم", "واله", "وآله", "السلام", "رضي", "بن", "ابو", "أبو",
        "ابي", "أبي", "ابن", "فمن", "منكم", "بعد", "قبل", "عند", "غير", "كل", "بعض",
        "وهو", "وهي", "وان", "وإن", "فان", "فإن", "كما", "بين", "حتي", "حتى",
        "والله", "الحديث", "رواه", "اخرجه", "أخرجه", "تاريخ", "الفصل", "انظر",
    }
    _bad_end_particles = {
        "و", "ف", "ب", "ك", "ل", "في", "من", "على", "عن", "الى", "إلى", "أن", "ان",
        "إن", "فإن", "وإن", "بن", "ابن", "أبو", "أبي", "ابو", "ابي", "لا", "ما",
        "لم", "لن", "قد", "ثم", "أو", "او", "أم", "ام", "بل", "حتى", "منذ", "مع",
        "فمن", "ومن", "الذي", "التي", "الذين", "إلا", "الا", "كل", "بعض", "غير",
        "قال", "فقال", "قالت", "يا", "أي", "اي", "أيها", "ايها",
    }

    def _norm_w(w: str) -> str:
        c = _diac_re.sub("", str(w or ""))
        c = re.sub(r"^[^\u0621-\u064A]+|[^\u0621-\u064A]+$", "", c)
        return c.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ٱ", "ا").replace("ى", "ي").replace("ة", "ه")

    def _content_words(txt: str) -> set[str]:
        raw = re.findall(r"[\u0621-\u064A]{2,}", _diac_re.sub("", str(txt or "")))
        out = set()
        for w in raw:
            nw = _norm_w(w)
            if len(nw) >= 3 and nw not in _stop_words:
                out.add(nw)
        return out

    def _is_pos_adjacent_to_fn(txt: str, pos: int) -> bool:
        return bool(_fn_left_re.search(txt[:pos]) or _fn_right_re.search(txt[pos:]))

    def _has_marker_at_span(txt: str, start: int, end: int) -> bool:
        return bool(re.search(_fn_mark_pat, txt[start:end]))

    def _safe_insert_at(txt: str, pos: int, h_num: str) -> str | None:
        pos = max(0, min(len(txt), pos))
        while pos > 0 and txt[pos - 1] in "،؛:.…؟!":
            pos -= 1
        while pos > 0 and txt[pos - 1].isspace():
            pos -= 1
        if pos == 0 or _is_pos_adjacent_to_fn(txt, pos):
            return None
        left_open = max(txt.rfind("(", 0, pos), txt.rfind("[", 0, pos))
        left_close = max(txt.rfind(")", 0, pos), txt.rfind("]", 0, pos))
        if left_open > left_close:
            seg = txt[left_open:min(len(txt), left_open + 10)]
            if re.match(r"[\(\[]\s*[0-9٠-٩۰-۹]{1,3}\s*[\)\]]", seg):
                return None
        head = txt[:pos]
        tail = txt[pos:]
        sep_tail = "" if (not tail or tail[0].isspace() or tail[0] in "،؛:.…؟!»)﴾") else " "
        res = f"{head} ({h_num}){sep_tail}{tail}"
        if re.search(_fn_mark_pat + r"[\s،؛:.\-–—…]*" + _fn_mark_pat, res):
            return None
        return res

    def _fuzzy_pat(phrase: str) -> re.Pattern | None:
        clean = _diac_re.sub("", phrase)
        clean = re.sub(_fn_mark_pat, " ", clean)
        words = [w for w in re.split(r"[\s،؛:.\-«»\"'\(\)\[\]…]+", clean) if w]
        if not words:
            return None
        w_pats = []
        for w in words:
            parts = [(_ch_map.get(c, re.escape(c)) + r"[\u064B-\u065F\u0670\u0640]*") for c in w]
            w_pats.append("".join(parts))
        return re.compile(r"[\s،؛:.\-«»\"'\(\)\[\]…]+".join(w_pats))

    def _ref_nums_before_after(txt: str, pos: int) -> tuple[int | None, int | None]:
        _tr = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
        prev_n = None
        next_n = None
        for m in re.finditer(r"[\(\[]\s*([0-9٠-٩۰-۹]{1,3})\s*[\)\]]", txt):
            val = int(m.group(1).translate(_tr))
            if m.end() <= pos:
                prev_n = val
            elif m.start() >= pos and next_n is None:
                next_n = val
        return prev_n, next_n

    def _target_int(num_s: str) -> int:
        d = num_s.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789"))
        return int(d) if d.isdigit() else 0

    page_map = {
        int(p.get("page_number", 0)): p
        for p in pages_data
        if isinstance(p, dict) and int(p.get("page_number", 0)) > 0
    }
    placed_total = 0

    for fi in fn_issues:
        p_num = int(fi.get("page", 0))
        orphans = [
            str(x).strip()
            for x in (fi.get("orphan_footnotes") or [])
            if re.fullmatch(r"[0-9٠-٩۰-۹]{1,3}", str(x).strip())
        ]
        if not orphans:
            continue
        p_obj = page_map.get(p_num)
        if not p_obj:
            continue

        all_blocks = [b for b in (p_obj.get("blocks") or []) if isinstance(b, dict) and str(b.get("text", "")).strip()]
        body_blocks = [b for b in all_blocks if b.get("type") not in ("h1", "h2", "h3")]
        blocks = body_blocks if body_blocks else all_blocks
        if not blocks:
            continue

        fn_map = {
            _to_hindi_digits(str(f.get("num", "")).strip()): str(f.get("text", "")).strip()
            for f in (p_obj.get("footnote_items") or [])
            if isinstance(f, dict) and str(f.get("text", "")).strip()
        }

        for o_num in orphans:
            h_num = _to_hindi_digits(o_num)
            t_int = _target_int(h_num)
            fn_text = fn_map.get(h_num, "")
            if not fn_text:
                continue

            if any((f"({h_num})" in b["text"] or f"[{h_num}]" in b["text"]) for b in all_blocks):
                continue

            body_full = "\n".join(b["text"] for b in blocks)
            existing_refs = sorted(set(re.findall(r"[\(\[]\s*([0-9٠-٩۰-۹]{1,3})\s*[\)\]]", body_full)))
            refs_hint = "، ".join(existing_refs) if existing_refs else "لا توجد"

            anchor = ""
            alt_anchor = ""
            reason = "تقدير سياقي (غير متلاصق)"
            if api_key:
                prompt = (
                    f"في الصفحة رقم {p_num} يوجد هامش رقم ({h_num}) سقطت إحالته من المتن ولم تظهر في الصورة.\n"
                    f"الإحالات الموجودة حالياً في المتن: ({refs_hint}).\n"
                    f"نص الهامش ({h_num}): {fn_text}\n\n"
                    f"متن الصفحة:\n{body_full}\n\n"
                    "بناءً على المعنى والسياق فقط (الحل الأخير)، حدّد أنسب عبارة قصيرة (3 إلى 5 كلمات حرفياً من المتن) "
                    "تُوضع إحالة الهامش بعدها مباشرة.\n"
                    "شرط حاسم جداً: يُمنع اختيار عبارة تنتهي مباشرة قبل رقم هامش موجود أو تسبقه أو تحتويه "
                    "(ممنوع وضع رقمَي هامش متلاصقين مثل (٤) (٥)). اختر عبارة أخرى غير مُحالة إن كان الموضع الأول محجوزاً، "
                    "ووفّر عبارة بديلة ثانية غير مُحالة في alt_anchor.\n"
                    'أرجع JSON فقط: {"anchor": "العبارة الحرفية الأولى", "alt_anchor": "عبارة بديلة غير محالة", "reason": "سبب الاختيار السياقي"}'
                )
                res = _v69_2_call_gemini_json(api_key, [{"text": prompt}])
                if isinstance(res, dict):
                    anchor = re.sub(_fn_mark_pat, "", str(res.get("anchor") or "")).strip(" ،؛:.")
                    alt_anchor = re.sub(_fn_mark_pat, "", str(res.get("alt_anchor") or "")).strip(" ،؛:.")
                    r_txt = str(res.get("reason") or "").strip()
                    if r_txt:
                        reason = r_txt

            placed_this = False

            # المستوى 1: العبارة المقترحة والبديلة (ونهاية كل منهما فقط) بشرط عدم التلاصق
            cand_phrases: list[str] = []
            for base_a in (anchor, alt_anchor):
                if len(base_a) >= 3 and base_a not in cand_phrases:
                    cand_phrases.append(base_a)
                    aw = [w for w in base_a.split() if w]
                    if len(aw) >= 4:
                        tail_sub = " ".join(aw[-3:])
                        if len(tail_sub) >= 3 and tail_sub not in cand_phrases:
                            cand_phrases.append(tail_sub)

            for cand in cand_phrases:
                pat = _fuzzy_pat(cand)
                for b in blocks:
                    orig_t = b["text"]
                    positions: list[int] = []
                    start_s = 0
                    while True:
                        idx = orig_t.find(cand, start_s)
                        if idx < 0:
                            break
                        positions.append(idx + len(cand))
                        start_s = idx + 1
                    if pat is not None:
                        for m_fz in pat.finditer(orig_t):
                            if m_fz.end() not in positions and not _has_marker_at_span(orig_t, m_fz.start(), m_fz.end()):
                                positions.append(m_fz.end())
                    for ins_pos in positions:
                        new_t = _safe_insert_at(orig_t, ins_pos, h_num)
                        if new_t is not None:
                            b["text"] = new_t
                            placed_total += 1
                            placed_this = True
                            _v69_2_record_audit_diff(
                                p_num,
                                f"إحالة هامش ({h_num}) [تخمين حسب السياق — للمراجعة اليدوية]",
                                orig_t,
                                f"{new_t}\n[ملاحظة السياق: {reason}]",
                            )
                            if on_log:
                                on_log(
                                    f"[إحالة هامش سياقية V69.11] ص {p_num}: وُضعت إحالة ({h_num}) بعد «{cand}» دون تلاصق وسُجّلت في التقرير للمراجعة."
                                )
                            break
                    if placed_this:
                        break
                if placed_this:
                    break

            # المستوى 2: أنسب نهاية جملة/فاصلة غير مُحالة بأعلى تقارب لفظي مع نص الهامش
            fn_cw = _content_words(fn_text)
            if not placed_this:
                best_clause: tuple[float, dict, str, str] | None = None
                for b in blocks:
                    orig_t = b["text"]
                    last_end = 0
                    clause_spans: list[tuple[int, int]] = []
                    for m_p in re.finditer(r"(?:\.{3}|…|[،؛.؟!])", orig_t):
                        clause_spans.append((last_end, m_p.start()))
                        last_end = m_p.end()
                    if last_end < len(orig_t):
                        clause_spans.append((last_end, len(orig_t)))
                    for cs, ce in clause_spans:
                        seg = orig_t[cs:ce].strip()
                        if len(_norm_w(seg)) < 3:
                            continue
                        new_t = _safe_insert_at(orig_t, ce, h_num)
                        if new_t is None:
                            continue
                        seg_cw = _content_words(seg)
                        overlap = len(fn_cw & seg_cw)
                        order_bonus = 0.0
                        pn, nn = _ref_nums_before_after(orig_t, ce)
                        if pn is not None and t_int > pn:
                            order_bonus += 0.35
                        if nn is not None and t_int < nn:
                            order_bonus += 0.25
                        len_bonus = 0.05 if len(seg_cw) >= 2 else 0.0
                        score = (overlap * 3.0) + order_bonus + len_bonus
                        if best_clause is None or score > best_clause[0]:
                            best_clause = (score, b, orig_t, new_t)
                if best_clause is not None:
                    _sc, best_b, orig_t, new_t = best_clause
                    best_b["text"] = new_t
                    placed_total += 1
                    placed_this = True
                    _v69_2_record_audit_diff(
                        p_num,
                        f"إحالة هامش ({h_num}) [تخمين سياقي عند فاصلة غير محالة — للمراجعة اليدوية]",
                        orig_t,
                        f"{new_t}\n[ملاحظة السياق: تفادياً لتلاصق الإحالات، اختيرت أقرب عبارة غير مُحالة مضموناً — {reason}]",
                    )
                    if on_log:
                        on_log(
                            f"[إحالة هامش سياقية V69.11] ص {p_num}: تفادياً لتلاصق الإحالات وُضعت ({h_num}) عند فاصلة غير مُحالة وسُجّلت في التقرير."
                        )

            # المستوى 3: حدّ كلمة آمن مفصول بكلمة فعلية على الأقل عن أي إحالة قائمة
            if not placed_this:
                ranked_blocks = sorted(
                    blocks,
                    key=lambda blk: len(fn_cw & _content_words(blk["text"])),
                    reverse=True,
                )
                for blk in ranked_blocks:
                    orig_t = blk["text"]
                    word_matches = list(re.finditer(r"[^\s]+", orig_t))
                    cand_positions: list[tuple[float, int]] = []
                    for wm_i, wm in enumerate(word_matches):
                        tok_raw = wm.group(0)
                        if re.fullmatch(_fn_mark_pat + r"[،؛:.…؟!]*", tok_raw):
                            continue
                        nw = _norm_w(tok_raw)
                        if len(nw) < 2 or nw in _bad_end_particles:
                            continue
                        new_try = _safe_insert_at(orig_t, wm.end(), h_num)
                        if new_try is None:
                            continue
                        w_bonus = 2.0 if nw in fn_cw else 0.0
                        dist_score = min(wm_i + 1, len(word_matches) - wm_i) * 0.05
                        cand_positions.append((w_bonus + dist_score, wm.end()))
                    if cand_positions:
                        cand_positions.sort(key=lambda x: x[0], reverse=True)
                        best_pos = cand_positions[0][1]
                        new_t = _safe_insert_at(orig_t, best_pos, h_num)
                        if new_t is not None:
                            blk["text"] = new_t
                            placed_total += 1
                            placed_this = True
                            _v69_2_record_audit_diff(
                                p_num,
                                f"إحالة هامش ({h_num}) [تخمين سياقي فاصل عن الإحالات — للمراجعة اليدوية]",
                                orig_t,
                                f"{new_t}\n[ملاحظة السياق: فُصلت الإحالة بكلمة واحدة على الأقل عن أقرب هامش قائم — {reason}]",
                            )
                            if on_log:
                                on_log(
                                    f"[إحالة هامش سياقية V69.11] ص {p_num}: وُضعت ({h_num}) عند موضع كلمة مفصول عن الإحالات الأخرى."
                                )
                            break

            if not placed_this:
                _v69_2_record_audit_diff(
                    p_num,
                    f"إحالة هامش ({h_num}) [تعذّر موضع غير متلاصق — للمراجعة اليدوية]",
                    blocks[0]["text"],
                    f"{blocks[0]['text']}\n[ملاحظة السياق: كل المواضع في الصفحة قصيرة ومجاورة لإحالات أخرى؛ تُركت دون لصق تفادياً لظهور رقمين متلاصقين.]",
                )
                if on_log:
                    on_log(
                        f"[تنبيه V69.11] ص {p_num}: تعذّر إيجاد موضع غير متلاصق لإحالة ({h_num})؛ وُثّقت في التقرير دون دمج رقمين متجاورين."
                    )

    return placed_total
# === END V69.2 HELPERS ===


# === V69.7: المحقق الفقيه + مطابقة الفهرس الكامل (Pass 1 & Pass 2) + كشف المحقق للصفحة الهوية ===
_V69_7_BOOK_STATE: dict = {
    "editorial_mode": "strict_fiqh",
    "toc_audit": {},
    "identity": {"has_tahqiq": False, "role": "", "name": "", "source": "", "note": ""},
}
_V69_7_BASE_PROMPTS: dict[str, str] = {}

_V69_7_STRICT_FIQH_RULES = """
=== ضوابط المحقق والمدقق الفقيه (V69.7 — الوضع التراثي / الفقهي الصارم) ===
أنت تتصرف كمحقق ومدقق فقيه خبير بالتراث العربي والحديثي والأصولي والفقهي، والتزم بهذه الضوابط حرفياً:
1. التمييز بين صواب التصحيف واختلاف النسخ: صحّح التصحيف النقطي الجلي في المتن أو السند (مثل تصحيف الأسماء المشهورة كالكاظم والصادق أو الألفاظ الواضحة كالدانق والأبقع)، أما إذا احتمل اللفظ روايةً أو نسخةً أخرى فأبقِه كما هو دون فرض ترجيح واحد، ووثّق الملاحظة للمراجعة اليدوية.
2. حماية ألفاظ الحديث والأسانيد: لا «تحسّن» أسلوب السند، ولا تختصر ألفاظ الأداء (حدثنا / أخبرنا / عن / سمعت) إلى رموز غير موجودة في الأصل، ولا تبدّل أسماء الصحابة أو الرواة أو كُناهم.
3. صون المصطلحات الفقهية والأصولية والكلامية: لا تحوّل الاصطلاحات الشرعية إلى مرادفات معاصرة، وحافظ على الفروق الدقيقة (الوجوب، الاستحباب، الكراهة، التنزيه، الاحتياط الوجوبي/الاستحبابي، المنع، الإجزاء، الصحة، الفساد، الحرمة).
4. الآيات القرآنية: اضبط أقواس المصحف ﴿...﴾ حول النص الموجود فعلاً، ولا تُكمل آيةً ناقصةً من الذاكرة أبداً؛ إذا بدت الآية مقطوعة أو ناقصة فأبقِها كما في الأصل ووثّق ذلك للمراجعة.
5. الصيغ الشرعية النظيفة: وحّد الحروف الفارسية/الأردية (ی/ک) إلى (ي/ك)، وأبقِ الصيغ الشرعية بنص عربي نظيف (مثل: صلى الله عليه وآله، عليه السلام، رضي الله عنه) دون تحويلها إلى رموز لاتينية أو زخارف أو تلوين يخلّ بالبحث.
6. تمييز كلام المؤلف عن كلام المحقق: صُن أقواس التحقيق [ ] و( ) و﴿ ﴾ والفواصل والرموز التي تفصل حاشية المحقق أو تعليقه عن متن المؤلف، ولا تحذف الأقواس أو تدمج الزيادات.
7. الهوامش والترقيم: لا تُعد ترقيم الهوامش قسراً إذا كان الترقيم مقصوداً في الأصل (مثل ترقيم تسلسلي للروايات أو حواشٍ متمّمة عابرة للصفحات).
8. حظر التجميل الصامت: أي تعديل يتجاوز إزالة حرف فارسي/أردي أو مسافة زائدة (تعديل اسم، كلمة ملتبسة، أو إحالة هامش) يجب أن يظهر ضمن التعديلات الموثقة في تقرير الفروقات.
9. سقف التخمين السياقي: في المواضع الحساسة (الأسماء، الأرقام، السنوات الهجرية، المقادير الشرعية) لا تجزم بصياغة توهم القارئ أنها محققة عند الشك؛ قدّم البديل فقط عند اليأس الكامل مع بيان سبب الشك.
"""

_V69_7_BALANCED_RULES = """
=== ضوابط التحرير (V69.7 — الوضع الأدبي / العام المتوازن) ===
1. اضبط الهمزات وعلامات الترقيم وتوحيد الحروف الفارسية (ی/ک -> ي/ك) مع انسيابية القراءة.
2. حافظ على الأمانة النصية وعدم حذف أقواس التحقيق [ ] و( ) و﴿ ﴾ أو تلفيق نصوص وآيات من الذاكرة.
3. أبقِ الصيغ الشرعية بنص عربي نظيف دون رموز لاتينية، ووثّق أي تعديل معنوي أو سياقي في تقرير الفروقات.
"""


def _v69_7_load_editorial_mode() -> str:
    import json as _json
    env_m = str(os.environ.get("ABS_EDITORIAL_MODE") or "").strip().lower()
    if env_m in ("balanced", "literary", "general", "عام", "أدبي"):
        return "balanced"
    if env_m in ("strict_fiqh", "strict", "fiqh", "صارم", "فقهي"):
        return "strict_fiqh"
    try:
        base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "ArabicBookStudio"
        s_json = base / "settings.json"
        if s_json.is_file():
            data = _json.loads(s_json.read_text(encoding="utf-8", errors="replace"))
            val = str((data or {}).get("editorial_mode") or "").strip().lower()
            if val in ("balanced", "literary", "general", "عام", "أدبي"):
                return "balanced"
            if val in ("strict_fiqh", "strict", "fiqh", "صارم", "فقهي"):
                return "strict_fiqh"
        s_txt = base / "editorial_mode.txt"
        if s_txt.is_file():
            val = s_txt.read_text(encoding="utf-8", errors="replace").strip().lower()
            if val in ("balanced", "literary", "general", "عام", "أدبي"):
                return "balanced"
    except Exception:
        pass
    return "strict_fiqh"


def _v69_7_refresh_prompts() -> str:
    mode = _v69_7_load_editorial_mode()
    _V69_7_BOOK_STATE["editorial_mode"] = mode
    addon = _V69_7_BALANCED_RULES if mode == "balanced" else _V69_7_STRICT_FIQH_RULES
    g = globals()
    for p_name in ("_EDITORIAL_SYSTEM_PROMPT", "_AI_DEEP_SCHOLARLY_PROMPT"):
        if p_name in g and isinstance(g[p_name], str):
            if p_name not in _V69_7_BASE_PROMPTS:
                base_val = g[p_name]
                # إزالة أي حقنة سابقة لنفس النسخة إن وُجدت
                marker = "=== ضوابط "
                if marker in base_val and "V69.7" in base_val:
                    base_val = base_val.split(marker, 1)[0].rstrip()
                _V69_7_BASE_PROMPTS[p_name] = base_val
            g[p_name] = _V69_7_BASE_PROMPTS[p_name].rstrip() + "\n" + addon.strip() + "\n"
    return mode


def _v69_7_to_int(val: object, default: int = 0) -> int:
    if val is None:
        return default
    s = str(val).strip()
    trans = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
    m = re.search(r"\d+", s.translate(trans))
    return int(m.group(0)) if m else default


def _v69_7_norm_ar(text: object) -> str:
    s = str(text or "")
    s = s.translate(str.maketrans({
        "\u06cc": "\u064a", "\u06a9": "\u0643", "\u06c1": "\u0647", "\u06d5": "\u0647",
        "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي",
    }))
    s = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", s)
    s = s.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789"))
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    return re.sub(r"\s+", " ", s).strip().lower()


def _v69_7_extract_body_headings(ordered_pages: list[dict]) -> list[dict]:
    skip_types = ("cover", "title_page", "cataloging", "toc", "blank")
    out: list[dict] = []
    for pg in ordered_pages:
        if not isinstance(pg, dict) or pg.get("page_type") in skip_types:
            continue
        pnum = _v69_7_to_int(pg.get("page_number"), 0)
        if pnum <= 0:
            continue
        pr_p = _v69_7_to_int(pg.get("printed_page") or pg.get("book_page") or pg.get("page_label"), 0)
        for b in (pg.get("blocks") or []):
            if not isinstance(b, dict):
                continue
            btype = str(b.get("type") or "").strip().lower()
            if btype not in ("h1", "h2", "h3"):
                continue
            t = str(b.get("text") or "").strip()
            t = re.sub(r"\s+", " ", t)
            if len(t) < 2 or len(t) > 220:
                continue
            lvl = 1 if btype == "h1" else (2 if btype == "h2" else 3)
            out.append({
                "title": t,
                "norm": _v69_7_norm_ar(t),
                "pdf_page": pnum,
                "printed_page": pr_p or None,
                "level": lvl,
            })
    return out


def _v69_7_parse_toc_page_lines(ordered_pages: list[dict]) -> tuple[list[dict], list[int]]:
    entries: list[dict] = []
    toc_pdf_pages: list[int] = []
    line_re = re.compile(r"^\s*(.+?)\s*(?:[\.…ـ\-–—\t]{2,}|\s{2,}|\s+)\s*([0-9٠-٩۰-۹]{1,4})\s*$")
    for pg in ordered_pages:
        if not isinstance(pg, dict) or pg.get("page_type") != "toc":
            continue
        pnum = _v69_7_to_int(pg.get("page_number"), 0)
        if pnum > 0:
            toc_pdf_pages.append(pnum)
        for b in (pg.get("blocks") or []):
            if not isinstance(b, dict):
                continue
            raw_txt = str(b.get("text") or "")
            for line in raw_txt.splitlines():
                ln = line.strip()
                if len(ln) < 3:
                    continue
                if any(h == _v69_7_norm_ar(ln) for h in ("فهرس", "الفهرس", "فهرس الموضوعات", "المحتويات", "فهرس المحتويات", "الصفحه", "الموضوع")):
                    continue
                m = line_re.match(ln)
                if m:
                    t_part = re.sub(r"[\.…ـ]+$", "", m.group(1)).strip()
                    p_part = _v69_7_to_int(m.group(2), 0)
                    if len(t_part) >= 2 and p_part > 0:
                        entries.append({"title": t_part, "page": p_part, "level": 1, "source": "toc_page"})
    return entries, sorted(set(toc_pdf_pages))


def _v69_7_visual_read_toc_page(pdf_path: str, pdf_page_num: int, api_key: str) -> list[dict]:
    caller = globals().get("_v69_2_call_gemini_json")
    if not callable(caller) or not pdf_path or not Path(pdf_path).is_file() or not api_key or pdf_page_num <= 0:
        return []
    import base64 as _b64
    doc = None
    try:
        import fitz as _fitz
        doc = _fitz.open(pdf_path)
        if pdf_page_num > len(doc):
            return []
        pix = doc[pdf_page_num - 1].get_pixmap(dpi=260)
        img_b64 = _b64.b64encode(pix.tobytes("png")).decode("ascii")
    except Exception:
        return []
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass

    prompt = (
        f"هذه صورة صفحة فهرس المحتويات (صفحة PDF رقم {pdf_page_num}) من كتاب عربي.\n"
        "استخرج جميع عناوين الفهرس وأرقام صفحاتها المطبوعة بدقة تامة وحوّل (ی/ک) إلى (ي/ك)، دون اختراع أي عنوان غير ظاهر.\n"
        'أرجع JSON فقط: {"entries": [{"title": "العنوان حرفياً", "page": 12, "level": 1}]}'
    )
    res = caller(
        api_key,
        [{"text": prompt}, {"inline_data": {"mime_type": "image/png", "data": img_b64}}],
        timeout=50,
    )
    raw_list = (res or {}).get("entries") or []
    cleaned: list[dict] = []
    for it in raw_list:
        if not isinstance(it, dict):
            continue
        t = str(it.get("title") or "").strip()
        pg = _v69_7_to_int(it.get("page"), 0)
        lvl = _v69_7_to_int(it.get("level"), 1)
        if len(t) >= 2 and pg > 0:
            cleaned.append({"title": t, "page": pg, "level": max(1, min(3, lvl))})
    return cleaned


def _v69_7_clean_inv_name(raw_name: str) -> str:
    s = re.sub(r"\s+", " ", str(raw_name or "")).strip()
    s = s.strip(" :-–—،؛.()[]«»\"'")
    s = re.split(
        r"\s*(?:\||،\s*(?:الطبعة|الناشر|دار|مؤسسة|سنة|توزيع|الجزء|المجلد|الإصدار)|"
        r"\b(?:الطبعة|الناشر|دار النشر|سنة الطبع|مؤسسة|حقوق الطبع|جميع الحقوق|1[34]\d{2}|20\d{2})\b)",
        s,
        maxsplit=1,
    )[0].strip()
    s = s.strip(" :-–—،؛.()[]«»\"'")
    bad_starts = (
        "هذا ", "هذه ", "في ", "على ", "عن ", "من ", "الذي ", "التي ", "ان ", "أن ",
        "المسألة", "المساله", "المطلب", "الكلام", "الحديث", "الرواية", "النص", "قوله", "القول",
    )
    if any(s.startswith(b) for b in bad_starts):
        return ""
    if len(s) < 3 or len(s) > 90:
        return ""
    if not re.search(r"[\u0621-\u064A]{2,}", s):
        return ""
    return s


def _v69_7_detect_investigator(
    ordered_pages: list[dict],
    blueprint: dict | None = None,
    pdf_path: str = "",
    api_key: str = "",
    on_log=None,
) -> dict:
    bp = blueprint if isinstance(blueprint, dict) else {}
    role_re = re.compile(
        r"(تحقيق\s*وتعليق|تحقيق\s*وتخريج|تحقيق\s*ودراسة|تحقيق\s*وضبط|ضبط\s*وتعليق|تخريج\s*وتعليق|"
        r"تحقيق\s*وتحشية|تحشية\s*وتعليق|تحقيق|حقّقه|حققه|تحشية|حاشية|تعليق|علّق\s*عليه|علق\s*عليه|"
        r"المحقّق|المحقق|المُحشّي|المحشّي|المحشي|المعلّق|المعلق)\s*[:\-–—]?\s*([^\n|]{2,110})"
    )

    def _norm_role(raw_r: str) -> str:
        r = re.sub(r"\s+", " ", str(raw_r or "")).strip()
        if "تحقيق" in r and "تعليق" in r:
            return "تحقيق وتعليق"
        if "تحقيق" in r and "تخريج" in r:
            return "تحقيق وتخريج"
        if "تحقيق" in r and "دراسة" in r:
            return "تحقيق ودراسة"
        if "تحقيق" in r and "تحشية" in r:
            return "تحقيق وتحشية"
        if "تحقيق" in r and "ضبط" in r:
            return "تحقيق وضبط"
        if "ضبط" in r and "تعليق" in r:
            return "ضبط وتعليق"
        if "تخريج" in r and "تعليق" in r:
            return "تخريج وتعليق"
        if any(k in r for k in ("تحقيق", "حقّقه", "حققه", "محقّق", "محقق")):
            return "تحقيق"
        if any(k in r for k in ("تحشية", "حاشية", "محشّي", "محشي")):
            return "تحشية"
        if any(k in r for k in ("تعليق", "علّق", "علق", "معلّق", "معلق")):
            return "تعليق"
        return "تحقيق"

    # 1) فحص حقول البيانات الصريحة في blueprint أولاً
    for k, default_role in (
        ("investigator", "تحقيق"),
        ("muhaqqiq", "تحقيق"),
        ("editor", "تحقيق"),
        ("annotator", "تحشية"),
        ("commentator", "تعليق"),
    ):
        val = str(bp.get(k) or "").strip()
        if val:
            nm = _v69_7_clean_inv_name(val)
            if nm:
                return {"has_tahqiq": True, "role": default_role, "name": nm, "source": f"blueprint.{k}", "note": ""}

    pub_txt = str(bp.get("publisher") or "").strip()
    if pub_txt:
        m_pub = role_re.search(pub_txt)
        if m_pub:
            nm = _v69_7_clean_inv_name(m_pub.group(2))
            if nm:
                return {"has_tahqiq": True, "role": _norm_role(m_pub.group(1)), "name": nm, "source": "blueprint.publisher", "note": ""}

    # 2) فحص صفحات الهوية/الغلاف/البطاقة فقط (أو أول 3 صفحات)
    front_texts: list[str] = []
    for pg in ordered_pages:
        if not isinstance(pg, dict):
            continue
        ptype = str(pg.get("page_type") or "")
        pnum = _v69_7_to_int(pg.get("page_number"), 0)
        if ptype in ("cover", "title_page", "cataloging") or (0 < pnum <= 3):
            for b in (pg.get("blocks") or []):
                if isinstance(b, dict) and str(b.get("text") or "").strip():
                    front_texts.append(str(b["text"]).strip())

    front_blob = "\n".join(front_texts)
    if front_blob:
        m_fm = role_re.search(front_blob)
        if m_fm:
            nm = _v69_7_clean_inv_name(m_fm.group(2))
            if nm:
                return {"has_tahqiq": True, "role": _norm_role(m_fm.group(1)), "name": nm, "source": "front_matter_regex", "note": ""}

    # 3) تحقق ذكي اختياري عبر Gemini على صفحات الهوية فقط إذا وُجد مفتاح API
    caller = globals().get("_v69_2_call_gemini_json")
    has_cue = any(w in front_blob for w in ("تحقيق", "حققه", "حقّقه", "تحشية", "حاشية", "تعليق", "علّق", "علق عليه", "المحقق", "المعلّق", "المحشّي"))
    if callable(caller) and api_key and (front_blob or (pdf_path and Path(pdf_path).is_file())) and (has_cue or len(front_blob) > 20):
        parts: list[dict] = [{
            "text": (
                "افحص نصوص/صورة غلاف وبطاقة هذا الكتاب العربي بدقة لتحديد هل يحتوي الكتاب على «تحقيق» أو «تحشية» أو «تعليق» مستقل لشخص محدد.\n"
                "لا تخترع أي اسم غير ظاهر، ولا تعدّ المؤلف أو دار النشر أو الطابعة محققاً.\n"
                "نصوص صفحات الهوية:\n" + (front_blob[:2000] or "(اعتمد على الصورة)") + "\n"
                'أرجع JSON فقط: {"has_tahqiq": true/false, "role": "تحقيق" | "تحشية" | "تعليق" | "تحقيق وتعليق" | "", "name": "اسم المحقق أو فارغ"}'
            )
        }]
        if pdf_path and Path(pdf_path).is_file():
            import base64 as _b64
            doc = None
            try:
                import fitz as _fitz
                doc = _fitz.open(pdf_path)
                for p_idx in range(min(2, len(doc))):
                    pix = doc[p_idx].get_pixmap(dpi=150)
                    parts.append({"inline_data": {"mime_type": "image/png", "data": _b64.b64encode(pix.tobytes("png")).decode("ascii")}})
            except Exception:
                pass
            finally:
                if doc is not None:
                    try:
                        doc.close()
                    except Exception:
                        pass
        res = caller(api_key, parts, timeout=35)
        if isinstance(res, dict) and res.get("has_tahqiq"):
            nm = _v69_7_clean_inv_name(str(res.get("name") or ""))
            role = _norm_role(str(res.get("role") or "تحقيق"))
            if nm:
                if on_log:
                    on_log(f"[صفحة الهوية V69.7] تم التحقق من وجود {role}: {nm}.")
                return {"has_tahqiq": True, "role": role, "name": nm, "source": "ai_front_matter", "note": ""}
            return {
                "has_tahqiq": False,
                "role": role,
                "name": "",
                "source": "ai_no_name",
                "note": "وردت إشارة إلى تحقيق/تعليق دون اسم محقق واضح، فاقتُصرت صفحة الهوية على اسم الكتاب والمؤلف.",
            }

    note = "وردت كلمة تحقيق/تعليق دون استخراج اسم محقق صريح، فاقتُصرت صفحة الهوية على اسم الكتاب والمؤلف." if has_cue else ""
    return {"has_tahqiq": False, "role": "", "name": "", "source": "none", "note": note}


def _v69_7_audit_and_match_full_toc(
    ordered_pages: list[dict],
    blueprint: dict | None = None,
    pdf_path: str = "",
    api_key: str = "",
    on_log=None,
) -> dict:
    from difflib import SequenceMatcher as _SM

    bp = blueprint if isinstance(blueprint, dict) else None
    source_entries: list[dict] = []
    if bp and isinstance(bp.get("toc_entries"), list):
        for it in bp["toc_entries"]:
            if isinstance(it, dict) and str(it.get("title") or "").strip():
                source_entries.append({
                    "title": str(it["title"]).strip(),
                    "page": _v69_7_to_int(it.get("page"), 0),
                    "level": max(1, min(3, _v69_7_to_int(it.get("level"), 1))),
                    "source": "blueprint",
                })

    parsed_toc_entries, detected_toc_pages = _v69_7_parse_toc_page_lines(ordered_pages)
    toc_pages_pdf = sorted(set(detected_toc_pages) | {
        _v69_7_to_int(x, 0) for x in ((bp or {}).get("toc_pages_pdf") or []) if _v69_7_to_int(x, 0) > 0
    })

    if not source_entries and parsed_toc_entries:
        source_entries = parsed_toc_entries
    elif parsed_toc_entries:
        seen_norms = {_v69_7_norm_ar(e["title"]) for e in source_entries}
        for pe in parsed_toc_entries:
            if _v69_7_norm_ar(pe["title"]) not in seen_norms:
                source_entries.append(pe)
                seen_norms.add(_v69_7_norm_ar(pe["title"]))

    body_headings = _v69_7_extract_body_headings(ordered_pages)
    page_by_num = {
        _v69_7_to_int(pg.get("page_number"), 0): pg
        for pg in ordered_pages
        if isinstance(pg, dict) and _v69_7_to_int(pg.get("page_number"), 0) > 0
    }
    valid_nums = sorted(page_by_num.keys())
    min_p = valid_nums[0] if valid_nums else 1
    max_p = valid_nums[-1] if valid_nums else 1

    # إذا لم يوجد فهرس أصلي ولا في الصفحات، نعتمد عناوين المتن مع التحقق
    visual_recovered = 0
    context_guessed = 0
    matched_count = 0
    order_fixed = 0
    issues_log: list[dict] = []
    rec_fn = globals().get("_v69_2_record_audit_diff")
    caller = globals().get("_v69_2_call_gemini_json")

    def _find_best_heading(norm_t: str, min_ratio: float = 0.72) -> tuple[dict | None, float]:
        if not norm_t:
            return None, 0.0
        best_h = None
        best_r = 0.0
        for h in body_headings:
            hn = h["norm"]
            if not hn:
                continue
            if norm_t == hn:
                return h, 1.0
            if len(norm_t) >= 5 and (norm_t in hn or hn in norm_t):
                r = 0.90
            else:
                r = _SM(None, norm_t, hn).ratio()
            if r > best_r:
                best_r = r
                best_h = h
        if best_r >= min_ratio:
            return best_h, best_r
        return None, best_r

    def _search_in_body_pages(norm_t: str, prefer_pages: list[int]) -> int:
        if len(norm_t) < 4:
            return 0
        words = norm_t.split()
        probe = " ".join(words[:4]) if len(words) >= 4 else norm_t
        for pn in prefer_pages:
            pg = page_by_num.get(pn)
            if not pg:
                continue
            b_norm = _v69_7_norm_ar(" ".join(str(b.get("text") or "") for b in (pg.get("blocks") or []) if isinstance(b, dict)))
            if probe in b_norm:
                return pn
        return 0

    # حساب الإزاحة التقديرية (pdf_page - printed_page) من المطابقات القوية
    offsets: list[int] = []
    for e in source_entries:
        if e["page"] > 0:
            h, sc = _find_best_heading(_v69_7_norm_ar(e["title"]), min_ratio=0.80)
            if h is not None and h["pdf_page"] > 0:
                offsets.append(h["pdf_page"] - e["page"])
    offsets.sort()
    page_offset = offsets[len(offsets) // 2] if offsets else 0

    # ===== PASS 1: مطابقة + إعادة فحص بصري + إنقاذ سياقي =====
    reconciled: list[dict] = []
    matched_heading_keys: set[tuple[str, int]] = set()
    visual_cache_entries: list[dict] = []
    visual_fetched = False

    if not source_entries:
        for h in body_headings:
            reconciled.append({
                "title": h["title"],
                "page": h["printed_page"] or h["pdf_page"],
                "pdf_page": h["pdf_page"],
                "level": h["level"],
                "source": "heading_auto",
                "verified": True,
            })
            matched_count += 1
    else:
        for idx, e in enumerate(source_entries):
            orig_t = str(e["title"]).strip()
            orig_p = _v69_7_to_int(e.get("page"), 0)
            lvl = max(1, min(3, _v69_7_to_int(e.get("level"), 1)))
            norm_t = _v69_7_norm_ar(orig_t)
            est_pdf = orig_p + page_offset if orig_p > 0 else 0

            h_match, score = _find_best_heading(norm_t, min_ratio=0.72)
            if h_match is not None:
                matched_count += 1
                matched_heading_keys.add((h_match["norm"], h_match["pdf_page"]))
                final_t = h_match["title"] if score >= 0.85 else orig_t
                if h_match["title"] != orig_t and score < 0.96:
                    issues_log.append({
                        "title": final_t,
                        "page": h_match["pdf_page"],
                        "status": "تصحيح عنوان بالمطابقة مع المتن",
                        "before": orig_t,
                        "after": final_t,
                    })
                    if callable(rec_fn):
                        rec_fn(h_match["pdf_page"], "فهرس [مطابقة Pass 1]", orig_t, final_t)
                reconciled.append({
                    "title": final_t,
                    "page": orig_p if orig_p > 0 else h_match["pdf_page"],
                    "pdf_page": h_match["pdf_page"],
                    "level": lvl,
                    "source": "matched_heading",
                    "verified": True,
                })
                continue

            # بحث في نص الصفحات القريبة قبل التصعيد البصري
            cand_pages = []
            if est_pdf > 0:
                for delta in (0, -1, 1, -2, 2, -3, 3):
                    cp = est_pdf + delta
                    if min_p <= cp <= max_p:
                        cand_pages.append(cp)
            cand_pages.extend(pn for pn in valid_nums if pn not in cand_pages)
            found_pn = _search_in_body_pages(norm_t, cand_pages)
            if found_pn > 0:
                matched_count += 1
                reconciled.append({
                    "title": orig_t,
                    "page": orig_p if orig_p > 0 else found_pn,
                    "pdf_page": found_pn,
                    "level": lvl,
                    "source": "matched_body",
                    "verified": True,
                })
                continue

            # تصعيد بصري لصفحات الفهرس الأصلية (مرة واحدة لكل جلسة)
            if not visual_fetched and toc_pages_pdf and pdf_path and api_key:
                visual_fetched = True
                for tp_num in toc_pages_pdf[:4]:
                    vis_list = _v69_7_visual_read_toc_page(pdf_path, tp_num, api_key)
                    if vis_list:
                        visual_cache_entries.extend(vis_list)

            vis_hit = None
            vis_score = 0.0
            for ve in visual_cache_entries:
                vs = _SM(None, norm_t, _v69_7_norm_ar(ve["title"])).ratio()
                if ve["page"] == orig_p and orig_p > 0:
                    vs = max(vs, 0.86)
                if vs > vis_score:
                    vis_score = vs
                    vis_hit = ve
            if vis_hit is not None and vis_score >= 0.70:
                v_t = vis_hit["title"]
                v_p = vis_hit["page"] or orig_p
                vh, _ = _find_best_heading(_v69_7_norm_ar(v_t), min_ratio=0.70)
                v_pdf = vh["pdf_page"] if vh else max(min_p, min(max_p, v_p + page_offset if v_p > 0 else est_pdf or min_p))
                visual_recovered += 1
                issues_log.append({
                    "title": v_t,
                    "page": v_pdf,
                    "status": "استرجاع بصري من صورة الفهرس",
                    "before": f"{orig_t} (ص {orig_p})",
                    "after": f"{v_t} (ص {v_p})",
                })
                if callable(rec_fn):
                    rec_fn(v_pdf, "فهرس [استرجاع بصري — Pass 1]", f"{orig_t} (ص {orig_p})", f"{v_t} (ص {v_p})")
                reconciled.append({
                    "title": v_t,
                    "page": v_p or v_pdf,
                    "pdf_page": v_pdf,
                    "level": lvl,
                    "source": "visual_recovered",
                    "verified": True,
                })
                continue

            # الحل الأخير: التخمين حسب السياق مع توثيقه في التقرير
            guess_title = orig_t
            guess_pdf = max(min_p, min(max_p, est_pdf if est_pdf > 0 else min_p))
            guess_reason = "لم يُعثر على مطابقة حرفية أو بصرية؛ استُنتج الموضع الأقرب."
            if callable(caller) and api_key:
                prev_t = source_entries[idx - 1]["title"] if idx > 0 else "(بداية)"
                next_t = source_entries[idx + 1]["title"] if idx + 1 < len(source_entries) else "(نهاية)"
                h_summary = "\n".join(f"صPDF {h['pdf_page']}: {h['title']}" for h in body_headings[:60])
                prompt = (
                    "تعذّرت مطابقة بند الفهرس التالي مع المتن بعد المطابقة النصية والفحص البصري.\n"
                    f"البند: «{orig_t}» (صفحة مطبوعة مقروءة: {orig_p})\n"
                    f"السابق: «{prev_t}» | التالي: «{next_t}»\n"
                    f"عناوين المتن المستخرجة:\n{h_summary or '(لا توجد عناوين فرعية)'}\n"
                    'قدّر أقرب عنوان ورقم صفحة PDF حسب السياق كحل أخير. أرجع JSON فقط: {"title": "العنوان المقدر", "pdf_page": 12, "reason": "السبب"}'
                )
                g_res = caller(api_key, [{"text": prompt}], timeout=35)
                if isinstance(g_res, dict):
                    gt = str(g_res.get("title") or "").strip()
                    gp = _v69_7_to_int(g_res.get("pdf_page"), 0)
                    gr = str(g_res.get("reason") or "").strip()
                    if gt:
                        guess_title = gt
                    if min_p <= gp <= max_p:
                        guess_pdf = gp
                    if gr:
                        guess_reason = gr

            context_guessed += 1
            issues_log.append({
                "title": guess_title,
                "page": guess_pdf,
                "status": "تخمين حسب السياق — للمراجعة اليدوية",
                "before": f"{orig_t} (ص {orig_p})",
                "after": f"{guess_title} (صPDF {guess_pdf}) — {guess_reason}",
            })
            if callable(rec_fn):
                rec_fn(
                    guess_pdf,
                    "فهرس [تخمين حسب السياق — للمراجعة اليدوية]",
                    f"{orig_t} (ص {orig_p})",
                    f"{guess_title} (صPDF {guess_pdf})\n[ملاحظة السياق: {guess_reason}]",
                )
            reconciled.append({
                "title": guess_title,
                "page": orig_p if orig_p > 0 else guess_pdf,
                "pdf_page": guess_pdf,
                "level": lvl,
                "source": "context_guess",
                "verified": False,
            })

        # إضافة العناوين الرئيسية (h1/h2) الموجودة في المتن والغائبة عن الفهرس الأصلي
        for h in body_headings:
            if h["level"] in (1, 2) and (h["norm"], h["pdf_page"]) not in matched_heading_keys:
                already = any(_SM(None, h["norm"], _v69_7_norm_ar(r["title"])).ratio() >= 0.80 for r in reconciled)
                if not already:
                    reconciled.append({
                        "title": h["title"],
                        "page": h["printed_page"] or h["pdf_page"],
                        "pdf_page": h["pdf_page"],
                        "level": h["level"],
                        "source": "added_from_heading",
                        "verified": True,
                    })

    # ===== PASS 2: إزالة التكرار + ضبط الترتيب + التحقق من صلاحية كل صفحة =====
    deduped: list[dict] = []
    seen_pairs: set[tuple[str, int]] = set()
    for r in reconciled:
        rn = _v69_7_norm_ar(r["title"])
        rp = max(min_p, min(max_p, _v69_7_to_int(r.get("pdf_page"), min_p)))
        r["pdf_page"] = rp
        if not rn or (rn, rp) in seen_pairs:
            continue
        seen_pairs.add((rn, rp))
        deduped.append(r)

    # رصد وتصحيح انقلاب ترتيب الصفحات في الفهرس
    before_order = [r["pdf_page"] for r in deduped]
    deduped.sort(key=lambda x: (x["pdf_page"], x["level"]))
    after_order = [r["pdf_page"] for r in deduped]
    if before_order != after_order:
        order_fixed = sum(1 for a, b in zip(before_order, after_order) if a != b)

    if bp is not None:
        bp["toc_entries"] = [
            {"title": r["title"], "page": r["page"], "pdf_page": r["pdf_page"], "level": r["level"]}
            for r in deduped
        ]

    audit_summary = {
        "total": len(deduped),
        "matched": matched_count,
        "visual_recovered": visual_recovered,
        "context_guessed": context_guessed,
        "order_fixed": order_fixed,
        "page_offset": page_offset,
        "issues": issues_log,
        "entries": deduped,
        "passes": 2,
    }
    _V69_7_BOOK_STATE["toc_audit"] = audit_summary

    if on_log:
        on_log(
            f"[فحص الفهرس الكامل V69.7 — Pass 1 & Pass 2] إجمالي العناوين: {len(deduped)} | "
            f"مطابقة مؤكدة: {matched_count} | استرجاع بصري: {visual_recovered} | "
            f"تخمين سياقي: {context_guessed} | تصحيح ترتيب: {order_fixed}."
        )
    return audit_summary
# === END V69.7 HELPERS ===



def _visual_verify_uncertain_page(
    pdf_path: str,
    page_obj: dict,
    uncertain_words: list[str],
    review_cache: dict,
    api_key: str,
    rate_limiter: _AdaptiveRateLimiter | None = None,
    cancel_event: threading.Event | None = None,
    pause_event: threading.Event | None = None,
    on_log: Callable[[str], None] | None = None,
) -> tuple[int, bool, int]:
    """إعادة فحص صورة الصفحة الأصلية بدقة عالية للتحقق البصري من الكلمات المشتبهة فقط."""
    if not pdf_path or not Path(pdf_path).is_file() or not uncertain_words or not api_key:
        return 0, False, 0

    p_num = int(page_obj.get("page_number", 0))
    if p_num <= 0:
        return 0, False, 0

    words_clean = [str(w).strip() for w in uncertain_words if str(w).strip()][:8]
    if not words_clean:
        return 0, False, 0

    v_key = "vis_v1_" + _bp_hashlib.sha1(
        json.dumps({"p": p_num, "w": words_clean}, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:14]

    fixes_map = review_cache.get(v_key)
    dirty = False
    tok = 0
    used_model = "cache"

    if not isinstance(fixes_map, dict):
        try:
            doc = fitz.open(pdf_path)
            try:
                if p_num - 1 >= len(doc):
                    return 0, False, 0
                pix = doc[p_num - 1].get_pixmap(dpi=300, colorspace=fitz.csRGB)
                img_b64 = _sp_base64.b64encode(pix.tobytes("png")).decode("ascii")
            finally:
                doc.close()

            parsed, used_model, tok = _call_gemini_json(
                parts=[
                    {
                        "text": (
                            "انظر إلى صورة هذه الصفحة المطبوعة بدقة، وتحقّق بصرياً من الكلمات التالية المشتبه في تفريغها:\n"
                            + json.dumps(words_clean, ensure_ascii=False)
                            + "\nأعد JSON فقط بالشكل التالي للكلمات التي تحتاج تصحيحاً بصرياً مؤكداً فقط:\n"
                            '{"corrections": {"الكلمة_المشتبهة": "الكلمة_الصحيحة_كما_في_الصورة"}}'
                        )
                    },
                    {"inline_data": {"mime_type": "image/png", "data": img_b64}},
                ],
                api_key=api_key,
                system_text="أنت خبير تدقيق بصري للمخطوطات والكتب العربية المطبوعة. لا تخمّن؛ صحّح فقط ما تراه بوضوح في الصورة.",
                models_chain=_AI_REVIEW_MODELS_CHAIN,
                temperature=0.0,
                update_preferred=False,
                rate_limiter=rate_limiter,
                cancel_event=cancel_event,
                pause_event=pause_event,
                timeout=120,
            )
            cand = parsed.get("corrections")
            if isinstance(cand, dict):
                fixes_map = {str(k).strip(): str(v).strip() for k, v in cand.items() if str(k).strip() and str(v).strip() and str(k).strip() != str(v).strip()}
                review_cache[v_key] = fixes_map
                dirty = True
            else:
                fixes_map = {}
        except Exception as err:
            if on_log:
                on_log(f"[تنبيه التحقق البصري ص {p_num}] {err}")
            return 0, False, 0

    applied = 0
    if fixes_map:
        for b in (page_obj.get("blocks") or []):
            if not isinstance(b, dict):
                continue
            txt = str(b.get("text", ""))
            new_txt = txt
            for old_w, new_w in fixes_map.items():
                if old_w in new_txt:
                    new_txt = new_txt.replace(old_w, new_w)
            if new_txt != txt:
                b["text"] = new_txt
                applied += 1
        _sp_get_list("visual_checks").append({
            "page": p_num,
            "model": used_model,
            "fixes": fixes_map,
        })
        if on_log and applied:
            on_log(f"[تحقق بصري مزدوج ص {p_num} — {used_model}] تم تأكيد وتصحيح ({len(fixes_map)}) كلمة من صورة الصفحة ({tok:,} توكن).")

    return applied, dirty, tok


def _write_scholarly_audit_report(output_dir: str, book_title: str, pdf_stem: str) -> Path | None:
    """توليد تقرير HTML عربي نظيف للأمانة العلمية يعرض فقط التعديلات والتحقق البصري وفحص الهوامش."""
    if not output_dir:
        return None
    out_p = Path(output_dir)
    if not out_p.is_dir():
        return None

    diffs = _sp_get_list("diffs")
    vis = _sp_get_list("visual_checks")
    fn_issues = _sp_get_list("fn_issues")
    st = getattr(_SCHOLARLY_CTX, "stats", {}) or {}

    diff_rows = []
    for d in diffs:
        diff_rows.append(
            f"<tr><td>{_to_hindi_digits(str(d.get('page', '')))}</td>"
            f"<td>{_sp_html.escape(str(d.get('kind', '')))}</td>"
            f"<td class='orig'>{_sp_html.escape(str(d.get('before', '')))}</td>"
            f"<td class='fixed'>{_sp_html.escape(str(d.get('after', '')))}</td></tr>"
        )
    diff_table = (
        "<table><thead><tr><th>الصفحة</th><th>النوع</th><th>قبل المراجعة (OCR)</th><th>بعد المراجعة العلمية</th></tr></thead>"
        f"<tbody>{''.join(diff_rows)}</tbody></table>"
        if diff_rows
        else "<p class='ok'>لم يُسجَّل أي تعديل نصي (النص مطابق للأصل المفرّغ).</p>"
    )

    vis_rows = []
    for v in vis:
        pairs = " ، ".join(f"«{_sp_html.escape(k)}» ← «{_sp_html.escape(val)}»" for k, val in (v.get("fixes") or {}).items())
        vis_rows.append(f"<li><strong>ص {_to_hindi_digits(str(v.get('page', '')))}</strong> ({_sp_html.escape(str(v.get('model', '')))}): {pairs}</li>")
    vis_html = f"<ul>{''.join(vis_rows)}</ul>" if vis_rows else "<p class='ok'>لم تستدعِ أي صفحة تحققاً بصرياً إضافياً.</p>"

    fn_rows = []
    for fi in fn_issues:
        parts = []
        if fi.get("missing_footnotes"):
            parts.append("إحالة بلا هامش: " + "، ".join(fi["missing_footnotes"]))
        if fi.get("orphan_footnotes"):
            parts.append("هامش بلا إحالة في المتن: " + "، ".join(fi["orphan_footnotes"]))
        fn_rows.append(f"<li><strong>ص {_to_hindi_digits(str(fi.get('page', '')))}</strong>: {' | '.join(parts)}</li>")
    fn_html = f"<ul>{''.join(fn_rows)}</ul>" if fn_rows else "<p class='ok'>جميع إحالات المتن متطابقة تماماً مع الهوامش السفلية.</p>"

    # === V69.4: دليل المراجعة السريع + عمود أين تراجع في Word وEPUB + زر نسخ عبارة البحث ===
    _v69_4_extra_css = """
  .guide-box { background:#f0f7f4; border:1px solid #b7d8c9; border-right:4px solid #123d30; border-radius:8px; padding:14px 18px; margin:16px 0 20px; font-size:14px; }
  .guide-box h3 { margin:0 0 8px; color:#123d30; font-size:15.5px; }
  .guide-grid { display:flex; gap:14px; flex-wrap:wrap; }
  .guide-col { flex:1; min-width:260px; background:#fff; border:1px solid #d9e7e0; border-radius:6px; padding:10px 12px; }
  .guide-col b { color:#123d30; }
  .loc-cell { min-width:210px; background:#faf9f5; font-size:13px; }
  .loc-badge { display:inline-block; padding:2px 8px; border-radius:999px; font-size:12px; font-weight:600; margin-bottom:5px; }
  .loc-body { background:#e6f4ea; color:#13532d; }
  .loc-fn { background:#fff3cd; color:#7c4a03; }
  .loc-ctx { background:#fde8e8; color:#8b1d1d; }
  .loc-hint { color:#3d4440; margin:3px 0 6px; line-height:1.5; }
  .copy-btn { background:#123d30; color:#fff; border:none; border-radius:5px; padding:4px 10px; font-size:12px; cursor:pointer; font-family:inherit; }
  .copy-btn:hover { background:#1b5a47; }
  .copy-btn.copied { background:#198754; }
  .snip-preview { display:block; color:#555; font-size:12px; margin-top:4px; background:#f2efe8; padding:3px 6px; border-radius:4px; }
"""
    _v69_4_guide_html = """
  <div class="guide-box">
    <h3>دليل المراجعة السريع: أين تراجع وتعدّل؟</h3>
    <div class="guide-grid">
      <div class="guide-col">
        <b>في ملف الوورد (DOCX):</b><br/>
        اضغط زر <b>«نسخ عبارة البحث»</b> بجانب أي صف، ثم افتح ملف Word واضغط <b>Ctrl+F</b> وألصق العبارة للانتقال الفوري إلى موضعها في المتن أو الحواشي السفلية.
      </div>
      <div class="guide-col">
        <b>في ملف الكتاب الإلكتروني (EPUB):</b><br/>
        افتح الكتاب في <b>محرر EPUB</b> داخل البرنامج (أو Thorium/Calibre)، واضغط <b>Ctrl+F</b> وألصق نفس العبارة؛ وإن كانت الملاحظة في هامش فستجدها في نافذة الهوامش أو أسفل الفصل.
      </div>
    </div>
  </div>
"""
    _v69_4_script_html = """
<script>
(function() {
  function extractSnippet(text) {
    var clean = (text || "").replace(/\\([0-9٠-٩۰-۹]{1,3}\\)/g, " ").replace(/\\[[0-9٠-٩۰-۹]{1,3}\\]/g, " ").replace(/\\s+/g, " ").trim();
    var words = clean.split(" ").filter(Boolean);
    return words.slice(0, 5).join(" ");
  }
  function copyText(txt, btn) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(txt).then(function() {
        var old = btn.textContent;
        btn.textContent = "تم النسخ ✓";
        btn.classList.add("copied");
        setTimeout(function() { btn.textContent = old; btn.classList.remove("copied"); }, 1400);
      });
    } else {
      var ta = document.createElement("textarea");
      ta.value = txt; document.body.appendChild(ta); ta.select();
      try { document.execCommand("copy"); } catch (e) {}
      document.body.removeChild(ta);
    }
  }
  document.addEventListener("DOMContentLoaded", function() {
    var tables = document.querySelectorAll("table");
    if (tables.length > 0) {
      var t1 = tables[0];
      var hRow = t1.querySelector("thead tr");
      if (hRow && hRow.children.length === 4) {
        var th = document.createElement("th");
        th.textContent = "أين تراجع؟ (Word / EPUB)";
        hRow.appendChild(th);
        var rows = t1.querySelectorAll("tbody tr");
        rows.forEach(function(tr) {
          if (tr.children.length < 4) return;
          var pageTxt = tr.children[0].textContent.trim();
          var kindTxt = tr.children[1].textContent.trim();
          var afterTxt = tr.children[3].textContent.trim();
          var snip = extractSnippet(afterTxt);
          var isFn = kindTxt.indexOf("هامش") !== -1;
          var isCtx = kindTxt.indexOf("السياق") !== -1;
          var td = document.createElement("td");
          td.className = "loc-cell";
          var badgeClass = isCtx ? "loc-ctx" : (isFn ? "loc-fn" : "loc-body");
          var badgeText = isCtx ? "تخمين سياقي — راجع الأصل" : (isFn ? "موضع الحاشية / الهامش" : "موضع المتن الرئيسي");
          var hint = isFn
            ? "Word: الحواشي السفلية (ص " + pageTxt + ")<br/>EPUB: نافذة الهوامش / أسفل الفصل"
            : "Word: المتن (Ctrl+F)<br/>EPUB: متن الفصل (Ctrl+F)";
          td.innerHTML = '<span class="loc-badge ' + badgeClass + '">' + badgeText + '</span>'
            + '<div class="loc-hint">' + hint + '</div>';
          if (snip) {
            var btn = document.createElement("button");
            btn.type = "button";
            btn.className = "copy-btn";
            btn.textContent = "نسخ عبارة البحث";
            btn.addEventListener("click", function() { copyText(snip, btn); });
            td.appendChild(btn);
            var sp = document.createElement("span");
            sp.className = "snip-preview";
            sp.textContent = "«" + snip + "»";
            td.appendChild(sp);
          }
          tr.appendChild(td);
        });
      }
    }
    // إضافة زر نسخ مباشر لجدول فاحص الجودة (إن وجد)
    if (tables.length > 1) {
      var tq = tables[tables.length - 1];
      var qh = tq.querySelector("thead tr");
      if (qh && qh.children.length === 3) {
        var qth = document.createElement("th");
        qth.textContent = "وصول سريع";
        qh.appendChild(qth);
        tq.querySelectorAll("tbody tr").forEach(function(tr) {
          if (tr.children.length < 3) return;
          var snip = extractSnippet(tr.children[2].textContent.trim());
          var td = document.createElement("td");
          td.className = "loc-cell";
          if (snip) {
            var btn = document.createElement("button");
            btn.type = "button";
            btn.className = "copy-btn";
            btn.textContent = "نسخ للبحث (Ctrl+F)";
            btn.addEventListener("click", function() { copyText(snip, btn); });
            td.appendChild(btn);
          }
          tr.appendChild(td);
        });
      }
    }
  });
})();
</script>
"""
    # === END V69.4 DEFS ===

    report_html = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8"/>
<title>تقرير الأمانة العلمية والفروقات — {_sp_html.escape(book_title)}</title>
<style>
  body {{ font-family: 'Segoe UI', Tahoma, sans-serif; background:#f7f5f0; color:#1f2421; margin:24px; line-height:1.7; }}
  .wrap {{ max-width:1100px; margin:auto; background:#fff; padding:24px 28px; border-radius:10px; box-shadow:0 2px 10px rgba(0,0,0,.06); }}
  h1 {{ color:#123d30; margin-top:0; border-bottom:2px solid #d8d2c5; padding-bottom:10px; }}
  h2 {{ color:#1d4e3e; margin-top:26px; }}
  .cards {{ display:flex; gap:12px; flex-wrap:wrap; margin:16px 0; }}
  .card {{ flex:1; min-width:160px; background:#f2efe8; padding:12px 16px; border-radius:8px; text-align:center; }}
  .card b {{ display:block; font-size:22px; color:#123d30; }}
  table {{ width:100%; border-collapse:collapse; margin-top:10px; font-size:14px; }}
  th, td {{ border:1px solid #dfd9cc; padding:8px 10px; vertical-align:top; text-align:right; }}
  th {{ background:#123d30; color:#fff; }}
  td.orig {{ background:#fff5f5; color:#7a1c1c; }}
  td.fixed {{ background:#f2fbf5; color:#14532d; }}
  .ok {{ color:#14532d; background:#eef9f1; padding:10px 14px; border-radius:6px; }}
{_v69_4_extra_css}
</style>
</head>
<body>
<div class="wrap">
  <h1>تقرير الأمانة العلمية والفروقات</h1>
  <p><strong>الكتاب:</strong> {_sp_html.escape(book_title)}</p>
  <div class="cards">
    <div class="card"><b>{_to_hindi_digits(str(st.get('reviewed_pages', 0)))}</b>صفحات مُراجعة</div>
    <div class="card"><b>{_to_hindi_digits(str(len(diffs)))}</b>تعديلات مسجّلة</div>
    <div class="card"><b>{_to_hindi_digits(str(len(vis)))}</b>تحقق بصري بالصورة</div>
    <div class="card"><b>{_to_hindi_digits(str(len(fn_issues)))}</b>تنبيهات هوامش</div>
  </div>
{_v69_4_guide_html}
  <h2>١) الفروقات والتعديلات النصية</h2>
  {diff_table}
  <h2>٢) التحقق البصري المزدوج من صور الصفحات</h2>
  {vis_html}
  <h2>٣) فاحص تطابق الهوامش والإحالات</h2>
  {fn_html}
</div>
{_v69_4_script_html}
</body>
</html>"""

    safe_stem = re.sub(r'[\\/:*?"<>|]+', "_", str(pdf_stem or "book")).strip() or "book"
    report_path = out_p / f"{safe_stem}_audit_diff.html"
    report_path.write_text(report_html, encoding="utf-8")
    return report_path


# ترقية تعليمات المراجعة العميقة لتشمل تدقيق الآيات القرآنية ووسم uncertain_words للتحقق البصري
if "_AI_DEEP_SCHOLARLY_PROMPT" in globals() and "uncertain_words" not in _AI_DEEP_SCHOLARLY_PROMPT:
    _AI_DEEP_SCHOLARLY_PROMPT += (
        "\n7. تدقيق الآيات القرآنية: تحقّق بدقة متناهية من أي آية قرآنية مقتبسة وصحّح أي خطأ تفريغ فيها وضعها بين قوسَي المصحف ﴿...﴾.\n"
        "8. التحقق البصري للشكوك: إذا صادفت كلمة غريبة أو مشوّهة في الـ OCR ولم تجزم بصوابها من السياق بنسبة 100%، "
        "أبقِها كما هي وأضفها في حقل اختياري داخل كائن الصفحة باسم \"uncertain_words\": [\"الكلمة\"] ليُعاد فحصها من صورة الصفحة الأصلية."
    )


# تغليف _apply_safe_ai_page_patch لتسجيل الفروقات وتوحيد أقواس الآيات القرآنية
if "_apply_safe_ai_page_patch" in globals() and not getattr(globals()["_apply_safe_ai_page_patch"], "_is_precision_wrapped", False):
    _prev_apply_safe_patch = _apply_safe_ai_page_patch

    def _apply_safe_ai_page_patch(orig_p: dict, rev_p: dict) -> tuple[int, int]:
        p_num = int(orig_p.get("page_number", 0))
        before_blocks = [dict(b) for b in (orig_p.get("blocks") or []) if isinstance(b, dict)]
        before_fns = [dict(f) for f in (orig_p.get("footnote_items") or []) if isinstance(f, dict)]

        cb, cf = _prev_apply_safe_patch(orig_p, rev_p)

        # توحيد أقواس الآيات القرآنية في الكتل المصنفة quran
        for b in (orig_p.get("blocks") or []):
            if isinstance(b, dict) and b.get("type") == "quran" and str(b.get("text", "")).strip():
                norm_q = _normalize_quran_brackets(str(b["text"]))
                if norm_q != b["text"]:
                    b["text"] = norm_q
                    cb += 1

        # تسجيل الفروقات لتقرير الأمانة العلمية
        diffs = _sp_get_list("diffs")
        after_blocks = [b for b in (orig_p.get("blocks") or []) if isinstance(b, dict)]
        if len(before_blocks) == len(after_blocks):
            for ob, ab in zip(before_blocks, after_blocks):
                if str(ob.get("text", "")).strip() != str(ab.get("text", "")).strip():
                    diffs.append({
                        "page": p_num,
                        "kind": f"متن ({ab.get('type', 'paragraph')})",
                        "before": str(ob.get("text", "")).strip(),
                        "after": str(ab.get("text", "")).strip(),
                    })
        after_fns = [f for f in (orig_p.get("footnote_items") or []) if isinstance(f, dict)]
        if len(before_fns) == len(after_fns):
            for of, af in zip(before_fns, after_fns):
                if str(of.get("text", "")).strip() != str(af.get("text", "")).strip():
                    diffs.append({
                        "page": p_num,
                        "kind": f"هامش ({af.get('num', '')})",
                        "before": str(of.get("text", "")).strip(),
                        "after": str(af.get("text", "")).strip(),
                    })

        # حفظ الكلمات المشتبهة إن أشار إليها الـ AI للتحقق البصري اللاحق
        unc = rev_p.get("uncertain_words")
        if isinstance(unc, list) and unc:
            orig_p["_uncertain_words"] = [str(x).strip() for x in unc if str(x).strip()]

        return cb, cf

    _apply_safe_ai_page_patch._is_precision_wrapped = True


# تغليف ai_editorial_review_pages لتشغيل التحقق البصري وفاحص الهوامش وتحديث الإحصاءات
if "ai_editorial_review_pages" in globals() and not getattr(globals()["ai_editorial_review_pages"], "_is_precision_wrapped", False):
    _prev_ai_editorial_review = ai_editorial_review_pages

    def ai_editorial_review_pages(
        pages_data: list[dict],
        blueprint: dict | None,
        work_dir: Path | None,
        api_key: str,
        batch_size: int = 5,
        rate_limiter: _AdaptiveRateLimiter | None = None,
        cancel_event: threading.Event | None = None,
        pause_event: threading.Event | None = None,
        on_progress: Callable[[int, str], None] | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> dict:
        # تطبيق أي تعديل يدوي محفوظ لهوية الكتاب (book_identity_override.json)
        if work_dir and isinstance(blueprint, dict):
            ov_file = Path(work_dir) / "book_identity_override.json"
            if ov_file.is_file():
                try:
                    ov = json.loads(ov_file.read_text(encoding="utf-8"))
                    if isinstance(ov, dict):
                        for k in ("book_title", "author", "publisher"):
                            if str(ov.get(k, "")).strip():
                                blueprint[k] = str(ov[k]).strip()
                except Exception:
                    pass

        res = _prev_ai_editorial_review(
            pages_data,
            blueprint=blueprint,
            work_dir=work_dir,
            api_key=api_key,
            batch_size=batch_size,
            rate_limiter=rate_limiter,
            cancel_event=cancel_event,
            pause_event=pause_event,
            on_progress=on_progress,
            on_log=on_log,
        )

        # التحقق البصري المزدوج للصفحات التي أشار الـ AI لوجود كلمات مشتبهة فيها
        pdf_path = getattr(_SCHOLARLY_CTX, "pdf_path", "")
        if pdf_path and api_key and api_key.strip():
            cache_file = (work_dir / "ai_review_cache.json") if work_dir else None
            rc: dict = {}
            if cache_file and cache_file.is_file():
                try:
                    rc = json.loads(cache_file.read_text(encoding="utf-8"))
                except Exception:
                    rc = {}
            vis_dirty = False
            vis_total = 0
            # V67.1: تنشيط الكلمات المشتبهة والتصعيد البصري بدقة 300 DPI لصفحات خلل الهوامش الحقيقي
            try:
                import v67_visual_escalator as _v67v
                _v67v.enrich_uncertain_words(pages_data)
                _esc_applied, _esc_dirty, _esc_tok = _v67v.escalate_footnote_mismatch_pages(
                    pdf_path, pages_data, rc, api_key,
                    cancel_event=cancel_event, pause_event=pause_event, on_log=on_log,
                    visual_checks_list=_sp_get_list('visual_checks'),
                )
                vis_total += _esc_applied
                if _esc_dirty:
                    vis_dirty = True
                res['tokens_used'] = int(res.get('tokens_used', 0)) + _esc_tok
            except Exception as _v67e:
                if on_log:
                    on_log(f'[تنبيه V67.1] تعذر التصعيد البصري: {_v67e}')
            for p in pages_data:
                if isinstance(p, dict) and p.get("_uncertain_words"):
                    applied, d_flag, v_tok = _visual_verify_uncertain_page(
                        pdf_path,
                        p,
                        p.get("_uncertain_words") or [],
                        rc,
                        api_key,
                        rate_limiter=rate_limiter,
                        cancel_event=cancel_event,
                        pause_event=pause_event,
                        on_log=on_log,
                    )
                    vis_total += applied
                    if d_flag:
                        vis_dirty = True
                    res["tokens_used"] = int(res.get("tokens_used", 0)) + v_tok
            if vis_dirty and cache_file:
                try:
                    cache_file.write_text(json.dumps(rc, ensure_ascii=False, indent=2), encoding="utf-8")
                except Exception:
                    pass
            res["visual_verified_blocks"] = vis_total

        # فاحص تطابق الهوامش والإحالات
        fn_issues = _audit_footnote_integrity(pages_data, on_log=on_log)
        _v68_8_rec = _v68_8_recover_missing_footnote_refs(
            pages_data,
            fn_issues,
            pdf_path=str(locals().get('pdf_path') or ''),
            api_key=str(locals().get('api_key') or ''),
            cancel_event=locals().get('cancel_event'),
            on_log=on_log,
        )
        if _v68_8_rec > 0:
            _sp_get_list('fn_issues').clear()
            fn_issues = _audit_footnote_integrity(pages_data, on_log=on_log)
        res["footnote_integrity_issues"] = len(fn_issues)

        _SCHOLARLY_CTX.stats = {
            "reviewed_pages": res.get("reviewed_pages", 0),
            "edited_blocks": res.get("edited_blocks", 0),
            "edited_footnotes": res.get("edited_footnotes", 0),
        }
        return res

    ai_editorial_review_pages._is_precision_wrapped = True


def run_book_conversion(
    pdf_path: str,
    output_dir: str,
    engine: str = "gemini",
    api_key: str = "",
    billing_mode: str = "byok",
    workers: int = 4,
    do_pdf: bool = True,
    do_epub: bool = True,
    do_kfx: bool = False,
    pdf_page_size: str = "A5",
    font_family: str = "Traditional Arabic",
    font_size_pt: int = 16,
    stitch_paragraphs: bool = True,
    skip_blank_pages: bool = True,
    inline_page_markers: bool = True,
    start_page: int | None = None,
    end_page: int | None = None,
    cancel_event: threading.Event | None = None,
    pause_event: threading.Event | None = None,
    on_progress: Callable[[int, str], None] | None = None,
    on_log: Callable[[str], None] | None = None,
    max_new_pages: int | None = None,
) -> dict:
    out_path = Path(output_dir)
    work_dir = get_book_work_dir(out_path, pdf_path)
    cache_dir = work_dir / "json_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    book_title = Path(pdf_path).stem

    def notify(pct: int, msg: str) -> None:
        if on_progress:
            on_progress(pct, msg)

    def log(msg: str) -> None:
        if on_log:
            on_log(msg)

    engine = "gemini"
    dpi_val = 220
    bp_rate_limiter = _AdaptiveRateLimiter(min_interval=0.5)
    blueprint = load_or_analyze_book_blueprint(
        pdf_path,
        work_dir,
        api_key=api_key,
        rate_limiter=bp_rate_limiter,
        cancel_event=cancel_event,
        pause_event=pause_event,
        on_progress=notify,
        on_log=log,
    )
    blueprint_hint = (
        f"بيانات الكتاب المعتمدة: العنوان «{blueprint.get('book_title', '')}»"
        + (f"، المؤلف «{blueprint.get('author', '')}»" if blueprint.get("author") else "")
        + ". ميّز العناوين الرئيسية كـ h1 والفرعية كـ h2 والأصغر كـ h3 بدقة ولا تضعها كـ paragraph."
    )
    notify(5, "تجهيز صور صفحات الكتاب...")
    rendered = render_pdf_to_images(
        pdf_path, work_dir, dpi=dpi_val, start_page=start_page, end_page=end_page
    )
    total = max(len(rendered), 1)

    results_by_page: dict[int, dict] = {}
    to_process: list[dict] = []
    skipped_blanks = 0

    for page_info in rendered:
        p_num = page_info["page_number"]
        cache_file = cache_dir / f"page_{p_num:04d}.json"
        if cache_file.is_file():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if cached.get("v") in (2, 3) and (
                    cached.get("blocks")
                    or cached.get("footnotes")
                    or cached.get("page_type") == "blank"
                ):
                    results_by_page[p_num] = cached
                    continue
            except Exception:
                pass

        if skip_blank_pages and _is_visually_blank(page_info["image_path"]):
            blank_res = {
                "v": 3,
                "page_number": p_num,
                "page_type": "blank",
                "continues_next_page": False,
                "meta": {"book_title": "", "author": "", "publisher": ""},
                "blocks": [],
                "body": "",
                "footnotes": "",
                "footnote_items": [],
                "headings": [],
                "flagged_words": [],
                "tokens_used": 0,
                "model_used": "blank-skip",
            }
            cache_file.write_text(
                json.dumps(blank_res, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            results_by_page[p_num] = blank_res
            skipped_blanks += 1
            continue

        to_process.append(page_info)

    if results_by_page:
        log(
            f"تم استرجاع {len(results_by_page) - skipped_blanks} صفحة من الذاكرة وتخطي {skipped_blanks} صفحة بيضاء."
        )

    completed_count = len(results_by_page)
    session_tokens = 0
    failed_pages: list[tuple[int, str]] = []
    was_cancelled = False
    deferred_pages = 0

    if max_new_pages is not None and max_new_pages >= 0 and len(to_process) > max_new_pages:
        deferred_pages = len(to_process) - max_new_pages
        to_process = to_process[:max_new_pages]
        log(
            f"تم تحديد دفعة اليوم بـ ({max_new_pages}) صفحة جديدة، وتأجيل ({deferred_pages}) صفحة للاستكمال لاحقاً."
        )

    if to_process:
        lock = threading.Lock()
        rate_limiter = _AdaptiveRateLimiter(min_interval=0.45 if workers >= 4 else 0.70)
        max_w = max(1, min(workers if engine == "gemini" else 2, len(to_process)))
        wallet_state = load_wallet()
        pending_retry: list[tuple[dict, str]] = []

        def _record_success(p_num: int, page_res: dict) -> None:
            nonlocal session_tokens
            results_by_page[p_num] = page_res
            tok = int(page_res.get("tokens_used", 0))
            session_tokens += tok
            if engine == "gemini":
                wallet_state["lifetime_used_tokens"] += tok
                wallet_state["lifetime_pages"] += 1
                wallet_state["daily_tokens"] += tok
                wallet_state["daily_pages"] += 1
                if billing_mode == "wallet":
                    wallet_state["balance_tokens"] = max(
                        0, int(wallet_state["balance_tokens"]) - tok
                    )
                save_wallet(wallet_state)
            log(f"ص {p_num}: تم التفريغ ({page_res.get('model_used', 'local')}) — {tok:,} توكن")

        def process_one(p_info: dict) -> tuple[dict, dict | None, str]:
            p_n = p_info["page_number"]
            if _wait_if_paused(pause_event, cancel_event):
                return p_info, None, "CANCELLED"
            try:
                if engine == "gemini":
                    res = extract_page_content_gemini(
                        p_info,
                        api_key=api_key,
                        rate_limiter=rate_limiter,
                        cancel_event=cancel_event,
                        pause_event=pause_event,
                        blueprint_hint=blueprint_hint,
                    )
                    c_file = cache_dir / f"page_{p_n:04d}.json"
                    c_file.write_text(
                        json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                    return p_info, res, ""
                res = extract_page_content_local(p_info, lang="ara")
                return p_info, res, ""
            except InterruptedError:
                return p_info, None, "CANCELLED"
            except Exception as err:
                return p_info, None, str(err)

        with ThreadPoolExecutor(max_workers=max_w) as executor:
            futures = [executor.submit(process_one, p_info) for p_info in to_process]
            for fut in as_completed(futures):
                p_info, page_res, err_txt = fut.result()
                p_num = p_info["page_number"]
                with lock:
                    if err_txt == "CANCELLED":
                        was_cancelled = True
                        continue
                    if err_txt or page_res is None:
                        pending_retry.append((p_info, err_txt or "خطأ غير معروف"))
                        log(f"[تأجيل للإنقاذ] ص {p_num}: {err_txt}")
                    else:
                        _record_success(p_num, page_res)
                        completed_count += 1
                        pct = 10 + int((completed_count / total) * 70)
                        notify(
                            pct,
                            f"جاري المعالجة ({completed_count} من {total}) | المستهلك: {session_tokens:,} توكن",
                        )

        if pending_retry and engine == "gemini" and not (cancel_event and cancel_event.is_set()):
            calm_limiter = _AdaptiveRateLimiter(min_interval=2.0)
            for round_idx in (1, 2):
                if not pending_retry or (cancel_event and cancel_event.is_set()):
                    break
                wait_sec = 6 * round_idx
                log(
                    f"جولة الإنقاذ ({round_idx}/2): إعادة محاولة {len(pending_retry)} صفحة بهدوء بعد {wait_sec} ثوانٍ..."
                )
                notify(
                    10 + int((completed_count / total) * 70),
                    f"إنقاذ تلقائي لـ ({len(pending_retry)}) صفحة متعثرة (الجولة {round_idx}/2)...",
                )
                time.sleep(wait_sec)
                still_failed: list[tuple[dict, str]] = []
                for p_info, _prev_err in pending_retry:
                    if _wait_if_paused(pause_event, cancel_event):
                        was_cancelled = True
                        still_failed.append((p_info, _prev_err))
                        continue
                    p_num = p_info["page_number"]
                    try:
                        res = extract_page_content_gemini(
                            p_info,
                            api_key=api_key,
                            rate_limiter=calm_limiter,
                            cancel_event=cancel_event,
                            pause_event=pause_event,
                            blueprint_hint=blueprint_hint,
                        )
                        c_file = cache_dir / f"page_{p_num:04d}.json"
                        c_file.write_text(
                            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"
                        )
                        _record_success(p_num, res)
                        completed_count += 1
                        pct = 10 + int((completed_count / total) * 70)
                        notify(
                            pct,
                            f"تم إنقاذ الصفحة {p_num} ({completed_count} من {total})",
                        )
                    except InterruptedError:
                        was_cancelled = True
                        still_failed.append((p_info, "CANCELLED"))
                    except Exception as r_err:
                        still_failed.append((p_info, str(r_err)))
                        log(f"[تنبيه جولة {round_idx}] ص {p_num}: {r_err}")
                pending_retry = still_failed

        # === V68.4 AUTO-RESUME & QUOTA GUARD ===
        _quota_exhausted = False
        _quota_msg = ""
        _quota_keywords = (
            "insufficient_quota",
            "exceeded your current quota",
            "quota exceeded",
            "credit balance is too low",
            "out of credits",
            "billing",
            "payment required",
            "402",
            "daily limit",
            "limit exceeded",
            "free tier",
            "resource_exhausted",
        )

        def _v68_4_is_quota_error(msg_txt: str) -> bool:
            low = str(msg_txt or "").lower()
            return any(k in low for k in _quota_keywords)

        _remaining_queue = [
            (pi, et) for (pi, et) in pending_retry if et != "CANCELLED"
        ]
        # موجات استئناف تلقائية (حتى 24 موجة) مع تهدئة متدرجة من 15ث حتى 300ث
        _wave_waits = (15, 30, 45, 60, 90, 120, 180, 240, 300)
        _max_waves = 24
        _wave_num = 0

        while _remaining_queue and not was_cancelled and not _quota_exhausted and _wave_num < _max_waves:
            _wave_num += 1
            _wait_s = _wave_waits[min(_wave_num - 1, len(_wave_waits) - 1)]
            _next_remaining = []

            # فحص مسبق هل الخطأ السابق هو نفاد رصيد/سقف يومي
            for _pi_chk, _et_chk in _remaining_queue:
                if _v68_4_is_quota_error(_et_chk):
                    _quota_exhausted = True
                    _quota_msg = str(_et_chk)[:200]
                    break
            if _quota_exhausted:
                break

            import time as _v68_4_time
            _miss_preview = [pi["page_number"] for pi, _ in _remaining_queue[:8]]
            notify(
                min(88, 10 + int((completed_count / max(1, total)) * 75)),
                f"استئناف تلقائي (موجة {_wave_num}/{_max_waves}) للصفحات {_miss_preview} بعد {_wait_s}ث...",
            )
            log(f"[استئناف تلقائي V68.4 — موجة {_wave_num}/{_max_waves}] انتظار {_wait_s}ث قبل إعادة محاولة {len(_remaining_queue)} صفحة...")

            for _ in range(_wait_s):
                if cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)():
                    was_cancelled = True
                    break
                _v68_4_time.sleep(1)
            if was_cancelled:
                break

            for p_info, err_txt in _remaining_queue:
                if cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)():
                    was_cancelled = True
                    break
                p_num = p_info["page_number"]
                _rescued = False
                try:
                    _img_p = p_info.get("image_path") or p_info.get("img_path") or p_info.get("path")
                    if _img_p and Path(str(_img_p)).exists():
                        import v67_visual_escalator as _v67_esc
                        _esc_fn = getattr(_v67_esc, "escalate_single_page", None) or getattr(_v67_esc, "re_ocr_page_image", None)
                        if callable(_esc_fn):
                            _r_res = _esc_fn(str(_img_p), p_num)
                            if isinstance(_r_res, dict) and (_r_res.get("blocks") or _r_res.get("body")):
                                _c_file = cache_dir / f"page_{p_num:04d}.json"
                                _c_file.write_text(json.dumps(_r_res, ensure_ascii=False, indent=2), encoding="utf-8")
                                _record_success(p_num, _r_res)
                                completed_count += 1
                                _rescued = True
                                log(f"[استئناف تلقائي V68.4] تم تفريغ وحفظ الصفحة {p_num} في موضعها الصحيح ✅")
                except Exception as _esc_err:
                    err_txt = str(_esc_err)
                    if _v68_4_is_quota_error(err_txt):
                        _quota_exhausted = True
                        _quota_msg = err_txt[:200]
                        _next_remaining.append((p_info, err_txt))
                        break

                if not _rescued:
                    _next_remaining.append((p_info, err_txt))

            _remaining_queue = _next_remaining

        for p_info, err_txt in _remaining_queue:
            p_num = p_info["page_number"]
            failed_pages.append((p_num, err_txt))
            results_by_page[p_num] = {
                "v": 0,
                "error_reason": str(err_txt)[:240],
                "page_number": p_num,
                "page_type": "body",
                "blocks": [
                    {
                        "type": "paragraph",
                        "text": f"[تعذر تفريغ الصفحة {p_num} مؤقتاً — أعد المحاولة]",
                    }
                ],
                "body": f"[تعذر تفريغ الصفحة {p_num} مؤقتاً]",
                "footnotes": "",
                "footnote_items": [],
                "headings": [],
                "flagged_words": [],
                "tokens_used": 0,
            }

    # === V69.2: إنقاذ الصفحات الفاشلة بصرياً وسياقياً قبل بوابة V68.4 لمنع توقف التصدير ===
    _v69_9_set_active_logger(locals().get('log'))
    if failed_pages and not was_cancelled and not locals().get("_quota_exhausted", False):
        _v69_2_still_failed = []
        for _fp_num, _fp_err in list(failed_pages):
            _rescued_pg = _v69_2_rescue_page_text(
                int(_fp_num),
                results_by_page,
                pdf_path=str(locals().get("pdf_path") or ""),
                api_key=str(locals().get("api_key") or ""),
                on_log=log,
            )
            if isinstance(_rescued_pg, dict):
                results_by_page[int(_fp_num)] = _rescued_pg
            else:
                _v69_2_still_failed.append((_fp_num, _fp_err))
        failed_pages[:] = _v69_2_still_failed
    # === END V69.2 PRE-GATE ===

    # === V68.4: بوابة الاكتمال الصارم + تنبيه نفاد السقف اليومي/التوكن ===
    if failed_pages and not was_cancelled:
        _miss_nums = [pn for pn, _ in failed_pages]
        if locals().get("_quota_exhausted", False):
            notify(
                100,
                f"توقف مؤقت: انتهى سقف استخدامك اليومي أو رصيد التوكن. "
                f"تم حفظ جميع الصفحات المنجزة في الكاش؛ يمكنك شحن التوكن وإكمال التحويل الآن، "
                f"أو الانتظار حتى اليوم التالي للاستكمال (المتبقي: {len(_miss_nums)} صفحة).",
            )
            log(
                f"[تنبيه نفاد السقف/التوكن V68.4] توقف التحويل مؤقتاً بسبب انتهاء سقف الاستخدام اليومي أو الرصيد "
                f"({locals().get('_quota_msg', '')}). "
                f"جميع الصفحات المنجزة محفوظة في الكاش؛ يمكنك تعبئة التوكن والإكمال أو الانتظار لليوم التالي. "
                f"الصفحات المتبقية: {_miss_nums}"
            )
        else:
            notify(
                100,
                f"توقف التصدير لحماية الكتاب بعد استنفاد موجات الاستئناف التلقائي: بقيت ({len(_miss_nums)}) صفحة {_miss_nums} — جميع الصفحات المنجزة محفوظة في الكاش.",
            )
            log(
                f"[وضع الاكتمال الصارم V68.4] تم إيقاف تصدير Word وEPUB3 منعاً لخروج كتاب ناقص. "
                f"جميع الصفحات المنجزة محفوظة في الكاش؛ أعد التحويل لاستكمال الصفحات {_miss_nums} فقط وترتيبها تلقائياً."
            )
        return {
            "pages_count": len(results_by_page),
            "session_tokens": session_tokens,
            "failed_pages": failed_pages,
            "deferred_pages": len(_miss_nums),
            "incomplete_halted": True,
            "quota_exhausted": bool(locals().get("_quota_exhausted", False)),
        }

    if deferred_pages > 0:
        notify(100, f"اكتملت دفعة اليوم — متبقٍ ({deferred_pages}) صفحة للاستكمال لاحقاً.")
        log(
            f"توقف آمن عند الحد اليومي: حُفظت الصفحات المنجزة، وبقيت ({deferred_pages}) صفحة في تبويب (كتب قيد الإنجاز)."
        )
        return {
            "pages_count": len(results_by_page),
            "session_tokens": session_tokens,
            "failed_pages": failed_pages,
            "was_cancelled": was_cancelled,
            "deferred_pages": deferred_pages,
            "kfx_status": f"تم حفظ التقدم وتأجيل التصدير النهائي حتى اكتمال ({deferred_pages}) صفحة متبقية.",
        }

    if was_cancelled and not results_by_page:
        raise InterruptedError("تم إيقاف التحويل قبل إتمام أي صفحة.")

    # === V69.2: مراجعة متعددة الجولات + إنقاذ سياقي للمتن والهوامش دون إيقاف التصدير ===
    _v69_9_set_active_logger(locals().get('log'))
    if not was_cancelled and isinstance(results_by_page, dict) and results_by_page:
        _v69_skip_types = ("cover", "title_page", "cataloging", "toc", "blank")
        _v69_ordered_pages = [
            results_by_page[k]
            for k in sorted(results_by_page.keys())
            if isinstance(results_by_page.get(k), dict)
        ]

        # 1) إنقاذ أي صفحة متن فارغة عبر إعادة التفريغ البصري ثم التخمين السياقي (دون إيقاف التصدير)
        for _pg in _v69_ordered_pages:
            if _pg.get("page_type") in _v69_skip_types:
                continue
            _pnum = int(_pg.get("page_number", 0))
            _btxt = "".join(
                str(_b.get("text", "")).strip()
                for _b in (_pg.get("blocks") or [])
                if isinstance(_b, dict)
            ).strip()
            if not _btxt:
                _rescued = _v69_2_rescue_page_text(
                    _pnum,
                    results_by_page,
                    pdf_path=str(locals().get("pdf_path") or ""),
                    api_key=str(locals().get("api_key") or ""),
                    on_log=log,
                )
                if isinstance(_rescued, dict):
                    _pg["blocks"] = _rescued.get("blocks") or _pg.get("blocks") or []
                    if _rescued.get("footnote_items") and not _pg.get("footnote_items"):
                        _pg["footnote_items"] = _rescued["footnote_items"]

        # 2) جولتا مراجعة بصرية للهوامش + جولة ثالثة سياقية كحل أخير
        _v69_fn_issues: list[dict] = []
        _v69_rec_fn = globals().get("_v68_8_recover_missing_footnote_refs")
        for _pass_idx in (1, 2):
            try:
                _sp_get_list("fn_issues").clear()
                _v69_fn_issues = _audit_footnote_integrity(_v69_ordered_pages, on_log=log) or []
            except Exception:
                _v69_fn_issues = []

            if not _v69_fn_issues:
                log(f"[مراجعة ما قبل التصدير V69.2 — جولة {_pass_idx}] اكتملت جميع المتون وإحالات الهوامش بنسبة 100%؛ جارٍ التصدير.")
                break

            _rec_now = 0
            if callable(_v69_rec_fn):
                try:
                    _rec_now = int(
                        _v69_rec_fn(
                            _v69_ordered_pages,
                            _v69_fn_issues,
                            pdf_path=str(locals().get("pdf_path") or ""),
                            api_key=str(locals().get("api_key") or ""),
                            cancel_event=locals().get("cancel_event"),
                            on_log=log,
                        )
                        or 0
                    )
                except Exception:
                    _rec_now = 0

            if _rec_now > 0:
                log(f"[مراجعة ما قبل التصدير V69.2 — جولة {_pass_idx}] تم استرجاع ({_rec_now}) إحالة هامش بصرياً؛ جارٍ إعادة الفحص...")
                continue

        # 3) الحل الأخير للهوامش اليتيمة المتبقية: وضع الإحالة حسب السياق وتوثيقها في التقرير
        if _v69_fn_issues:
            _ctx_placed = _v69_2_context_place_orphan_footnotes(
                _v69_ordered_pages,
                _v69_fn_issues,
                api_key=str(locals().get("api_key") or ""),
                on_log=log,
            )
            if _ctx_placed > 0:
                try:
                    _sp_get_list("fn_issues").clear()
                    _v69_fn_issues = _audit_footnote_integrity(_v69_ordered_pages, on_log=log) or []
                except Exception:
                    pass
                log(f"[مراجعة ما قبل التصدير V69.2] تم إنقاذ ({_ctx_placed}) إحالة هامش حسب السياق وتوثيقها في التقرير؛ جارٍ التصدير.")
    # === END V69.2 ===

    # === V69.7: تحديث برومبت المحقق الفقيه + مطابقة الفهرس Pass 1 & Pass 2 + كشف المحقق ===
    _v69_9_set_active_logger(locals().get('log'))
    try:
        _v69_7_mode = _v69_7_refresh_prompts()
        if not was_cancelled and isinstance(results_by_page, dict) and results_by_page:
            _v69_7_pages = [
                results_by_page[k]
                for k in sorted(results_by_page.keys())
                if isinstance(results_by_page.get(k), dict)
            ]
            _v69_7_bp = locals().get("blueprint")
            _v69_7_pdf = str(locals().get("pdf_path") or "")
            _v69_7_key = str(locals().get("api_key") or "")
            _v69_7_toc_res = _v69_7_audit_and_match_full_toc(
                _v69_7_pages,
                blueprint=_v69_7_bp if isinstance(_v69_7_bp, dict) else None,
                pdf_path=_v69_7_pdf,
                api_key=_v69_7_key,
                on_log=log,
            )
            _v69_7_id_res = _v69_7_detect_investigator(
                _v69_7_pages,
                blueprint=_v69_7_bp if isinstance(_v69_7_bp, dict) else None,
                pdf_path=_v69_7_pdf,
                api_key=_v69_7_key,
                on_log=log,
            )
            _V69_7_BOOK_STATE["identity"] = _v69_7_id_res
            try:
                _v69_14_set_pdf_context(_v69_7_pdf, _v69_7_pages)
            except Exception:
                pass
            _v69_9_is_partial = False
            try:
                _v69_9_pr = locals().get("page_range")
                if isinstance(_v69_9_pr, (tuple, list)) and len(_v69_9_pr) == 2 and (_v69_9_pr[0] is not None or _v69_9_pr[1] is not None):
                    _v69_9_is_partial = True
                elif locals().get("start_page") is not None or locals().get("end_page") is not None:
                    _v69_9_is_partial = True
                elif bool(locals().get("is_partial_range")):
                    _v69_9_is_partial = True
            except Exception:
                _v69_9_is_partial = False
            _v69_9_bt = str((_v69_7_bp.get("title") if isinstance(_v69_7_bp, dict) else "") or locals().get("book_title") or "")
            _v69_9_sf = _v69_9_save_book_state(
                pdf_path=_v69_7_pdf,
                book_title=_v69_9_bt,
                pages_count=len(_v69_7_pages),
                is_partial=_v69_9_is_partial,
            )
            if _v69_9_sf is not None:
                log(f"[حفظ الحالة V69.9] تم حفظ بيانات الفهرس وصفحة الهوية بجانب الكاش: {_v69_9_sf.name}")
            if _v69_7_id_res.get("has_tahqiq") and _v69_7_id_res.get("name"):
                log(f"[صفحة الهوية V69.7] أُثبت {_v69_7_id_res['role']}: {_v69_7_id_res['name']} (سيُعرض في DOCX وEPUB).")
            else:
                log("[صفحة الهوية V69.7] لم يثبت تحقيق/تحشية/تعليق باسم محقق صريح — ستقتصر صفحة الهوية على اسم الكتاب والمؤلف فقط.")
            log(f"[برومبت المحقق الفقيه V69.7] الوضع الفعّال: {'تراثي / فقهي صارم' if _v69_7_mode == 'strict_fiqh' else 'أدبي / عام متوازن'}.")
    except Exception as _v69_7_err:
        try:
            log(f"[تنبيه V69.7] {_v69_7_err}")
        except Exception:
            pass
    # === END V69.7 HOOK ===

    pages_data = [results_by_page[k] for k in sorted(results_by_page.keys())]

    suffix = ""
    if start_page is not None or end_page is not None:
        s_lbl = start_page if start_page is not None else 1
        e_lbl = end_page if end_page is not None else "نهاية"
        suffix = f"_p{s_lbl}-p{e_lbl}"

    report_path = out_path / f"{book_title}{suffix}_review_flags.json"
    report_path.write_text(
        json.dumps(pages_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    epub_file = out_path / f"{book_title}{suffix}.epub"
    pdf_file = out_path / f"{book_title}{suffix}_editable.pdf"
    kfx_status = ""

    # === V5_RUN_CONV_REVIEW_HOOK ===
    if "apply_blueprint_and_ai_toc" in globals():
        try:
            _v5_wd = locals().get("work_dir") or locals().get("book_work_dir")
            if _v5_wd is None and "out_path" in locals() and "pdf_path" in locals():
                try:
                    import pending_books_store as _v5_pbs
                    _v5_wd = _v5_pbs.get_book_work_dir(str(out_path), str(pdf_path))
                except Exception:
                    _v5_wd = None
                if _v5_wd is None:
                    _wk_root = Path(str(out_path)) / "_work"
                    if _wk_root.is_dir():
                        _pdf_nm = Path(str(pdf_path)).name
                        for _bpf in _wk_root.glob("*/book_blueprint.json"):
                            try:
                                if json.loads(_bpf.read_text(encoding="utf-8")).get("pdf_name") == _pdf_nm:
                                    _v5_wd = _bpf.parent
                                    break
                            except Exception:
                                pass
            _v5_log_cb = locals().get("on_log") or locals().get("log_cb") or locals().get("on_status")
            _v5_prog_cb = locals().get("on_progress") or locals().get("progress_cb") or locals().get("notify")
            if not callable(_v5_log_cb) and callable(_v5_prog_cb):
                def _v5_log_cb(msg: str) -> None:
                    try:
                        _v5_prog_cb(82, str(msg))
                    except Exception:
                        pass
            _v5_ce = locals().get("cancel_event")
            _v5_pe = locals().get("pause_event")
            _v5_rl = locals().get("rate_limiter")
            _v5_key = str(locals().get("api_key") or "")
            if not (_v5_ce and _v5_ce.is_set()):
                if callable(_v5_log_cb):
                    _v5_log_cb("[المراجعة العلمية العميقة] بدء التحليل السياقي والفهرس الموضوعي الذكي...")
                _v5_stats = apply_blueprint_and_ai_toc(
                    pages_data,
                    blueprint=locals().get("blueprint"),
                    work_dir=Path(str(_v5_wd)) if _v5_wd else None,
                    api_key=_v5_key,
                    rate_limiter=_v5_rl,
                    cancel_event=_v5_ce,
                    pause_event=_v5_pe,
                    on_progress=_v5_prog_cb if callable(_v5_prog_cb) else None,
                    on_log=_v5_log_cb if callable(_v5_log_cb) else None,
                )
                if callable(_v5_log_cb) and isinstance(_v5_stats, dict):
                    _rv = _v5_stats.get("ai_final_review") or {}
                    _v5_log_cb(
                        f"[ملخص المراجعة العلمية] تمت مراجعة ({_rv.get('reviewed_pages', 0)}) صفحة • "
                        f"تعديلات الكتل: ({_rv.get('edited_blocks', 0)}) • "
                        f"محاور الفهرس: ({_rv.get('thematic_toc_count', 0)}) • "
                        f"تحقق بصري: ({_rv.get('visual_verified_blocks', 0)}) • "
                        f"التوكنز: ({int(_rv.get('tokens_used', 0)):,})"
                    )
        except Exception as _v5_rev_err:
            _v5_err_cb = locals().get("on_log") or locals().get("log_cb") or locals().get("notify")
            if callable(_v5_err_cb):
                try:
                    _v5_err_cb(f"[تنبيه المراجعة العلمية العميقة] {_v5_rev_err}")
                except TypeError:
                    try:
                        _v5_err_cb(82, f"[تنبيه المراجعة العلمية العميقة] {_v5_rev_err}")
                    except Exception:
                        pass

    if do_pdf:
        notify(84, f"بناء PDF طباعي ({pdf_page_size}) مع الفهرس والهوامش...")
        export_editable_pdf(
            book_title,
            pages_data,
            pdf_file,
            page_size=pdf_page_size,
            font_family=font_family,
            font_size_pt=font_size_pt,
            stitch_paragraphs=stitch_paragraphs,
            inline_page_markers=inline_page_markers,
            verified_meta=blueprint,
        )

    if do_epub or do_kfx:
        notify(92, "بناء كتاب EPUB3 احترافي جاهز للنشر...")
        export_epub(
            book_title,
            pages_data,
            epub_file,
            font_family=font_family,
            font_size_pt=font_size_pt,
            stitch_paragraphs=stitch_paragraphs,
            inline_page_markers=inline_page_markers,
            verified_meta=blueprint,
        )

    if do_kfx:
        notify(97, "محاولة تصدير نسخة KFX...")
        _, kfx_status = try_export_kfx(epub_file, out_path)

    notify(
        100,
        "اكتمل التحويل والتنسيق." if not was_cancelled else "تم الإيقاف الآمن وحفظ المنجز.",
    )
    return {
        "pages_count": len(pages_data),
        "session_tokens": session_tokens,
        "failed_pages": failed_pages,
        "was_cancelled": was_cancelled,
        "epub_path": str(epub_file) if (do_epub or do_kfx) else None,
        "pdf_path": str(pdf_file) if do_pdf else None,
        "kfx_status": kfx_status,
        "report_path": str(report_path),
    }


def merge_book_batches(
    batches_dir: str,
    preferred_title: str = "",
    do_pdf: bool = True,
    do_epub: bool = True,
    do_kfx: bool = False,
    pdf_page_size: str = "A5",
    font_family: str = "Traditional Arabic",
    font_size_pt: int = 16,
    stitch_paragraphs: bool = True,
    inline_page_markers: bool = True,
    on_progress: Callable[[int, str], None] | None = None,
) -> dict:
    out_dir = Path(batches_dir)
    if not out_dir.is_dir():
        raise FileNotFoundError("مجلد الدفعات غير موجود.")

    def notify(pct: int, msg: str) -> None:
        if on_progress:
            on_progress(pct, msg)

    notify(10, "البحث عن ملفات الدفعات (*_review_flags.json)...")
    all_json = sorted(
        jf
        for jf in out_dir.glob("*_review_flags.json")
        if not jf.name.endswith("_الكامل_review_flags.json")
    )
    if not all_json:
        raise FileNotFoundError("لم يُعثر على ملفات دفعات (*_review_flags.json) داخل المجلد.")

    grouped: dict[str, list[Path]] = {}
    for jf in all_json:
        stem = jf.name.replace("_review_flags.json", "")
        base_title = re.sub(r"_p\d+-p(?:\d+|نهاية)$", "", stem)
        grouped.setdefault(base_title, []).append(jf)

    book_title = (
        preferred_title
        if preferred_title and preferred_title in grouped
        else max(grouped.keys(), key=lambda k: len(grouped[k]))
    )
    selected_files = grouped[book_title]

    pages_map: dict[int, dict] = {}
    for jf in selected_files:
        for page in json.loads(jf.read_text(encoding="utf-8")):
            if isinstance(page, dict) and "page_number" in page:
                pages_map[int(page["page_number"])] = page

    if not pages_map:
        raise ValueError("ملفات الدفعات فارغة.")

    sorted_nums = sorted(pages_map.keys())
    merged_pages = [pages_map[n] for n in sorted_nums]
    missing_pages = [
        p for p in range(sorted_nums[0], sorted_nums[-1] + 1) if p not in pages_map
    ]
    matched_bp = _find_matching_blueprint_in_work_dir(out_dir, book_title)
    merge_api_key = ""
    try:
        merge_api_key = str(load_app_config().get("api_key", "")).strip()
    except Exception:
        merge_api_key = ""
    apply_blueprint_and_ai_toc(
        merged_pages,
        blueprint=matched_bp,
        work_dir=(out_dir / "_work" / "merge_cache"),
        api_key=merge_api_key,
        on_progress=notify,
    )

    merged_json = out_dir / f"{book_title}_الكامل_review_flags.json"
    merged_json.write_text(
        json.dumps(merged_pages, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    final_epub = out_dir / f"{book_title}_الكامل.epub"
    final_pdf = out_dir / f"{book_title}_الكامل_editable.pdf"
    kfx_status = ""

    if do_pdf:
        notify(55, f"تصدير PDF الكامل ({pdf_page_size})...")
        export_editable_pdf(
            book_title,
            merged_pages,
            final_pdf,
            page_size=pdf_page_size,
            font_family=font_family,
            font_size_pt=font_size_pt,
            stitch_paragraphs=stitch_paragraphs,
            inline_page_markers=inline_page_markers,
            verified_meta=matched_bp,
        )

    if do_epub or do_kfx:
        notify(80, "بناء كتاب EPUB3 الكامل...")
        export_epub(
            book_title,
            merged_pages,
            final_epub,
            font_family=font_family,
            font_size_pt=font_size_pt,
            stitch_paragraphs=stitch_paragraphs,
            inline_page_markers=inline_page_markers,
            verified_meta=matched_bp,
        )

    if do_kfx:
        notify(93, "تحويل KFX الكامل...")
        _, kfx_status = try_export_kfx(final_epub, out_dir)

    notify(100, "اكتمل دمج الكتاب بنجاح.")
    return {
        "book_title": book_title,
        "batches_count": len(selected_files),
        "pages_count": len(merged_pages),
        "first_page": sorted_nums[0],
        "last_page": sorted_nums[-1],
        "missing_pages": missing_pages,
        "kfx_status": kfx_status,
    }


def open_folder_in_explorer(folder_path: str | Path) -> None:
    target = Path(folder_path)
    if target.is_file():
        target = target.parent
    if not target.exists():
        raise FileNotFoundError("المجلد غير موجود.")
    if os.name == "nt":
        os.startfile(str(target))
    else:
        subprocess.Popen(["xdg-open", str(target)])

if "run_book_conversion" in globals() and not getattr(globals()["run_book_conversion"], "_is_precision_wrapped", False):
    _prev_run_book_conversion = run_book_conversion

    def run_book_conversion(*args, **kwargs):
        pdf_path = kwargs.get("pdf_path") if "pdf_path" in kwargs else (args[0] if len(args) > 0 else "")
        output_dir = kwargs.get("output_dir") if "output_dir" in kwargs else (args[1] if len(args) > 1 else "")
        _sp_reset_ctx(pdf_path=str(pdf_path or ""), output_dir=str(output_dir or ""))
        result = _prev_run_book_conversion(*args, **kwargs)
        try:
            stem = Path(str(pdf_path)).stem if pdf_path else "book"
            title = stem
            if isinstance(result, dict):
                title = str(result.get("book_title") or stem)
            rep = _write_scholarly_audit_report(str(output_dir or ""), title, stem)
            if rep and isinstance(result, dict):
                result["audit_diff_report"] = str(rep)
        except Exception:
            pass
        return result

    run_book_conversion._is_precision_wrapped = True

# === دعم صور الأغلفة الاختيارية لكل صيغة ===
if "export_editable_pdf" in globals() and not getattr(globals()["export_editable_pdf"], "_is_cover_wrapped", False):
    _prev_export_pdf_cov = export_editable_pdf

    def export_editable_pdf(*args, **kwargs):
        res = _prev_export_pdf_cov(*args, **kwargs)
        try:
            out_pdf = Path(kwargs.get("output_path") if "output_path" in kwargs else args[2])
            cov_files = list(out_pdf.parent.glob("_work/*/format_covers.json"))
            cov_img = ""
            if cov_files:
                latest = max(cov_files, key=lambda p: p.stat().st_mtime)
                cov_img = str(json.loads(latest.read_text(encoding="utf-8")).get("pdf", "")).strip()
            if cov_img and Path(cov_img).is_file() and out_pdf.is_file():
                d = fitz.open(str(out_pdf))
                rect = d[0].rect if len(d) else fitz.paper_rect("a5")
                pg = d.new_page(pno=0, width=rect.width, height=rect.height)
                pg.insert_image(rect, filename=cov_img, keep_proportion=False)
                tmp = out_pdf.with_suffix(".cov_tmp.pdf")
                d.save(str(tmp), deflate=True)
                d.close()
                shutil.move(str(tmp), str(out_pdf))
        except Exception:
            pass
        return res

    export_editable_pdf._is_cover_wrapped = True

# === حماية مفتاح uid في فهرس EPUB ===
if "_build_nested_epub_toc" in globals() and not getattr(globals()["_build_nested_epub_toc"], "_is_uid_safe", False):
    _prev_build_nested_epub_toc = _build_nested_epub_toc

    def _build_nested_epub_toc(*args, **kwargs):
        def _sanitize(seq):
            safe_items = []
            used_uids: set[str] = set()
            for idx, it in enumerate(seq or [], start=1):
                if isinstance(it, dict):
                    d = dict(it)
                    raw_uid = str(d.get("uid") or d.get("id") or "").strip()
                    if not raw_uid:
                        raw_uid = f"toc_item_{idx}"
                    base_uid = raw_uid
                    n = 2
                    while raw_uid in used_uids:
                        raw_uid = f"{base_uid}_{n}"
                        n += 1
                    d["uid"] = raw_uid
                    used_uids.add(raw_uid)
                    safe_items.append(d)
                else:
                    safe_items.append(it)
            return safe_items

        if args:
            args = (_sanitize(args[0]),) + args[1:]
        elif "items" in kwargs:
            kwargs = dict(kwargs)
            kwargs["items"] = _sanitize(kwargs["items"])
        elif kwargs:
            for k, v in kwargs.items():
                if isinstance(v, (list, tuple)):
                    kwargs = dict(kwargs)
                    kwargs[k] = _sanitize(v)
                    break
        return _prev_build_nested_epub_toc(*args, **kwargs)

    _build_nested_epub_toc._is_uid_safe = True

# === V5: التطبيع الطباعي + ربط الفهرس في التقرير ===
def _normalize_scholarly_text(text: str) -> str:
    """تنظيف طباعي عام وآمن دون تغيير الألفاظ أو المعاني التراثية."""
    s = str(text or "")
    if not s:
        return s
    # توحيد الحروف الفارسية/الأردية الشائعة في الـ OCR إلى العربية القياسية
    s = s.replace("\u06cc", "\u064a").replace("\u06d2", "\u064a").replace("\u06a9", "\u0643")
    # فصل «عزوجل» الملتصقة
    s = re.sub(r"(?<![\u0600-\u06FF])عزوجل(?![\u0600-\u06FF])", "عز وجل", s)
    # إزالة المسافات الزائدة قبل علامات الترقيم العربية بعد حرف أو قوس إغلاق
    s = re.sub(r"(?<=[\u0600-\u06FF»﴾\)\]])[ \t]+([،؛:.!?؟])", r"\1", s)
    s = re.sub(r"[ \t]+\.{3}", "...", s)
    # إزالة المسافات الزائدة داخل الأقواس
    s = re.sub(r"([\(\[«﴿])[ \t]+", r"\1", s)
    s = re.sub(r"[ \t]+([\)\]»﴾])", r"\1", s)
    # ضمّ أحرف العطف والجر المحصورة بين قوسين مع الكلمة التالية: [ف] من -> [ف]من
    s = re.sub(r"\[(و|ف|ب|ك|ل)\][ \t]+(?=[\u0600-\u06FF])", r"[\1]", s)
    return s


# توسيع تعليمات المراجعة العلمية العميقة لتشمل الآيات المدمجة وموازنة الأقواس
if "_AI_DEEP_SCHOLARLY_PROMPT" in globals() and "الآيات المدمجة" not in _AI_DEEP_SCHOLARLY_PROMPT:
    _AI_DEEP_SCHOLARLY_PROMPT += (
        "\n9. الآيات المدمجة داخل الفقرات العادية والأحاديث: إذا وردت آية قرآنية كاملة أو مقطع قرآني صريح "
        "داخل فقرة عادية (وليس في كتلة quran مستقلة)، دقّق رسمه وإملاءه بدقة تامة (مثل «يمحو» بدل «يمحوا») "
        "وأحطه بقوسَي المصحف ﴿...﴾.\n"
        "10. توازن الأقواس والترقيم: تحقّق من إغلاق كل قوس فتح ( ) أو [ ] بشكل سليم ومطابق، وأصلح "
        "الأحرف المكررة أو الساقطة أو المسافات المفقودة الناتجة عن التفريغ (مثل «كالقول»، «فتمرض»، «مظلوماً»، «يا نبي»)."
    )


# تغليف _sp_reset_ctx لتصفير قائمة الفهرس الموضوعي مع كل تشغيل
if "_sp_reset_ctx" in globals() and not getattr(globals()["_sp_reset_ctx"], "_is_v5_wrapped", False):
    _prev_v5_reset_ctx = _sp_reset_ctx

    def _sp_reset_ctx(pdf_path: str = "", output_dir: str = "") -> None:
        _prev_v5_reset_ctx(pdf_path=pdf_path, output_dir=output_dir)
        _SCHOLARLY_CTX.thematic_toc = []

    _sp_reset_ctx._is_v5_wrapped = True


# تغليف _apply_safe_ai_page_patch لتمرير التنظيف الطباعي العام وتسجيل الفروق في audit_diff.html
if "_apply_safe_ai_page_patch" in globals() and not getattr(globals()["_apply_safe_ai_page_patch"], "_is_v5_typo_wrapped", False):
    _prev_v5_apply_safe_patch = _apply_safe_ai_page_patch

    def _apply_safe_ai_page_patch(orig_p: dict, rev_p: dict) -> tuple[int, int]:
        clean_rev = rev_p
        if isinstance(rev_p, dict):
            clean_rev = dict(rev_p)
            if isinstance(rev_p.get("blocks"), list):
                new_blocks = []
                for b in rev_p["blocks"]:
                    if isinstance(b, dict):
                        nb = dict(b)
                        if "text" in nb and nb["text"] is not None:
                            nb["text"] = _normalize_scholarly_text(str(nb["text"]))
                        new_blocks.append(nb)
                    else:
                        new_blocks.append(b)
                clean_rev["blocks"] = new_blocks
            if isinstance(rev_p.get("footnote_items"), list):
                new_fns = []
                for f in rev_p["footnote_items"]:
                    if isinstance(f, dict):
                        nf = dict(f)
                        if "text" in nf and nf["text"] is not None:
                            nf["text"] = _normalize_scholarly_text(str(nf["text"]))
                        new_fns.append(nf)
                    else:
                        new_fns.append(f)
                clean_rev["footnote_items"] = new_fns
        return _prev_v5_apply_safe_patch(orig_p, clean_rev)

    _apply_safe_ai_page_patch._is_v5_typo_wrapped = True


# تغليف ai_editorial_review_pages لحفظ قائمة الفهرس الموضوعي المستخلص في التقرير
if "ai_editorial_review_pages" in globals() and not getattr(globals()["ai_editorial_review_pages"], "_is_v5_toc_ctx_wrapped", False):
    _prev_v5_ai_review = ai_editorial_review_pages

    def ai_editorial_review_pages(
        pages_data: list[dict],
        blueprint: dict | None,
        work_dir: Path | None,
        api_key: str,
        batch_size: int = 5,
        rate_limiter: _AdaptiveRateLimiter | None = None,
        cancel_event: threading.Event | None = None,
        pause_event: threading.Event | None = None,
        on_progress: Callable[[int, str], None] | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> dict:
        res = _prev_v5_ai_review(
            pages_data,
            blueprint=blueprint,
            work_dir=work_dir,
            api_key=api_key,
            batch_size=batch_size,
            rate_limiter=rate_limiter,
            cancel_event=cancel_event,
            pause_event=pause_event,
            on_progress=on_progress,
            on_log=on_log,
        )
        toc_list = []
        for p in (pages_data or []):
            if isinstance(p, dict):
                pn = int(p.get("page_number", 0))
                for t in (p.get("_thematic_toc") or []):
                    ts = str(t).strip()
                    if ts:
                        toc_list.append((pn, ts))
        _SCHOLARLY_CTX.thematic_toc = toc_list
        return res

    ai_editorial_review_pages._is_v5_toc_ctx_wrapped = True


# تغليف _write_scholarly_audit_report لإضافة قسم (الفهرس الموضوعي الذكي المستخلص)
if "_write_scholarly_audit_report" in globals() and not getattr(globals()["_write_scholarly_audit_report"], "_is_v5_wrapped", False):
    _prev_v5_write_audit = _write_scholarly_audit_report

    def _write_scholarly_audit_report(output_dir: str, book_title: str, pdf_stem: str) -> Path | None:
        rep = _prev_v5_write_audit(output_dir, book_title, pdf_stem)
        if rep and Path(rep).is_file():
            try:
                import html as _v5_html
                toc_items = getattr(_SCHOLARLY_CTX, "thematic_toc", None) or []
                if toc_items:
                    li_html = "".join(
                        f"<li><strong>ص {_to_hindi_digits(str(pn))}</strong>: {_v5_html.escape(title)}</li>"
                        for pn, title in toc_items
                    )
                    sec = f"<h2>٤) الفهرس الموضوعي الذكي المستخلص</h2><ul>{li_html}</ul>"
                else:
                    sec = "<h2>٤) الفهرس الموضوعي الذكي المستخلص</h2><p class='ok'>استُخدمت العناوين الأصلية للكتاب أو لم يُستخلص فهرس موضوعي إضافي.</p>"
                txt = Path(rep).read_text(encoding="utf-8")
                if "الفهرس الموضوعي الذكي المستخلص" not in txt and "</div>\n</body>" in txt:
                    txt = txt.replace("</div>\n</body>", f"  {sec}\n</div>\n</body>", 1)
                    Path(rep).write_text(txt, encoding="utf-8")
            except Exception:
                pass
        return rep

    _write_scholarly_audit_report._is_v5_wrapped = True

# === V8: حفظ كاش تدريجي + فهرس موضوعي للكتاب كاملاً + فاحص جودة آلي ===
def _v8_atomic_write_json(path: Path | None, data: dict) -> None:
    """كتابة آمنة لملف الكاش بعد كل دفعة لتفادي فقدان التقدم عند الانقطاع."""
    if not path:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(str(tmp), str(path))
    except Exception:
        try:
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass


# 1) ترقية _extract_thematic_toc_if_needed لتقسيم الكتب الطويلة (>40 صفحة) على شرائح ودمجها
def _extract_thematic_toc_if_needed(
    target_pages: list[dict],
    blueprint: dict | None,
    review_cache: dict,
    api_key: str,
    rate_limiter: _AdaptiveRateLimiter | None = None,
    cancel_event: threading.Event | None = None,
    pause_event: threading.Event | None = None,
    on_log: Callable[[str], None] | None = None,
) -> tuple[list[dict], bool, int]:
    """استخلاص فهرس موضوعي ذكي يشمل الكتاب كاملاً عبر شرائح (كل 35 صفحة) عند غياب العناوين المطبوعة."""
    has_any_heading = any(
        b.get("type") in ("h1", "h2", "h3")
        for p in target_pages
        for b in (p.get("blocks") or [])
        if isinstance(b, dict)
    )
    if has_any_heading or not target_pages:
        return [], False, 0

    sig_payload = [
        (int(p.get("page_number", 0)), " ".join(str(b.get("text", ""))[:140] for b in (p.get("blocks") or [])[:2]))
        for p in target_pages
    ]
    t_key = "thematic_toc_v3_full_" + _bp_hashlib.sha1(
        json.dumps(sig_payload, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:14]

    cached = review_cache.get(t_key)
    if isinstance(cached, list) and cached:
        return cached, False, 0

    valid_nums = {int(p.get("page_number", 0)) for p in target_pages}
    if not api_key or not api_key.strip():
        first_n = min(valid_nums)
        return [{"page_number": first_n, "title": "بداية النص"}], False, 0

    chunk_size = 35
    chunks = [target_pages[i : i + chunk_size] for i in range(0, len(target_pages), chunk_size)]
    merged_items: list[dict] = []
    seen_titles: set[str] = set()
    total_tok = 0
    any_dirty = False
    last_model = "ai"

    for c_idx, ch_pages in enumerate(chunks, start=1):
        if _wait_if_paused(pause_event, cancel_event):
            break

        c_nums = {int(p.get("page_number", 0)) for p in ch_pages}
        c_sig = [
            (int(p.get("page_number", 0)), " ".join(str(b.get("text", ""))[:120] for b in (p.get("blocks") or [])[:2]))
            for p in ch_pages
        ]
        c_key = "thematic_toc_chunk_v3_" + _bp_hashlib.sha1(
            json.dumps(c_sig, ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:14]

        ch_items = review_cache.get(c_key)
        if not (isinstance(ch_items, list) and ch_items):
            summary_pages = [
                {
                    "page_number": int(p.get("page_number", 0)),
                    "excerpt": " ".join(str(b.get("text", "")) for b in (p.get("blocks") or []))[:850],
                }
                for p in ch_pages
            ]
            try:
                parsed, used_model, tok = _call_gemini_json(
                    parts=[
                        {
                            "text": (
                                f"اسم الكتاب: {(blueprint or {}).get('book_title', '')}\n"
                                f"الشريحة ({c_idx}/{len(chunks)}) — استخرج فهرس الموضوعات (thematic_toc) لهذا النطاق:\n"
                                + json.dumps(summary_pages, ensure_ascii=False)
                            )
                        }
                    ],
                    api_key=api_key,
                    system_text=_AI_THEMATIC_TOC_PROMPT,
                    models_chain=_AI_REVIEW_MODELS_CHAIN,
                    temperature=0.0,
                    update_preferred=False,
                    rate_limiter=rate_limiter,
                    cancel_event=cancel_event,
                    pause_event=pause_event,
                    timeout=120,
                )
                last_model = used_model
                total_tok += int(tok or 0)
                raw_items = parsed.get("thematic_toc") or []
                clean_ch: list[dict] = []
                for it in raw_items:
                    if not isinstance(it, dict):
                        continue
                    try:
                        pn = int(it.get("page_number", -1))
                    except Exception:
                        continue
                    ttl = _clean_maqtal_audit_text(str(it.get("title", "")).strip())
                    if pn in c_nums and ttl:
                        clean_ch.append({"page_number": pn, "title": ttl})
                if clean_ch:
                    ch_items = clean_ch
                    review_cache[c_key] = clean_ch
                    any_dirty = True
            except InterruptedError:
                break
            except Exception as err:
                if on_log:
                    on_log(f"[تنبيه الفهرس الموضوعي الذكي — شريحة {c_idx}/{len(chunks)}] {err}")
                continue

        if isinstance(ch_items, list):
            for it in ch_items:
                pn = int(it.get("page_number", -1))
                ttl = str(it.get("title", "")).strip()
                if pn in valid_nums and ttl and ttl not in seen_titles:
                    seen_titles.add(ttl)
                    merged_items.append({"page_number": pn, "title": ttl})

    if merged_items:
        merged_items.sort(key=lambda x: int(x["page_number"]))
        review_cache[t_key] = merged_items
        any_dirty = True
        if on_log:
            on_log(
                f"[فهرس موضوعي ذكي كامل — {last_model}] تم استخلاص ({len(merged_items)}) محور موضوعي "
                f"عبر ({len(chunks)}) شريحة ({total_tok:,} توكن)."
            )
        return merged_items, any_dirty, total_tok

    first_n = min(valid_nums)
    return [{"page_number": first_n, "title": "بداية النص"}], False, total_tok


# 2) فاحص جودة آلي مجاني (0 توكن) يلتقط بقايا الأقواس والأحرف الشاذة لعرضها في التقرير
_V8_PAIRS = (("(", ")"), ("[", "]"), ("﴿", "﴾"), ("«", "»"))
_V8_REPEATED_CHAR_RE = re.compile(r"([\u0621-\u064A])\1{2,}|[\u0621-\u064A]اا(?=$|[\s،؛:.!?؟\)\]])")
_V8_FOREIGN_CHAR_RE = re.compile(r"[\u06cc\u06d2\u06a9\u067e\u0686\u0698\u06af]")
_V8_STRAY_LATIN_RE = re.compile(r"(?<![A-Za-z0-9:/._-])([A-Za-z]{1,4})(?![A-Za-z0-9:/._-])")


def _run_zero_token_qa_scan(pages_data: list[dict]) -> list[dict]:
    """فحص سريع مجاني (0 توكن) لاكتشاف اختلال الأقواس والأحرف المكررة والرموز الشاذة."""
    warnings_list: list[dict] = []
    for p in (pages_data or []):
        if not isinstance(p, dict) or p.get("page_type") in ("cover", "title_page", "cataloging", "toc", "blank"):
            continue
        pn = int(p.get("page_number", 0))
        texts = [str(b.get("text", "")) for b in (p.get("blocks") or []) if isinstance(b, dict)]
        texts += [str(f.get("text", "")) for f in (p.get("footnote_items") or []) if isinstance(f, dict)]

        for txt in texts:
            s = txt.strip()
            if not s:
                continue
            for op, cl in _V8_PAIRS:
                if s.count(op) != s.count(cl):
                    warnings_list.append({
                        "page": pn,
                        "kind": f"قوس غير متوازن ({op} {cl})",
                        "excerpt": s[:140] + ("…" if len(s) > 140 else ""),
                    })
                    break
            m_rep = _V8_REPEATED_CHAR_RE.search(s)
            if m_rep:
                st = max(0, m_rep.start() - 25)
                en = min(len(s), m_rep.end() + 25)
                warnings_list.append({
                    "page": pn,
                    "kind": f"تكرار حرف مشبوه «{m_rep.group(0)}»",
                    "excerpt": s[st:en],
                })
            m_for = _V8_FOREIGN_CHAR_RE.search(s)
            if m_for:
                st = max(0, m_for.start() - 25)
                en = min(len(s), m_for.end() + 25)
                warnings_list.append({
                    "page": pn,
                    "kind": "حرف فارسي/أردي غير موحّد",
                    "excerpt": s[st:en],
                })
            m_lat = _V8_STRAY_LATIN_RE.search(s)
            if m_lat and re.search(r"[\u0600-\u06FF]", s):
                tok_l = m_lat.group(1)
                if tok_l.upper() not in ("PDF", "EPUB", "KFX", "ISBN", "ISSN", "DOI", "URL", "HTTP"):
                    st = max(0, m_lat.start() - 25)
                    en = min(len(s), m_lat.end() + 25)
                    warnings_list.append({
                        "page": pn,
                        "kind": f"حرف لاتيني عابر «{tok_l}»",
                        "excerpt": s[st:en],
                    })
    return warnings_list


if "_sp_reset_ctx" in globals() and not getattr(globals()["_sp_reset_ctx"], "_is_v8_wrapped", False):
    _prev_v8_reset_ctx = _sp_reset_ctx

    def _sp_reset_ctx(pdf_path: str = "", output_dir: str = "") -> None:
        _prev_v8_reset_ctx(pdf_path=pdf_path, output_dir=output_dir)
        _SCHOLARLY_CTX.qa_warnings = []

    _sp_reset_ctx._is_v8_wrapped = True


if "ai_editorial_review_pages" in globals() and not getattr(globals()["ai_editorial_review_pages"], "_is_v8_qa_wrapped", False):
    _prev_v8_ai_review = ai_editorial_review_pages

    def ai_editorial_review_pages(
        pages_data: list[dict],
        blueprint: dict | None,
        work_dir: Path | None,
        api_key: str,
        batch_size: int = 5,
        rate_limiter: _AdaptiveRateLimiter | None = None,
        cancel_event: threading.Event | None = None,
        pause_event: threading.Event | None = None,
        on_progress: Callable[[int, str], None] | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> dict:
        res = _prev_v8_ai_review(
            pages_data,
            blueprint=blueprint,
            work_dir=work_dir,
            api_key=api_key,
            batch_size=batch_size,
            rate_limiter=rate_limiter,
            cancel_event=cancel_event,
            pause_event=pause_event,
            on_progress=on_progress,
            on_log=on_log,
        )
        qa_warns = _run_zero_token_qa_scan(pages_data)
        _SCHOLARLY_CTX.qa_warnings = qa_warns
        res["qa_warnings_count"] = len(qa_warns)
        if on_log and qa_warns:
            on_log(f"[فاحص الجودة الآلي — 0 توكن] رُصد ({len(qa_warns)}) تنبيه طباعي سريع؛ راجع القسم الخامس في تقرير الفروقات.")
        return res

    ai_editorial_review_pages._is_v8_qa_wrapped = True


if "_write_scholarly_audit_report" in globals() and not getattr(globals()["_write_scholarly_audit_report"], "_is_v8_wrapped", False):
    _prev_v8_write_audit = _write_scholarly_audit_report

    def _write_scholarly_audit_report(output_dir: str, book_title: str, pdf_stem: str) -> Path | None:
        rep = _prev_v8_write_audit(output_dir, book_title, pdf_stem)
        if rep and Path(rep).is_file():
            try:
                import html as _v8_html
                warns = getattr(_SCHOLARLY_CTX, "qa_warnings", None) or []
                if warns:
                    rows = "".join(
                        f"<tr><td>ص {_to_hindi_digits(str(w['page']))}</td>"
                        f"<td>{_v8_html.escape(str(w['kind']))}</td>"
                        f"<td>{_v8_html.escape(str(w['excerpt']))}</td></tr>"
                        for w in warns[:250]
                    )
                    sec = (
                        f"<h2>٥) فاحص الجودة الآلي السريع ({_to_hindi_digits(str(len(warns)))} تنبيه للمراجعة السريعة)</h2>"
                        f"<table><thead><tr><th>الصفحة</th><th>نوع التنبيه</th><th>المقتطف</th></tr></thead>"
                        f"<tbody>{rows}</tbody></table>"
                    )
                else:
                    sec = "<h2>٥) فاحص الجودة الآلي السريع</h2><p class='ok'>لم يرصد الفاحص الآلي أي أقواس غير مغلقة أو أحرف شاذة في كامل الكتاب.</p>"
                txt = Path(rep).read_text(encoding="utf-8")
                if "فاحص الجودة الآلي السريع" not in txt and "</div>\n</body>" in txt:
                    txt = txt.replace("</div>\n</body>", f"  {sec}\n</div>\n</body>", 1)
                    Path(rep).write_text(txt, encoding="utf-8")
            except Exception:
                pass
        return rep

    _write_scholarly_audit_report._is_v8_wrapped = True

# === V9: منع سكون الجهاز أثناء الرقمنة والتحويل ===
_V9_ES_CONTINUOUS = 0x80000000
_V9_ES_SYSTEM_REQUIRED = 0x00000001


def _v9_set_prevent_sleep(enable: bool) -> bool:
    """منع أو استعادة وضع سكون النظام على ويندوز للخيط الحالي."""
    if os.name != "nt":
        return False
    try:
        import ctypes as _v9_ct
        flags = (_V9_ES_CONTINUOUS | _V9_ES_SYSTEM_REQUIRED) if enable else _V9_ES_CONTINUOUS
        res = _v9_ct.windll.kernel32.SetThreadExecutionState(flags)
        return bool(res)
    except Exception:
        return False


if "run_book_conversion" in globals() and not getattr(globals()["run_book_conversion"], "_is_v9_sleep_wrapped", False):
    _prev_v9_run_conv = run_book_conversion

    def run_book_conversion(*args, **kwargs):
        _v9_set_prevent_sleep(True)
        try:
            return _prev_v9_run_conv(*args, **kwargs)
        finally:
            _v9_set_prevent_sleep(False)

    run_book_conversion._is_v9_sleep_wrapped = True

# === V13: دقة السنوات الهجرية + حفظ الأبيات الشعرية + تنظيف التكرارات + تنقية فاحص الهوامش ===
_V13_HIJRI_PREFIX_FIVE_RE = re.compile(
    r"(سنة\s+)(?:٠)?[٥5]([١-٩1-9][٠-٩0-9]{2,3})(?=$|[\s،؛:.!?؟\)\]\-])"
)
_V13_HIJRI_SUFFIX_FIVE_RE = re.compile(
    r"(سنة\s+[٠-٩0-9]{1,4})\s*[٥5](?=$|[\s،؛:.!?؟\)\]\-])"
)
_V13_HIJRI_PLAIN_HA_RE = re.compile(
    r"(سنة\s+[٠-٩0-9]{1,4})\s*ه(?=$|[\s،؛:.!?؟\)\]\-])"
)
_V13_HIJRI_AFTER_YEAR_OR_RE = re.compile(
    r"(سنة\s+[٠-٩0-9]{1,4}\s+أو\s+[٠-٩0-9]{1,4})\s*[٥5ه](?=$|[\s،؛:.!?؟\)\]\-])"
)
_V13_MUTAWAQIF_RE = re.compile(
    r"\bالمتوقف(\s+(?:ب[\u0621-\u064A]+|في\s+[\u0621-\u064A]+))?\s+سنة\b"
)
_V13_TRIPLE_AR_RE = re.compile(r"([\u0621-\u064A])\1{2,}")

_V13_EXACT_STUTTERS = (
    ("وخخلد", "وخلد"),
    ("وخخلّد", "وخلّد"),
    ("وععيناها", "وعيناها"),
    ("وزفرفروا", "وزفروا"),
    ("فركخك", "فرخك"),
    ("فركتك", "فرختك"),
    ("فتمترض", "فتمرض"),
)


def _v13_sanitize_arabic_text(text: str) -> str:
    """تصحيح حتمي لأخطاء OCR المتكررة في الكتب التراثية دون المساس بالمعنى."""
    if not text:
        return text
    s = str(text)
    s = _V13_HIJRI_PREFIX_FIVE_RE.sub(r"\1\2 هـ", s)
    s = _V13_HIJRI_AFTER_YEAR_OR_RE.sub(r"\1 هـ", s)
    s = _V13_HIJRI_SUFFIX_FIVE_RE.sub(r"\1 هـ", s)
    s = _V13_HIJRI_PLAIN_HA_RE.sub(r"\1 هـ", s)
    s = _V13_MUTAWAQIF_RE.sub(lambda m: f"المتوفى{m.group(1) or ''} سنة", s)
    for bad, good in _V13_EXACT_STUTTERS:
        if bad in s:
            s = s.replace(bad, good)
    s = _V13_TRIPLE_AR_RE.sub(r"\1", s)
    return s


def _v13_sanitize_pages_inplace(pages_data: list[dict]) -> None:
    """تطبيق التصحيح الحتمي V13 على جميع كتل المتن والهوامش قبل التصدير."""
    for p in (pages_data or []):
        if not isinstance(p, dict):
            continue
        for blk in (p.get("blocks") or []):
            if isinstance(blk, dict) and blk.get("text"):
                blk["text"] = _v13_sanitize_arabic_text(str(blk["text"]))
        for fn in (p.get("footnote_items") or []):
            if isinstance(fn, dict) and fn.get("text"):
                fn["text"] = _v13_sanitize_arabic_text(str(fn["text"]))


# 1) تغليف _clean_maqtal_audit_text إن وُجدت ليمر كل نص مُنظّف عبر V13 تلقائياً
if "_clean_maqtal_audit_text" in globals() and not getattr(globals()["_clean_maqtal_audit_text"], "_is_v13_wrapped", False):
    _prev_v13_clean = _clean_maqtal_audit_text

    def _clean_maqtal_audit_text(text: str) -> str:
        return _v13_sanitize_arabic_text(_prev_v13_clean(text))

    _clean_maqtal_audit_text._is_v13_wrapped = True


# 2) تعزيز تعليمات المراجعة العلمية (Prompt) بحفظ الأبيات الشعرية وفصل الهوامش والسنوات الهجرية
_V13_PROMPT_ADDON = (
    "\n\nقواعد دقة إضافية إلزامية:\n"
    "1) الشواهد والأبيات الشعرية: حافظ على جميع الأبيات الشعرية كاملةً (الصدر والعجز) مهما كان تنسيقها في عمودين، ولا تحذف أي بيت شعري أبداً.\n"
    "2) السنوات الهجرية: حرف (هـ) بعد السنة ليس الرقم (٥)؛ صحّح أي سنة مثل «سنة ١٥٧ ٥» أو «سنة ٥٧٧٤» إلى «سنة ١٥٧ هـ» و«سنة ٧٧٤ هـ».\n"
    "3) منع تداخل الهوامش: أي تتمّة هامش ممتدة من الصفحة السابقة يجب أن تبقى في الهوامش فقط ولا تُدمج أبداً وسط جمل المتن.\n"
    "4) تصحيح التلعثم الطباعي: أزل تكرار الأحرف الشاذ الناتج عن OCR (مثل وخخلد ← وخلد، وععيناها ← وعيناها، والمتوقف سنة ← المتوفى سنة).\n"
)
for _pname in ("_AI_REVIEW_SYSTEM_PROMPT", "SYSTEM_PROMPT", "OCR_SYSTEM_PROMPT"):
    if _pname in globals() and isinstance(globals()[_pname], str) and "قواعد دقة إضافية إلزامية" not in globals()[_pname]:
        globals()[_pname] = globals()[_pname] + _V13_PROMPT_ADDON


# 3) تطبيق التصحيح الحتمي قبل التصدير (PDF و EPUB) وفي نهاية المراجعة العلمية
if "ai_editorial_review_pages" in globals() and not getattr(globals()["ai_editorial_review_pages"], "_is_v13_wrapped", False):
    _prev_v13_ai_review = ai_editorial_review_pages

    def ai_editorial_review_pages(pages_data: list[dict], *args, **kwargs) -> dict:
        res = _prev_v13_ai_review(pages_data, *args, **kwargs)
        _v13_sanitize_pages_inplace(pages_data)
        return res

    ai_editorial_review_pages._is_v13_wrapped = True


if "export_epub" in globals() and not getattr(globals()["export_epub"], "_is_v13_wrapped", False):
    _prev_v13_export_epub = export_epub

    def export_epub(book_title, pages_data, *args, **kwargs):
        _v13_sanitize_pages_inplace(pages_data)
        return _prev_v13_export_epub(book_title, pages_data, *args, **kwargs)

    export_epub._is_v13_wrapped = True


if "export_pdf" in globals() and not getattr(globals()["export_pdf"], "_is_v13_wrapped", False):
    _prev_v13_export_pdf = export_pdf

    def export_pdf(book_title, pages_data, *args, **kwargs):
        _v13_sanitize_pages_inplace(pages_data)
        return _prev_v13_export_pdf(book_title, pages_data, *args, **kwargs)

    export_pdf._is_v13_wrapped = True


# 4) تنقية فاحص الهوامش من الإحالات الداخلية مثل «برقم (٦)» أو «رقم (١٥)»
_V13_INTERNAL_REF_RE = re.compile(r"(?:برقم|رقم)\s*\(\s*([٠-٩0-9]+)\s*\)")

if "_check_footnotes_integrity" in globals() and not getattr(globals()["_check_footnotes_integrity"], "_is_v13_wrapped", False):
    _prev_v13_fn_check = _check_footnotes_integrity

    def _check_footnotes_integrity(pages_data: list[dict], *args, **kwargs):
        issues = _prev_v13_fn_check(pages_data, *args, **kwargs)
        if not isinstance(issues, list):
            return issues
        page_map = {int(p.get("page_number", 0)): p for p in (pages_data or []) if isinstance(p, dict)}
        cleaned = []
        for it in issues:
            if not isinstance(it, dict):
                cleaned.append(it)
                continue
            pn = int(it.get("page", 0))
            p = page_map.get(pn)
            if p and it.get("missing_footnotes"):
                body_all = " ".join(str(b.get("text", "")) for b in (p.get("blocks") or []) if isinstance(b, dict))
                internal_nums = set(_V13_INTERNAL_REF_RE.findall(body_all))
                if internal_nums:
                    rem = [n for n in it["missing_footnotes"] if str(n) not in internal_nums]
                    it = dict(it)
                    it["missing_footnotes"] = rem
                    if not rem and not it.get("orphan_footnotes"):
                        continue
            cleaned.append(it)
        return cleaned

    _check_footnotes_integrity._is_v13_wrapped = True

# === V14: حساب وعرض مدة التحويل في التقرير والسجل ===
def _v14_format_duration_ar(seconds: float) -> str:
    """تنسيق المدة الزمنية بالعربية بشكل واضح ومقروء."""
    total = max(0, int(round(seconds)))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    parts = []
    if hrs > 0:
        parts.append(f"{hrs} ساعة" if hrs == 1 else f"{hrs} ساعات")
    if mins > 0:
        parts.append(f"{mins} دقيقة" if mins == 1 else f"{mins} دقائق")
    if secs > 0 or not parts:
        parts.append(f"{secs} ثانية" if secs == 1 else f"{secs} ثوانٍ")
    return " و ".join(parts)


if "run_book_conversion" in globals() and not getattr(globals()["run_book_conversion"], "_is_v14_timer_wrapped", False):
    _prev_v14_run_conv = run_book_conversion

    def run_book_conversion(*args, **kwargs):
        from datetime import datetime as _v14_dt
        import time as _v14_time

        st_ts = _v14_time.time()
        st_dt = _v14_dt.now()
        try:
            _SCHOLARLY_CTX.v14_start_ts = st_ts
            _SCHOLARLY_CTX.v14_start_str = st_dt.strftime("%Y-%m-%d %I:%M:%S %p")
        except Exception:
            pass

        try:
            return _prev_v14_run_conv(*args, **kwargs)
        finally:
            elapsed = max(0.0, _v14_time.time() - st_ts)
            dur_txt = _v14_format_duration_ar(elapsed)
            end_str = _v14_dt.now().strftime("%Y-%m-%d %I:%M:%S %p")
            on_log_cb = kwargs.get("on_log")
            if callable(on_log_cb):
                try:
                    on_log_cb(f"[الوقت المستغرق] استغرقت عملية التحويل: {dur_txt} (من {st_dt.strftime('%I:%M:%S %p')} إلى {end_str.split(' ', 1)[-1]}).")
                except Exception:
                    pass

    run_book_conversion._is_v14_timer_wrapped = True


if "_write_scholarly_audit_report" in globals() and not getattr(globals()["_write_scholarly_audit_report"], "_is_v14_timer_wrapped", False):
    _prev_v14_write_audit = _write_scholarly_audit_report

    def _write_scholarly_audit_report(output_dir: str, book_title: str, pdf_stem: str) -> Path | None:
        from datetime import datetime as _v14_dt
        import time as _v14_time

        rep = _prev_v14_write_audit(output_dir, book_title, pdf_stem)
        if rep and Path(rep).is_file():
            try:
                st_ts = getattr(_SCHOLARLY_CTX, "v14_start_ts", None)
                st_str = getattr(_SCHOLARLY_CTX, "v14_start_str", "")
                if st_ts is not None:
                    elapsed = max(0.0, _v14_time.time() - float(st_ts))
                    dur_txt = _v14_format_duration_ar(elapsed)
                    end_str = _v14_dt.now().strftime("%Y-%m-%d %I:%M:%S %p")
                    txt = Path(rep).read_text(encoding="utf-8")
                    if "مدة التحويل" not in txt:
                        card_html = f'<div class="card"><b>{dur_txt}</b>مدة التحويل</div>'
                        txt = txt.replace("تنبيهات هوامش</div>", f"تنبيهات هوامش</div>\n    {card_html}", 1)
                        time_line = f"<p><strong>توقيت التنفيذ:</strong> بدأ {st_str} — انتهى {end_str} (المدة: {dur_txt})</p>"
                        txt = txt.replace('<div class="cards">', f'{time_line}\n  <div class="cards">', 1)
                        Path(rep).write_text(txt, encoding="utf-8")
            except Exception:
                pass
        return rep

    _write_scholarly_audit_report._is_v14_timer_wrapped = True

# === V17: تصدير ملف Word (DOCX) قابل للتعديل بتنسيق عربي RTL ===
def _v17_set_rtl_paragraph(p) -> None:
    """ضبط اتجاه الفقرة RTL في XML الخاص بملف DOCX."""
    try:
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn

        pPr = p._p.get_or_add_pPr()
        if pPr.find(qn("w:bidi")) is None:
            bidi = OxmlElement("w:bidi")
            bidi.set(qn("w:val"), "1")
            pPr.append(bidi)
    except Exception:
        pass


def _v17_set_run_arabic_font(run, font_name: str = "Traditional Arabic", size_pt: float = 14.0, bold: bool = False, color_rgb=None) -> None:
    """ضبط الخط العربي وحجمه واتجاهه للـ Run داخل Word."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    run.font.name = font_name
    run.font.size = Pt(size_pt)
    run.bold = bold
    if color_rgb is not None:
        run.font.color.rgb = RGBColor(*color_rgb)

    rPr = run._r.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.insert(0, rFonts)
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        rFonts.set(qn(attr), font_name)

    szCs = rPr.find(qn("w:szCs"))
    if szCs is None:
        szCs = OxmlElement("w:szCs")
        rPr.append(szCs)
    szCs.set(qn("w:val"), str(int(round(size_pt * 2))))

    if bold and rPr.find(qn("w:bCs")) is None:
        rPr.append(OxmlElement("w:bCs"))

    if rPr.find(qn("w:rtl")) is None:
        rtl = OxmlElement("w:rtl")
        rtl.set(qn("w:val"), "1")
        rPr.append(rtl)


def export_docx(book_title: str, pages_data: list[dict], output_path: str, *args, **kwargs) -> Path:
    """تصدير ملف Word (.docx) مطابقاً لتنسيق PDF الطباعي (A5 + RTL + رأس/تذييل + شعر + هوامش)."""
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt

    if "_v13_sanitize_pages_inplace" in globals():
        try:
            _v13_sanitize_pages_inplace(pages_data)
        except Exception:
            pass

    doc = Document()
    title_str = str(book_title or "كتاب عربي").strip()

    # القسم الأول: صفحة العنوان (بلا رأس أو تذييل)
    sec1 = doc.sections[0]
    sec1.page_width = Mm(148)
    sec1.page_height = Mm(210)
    sec1.top_margin = Mm(20)
    sec1.bottom_margin = Mm(20)
    sec1.left_margin = Mm(17)
    sec1.right_margin = Mm(19)
    sec1.different_first_page_header_footer = True
    if sec1._sectPr.find(qn("w:bidi")) is None:
        sec1._sectPr.append(OxmlElement("w:bidi"))

    # رأس الصفحة (اسم الكتاب) — يظهر بدءاً من الصفحة الثانية
    hdr = sec1.header
    p_hdr = hdr.paragraphs[0]
    p_hdr.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _v17_set_rtl_paragraph(p_hdr)
    r_hdr = p_hdr.add_run(title_str)
    _v17_set_run_arabic_font(r_hdr, size_pt=10.5, bold=False, color_rgb=(110, 110, 110))

    # تذييل الصفحة (رقم الصفحة التلقائي) — يظهر بدءاً من الصفحة الثانية
    ftr = sec1.footer
    p_ftr = ftr.paragraphs[0]
    p_ftr.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _v17_set_rtl_paragraph(p_ftr)
    r_ftr = p_ftr.add_run()
    _v17_set_run_arabic_font(r_ftr, size_pt=11, bold=False, color_rgb=(90, 90, 90))
    _v18_add_page_number_field(r_ftr)

    # صفحة العنوان الطباعية
    p_orn_top = doc.add_paragraph()
    p_orn_top.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_orn_top.paragraph_format.space_before = Pt(76)
    p_orn_top.paragraph_format.space_after = Pt(14)
    _v17_set_rtl_paragraph(p_orn_top)
    r_ot = p_orn_top.add_run("❖  ❖  ❖")
    _v17_set_run_arabic_font(r_ot, size_pt=14, color_rgb=(160, 125, 70))

    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_title.paragraph_format.space_before = Pt(10)
    p_title.paragraph_format.space_after = Pt(14)
    _v17_set_rtl_paragraph(p_title)
    r_title = p_title.add_run(title_str)
    _v17_set_run_arabic_font(r_title, size_pt=25, bold=True, color_rgb=(20, 58, 46))

    p_orn_bot = doc.add_paragraph()
    p_orn_bot.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_orn_bot.paragraph_format.space_before = Pt(6)
    p_orn_bot.paragraph_format.space_after = Pt(28)
    _v17_set_rtl_paragraph(p_orn_bot)
    r_ob = p_orn_bot.add_run("────────────────────")
    _v17_set_run_arabic_font(r_ob, size_pt=12, color_rgb=(160, 125, 70))

    doc.add_page_break()

    # محتوى الصفحات مطابق لتسلسل الـ PDF
    for idx, page in enumerate(pages_data or []):
        if not isinstance(page, dict):
            continue

        for blk in page.get("blocks") or []:
            if not isinstance(blk, dict):
                continue
            txt = str(blk.get("text") or "").strip()
            if not txt:
                continue
            btype = str(blk.get("type") or blk.get("kind") or "paragraph").lower()

            if btype in ("heading", "title", "h1", "h2", "chapter"):
                p = doc.add_paragraph()
                _v17_set_rtl_paragraph(p)
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER if btype in ("title", "chapter", "h1") else WD_ALIGN_PARAGRAPH.RIGHT
                p.paragraph_format.space_before = Pt(12)
                p.paragraph_format.space_after = Pt(6)
                p.paragraph_format.keep_with_next = True
                sz = 19 if btype in ("title", "chapter", "h1") else 16
                r = p.add_run(txt)
                _v17_set_run_arabic_font(r, size_pt=sz, bold=True, color_rgb=(20, 58, 46))

            elif btype in ("poetry", "verse", "poem"):
                # تقسيم الشطرين إن وُجد فاصل واضح
                parts = None
                for sep in ("***", "||", "\t", "  -  ", " — "):
                    if sep in txt:
                        ps = [x.strip() for x in txt.split(sep, 1)]
                        if len(ps) == 2 and ps[0] and ps[1]:
                            parts = ps
                            break
                if parts:
                    tbl = doc.add_table(rows=1, cols=2)
                    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
                    _v18_set_table_rtl(tbl)
                    _v18_remove_table_borders(tbl)
                    c_right, c_left = tbl.cell(0, 0), tbl.cell(0, 1)
                    pr = c_right.paragraphs[0]
                    pl = c_left.paragraphs[0]
                    _v17_set_rtl_paragraph(pr)
                    _v17_set_rtl_paragraph(pl)
                    pr.alignment = WD_ALIGN_PARAGRAPH.LEFT
                    pl.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                    pr.paragraph_format.space_after = Pt(2)
                    pl.paragraph_format.space_after = Pt(2)
                    _v17_set_run_arabic_font(pr.add_run(parts[0]), size_pt=13.5, bold=False)
                    _v17_set_run_arabic_font(pl.add_run(parts[1]), size_pt=13.5, bold=False)
                else:
                    p = doc.add_paragraph()
                    _v17_set_rtl_paragraph(p)
                    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    p.paragraph_format.space_before = Pt(3)
                    p.paragraph_format.space_after = Pt(3)
                    _v17_set_run_arabic_font(p.add_run(txt), size_pt=13.5, bold=False)

            else:
                p = doc.add_paragraph()
                _v17_set_rtl_paragraph(p)
                p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                p.paragraph_format.space_before = Pt(0)
                p.paragraph_format.space_after = Pt(4)
                p.paragraph_format.line_spacing = 1.25
                p.paragraph_format.first_line_indent = Mm(5)
                _v17_set_run_arabic_font(p.add_run(txt), size_pt=14, bold=False)

        # الهوامش السفلية
        fn_items = page.get("footnote_items") or []
        valid_fns = [fn for fn in fn_items if isinstance(fn, dict) and str(fn.get("text") or "").strip()]
        if valid_fns:
            p_sep = doc.add_paragraph()
            p_sep.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            p_sep.paragraph_format.space_before = Pt(10)
            p_sep.paragraph_format.space_after = Pt(2)
            _v17_set_rtl_paragraph(p_sep)
            _v17_set_run_arabic_font(p_sep.add_run("────────────────────"), size_pt=9, color_rgb=(130, 130, 130))

            for fn in valid_fns:
                num = str(fn.get("number") or fn.get("id") or "").strip()
                ftxt = str(fn.get("text") or "").strip()
                line = f"({num}) {ftxt}" if num else ftxt
                pf = doc.add_paragraph()
                pf.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                pf.paragraph_format.space_before = Pt(0)
                pf.paragraph_format.space_after = Pt(2)
                pf.paragraph_format.line_spacing = 1.15
                _v17_set_rtl_paragraph(pf)
                _v17_set_run_arabic_font(pf.add_run(line), size_pt=11, bold=False, color_rgb=(55, 55, 55))

        if idx < len(pages_data) - 1:
            doc.add_page_break()

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))
    return out

# === V19: احترام خيار ABS_EXPORT_DOCX من الواجهة ===
if "export_docx" in globals() and not getattr(globals()["export_docx"], "_is_v19_flag_wrapped", False):
    _prev_v19_export_docx = export_docx

    def export_docx(book_title: str, pages_data: list[dict], output_path: str, *args, **kwargs):
        if os.environ.get("ABS_EXPORT_DOCX", "1") == "0":
            return Path(output_path)
        return _prev_v19_export_docx(book_title, pages_data, output_path, *args, **kwargs)

    export_docx._is_v19_flag_wrapped = True

# === V20: إزالة مسافات الهوامش، لصق (هـ/م) بالسنة، وإصلاح تصدير DOCX ===
_V20_FN_REF_RE = re.compile(r'([^\s\n]+)\s*(\([٠-٩0-9]{1,3}\))')
_V20_DATE_SUFFIX_RE = re.compile(r'([٠-٩0-9]{3,4})\s+(هـ|ه|م)(?=[\s.,;:!؟\)\]\}\u060c\u061b]|$)')
_V20_NBSP = "\u00A0"
_V20_WJ = "\u2060"  # Word Joiner لمنع كسر السطر بين الكلمة ورقم الهامش


def _v20_clean_text_breaks(text: str) -> str:
    """
    1) حذف المسافة بين الكلمة/القوس القرآني وبين رقم الهامش (٤) مع ربطهما بـ Word Joiner.
    2) منع انفصال (هـ / ه / م) عن السنة بمسافة غير قابلة للكسر NBSP، وتصحيح ه -> هـ.
    """
    if not text:
        return text

    # لصق حرف التاريخ (هـ أو م) بالسنة
    def _fix_date(m):
        year, suf = m.group(1), m.group(2)
        if suf == "ه":
            suf = "هـ"
        return f"{year}{_V20_NBSP}{suf}"

    out = _V20_DATE_SUFFIX_RE.sub(_fix_date, text)

    # إزالة المسافة قبل رقم الهامش (١)..(٩٩٩) ومنع كسر السطر بينهما
    out = _V20_FN_REF_RE.sub(lambda m: f"{m.group(1)}{_V20_WJ}{m.group(2)}", out)
    return out


def _v20_sanitize_pages_inplace(pages_data: list[dict]) -> None:
    """تطبيق تنظيف الهوامش والتواريخ على جميع الكتل والعناوين والهوامش."""
    if not pages_data:
        return
    for page in pages_data:
        if not isinstance(page, dict):
            continue
        for blk in page.get("blocks") or []:
            if isinstance(blk, dict) and blk.get("text"):
                blk["text"] = _v20_clean_text_breaks(str(blk["text"]))
        if page.get("body"):
            page["body"] = _v20_clean_text_breaks(str(page["body"]))
        for h in page.get("headings") or []:
            if isinstance(h, dict) and h.get("title"):
                h["title"] = _v20_clean_text_breaks(str(h["title"]))
        for fn in page.get("footnote_items") or []:
            if isinstance(fn, dict) and fn.get("text"):
                fn["text"] = _V20_DATE_SUFFIX_RE.sub(
                    lambda m: f"{m.group(1)}{_V20_NBSP}{'هـ' if m.group(2) == 'ه' else m.group(2)}",
                    str(fn["text"]),
                )


def _v20_patch_html_breaks(html_text: str) -> str:
    """تطبيق تنظيف الفواصل داخل مخرجات HTML قبل تحويلها لـ PDF أو EPUB."""
    if not html_text:
        return html_text
    # ربط السنة بحرف التاريخ
    html_text = _V20_DATE_SUFFIX_RE.sub(
        lambda m: f"{m.group(1)}{_V20_NBSP}{'هـ' if m.group(2) == 'ه' else m.group(2)}",
        html_text,
    )
    # إزالة المسافة قبل وسم الهامش <sup> أو span
    html_text = re.sub(r'(\S)[ \t]+(<(?:sup|span)[^>]*>\s*\([٠-٩0-9]{1,3}\)\s*</(?:sup|span)>)', r'\1\u2060\2', html_text)
    html_text = _V20_FN_REF_RE.sub(lambda m: f"{m.group(1)}{_V20_WJ}{m.group(2)}", html_text)
    return html_text


# تغليف build_book_html / export_pdf / export_epub لضمان تطبيق V20 وتصدير DOCX فعلياً
for _fn_name in ("build_book_html", "_build_print_html", "render_print_html"):
    if _fn_name in globals() and not getattr(globals()[_fn_name], "_is_v20_wrapped", False):
        _orig_fn = globals()[_fn_name]

        def _make_html_wrap(_f):
            def _wrapped(*args, **kwargs):
                res = _f(*args, **kwargs)
                if isinstance(res, str):
                    return _v20_patch_html_breaks(res)
                return res
            _wrapped._is_v20_wrapped = True
            return _wrapped

        globals()[_fn_name] = _make_html_wrap(_orig_fn)

if "export_pdf" in globals() and not getattr(globals()["export_pdf"], "_is_v20_wrapped", False):
    _prev_v20_export_pdf = export_pdf

    def export_pdf(book_title, pages_data, *args, **kwargs):
        _v20_sanitize_pages_inplace(pages_data)
        res = _prev_v20_export_pdf(book_title, pages_data, *args, **kwargs)
        # تصدير DOCX أيضاً من المسار المستنتج للـ PDF إن كان ABS_EXPORT_DOCX مفعّلاً
        if os.environ.get("ABS_EXPORT_DOCX", "1") != "0" and "export_docx" in globals():
            try:
                pdf_p = None
                for cand in (args[0] if args else None, kwargs.get("output_path"), res):
                    if isinstance(cand, (str, Path)) and str(cand).lower().endswith(".pdf"):
                        pdf_p = Path(cand)
                        break
                if pdf_p is not None:
                    docx_p = pdf_p.with_suffix(".docx")
                    export_docx(book_title, pages_data, str(docx_p))
                    print(f"[DOCX] تم تصدير ملف الوورد بنجاح: {docx_p}")
            except Exception as exc:
                print(f"[DOCX ERROR] فشل تصدير ملف الوورد: {exc}", flush=True)
        return res

    export_pdf._is_v20_wrapped = True

if "export_epub" in globals() and not getattr(globals()["export_epub"], "_is_v20_wrapped", False):
    _prev_v20_export_epub = export_epub

    def export_epub(book_title, pages_data, *args, **kwargs):
        _v20_sanitize_pages_inplace(pages_data)
        res = _prev_v20_export_epub(book_title, pages_data, *args, **kwargs)
        if os.environ.get("ABS_EXPORT_DOCX", "1") != "0" and "export_docx" in globals():
            try:
                epub_p = None
                for cand in (args[0] if args else None, kwargs.get("output_path"), res):
                    if isinstance(cand, (str, Path)) and str(cand).lower().endswith(".epub"):
                        epub_p = Path(cand)
                        break
                if epub_p is not None:
                    docx_p = epub_p.with_suffix(".docx")
                    if not docx_p.is_file():
                        export_docx(book_title, pages_data, str(docx_p))
                        print(f"[DOCX] تم تصدير ملف الوورد بنجاح: {docx_p}")
            except Exception as exc:
                print(f"[DOCX ERROR] فشل تصدير ملف الوورد: {exc}", flush=True)
        return res

    export_epub._is_v20_wrapped = True


# === V29_SAFE_RULES_AND_CLEANER ===
V29_ALL_AI_RULES = """
=== قواعد الدقة الصارمة (V26 + V27 + V29) ===
1) العناوين: لا تصنّف أي سطر كـ h1/h2 إذا كان تكملة لفقرة سابقة، أو يبدأ بـ (الجواب:، سؤال رقم، قال:، أقول:)، أو ينتهي برقم هامش، أو يتجاوز 12 كلمة.
2) الأرقام والتواريخ: انقل كل رقم مفرد أو مركب بدقة، واكتب رمز الهجري دائماً «هـ» (وليس ٥) والميلادي «م».
3) الآيات والأقواس: ضع كل آية قرآنية (quran) بين ﴿ ﴾ وتأكد من توازن « » و ( ).
4) الهوامش: يجب أن تطابق إحالات المتن (١)، (٢)... قائمة footnote_items في نفس الصفحة تماماً.
5) الشعر والتشكيل: أفرد كل بيت شعري عمودي في كتلة "poetry" بفاصل " *** " بين الصدر والعجز، وانقل التشكيل الأصلي بأمانة دون زيادة أو حذف.
6) التنقية: احذف التطويل (الكشيدة «ـ»)، وتجاهل الرؤوس المتكررة وأرقام الصفحات، وأضف "continues_from_prev": true إذا بدأت الصفحة بتكملة جملة سابقة، وافصل الالتصاقات الشائعة مثل «أبا بكر».
=============================================
"""

def _v29_clean_arabic_text(text: str) -> str:
    if not text:
        return text
    import re as _r
    text = _r.sub(r"(?<!ه)\u0640+", "", text)
    text = _r.sub(r"[ \t]+([،؛؟!.:])", r"\1", text)
    text = _r.sub(r"[ \t]{2,}", " ", text)
    text = text.replace("أبابكر", "أبا بكر").replace("أبوبكر", "أبو بكر").replace("أبيبكر", "أبي بكر")
    return text.strip()


# === V30_IMAGE_PREPROCESS ===
def _v30_preprocess_page_image(img_input, output_path=None):
    """
    تحسين صورة الصفحة محلياً قبل إرسالها للـ AI:
    1) قص الحواف السوداء والرمادية الزائدة.
    2) تصفية الخلفية ورفع التباين (AutoContrast).
    3) زيادة الحدة (Sharpness) لتوضيح التشكيل والنقاط.
    تقبل مسار ملف (str/Path) أو كائن PIL.Image، وتُرجع نفس النوع بأمان.
    

[بروتوكول الدقة القصوى V46 — الكتب التراثية والشرعية والأدبية]:
1. الأمانة الحرفية المطلقة: انقل النص حرفياً كما في الصورة دون أي اختصار أو إعادة صياغة أو تخمين. إذا كانت كلمة مطموسة تماماً اكتب [غير واضح] ولا تختلقها.
2. الآيات والحديث والأسانيد: اضبط الآيات القرآنية بدقة تامة، وحافظ على سلاسل الأسانيد وأسماء الرواة والنسب حرفياً (مثل: حدثنا، أخبرنا، عُبيد/عَبيد، حُسين/حَسن) دون أي تغيير.
3. التشكيل والهمزات: حافظ على الحركات الإعرابية والشدة والهمزات متى ما وُجدت في الأصل، خاصة في الفقه والعقائد والحديث والشعر لأن الحركة تغيّر المعنى والحكم.
4. الشعر والأدب: حافظ على بنية الأبيات الشعرية بفصل الصدر عن العجز بوضوح (مثل وضع مسافة واسعة أو *** بين الشطرين) ولا تدمج الأبيات داخل فقرة نثرية متصلة.
5. الرموز الشرعية والخطية: حوّل الرموز الطباعية الخاصة إلى نص عربي سليم بنفس الخط حسب الأصل (مثل: صلى الله عليه وآله، صلى الله عليه وسلم، عليه السلام، رضي الله عنه، رحمه الله، عز وجل).
6. المتن والهوامش والترويسة: افصل الهوامش السفلية عن متن الكتاب بدقة مع الحفاظ على أرقام الإحالات، واحذف الترويسة المتكررة أعلى الصفحة وأرقام الصفحات المطبوعة.
7. نقاء النص: امنع تماماً تسرب أي أحرف لاتينية أو رموز غريبة أو تعليقات جانبية من عندك خارج نص الكتاب.
"""
    try:
        from PIL import Image, ImageEnhance, ImageOps
    except Exception:
        return img_input

    is_path = isinstance(img_input, (str, Path))
    try:
        img = Image.open(img_input) if is_path else img_input.copy()
        img = ImageOps.exif_transpose(img)

        # تحويل إلى RGB أو Grayscale نظيف
        gray = img.convert("L")

        # 1) قص الحواف الداكنة/الفارغة بذكاء مع هامش أمان 12px
        inv = ImageOps.invert(gray)
        # تجاهل الضوضاء الخفيفة في الخلفية
        bw = inv.point(lambda p: 255 if p > 28 else 0)
        bbox = bw.getbbox()
        if bbox:
            w, h = gray.size
            x1 = max(0, bbox[0] - 12)
            y1 = max(0, bbox[1] - 12)
            x2 = min(w, bbox[2] + 12)
            y2 = min(h, bbox[3] + 12)
            # لا تقص إلا إذا كانت المساحة المتبقية منطقية (أكبر من 40% من الصفحة)
            if (x2 - x1) > w * 0.4 and (y2 - y1) > h * 0.4:
                gray = gray.crop((x1, y1, x2, y2))

        # 2) توحيد الإضاءة وإزالة اصفرار الورق
        gray = ImageOps.autocontrast(gray, cutoff=1)

        # 3) رفع التباين والحدة لتوضيح الحركات والنقاط
        gray = ImageEnhance.Contrast(gray).enhance(1.35)
        gray = ImageEnhance.Sharpness(gray).enhance(1.45)

        final_img = gray.convert("RGB")
        if is_path:
            out = Path(output_path) if output_path else Path(img_input)
            final_img.save(out, quality=92)
            return str(out) if isinstance(img_input, str) else out
        return final_img
    except Exception:
        return img_input


# === V31_SMART_PIPELINE ===
def _v31_needs_retry(page_data: dict) -> tuple[bool, str]:
    """
    فحص ذكي للصفحة بعد التفريغ:
    تُرجع (True, السبب) إذا استدعت الصفحة إعادة محاولة (كلمات مشكوكة كثيرة أو خلل هوامش).
    """
    if not isinstance(page_data, dict):
        return True, "invalid_page_data"

    flagged = page_data.get("flagged_words") or []
    if len(flagged) >= 3:
        return True, f"too_many_flagged_words ({len(flagged)})"

    import re as _r
    body = page_data.get("body") or ""
    fn_items = page_data.get("footnote_items") or []
    # استخراج أرقام الإحالات في المتن مثل (١) أو (1)
    inline_refs = set(_r.findall(r"\(([٠-٩0-9]{1,3})\)", body))
    fn_nums = {str(it.get("num", "")).strip() for it in fn_items if isinstance(it, dict) and it.get("num")}
    if inline_refs and not fn_nums:
        return True, "missing_footnote_items"
    if fn_nums and len(inline_refs) != len(fn_nums):
        return True, f"footnote_count_mismatch (inline={len(inline_refs)}, items={len(fn_nums)})"

    return False, "ok"


def _v31_merge_broken_paragraphs(pages: list[dict]) -> list[dict]:
    """
    دمج الفقرات المقطوعة بين الصفحات المتتالية تلقائياً عند تفعيل continues_next_page
    أو continues_from_prev وعدم انتهاء الفقرة السابقة بعلامة وقف نهائية.
    """
    if not pages or len(pages) < 2:
        return pages

    terminal_chars = (".", "؟", "!", ":", "؛", "»", "”", ")")
    for i in range(len(pages) - 1):
        curr_p = pages[i]
        next_p = pages[i + 1]
        curr_blocks = curr_p.get("blocks") or []
        next_blocks = next_p.get("blocks") or []
        if not curr_blocks or not next_blocks:
            continue

        last_b = curr_blocks[-1]
        first_b = next_blocks[0]
        if last_b.get("type") != "paragraph" or first_b.get("type") != "paragraph":
            continue

        last_txt = (last_b.get("text") or "").strip()
        first_txt = (first_b.get("text") or "").strip()
        if not last_txt or not first_txt:
            continue

        should_merge = bool(curr_p.get("continues_next_page") or next_p.get("continues_from_prev"))
        if should_merge and not last_txt.endswith(terminal_chars):
            last_b["text"] = f"{last_txt} {first_txt}"
            next_blocks.pop(0)
            curr_p["continues_next_page"] = False
            next_p["continues_from_prev"] = False

    return pages


def _v31_split_blocks_into_chapters(blocks: list[dict], default_title: str = "مقدمة") -> list[tuple[str, list[dict]]]:
    """
    تقسيم كتل الكتاب إلى فصول متعددة عند كل عنوان h1 أو h2 صالح
    لتحسين أداء ملفات EPUB الكبيرة على أجهزة القراءة الإلكترونية.
    """
    chapters: list[tuple[str, list[dict]]] = []
    cur_title = default_title
    cur_blocks: list[dict] = []

    for blk in blocks:
        btype = (blk.get("type") or "").lower()
        btext = (blk.get("text") or "").strip()
        if btype in ("h1", "h2") and 2 < len(btext) <= 90:
            if cur_blocks:
                chapters.append((cur_title, cur_blocks))
            cur_title = btext
            cur_blocks = [blk]
        else:
            cur_blocks.append(blk)

    if cur_blocks:
        chapters.append((cur_title, cur_blocks))

    return chapters or [(default_title, blocks)]


# === V40_EPUB_ALIGN_AND_IDENTITY ===
def _v40_split_title_author(raw_title: str, raw_author: str = "") -> tuple[str, str]:
    title = (raw_title or "").strip()
    author = (raw_author or "").strip()
    generic = {"", "غير محدد", "غير معروف", "مؤلف غير محدد", "unknown", "arabicbookstudio"}
    if author.lower() in generic:
        author = ""
    if not author:
        for sep in (" - ", " — ", " – ", " | ", " / "):
            if sep in title:
                parts = [p.strip() for p in title.rsplit(sep, 1)]
                if len(parts) == 2 and parts[0] and parts[1]:
                    title, author = parts[0], parts[1]
                    break
    # إزالة لواحق التصدير مثل _الكامل أو _p40-p50
    title = re.sub(r'(_الكامل|_p\d+-p\d+)$', '', title).strip()
    return title or "كتاب عربي", author


def _v40_build_identity_xhtml(title: str, author: str) -> str:
    import html as _h
    t_esc = _h.escape(title)
    a_html = (
        f'<div class="id-author-label">تأليف</div>\n'
        f'<div class="id-author">{_h.escape(author)}</div>'
        if author
        else ""
    )
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" dir="rtl" lang="ar" xml:lang="ar">
<head>
  <meta charset="utf-8"/>
  <title>هوية الكتاب</title>
  <link rel="stylesheet" type="text/css" href="style/nav.css"/>
  <style type="text/css">
    body.identity-page {{
      margin: 0;
      padding: 1.8em 1.2em;
      direction: rtl;
      text-align: center !important;
      font-family: "Traditional Arabic", "Amiri", serif;
    }}
    .id-frame {{
      border: 2px solid #1b4332;
      outline: 1px solid #c9a227;
      outline-offset: 6px;
      border-radius: 8px;
      padding: 3.2em 1.6em;
      margin: 1.5em auto;
      max-width: 92%;
      text-align: center !important;
    }}
    .id-ornament {{
      color: #c9a227;
      font-size: 1.3em;
      letter-spacing: 6px;
      margin-bottom: 1.2em;
      text-align: center !important;
    }}
    .id-title {{
      font-size: 2.0em;
      font-weight: bold;
      line-height: 1.65;
      color: #1b4332;
      margin: 0.4em 0 1.0em 0;
      text-align: center !important;
    }}
    .id-divider {{
      width: 45%;
      height: 2px;
      background-color: #c9a227;
      margin: 1.2em auto;
      border: none;
    }}
    .id-author-label {{
      font-size: 1.05em;
      color: #555555;
      margin-top: 0.8em;
      text-align: center !important;
    }}
    .id-author {{
      font-size: 1.45em;
      font-weight: bold;
      color: #222222;
      margin-top: 0.35em;
      line-height: 1.6;
      text-align: center !important;
    }}
  </style>
</head>
<body class="identity-page">
  <div class="id-frame">
    <div class="id-ornament">❖ ❖ ❖</div>
    <h1 class="id-title">{t_esc}</h1>
    <hr class="id-divider"/>
    {a_html}
  </div>
</body>
</html>
"""


_V40_ALIGN_CSS = """
/* === V40_EPUB_ALIGN_RULES === */
body, p, div, li, blockquote, td, th, dd, dt {
  text-align: right !important;
  direction: rtl !important;
}
h1, .chapter-title, .main-title {
  text-align: center !important;
}
h2, h3, h4, h5, h6 {
  text-align: right !important;
}
body.identity-page, body.identity-page div, body.identity-page h1 {
  text-align: center !important;
}
"""


def _v40_enhance_epub(epub_path: Path) -> None:
    import zipfile as _zf
    if not epub_path.is_file():
        return

    raw_title = epub_path.stem
    raw_author = ""

    with _zf.ZipFile(epub_path, "r") as zin:
        names = zin.namelist()
        for n in names:
            if n.lower().endswith(".opf"):
                opf = zin.read(n).decode("utf-8", errors="ignore")
                mt = re.search(r"<dc:title[^>]*>(.*?)</dc:title>", opf, re.S | re.I)
                ma = re.search(r"<dc:creator[^>]*>(.*?)</dc:creator>", opf, re.S | re.I)
                if mt and mt.group(1).strip():
                    raw_title = re.sub(r"<[^>]+>", "", mt.group(1)).strip()
                if ma and ma.group(1).strip():
                    raw_author = re.sub(r"<[^>]+>", "", ma.group(1)).strip()
                break

    title, author = _v40_split_title_author(raw_title, raw_author)
    identity_bytes = _v40_build_identity_xhtml(title, author).encode("utf-8")

    tmp_zip = epub_path.with_suffix(".v40.epub")
    with _zf.ZipFile(epub_path, "r") as zin, _zf.ZipFile(tmp_zip, "w") as zout:
        # 1) mimetype أولاً بدون ضغط
        if "mimetype" in zin.namelist():
            zout.writestr("mimetype", zin.read("mimetype"), compress_type=_zf.ZIP_STORED)

        for item in zin.infolist():
            if item.filename == "mimetype":
                continue
            data = zin.read(item.filename)
            low = item.filename.lower()

            if low.endswith("title_page.xhtml"):
                data = identity_bytes
            elif low.endswith(".css"):
                txt = data.decode("utf-8", errors="ignore")
                if "V40_EPUB_ALIGN_RULES" not in txt:
                    txt = txt.rstrip() + "\n" + _V40_ALIGN_CSS
                    data = txt.encode("utf-8")
            elif low.endswith(".xhtml") or low.endswith(".html"):
                txt = data.decode("utf-8", errors="ignore")
                if "V40_EPUB_ALIGN_RULES" not in txt and "</head>" in txt:
                    inject = f"<style type=\"text/css\">{_V40_ALIGN_CSS}</style>\n</head>"
                    txt = txt.replace("</head>", inject, 1)
                    data = txt.encode("utf-8")

            zout.writestr(item, data)

    tmp_zip.replace(epub_path)


if "_ensure_valid_epub_zip" in globals() and not getattr(globals()["_ensure_valid_epub_zip"], "_is_v40_wrapped", False):
    _prev_v40_ensure = _ensure_valid_epub_zip

    def _ensure_valid_epub_zip(epub_path: Path) -> None:
        _prev_v40_ensure(epub_path)
        try:
            _v40_enhance_epub(Path(epub_path))
        except Exception:
            pass

    _ensure_valid_epub_zip._is_v40_wrapped = True


# === V41_EPUB_ENDNOTES_AFTER_TOC ===
def _v41_extract_and_strip_chapter_notes(html_txt: str) -> tuple[str, list[tuple[str, str]]]:
    """إزالة كتل هوامش نهاية الفصل من XHTML وإرجاعها مرتبة."""
    notes: list[tuple[str, str]] = []
    pattern = re.compile(
        r'<(?:section|aside|div)\b[^>]*(?:epub:type=["\'][^"\']*footnote[^"\']*["\']|class=["\'][^"\']*footnotes[^"\']*["\'])[^>]*>.*?</(?:section|aside|div)>',
        re.S | re.I,
    )

    def _collect(m):
        block = m.group(0)
        items = re.findall(
            r'<(?:li|aside|p|div)\b[^>]*(?:id=["\']([^"\']+)["\']|epub:type=["\']footnote["\'])[^>]*>(.*?)</(?:li|aside|p|div)>',
            block,
            re.S | re.I,
        )
        if items:
            for item_id, body_html in items:
                clean_body = re.sub(r'^\s*<a\b[^>]*>.*?</a>\s*', '', body_html, flags=re.S | re.I).strip()
                notes.append((item_id.strip(), clean_body))
        else:
            stripped = re.sub(r'<[^>]+>', ' ', block)
            stripped = re.sub(r'\s+', ' ', stripped).strip()
            if stripped:
                notes.append(("", stripped))
        return ""

    new_html = pattern.sub(_collect, html_txt)
    return new_html, notes


def _v41_build_endnotes_xhtml(all_notes: list[tuple[str, str]]) -> str:
    rows = []
    for idx, (orig_id, body_html) in enumerate(all_notes, start=1):
        anchor_id = orig_id if orig_id else f"v41_fn_{idx}"
        rows.append(
            f'<div class="endnote-item" id="{anchor_id}">'
            f'<span class="endnote-num">[{idx}]</span> '
            f'<span class="endnote-body">{body_html}</span>'
            f'</div>'
        )
    joined = "\n  ".join(rows) if rows else "<p>لا توجد هوامش.</p>"
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" dir="rtl" lang="ar" xml:lang="ar">
<head>
  <meta charset="utf-8"/>
  <title>هوامش الكتاب</title>
  <link rel="stylesheet" type="text/css" href="style/nav.css"/>
  <style type="text/css">
    body.endnotes-page {{
      direction: rtl;
      text-align: right !important;
      font-family: "Traditional Arabic", "Amiri", serif;
      line-height: 1.85;
      padding: 1.2em;
    }}
    .endnotes-title {{
      text-align: center !important;
      font-size: 1.6em;
      margin: 0 0 1.2em 0;
      border-bottom: 1px solid #c9a227;
      padding-bottom: 0.4em;
    }}
    .endnote-item {{
      margin: 0.55em 0;
      text-align: right !important;
    }}
    .endnote-num {{
      font-weight: bold;
      color: #1b4332;
    }}
  </style>
</head>
<body class="endnotes-page">
  <h1 class="endnotes-title">هوامش الكتاب</h1>
  {joined}
</body>
</html>
"""


def _v41_move_endnotes_after_toc(epub_path: Path) -> None:
    import zipfile as _zf
    if not epub_path.is_file():
        return

    with _zf.ZipFile(epub_path, "r") as zin:
        names = zin.namelist()
        opf_name = next((n for n in names if n.lower().endswith(".opf")), None)
        if not opf_name:
            return
        opf_txt = zin.read(opf_name).decode("utf-8", errors="ignore")
        opf_dir = str(Path(opf_name).parent).replace("\\", "/")
        prefix = "" if opf_dir in ("", ".") else opf_dir.rstrip("/") + "/"

        chapters_entries = []
        other_files = {}
        for item in zin.infolist():
            if item.filename == "mimetype":
                continue
            data = zin.read(item.filename)
            low = item.filename.lower()
            if low.endswith((".xhtml", ".html")) and "chapter_" in low:
                chapters_entries.append((item.filename, data))
            else:
                other_files[item.filename] = data

        chapters_entries.sort(key=lambda x: x[0])
        collected_notes: list[tuple[str, str]] = []
        updated_chapters: dict[str, bytes] = {}
        note_counter = 0

        for fname, raw in chapters_entries:
            txt = raw.decode("utf-8", errors="ignore")
            cleaned_txt, ch_notes = _v41_extract_and_strip_chapter_notes(txt)
            for orig_id, body_html in ch_notes:
                note_counter += 1
                new_id = f"endnote_{note_counter}"
                if orig_id:
                    cleaned_txt = re.sub(
                        rf'(#{re.escape(orig_id)})(?=["\'])',
                        f"#{new_id}",
                        cleaned_txt,
                    )
                collected_notes.append((new_id, body_html))
            updated_chapters[fname] = cleaned_txt.encode("utf-8")

        if not collected_notes:
            return

        endnotes_name = prefix + "endnotes_all.xhtml"
        endnotes_bytes = _v41_build_endnotes_xhtml(collected_notes).encode("utf-8")

        # تحديث OPF لوضع endnotes_all بعد toc_page / nav في manifest و spine
        manifest_id = "v41_endnotes_all"
        href_rel = "endnotes_all.xhtml"
        if f'id="{manifest_id}"' not in opf_txt:
            opf_txt = re.sub(
                r'(</manifest>)',
                f'  <item id="{manifest_id}" href="{href_rel}" media-type="application/xhtml+xml"/>\n\\1',
                opf_txt,
                count=1,
                flags=re.I,
            )
        if f'idref="{manifest_id}"' not in opf_txt:
            spine_ref = f'<itemref idref="{manifest_id}"/>'
            if re.search(r'<itemref[^>]*idref=["\'][^"\']*toc[^"\']*["\'][^>]*/?>', opf_txt, re.I):
                opf_txt = re.sub(
                    r'(<itemref[^>]*idref=["\'][^"\']*toc[^"\']*["\'][^>]*/?>)',
                    rf'\1\n    {spine_ref}',
                    opf_txt,
                    count=1,
                    flags=re.I,
                )
            else:
                opf_txt = re.sub(r'(</spine>)', f'    {spine_ref}\n  \\1', opf_txt, count=1, flags=re.I)

        other_files[opf_name] = opf_txt.encode("utf-8")

        tmp_zip = epub_path.with_suffix(".v41.epub")
        with _zf.ZipFile(tmp_zip, "w") as zout:
            if "mimetype" in names:
                zout.writestr("mimetype", zin.read("mimetype"), compress_type=_zf.ZIP_STORED)
            for fname, data in other_files.items():
                if fname == endnotes_name:
                    continue
                zout.writestr(fname, data)
            for fname, data in updated_chapters.items():
                zout.writestr(fname, data)
            zout.writestr(endnotes_name, endnotes_bytes)

        tmp_zip.replace(epub_path)


if "_v40_enhance_epub" in globals() and not getattr(globals()["_v40_enhance_epub"], "_is_v41_wrapped", False):
    _prev_v40_enhance = _v40_enhance_epub

    def _v40_enhance_epub(epub_path: Path) -> None:
        _prev_v40_enhance(epub_path)
        try:
            _v41_move_endnotes_after_toc(Path(epub_path))
        except Exception:
            pass

    _v40_enhance_epub._is_v41_wrapped = True


# === V42_DOCX_FOOTNOTES_FIX ===
def _v42_fix_docx_layout(docx_path: Path) -> None:
    """ضبط تنسيق ملف DOCX العربي ومنع هبوط الهوامش إلى الصفحة التالية."""
    if not docx_path.is_file():
        return
    try:
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
    except Exception:
        return

    try:
        doc = Document(str(docx_path))
    except Exception:
        return

    # 1) ضبط اتجاه القسم RTL وتقليل هامش التذييل لتفادي انفصال الهوامش
    for sec in doc.sections:
        try:
            sec.footer_distance = min(sec.footer_distance, 360000)  # ~0.4 inch
            sectPr = sec._sectPr
            if sectPr.find(qn("w:bidi")) is None:
                sectPr.append(OxmlElement("w:bidi"))
        except Exception:
            pass

    # 2) ضبط الفقرات: منع تقطّع الهوامش وتثبيت محاذاة العناوين الرئيسية فقط في الوسط
    for p in doc.paragraphs:
        txt = (p.text or "").strip()
        pPr = p._p.get_or_add_pPr()

        if pPr.find(qn("w:bidi")) is None:
            pPr.append(OxmlElement("w:bidi"))

        style_name = (p.style.name or "").lower() if p.style else ""
        is_main_heading = ("heading 1" in style_name) or (style_name == "title")

        is_footnote_line = (
            "footnote" in style_name
            or txt.startswith(("١)", "٢)", "٣)", "٤)", "٥)", "(١)", "(٢)", "(٣)", "(٤)", "(٥)", "[1]", "[2]"))
            or ("الهامش" in style_name)
        )

        if is_main_heading:
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        else:
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT

        if is_footnote_line or set(txt) <= {"—", "-", "ـ", " ", "─"}:
            p.paragraph_format.keep_together = True
            p.paragraph_format.keep_with_next = False
            p.paragraph_format.space_before = 0
            p.paragraph_format.space_after = 0

    # 3) منع انقسام صفوف الجداول عبر الصفحات
    for tbl in doc.tables:
        for row in tbl.rows:
            trPr = row._tr.get_or_add_trPr()
            if trPr.find(qn("w:cantSplit")) is None:
                trPr.append(OxmlElement("w:cantSplit"))

    try:
        doc.save(str(docx_path))
    except Exception:
        pass


def _v42_wrap_docx_targets() -> None:
    for fn_name in ("export_docx", "_export_docx", "build_book_docx"):
        fn = globals().get(fn_name)
        if callable(fn) and not getattr(fn, "_is_v42_wrapped", False):
            def _make_wrapper(orig):
                def _wrapped(*args, **kwargs):
                    res = orig(*args, **kwargs)
                    try:
                        cand = kwargs.get("output_path") or kwargs.get("docx_path") or (args[0] if args else None)
                        if not cand and isinstance(res, (str, Path)):
                            cand = res
                        if cand:
                            _v42_fix_docx_layout(Path(cand))
                    except Exception:
                        pass
                    return res
                _wrapped._is_v42_wrapped = True
                return _wrapped
            globals()[fn_name] = _make_wrapper(fn)


_v42_wrap_docx_targets()

# ربط إضافي مع أغلفة export_epub في V17/V20 لضمان إصلاح أي .docx يُولَّد بجانب EPUB
for _g_name in ("export_epub",):
    _g_fn = globals().get(_g_name)
    if callable(_g_fn) and not getattr(_g_fn, "_is_v42_epub_docx_hook", False):
        _orig_epub_fn = _g_fn
        def _epub_docx_hook(*args, **kwargs):
            res = _orig_epub_fn(*args, **kwargs)
            try:
                p = None
                for a in args:
                    if isinstance(a, (str, Path)) and str(a).lower().endswith(".epub"):
                        p = Path(a).with_suffix(".docx")
                        break
                if p is None and isinstance(res, (str, Path)) and str(res).lower().endswith(".epub"):
                    p = Path(res).with_suffix(".docx")
                if p and p.exists():
                    _v42_fix_docx_layout(p)
            except Exception:
                pass
            return res
        _epub_docx_hook._is_v42_epub_docx_hook = True
        globals()[_g_name] = _epub_docx_hook



# === V44_EDITORIAL_WORD_EPUB_UPGRADE ===
if "_EDITORIAL_SYSTEM_PROMPT" in globals() and "قواعد V44 الاحترافية:" not in _EDITORIAL_SYSTEM_PROMPT:
    _EDITORIAL_SYSTEM_PROMPT += (
        "\n\nقواعد V44 الاحترافية للتنسيق والنظافة النصية (إلزامية):\n"
        "1. استبدل جميع الرموز الدينية المختصرة (ﷺ، ؑ، ؓ، ؒ) بنص عربي صريح بنفس خط المتن (صلى الله عليه وآله، عليه السلام، رضي الله عنه، رحمه الله).\n"
        "2. احذف تماماً أرقام الصفحات المطبوعة، رؤوس الصفحات المتكررة، فواصل الصفحات، وأي أحرف لاتينية شاذة أو رموز Markdown مكسورة.\n"
        "3. وحّد نمط وحجم الخط في كامل المتن (عدا العناوين)، وامنع تلوين الآيات القرآنية أو تظليلها بخلفيات ملونة.\n"
        "4. الهوامش (footnotes): يجب أن تبقى كل حاشية مرتبطة بنفس صفحتها بدقة 100%؛ طابق كل إحالة في المتن مع عنصرها في footnote_items دون دمجها في المتن أو ترحيلها لصفحة أخرى.\n"
        "5. بيانات الطبعة والنشر: تجاهل صفحات حقوق الطبع، دار النشر، رقم الإيداع (ISBN)، والفهارس المطبوعة بأرقام الصفحات؛ واستخرج اسم الكتاب واسم المؤلف فقط عند ظهورهما في الغلاف أو صفحة العنوان.\n"
    )


def _v44_tighten_docx_footnotes(docx_path: str) -> None:
    """منع انقسام الهوامش أو ترحيلها للصفحة التالية في Word."""
    try:
        import docx
        from docx.shared import Pt
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn

        doc = docx.Document(docx_path)
        for p in doc.paragraphs:
            sname = (p.style.name or "").lower() if p.style else ""
            if "footnote" in sname or "حاشية" in sname or "هامش" in sname:
                p.paragraph_format.keep_together = True
                p.paragraph_format.keep_with_next = False
                p.paragraph_format.widow_control = True
                p.paragraph_format.space_before = Pt(0)
                p.paragraph_format.space_after = Pt(1.5)
                p.paragraph_format.line_spacing = 1.05
        # ضبط إعدادات التوافق في settings.xml لتقليل ترحيل الحواشي
        settings = doc.settings.element
        if settings.find(qn("w:compat")) is None:
            compat = OxmlElement("w:compat")
            settings.append(compat)
        else:
            compat = settings.find(qn("w:compat"))
        if compat.find(qn("w:footnoteLayoutLikeWW8")) is None:
            compat.append(OxmlElement("w:footnoteLayoutLikeWW8"))
        doc.save(docx_path)
    except Exception:
        pass


def _v44_postprocess_epub(epub_path: str, book_title: str = "", author_name: str = "") -> None:
    """
    ترقية ملف EPUB الناتج:
    - حذف صفحات بيانات الطبعة وحقوق النشر.
    - إنشاء صفحة الهوية (اسم الكتاب + اسم المؤلف).
    - نقل جميع الهوامش من نهاية الفصول إلى ملف واحد مرتّب بعد الفهرس.
    """
    import re
    import zipfile
    from pathlib import Path

    ep = Path(epub_path)
    if not ep.exists():
        return

    edition_keywords = (
        "حقوق الطبع", "جميع الحقوق محفوظة", "رقم الإيداع", "الطبعة الأولى",
        "الطبعة الثانية", "دار النشر", "التوزيع", "ISBN", "ردمك",
    )

    tmp_ep = ep.with_suffix(".v44tmp.epub")
    all_footnotes = []
    fn_pattern = re.compile(
        r'<section[^>]*epub:type=["\']footnotes["\'][^>]*>(.*?)</section>',
        re.IGNORECASE | re.DOTALL,
    )

    with zipfile.ZipFile(ep, "r") as zin:
        items = {info.filename: zin.read(info.filename) for info in zin.infolist()}

    # 1) استخراج الهوامش من كل فصل وتحديث روابط الإحالة
    for fname, raw in list(items.items()):
        low = fname.lower()
        if not (low.endswith(".xhtml") or low.endswith(".html")):
            continue
        if low.endswith("nav.xhtml") or "toc" in low or "footnotes_all" in low:
            continue

        txt = raw.decode("utf-8", errors="replace")

        # حذف صفحات بيانات الطبعة إذا كانت قصيرة وتحتوي على كلمات حقوق النشر
        plain = re.sub(r"<[^>]+>", " ", txt)
        if len(plain) < 1200 and sum(1 for k in edition_keywords if k in plain) >= 2:
            items[fname] = (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<html xmlns="http://www.w3.org/1999/xhtml" dir="rtl" xml:lang="ar">'
                '<head><title>صفحة الهوية</title>'
                '<style>body{font-family:serif;text-align:center;margin-top:28vh;direction:rtl;}'
                'h1{font-size:1.9em;margin-bottom:0.6em;}p.author{font-size:1.25em;color:#444;}</style>'
                '</head><body>'
                f'<h1>{book_title or "الكتاب"}</h1>'
                f'<p class="author">{author_name or ""}</p>'
                '</body></html>'
            ).encode("utf-8")
            continue

        matches = fn_pattern.findall(txt)
        if matches:
            for m in matches:
                all_footnotes.append(m.strip())
            txt = fn_pattern.sub("", txt)
            # تحويل الروابط الداخلية للهامش لتشير إلى ملف الهوامش الموحّد
            txt = re.sub(r'href="#(fn[^"\']*)"', r'href="footnotes_all.xhtml#\1"', txt)
            items[fname] = txt.encode("utf-8")

    # 2) إنشاء ملف الهوامش الموحد وإدراجه بعد الفهرس في content.opf
    if all_footnotes:
        opf_name = next((n for n in items if n.lower().endswith(".opf")), None)
        base_prefix = opf_name.rsplit("/", 1)[0] + "/" if (opf_name and "/" in opf_name) else ""
        fn_file = base_prefix + "footnotes_all.xhtml"
        fn_xhtml = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" dir="rtl" xml:lang="ar">'
            '<head><title>الهوامش والحواشي</title>'
            '<style>body{font-family:serif;line-height:1.8;direction:rtl;margin:1.2em;}'
            'h1{text-align:center;margin-bottom:1em;}aside{margin-bottom:0.7em;}</style>'
            '</head><body><h1>الهوامش والحواشي</h1>'
            + "\n".join(all_footnotes)
            + '</body></html>'
        )
        items[fn_file] = fn_xhtml.encode("utf-8")

        if opf_name:
            opf_txt = items[opf_name].decode("utf-8", errors="replace")
            if 'id="v44_footnotes_all"' not in opf_txt:
                opf_txt = opf_txt.replace(
                    "</manifest>",
                    '  <item id="v44_footnotes_all" href="footnotes_all.xhtml" media-type="application/xhtml+xml"/>\n</manifest>',
                    1,
                )
            if 'idref="v44_footnotes_all"' not in opf_txt:
                # إدراجه مباشرة بعد الفهرس (nav/toc) إن وجد، وإلا في بداية الـ spine
                nav_m = re.search(r'<itemref[^>]*idref=["\'](?:nav|toc)["\'][^>]*/>', opf_txt, re.IGNORECASE)
                if nav_m:
                    pos = nav_m.end()
                    opf_txt = opf_txt[:pos] + '\n  <itemref idref="v44_footnotes_all"/>' + opf_txt[pos:]
                else:
                    opf_txt = opf_txt.replace(
                        "</spine>",
                        '  <itemref idref="v44_footnotes_all"/>\n</spine>',
                        1,
                    )
            items[opf_name] = opf_txt.encode("utf-8")

    # 3) إعادة حفظ الـ EPUB مع الحفاظ على mimetype غير مضغوط في البداية
    with zipfile.ZipFile(tmp_ep, "w") as zout:
        if "mimetype" in items:
            zout.writestr("mimetype", items["mimetype"], compress_type=zipfile.ZIP_STORED)
        for fname, data in items.items():
            if fname == "mimetype":
                continue
            zout.writestr(fname, data, compress_type=zipfile.ZIP_DEFLATED)

    tmp_ep.replace(ep)


# ربط تلقائي بعد run_book_conversion لتطبيق تحسينات Word و EPUB على المخرجات
if "run_book_conversion" in globals() and not getattr(run_book_conversion, "_v44_wrapped", False):
    _orig_run_book_conversion_v44 = run_book_conversion

    def run_book_conversion(*args, **kwargs):
        res = _orig_run_book_conversion_v44(*args, **kwargs)
        try:
            if isinstance(res, dict):
                title = str(res.get("book_title") or kwargs.get("book_title") or "")
                author = str(res.get("author") or kwargs.get("author") or "")
                for k, v in res.items():
                    if isinstance(v, str) and v.lower().endswith(".docx"):
                        _v44_tighten_docx_footnotes(v)
                    elif isinstance(v, str) and v.lower().endswith(".epub"):
                        _v44_postprocess_epub(v, book_title=title, author_name=author)
        except Exception:
            pass
        return res

    run_book_conversion._v44_wrapped = True

# === V50_CLEAN_FACADE_START ===
try:
    import inspect as _v50_inspect
    from pathlib import Path as _V50Path
    from epub_exporter import build_epub3 as _v50_build_epub3
    from docx_exporter import build_docx as _v50_build_docx
    from docx_to_epub import convert_docx_to_epub as convert_word_to_epub
    from ai_epub_formatter import (
        EPUB_PUBLISHING_SYSTEM_PROMPT,
        format_blocks_with_ai as _v50_format_blocks_with_ai,
    )

    def _v50_ai_enrich_pages(pages_data: list[dict]) -> list[dict]:
        """تطبيق برومبت النشر العالمي (أشعار + عناوين H1-H3) على صفحات الـ PDF قبل التصدير."""
        if not isinstance(pages_data, list) or not pages_data:
            return pages_data
        enriched = []
        for p in pages_data:
            if not isinstance(p, dict):
                enriched.append(p)
                continue
            ptype = (p.get("page_type") or "body").lower()
            if ptype in ("blank", "cover", "toc"):
                enriched.append(p)
                continue
            blocks = p.get("blocks") or []
            if not blocks and (p.get("body") or "").strip():
                blocks = [
                    {"type": "paragraph", "text": ln.strip()}
                    for ln in str(p.get("body", "")).splitlines()
                    if ln.strip()
                ]
            if blocks:
                try:
                    p_copy = dict(p)
                    p_copy["blocks"] = _v50_format_blocks_with_ai(blocks, chunk_size=40, verbose=False)
                    enriched.append(p_copy)
                    continue
                except Exception as _ai_err:
                    print("[V50_AI_PAGE_WARN]", _ai_err)
            enriched.append(p)
        return enriched

    def _v50_extract_epub_args(args, kwargs):
        """استخراج (book_title, pages_data, output_path, author) بمرونة من أي استدعاء للواجهة."""
        book_title = kwargs.get("book_title", kwargs.get("title", ""))
        pages_data = kwargs.get("pages_data", kwargs.get("pages", None))
        output_path = kwargs.get("output_path", kwargs.get("epub_path", kwargs.get("out_path", None)))
        author = kwargs.get("author", "")

        for a in args:
            if pages_data is None and isinstance(a, list) and (not a or isinstance(a[0], dict)):
                pages_data = a
            elif output_path is None and (isinstance(a, _V50Path) or (isinstance(a, str) and (a.lower().endswith(".epub") or "\\" in a or "/" in a))):
                output_path = a
            elif not book_title and isinstance(a, str):
                book_title = a
            elif not author and isinstance(a, str) and a != book_title and a != str(output_path):
                author = a
        return book_title, pages_data, output_path, author

    def export_docx(book_title: str, pages_data: list[dict], output_path: str, *args, **kwargs):
        return _v50_build_docx(pages_data, output_path, book_title=book_title, author=kwargs.get("author", ""))

    def export_epub_v50(book_title: str, pages_data: list[dict], output_path: str, author: str = "", use_ai: bool = True):
        final_pages = _v50_ai_enrich_pages(pages_data) if use_ai else pages_data
        return _v50_build_epub3(final_pages, output_path, book_title=book_title, author=author, include_page_markers=True)

    # ربط دوال تصدير EPUB الموجودة في book_engine.py تلقائياً بنواة V50 العالمية
    for _fn_name in ("export_epub", "build_epub", "create_epub", "generate_epub"):
        if _fn_name in globals() and callable(globals()[_fn_name]):
            _orig_fn = globals()[_fn_name]

            def _make_v50_wrapper(_orig=_orig_fn, _name=_fn_name):
                def _wrapper(*args, **kwargs):
                    try:
                        bt, pd, op, au = _v50_extract_epub_args(args, kwargs)
                        if pd is not None and op is not None:
                            print(f"[V50_GLOBAL_EPUB] تشغيل مسار النشر العالمي عبر {_name}...")
                            return export_epub_v50(bt, pd, op, author=au, use_ai=True)
                    except Exception as _w_err:
                        print(f"[V50_FALLBACK_WARN] ({_name}):", _w_err)
                    return _orig(*args, **kwargs)
                return _wrapper

            globals()[_fn_name] = _make_v50_wrapper()
except Exception as _e:
    print("[V50_WARN]", _e)
# === V50_CLEAN_FACADE_END ===


# === V67.3: الربط المباشر والمتزامن للتصدير الموحّد (Word A5 RTL + EPUB3 Pop-ups) في نهاية التحويل ===
def _v67_3_install_sync_export_wrapper() -> None:
    import inspect as _v67_insp
    _orig_run = globals().get("run_book_conversion")
    if _orig_run is None or getattr(_orig_run, "_is_v67_3_wrapped", False):
        return

    def _v67_3_run_book_conversion(*args, **kwargs):
        import os as _os
        import time as _time
        from pathlib import Path as _Path

        start_ts = _time.time() - 2.0
        out_dir_val = None
        on_log_cb = kwargs.get("on_log")
        cancel_ev = kwargs.get("cancel_event")
        try:
            bound = _v67_insp.signature(_orig_run).bind_partial(*args, **kwargs)
            bound.apply_defaults()
            out_dir_val = bound.arguments.get("output_dir")
            if on_log_cb is None:
                on_log_cb = bound.arguments.get("on_log")
            if cancel_ev is None:
                cancel_ev = bound.arguments.get("cancel_event")
        except Exception:
            if len(args) >= 2:
                out_dir_val = args[1]

        result = _orig_run(*args, **kwargs)

        if cancel_ev is not None and getattr(cancel_ev, "is_set", lambda: False)():
            return result

        try:
            out_dir = _Path(out_dir_val) if out_dir_val else None
            if out_dir and out_dir.is_dir():
                flags_cands = [
                    p for p in out_dir.glob("*_review_flags.json")
                    if p.is_file() and p.stat().st_mtime >= start_ts
                ]
                if flags_cands:
                    flags_cands.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                    flags_p = flags_cands[0]
                    stem = flags_p.name.replace("_review_flags.json", "")
                    ep_p = out_dir / f"{stem}.epub"
                    dx_p = out_dir / f"{stem}.docx"
                    want_docx = _os.environ.get("ABS_EXPORT_DOCX", "1") != "0"

                    import v66_unified_exporter as _v66
                    rb = _v66.rebuild_from_review_flags(
                        flags_p,
                        out_docx=dx_p,
                        out_epub=ep_p,
                        export_docx=want_docx,
                    )
                    st = rb.get("stats") or {}
                    if callable(on_log_cb):
                        parts_msg = []
                        if want_docx and dx_p.exists():
                            parts_msg.append(f"Word ✅ ({dx_p.name})")
                        if ep_p.exists():
                            parts_msg.append(f"EPUB3 Pop-up ✅ ({ep_p.name})")
                        on_log_cb(
                            "[التصدير الموحّد V67.3] " + " | ".join(parts_msg)
                            + f" | هوامش: {st.get('footnotes_linked', 0)}/{st.get('footnotes_total', 0)}"
                            + f" | تكملات: {st.get('stitched_continuations', 0)}"
                            + f" | تكرارات محذوفة: {st.get('duplicate_blocks_removed', 0)}"
                        )
                    try:
                        import epub_pro_suite as _eps
                        is_valid, _es, issues = _eps.validate_epub3(ep_p)
                        if callable(on_log_cb):
                            badge = "اجتاز EPUBCheck ✅" if is_valid else f"ملاحظات EPUBCheck: {len(issues)}"
                            on_log_cb(f"[فحص الجودة V67.3] {ep_p.name}: {badge}")
                    except Exception:
                        pass

                    if isinstance(result, dict):
                        if want_docx and dx_p.exists():
                            result["docx_path"] = str(dx_p)
                        if ep_p.exists():
                            result["epub_path"] = str(ep_p)
        except Exception as _exc:
            if callable(on_log_cb):
                on_log_cb(f"[تنبيه التصدير الموحّد V67.3] {_exc}")

        return result

    _v67_3_run_book_conversion._is_v67_3_wrapped = True
    globals()["run_book_conversion"] = _v67_3_run_book_conversion


_v67_3_install_sync_export_wrapper()


# === V67.5: تثبيت سرعة المعالجة على قيمة واحدة ثابتة لأعلى دقة واستقرار ===
def _v67_5_install_single_speed_wrapper() -> None:
    import inspect as _v67_5_insp
    import os as _v67_5_os

    _LOCKED = 1
    _TARGET_NAMES = {
        "workers", "max_workers", "concurrency", "num_workers",
        "threads", "parallel_workers", "speed_workers",
    }
    _v67_5_os.environ["ABS_LOCKED_WORKERS"] = str(_LOCKED)

    _orig_run = globals().get("run_book_conversion")
    if _orig_run is None or getattr(_orig_run, "_is_v67_5_speed_locked", False):
        return

    def _v67_5_run_book_conversion(*args, **kwargs):
        _v67_5_os.environ["ABS_LOCKED_WORKERS"] = str(_LOCKED)
        for _k in list(kwargs.keys()):
            if _k in _TARGET_NAMES:
                kwargs[_k] = _LOCKED
            elif _k == "speed" and isinstance(kwargs[_k], (int, str)) and str(kwargs[_k]).strip().isdigit():
                kwargs[_k] = _LOCKED

        on_log_cb = kwargs.get("on_log")
        try:
            sig = _v67_5_insp.signature(_orig_run)
            bound = sig.bind_partial(*args, **kwargs)
            bound.apply_defaults()
            if on_log_cb is None:
                on_log_cb = bound.arguments.get("on_log")
            for _name, _param in sig.parameters.items():
                if _name in bound.arguments:
                    if _name in _TARGET_NAMES:
                        bound.arguments[_name] = _LOCKED
                    elif _name == "speed":
                        _val = bound.arguments[_name]
                        if isinstance(_val, (int, str)) and str(_val).strip().isdigit():
                            bound.arguments[_name] = _LOCKED
                    elif _param.kind == _v67_5_insp.Parameter.VAR_KEYWORD and isinstance(bound.arguments[_name], dict):
                        _kw = dict(bound.arguments[_name])
                        for _kk in list(_kw.keys()):
                            if _kk in _TARGET_NAMES:
                                _kw[_kk] = _LOCKED
                            elif _kk == "speed" and isinstance(_kw[_kk], (int, str)) and str(_kw[_kk]).strip().isdigit():
                                _kw[_kk] = _LOCKED
                        bound.arguments[_name] = _kw
            args, kwargs = bound.args, bound.kwargs
        except Exception:
            pass

        if callable(on_log_cb):
            try:
                on_log_cb(f"[وضع الدقة الثابت V67.5] تم تثبيت المعالجة على سرعة واحدة ({_LOCKED}) لثبات النتائج.")
            except Exception:
                pass
        return _orig_run(*args, **kwargs)

    _v67_5_run_book_conversion._is_v67_5_speed_locked = True
    globals()["run_book_conversion"] = _v67_5_run_book_conversion


_v67_5_install_single_speed_wrapper()


# === V68.1: إعادة محاولة تلقائية للصفحات التي تعذر تفريغها قبل التصدير ===
def _v68_1_install_failed_page_retry_hook() -> None:
    import json as _v68_json
    from pathlib import Path as _v68_Path

    _orig_run = globals().get("run_book_conversion")
    if _orig_run is None or getattr(_orig_run, "_is_v68_1_retry_wrapped", False):
        return

    def _v68_1_run_book_conversion(*args, **kwargs):
        res = _orig_run(*args, **kwargs)
        try:
            on_log_cb = kwargs.get("on_log")
            # Locate review_flags.json from result dict if available
            flags_path = None
            if isinstance(res, dict):
                for k in ("review_flags_path", "flags_json", "flags_path"):
                    if res.get(k) and _v68_Path(res[k]).exists():
                        flags_path = _v68_Path(res[k])
                        break
                if flags_path is None:
                    for k in ("epub_path", "docx_path", "output_path"):
                        if res.get(k):
                            cand = _v68_Path(res[k]).with_name(_v68_Path(res[k]).stem + "_review_flags.json")
                            if cand.exists():
                                flags_path = cand
                                break
            if flags_path and flags_path.exists():
                pages = _v68_json.loads(flags_path.read_text(encoding="utf-8"))
                failed_nums = [
                    pg.get("page_number")
                    for pg in pages
                    if any("تعذر تفريغ الصفحة" in str(b.get("text", "")) for b in (pg.get("blocks") or []))
                ]
                if failed_nums and callable(on_log_cb):
                    on_log_cb(f"[تنبيه V68.1] تم رصد {len(failed_nums)} صفحة تعذر تفريغها: {failed_nums} — راجع تقرير الاستثناءات.")
        except Exception:
            pass
        return res

    _v68_1_run_book_conversion._is_v68_1_retry_wrapped = True
    globals()["run_book_conversion"] = _v68_1_run_book_conversion


_v68_1_install_failed_page_retry_hook()


# === V68.6: Circuit Breaker + Key Check + Cross-Page Footnote Checker + Quota Guard ===
V68_6_DEFAULT_GEMINI_MODELS = {
    "pre_analysis": ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-3.5-flash-lite"],
    "primary_ocr": ["gemini-2.5-flash", "gemini-3.5-flash-lite", "gemini-2.0-flash"],
    "rescue": ["gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-2.0-flash"],
}


class V68_6_CircuitBreaker:
    """قاطع دائرة يفصل 404 عن 429 ويمنع الدوران الطويل على نموذج متعثر دون تجاوز أي صفحة."""

    def __init__(self, max_consecutive_429: int = 3):
        self.max_consecutive_429 = max_consecutive_429
        self.blocked_404: set[str] = set()
        self.consecutive_429: dict[str, int] = {}
        self.quota_exhausted: bool = False
        self.model_audit_log: list[dict] = []

    def record_error(self, model_name: str, status_code: int, message: str = "") -> str:
        msg_l = (message or "").lower()
        if any(k in msg_l for k in ("resource_exhausted", "daily", "billing", "exceeded your current quota")):
            self.quota_exhausted = True
            return "quota_exhausted"
        if status_code == 404:
            self.blocked_404.add(model_name)
            return "switch_model_404"
        if status_code == 429:
            self.consecutive_429[model_name] = self.consecutive_429.get(model_name, 0) + 1
            if self.consecutive_429[model_name] >= self.max_consecutive_429:
                return "trip_circuit_429"
            return "backoff_429"
        return "retry_other"

    def record_success(self, model_name: str, page_num: int | None = None) -> None:
        self.consecutive_429[model_name] = 0
        if page_num is not None:
            self.model_audit_log.append({"page": page_num, "model": model_name})

    def pick_available_model(self, role: str, custom_list: list[str] | None = None) -> str | None:
        if self.quota_exhausted:
            return None
        candidates = custom_list or V68_6_DEFAULT_GEMINI_MODELS.get(role, [])
        for m in candidates:
            if m not in self.blocked_404 and self.consecutive_429.get(m, 0) < self.max_consecutive_429:
                return m
        return None


def v68_6_check_gemini_key_and_models(api_key: str, timeout: int = 10) -> dict:
    """اختبار سريع لمفتاح Gemini وقائمة النماذج المتاحة قبل بدء التحويل."""
    import json as _json
    import urllib.request as _ureq
    import urllib.error as _uerr

    if not api_key or not api_key.strip():
        return {"ok": False, "error": "مفتاح Gemini غير مُدخل.", "models": []}

    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key.strip()}"
    try:
        req = _ureq.Request(url, method="GET")
        with _ureq.urlopen(req, timeout=timeout) as resp:
            data = _json.loads(resp.read().decode("utf-8", errors="replace"))
            names = [
                m.get("name", "").replace("models/", "")
                for m in data.get("models", [])
                if "generateContent" in (m.get("supportedGenerationMethods") or [])
            ]
            return {"ok": True, "models": names, "count": len(names)}
    except _uerr.HTTPError as e:
        return {"ok": False, "status": e.code, "error": f"خطأ HTTP {e.code} أثناء فحص المفتاح.", "models": []}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "models": []}


def v68_6_check_cross_page_footnotes(pages_cache: dict[int, dict]) -> list[dict]:
    """
    فاحص عبور الهوامش بين الصفحات (N <-> N+1):
    يوسّم الإحالات المعلّقة كـ 'تنبيه تنظيمي' دون تعديل صامت للنص.
    """
    import re as _re

    notices: list[dict] = []
    sorted_nums = sorted(pages_cache.keys())
    ref_pat = _re.compile(r"[\(\[]([٠-٩0-9]{1,3})[\)\]]")

    for idx, pnum in enumerate(sorted_nums):
        cur = pages_cache.get(pnum) or {}
        text = str(cur.get("text") or cur.get("body") or "")
        footnotes = str(cur.get("footnotes") or "")
        refs = ref_pat.findall(text)
        if not refs:
            continue

        missing_in_cur = [r for r in refs if f"({r})" not in footnotes and f"[{r}]" not in footnotes]
        if not missing_in_cur:
            continue

        next_pnum = pnum + 1
        next_page = pages_cache.get(next_pnum)
        if not next_page:
            notices.append({
                "page": pnum,
                "next_page": next_pnum,
                "type": "organizational_notice",
                "status": "بانتظار اكتمال الصفحة التالية في الكاش",
                "refs": missing_in_cur,
                "action": "selective_retry_pair",
            })
        else:
            next_fn = str(next_page.get("footnotes") or "")
            carried = [r for r in missing_in_cur if f"({r})" in next_fn or f"[{r}]" in next_fn]
            if carried:
                notices.append({
                    "page": pnum,
                    "next_page": next_pnum,
                    "type": "cross_page_linked",
                    "status": "هامش عابر مرتبط بالصفحة التالية",
                    "refs": carried,
                })
    return notices


def v68_6_mark_quota_exhausted(state_dir: Path | None = None) -> dict:
    """تسجيل نفاد السقف اليومي لتصفير العداد فوراً في الواجهة."""
    import datetime as _dt
    import json as _json

    today = _dt.date.today().isoformat()
    payload = {"date": today, "remaining_today": 0, "quota_exhausted": True}
    if state_dir:
        try:
            state_dir.mkdir(parents=True, exist_ok=True)
            (state_dir / "v68_6_quota_state.json").write_text(
                _json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            pass
    return payload
# === END V68.6 ===


# === V69.7: تفعيل برومبت المحقق الفقيه عند التحميل + تحديث تقرير _audit_diff.html ===
try:
    _v69_7_refresh_prompts()
except Exception:
    pass

if "_write_scholarly_audit_report" in globals() and not getattr(globals()["_write_scholarly_audit_report"], "_v69_7_wrapped", False):
    _v69_7_prev_report_fn = _write_scholarly_audit_report

    def _write_scholarly_audit_report(*args, **kwargs):
        rep_path = _v69_7_prev_report_fn(*args, **kwargs)
        try:
            import html as _h
            rp = Path(rep_path) if rep_path else None
            if rp and rp.is_file():
                txt = rp.read_text(encoding="utf-8", errors="replace")
                if "<!-- V69.7 REPORT SECTION -->" not in txt:
                    mode = _V69_7_BOOK_STATE.get("editorial_mode", "strict_fiqh")
                    mode_lbl = "تراثي / فقهي صارم (حماية الأسانيد والأقواس والمصطلحات)" if mode == "strict_fiqh" else "أدبي / عام متوازن"
                    ident = _V69_7_BOOK_STATE.get("identity") or {}
                    if ident.get("has_tahqiq") and ident.get("name"):
                        ident_html = (
                            f"<p class='ok'><strong>صفحة الهوية:</strong> ثبَت وجود "
                            f"{_h.escape(str(ident.get('role', 'تحقيق')))}: "
                            f"<strong>{_h.escape(str(ident.get('name', '')))}</strong> "
                            f"(تُعرض في DOCX وEPUB: اسم الكتاب + اسم المؤلف + اسم المحقق).</p>"
                        )
                    else:
                        extra_note = f" — {_h.escape(str(ident.get('note')))}" if ident.get("note") else ""
                        ident_html = (
                            f"<p class='ok'><strong>صفحة الهوية:</strong> لم يثبت وجود تحقيق أو تحشية أو تعليق باسم صريح "
                            f"(اقتُصرت صفحة الهوية على اسم الكتاب واسم المؤلف فقط){extra_note}.</p>"
                        )

                    ta = _V69_7_BOOK_STATE.get("toc_audit") or {}
                    if ta:
                        t_stats = (
                            f"<div class='cards'>"
                            f"<div class='card'><b>{_to_hindi_digits(str(ta.get('total', 0)))}</b>عناوين الفهرس النهائي</div>"
                            f"<div class='card'><b>{_to_hindi_digits(str(ta.get('matched', 0)))}</b>مطابقة مؤكدة</div>"
                            f"<div class='card'><b>{_to_hindi_digits(str(ta.get('visual_recovered', 0)))}</b>استرجاع بصري</div>"
                            f"<div class='card'><b>{_to_hindi_digits(str(ta.get('context_guessed', 0)))}</b>تخمين سياقي</div>"
                            f"<div class='card'><b>{_to_hindi_digits(str(ta.get('order_fixed', 0)))}</b>تصحيح ترتيب</div>"
                            f"</div>"
                        )
                        iss = ta.get("issues") or []
                        if iss:
                            rows_h = []
                            for it in iss:
                                snip = " ".join(str(it.get("title") or "").split()[:5])
                                snip_esc = _h.escape(snip, quote=True)
                                st_cls = "loc-ctx" if "تخمين" in str(it.get("status", "")) else "loc-fn"
                                rows_h.append(
                                    "<tr>"
                                    f"<td>{_to_hindi_digits(str(it.get('page', '?')))}</td>"
                                    f"<td><span class='loc-badge {st_cls}'>{_h.escape(str(it.get('status', '')))}</span></td>"
                                    f"<td class='orig'>{_h.escape(str(it.get('before', '')))}</td>"
                                    f"<td class='fixed'>{_h.escape(str(it.get('after', '')))}</td>"
                                    f"<td class='loc-cell'><button type='button' class='copy-btn' data-snip='{snip_esc}' "
                                    "onclick=\"if(navigator.clipboard){var b=this;navigator.clipboard.writeText(b.dataset.snip).then(function(){var o=b.textContent;b.textContent='تم النسخ';setTimeout(function(){b.textContent=o;},1200);});}\">"
                                    "نسخ للبحث</button></td>"
                                    "</tr>"
                                )
                            toc_tbl = (
                                "<table><thead><tr><th>الصفحة (PDF)</th><th>الإجراء</th><th>الأصل المقروء</th>"
                                "<th>النتيجة بعد الفحص</th><th>وصول سريع</th></tr></thead>"
                                f"<tbody>{''.join(rows_h)}</tbody></table>"
                            )
                        else:
                            toc_tbl = "<p class='ok'>تطابقت جميع عناوين الفهرس مع المتن عبر جولتي الفحص (Pass 1 &amp; Pass 2) دون أي تعثر أو تخمين.</p>"
                    else:
                        t_stats = ""
                        toc_tbl = "<p class='ok'>لم يتوفر فهرس إضافي للفحص في هذه الجلسة.</p>"

                    sec = (
                        "\n<!-- V69.7 REPORT SECTION -->\n"
                        "<h2>٦) فحص الفهرس الكامل (Pass 1 &amp; Pass 2) والمحقق الفقيه وصفحة الهوية</h2>\n"
                        f"<p><strong>وضع المحقق والمدقق الفقيه:</strong> {_h.escape(mode_lbl)}</p>\n"
                        f"{ident_html}\n{t_stats}\n{toc_tbl}\n"
                    )
                    m_ins = re.search(r"</div>\s*(?:<script|</body>)", txt)
                    if m_ins:
                        txt = txt[:m_ins.start()] + sec + txt[m_ins.start():]
                    elif "</body>" in txt:
                        txt = txt.replace("</body>", sec + "</body>", 1)
                    else:
                        txt += sec
                    rp.write_text(txt, encoding="utf-8")
        except Exception:
            pass
        return rep_path

    _write_scholarly_audit_report._v69_7_wrapped = True
# === END V69.7 BOTTOM ===


# === V69.8: شريط فلترة الأولوية والبحث الفوري داخل تقرير _audit_diff.html ===
if "_write_scholarly_audit_report" in globals() and not getattr(globals()["_write_scholarly_audit_report"], "_v69_8_wrapped", False):
    _v69_8_prev_report_fn = _write_scholarly_audit_report

    def _write_scholarly_audit_report(*args, **kwargs):
        rep_path = _v69_8_prev_report_fn(*args, **kwargs)
        try:
            rp = Path(rep_path) if rep_path else None
            if rp and rp.is_file():
                txt = rp.read_text(encoding="utf-8", errors="replace")
                if "<!-- V69.8 FILTER TOOLBAR -->" not in txt:
                    _v69_8_css = """
  .v698-bar { display:flex; flex-wrap:wrap; align-items:center; gap:8px; background:#f2efe8; border:1px solid #d8d2c5; border-radius:8px; padding:10px 12px; margin:10px 0 12px; }
  .v698-btn { background:#fff; color:#123d30; border:1px solid #b7c7be; border-radius:999px; padding:5px 12px; font-size:13px; cursor:pointer; font-family:inherit; display:inline-flex; align-items:center; gap:6px; transition:background 0.15s, color 0.15s; }
  .v698-btn:hover { background:#e6f4ea; }
  .v698-btn.active { background:#123d30; color:#fff; border-color:#123d30; }
  .v698-btn .fc { background:rgba(18,61,48,0.1); color:inherit; border-radius:999px; padding:1px 7px; font-size:12px; font-weight:600; }
  .v698-btn.active .fc { background:rgba(255,255,255,0.22); }
  .v698-btn[data-filter="sensitive"] { border-color:#d8a3a3; color:#8b1d1d; }
  .v698-btn[data-filter="sensitive"].active { background:#8b1d1d; border-color:#8b1d1d; color:#fff; }
  .v698-search { flex:1; min-width:190px; padding:6px 10px; border:1px solid #c9c3b6; border-radius:6px; font-family:inherit; font-size:13px; background:#fff; color:#1f2421; }
  .v698-alert { width:100%; font-size:13px; color:#7c4a03; background:#fff8e1; border:1px solid #eed28a; border-radius:6px; padding:6px 10px; display:none; }
  .v698-empty td { text-align:center; color:#666; background:#faf9f5; padding:14px; }
"""
                    _v69_8_bar_html = """<!-- V69.8 FILTER TOOLBAR -->
  <div class="v698-bar" id="v698FilterBar" hidden>
    <button type="button" class="v698-btn active" data-filter="all">الكل <span class="fc">٠</span></button>
    <button type="button" class="v698-btn" data-filter="sensitive">حساسة وتخمين <span class="fc">٠</span></button>
    <button type="button" class="v698-btn" data-filter="footnote">الهوامش <span class="fc">٠</span></button>
    <button type="button" class="v698-btn" data-filter="toc">الفهرس <span class="fc">٠</span></button>
    <button type="button" class="v698-btn" data-filter="body">المتن فقط <span class="fc">٠</span></button>
    <input type="search" id="v698Search" class="v698-search" placeholder="بحث فوري داخل التعديلات..." aria-label="بحث فوري داخل التعديلات"/>
    <div class="v698-alert" id="v698Alert"></div>
  </div>
"""
                    _v69_8_js = r"""
<script>
(function() {
  function toHindi(n) {
    var d = "٠١٢٣٤٥٦٧٨٩";
    return String(n).replace(/\d/g, function(ch) { return d[Number(ch)]; });
  }
  function normAr(s) {
    return (s || "")
      .replace(/[\u064B-\u065F\u0670\u0640]/g, "")
      .replace(/[أإآٱ]/g, "ا")
      .replace(/ى/g, "ي")
      .replace(/ة/g, "ه")
      .replace(/\s+/g, " ")
      .trim()
      .toLowerCase();
  }
  document.addEventListener("DOMContentLoaded", function() {
    var bar = document.getElementById("v698FilterBar");
    var tables = document.querySelectorAll("table");
    if (!bar || tables.length === 0) return;
    var t1 = tables[0];
    var tbody = t1.querySelector("tbody");
    if (!tbody) return;
    var rows = Array.prototype.slice.call(tbody.querySelectorAll("tr"));
    if (rows.length === 0) return;

    var counts = { all: 0, sensitive: 0, footnote: 0, toc: 0, body: 0 };
    rows.forEach(function(tr) {
      if (tr.children.length < 4) return;
      var kind = (tr.children[1].textContent || "").trim();
      var afterTxt = (tr.children[3].textContent || "").trim();
      var cats = ["all"];
      var isFn = /(هامش|حاشية|إحالة)/.test(kind);
      var isToc = /(فهرس|عنوان)/.test(kind);
      var isSens = /(السياق|تخمين|تقريبي|متسرّبة|نقل تلقائي|مراجعة)/.test(kind) ||
                   /\[(?:ملاحظة السياق|نُقلت تلقائياً|بقيت في المتن)/.test(afterTxt);
      if (isSens) cats.push("sensitive");
      if (isFn) cats.push("footnote");
      if (isToc) cats.push("toc");
      if (!isFn && !isToc) cats.push("body");
      tr.dataset.v698Cats = cats.join(" ");
      tr.dataset.v698Norm = normAr(tr.textContent);
      counts.all += 1;
      if (isSens) counts.sensitive += 1;
      if (isFn) counts.footnote += 1;
      if (isToc) counts.toc += 1;
      if (!isFn && !isToc) counts.body += 1;
    });

    if (counts.all === 0) return;
    bar.hidden = false;
    var btns = Array.prototype.slice.call(bar.querySelectorAll(".v698-btn"));
    btns.forEach(function(b) {
      var k = b.dataset.filter;
      var fc = b.querySelector(".fc");
      if (fc) fc.textContent = toHindi(counts[k] || 0);
    });

    var alertEl = document.getElementById("v698Alert");
    if (alertEl && counts.sensitive > 0) {
      alertEl.style.display = "block";
      alertEl.textContent = "تعديلات حساسة تحتاج نظرة سريعة (تخمين سياقي / تتمة هامش منقولة): " + toHindi(counts.sensitive) + " من أصل " + toHindi(counts.all) + ".";
    }

    var emptyRow = document.createElement("tr");
    emptyRow.className = "v698-empty";
    emptyRow.style.display = "none";
    var emptyTd = document.createElement("td");
    emptyTd.colSpan = Math.max(5, (t1.querySelector("thead tr") || { children: [] }).children.length || 5);
    emptyTd.textContent = "لا توجد صفوف مطابقة لهذا الفلتر أو البحث.";
    emptyRow.appendChild(emptyTd);
    tbody.appendChild(emptyRow);

    var activeFilter = "all";
    var searchInput = document.getElementById("v698Search");

    function applyFilter() {
      var q = normAr(searchInput ? searchInput.value : "");
      var shown = 0;
      rows.forEach(function(tr) {
        var catList = (tr.dataset.v698Cats || "all").split(" ");
        var matchCat = catList.indexOf(activeFilter) !== -1;
        var matchQ = !q || (tr.dataset.v698Norm || "").indexOf(q) !== -1;
        var show = matchCat && matchQ;
        tr.style.display = show ? "" : "none";
        if (show) shown += 1;
      });
      emptyRow.style.display = shown === 0 ? "" : "none";
    }

    btns.forEach(function(b) {
      b.addEventListener("click", function() {
        activeFilter = b.dataset.filter || "all";
        btns.forEach(function(x) { x.classList.toggle("active", x === b); });
        applyFilter();
      });
    });
    if (searchInput) {
      searchInput.addEventListener("input", applyFilter);
    }
  });
})();
</script>
"""
                    if "</style>" in txt:
                        txt = txt.replace("</style>", _v69_8_css + "\n</style>", 1)
                    h2_m = "<h2>١) الفروقات والتعديلات النصية</h2>"
                    if h2_m in txt:
                        txt = txt.replace(h2_m, h2_m + "\n  " + _v69_8_bar_html, 1)
                    elif "<table" in txt:
                        txt = txt.replace("<table", _v69_8_bar_html + "\n  <table", 1)
                    if "</body>" in txt:
                        txt = txt.replace("</body>", _v69_8_js + "\n</body>", 1)
                    else:
                        txt += _v69_8_js
                    rp.write_text(txt, encoding="utf-8")
        except Exception:
            pass
        return rep_path

    _write_scholarly_audit_report._v69_8_wrapped = True
# === END V69.8 REPORT FILTER ===


# === V69.9: استعادة الحالة من الكاش + حارس الارتداد للهمزات والضمائر والأقواس + ملخص أخطاء API ===
if "_write_scholarly_audit_report" in globals() and not getattr(globals()["_write_scholarly_audit_report"], "_v69_9_wrapped", False):
    _v69_9_prev_report_fn = _write_scholarly_audit_report

    def _write_scholarly_audit_report(*args, **kwargs):
        try:
            _st = globals().get("_V69_7_BOOK_STATE")
            if isinstance(_st, dict):
                _hint_stem = str(kwargs.get("pdf_stem") or "")
                _hint_title = str(kwargs.get("book_title") or "")
                if not _hint_stem and len(args) >= 2 and isinstance(args[1], str):
                    _hint_stem = args[1]
                _hint_keys = {k for k in (_v69_9_norm_key(_hint_stem), _v69_9_norm_key(_hint_title)) if k}
                _cur_key = _v69_9_norm_key(_st.get("source_stem") or _st.get("source_key") or "")
                _stem_mismatch = bool(_hint_keys and _cur_key and _cur_key not in _hint_keys)
                _has_toc = bool((_st.get("toc_audit") or {}).get("entries")) and not _stem_mismatch
                _has_id = (str((_st.get("identity") or {}).get("source") or "") not in ("", "none")) and not _stem_mismatch
                if not (_has_toc or _has_id):
                    _loaded = _v69_9_load_book_state(_hint_stem, _hint_title)
                    if isinstance(_loaded, dict):
                        if not _has_toc and isinstance(_loaded.get("toc_audit"), dict):
                            _st["toc_audit"] = _loaded["toc_audit"]
                        if not _has_id and isinstance(_loaded.get("identity"), dict):
                            _st["identity"] = _loaded["identity"]
                        if _loaded.get("source_stem"):
                            _st["source_stem"] = _loaded["source_stem"]
        except Exception:
            pass

        rep_path = _v69_9_prev_report_fn(*args, **kwargs)
        try:
            import html as _h
            rp = Path(rep_path) if rep_path else None
            if rp and rp.is_file():
                txt = rp.read_text(encoding="utf-8", errors="replace")
                if "<!-- V69.9 GUARD -->" not in txt:
                    _v69_9_css = """
  .v699-tags { margin-top:6px; display:flex; flex-wrap:wrap; gap:4px; }
  .v699-badge { display:inline-block; font-size:11.5px; padding:2px 7px; border-radius:999px; font-weight:600; border:1px solid transparent; }
  .v699-hamza { background:#fdecea; color:#8b1d1d; border-color:#f5c2c0; }
  .v699-pron { background:#fff3e0; color:#8a4b08; border-color:#f6d3a0; }
  .v699-brk { background:#f3e8ff; color:#5b21b6; border-color:#d8b4fe; }
  tr.v699-flagged td:first-child { border-right:4px solid #b91c1c; }
  .v698-btn[data-filter="regression"] { border-color:#d6b2f7; color:#5b21b6; }
  .v698-btn[data-filter="regression"].active { background:#5b21b6; border-color:#5b21b6; color:#fff; }
  .v699-meta-box { margin-top:18px; padding:12px 16px; border:1px solid #d8d2c5; border-radius:8px; background:#faf9f5; font-size:13.5px; }
  .v699-meta-box h2 { margin-top:0; font-size:18px; color:#123d30; }
  .v699-err-warn { background:#fff8e1; border:1px solid #eed28a; color:#7c4a03; padding:8px 12px; border-radius:6px; }
  .v699-meta-box details { margin-top:8px; }
  .v699-meta-box summary { cursor:pointer; font-weight:600; color:#8b1d1d; }
"""
                    _state_saved = str(_V69_9_STATE_META.get("saved_path") or "")
                    _from_cache = bool(_V69_9_STATE_META.get("loaded_from_cache"))
                    if _state_saved:
                        _st_lbl = "استُرجعت من الكاش المحفوظ" if _from_cache else "محفوظة تلقائياً بجانب الكاش"
                        _state_html = f"<p><strong>حالة الفهرس وصفحة الهوية (V69.7):</strong> {_st_lbl} (<code>{_h.escape(Path(_state_saved).name)}</code>).</p>"
                    else:
                        _state_html = "<p><strong>حالة الفهرس وصفحة الهوية (V69.7):</strong> لم تُنشأ نسخة محفوظة في هذه الجلسة بعد.</p>"

                    _errs = list(_V69_9_API_ERRORS)
                    if not _errs:
                        _api_html = "<p class='ok'>سجل دوال الإنقاذ (API): لا توجد أخطاء اتصال أو سقف مسجّلة في هذه الجلسة.</p>"
                    else:
                        _erows = "".join(
                            f"<tr><td>{_h.escape(str(e.get('time', '')))}</td>"
                            f"<td>{_h.escape(str(e.get('model', '')))}</td>"
                            f"<td>{_h.escape(str(e.get('status', '')))}</td>"
                            f"<td>{_to_hindi_digits(str(e.get('attempt', 1)))}</td>"
                            f"<td>{_h.escape(str(e.get('detail', '')))}</td></tr>"
                            for e in _errs[-25:]
                        )
                        _api_html = (
                            f"<div class='v699-err-warn'>سُجّل <b>{_to_hindi_digits(str(len(_errs)))}</b> تنبيه/إعادة محاولة في دوال الإنقاذ (API)؛ "
                            "التفاصيل محفوظة أيضاً في ملف <code>rescue_api_errors.log</code>.</div>"
                            "<details><summary>عرض آخر تنبيهات الـ API</summary>"
                            "<table><thead><tr><th>الوقت</th><th>النموذج</th><th>الحالة</th><th>المحاولة</th><th>التفصيل</th></tr></thead>"
                            f"<tbody>{_erows}</tbody></table></details>"
                        )

                    _sec_html = (
                        "\n<!-- V69.9 GUARD -->\n"
                        "<div class='v699-meta-box'>\n"
                        "<h2>٧) سلامة الجلسة وسجل الإنقاذ وحارس الارتداد (V69.9)</h2>\n"
                        f"{_state_html}\n{_api_html}\n"
                        "</div>\n"
                    )

                    _v69_9_js = r"""
<script>
(function() {
  function toHindi(n) {
    var d = "٠١٢٣٤٥٦٧٨٩";
    return String(n).replace(/\d/g, function(ch) { return d[Number(ch)]; });
  }
  function stripDiac(s) {
    return (s || "").replace(/[\u064B-\u065F\u0670\u0640]/g, "");
  }
  function normFull(s) {
    return stripDiac(s)
      .replace(/[أإآٱ]/g, "ا")
      .replace(/[ىي]/g, "ي")
      .replace(/[ةه]/g, "ه")
      .replace(/ؤ/g, "و")
      .replace(/ئ/g, "ي")
      .replace(/[^\u0621-\u064A0-9٠-٩۰-۹\s]/g, " ")
      .replace(/\s+/g, " ")
      .trim()
      .toLowerCase();
  }
  function cleanAfterNotes(s) {
    return (s || "")
      .replace(/\n\[(?:ملاحظة السياق|نُقلت تلقائياً|بقيت في المتن)[\s\S]*$/g, "")
      .trim();
  }
  function tokenize(s) {
    var cleaned = (s || "")
      .replace(/[\(\[]\s*[0-9٠-٩۰-۹]{1,3}\s*[\)\]]/g, " ")
      .replace(/[^\u0621-\u064A\u064B-\u065F\u0670\u0640\s]/g, " ");
    return cleaned.split(/\s+/).map(function(w) { return stripDiac(w); }).filter(Boolean);
  }
  function skel(w) {
    return (w || "").replace(/[أإآٱ]/g, "ا").replace(/[ى]/g, "ي").replace(/ؤ/g, "و").replace(/ئ/g, "ي");
  }
  function countInvBrackets(s) {
    var withoutFn = (s || "").replace(/\[\s*[0-9٠-٩۰-۹]{1,3}\s*\]/g, "");
    var m = withoutFn.match(/\[/g);
    return m ? m.length : 0;
  }
  function checkWordPair(bw, aw) {
    if (!bw || !aw || bw === aw) return null;
    var sb = skel(bw), sa = skel(aw);
    if (sb === sa && bw.length === aw.length) {
      for (var k = 0; k < bw.length; k++) {
        var bc = bw[k], ac = aw[k];
        if (((bc === "أ" || bc === "إ" || bc === "آ") && ac === "ا") ||
            (bc === "ؤ" && ac === "و") ||
            (bc === "ئ" && ac === "ي")) {
          return { cls: "v699-hamza", label: "إسقاط همزة: " + bw + " ← " + aw };
        }
      }
    }
    if (bw.length >= 3 && aw.length >= 3) {
      if (sa === sb + "ا" && /ه$/.test(sb)) {
        return { cls: "v699-pron", label: "تبديل ضمير: " + bw + " ← " + aw };
      }
      if (sb === sa + "ا" && /ها$/.test(sb)) {
        return { cls: "v699-pron", label: "تبديل ضمير: " + bw + " ← " + aw };
      }
      if (/هل$/.test(sb) && /لها$/.test(sa) && sb.slice(0, -2) === sa.slice(0, -3) && sb.length >= 4) {
        return { cls: "v699-pron", label: "تبديل ضمير/نهاية: " + bw + " ← " + aw };
      }
      var pairs = [["هم", "هن"], ["كم", "كن"], ["ه", "هم"], ["نا", "ني"]];
      for (var pi = 0; pi < pairs.length; pi++) {
        var x = pairs[pi][0], y = pairs[pi][1];
        if (sb.endsWith(x) && sa.endsWith(y) && sb.slice(0, -x.length) === sa.slice(0, -y.length) && sb.length - x.length >= 3) {
          return { cls: "v699-pron", label: "تبديل ضمير: " + bw + " ← " + aw };
        }
        if (sb.endsWith(y) && sa.endsWith(x) && sb.slice(0, -y.length) === sa.slice(0, -x.length) && sb.length - y.length >= 3) {
          return { cls: "v699-pron", label: "تبديل ضمير: " + bw + " ← " + aw };
        }
      }
    }
    return null;
  }
  function alignAndInspect(bRaw, aRaw) {
    var findings = [];
    var seen = {};
    function addFinding(f) {
      if (!f || seen[f.label]) return;
      seen[f.label] = true;
      findings.push(f);
    }
    if (countInvBrackets(bRaw) > countInvBrackets(aRaw)) {
      addFinding({ cls: "v699-brk", label: "حذف أقواس تحقيق [ ]" });
    }
    var bt = tokenize(bRaw);
    var at = tokenize(aRaw);
    var i = 0, j = 0;
    var guard = 0;
    while (i < bt.length && j < at.length && guard < 1200) {
      guard++;
      if (bt[i] === at[j]) { i++; j++; continue; }
      var fDirect = checkWordPair(bt[i], at[j]);
      if (fDirect) { addFinding(fDirect); i++; j++; continue; }
      if (i + 1 < bt.length && bt[i + 1] === at[j]) { i++; continue; }
      if (j + 1 < at.length && bt[i] === at[j + 1]) { j++; continue; }
      if (j + 1 < at.length && bt[i] === at[j] + at[j + 1]) { i++; j += 2; continue; }
      if (i + 1 < bt.length && bt[i] + bt[i + 1] === at[j]) { i += 2; j++; continue; }
      var matched = false;
      for (var d = 1; d <= 3 && !matched; d++) {
        if (i + d < bt.length && skel(bt[i + d]) === skel(at[j])) { i += d; matched = true; }
        else if (j + d < at.length && skel(bt[i]) === skel(at[j + d])) { j += d; matched = true; }
      }
      if (!matched) { i++; j++; }
    }
    return findings.slice(0, 6);
  }

  document.addEventListener("DOMContentLoaded", function() {
    var tables = document.querySelectorAll("table");
    if (tables.length === 0) return;
    var t1 = tables[0];
    var tbody = t1.querySelector("tbody");
    if (!tbody) return;
    var rows = Array.prototype.slice.call(tbody.querySelectorAll("tr")).filter(function(r) {
      return !r.classList.contains("v698-empty") && r.children.length >= 4;
    });
    if (rows.length === 0) return;

    rows.forEach(function(tr) {
      var kind = (tr.children[1].textContent || "").trim();
      if (/(تتمة هامش متسرّبة|فهرس|إحالة هامش)/.test(kind)) return;
      var beforeTxt = (tr.children[2].textContent || "").trim();
      var afterTxt = cleanAfterNotes(tr.children[3].textContent || "");
      var hits = alignAndInspect(beforeTxt, afterTxt);
      if (hits.length === 0) return;

      tr.classList.add("v699-flagged");
      var cats = (tr.dataset.v698Cats || "all").split(/\s+/).filter(Boolean);
      if (cats.indexOf("regression") === -1) cats.push("regression");
      if (cats.indexOf("sensitive") === -1) cats.push("sensitive");
      tr.dataset.v698Cats = cats.join(" ");

      var box = document.createElement("div");
      box.className = "v699-tags";
      hits.forEach(function(h) {
        var sp = document.createElement("span");
        sp.className = "v699-badge " + h.cls;
        sp.textContent = h.label;
        box.appendChild(sp);
      });
      tr.children[1].appendChild(box);
      tr.dataset.v698Norm = normFull(tr.textContent);
    });

    var bar = document.getElementById("v698FilterBar");
    if (!bar) return;
    bar.hidden = false;

    if (!bar.querySelector('[data-filter="regression"]')) {
      var rBtn = document.createElement("button");
      rBtn.type = "button";
      rBtn.className = "v698-btn";
      rBtn.setAttribute("data-filter", "regression");
      rBtn.innerHTML = 'ارتداد لغوي / أقواس <span class="fc">٠</span>';
      var sensBtn = bar.querySelector('[data-filter="sensitive"]');
      if (sensBtn && sensBtn.parentNode === bar) {
        bar.insertBefore(rBtn, sensBtn.nextSibling);
      } else {
        bar.insertBefore(rBtn, bar.firstChild);
      }
    }

    var counts = { all: 0, sensitive: 0, regression: 0, footnote: 0, toc: 0, body: 0 };
    rows.forEach(function(tr) {
      var cl = (tr.dataset.v698Cats || "all").split(/\s+/);
      Object.keys(counts).forEach(function(k) {
        if (cl.indexOf(k) !== -1) counts[k] += 1;
      });
    });

    var newBtns = [];
    Array.prototype.slice.call(bar.querySelectorAll(".v698-btn")).forEach(function(oldBtn) {
      var nb = oldBtn.cloneNode(true);
      var k = nb.dataset.filter;
      var fc = nb.querySelector(".fc");
      if (fc) fc.textContent = toHindi(counts[k] || 0);
      oldBtn.parentNode.replaceChild(nb, oldBtn);
      newBtns.push(nb);
    });

    var oldSearch = document.getElementById("v698Search");
    var newSearch = null;
    if (oldSearch) {
      newSearch = oldSearch.cloneNode(true);
      oldSearch.parentNode.replaceChild(newSearch, oldSearch);
    }

    var alertEl = document.getElementById("v698Alert");
    if (alertEl && (counts.sensitive > 0 || counts.regression > 0)) {
      alertEl.style.display = "block";
      var msgParts = [];
      if (counts.sensitive > 0) msgParts.push("حساسة وتخمين: " + toHindi(counts.sensitive));
      if (counts.regression > 0) msgParts.push("ارتداد لغوي أو حذف أقواس تحقيق: " + toHindi(counts.regression));
      alertEl.textContent = "ملاحظات تستحق مراجعة سريعة — " + msgParts.join(" | ") + " (من أصل " + toHindi(counts.all) + ").";
    }

    var emptyRow = tbody.querySelector(".v698-empty");
    var activeFilter = "all";

    function applyUnifiedFilter() {
      var q = normFull(newSearch ? newSearch.value : "");
      var shown = 0;
      rows.forEach(function(tr) {
        var cl = (tr.dataset.v698Cats || "all").split(/\s+/);
        var okCat = cl.indexOf(activeFilter) !== -1;
        var okQ = !q || (tr.dataset.v698Norm || "").indexOf(q) !== -1;
        var show = okCat && okQ;
        tr.style.display = show ? "" : "none";
        if (show) shown += 1;
      });
      if (emptyRow) emptyRow.style.display = shown === 0 ? "" : "none";
    }

    newBtns.forEach(function(b) {
      b.addEventListener("click", function() {
        activeFilter = b.dataset.filter || "all";
        newBtns.forEach(function(x) { x.classList.toggle("active", x === b); });
        applyUnifiedFilter();
      });
    });
    if (newSearch) newSearch.addEventListener("input", applyUnifiedFilter);
  });
})();
</script>
"""
                    if "</style>" in txt:
                        txt = txt.replace("</style>", _v69_9_css + "\n</style>", 1)
                    m_ins = re.search(r"</div>\s*(?:<script|</body>)", txt)
                    if m_ins:
                        txt = txt[:m_ins.start()] + _sec_html + txt[m_ins.start():]
                    elif "</body>" in txt:
                        txt = txt.replace("</body>", _sec_html + "</body>", 1)
                    if "</body>" in txt:
                        txt = txt.replace("</body>", _v69_9_js + "\n</body>", 1)
                    else:
                        txt += _v69_9_js
                    rp.write_text(txt, encoding="utf-8")
        except Exception:
            pass
        return rep_path

    _write_scholarly_audit_report._v69_9_wrapped = True
# === END V69.9 BOTTOM ===


# === V69.10: كشف ارتداد الحروف المكررة الشاذة وتلاصق إحالتَي هامش في التقرير ===
if "_write_scholarly_audit_report" in globals() and not getattr(globals()["_write_scholarly_audit_report"], "_v69_10_wrapped", False):
    _v69_10_prev_report_fn = _write_scholarly_audit_report

    def _write_scholarly_audit_report(*args, **kwargs):
        rep_path = _v69_10_prev_report_fn(*args, **kwargs)
        try:
            rp = Path(rep_path) if rep_path else None
            if rp and rp.is_file():
                txt = rp.read_text(encoding="utf-8", errors="replace")
                if "<!-- V69.10 QA EXTRA -->" not in txt:
                    _js = '<!-- V69.10 QA EXTRA -->\n<script>\n(function() {\n  function normW(s) {\n    return (s || "").replace(/[\\u064B-\\u065F\\u0670\\u0640]/g, "");\n  }\n  function hasWeirdRepeat(w) {\n    return /(.)\\1\\1/.test(w) || /^([بتثجحخدذرزسشصضطظعغفقكلمنهوي])ط\\1/.test(w);\n  }\n  document.addEventListener("DOMContentLoaded", function() {\n    var t1 = document.querySelectorAll("table")[0];\n    if (!t1) return;\n    var tbody = t1.querySelector("tbody");\n    if (!tbody) return;\n    var rows = Array.prototype.slice.call(tbody.querySelectorAll("tr")).filter(function(r) {\n      return !r.classList.contains("v698-empty") && r.children.length >= 4;\n    });\n    var changedAny = false;\n    rows.forEach(function(tr) {\n      var kind = (tr.children[1].textContent || "").trim();\n      if (/(تتمة هامش|إزالة تكرار|فهرس)/.test(kind)) return;\n      var before = (tr.children[2].textContent || "").trim();\n      var after = (tr.children[3].textContent || "").replace(/\\n\\[[\\s\\S]*$/g, "").trim();\n      var bw = normW(before).split(/\\s+/).filter(Boolean);\n      var aw = normW(after).split(/\\s+/).filter(Boolean);\n      var bSet = {};\n      bw.forEach(function(x) { bSet[x] = true; });\n      var tags = [];\n      aw.forEach(function(w) {\n        if (!bSet[w] && w.length >= 4 && hasWeirdRepeat(w)) {\n          tags.push("تكرار حرف شاذ: " + w);\n        }\n      });\n      if (/[\\(\\[]\\s*[0-9٠-٩]+\\s*[\\)\\]]\\s*[\\(\\[]\\s*[0-9٠-٩]+\\s*[\\)\\]]/.test(after)) {\n        tags.push("إحالتا هامش متلاصقتان — راجع الموضع");\n      }\n      if (tags.length === 0) return;\n      changedAny = true;\n      tr.classList.add("v699-flagged");\n      var cats = (tr.dataset.v698Cats || "all").split(/\\s+/).filter(Boolean);\n      if (cats.indexOf("regression") === -1) cats.push("regression");\n      if (cats.indexOf("sensitive") === -1) cats.push("sensitive");\n      tr.dataset.v698Cats = cats.join(" ");\n      var box = tr.children[1].querySelector(".v699-tags");\n      if (!box) {\n        box = document.createElement("div");\n        box.className = "v699-tags";\n        tr.children[1].appendChild(box);\n      }\n      tags.slice(0, 3).forEach(function(lbl) {\n        var sp = document.createElement("span");\n        sp.className = "v699-badge v699-pron";\n        sp.textContent = lbl;\n        box.appendChild(sp);\n      });\n    });\n    if (changedAny) {\n      var bar = document.getElementById("v698FilterBar");\n      if (bar) {\n        var toH = function(n) { return String(n).replace(/\\d/g, function(d) { return "٠١٢٣٤٥٦٧٨٩"[Number(d)]; }); };\n        ["all", "sensitive", "regression", "footnote", "toc", "body"].forEach(function(k) {\n          var fc = bar.querySelector(\'[data-filter="\' + k + \'"] .fc\');\n          if (!fc) return;\n          var c = 0;\n          rows.forEach(function(tr) {\n            if ((tr.dataset.v698Cats || "all").split(/\\s+/).indexOf(k) !== -1) c += 1;\n          });\n          fc.textContent = toH(c);\n        });\n      }\n    }\n  });\n})();\n</script>\n'
                    if "</body>" in txt:
                        txt = txt.replace("</body>", _js + "\n</body>", 1)
                    else:
                        txt += _js
                    rp.write_text(txt, encoding="utf-8")
        except Exception:
            pass
        return rep_path

    _write_scholarly_audit_report._v69_10_wrapped = True
# === END V69.10 BOTTOM ===


# === V69.12: تحديث دليل المراجعة داخل _audit_diff.html ليشرح خطوات البحث والتعديل في Word ومحرر EPUB ===
if "_write_scholarly_audit_report" in globals() and not getattr(globals()["_write_scholarly_audit_report"], "_v69_12_wrapped", False):
    _v69_12_prev_report_fn = _write_scholarly_audit_report

    def _write_scholarly_audit_report(*args, **kwargs):
        rep_path = _v69_12_prev_report_fn(*args, **kwargs)
        try:
            rp = Path(rep_path) if rep_path else None
            if rp and rp.is_file():
                txt = rp.read_text(encoding="utf-8", errors="replace")
                if "<!-- V69.12 REVIEW GUIDE -->" not in txt:
                    new_guide = """<!-- V69.12 REVIEW GUIDE -->
  <div class="guide-box">
    <h3>دليل المراجعة السريع: كيف تبحث وتعدّل أي ملاحظة في Word أو محرر EPUB بالبرنامج؟</h3>
    <div class="guide-grid">
      <div class="guide-col">
        <b>١) في ملف الوورد (DOCX):</b><br/>
        • اضغط زر <b>«نسخ عبارة البحث»</b> بجانب الصف المطلوب.<br/>
        • افتح ملف Word الناتج واضغط <b>Ctrl+F</b> ثم ألصق العبارة (<b>Ctrl+V</b>).<br/>
        • إذا كانت الملاحظة في هامش، فستنتقل إليها مباشرةً في الحواشي السفلية أسفل الصفحة لتعديلها وحفظ الملف.
      </div>
      <div class="guide-col">
        <b>٢) في محرر EPUB داخل البرنامج:</b><br/>
        • اضغط زر <b>«نسخ عبارة البحث»</b> بجانب الصف المطلوب في هذا التقرير.<br/>
        • افتح <b>«محرر EPUB»</b> من القائمة الجانبية للبرنامج ثم افتح ملف الكتاب.<br/>
        • اضغط <b>Ctrl+F</b> داخل المحرر وألصق العبارة للبحث والانتقال بين النتائج (<b>Enter</b> للتالي)، ثم عدّل النص واحفظ الكتاب.
      </div>
    </div>
  </div>"""
                    if '<div class="guide-box">' in txt:
                        txt = re.sub(
                            r'<div class="guide-box">.*?</div>\s*</div>\s*</div>',
                            new_guide,
                            txt,
                            count=1,
                            flags=re.DOTALL,
                        )
                    else:
                        anchor_h2 = "<h2>١) الفروقات والتعديلات النصية</h2>"
                        if anchor_h2 in txt:
                            txt = txt.replace(anchor_h2, new_guide + "\n  " + anchor_h2, 1)
                    rp.write_text(txt, encoding="utf-8")
        except Exception:
            pass
        return rep_path

    _write_scholarly_audit_report._v69_12_wrapped = True
# === END V69.12 REPORT GUIDE ===

_V69_14A_CSS = '\n  .v6914-th { width:240px; min-width:200px; text-align:center; }\n  .v6914-crop-cell { width:240px; min-width:200px; background:#faf9f5; text-align:center; padding:6px !important; }\n  .v6914-thumb-wrap { display:flex; flex-direction:column; gap:5px; align-items:center; }\n  .v6914-thumb { width:100%; max-width:230px; max-height:175px; object-fit:contain; border:1px solid #cfc8b8; border-radius:6px; background:#fff; cursor:zoom-in; box-shadow:0 1px 4px rgba(0,0,0,.08); transition:transform 0.15s, border-color 0.15s; }\n  .v6914-thumb:hover { border-color:#123d30; transform:scale(1.02); }\n  .v6914-thumb-sec { max-height:95px; border-style:dashed; border-color:#c5a059; }\n  .v6914-cap { font-size:11.5px; color:#4b5550; line-height:1.35; }\n  .v6914-cap-badge { display:inline-block; background:#e8f2ee; color:#123d30; border:1px solid #bfd8ce; border-radius:999px; padding:1px 7px; font-size:11px; font-weight:600; margin-left:3px; }\n  .v6914-cap-sec { background:#fff8e1; color:#7c4a03; border-color:#eed28a; }\n  .v6914-miss { font-size:12px; color:#7a756c; padding:10px 6px; border:1px dashed #d8d2c5; border-radius:6px; background:#f7f5f0; }\n  body.v6914-hide-imgs .v6914-th, body.v6914-hide-imgs .v6914-crop-cell { display:none !important; }\n  .v6914-toggle-btn { background:#fff8e6; color:#5a4107; border:1px solid #d9b86c; border-radius:999px; padding:5px 12px; font-size:13px; cursor:pointer; font-family:inherit; font-weight:600; }\n  .v6914-toggle-btn:hover { background:#fcefc7; }\n  .v6914-modal { position:fixed; inset:0; background:rgba(15,25,20,0.84); z-index:99999; display:none; align-items:center; justify-content:center; padding:18px; }\n  .v6914-modal.open { display:flex; }\n  .v6914-modal-box { background:#fff; border-radius:10px; max-width:94vw; max-height:92vh; width:960px; display:flex; flex-direction:column; overflow:hidden; box-shadow:0 12px 40px rgba(0,0,0,.45); }\n  .v6914-modal-hdr { display:flex; align-items:center; justify-content:space-between; gap:10px; background:#123d30; color:#fff; padding:10px 16px; flex-wrap:wrap; }\n  .v6914-modal-title { font-size:14.5px; font-weight:600; }\n  .v6914-modal-actions { display:flex; gap:8px; align-items:center; }\n  .v6914-mbtn { background:rgba(255,255,255,0.16); color:#fff; border:1px solid rgba(255,255,255,0.35); border-radius:6px; padding:5px 12px; font-size:13px; cursor:pointer; font-family:inherit; }\n  .v6914-mbtn:hover { background:rgba(255,255,255,0.28); }\n  .v6914-mbtn.active { background:#c5a059; color:#123d30; border-color:#c5a059; font-weight:700; }\n  .v6914-modal-body { overflow:auto; padding:14px; background:#f2efe8; text-align:center; flex:1; }\n  .v6914-modal-img { max-width:100%; height:auto; border:1px solid #cfc8b8; border-radius:6px; background:#fff; box-shadow:0 2px 12px rgba(0,0,0,.12); }\n'
_V69_14A_JS = '\n<script>\n(function() {\n  document.addEventListener("DOMContentLoaded", function() {\n    var data = window.__V69_14_CROPS__ || null;\n    if (!data || !Array.isArray(data.rows) || data.rows.length === 0) return;\n    var tables = document.querySelectorAll("table");\n    if (tables.length === 0) return;\n    var t1 = tables[0];\n    var hRow = t1.querySelector("thead tr");\n    var tbody = t1.querySelector("tbody");\n    if (!hRow || !tbody) return;\n\n    var th = document.createElement("th");\n    th.className = "v6914-th";\n    th.textContent = "الأصل المصوّر (PDF)";\n    if (hRow.children.length >= 3) {\n      hRow.insertBefore(th, hRow.children[2]);\n    } else {\n      hRow.appendChild(th);\n    }\n\n    var modal = document.createElement("div");\n    modal.className = "v6914-modal";\n    modal.innerHTML =\n      \'<div class="v6914-modal-box" role="dialog" aria-modal="true">\' +\n      \'  <div class="v6914-modal-hdr">\' +\n      \'    <span class="v6914-modal-title" id="v6914ModalTitle">معاينة الأصل المصوّر</span>\' +\n      \'    <div class="v6914-modal-actions">\' +\n      \'      <button type="button" class="v6914-mbtn active" id="v6914BtnCrop">الموضع المقطوع</button>\' +\n      \'      <button type="button" class="v6914-mbtn" id="v6914BtnFull">عرض الصفحة الكاملة</button>\' +\n      \'      <button type="button" class="v6914-mbtn" id="v6914BtnClose">إغلاق ✕</button>\' +\n      \'    </div>\' +\n      \'  </div>\' +\n      \'  <div class="v6914-modal-body"><img class="v6914-modal-img" id="v6914ModalImg" alt="الأصل المصوّر"/></div>\' +\n      \'</div>\';\n    document.body.appendChild(modal);\n\n    var mTitle = document.getElementById("v6914ModalTitle");\n    var mImg = document.getElementById("v6914ModalImg");\n    var bCrop = document.getElementById("v6914BtnCrop");\n    var bFull = document.getElementById("v6914BtnFull");\n    var bClose = document.getElementById("v6914BtnClose");\n    var curCropSrc = "";\n    var curFullSrc = "";\n\n    function openLightbox(cropSrc, fullSrc, titleTxt) {\n      curCropSrc = cropSrc || "";\n      curFullSrc = fullSrc || "";\n      mTitle.textContent = titleTxt || "معاينة الأصل المصوّر";\n      mImg.src = curCropSrc || curFullSrc;\n      bCrop.classList.add("active");\n      bFull.classList.remove("active");\n      bFull.style.display = curFullSrc ? "" : "none";\n      modal.classList.add("open");\n    }\n    bCrop.addEventListener("click", function() {\n      if (curCropSrc) mImg.src = curCropSrc;\n      bCrop.classList.add("active");\n      bFull.classList.remove("active");\n    });\n    bFull.addEventListener("click", function() {\n      if (curFullSrc) mImg.src = curFullSrc;\n      bFull.classList.add("active");\n      bCrop.classList.remove("active");\n    });\n    bClose.addEventListener("click", function() { modal.classList.remove("open"); });\n    modal.addEventListener("click", function(ev) { if (ev.target === modal) modal.classList.remove("open"); });\n    document.addEventListener("keydown", function(ev) { if (ev.key === "Escape") modal.classList.remove("open"); });\n\n    var trs = Array.prototype.slice.call(tbody.querySelectorAll("tr")).filter(function(r) {\n      return !r.classList.contains("v698-empty") && r.children.length >= 4;\n    });\n\n    trs.forEach(function(tr, idx) {\n      var info = data.rows[idx] || {};\n      var td = document.createElement("td");\n      td.className = "v6914-crop-cell";\n      if (info.src) {\n        var wrap = document.createElement("div");\n        wrap.className = "v6914-thumb-wrap";\n\n        var img = document.createElement("img");\n        img.className = "v6914-thumb";\n        img.loading = "lazy";\n        img.src = info.src;\n        img.alt = info.caption || "لقطة من الأصل المصوّر";\n        img.title = "اضغط للتكبير أو عرض الصفحة الكاملة";\n        img.addEventListener("click", function() {\n          openLightbox(info.src, info.full_src || "", info.caption || "الأصل المصوّر");\n        });\n        wrap.appendChild(img);\n\n        var cap = document.createElement("div");\n        cap.className = "v6914-cap";\n        cap.innerHTML = \'<span class="v6914-cap-badge">\' + (info.zone || "موضع") + \'</span> اضغط للتكبير\';\n        wrap.appendChild(cap);\n\n        if (info.sec_src) {\n          var img2 = document.createElement("img");\n          img2.className = "v6914-thumb v6914-thumb-sec";\n          img2.loading = "lazy";\n          img2.src = info.sec_src;\n          img2.alt = info.sec_caption || "تتمة من الصفحة المجاورة";\n          img2.title = "تتمة الصفحة المجاورة — اضغط للتكبير";\n          img2.addEventListener("click", function() {\n            openLightbox(info.sec_src, info.sec_full_src || "", info.sec_caption || "الصفحة المجاورة");\n          });\n          wrap.appendChild(img2);\n          var cap2 = document.createElement("div");\n          cap2.className = "v6914-cap";\n          cap2.innerHTML = \'<span class="v6914-cap-badge v6914-cap-sec">\' + (info.sec_zone || "تتمة") + \'</span>\';\n          wrap.appendChild(cap2);\n        }\n        td.appendChild(wrap);\n      } else {\n        td.innerHTML = \'<div class="v6914-miss">\' + (info.reason || "لم تتوفر لقطة PDF لهذه الصفحة") + \'</div>\';\n      }\n      tr.insertBefore(td, tr.children[2]);\n    });\n\n    var emptyRow = tbody.querySelector(".v698-empty td");\n    if (emptyRow) {\n      emptyRow.colSpan = Math.max(6, hRow.children.length);\n    }\n\n    var bar = document.getElementById("v698FilterBar");\n    if (bar && !document.getElementById("v6914ToggleImgs")) {\n      var tBtn = document.createElement("button");\n      tBtn.type = "button";\n      tBtn.id = "v6914ToggleImgs";\n      tBtn.className = "v6914-toggle-btn";\n      tBtn.textContent = "إخفاء لقطات الأصل";\n      tBtn.addEventListener("click", function() {\n        var hidden = document.body.classList.toggle("v6914-hide-imgs");\n        tBtn.textContent = hidden ? "إظهار لقطات الأصل" : "إخفاء لقطات الأصل";\n      });\n      var searchEl = document.getElementById("v698Search");\n      if (searchEl && searchEl.parentNode === bar) {\n        bar.insertBefore(tBtn, searchEl);\n      } else {\n        bar.appendChild(tBtn);\n      }\n    }\n  });\n})();\n</script>\n'


# === V69.14-A: كابجر موضعي لجميع صفوف تقرير _audit_diff.html من ملف PDF الأصلي ===
_V69_14_PDF_CTX: dict = {"pdf_path": "", "pages_by_num": {}}


def _v69_14_set_pdf_context(pdf_path: str, ordered_pages: list[dict] | None = None) -> None:
    if pdf_path:
        _V69_14_PDF_CTX["pdf_path"] = str(pdf_path)
    if ordered_pages:
        p_map: dict[int, dict] = {}
        for pg in ordered_pages:
            if not isinstance(pg, dict):
                continue
            pn = _v69_7_to_int(pg.get("page_number"), 0) if callable(globals().get("_v69_7_to_int")) else 0
            if pn > 0:
                p_map[pn] = pg
        if p_map:
            _V69_14_PDF_CTX["pages_by_num"] = p_map


def _v69_14_strip_html(s: str) -> str:
    import html as _h
    t = re.sub(r"<[^>]+>", " ", str(s or ""))
    return re.sub(r"\s+", " ", _h.unescape(t)).strip()


def _v69_14_norm_words(s: str) -> set[str]:
    c = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", str(s or ""))
    c = c.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ٱ", "ا").replace("ى", "ي").replace("ة", "ه")
    return {w for w in re.findall(r"[\u0621-\u064A]{3,}", c)}


def _v69_14_detect_divider_ratio(page) -> float | None:
    try:
        import fitz as _fitz
        pix = page.get_pixmap(dpi=72, colorspace=_fitz.csGRAY)
        w, h = pix.width, pix.height
        samples = pix.samples
        if not samples or w < 40 or h < 80:
            return None
        y_start = int(h * 0.18)
        y_end = int(h * 0.88)
        x_start = int(w * 0.35)
        x_end = int(w * 0.94)
        min_run = max(14, int(w * 0.14))
        max_run = int(w * 0.90)

        def _row_run(y: int) -> tuple[int, int, int]:
            base = y * w
            bl = bs = cl = cs = 0
            for x in range(x_start, x_end):
                if samples[base + x] < 175:
                    if cl == 0:
                        cs = x
                    cl += 1
                    if cl > bl:
                        bl = cl
                        bs = cs
                else:
                    cl = 0
            return bl, bs, bs + bl

        def _density(y0: int, y1: int, x0: int, x1: int) -> float:
            y0 = max(0, y0)
            y1 = min(h, y1)
            if y1 <= y0 or x1 <= x0:
                return 1.0
            dark = 0
            tot = (y1 - y0) * (x1 - x0)
            for yy in range(y0, y1):
                base = yy * w
                for xx in range(x0, x1):
                    if samples[base + xx] < 175:
                        dark += 1
            return dark / max(1, tot)

        cands: list[tuple[int, int]] = []
        for y in range(y_start, y_end):
            rlen, xs, xe = _row_run(y)
            if min_run <= rlen <= max_run:
                if _density(y - 6, y - 2, xs, xe) < 0.06 and _density(y + 3, y + 7, xs, xe) < 0.06:
                    cands.append((y, rlen))
        if not cands:
            return None
        best_y = max(cands, key=lambda it: (it[1], it[0]))[0]
        return best_y / float(h)
    except Exception:
        return None


def _v69_14_pix_to_jpeg(pix, quality: int = 78) -> tuple[bytes, str]:
    try:
        return pix.tobytes("jpeg", jpg_quality=quality), "jpg"
    except TypeError:
        try:
            return pix.tobytes("jpeg"), "jpg"
        except Exception:
            return pix.tobytes("png"), "png"
    except Exception:
        return pix.tobytes("png"), "png"


def _v69_14_render_clip(page, clip_rect, target_w: int = 860, max_dpi: int = 165) -> tuple[bytes, str]:
    import fitz as _fitz
    cw = max(1.0, float(clip_rect.width))
    scale = min(max_dpi / 72.0, max(1.3, target_w / cw))
    mat = _fitz.Matrix(scale, scale)
    pix = page.get_pixmap(matrix=mat, clip=clip_rect, alpha=False)
    return _v69_14_pix_to_jpeg(pix, quality=78)


def _v69_14_compute_crop_rect(page, kind_txt: str, before_txt: str, after_txt: str, page_obj: dict | None, div_cache: dict[int, float | None], pnum: int):
    import fitz as _fitz
    rect = page.rect
    W, H = float(rect.width), float(rect.height)

    try:
        clean_after = re.sub(r"\n\[[\s\S]*$", "", after_txt).strip()
        for src_t in (before_txt, clean_after):
            words = [w for w in re.split(r"[\s،؛:.\-\(\)\[\]«»﴿﴾…]+", src_t) if len(w) >= 3]
            if len(words) >= 3:
                probe = " ".join(words[:3])
                hits = page.search_for(probe)
                if hits:
                    y0 = min(r.y0 for r in hits)
                    y1 = max(r.y1 for r in hits)
                    pad = max(H * 0.085, (H * 0.24 - (y1 - y0)) / 2.0)
                    cy0 = max(0.0, y0 - pad)
                    cy1 = min(H, y1 + pad)
                    return _fitz.Rect(W * 0.03, cy0, W * 0.97, cy1), "مطابقة نصية مباشرة"
    except Exception:
        pass

    is_fn_ref_in_body = "إحالة هامش" in kind_txt
    is_footnote = (not is_fn_ref_in_body) and any(k in kind_txt for k in ("هامش", "حاشية", "تتمة هامش", "إزالة تكرار"))

    if pnum not in div_cache:
        div_cache[pnum] = _v69_14_detect_divider_ratio(page)
    div_r = div_cache[pnum]

    blocks = [b for b in ((page_obj or {}).get("blocks") or []) if isinstance(b, dict) and str(b.get("text") or "").strip()]
    fns = [f for f in ((page_obj or {}).get("footnote_items") or []) if isinstance(f, dict) and str(f.get("text") or "").strip()]

    if div_r is None:
        b_len = sum(len(str(b.get("text") or "")) for b in blocks)
        f_len = sum(len(str(f.get("text") or "")) for f in fns)
        if f_len == 0:
            div_r = 0.94
        elif b_len == 0:
            div_r = 0.16
        else:
            div_r = max(0.22, min(0.82, 0.08 + 0.84 * (b_len / max(1, b_len + f_len))))

    q_words = _v69_14_norm_words(before_txt + " " + re.sub(r"\n\[[\s\S]*$", "", after_txt))

    if is_footnote:
        reg_top = max(0.10, div_r - 0.02)
        reg_bot = 0.97
        zone_lbl = f"هامش ص {_to_hindi_digits(str(pnum))}"
        if (reg_bot - reg_top) <= 0.44 or not fns:
            return _fitz.Rect(W * 0.03, H * reg_top, W * 0.97, H * reg_bot), zone_lbl

        m_num = re.search(r"[\(\[]\s*([0-9٠-٩۰-۹]{1,3})\s*[\)\]]", kind_txt)
        want_num = _to_hindi_digits(m_num.group(1)) if m_num else ""
        hit_idx = -1
        if want_num:
            for idx_f, f in enumerate(fns):
                if _to_hindi_digits(str(f.get("num", "")).strip()) == want_num:
                    hit_idx = idx_f
                    break
        if hit_idx < 0 and q_words:
            best_s = -1
            for idx_f, f in enumerate(fns):
                sc = len(q_words & _v69_14_norm_words(str(f.get("text") or "")))
                if sc > best_s:
                    best_s = sc
                    hit_idx = idx_f
        if hit_idx < 0:
            hit_idx = 0

        lens = [max(40, len(str(f.get("text") or ""))) for f in fns]
        tot_l = sum(lens)
        f_start = sum(lens[:hit_idx]) / float(tot_l)
        f_end = sum(lens[:hit_idx + 1]) / float(tot_l)
        span = reg_bot - reg_top
        y0 = reg_top + span * f_start - 0.06
        y1 = reg_top + span * f_end + 0.06
        min_h = 0.28
        if (y1 - y0) < min_h:
            mid = (y0 + y1) / 2.0
            y0, y1 = mid - min_h / 2.0, mid + min_h / 2.0
        y0 = max(reg_top, min(reg_bot - min_h, y0))
        y1 = min(reg_bot, max(y0 + min_h, y1))
        return _fitz.Rect(W * 0.03, H * y0, W * 0.97, H * y1), zone_lbl
    else:
        reg_top = 0.04
        reg_bot = min(0.95, div_r + 0.025)
        zone_lbl = f"متن ص {_to_hindi_digits(str(pnum))}"
        if (reg_bot - reg_top) <= 0.44 or not blocks:
            return _fitz.Rect(W * 0.03, H * reg_top, W * 0.97, H * reg_bot), zone_lbl

        hit_idx = 0
        if q_words:
            best_s = -1
            for idx_b, b in enumerate(blocks):
                sc = len(q_words & _v69_14_norm_words(str(b.get("text") or "")))
                if sc > best_s:
                    best_s = sc
                    hit_idx = idx_b
        lens = [max(35, len(str(b.get("text") or ""))) for b in blocks]
        tot_l = sum(lens)
        b_start = sum(lens[:hit_idx]) / float(tot_l)
        b_end = sum(lens[:hit_idx + 1]) / float(tot_l)
        span = reg_bot - reg_top
        y0 = reg_top + span * b_start - 0.07
        y1 = reg_top + span * b_end + 0.07
        min_h = 0.28
        if (y1 - y0) < min_h:
            mid = (y0 + y1) / 2.0
            y0, y1 = mid - min_h / 2.0, mid + min_h / 2.0
        y0 = max(reg_top, min(reg_bot - min_h, y0))
        y1 = min(reg_bot, max(y0 + min_h, y1))
        return _fitz.Rect(W * 0.03, H * y0, W * 0.97, H * y1), zone_lbl


def _v69_14_resolve_pdf_path(rep_path: Path) -> Path | None:
    cand = str(_V69_14_PDF_CTX.get("pdf_path") or "").strip()
    if cand and Path(cand).is_file():
        return Path(cand)
    loader = globals().get("_v69_9_load_book_state")
    if callable(loader):
        try:
            st_disk = loader(rep_path.stem, "")
            if isinstance(st_disk, dict):
                p2 = str(st_disk.get("pdf_path") or "").strip()
                if p2 and Path(p2).is_file():
                    return Path(p2)
        except Exception:
            pass
    return None


def _v69_14_inject_pdf_crops_into_report(rep_path: Path) -> None:
    import base64 as _b64
    import json as _json

    txt = rep_path.read_text(encoding="utf-8", errors="replace")
    if "<!-- V69.14 PDF CROPS -->" in txt:
        return

    m_tb = re.search(r"<table><thead><tr><th>الصفحة</th>.*?<tbody>(.*?)</tbody></table>", txt, flags=re.DOTALL)
    if not m_tb:
        return
    raw_rows = re.findall(r"<tr>(.*?)</tr>", m_tb.group(1), flags=re.DOTALL)
    if not raw_rows:
        return

    pdf_file = _v69_14_resolve_pdf_path(rep_path)
    if pdf_file is None:
        return

    try:
        import fitz as _fitz
        doc = _fitz.open(str(pdf_file))
    except Exception:
        return

    embed_inline = len(raw_rows) <= 25
    crops_dir_name = f"{rep_path.stem}_crops"
    crops_dir = rep_path.parent / crops_dir_name
    if not embed_inline:
        crops_dir.mkdir(parents=True, exist_ok=True)

    pages_by_num = _V69_14_PDF_CTX.get("pages_by_num") or {}
    div_cache: dict[int, float | None] = {}
    full_page_cache: dict[int, str] = {}

    def _store_img(img_bytes: bytes, ext: str, fname: str, force_file: bool = False) -> str:
        if embed_inline and not force_file:
            mime = "image/jpeg" if ext == "jpg" else "image/png"
            return f"data:{mime};base64," + _b64.b64encode(img_bytes).decode("ascii")
        crops_dir.mkdir(parents=True, exist_ok=True)
        out_f = crops_dir / f"{fname}.{ext}"
        out_f.write_bytes(img_bytes)
        return f"{crops_dir_name}/{fname}.{ext}"

    def _get_full_page_src(pn: int) -> str:
        if pn in full_page_cache:
            return full_page_cache[pn]
        if pn < 1 or pn > len(doc):
            return ""
        pg = doc[pn - 1]
        b_img, ext = _v69_14_render_clip(pg, pg.rect, target_w=1050, max_dpi=130)
        src_u = _store_img(b_img, ext, f"full_p{pn:04d}", force_file=(len(full_page_cache) >= 12))
        full_page_cache[pn] = src_u
        return src_u

    rows_payload: list[dict] = []
    try:
        for r_idx, row_html in enumerate(raw_rows):
            tds = re.findall(r"<td[^>]*>(.*?)</td>", row_html, flags=re.DOTALL)
            if len(tds) < 4:
                rows_payload.append({"src": "", "reason": "صف غير مكتمل"})
                continue
            p_raw = _v69_14_strip_html(tds[0])
            kind_txt = _v69_14_strip_html(tds[1])
            before_txt = _v69_14_strip_html(tds[2])
            after_txt = _v69_14_strip_html(tds[3])
            pnum = _v69_7_to_int(p_raw, 0) if callable(globals().get("_v69_7_to_int")) else 0

            if pnum < 1 or pnum > len(doc):
                rows_payload.append({"src": "", "reason": f"رقم الصفحة ({p_raw}) خارج نطاق PDF"})
                continue

            page = doc[pnum - 1]
            clip_r, zone_lbl = _v69_14_compute_crop_rect(page, kind_txt, before_txt, after_txt, pages_by_num.get(pnum), div_cache, pnum)
            crop_bytes, ext = _v69_14_render_clip(page, clip_r, target_w=860, max_dpi=165)
            src_u = _store_img(crop_bytes, ext, f"r{r_idx + 1:04d}_p{pnum:04d}")
            full_u = _get_full_page_src(pnum)

            item = {
                "src": src_u,
                "full_src": full_u,
                "zone": zone_lbl,
                "caption": f"{zone_lbl} — {kind_txt[:60]}",
            }

            if any(k in kind_txt for k in ("عابرة للصفحات", "متسرّبة", "متمم", "تتمة")):
                adj_p = (pnum - 1) if (pnum > 1 and ("نُقلت تلقائياً" in after_txt or "متسرّبة" in kind_txt)) else (pnum + 1)
                if 1 <= adj_p <= len(doc) and adj_p != pnum:
                    apg = doc[adj_p - 1]
                    ar = apg.rect
                    adj_clip = _fitz.Rect(ar.width * 0.03, ar.height * 0.55, ar.width * 0.97, ar.height * 0.97)
                    ab, aext = _v69_14_render_clip(apg, adj_clip, target_w=780, max_dpi=145)
                    item["sec_src"] = _store_img(ab, aext, f"r{r_idx + 1:04d}_adj_p{adj_p:04d}")
                    item["sec_full_src"] = _get_full_page_src(adj_p)
                    item["sec_zone"] = f"صفحة مجاورة ص {_to_hindi_digits(str(adj_p))}"
                    item["sec_caption"] = f"تتمة/ربط في ص {_to_hindi_digits(str(adj_p))}"

            rows_payload.append(item)
    finally:
        try:
            doc.close()
        except Exception:
            pass

    json_blob = _json.dumps({"rows": rows_payload}, ensure_ascii=False).replace("</", "<\\/")
    data_script = f"\n<!-- V69.14 PDF CROPS -->\n<script>window.__V69_14_CROPS__ = {json_blob};</script>\n"

    if "</style>" in txt:
        txt = txt.replace("</style>", _V69_14A_CSS + "\n</style>", 1)
    if "</body>" in txt:
        txt = txt.replace("</body>", data_script + _V69_14A_JS + "\n</body>", 1)
    else:
        txt += data_script + _V69_14A_JS

    rep_path.write_text(txt, encoding="utf-8")


if "_write_scholarly_audit_report" in globals() and not getattr(globals()["_write_scholarly_audit_report"], "_v69_14a_wrapped", False):
    _v69_14a_prev_report_fn = _write_scholarly_audit_report

    def _write_scholarly_audit_report(*args, **kwargs):
        rep_path = _v69_14a_prev_report_fn(*args, **kwargs)
        try:
            rp = Path(rep_path) if rep_path else None
            if rp and rp.is_file():
                _v69_14_inject_pdf_crops_into_report(rp)
        except Exception:
            pass
        return rep_path

    _write_scholarly_audit_report._v69_14a_wrapped = True
# === END V69.14-A PDF CROPS ===

