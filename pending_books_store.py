import json
import os
import threading
import uuid
from datetime import date, datetime
from pathlib import Path

import fitz

STORE_FILE = Path(__file__).resolve().parent / "pending_books.json"
_LOCK = threading.RLock()
_AR_DIGITS_MAP = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def to_int_safe(val, default: int = 0) -> int:
    try:
        s = str(val).strip().translate(_AR_DIGITS_MAP)
        return int(s) if s else default
    except Exception:
        return default


def _today_str() -> str:
    return date.today().isoformat()


def _norm_key(p: str) -> str:
    return os.path.normcase(os.path.abspath(str(p).strip()))


def load_store() -> dict:
    with _LOCK:
        default = {
            "daily_limit": 150,
            "enforce_daily_limit": True,
            "daily_usage": {},
            "books": [],
        }
        if not STORE_FILE.is_file():
            return default
        try:
            data = json.loads(STORE_FILE.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return default
            data.setdefault("daily_limit", 150)
            data.setdefault("enforce_daily_limit", True)
            data.setdefault("daily_usage", {})
            data.setdefault("books", [])
            return data
        except Exception:
            return default


def save_store(data: dict) -> None:
    with _LOCK:
        tmp = STORE_FILE.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(STORE_FILE)


def get_daily_status() -> dict:
    with _LOCK:
        store = load_store()
        limit = max(1, to_int_safe(store.get("daily_limit", 150), 150))
        enforce = bool(store.get("enforce_daily_limit", True))
        used = max(0, to_int_safe(store.get("daily_usage", {}).get(_today_str(), 0), 0))
        remaining = max(0, limit - used)
        return {
            "limit": limit,
            "used": used,
            "remaining": remaining,
            "enforce": enforce,
        }


def set_daily_settings(limit: int, enforce: bool) -> None:
    with _LOCK:
        store = load_store()
        store["daily_limit"] = max(1, to_int_safe(limit, 150))
        store["enforce_daily_limit"] = bool(enforce)
        save_store(store)


def set_today_usage(value: int = 0) -> None:
    with _LOCK:
        store = load_store()
        usage = store.setdefault("daily_usage", {})
        usage[_today_str()] = max(0, to_int_safe(value, 0))
        save_store(store)


def add_today_usage(delta: int) -> None:
    if delta <= 0:
        return
    with _LOCK:
        store = load_store()
        usage = store.setdefault("daily_usage", {})
        today = _today_str()
        usage[today] = max(0, to_int_safe(usage.get(today, 0), 0)) + int(delta)
        save_store(store)


def get_pdf_total_pages(pdf_path: str) -> int:
    try:
        if not pdf_path or not Path(pdf_path).is_file():
            return 0
        doc = fitz.open(pdf_path)
        n = len(doc)
        doc.close()
        return n
    except Exception:
        return 0


def get_book_work_dir(output_dir: str | Path, pdf_path: str | Path) -> Path:
    import hashlib
    p = Path(pdf_path)
    try:
        sig = f"{p.name}|{p.stat().st_size}"
    except Exception:
        sig = str(p.name)
    bid = hashlib.sha1(sig.encode("utf-8")).hexdigest()[:10]
    return Path(output_dir) / "_work" / f"book_{bid}"


def scan_cache_stats(output_dir: str, pdf_path: str = "") -> dict:
    cache_dir = (
        get_book_work_dir(output_dir, pdf_path) / "json_cache"
        if pdf_path
        else Path(output_dir) / "_work" / "json_cache"
    )
    total_cached = 0
    api_cached = 0
    blank_cached = 0
    if cache_dir.is_dir():
        for f in cache_dir.glob("page_*.json"):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if data.get("v") in (2, 3) and (
                data.get("blocks")
                or data.get("footnotes")
                or data.get("page_type") == "blank"
            ):
                total_cached += 1
                if data.get("model_used") == "blank-skip":
                    blank_cached += 1
                else:
                    api_cached += 1
    return {
        "total_cached": total_cached,
        "api_cached": api_cached,
        "blank_cached": blank_cached,
    }


def upsert_pending_book(
    pdf_path: str,
    output_dir: str,
    total_pages: int | None = None,
    failed_count: int = 0,
    status_note: str = "",
) -> dict:
    with _LOCK:
        store = load_store()
        out_str = str(output_dir).strip()
        pdf_str = str(pdf_path).strip()
        out_key = _norm_key(out_str)
        pdf_key = _norm_key(pdf_str)
        stats = scan_cache_stats(out_str, pdf_str)
        if total_pages is None or total_pages <= 0:
            total_pages = get_pdf_total_pages(pdf_str)

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        existing = next(
            (
                b for b in store["books"]
                if _norm_key(b.get("output_dir", "")) == out_key
                and _norm_key(b.get("pdf_path", "")) == pdf_key
            ),
            None,
        )
        if existing is None:
            existing = {
                "id": uuid.uuid4().hex[:10],
                "title": Path(pdf_str).stem or "كتاب بدون عنوان",
                "pdf_path": pdf_str,
                "output_dir": out_str,
                "created_at": now_str,
            }
            store["books"].insert(0, existing)

        if total_pages > 0:
            existing["total_pages"] = total_pages
        existing["pdf_path"] = pdf_str
        existing["output_dir"] = out_str
        existing["title"] = Path(pdf_str).stem or existing.get("title", "كتاب")
        existing["cached_pages"] = stats["total_cached"]
        existing["api_pages"] = stats["api_cached"]
        existing["blank_pages"] = stats["blank_cached"]
        existing["failed_count"] = int(failed_count)
        if status_note:
            existing["status_note"] = status_note
        existing["updated_at"] = now_str
        save_store(store)
        return dict(existing)


def remove_pending_book(book_id_or_out: str, pdf_path: str = "") -> None:
    with _LOCK:
        store = load_store()
        target_key = _norm_key(book_id_or_out)
        pdf_key = _norm_key(pdf_path) if pdf_path else ""
        kept = []
        for b in store["books"]:
            if b.get("id") == book_id_or_out:
                continue
            same_out = _norm_key(b.get("output_dir", "")) == target_key
            if pdf_key:
                if same_out and _norm_key(b.get("pdf_path", "")) == pdf_key:
                    continue
            elif same_out:
                continue
            kept.append(b)
        store["books"] = kept
        save_store(store)


def list_pending_books(rescan: bool = True) -> list[dict]:
    with _LOCK:
        store = load_store()
        books = store.get("books", [])
        changed = False
        if rescan:
            for b in books:
                stats = scan_cache_stats(b.get("output_dir", ""), b.get("pdf_path", ""))
                if (
                    b.get("cached_pages") != stats["total_cached"]
                    or b.get("api_pages") != stats["api_cached"]
                    or b.get("blank_pages") != stats["blank_cached"]
                ):
                    b["cached_pages"] = stats["total_cached"]
                    b["api_pages"] = stats["api_cached"]
                    b["blank_pages"] = stats["blank_cached"]
                    changed = True
                if not b.get("total_pages"):
                    tp = get_pdf_total_pages(b.get("pdf_path", ""))
                    if tp > 0:
                        b["total_pages"] = tp
                        changed = True
            if changed:
                save_store(store)
        return list_translation_jobs() + [dict(b) for b in books]

TRANSLATION_WORK_DIR = (
    Path(os.environ.get("LOCALAPPDATA", ""))
    / "ArabicBookStudio"
    / "_translation_work"
)
TRANSLATION_JOBS_FILE = TRANSLATION_WORK_DIR / "jobs.json"


def list_translation_jobs() -> list[dict]:
    if not TRANSLATION_JOBS_FILE.is_file():
        return []
    try:
        raw = json.loads(TRANSLATION_JOBS_FILE.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return []
    except Exception:
        return []
    out = []
    for j in raw:
        status = j.get("status", "in_progress")
        done = int(j.get("done_chunks", 0) or 0)
        total = int(j.get("total_chunks", 0) or 0)
        if status == "done" or (total > 0 and done >= total):
            continue
        fp = str(j.get("file_path", "")).strip()
        if not fp:
            continue
        title = Path(fp).stem or "كتاب مترجم"
        out.append({
            "id": f"trans:{hash(fp) & 0xFFFFFFFF:x}",
            "kind": "translation",
            "title": f"[ترجمة] {title}",
            "pdf_path": fp,
            "output_dir": str(Path(fp).parent),
            "cached_pages": done,
            "total_pages": total,
            "api_pages": done,
            "blank_pages": 0,
            "failed_count": 0,
            "status_note": f"ترجمة قيد الإنجاز ({done}/{total})",
            "updated_at": j.get("updated_at", ""),
        })
    return out


def remove_translation_job(file_path: str) -> None:
    if not TRANSLATION_JOBS_FILE.is_file():
        return
    try:
        raw = json.loads(TRANSLATION_JOBS_FILE.read_text(encoding="utf-8"))
        key = _norm_key(file_path)
        kept = [j for j in raw if _norm_key(j.get("file_path", "")) != key]
        TRANSLATION_JOBS_FILE.write_text(
            json.dumps(kept, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass
