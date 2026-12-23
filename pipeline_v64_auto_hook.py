# -*- coding: utf-8 -*-
"""
ArabicBookStudio V67.3 — Secondary Safety Net Hook & Word->EPUB Reverse Sync
Primary synchronous DOCX+EPUB3 export now runs directly at the end of book_engine.run_book_conversion.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

import epub_pro_suite as _eps
import pipeline_v60_core as _p60
import pipeline_v61_gates as _p61
import v66_unified_exporter as _v66

_PATCHED_D2E = False
_PROCESSED_SIGS: set[tuple[str, int]] = set()
_LOCK = threading.Lock()


def _log_to_ui(root, msg: str) -> None:
    if root is None:
        return

    def _write():
        def _find_text(w):
            for ch in w.winfo_children():
                try:
                    if ch.winfo_class() == "Text":
                        return ch
                except Exception:
                    pass
                res = _find_text(ch)
                if res is not None:
                    return res
            return None

        box = _find_text(root)
        if box is not None:
            try:
                state = str(box.cget("state"))
                if state == "disabled":
                    box.configure(state="normal")
                box.insert("end", "\n" + msg + "\n")
                box.see("end")
                if state == "disabled":
                    box.configure(state="disabled")
            except Exception:
                pass

    try:
        root.after(0, _write)
    except Exception:
        pass


def _sig_of(p: Path) -> tuple[str, int]:
    return (str(p.resolve()), int(p.stat().st_mtime))


def run_auto_verification_for_epub(epub_path: str | Path, root=None) -> dict[str, Any]:
    ep = Path(epub_path)
    if not ep.exists():
        return {"ok": False, "error": "EPUB not found"}

    want_docx = os.environ.get("ABS_EXPORT_DOCX", "1") != "0"
    docx_out = ep.with_suffix(".docx")
    needs_rebuild = (not _v66.epub_has_v66_marker(ep)) or (want_docx and not docx_out.exists())

    with _LOCK:
        cur_sig = _sig_of(ep)
        if cur_sig in _PROCESSED_SIGS and not needs_rebuild:
            return {"ok": True, "skipped": True}
        _PROCESSED_SIGS.add(cur_sig)

    try:
        out_dir = ep.parent
        stem = ep.stem
        flags_json = out_dir / f"{stem}_review_flags.json"
        if flags_json.exists() and needs_rebuild:
            rb = _v66.rebuild_from_review_flags(
                flags_json,
                out_docx=docx_out,
                out_epub=ep,
                export_docx=want_docx,
            )
            st = rb.get("stats") or {}
            _log_to_ui(
                root,
                f"[التصدير الموحّد V67.3] تم تحديث {ep.name}"
                + (f" و{docx_out.name}" if want_docx else "")
                + f" | هوامش مرتبطة: {st.get('footnotes_linked', 0)}/{st.get('footnotes_total', 0)}",
            )

        with _LOCK:
            _PROCESSED_SIGS.add(_sig_of(ep))

        is_valid, _stats, issues = _eps.validate_epub3(ep)
        sess = _p60.BookProjectSession(ep, output_dir=out_dir)
        s6 = _p61.stage6_tri_sync_verify(sess)
        badge = "اجتاز EPUBCheck ✅" if is_valid else f"ملاحظات EPUBCheck: {len(issues)}"
        summary = f"[التحقق التلقائي V67.3] {ep.name}: {badge} | التحقق الثلاثي: {s6['status']} (تغطية النص: {s6['word_to_epub_coverage_pct']}%)"
        _log_to_ui(root, summary)
        return {"ok": True, "epubcheck_passed": is_valid, "stage6": s6, "summary": summary}
    except Exception as exc:
        _log_to_ui(root, f"[تنبيه V67.3] {exc}")
        return {"ok": False, "error": str(exc)}


def patch_docx_to_epub_auto_sync(root=None) -> None:
    global _PATCHED_D2E
    if _PATCHED_D2E:
        return
    try:
        import docx_to_epub as d2e
        orig_fn = getattr(d2e, "convert_docx_to_epub", None)
        if orig_fn is None:
            return

        def _wrapped(docx_path, *args, **kwargs):
            book_title = kwargs.get("book_title", "")
            author = kwargs.get("author", "")
            try:
                out_v67 = _v66.convert_docx_with_footnotes_to_epub3(
                    docx_path,
                    out_epub=kwargs.get("output_path"),
                    book_title=book_title,
                    author=author,
                )
                if out_v67 and out_v67.exists():
                    with _LOCK:
                        _PROCESSED_SIGS.add(_sig_of(out_v67))
                    run_auto_verification_for_epub(out_v67, root=root)
                    return out_v67
            except Exception:
                pass
            out = orig_fn(docx_path, *args, **kwargs)
            try:
                if out and Path(out).exists():
                    run_auto_verification_for_epub(out, root=root)
            except Exception:
                pass
            return out

        d2e.convert_docx_to_epub = _wrapped
        _PATCHED_D2E = True
    except Exception:
        pass


def attach_auto_pipeline_watcher(root) -> None:
    patch_docx_to_epub_auto_sync(root=root)

    def _get_output_dirs() -> list[Path]:
        dirs: list[Path] = []

        def _walk(w):
            for ch in w.winfo_children():
                try:
                    if ch.winfo_class() in ("Entry", "TEntry"):
                        val = str(ch.get()).strip()
                        if val and Path(val).is_dir():
                            p = Path(val)
                            if p not in dirs:
                                dirs.append(p)
                except Exception:
                    pass
                _walk(ch)

        _walk(root)
        return dirs

    def _poll():
        try:
            now = time.time()
            want_docx = os.environ.get("ABS_EXPORT_DOCX", "1") != "0"
            for out_dir in _get_output_dirs():
                for ep in out_dir.glob("*.epub"):
                    try:
                        age = now - ep.stat().st_mtime
                        needs = (not _v66.epub_has_v66_marker(ep)) or (want_docx and not ep.with_suffix(".docx").exists())
                        if 2.0 <= age <= 120.0 and needs:
                            with _LOCK:
                                if _sig_of(ep) in _PROCESSED_SIGS and not needs:
                                    continue
                            threading.Thread(
                                target=run_auto_verification_for_epub,
                                args=(ep, root),
                                daemon=True,
                            ).start()
                    except Exception:
                        pass
        except Exception:
            pass
        try:
            root.after(5000, _poll)
        except Exception:
            pass

    try:
        root.after(3000, _poll)
    except Exception:
        pass
