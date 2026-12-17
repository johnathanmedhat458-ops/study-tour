import json
import os
import tempfile
import urllib.parse
import urllib.request
from io import BytesIO
from pathlib import Path

from dotenv import load_dotenv
from fastapi.middleware.wsgi import WSGIMiddleware
from flask import Flask, jsonify, render_template, request
from google import genai
from google.genai import types
from pypdf import PdfReader
import gradio as gr
import spaces

load_dotenv()

API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
if not API_KEY:
    raise RuntimeError("لم يتم العثور على GEMINI_API_KEY في ملف .env أو متغيرات البيئة")

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip()

client = genai.Client(api_key=API_KEY)
MODEL_NAME = "gemini-3.5-flash-lite"

MAX_FILE_MB = 200
MAX_FILE_BYTES = MAX_FILE_MB * 1024 * 1024
MAX_EXTRACTED_CHARS = 120000
INLINE_PDF_LIMIT_BYTES = 20 * 1024 * 1024

ALLOWED_IMAGE_MIMES = {
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/webp",
}

DATA_DIR = Path(__file__).resolve().parent / "data"
DATA_DIR.mkdir(exist_ok=True)
USERS_STORE_PATH = DATA_DIR / "user_histories.json"

flask_app = Flask(__name__)
flask_app.config["MAX_CONTENT_LENGTH"] = MAX_FILE_BYTES + (15 * 1024 * 1024)


@flask_app.errorhandler(413)
def file_too_large(_error):
    return jsonify({
        "error": f"حجم الملفات المرفوعة يتجاوز الحد المسموح به وهو {MAX_FILE_MB} MB."
    }), 413


