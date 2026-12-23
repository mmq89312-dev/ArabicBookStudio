import shutil
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

COVER_XHTML = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="ar" dir="rtl">
<head>
  <title>غلاف الكتاب</title>
  <style>
    html, body { margin: 0; padding: 0; height: 100%; background: #ffffff; text-align: center; }
    .cover-wrap { display: flex; align-items: center; justify-content: center; height: 100%; }
    img { max-width: 100%; max-height: 100%; width: auto; height: auto; object-fit: contain; }
  </style>
</head>
<body>
  <div class="cover-wrap">
    <img src="images/{cover_filename}" alt="غلاف الكتاب"/>
  </div>
</body>
</html>
"""

def apply_optional_cover_to_epub(epub_path: str, cover_image_path: str | None = None, output_epub_path: str | None = None) -> str:
    """
    يدمج صورة غلاف اختيارية داخل ملف EPUB3 (مع توافق EPUB2).
    إذا كانت cover_image_path فارغة أو None، يرجع الملف كما هو دون تعديل.
    """
    epub_file = Path(epub_path)
    if not cover_image_path:
        return str(epub_file)

    cover_src = Path(cover_image_path)
    if not cover_src.exists():
        raise FileNotFoundError(f"صورة الغلاف غير موجودة: {cover_src}")

    ext = cover_src.suffix.lower()
    if ext in (".jpg", ".jpeg"):
        media_type = "image/jpeg"
        cover_filename = "cover.jpg"
    elif ext == ".png":
        media_type = "image/png"
        cover_filename = "cover.png"
    else:
        raise ValueError("صيغة الغلاف المدعومة هي JPG أو PNG فقط.")

    out_file = Path(output_epub_path) if output_epub_path else epub_file.with_name(f"{epub_file.stem}_with_cover.epub")
    work_dir = epub_file.parent / f"_epub_cover_tmp_{epub_file.stem}"
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        with zipfile.ZipFile(epub_file, "r") as zin:
            zin.extractall(work_dir)

        container_xml = work_dir / "META-INF" / "container.xml"
        tree = ET.parse(container_xml)
        root = tree.getroot()
        ns_container = {"c": "urn:oasis:names:tc:opendocument:xmlns:container"}
        rootfile = root.find(".//c:rootfile", ns_container)
        opf_rel_path = rootfile.attrib["full-path"]
        opf_path = work_dir / opf_rel_path
        opf_dir = opf_path.parent

        images_dir = opf_dir / "images"
        images_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cover_src, images_dir / cover_filename)

        cover_xhtml_path = opf_dir / "cover.xhtml"
        cover_xhtml_path.write_text(COVER_XHTML.format(cover_filename=cover_filename), encoding="utf-8")

        ET.register_namespace("", "http://www.idpf.org/2007/opf")
        opf_tree = ET.parse(opf_path)
        opf_root = opf_tree.getroot()
        opf_ns = {"o": "http://www.idpf.org/2007/opf"}

        metadata = opf_root.find("o:metadata", opf_ns)
        manifest = opf_root.find("o:manifest", opf_ns)
        spine = opf_root.find("o:spine", opf_ns)

        for item in list(manifest):
            if item.attrib.get("id") in ("cover-image", "cover-page") or "cover-image" in item.attrib.get("properties", ""):
                manifest.remove(item)
        for itemref in list(spine):
            if itemref.attrib.get("idref") == "cover-page":
                spine.remove(itemref)
        for meta in list(metadata):
            if meta.tag.endswith("meta") and meta.attrib.get("name") == "cover":
                metadata.remove(meta)

        ET.SubElement(metadata, "{http://www.idpf.org/2007/opf}meta", {"name": "cover", "content": "cover-image"})
        ET.SubElement(manifest, "{http://www.idpf.org/2007/opf}item", {
            "id": "cover-image",
            "href": f"images/{cover_filename}",
            "media-type": media_type,
            "properties": "cover-image"
        })
        ET.SubElement(manifest, "{http://www.idpf.org/2007/opf}item", {
            "id": "cover-page",
            "href": "cover.xhtml",
            "media-type": "application/xhtml+xml"
        })

        cover_ref = ET.Element("{http://www.idpf.org/2007/opf}itemref", {"idref": "cover-page", "linear": "yes"})
        spine.insert(0, cover_ref)

        opf_tree.write(opf_path, encoding="utf-8", xml_declaration=True)

        with zipfile.ZipFile(out_file, "w") as zout:
            mimetype_path = work_dir / "mimetype"
            if mimetype_path.exists():
                zout.write(mimetype_path, "mimetype", compress_type=zipfile.ZIP_STORED)
            for file in work_dir.rglob("*"):
                if file.is_file() and file != mimetype_path:
                    arcname = file.relative_to(work_dir).as_posix()
                    zout.write(file, arcname, compress_type=zipfile.ZIP_DEFLATED)

        return str(out_file)
    finally:
        if work_dir.exists():
            shutil.rmtree(work_dir, ignore_errors=True)
