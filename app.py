import json
import os
import tempfile
import urllib.parse
import urllib.request
from io import BytesIO
from pathlib import Path

from dotenv import load_dotenv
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

ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

DATA_DIR = Path(__file__).resolve().parent / "data"
DATA_DIR.mkdir(exist_ok=True)
USERS_STORE_PATH = DATA_DIR / "user_histories.json"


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
        raise ValueError("من فضلك أدخل رمز Google ID Token أو بيانات الحساب.")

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


def read_pdf_bytes_from_path(pdf_path: str | None) -> tuple[bytes, str]:
    if not pdf_path:
        return b"", ""
    p = Path(pdf_path)
    if not p.exists() or not p.is_file():
        return b"", ""
    pdf_bytes = p.read_bytes()
    if len(pdf_bytes) > MAX_FILE_BYTES:
        raise ValueError(f"حجم ملف الـ PDF يتجاوز {MAX_FILE_MB} MB.")
    return pdf_bytes, p.name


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


def build_image_parts_from_paths(image_paths: list[str] | None) -> list:
    parts = []
    if not image_paths:
        return parts

    for img_path in image_paths:
        if not img_path:
            continue
        p = Path(img_path)
        if not p.exists() or not p.is_file():
            continue
        raw = p.read_bytes()
        if not raw:
            continue
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError(f"حجم الصورة '{p.name}' يتجاوز {MAX_FILE_MB} MB.")

        ext = p.suffix.lower()
        if ext not in ALLOWED_IMAGE_EXTS:
            ext = ".jpeg"
        mime = MIME_BY_EXT.get(ext, "image/jpeg")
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


@spaces.GPU(duration=10)
def _zero_gpu_warmup():
    return "ready"


def run_chat_turn(
    message: str,
    topic: str,
    chat_history: list,
    pdf_path: str | None,
    image_paths: list[str] | None,
    user_id: str,
):
    message = (message or "").strip()
    topic = (topic or "").strip()
    history = list(chat_history or [])

    if not message:
        return history, "", "⚠️ من فضلك اكتب سؤالك أولاً."

    uploaded_name = None
    try:
        pdf_bytes, pdf_name = read_pdf_bytes_from_path(pdf_path)
        has_pdf_upload = bool(pdf_bytes and pdf_name)
        pdf_text = extract_pdf_text_from_bytes(pdf_bytes) if pdf_bytes else ""
        image_parts = build_image_parts_from_paths(image_paths)

        history_lines = []
        for turn in history[-8:]:
            if isinstance(turn, dict):
                role = "المستخدم" if turn.get("role") == "user" else "المساعد"
                txt = (turn.get("content") or "").strip()
                if txt:
                    history_lines.append(f"{role}: {txt}")
            elif isinstance(turn, (list, tuple)) and len(turn) == 2:
                if turn[0]:
                    history_lines.append(f"المستخدم: {turn[0]}")
                if turn[1]:
                    history_lines.append(f"المساعد: {turn[1]}")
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
        reply_text = (
            reply_text.replace("يتم تجميع إجابتك من جيميناي", "")
            .replace("يتم تجميع إجابتك", "")
            .strip()
        )
        if not reply_text:
            reply_text = "لم أتمكن من استخراج رد نصي، جرّب إعادة صياغة سؤالك."

        history.append({"role": "user", "content": message})
        history.append({"role": "assistant", "content": reply_text})

        if user_id and user_id.strip():
            store = load_store()
            uid = user_id.strip()
            rec = store.get(uid) or {"user": {"id": uid}, "sessions": [], "theme": "dark"}
            rec["sessions"] = history[-60:]
            store[uid] = rec
            save_store(store)

        return history, "", "✅ تم إرسال الرد بنجاح."

    except ValueError as ve:
        return history, message, f"⚠️ {ve}"
    except Exception as e:
        return history, message, f"❌ حدث خطأ أثناء الاتصال بـ Gemini API: {e}"
    finally:
        cleanup_uploaded_file(uploaded_name)


