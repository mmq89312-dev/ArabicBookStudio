from pathlib import Path
import py_compile

# 1) تحديث book_engine.py لإجبار المحرك السحابي وحذف المسار المحلي غير المطلوب
eng_path = Path("book_engine.py")
eng_code = eng_path.read_text(encoding="utf-8")

eng_code = eng_code.replace(
    '    dpi_val = 220 if engine == "gemini" else 400',
    '    engine = "gemini"\n    dpi_val = 220',
    1,
)
eng_code = eng_code.replace(
    'if engine == "gemini" and cache_file.is_file():',
    'if cache_file.is_file():',
    1,
)
eng_code = eng_code.replace(
    'if engine == "gemini" and skip_blank_pages and _is_visually_blank(page_info["image_path"]):',
    'if skip_blank_pages and _is_visually_blank(page_info["image_path"]):',
    1,
)
eng_code = eng_code.replace(
    '                    if engine == "gemini":\n'
    '                        res = extract_page_content_gemini(\n'
    '                            p_info,\n'
    '                            api_key=api_key,\n'
    '                            rate_limiter=rate_limiter,\n'
    '                            cancel_event=cancel_event,\n'
    '                        )\n'
    '                        c_file = cache_dir / f"page_{p_n:04d}.json"\n'
    '                        c_file.write_text(\n'
    '                            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"\n'
    '                        )\n'
    '                        return p_info, res, ""\n'
    '                    res = extract_page_content_local(p_info, lang="ara")\n'
    '                    return p_info, res, ""',
    '                    res = extract_page_content_gemini(\n'
    '                        p_info,\n'
    '                        api_key=api_key,\n'
    '                        rate_limiter=rate_limiter,\n'
    '                        cancel_event=cancel_event,\n'
    '                    )\n'
    '                    c_file = cache_dir / f"page_{p_n:04d}.json"\n'
    '                    c_file.write_text(\n'
    '                        json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"\n'
    '                    )\n'
    '                    return p_info, res, ""',
)

eng_path.write_text(eng_code, encoding="utf-8")

# 2) تحديث heritage_book_converter.py لإزالة زر "المعالج المحلي" وعناصره المرتبطة
gui_path = Path("heritage_book_converter.py")
gui_code = gui_path.read_text(encoding="utf-8")

old_eng_block = """        r_eng = tk.Frame(f_mode, bg=self.card_bg)
        r_eng.pack(fill="x", pady=2)
        tk.Label(
            r_eng,
            text="المحرك:",
            font=(self.font_ui, 9, "bold"),
            bg=self.card_bg,
            fg=self.ink,
        ).pack(side="right", padx=(0, 8))
        tk.Radiobutton(
            r_eng,
            text="الذكاء الاصطناعي السحابي",
            variable=self.engine_mode,
            value="gemini",
            bg=self.card_bg,
            activebackground=self.card_bg,
            font=(self.font_ui, 9, "bold"),
            fg=self.nav_bg,
        ).pack(side="right", padx=8)
        tk.Radiobutton(
            r_eng,
            text="المعالج المحلي",
            variable=self.engine_mode,
            value="local",
            bg=self.card_bg,
            activebackground=self.card_bg,
            font=(self.font_ui, 9),
            fg=self.ink,
        ).pack(side="right", padx=8)"""

new_eng_block = """        r_eng = tk.Frame(f_mode, bg=self.card_bg)
        r_eng.pack(fill="x", pady=2)
        tk.Label(
            r_eng,
            text="محرك التفريغ: الذكاء الاصطناعي السحابي",
            font=(self.font_ui, 9, "bold"),
            bg=self.card_bg,
            fg=self.nav_bg,
        ).pack(side="right", padx=(0, 4))"""

assert old_eng_block in gui_code, "تعذر العثور على كتلة خيارات المحرك في الواجهة"
gui_code = gui_code.replace(old_eng_block, new_eng_block, 1)

gui_path.write_text(gui_code, encoding="utf-8")

py_compile.compile(str(eng_path), doraise=True)
py_compile.compile(str(gui_path), doraise=True)
print("LOCAL_ENGINE_REMOVED_OK")