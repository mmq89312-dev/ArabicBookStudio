from pathlib import Path
import hashlib
import json
import zipfile

# --- الإعدادات الأساسية ---
APP_DIR = Path(r"C:\Users\Mmq89\AppData\Local\Programs\ArabicBookStudio\app")
WEB_DIRS = [
    Path(r"C:\Users\Mmq89\OneDrive\Desktop\ArabicBookStudio_Web"),
    Path(r"C:\Users\Mmq89\Desktop\ArabicBookStudio_Web"),
]
SITE_URL = "https://jade-travesseiro-fb83ae.netlify.app"
CHANNEL = "friends-beta"

# الملفات والمجلدات المستبعدة لحماية خصوصيتك ونظافة الحزمة
EXCLUDE_NAMES = {
    "gemini_config.json",
    "token_wallet.json",
    "pending_books.json",
    "bool",
    "None",
    "__pycache__", "_archive_patches", "{", "r.json())",
    ".git",
    ".venv",
    "venv",
}
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".log", ".zip", ".tmp"}


def should_exclude(path: Path) -> bool:
    if path.name in EXCLUDE_NAMES or path.suffix.lower() in EXCLUDE_SUFFIXES:
        return True
    if ".bak" in path.name.lower(): return True
    return any(part in EXCLUDE_NAMES for part in path.parts)


def build_clean_zip(src_dir: Path, out_zip: Path) -> str:
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for file_path in sorted(src_dir.rglob("*")):
            if file_path.is_dir():
                continue
            rel = file_path.relative_to(src_dir)
            if should_exclude(rel):
                continue
            zf.write(file_path, arcname=rel)

    sha = hashlib.sha256()
    with out_zip.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def main():
    if not APP_DIR.exists():
        raise FileNotFoundError(f"مجلد البرنامج غير موجود: {APP_DIR}")

    version = input("أدخل رقم الإصدار الجديد (مثال: 44.0.0): ").strip()
    if not version:
        print("تم الإلغاء: لم يتم إدخال رقم إصدار.")
        return

    short_ver = version.split(".")[0]
    zip_name = f"ArabicBookStudio_clean_v{short_ver}.zip"

    print("أدخل ملاحظات التحديث (سطر لكل ملاحظة، واضغط Enter على سطر فارغ للانتهاء):")
    notes = []
    while True:
        line = input("- ").strip()
        if not line:
            break
        notes.append(line)
    if not notes:
        notes = [f"تحديث V{short_ver} مع تحسينات عامة وإصلاحات."]

    primary_web = WEB_DIRS[0]
    primary_web.mkdir(parents=True, exist_ok=True)

    # حذف ملفات الـ ZIP القديمة من مجلدات الموقع
    for web_dir in WEB_DIRS:
        if web_dir.exists():
            for old_zip in web_dir.glob("*.zip"):
                old_zip.unlink()

    out_zip = primary_web / zip_name
    print(f"\nجاري ضغط الملفات النظيفة إلى: {zip_name} ...")
    sha256 = build_clean_zip(APP_DIR, out_zip)

    update_data = {
        "version": version,
        "channel": CHANNEL,
        "download_url": f"{SITE_URL}/{zip_name}",
        "file_name": zip_name,
        "sha256": sha256,
        "notes_ar": notes,
        "mandatory": False,
    }
    json_text = json.dumps(update_data, ensure_ascii=False, indent=2) + "\n"

    # حفظ update.json ونسخ الـ ZIP لأي مجلد ويب موجود
    for web_dir in WEB_DIRS:
        if web_dir.exists():
            (web_dir / "update.json").write_text(json_text, encoding="utf-8")
            if web_dir != primary_web:
                (web_dir / zip_name).write_bytes(out_zip.read_bytes())

    print("\n=== تم تجهيز التحديث بنجاح ===")
    print(f"الإصدار : {version}")
    print(f"الملف   : {zip_name}")
    print(f"SHA-256 : {sha256}")
    print(f"المجلد  : {primary_web}")
    print("الخطوة الأخيرة: اسحب مجلد ArabicBookStudio_Web وأفلته في Netlify ثم اضغط Publish new version.")


if __name__ == "__main__":
    main()