def generate_quiz_data(
    topic: str,
    num_questions: int,
    difficulty: str,
    pdf_path: str | None,
    image_paths: list[str] | None,
):
    topic = (topic or "").strip()
    num_q = max(1, min(int(num_questions or 6), 30))
    diff = (difficulty or "medium").strip().lower()
    if diff not in ("easy", "medium", "hard"):
        diff = "medium"

    uploaded_name = None
    try:
        pdf_bytes, pdf_name = read_pdf_bytes_from_path(pdf_path)
        has_pdf_upload = bool(pdf_bytes and pdf_name)
        pdf_text = extract_pdf_text_from_bytes(pdf_bytes) if pdf_bytes else ""
        image_parts = build_image_parts_from_paths(image_paths)
        has_images = len(image_parts) > 0

        if not topic and not has_pdf_upload and not has_images:
            return [], "⚠️ اكتب تركيز الجلسة أو ارفع ملف PDF أو صوراً أولاً لتوليد الكويز."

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
        }[diff]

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
            f"Create a fresh, diverse multiple-choice quiz (MCQ) of {num_q} questions "
            "covering different points/concepts from the content below without repeating generic questions.\n"
            f"{lang_instruction}\n"
            "Return ONLY valid JSON with no extra text and no ```json fences in this exact format:\n"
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
            return [], "⚠️ لم يتمكن النموذج من توليد أسئلة صالحة، جرّب مرة أخرى."

        return questions, f"✅ تم توليد {len(questions)} سؤالاً بنجاح."

    except ValueError as ve:
        return [], f"⚠️ {ve}"
    except json.JSONDecodeError:
        return [], "⚠️ حدث خطأ في تنسيق بيانات الكويز من النموذج، جرّب مرة أخرى."
    except Exception as e:
        return [], f"❌ حدث خطأ أثناء إنشاء الكويز: {e}"
    finally:
        cleanup_uploaded_file(uploaded_name)


def format_quiz_for_display(questions: list) -> str:
    if not questions:
        return "لا يوجد كويز مولّد بعد. اختر مصدراً أو موضوعاً واضغط **توليد الكويز**."

    lines = []
    for idx, q in enumerate(questions, start=1):
        q_text = q.get("question", "")
        opts = q.get("options") or []
        ans_idx = q.get("answer_index", 0)
        exp = q.get("explanation", "")

        lines.append(f"### السؤال {idx}: {q_text}")
        for o_idx, opt in enumerate(opts):
            marker = "✅" if o_idx == ans_idx else "•"
            lines.append(f"{marker} **({o_idx + 1})** {opt}")
        if exp:
            lines.append(f"> **الشرح:** {exp}")
        lines.append("---")

    return "\n".join(lines)


def on_generate_quiz(topic, num_q, difficulty, pdf_path, image_paths):
    questions, status = generate_quiz_data(topic, num_q, difficulty, pdf_path, image_paths)
    return questions, format_quiz_for_display(questions), status


def link_or_sync_account(credential_or_email: str, user_id_input: str):
    raw_val = (credential_or_email or "").strip()
    uid_val = (user_id_input or "").strip()

    if not raw_val and not uid_val:
        return "", "⚠️ أدخل Google ID Token أو معرّف مستخدم للمزامنة.", []

    try:
        if raw_val.startswith("eyJ") and "." in raw_val:
            payload = verify_google_id_token(raw_val)
            uid = payload["sub"]
            name = payload.get("name") or payload.get("email") or "مستخدم جوجل"
            email = payload.get("email") or ""
            store = load_store()
            existing = store.get(uid) or {}
            sessions = existing.get("sessions") if isinstance(existing.get("sessions"), list) else []
            store[uid] = {
                "user": {"id": uid, "name": name, "email": email},
                "sessions": sessions,
                "theme": existing.get("theme") or "dark",
            }
            save_store(store)
            return uid, f"✅ تم التحقق ومزامنة الحساب: {name} ({email})", sessions

        uid = uid_val or raw_val
        store = load_store()
        rec = store.get(uid)
        if not rec:
            store[uid] = {"user": {"id": uid, "name": uid}, "sessions": [], "theme": "dark"}
            save_store(store)
            return uid, f"✅ تم إنشاء ومزامنة ملف السجل للمستخدم: {uid}", []

        sessions = rec.get("sessions") if isinstance(rec.get("sessions"), list) else []
        return uid, f"✅ تم تحميل السجل المحفوظ للمستخدم: {uid} ({len(sessions)} رسالة)", sessions

    except Exception as e:
        return uid_val, f"⚠️ تعذر التحقق: {e}", []