def load_store() -> dict:
    if not USERS_STORE_PATH.exists():
        return {}
    try:
        with open(USERS_STORE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_store(store: dict) -> None:
    with open(USERS_STORE_PATH, "w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False, indent=2)


def verify_google_id_token(credential: str) -> dict:
    if not credential:
        raise ValueError("لم يتم إرسال رمز تسجيل الدخول من جوجل.")

    try:
        from google.oauth2 import id_token
        from google.auth.transport import requests as google_requests

        audience = GOOGLE_CLIENT_ID if GOOGLE_CLIENT_ID else None
        payload = id_token.verify_oauth2_token(
            credential,
            google_requests.Request(),
            audience=audience,
        )
        if not payload or not payload.get("sub"):
            raise ValueError("بيانات توكن جوجل غير صالحة.")
        return payload
    except ImportError:
        url = f"https://oauth2.googleapis.com/tokeninfo?id_token={urllib.parse.quote(credential)}"
        with urllib.request.urlopen(url, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        if GOOGLE_CLIENT_ID and payload.get("aud") != GOOGLE_CLIENT_ID:
            raise ValueError("رمز جوجل لا يطابق Client ID الخاص بالتطبيق.")
        if not payload.get("sub"):
            raise ValueError("تعذر التحقق من هوية حساب جوجل.")
        return payload


def read_pdf_bytes(file_storage) -> bytes:
    if not file_storage or not file_storage.filename:
        return b""
    pdf_bytes = file_storage.read()
    if len(pdf_bytes) > MAX_FILE_BYTES:
        raise ValueError(f"حجم ملف الـ PDF يتجاوز {MAX_FILE_MB} MB.")
    return pdf_bytes


def extract_pdf_text_from_bytes(pdf_bytes: bytes, max_chars: int = MAX_EXTRACTED_CHARS) -> str:
    if not pdf_bytes:
        return ""

    reader = PdfReader(BytesIO(pdf_bytes))
    chunks = []
    total = 0

    for idx, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if not text:
            continue
        part = f"\n--- صفحة {idx} ---\n{text}"
        if total + len(part) > max_chars:
            remaining = max_chars - total
            if remaining > 0:
                chunks.append(part[:remaining] + "\n... [تم اقتطاع باقي النص لضمان سرعة الاستجابة]")
            break
        chunks.append(part)
        total += len(part)

    return "".join(chunks).strip()


def build_pdf_content_part(pdf_bytes: bytes):
    if not pdf_bytes:
        return None, None

    if len(pdf_bytes) <= INLINE_PDF_LIMIT_BYTES:
        return types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"), None

    tmp_path = None
    uploaded = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
            tmp.write(pdf_bytes)
            tmp_path = tmp.name

        uploaded = client.files.upload(file=tmp_path)
        return uploaded, uploaded.name
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def build_image_parts(image_files) -> list:
    parts = []
    if not image_files:
        return parts

    for img in image_files:
        if not img or not img.filename:
            continue
        raw = img.read()
        if not raw:
            continue
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError(f"حجم الصورة '{img.filename}' يتجاوز {MAX_FILE_MB} MB.")

        mime = (img.mimetype or "").lower().strip()
        if mime == "image/jpg":
            mime = "image/jpeg"
        if mime not in ALLOWED_IMAGE_MIMES:
            ext = os.path.splitext(img.filename)[1].lower()
            ext_map = {
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".webp": "image/webp",
            }
            mime = ext_map.get(ext, "image/jpeg")

        parts.append(types.Part.from_bytes(data=raw, mime_type=mime))

    return parts


def cleanup_uploaded_file(uploaded_name: str | None):
    if uploaded_name:
        try:
            client.files.delete(name=uploaded_name)
        except Exception:
            pass


def detect_language_from_text(text: str) -> str:
    if not text:
        return "ar"
    ar_count = sum(1 for ch in text if "\u0600" <= ch <= "\u06FF")
    en_count = sum(1 for ch in text if ("a" <= ch.lower() <= "z"))

    if en_count > ar_count * 1.4:
        return "en"
    if ar_count > en_count * 1.4:
        return "ar"
    return "en" if en_count > ar_count else "ar"


@flask_app.route("/")
def index():
    return render_template("index.html", google_client_id=GOOGLE_CLIENT_ID)


@flask_app.route("/api/auth/google", methods=["POST"])
def api_auth_google():
    try:
        body = request.get_json(silent=True) or {}
        credential = (body.get("credential") or "").strip()
        payload = verify_google_id_token(credential)

        user_id = payload["sub"]
        user_info = {
            "id": user_id,
            "name": payload.get("name") or payload.get("email") or "مستخدم جوجل",
            "email": payload.get("email") or "",
            "picture": payload.get("picture") or "",
        }

        store = load_store()
        existing = store.get(user_id) or {}
        sessions = existing.get("sessions") if isinstance(existing.get("sessions"), list) else []
        theme = existing.get("theme") if existing.get("theme") in ("dark", "light") else "dark"

        store[user_id] = {
            "user": user_info,
            "sessions": sessions,
            "theme": theme,
        }
        save_store(store)

        return jsonify({
            "user": user_info,
            "sessions": sessions,
            "theme": theme,
        })
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400
    except Exception as e:
        return jsonify({"error": f"تعذر التحقق من حساب جوجل: {str(e)}"}), 500


@flask_app.route("/api/sync/history", methods=["GET", "POST"])
def api_sync_history():
    try:
        if request.method == "GET":
            user_id = (request.args.get("user_id") or "").strip()
            if not user_id:
                return jsonify({"error": "معرف المستخدم مطلوب."}), 400
            store = load_store()
            record = store.get(user_id)
            if not record:
                return jsonify({"sessions": [], "theme": "dark"})
            return jsonify({
                "sessions": record.get("sessions") or [],
                "theme": record.get("theme") or "dark",
            })

        body = request.get_json(silent=True) or {}
        user_id = (body.get("user_id") or "").strip()
        sessions = body.get("sessions")
        theme = body.get("theme")

        if not user_id:
            return jsonify({"error": "يجب تسجيل الدخول بحساب جوجل لمزامنة الهيستوري."}), 401
        if not isinstance(sessions, list):
            return jsonify({"error": "صيغة سجل الجلسات غير صالحة."}), 400

        store = load_store()
        record = store.get(user_id) or {"user": {"id": user_id}, "sessions": [], "theme": "dark"}
        record["sessions"] = sessions
        if theme in ("dark", "light"):
            record["theme"] = theme
        store[user_id] = record
        save_store(store)

        return jsonify({"ok": True, "count": len(sessions)})
    except Exception as e:
        return jsonify({"error": f"حدث خطأ أثناء مزامنة الهيستوري: {str(e)}"}), 500


@flask_app.route("/api/chat", methods=["POST"])
def api_chat():
    uploaded_name = None
    try:
        message = (request.form.get("message") or "").strip()
        topic = (request.form.get("topic") or "").strip()
        history_raw = request.form.get("history") or "[]"
        pdf_file = request.files.get("pdf")
        image_files = request.files.getlist("images")

        if not message:
            return jsonify({"error": "من فضلك اكتب رسالتك أولاً."}), 400

        try:
            history = json.loads(history_raw)
            if not isinstance(history, list):
                history = []
        except Exception:
            history = []

        has_pdf_upload = bool(pdf_file and pdf_file.filename)
        pdf_bytes = read_pdf_bytes(pdf_file)
        pdf_text = extract_pdf_text_from_bytes(pdf_bytes) if pdf_bytes else ""
        image_parts = build_image_parts(image_files)

        history_lines = []
        for item in history[-8:]:
            role = "المستخدم" if item.get("role") == "user" else "المساعد"
            txt = (item.get("text") or "").strip()
            if txt:
                history_lines.append(f"{role}: {txt}")
        history_block = "\n".join(history_lines)

        system_prompt = (
            "أنت مساعد مذاكرة ذكي وعملي اسمك Study Tour. "
            "اشرح بوضوح وتنظيم بالعربية (أو بنفس لغة سؤال الطالب أو لغة الملخصات المرفقة إذا كانت إنجليزية)، "
            "واعتمد على محتوى ملف الـ PDF أو صور الملخصات المرفقة إن وُجدت. "
            "لا تكتب أبداً عبارة 'يتم تجميع إجابتك' أو أي إشارة لطريقة توليد الإجابة، وادخل في الشرح مباشرة."
        )

        sections = [system_prompt]
        if topic:
            sections.append(f"تركيز الجلسة الحالي: {topic}")

        use_visual_pdf = False
        if pdf_text and len(pdf_text) >= 80:
            sections.append(f"محتوى ملف الـ PDF:\n{pdf_text}")
        elif has_pdf_upload and pdf_bytes:
            use_visual_pdf = True
            sections.append(
                "ملف الـ PDF المرفق يبدو أنه ممسوح ضوئياً (صور) أو بلا طبقة نصية؛ اقرأ صفحاته بصرياً وأجب بدقة."
            )

        if image_parts:
            sections.append(
                f"تم إرفاق {len(image_parts)} صورة ملخصات؛ اقرأ النصوص والملاحظات المكتوبة أو المطبوعة فيها بدقة."
            )

        if history_block:
            sections.append(f"سجل المحادثة السابق:\n{history_block}")
        sections.append(f"سؤال المستخدم الحالي:\n{message}")

        final_prompt = "\n\n".join(sections)

        contents = []
        if use_visual_pdf:
            pdf_part, uploaded_name = build_pdf_content_part(pdf_bytes)
            if pdf_part:
                contents.append(pdf_part)
        contents.extend(image_parts)
        contents.append(final_prompt)

        response = client.models.generate_content(
            model=MODEL_NAME,
            contents=contents,
        )

        reply_text = (response.text or "").strip()
        reply_text = reply_text.replace("يتم تجميع إجابتك من جيميناي", "").replace("يتم تجميع إجابتك", "").strip()
        if not reply_text:
            reply_text = "لم أتمكن من استخراج رد نصي، جرّب إعادة صياغة سؤالك."

        return jsonify({"reply": reply_text})

    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400
    except Exception as e:
        return jsonify({"error": f"حدث خطأ أثناء الاتصال بـ Gemini API: {str(e)}"}), 500
    finally:
        cleanup_uploaded_file(uploaded_name)


@flask_app.route("/api/quiz", methods=["POST"])
def api_quiz():
    uploaded_name = None
    try:
        topic = (request.form.get("topic") or "").strip()
        num_questions = int(request.form.get("num_questions") or 6)
        num_questions = max(1, min(num_questions, 30))
        difficulty = (request.form.get("difficulty") or "medium").strip().lower()
        if difficulty not in ("easy", "medium", "hard"):
            difficulty = "medium"

        selected_sources_raw = request.form.get("selected_sources") or ""
        selected_sources = [
            s.strip() for s in selected_sources_raw.split("||") if s.strip()
        ]
        use_source_filter = len(selected_sources) > 0

        nonce = (request.form.get("nonce") or "").strip()
        pdf_file = request.files.get("pdf")
        image_files = request.files.getlist("images")

        include_pdf = True
        if use_source_filter and pdf_file and pdf_file.filename:
            include_pdf = f"pdf:{pdf_file.filename}" in selected_sources

        has_pdf_upload = bool(include_pdf and pdf_file and pdf_file.filename)
        pdf_bytes = read_pdf_bytes(pdf_file) if has_pdf_upload else b""
        pdf_text = extract_pdf_text_from_bytes(pdf_bytes) if pdf_bytes else ""

        filtered_images = []
        for idx, img in enumerate(image_files):
            if not img or not img.filename:
                continue
            src_key = f"img:{idx}:{img.filename}"
            if not use_source_filter or src_key in selected_sources:
                filtered_images.append(img)

        image_parts = build_image_parts(filtered_images)
        has_images = len(image_parts) > 0

        if not topic and not has_pdf_upload and not has_images:
            return jsonify({
                "error": "اختر مصدراً واحداً على الأقل (PDF أو صور) أو اكتب تركيز الجلسة أولاً لتوليد الكويز التفاعلي."
            }), 400

        use_visual_pdf = bool(has_pdf_upload and pdf_bytes and len(pdf_text) < 80)
        detected_lang = detect_language_from_text(pdf_text or topic)

        if use_visual_pdf or has_images:
            lang_instruction = (
                "Read the attached study images/notes or scanned PDF pages carefully (handwritten or printed). "
                "Detect the language of the notes/content (Arabic or English) and write ALL questions, "
                "ALL options, and ALL explanations strictly in that same language."
            )
        elif detected_lang == "en":
            lang_instruction = (
                "The source PDF/content is primarily in English. "
                "Write ALL questions, ALL options, and ALL explanations strictly in clear English."
            )
        else:
            lang_instruction = (
                "محتوى ملف الـ PDF الأساسي باللغة العربية. "
                "اكتب جميع الأسئلة وجميع الاختيارات وجميع الشروحات باللغة العربية الفصحى الواضحة."
            )

        difficulty_guide = {
            "easy": "Difficulty level: EASY — focus on direct definitions, core facts, and straightforward recall.",
            "medium": "Difficulty level: MEDIUM — balance direct understanding with applied concepts and comparisons.",
            "hard": "Difficulty level: HARD — focus on deep analysis, tricky distinctions, edge cases, and multi-step reasoning.",
        }[difficulty]

        context_parts = [difficulty_guide]
        if topic:
            context_parts.append(f"Session focus / تركيز الجلسة: {topic}")
        if pdf_text and not use_visual_pdf:
            context_parts.append(f"PDF content:\n{pdf_text}")
        elif use_visual_pdf:
            context_parts.append("Generate questions directly from the attached PDF pages.")
        if has_images:
            context_parts.append(f"Generate questions directly from the {len(image_parts)} attached study summary image(s).")

        quiz_prompt = (
            f"Create a fresh, diverse multiple-choice quiz (MCQ) of {num_questions} questions "
            "covering different points/concepts from the content below without repeating generic questions.\n"
            f"{lang_instruction}\n"
            + (f"Request variation token: {nonce}\n" if nonce else "")
            + "Return ONLY valid JSON with no extra text and no ```json fences in this exact format:\n"
            "{\n"
            '  "language": "ar or en",\n'
            '  "questions": [\n'
            "    {\n"
            '      "question": "Question text here",\n'
            '      "options": ["Option 1", "Option 2", "Option 3", "Option 4"],\n'
            '      "answer_index": 0,\n'
            '      "explanation": "Brief explanation of why this option is correct"\n'
            "    }\n"
            "  ]\n"
            "}\n\n"
            + "\n\n".join(context_parts)
        )

        contents = []
        if use_visual_pdf:
            pdf_part, uploaded_name = build_pdf_content_part(pdf_bytes)
            if pdf_part:
                contents.append(pdf_part)
        contents.extend(image_parts)
        contents.append(quiz_prompt)

        response = client.models.generate_content(
            model=MODEL_NAME,
            contents=contents,
        )

        raw = (response.text or "").strip()
        raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        data = json.loads(raw)

        questions = data.get("questions")
        if not isinstance(questions, list) or not questions:
            return jsonify({"error": "لم يتمكن النموذج من توليد أسئلة صالحة، جرّب مرة أخرى."}), 500

        if data.get("language") in ("ar", "en"):
            lang = data.get("language")
        elif has_images or use_visual_pdf:
            first_q = f"{questions[0].get('question', '')} {' '.join(questions[0].get('options') or [])}"
            lang = detect_language_from_text(first_q)
        else:
            lang = detected_lang

        return jsonify({"questions": questions, "language": lang})

    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400
    except json.JSONDecodeError:
        return jsonify({"error": "حدث خطأ في تنسيق بيانات الكويز من النموذج، جرّب مرة أخرى."}), 500
    except Exception as e:
        return jsonify({"error": f"حدث خطأ أثناء إنشاء الكويز: {str(e)}"}), 500
    finally:
        cleanup_uploaded_file(uploaded_name)


@spaces.GPU(duration=10)
def _zero_gpu_placeholder():
    return "ok"


with gr.Blocks(title="Study Tour") as demo:
    gr.HTML(
        """
        <div style="width: 100%; height: 92vh;">
            <iframe
                id="study-tour-frame"
                src="about:blank"
                style="width: 100%; height: 100%; border: none; border-radius: 12px;"
                allow="camera; microphone; clipboard-read; clipboard-write"
            ></iframe>
        </div>
        <script>
            (function() {
                function loadStudyTour() {
                    var frame = document.getElementById("study-tour-frame");
                    if (frame && frame.getAttribute("src") === "about:blank") {
                        frame.setAttribute("src", "/app/");
                    }
                }
                if (document.readyState === "complete") {
                    setTimeout(loadStudyTour, 300);
                } else {
                    window.addEventListener("load", function() {
                        setTimeout(loadStudyTour, 300);
                    });
                }
            })();
        </script>
        """
    )

demo.app.mount("/app", WSGIMiddleware(flask_app))

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 7860))
    demo.launch(server_name="0.0.0.0", server_port=port)