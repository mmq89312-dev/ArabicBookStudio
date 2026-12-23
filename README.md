# ArabicBookStudio

برنامج **مجاني ومفتوح المصدر** (برخصة **GNU AGPL v3**) لتحويل الكتب العربية المصوّرة (PDF) وملفات Word إلى مستندات **Word (DOCX)** وكتب إلكترونية **EPUB3** متجاوبة مع حواشٍ سفلية منبثقة وفهارس منظّمة.

> **تنبيه مهم:** هذه النسخة **تجريبية (Beta)**. يُرجى دائماً مراجعة النص الناتج وتدقيقه قبل النشر أو الاعتماد النهائي.

---

## التحميل والتشغيل (ويندوز 10 و11)

1. حمّل أحدث نسخة محمولة (`Portable.zip`) من صفحة الإصدارات الرسمية فقط:
   - [آخر إصدار من ArabicBookStudio-Releases](https://github.com/mmq89312-dev/ArabicBookStudio-Releases/releases/latest)
2. فك ضغط الملف المضغوط في أي مجلد على جهازك.
3. شغّل ملف البرنامج من داخل المجلد المستخرج.

### التحقق الأمني (SmartScreen / Smart App Control)
- البرنامج **غير موقّع رقمياً** حالياً، لذلك قد يظهر تحذير من ويندوز (SmartScreen أو Smart App Control) عند التشغيل لأول مرة.
- تأكد دائماً من التحميل من **الرابط الرسمي أعلاه فقط**، وتحقق من بصمة **`SHA-256`** المرفقة بجانب ملف التحميل في صفحة الإصدار قبل تشغيله.

---

## إعداد مفتاح Gemini والخصوصية

يعتمد البرنامج على الذكاء الاصطناعي في استخراج النصوص وتنسيقها:
1. احصل على مفتاح API خاص بك من **Google AI Studio**.
2. أدخل المفتاح من داخل إعدادات مزوّد الذكاء الاصطناعي في البرنامج (يُحفظ محلياً في `gemini_config.json` ولا يُرفع إلى المستودع).

**ملاحظات مهمة:**
- عند استخدام ميزات الذكاء الاصطناعي، **تُرسل صفحات الكتاب إلى مزوّد الذكاء الاصطناعي (Google Gemini)** لمعالجتها.
- قد تترتب **كلفة استخدام** حسب باقتك وحدود الاستخدام لدى مزوّد الخدمة.
- يُرجى تحويل الكتب التي **تملك حق تحويلها أو استخدامها فقط** واحترام حقوق الملكية الفكرية.

---

## التشغيل من الكود المصدري

إذا أردت تشغيل البرنامج مباشرة من الكود (Python):

```bash
pip install -r requirements.t
$readme = @'
# ArabicBookStudio

برنامج **مجاني ومفتوح المصدر** (برخصة **GNU AGPL v3**) لتحويل الكتب العربية المصوّرة (PDF) وملفات Word إلى مستندات **Word (DOCX)** وكتب إلكترونية **EPUB3** متجاوبة مع حواشٍ سفلية منبثقة وفهارس منظّمة.

> **تنبيه مهم:** هذه النسخة **تجريبية (Beta)**. يُرجى دائماً مراجعة النص الناتج وتدقيقه قبل النشر أو الاعتماد النهائي.

---

## التحميل والتشغيل (ويندوز 10 و11)

1. حمّل أحدث نسخة محمولة (`Portable.zip`) من صفحة الإصدارات الرسمية فقط:
   - [آخر إصدار من ArabicBookStudio-Releases](https://github.com/mmq89312-dev/ArabicBookStudio-Releases/releases/latest)
2. فك ضغط الملف المضغوط في أي مجلد على جهازك.
3. شغّل ملف البرنامج من داخل المجلد المستخرج.

### التحقق الأمني (SmartScreen / Smart App Control)
- البرنامج **غير موقّع رقمياً** حالياً، لذلك قد يظهر تحذير من ويندوز (SmartScreen أو Smart App Control) عند التشغيل لأول مرة.
- تأكد دائماً من التحميل من **الرابط الرسمي أعلاه فقط**، وتحقق من بصمة **`SHA-256`** المرفقة بجانب ملف التحميل في صفحة الإصدار قبل تشغيله.

---

## إعداد مفتاح Gemini والخصوصية

يعتمد البرنامج على الذكاء الاصطناعي في استخراج النصوص وتنسيقها:
1. احصل على مفتاح API خاص بك من **Google AI Studio**.
2. أدخل المفتاح من داخل إعدادات مزوّد الذكاء الاصطناعي في البرنامج (يُحفظ محلياً في `gemini_config.json` ولا يُرفع إلى المستودع).

**ملاحظات مهمة:**
- عند استخدام ميزات الذكاء الاصطناعي، **تُرسل صفحات الكتاب إلى مزوّد الذكاء الاصطناعي (Google Gemini)** لمعالجتها.
- قد تترتب **كلفة استخدام** حسب باقتك وحدود الاستخدام لدى مزوّد الخدمة.
- يُرجى تحويل الكتب التي **تملك حق تحويلها أو استخدامها فقط** واحترام حقوق الملكية الفكرية.

---

## التشغيل من الكود المصدري

لتشغيل البرنامج مباشرة من الكود (Python):

    pip install -r requirements.txt
    python heritage_book_converter.py

### بناء الحزمة (PyInstaller)
بعد تثبيت `pyinstaller` يمكنك بناء الحزمة باستخدام ملف الإعداد `ArabicBookStudio.spec`:

    pip install pyinstaller
    pyinstaller ArabicBookStudio.spec

---

## الرخصة (License)
هذا المشروع منشور تحت رخصة **GNU Affero General Public License v3.0 (AGPL-3.0)** — راجع ملف [LICENSE](LICENSE) للنص الكامل.

---

## English Summary

**ArabicBookStudio** is a free, open-source (**GNU AGPL v3**) desktop application for Windows 10/11 that converts scanned Arabic PDF books and Word documents into clean **DOCX** and reflowable **EPUB3** files with pop-up footnotes and structured tables of contents.

- **Download (official releases):** https://github.com/mmq89312-dev/ArabicBookStudio-Releases/releases/latest
- **Unsigned Beta:** This software is in **Beta** and is **not digitally signed**, so Windows may show a warning. Download only from the official release page and verify the `SHA-256` checksum. Always proofread converted output before publishing.
- **API Key & Privacy:** To use AI conversion, provide your own **Gemini API key**. Book pages are sent to the AI provider for processing, and usage may incur costs. Only process books you have the right to convert.
- **Run from source:** Install dependencies with `pip install -r requirements.txt` and run `python heritage_book_converter.py`.
- **License:** Distributed under the **GNU AGPL v3** license.