with gr.Blocks(title="Study Tour") as demo:
    quiz_state = gr.State([])
    active_user_id = gr.State("")

    gr.Markdown("# 📚 Study Tour — مساعد المذاكرة الذكي")
    gr.Markdown("اشرح دروسك، ارفع ملفات **PDF** أو **صور الملخصات**، وولّد **كويزات تفاعلية** مع حفظ ومزامنة السجل.")

    with gr.Row():
        with gr.Column(scale=1):
            gr.Markdown("### ⚙️ إعدادات الجلسة والملفات")
            topic_input = gr.Textbox(
                label="تركيز الجلسة / الموضوع (اختياري)",
                placeholder="مثال: الفصل الأول - النهايات أو شبكات الحاسب",
            )
            pdf_input = gr.File(
                label="ملف PDF (حتى 200 MB)",
                file_types=[".pdf"],
                type="filepath",
            )
            images_input = gr.Files(
                label="صور الملخصات أو الملاحظات",
                file_types=["image"],
                type="filepath",
            )

            with gr.Accordion("👤 حساب جوجل ومزامنة السجل", open=False):
                auth_token_input = gr.Textbox(
                    label="Google ID Token أو معرّف سريع",
                    placeholder="الصق ID Token أو اكتب معرّفك...",
                    type="password",
                )
                user_id_box = gr.Textbox(
                    label="معرّف المستخدم النشط (User ID)",
                    interactive=True,
                )
                sync_btn = gr.Button("🔄 تحقق ومزامنة السجل")
                auth_status = gr.Markdown("")

        with gr.Column(scale=2):
            with gr.Tabs():
                with gr.Tab("💬 الشات والمذاكرة"):
                    chatbot = gr.Chatbot(
                        label="محادثة Study Tour",
                        height=420,
                    )
                    msg_input = gr.Textbox(
                        label="اكتب سؤالك هنا",
                        placeholder="اشرح لي النقطة دي ببساطة أو لخّص الملف المرفق...",
                        lines=2,
                    )
                    with gr.Row():
                        send_btn = gr.Button("إرسال 🚀", variant="primary")
                        clear_btn = gr.Button("مسح المحادثة 🗑️")
                    chat_status = gr.Markdown("")

                with gr.Tab("📝 الكويز التفاعلي"):
                    with gr.Row():
                        num_q_slider = gr.Slider(
                            minimum=1,
                            maximum=20,
                            value=6,
                            step=1,
                            label="عدد الأسئلة",
                        )
                        difficulty_dd = gr.Dropdown(
                            choices=["easy", "medium", "hard"],
                            value="medium",
                            label="مستوى الصعوبة",
                        )
                    gen_quiz_btn = gr.Button("🎯 توليد الكويز", variant="primary")
                    quiz_status = gr.Markdown("")
                    quiz_output = gr.Markdown(value=format_quiz_for_display([]))

    send_btn.click(
        fn=run_chat_turn,
        inputs=[msg_input, topic_input, chatbot, pdf_input, images_input, active_user_id],
        outputs=[chatbot, msg_input, chat_status],
    )
    msg_input.submit(
        fn=run_chat_turn,
        inputs=[msg_input, topic_input, chatbot, pdf_input, images_input, active_user_id],
        outputs=[chatbot, msg_input, chat_status],
    )
    clear_btn.click(
        fn=lambda: ([], "تم مسح المحادثة الحالية."),
        inputs=None,
        outputs=[chatbot, chat_status],
    )

    gen_quiz_btn.click(
        fn=on_generate_quiz,
        inputs=[topic_input, num_q_slider, difficulty_dd, pdf_input, images_input],
        outputs=[quiz_state, quiz_output, quiz_status],
    )

    sync_btn.click(
        fn=link_or_sync_account,
        inputs=[auth_token_input, user_id_box],
        outputs=[active_user_id, auth_status, chatbot],
    )

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 7860))
    demo.launch(server_name="0.0.0.0", server_port=port)