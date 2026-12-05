from flask import Response, Flask, request, jsonify, render_template, redirect, url_for, abort, session
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from functools import wraps
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.exceptions import RequestEntityTooLarge
from dotenv import load_dotenv
from pathlib import Path
load_dotenv(Path(__file__).resolve().parent / ".env")
from llm_service import generate_legal_response
from public_accounts import configure as configure_accounts, public_required, csrf as account_csrf, export_users_excel
from assistant_modes import AssistantModes
from public_service import public_answer
from latency import bounded_call, WorkTimeout
from speech_service import synthesize
import time
from law_lookup import parse_query, exact_rows
from rag_engine import build_legal_context
from security import init_security, csrf_token, rotate_csrf, rate_limit
from werkzeug.utils import secure_filename
import pandas as pd
import sqlite3
import os
import re
from pathlib import Path
from datetime import datetime
import uuid
import json

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

import PyPDF2
import docx

from translation.language import detect_language
from translation.translator import (
    translate_to_english,
    translate_from_english, TranslationUnavailable
)


# =========================
# BASIC CONFIGURATION
# =========================

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

if os.getenv('PRELOAD_TRANSLATION','0') == '1' and os.getenv('TRANSLATION_BACKEND','groq').lower() not in {'groq','google'}:
    from translation.translator import _load
    print('Preloading translation models; startup may take time...')
    for legal_model in (True, False):
        try: _load(legal_model)
        except TranslationUnavailable: print('Translation preload failed; run check_setup.py --translation for details.')

app = Flask(__name__)

# Keep one stable signing key for the browser session.  In local development
# COOKIE_SECURE must remain false because AIDA is served over http://127.0.0.1.
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or os.urandom(32)
_cookie_secure = os.getenv("COOKIE_SECURE", "0").strip().lower() in {"1", "true", "yes"}
app.config.update(
    SECRET_KEY=app.secret_key,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=_cookie_secure,
    SESSION_REFRESH_EACH_REQUEST=True,
    MAX_CONTENT_LENGTH=10 * 1024 * 1024,
)

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = "login"
init_security(app)

KB_PATH = str(BASE_DIR / "data/lawyer_knowledge_base.csv")
DB_PATH = os.getenv("AIDA_DB_PATH", str(BASE_DIR / "data/chatbot.db"))
UPLOAD_FOLDER = os.getenv("AIDA_UPLOAD_FOLDER", str(BASE_DIR / "uploads"))
os.makedirs(BASE_DIR / "data", exist_ok=True)
os.makedirs(UPLOAD_FOLDER, exist_ok=True)



CASE_SIMILARITY_THRESHOLD = 45
ONGOING_SIMILARITY_THRESHOLD = 35
DOCUMENT_SIMILARITY_THRESHOLD = 50


@app.after_request
def add_header(response):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "-1"
    return response


# =========================
# LOAD DATASETS
# =========================

disposed_df = pd.read_csv(BASE_DIR / "data/New_Disposed_Cases.csv")
ongoing_df = pd.read_csv(BASE_DIR / "data/New_Ongoing_Cases_5700.csv")
Indian_df = pd.read_excel(BASE_DIR / "data/Indian_Laws.xlsx", engine="openpyxl")
Indian_df['verification_status'] = 'Unverified local summary'
checked_path = BASE_DIR / 'data/Indian_Laws_Checked_Entries.csv'
if checked_path.is_file():
    checked_df = pd.read_csv(checked_path)
    checked_df['verification_status'] = 'Official published text checked'
    Indian_df = pd.concat([checked_df, Indian_df], ignore_index=True)


def clean_text(value):
    if pd.isna(value):
        return "Not Available"
    return str(value)


def limit_text(text, max_chars=3500):
    """
    Keeps Groq ai requests below token limit for large PDF/DOCX/TXT files.
    """
    if not text:
        return ""
    text = str(text)
    return text[:max_chars]


def make_case_text(row):
    return " ".join([
        str(row.get("Court_Name", "")),
        str(row.get("District", "")),
        str(row.get("State", "")),
        str(row.get("Case_Type", "")),
        str(row.get("Sub_Type_Nature", "")),
        str(row.get("Police_Station", "")),
        str(row.get("Sections_Applied", "")),
        str(row.get("Max_Punishment_Law", "")),
        str(row.get("Age_Group", "")),
        str(row.get("Duration_Category", "")),
        str(row.get("Outcome_Verdict", "")),
        str(row.get("Sentence_Relief", "")),
        str(row.get("Status", "")),
        str(row.get("Pending_Reason", ""))
    ])

disposed_df["case_text"] = disposed_df.apply(make_case_text, axis=1)
ongoing_df["case_text"] = ongoing_df.apply(make_case_text, axis=1)

case_vectorizer = TfidfVectorizer(stop_words="english")
disposed_vectors = case_vectorizer.fit_transform(disposed_df["case_text"])

ongoing_vectorizer = TfidfVectorizer(stop_words="english")
ongoing_vectors = ongoing_vectorizer.fit_transform(ongoing_df["case_text"])


# =========================
# LOGIN SYSTEM
# =========================

class User(UserMixin):
    def __init__(self, user_id, role):
        self.id = str(user_id)
        self.role = str(role)

    def get_id(self):
        # Flask-Login stores this value in the signed session cookie.
        # Returning a string explicitly keeps the session stable across
        # SQLite integer ids and Flask-Login versions.
        return str(self.id)


@login_manager.user_loader
def load_user(user_id):
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute("SELECT id, role FROM users WHERE id=?", (user_id,)).fetchone()
    return User(*row) if row and row[1] in {"judge", "user", "public", "admin"} else None


def judge_required(fn):
    @wraps(fn)
    @login_required
    def wrapped(*args, **kwargs):
        if getattr(current_user, "role", None) != "judge":
            abort(403)
        return fn(*args, **kwargs)
    return wrapped


def admin_required(fn):
    @wraps(fn)
    @login_required
    def wrapped(*args, **kwargs):
        if getattr(current_user, "role", None) != "admin":
            abort(403)
        return fn(*args, **kwargs)
    return wrapped


def public_or_judge_required(fn):
    @wraps(fn)
    @login_required
    def wrapped(*args, **kwargs):
        if getattr(current_user, "role", None) not in {"user", "public", "judge", "admin"}:
            abort(403)
        return fn(*args, **kwargs)
    return wrapped


def init_db():
    """Create/migrate the SQLite schema without deleting existing AIDA data."""
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("PRAGMA foreign_keys=ON")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE,
                password TEXT,
                password_hash TEXT,
                role TEXT NOT NULL DEFAULT 'judge',
                full_name TEXT,
                first_name TEXT,
                last_name TEXT,
                phone TEXT,
                email TEXT,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                last_login DATETIME,
                failed_login_attempts INTEGER NOT NULL DEFAULT 0,
                locked_until REAL
            )
        """)

        user_columns = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
        additions = {
            "password_hash": "TEXT",
            "full_name": "TEXT",
            "first_name": "TEXT",
            "last_name": "TEXT",
            "phone": "TEXT",
            "email": "TEXT",
            "is_active": "INTEGER NOT NULL DEFAULT 1",
            "created_at": "DATETIME",
            "last_login": "DATETIME",
            "failed_login_attempts": "INTEGER NOT NULL DEFAULT 0",
            "locked_until": "REAL",
        }
        for name, definition in additions.items():
            if name not in user_columns:
                conn.execute(f"ALTER TABLE users ADD COLUMN {name} {definition}")

        # Migrate legacy password storage into password_hash and clear the old
        # column. Existing password hashes are retained; plaintext legacy values
        # are hashed once during migration.
        rows = conn.execute("SELECT id,password,password_hash FROM users").fetchall()
        for user_id, legacy_password, password_hash in rows:
            if legacy_password and not password_hash:
                value = str(legacy_password)
                if value.startswith(("scrypt:", "pbkdf2:", "argon2:")):
                    password_hash = value
                else:
                    password_hash = generate_password_hash(value)
                conn.execute(
                    "UPDATE users SET password_hash=?, password=NULL WHERE id=?",
                    (password_hash, user_id),
                )
            elif legacy_password:
                conn.execute("UPDATE users SET password=NULL WHERE id=?", (user_id,))

        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS public_email_unique "
            "ON users(email) WHERE email IS NOT NULL"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS users_role_idx ON users(role)"
        )

        conn.execute("""
            CREATE TABLE IF NOT EXISTS chat_sessions (
                id TEXT PRIMARY KEY,
                owner_id INTEGER NOT NULL,
                title TEXT NOT NULL DEFAULT 'New Judicial Case',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(owner_id) REFERENCES users(id)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                owner_id INTEGER NOT NULL,
                original_filename TEXT NOT NULL,
                stored_filename TEXT NOT NULL,
                file_path TEXT NOT NULL,
                mime_type TEXT,
                extracted_text TEXT,
                uploaded_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(session_id) REFERENCES chat_sessions(id),
                FOREIGN KEY(owner_id) REFERENCES users(id)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT,
                user_message TEXT,
                bot_response TEXT,
                category TEXT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                owner_id INTEGER,
                document_id INTEGER,
                source_type TEXT,
                dataset_used TEXT
            )
        """)
        conversation_columns = {r[1] for r in conn.execute("PRAGMA table_info(conversations)")}
        for name, definition in {
            "owner_id": "INTEGER",
            "document_id": "INTEGER",
            "source_type": "TEXT",
            "dataset_used": "TEXT",
        }.items():
            if name not in conversation_columns:
                conn.execute(f"ALTER TABLE conversations ADD COLUMN {name} {definition}")
        conn.execute("CREATE INDEX IF NOT EXISTS conversations_owner_idx ON conversations(owner_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS conversations_session_idx ON conversations(session_id)")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                event_type TEXT NOT NULL,
                ip_address TEXT,
                details TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS audit_user_idx ON audit_logs(user_id, created_at)")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS password_resets (
                digest TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                expires REAL NOT NULL
            )
        """)

        # Preserve legacy conversations by assigning previously owner-less judge
        # records to the first judge, if one exists. Public users never receive them.
        judge_row = conn.execute(
            "SELECT id FROM users WHERE role='judge' ORDER BY id LIMIT 1"
        ).fetchone()
        if judge_row:
            conn.execute(
                "UPDATE conversations SET owner_id=? WHERE owner_id IS NULL",
                (judge_row[0],),
            )

        # Configure the judge account only when a complete strong password is
        # explicitly supplied. Otherwise existing accounts remain untouched.
        username = os.environ.get("JUDGE_USERNAME", "judge").strip() or "judge"
        password = os.environ.get("JUDGE_PASSWORD", "").strip()
        if password:
            if not strong_password(password):
                raise RuntimeError(
                    "JUDGE_PASSWORD must be 12-128 characters and contain upper, lower, digit and special characters."
                )
            password_hash = generate_password_hash(password)
            existing = conn.execute(
                "SELECT id FROM users WHERE username=?", (username,)
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE users SET password_hash=?, password=NULL, role='judge', is_active=1 WHERE id=?",
                    (password_hash, existing[0]),
                )
            else:
                conn.execute(
                    """INSERT INTO users(username,password_hash,role,full_name,is_active)
                       VALUES(?,?,'judge',?,1)""",
                    (username, password_hash, username),
                )

        admin_username = os.environ.get("ADMIN_USERNAME", "").strip()
        admin_password = os.environ.get("ADMIN_PASSWORD", "").strip()
        if admin_username and admin_password:
            if not strong_password(admin_password):
                raise RuntimeError(
                    "ADMIN_PASSWORD must be 12-128 characters and contain upper, lower, digit and special characters."
                )
            admin_hash = generate_password_hash(admin_password)
            existing = conn.execute(
                "SELECT id FROM users WHERE username=?", (admin_username,)
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE users SET password_hash=?, password=NULL, role='admin', is_active=1 WHERE id=?",
                    (admin_hash, existing[0]),
                )
            else:
                conn.execute(
                    """INSERT INTO users(username,password_hash,role,full_name,is_active)
                       VALUES(?,?,'admin',?,1)""",
                    (admin_username, admin_hash, admin_username),
                )


def strong_password(password):
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        return False
    return (
        bool(re.search(r"[A-Z]", password))
        and bool(re.search(r"[a-z]", password))
        and bool(re.search(r"\d", password))
        and bool(re.search(r"[^A-Za-z0-9]", password))
    )


def audit_event(event_type, user_id=None, details=""):
    safe_details = str(details or "")[:1000]
    # Never pass passwords, hashes, cookies or API keys into this function.
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO audit_logs(user_id,event_type,ip_address,details) VALUES(?,?,?,?)",
            (user_id, event_type, request.remote_addr, safe_details),
        )


def save_conversation(
    session_id,
    user_msg,
    bot_response,
    category="General",
    document_id=None,
    source_type=None,
    dataset_used=None,
):
    if not session_belongs_to_user(session_id):
        raise ValueError("Invalid session.")

    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            INSERT INTO conversations
            (session_id,user_message,bot_response,category,owner_id,document_id,source_type,dataset_used)
            VALUES (?,?,?,?,?,?,?,?)
        """, (
            session_id,
            user_msg,
            bot_response,
            category,
            int(current_user.id),
            document_id,
            source_type,
            dataset_used,
        ))
    update_session_timestamp(session_id)


def save_public_conversation(user_msg, bot_response, category, source_type, dataset_used=None):
    session_key = session.get("public_chat_session_id")
    if not session_key or not session_belongs_to_user(session_key):
        session_key = create_chat_session("Public Legal Guidance")
        session["public_chat_session_id"] = session_key
    save_conversation(
        session_key,
        user_msg,
        bot_response,
        category,
        source_type=source_type,
        dataset_used=dataset_used,
    )
    audit_event("chatbot_request", int(current_user.id), f"source_type={source_type};dataset={dataset_used or ''}")
    return session_key


# =========================
# PERSISTENT JUDICIAL SESSIONS
# =========================

def create_chat_session(title="New Judicial Case"):
    session_id = "case_" + uuid.uuid4().hex[:12]

    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            INSERT INTO chat_sessions
            (id, owner_id, title)
            VALUES (?, ?, ?)
        """, (
            session_id,
            int(current_user.id),
            title
        ))

    return session_id


def get_user_sessions():
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute("""
            SELECT
                id,
                title,
                created_at,
                updated_at
            FROM chat_sessions
            WHERE owner_id=?
            ORDER BY updated_at DESC
        """, (
            int(current_user.id),
        )).fetchall()

    return [
        {
            "id": row[0],
            "title": row[1],
            "created_at": row[2],
            "updated_at": row[3]
        }
        for row in rows
    ]


def session_belongs_to_user(session_id):
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute("""
            SELECT id
            FROM chat_sessions
            WHERE id=? AND owner_id=?
        """, (
            session_id,
            int(current_user.id)
        )).fetchone()

    return row is not None


def update_session_timestamp(session_id):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            UPDATE chat_sessions
            SET updated_at=CURRENT_TIMESTAMP
            WHERE id=? AND owner_id=?
        """, (
            session_id,
            int(current_user.id)
        ))

def update_session_title(session_id, title):

    title = str(title).strip()

    if not title:
        raise ValueError("Case title cannot be empty.")

    title = title[:150]

    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.execute("""
            UPDATE chat_sessions
            SET title=?, updated_at=CURRENT_TIMESTAMP
            WHERE id=? AND owner_id=?
        """, (
            title,
            session_id,
            int(current_user.id)
        ))

        if cursor.rowcount == 0:
            raise ValueError("Judicial case not found.")

def get_session_documents(session_id):
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute("""
            SELECT
                id,
                original_filename,
                extracted_text,
                uploaded_at
            FROM documents
            WHERE session_id=? AND owner_id=?
            ORDER BY uploaded_at ASC
        """, (
            session_id,
            int(current_user.id)
        )).fetchall()

    return [
        {
            "id": row[0],
            "filename": row[1],
            "text": row[2] or "",
            "uploaded_at": row[3]
        }
        for row in rows
    ]

def get_session_document_context(session_id, max_chars=20000):

    documents = get_session_documents(session_id)

    if not documents:
        return ""

    context_parts = []

    total_chars = 0

    for doc in documents:

        text = doc["text"] or ""

        if not text.strip():
            continue

        remaining = max_chars - total_chars

        if remaining <= 0:
            break

        text = text[:remaining]

        context_parts.append(
            f"""
DOCUMENT: {doc['filename']}
UPLOADED: {doc['uploaded_at']}
--------------------------------
{text}
--------------------------------
"""
        )

        total_chars += len(text)

    return "\n".join(context_parts)
# =========================
# INDIAN LAW SEARCH
# =========================

def clean_section(value):
    value = str(value).strip().lower()
    value = value.replace("ipc", "")
    value = value.replace("section", "")
    value = value.replace("article", "")
    value = value.replace("sec.", "")
    value = value.replace("sec", "")
    value = value.strip()

    if value.endswith(".0"):
        value = value[:-2]

    return value


Indian_df["clean_section"] = Indian_df["Section / Article Number"].apply(clean_section)


def is_direct_law_query(query):
    return parse_query(query) is not None


def is_general_question(query):
    query = query.lower().strip()

    general_words = [
        "what is", "what are", "how to", "how can",
        "procedure", "process", "steps", "explain",
        "meaning", "define", "documents required",
        "how do", "tell me about"
    ]

    if any(word in query for word in general_words):
        return True
    topic_terms = r"\b(marriage|divorce|bail|custody|inheritance|law|rights)\b"
    return bool(re.search(topic_terms, query)) and len(query.split()) <= 8


def search_indian_law(query):
    rows = exact_rows(query, Indian_df)
    if rows.empty:
        return None
    row = rows.iloc[0]
    if row.get('verification_status') != 'Official published text checked':
        return None # Request current sources rather than certify an unchecked spreadsheet.
    answer, sources = public_answer(query, 'en', Indian_df, kb.qa_df)
    return answer + '\n\nSources: ' + '; '.join(source['url'] for source in sources)


def builtin_law_fallback(query):
    """
    Used when Indian_Laws.xlsx does not contain an important section.
    Groq ai can still answer, but this makes demo reliable for common missing sections.
    """
    q = query.lower().strip()

    if re.search(r'\bbns\s*103\b', q):
        return (
            "⚖️ Indian Law Information\n\n"
            "📘 Law Name: Bharatiya Nyaya Sanhita (BNS), 2023\n\n"
            "📌 Section: Section 103\n\n"
            "📝 Description: Punishment for murder\n\n"
            "📖 Explanation: Whoever commits murder shall be punished under BNS Section 103.\n\n"
            "⚠️ Punishment: Death or imprisonment for life, and fine.\n\n"
            "🔒 Bailable: Non-Bailable\n\n"
            "🚔 Cognizable: Cognizable\n\n"
            "⚠️ Note: This result is from built-in fallback because the section was not found in Indian_Laws.xlsx."
        )

    if re.search(r'\bbns\s*109\b', q):
        return (
            "⚖️ Indian Law Information\n\n"
            "📘 Law Name: Bharatiya Nyaya Sanhita (BNS), 2023\n\n"
            "📌 Section: Section 109\n\n"
            "📝 Description: Attempt to murder\n\n"
            "⚠️ Punishment: Imprisonment and fine as prescribed under BNS.\n\n"
            "🔒 Bailable: Non-Bailable\n\n"
            "🚔 Cognizable: Cognizable\n\n"
            "⚠️ Note: This result is from built-in fallback because the section was not found in Indian_Laws.xlsx."
        )

    if re.search(r'\bbns\s*303\b', q):
        return (
            "⚖️ Indian Law Information\n\n"
            "📘 Law Name: Bharatiya Nyaya Sanhita (BNS), 2023\n\n"
            "📌 Section: Section 303\n\n"
            "📝 Description: Theft\n\n"
            "⚠️ Punishment: Imprisonment and/or fine as prescribed under BNS.\n\n"
            "🔒 Bailable: Depends on facts and punishment category\n\n"
            "🚔 Cognizable: Cognizable\n\n"
            "⚠️ Note: This result is from built-in fallback because the section was not found in Indian_Laws.xlsx."
        )

    return None


def find_related_laws_from_dataset(query, top_n=3):
    temp_df = Indian_df.copy()

    temp_df["law_text"] = temp_df.apply(
        lambda row: " ".join([
            str(row.get("Law Name / Act Name", "")),
            str(row.get("Title / Description of Law", "")),
            str(row.get("Detailed Explanation (Simple Language)", "")),
            str(row.get("Punishment / Penalty", ""))
        ]),
        axis=1
    )

    vectorizer = TfidfVectorizer(stop_words="english")
    law_vectors = vectorizer.fit_transform(temp_df["law_text"])
    query_vector = vectorizer.transform([query])

    scores = cosine_similarity(query_vector, law_vectors).flatten()
    top_indexes = scores.argsort()[-top_n:][::-1]

    results = []

    for idx in top_indexes:
        score = scores[idx] * 100

        if score < 50:
            continue

        row = temp_df.iloc[idx]

        results.append(
            f"📘 Law Match Score: {score:.2f}%\n"
            f"Law: {clean_text(row.get('Law Name / Act Name'))}\n"
            f"Section/Article: {clean_text(row.get('Section / Article Number'))}\n"
            f"Description: {clean_text(row.get('Title / Description of Law'))}\n"
            f"Punishment/Penalty: {clean_text(row.get('Punishment / Penalty'))}"
        )

    if not results:
        return "No strong law match found in Indian_Laws.xlsx."

    return "\n\n".join(results)


# =========================
# GROQ AI ANALYSIS + FINAL JUDGEMENT
# =========================

def generate_ai_final_judgement(case_text, similar_cases_text="No strong similar disposed case found."):
    case_text = limit_text(case_text, 2500)
    similar_cases_text = limit_text(similar_cases_text, 1500)

    prompt = f"""
You are AIDA, an Indian Legal AI Assistant.

Generate an AI-based draft judgement prediction in Indian court style.
This is for educational/legal information purpose only and not a real court judgement.

Case Details:
{case_text}

Similar Cases / Dataset Result:
{similar_cases_text}

Output must follow this exact format:

⚖️ AI-Based Final Judgement

FACTS OF THE CASE

[Write 2-3 lines summarizing only the given facts.]

COURT OBSERVATION

[Write what the court may observe from documents, evidence, sections, and similar cases. Use cautious language.]

APPLICABLE LAW

[Mention relevant sections/acts only. If unsure, say applicable provisions may depend on evidence.]

ORDER

1. [Use cautious order-style language: may proceed / may be allowed / may be considered / subject to evidence.]
2. [Mention punishment, relief, compensation, maintenance, fine, suspension, settlement, or dismissal as applicable.]
3. [Mention evidence/witness/document examination.]
4. [Mention final outcome depends on court satisfaction.]

PUNISHMENT / RELIEF

[Mention jail/fine/maintenance/compensation/divorce/acquittal/settlement as applicable. For civil cases, say jail term is not applicable.]

ESTIMATED CASE DURATION

[Mention approximate duration based on case type and similar cases.]

DISCLAIMER

This is an AI-generated prediction based on available information and not an actual court judgement.

Strict Rules:
- Never write "is hereby convicted".
- Never write "is found guilty".
- Never give a confirmed final sentence.
- Use cautious words: "may", "subject to proof", "if proved", "court may consider".
- Do not advise "consult a lawyer".
- Keep answer under 230 words.
"""

    context = f"""
        CASE DETAILS:
        {case_text}

        SIMILAR CASES / DATASET RESULTS:
        {similar_cases_text}
        """

    try:
        return generate_legal_response(
            user_question=(
                "Analyze this case and provide a cautious "
                "AI-assisted judicial analysis."
            ),
            context=context,
            task_type="case analysis and judicial assistance"
        )

    except Exception as e:
        print("GROQ FINAL JUDGEMENT ERROR:", str(e))

        return (
            "⚖️ AI Judicial Analysis\n\n"
            "The AI analysis could not be generated at this time.\n\n"
            "The available case records and legal provisions "
            "should be reviewed manually."
        )


def fallback_legal_analysis(case_text, show_related_laws=True):
    case_text = limit_text(case_text, 3500)

    if show_related_laws:
        related_laws = find_related_laws_from_dataset(case_text)
    else:
        related_laws = "No related law dataset search required."

    prompt = f"""
You are AIDA, an Indian Legal AI Assistant.

Analyze this Indian legal question or case details:

{case_text}

Related law dataset result, if relevant:
{related_laws}

Important:
If the available context does not establish an act, section, punishment, or duration, say that it cannot be verified from the supplied material. Do not guess.
Do not say maritime or aviation unless the question clearly asks that.

Give answer in this format:

1. Case / Question Understanding
2. Applicable Acts or Sections
3. Punishment / Relief
4. Expected Case Duration
5. Important Documents Required
6. General Legal Information

Rules:
- Do not give final court judgement here.
- Do not invent facts.
- Use cautious language.
- Keep the answer clear and useful.
"""

    context = f"""
USER / CASE INFORMATION:
{case_text}

RETRIEVED LEGAL INFORMATION:
{related_laws}
"""

    try:
        ai_answer = generate_legal_response(
            user_question=case_text,
            context=context,
            task_type="Indian legal information and case analysis"
        )

    except Exception as e:
        print("GROQ LEGAL ANALYSIS ERROR:", str(e))

        ai_answer = (
            "The AI analysis could not be generated.\n\n"
            "Please review the retrieved legal information manually."
        )


    if show_related_laws and "No strong law match found" not in related_laws:
        return (
            f"📚 Related Law Dataset Result\n\n"
            f"{related_laws}\n\n"
            f"🤖 AI Legal Analysis\n\n"
            f"{ai_answer}\n\n"
            f"⚠️ This is general legal information, not a final court decision."
        )

    return (
        f"🤖 AI Legal Analysis\n\n"
        f"{ai_answer}\n\n"
        f"⚠️ This is general legal information, not a final court decision."
    )


# =========================
# SIMILAR CASE SEARCH
# =========================

def find_similar_disposed_cases(
    user_query,
    top_n=5,
    threshold=CASE_SIMILARITY_THRESHOLD,
    include_judgement=True
):
    query_vector = case_vectorizer.transform([user_query])

    similarity_scores = cosine_similarity(
        query_vector,
        disposed_vectors
    ).flatten()

    top_indexes = similarity_scores.argsort()[-top_n:][::-1]

    results = []

    for number, idx in enumerate(top_indexes, start=1):

        score = similarity_scores[idx] * 100
        row = disposed_df.iloc[idx]

        if score < threshold:
            continue

        results.append(
            f"✅ Similar Disposed Case {number}\n\n"
            f"📌 Similarity Percentage: {score:.2f}%\n"
            f"⚖️ Court Name: {row.get('Court_Name', 'Not Available')}\n"
            f"📍 District: {row.get('District', 'Not Available')}\n"
            f"🗺️ State: {row.get('State', 'Not Available')}\n"
            f"📂 Case Type: {row.get('Case_Type', 'Not Available')}\n"
            f"📌 Case Nature: {row.get('Sub_Type_Nature', 'Not Available')}\n"
            f"🚔 Police Station: {row.get('Police_Station', 'Not Available')}\n"
            f"📖 Sections Applied: {row.get('Sections_Applied', 'Not Available')}\n"
            f"⚠️ Max Punishment: {row.get('Max_Punishment_Law', 'Not Available')}\n"
            f"👥 Age Group: {row.get('Age_Group', 'Not Available')}\n"
            f"🧾 Outcome / Verdict: {row.get('Outcome_Verdict', 'Not Available')}\n"
            f"⚖️ Sentence / Relief: {row.get('Sentence_Relief', 'Not Available')}\n"
            f"⏳ Duration Years: {row.get('Duration_Years', 'Not Available')}\n"
            f"📊 Duration Category: {row.get('Duration_Category', 'Not Available')}\n"
            f"📅 Disposal Date: {row.get('Date_of_Disposal', 'Not Available')}\n"
            f"📅 Decision Date: {row.get('Date_of_Decision', 'Not Available')}\n"
            f"📜 Disposal Nature: {row.get('Disposal_Nature', 'Not Available')}"
        )

    if not results:
        return None

    similar_cases_text = (
        "\n\n----------------------------------------\n\n"
        .join(results)
    )

    base_result = (
        "🔎 Similar Finished / Disposed Cases Found\n\n"
        "The case details were compared with the disposed cases dataset.\n\n"
        + similar_cases_text
    )

    if include_judgement:
        final_judgement = generate_ai_final_judgement(
            user_query,
            similar_cases_text
        )

        base_result += (
            "\n\n==============================\n\n"
            + final_judgement
        )

    return base_result


def find_similar_ongoing_cases(user_query, top_n=5, threshold=ONGOING_SIMILARITY_THRESHOLD):
    query_vector = ongoing_vectorizer.transform([user_query])
    similarity_scores = cosine_similarity(query_vector, ongoing_vectors).flatten()

    top_indexes = similarity_scores.argsort()[-top_n:][::-1]
    results = []

    for number, idx in enumerate(top_indexes, start=1):
        score = similarity_scores[idx] * 100
        row = ongoing_df.iloc[idx]

        if score < threshold:
            continue

        results.append(
            f"✅ Similar Ongoing Case {number}\n\n"
            f"📌 Similarity Percentage: {score:.2f}%\n"
            f"⚖️ Court Name: {row.get('Court Name', 'Not Available')}\n"
            f"📍 District: {row.get('District', 'Not Available')}\n"
            f"🗺️ State: {row.get('State', 'Not Available')}\n"
            f"📂 Case Type: {row.get('Case Type', 'Not Available')}\n"
            f"📌 Case Nature: {row.get('Sub-Type / Nature', 'Not Available')}\n"
            f"🚔 Police Station: {row.get('Police Station', 'Not Available')}\n"
            f"📖 Sections Applied: {row.get('Sections Applied', 'Not Available')}\n"
            f"⚠️ Max Punishment: {row.get('Max Punishment (Law)', 'Not Available')}\n"
            f"👥 Age Group: {row.get('Age Group', 'Not Available')}\n"
            f"📊 Status: {row.get('Status', 'Not Available')}\n"
            f"📌 Pending Reason: {row.get('Pending Reason', 'Not Available')}\n"
            f"⏳ Duration Category: {row.get('Duration Category', 'Not Available')}"
        )

    if not results:
        return None

    return (
        "🔎 Similar Ongoing Cases Found\n\n"
        "The case details were compared with the ongoing cases dataset.\n\n"
        + "\n\n----------------------------------------\n\n".join(results)
    )


def search_by_ongoing_case_number(user_input):
    match = re.search(r'ongoing case\s*(\d+)', user_input.lower())

    if not match:
        return None

    case_number = int(match.group(1))
    index = case_number - 1

    if index < 0 or index >= len(ongoing_df):
        return f"❌ Ongoing case {case_number} not found. Available cases: 1 to {len(ongoing_df)}"

    ongoing_row = ongoing_df.iloc[index]
    ongoing_text = make_case_text(ongoing_row)

    similar_result = find_similar_disposed_cases(
        ongoing_text,
        threshold=CASE_SIMILARITY_THRESHOLD,
        include_judgement=False
    )

    ongoing_details = (
    f"📂 Selected Ongoing Case {case_number}\n\n"
    f"⚖️ Court: {ongoing_row.get('Court_Name', 'Not Available')}\n"
    f"📍 District: {ongoing_row.get('District', 'Not Available')}\n"
    f"🗺️ State: {ongoing_row.get('State', 'Not Available')}\n"
    f"📂 Case Type: {ongoing_row.get('Case_Type', 'Not Available')}\n"
    f"📌 Nature: {ongoing_row.get('Sub_Type_Nature', 'Not Available')}\n"
    f"🚔 Police Station: {ongoing_row.get('Police_Station', 'Not Available')}\n"
    f"📖 Sections Applied: {ongoing_row.get('Sections_Applied', 'Not Available')}\n"
    f"⚠️ Max Punishment: {ongoing_row.get('Max_Punishment_Law', 'Not Available')}\n"
    f"👥 Age Group: {ongoing_row.get('Age_Group', 'Not Available')}\n"
    f"📊 Status: {ongoing_row.get('Status', 'Not Available')}\n"
    f"📌 Pending Reason: {ongoing_row.get('Pending_Reason', 'Not Available')}\n"
    f"⏳ Duration Category: {ongoing_row.get('Duration_Category', 'Not Available')}\n\n"
)

    if similar_result:
        final_judgement = generate_ai_final_judgement(
            ongoing_text,
            ongoing_details + "\n\n" + similar_result
        )

        return (
            ongoing_details
            + "🔍 Searching similar disposed cases...\n\n"
            + similar_result
            + "\n\n==============================\n\n"
            + final_judgement
        )

    ai_analysis = fallback_legal_analysis(ongoing_text)
    final_judgement = generate_ai_final_judgement(
        ongoing_text,
        "No strong similar disposed case found."
    )

    return (
        ongoing_details
        + "⚠️ No strong similar disposed case found.\n\n"
       "So I analyzed the case using AIDA's Groq AI system.\n\n"+ ai_analysis
        + "\n\n==============================\n\n"
        + final_judgement
    )


# =========================
# DOCUMENT TEXT EXTRACTION
# =========================

def extract_text_from_pdf(file_path):
    text = ""

    with open(file_path, "rb") as file:
        reader = PyPDF2.PdfReader(file)

        for page in reader.pages:
            page_text = page.extract_text()

            if page_text:
                text += page_text + "\n"

    return text.strip()


def extract_text_from_docx(file_path):
    document = docx.Document(file_path)
    text = []

    for para in document.paragraphs:
        if para.text.strip():
            text.append(para.text.strip())

    return "\n".join(text)


def extract_text_from_txt(file_path):
    with open(file_path, "r", encoding="utf-8", errors="ignore") as file:
        return file.read()


def extract_document_text(file_path):
    lower_path = file_path.lower()

    if lower_path.endswith(".pdf"):
        return extract_text_from_pdf(file_path)

    if lower_path.endswith(".docx"):
        return extract_text_from_docx(file_path)

    if lower_path.endswith(".txt"):
        return extract_text_from_txt(file_path)

    return ""


# =========================
# KNOWLEDGE BASE
# =========================

class LegalKnowledgeBase:
    def __init__(self):
        self.qa_df = None
        self.load_data()

    def load_data(self):
        try:
            self.qa_df = pd.read_csv(KB_PATH, encoding="cp1252")
            print("✅ Knowledge Base Loaded")
            print("QA Shape:", self.qa_df.shape)
        except Exception as e:
            print("❌ Knowledge Base Error:", e)
            self.qa_df = pd.DataFrame()

    def search(self, query):
        if self.qa_df is None or self.qa_df.empty:
            return None, None, None

        query_lower = query.lower()
        words = re.findall(r'\b\w+\b', query_lower)

        best_row = None
        best_score = 0

        for _, row in self.qa_df.iterrows():
            score = 0

            kw_text = str(row.get("Keywords", "")).lower()
            q_text = str(row.get("Question", "")).lower()
            cat_text = str(row.get("Category", "")).lower()

            for word in words:
                if len(word) < 3:
                    continue

                if word in kw_text:
                    score += 5

                if word in q_text:
                    score += 3

                if word in cat_text:
                    score += 2

            if score > best_score:
                best_score = score
                best_row = row

        if best_score >= 5:
            return (
                best_row["Answer"],
                best_row.get("Reference_Section", ""),
                best_row.get("Category", "")
            )

        return None, None, None

    def get_all_categories(self):
        if self.qa_df.empty:
            return []

        return self.qa_df["Category"].dropna().unique().tolist()


kb = LegalKnowledgeBase()


def ask_llm(question):
    return fallback_legal_analysis(question)


# =========================
# CHATBOT RESPONSE LOGIC
# =========================

GREETINGS = ["hello", "hi", "hey", "good morning", "good evening", "namaste"]
THANKS = ["thank", "thanks", "thank you", "ಧನ್ಯವಾದ", "shukriya"]
FAREWELL = ["bye", "goodbye", "see you", "exit", "quit"]
HELP_WORDS = ["help", "what can you do", "options", "menu", "services"]


def get_bot_response(
    user_input,
    session_id="default",
    document_context=""
):
    text = user_input.strip().lower()
    
    words = re.findall(r'\b\w+\b', text)

    if any(g == text or g in words for g in GREETINGS):
        return {
            "response":
            "🙏 Namaste! Welcome to AIDA Legal Assistant.\n\n"
            "1. Type ongoing case details.\n"
            "2. Type ongoing case number from dataset.\n"
            "3. Upload PDF/DOCX/TXT document.\n"
            "4. Ask Indian law sections like IPC/CrPC or BNS/BNSS, Article 21.\n\n"
            "Example: ongoing case 1",
            "category": "Greeting",
            "urgent": False
        }

    if any(f == text or f in words for f in FAREWELL):
        return {
            "response": "Thank you for using AIDA. Stay legally aware.",
            "category": "Farewell",
            "urgent": False
        }

    if any(t == text or t in words for t in THANKS):
        return {
            "response": "You're welcome. Enter another case or upload a document.",
            "category": "Thanks",
            "urgent": False
        }

    if any(h == text or h in words for h in HELP_WORDS):
        return {
            "response":
            "I can help with:\n\n"
            "• Ongoing case to disposed case search\n"
            "• Document scanning\n"
            "• Indian law section lookup\n"
            "• General legal explanation\n\n"
            "Try: ongoing case 1",
            "category": "Help",
            "urgent": False
        }

    ongoing_number_result = search_by_ongoing_case_number(user_input)

    if ongoing_number_result:
        return {
            "response": ongoing_number_result,
            "category": "Ongoing Dataset Case Search",
            "urgent": False
        }

    if is_direct_law_query(text):
        law_result = search_indian_law(text)

        if law_result:
            return {
                "response": law_result,
                "category": "Indian Law",
                "urgent": False
            }

        answer, sources = public_answer(user_input, 'en', Indian_df, kb.qa_df)
        if sources:
            answer += '\n\nSources: ' + '; '.join(source['url'] or source['origin'] for source in sources)
        return {'response': answer, 'category': 'Legal provision lookup', 'urgent': False}

    # A broad subject cannot be used to retrieve a case with an unrelated outcome.
    if re.fullmatch(r"(?:what is (?:the )?)?(?:hindu marriage(?: law| act)?|hindu marriage act(?:,? 1955)?)\??", text):
        return {"response": "The Hindu Marriage Act, 1955 governs Hindu marriage and includes section 13 on divorce, section 24 on maintenance during proceedings, section 25 on permanent alimony, and section 26 on children. A broad question does not establish a punishment or case outcome. Official text: https://www.indiacode.nic.in/handle/123456789/1560", "category": "General legal information", "urgent": False}
    if re.fullmatch(r"(?:what is (?:the )?)?(?:muslim marriage(?: law)?|muslim personal law)\??", text):
        return {"response": "The applicable law depends on the issue. The Muslim Personal Law (Shariat) Application Act, 1937 is one starting point; the Dissolution of Muslim Marriages Act, 1939 addresses dissolution. Please specify whether you mean registration, divorce, maintenance, or another question. Official starting point: https://www.indiacode.nic.in/handle/123456789/2303", "category": "General legal information", "urgent": False}

    # =========================================================
    # SAVED DOCUMENT CONTEXT
    # =========================================================
    # IMPORTANT:
    # Uploaded documents get priority over general web search.
    # This allows the judge to ask questions about the current case.
    # =========================================================

    if document_context:

        document_prompt = f"""
You are AIDA, an AI judicial document analysis assistant.

The judge has uploaded documents into the current
judicial case.

Use the uploaded documents as evidence context
when answering the judge's question.

JUDGE'S QUESTION:
{user_input}

UPLOADED DOCUMENTS:
{document_context}

IMPORTANT RULES:

1. Use only information supported by the supplied documents
   when making document-specific claims.

2. Do not invent facts.

3. If the documents do not contain enough information,
   clearly say that the information was not found.

4. Distinguish between:
   - information explicitly stated in the document
   - reasonable textual interpretation
   - information that cannot be established.

5. Do not declare a person guilty or innocent.

6. Do not make a final judicial decision.

7. Identify the document filename when possible.

8. Keep the response clear and useful for a judge.

Answer the judge's question based on the uploaded documents.
"""

        try:

            document_answer = generate_legal_response(
                user_question=user_input,
                context=document_prompt,
                task_type="document-grounded judicial analysis"
            )

            return {
                "response":
                    "📚 DOCUMENT-GROUNDED JUDICIAL ANALYSIS\n\n"
                    + document_answer,

                "category":
                    "Document-Grounded Judicial Analysis",

                "urgent":
                    False
            }

        except Exception as e:

            print(
                "DOCUMENT GROUNDED AI ERROR:",
                str(e)
            )


    # =========================================================
    # GENERAL LEGAL QUESTION
    # =========================================================

    if is_general_question(text):

        try:

            answer, sources = public_answer(
                user_input,
                "en",
                Indian_df,
                kb.qa_df
            )

            if sources:

                answer += "\n\nSources: " + "; ".join(
                    f"[{index}] {source['name']} "
                    f"({source['url'] or source['origin']})"
                    for index, source in enumerate(sources, 1)
                )

            return {
                "response": answer,
                "category": "General Legal Question",
                "urgent": False
            }

        except Exception as e:

            print(
                "PUBLIC SEARCH ERROR:",
                str(e)
            )

            ai_analysis = fallback_legal_analysis(
                user_input,
                show_related_laws=True
            )

            return {
                "response":
                    "📚 AIDA LOCAL LEGAL ANALYSIS\n\n"
                    + ai_analysis
                    + "\n\n"
                    "ℹ️ Online sources were unavailable, "
                    "so this answer uses AIDA's available "
                    "legal datasets and AI analysis.",

                "category":
                    "Local Legal Dataset + AI Analysis",

                "urgent":
                    False
            }


    # =========================================================
    # SIMILAR CASE SEARCH
    # =========================================================

    ongoing_cases = find_similar_ongoing_cases(user_input)

    disposed_cases = find_similar_disposed_cases(
        user_input,
        threshold=CASE_SIMILARITY_THRESHOLD,
        include_judgement=False
    )

    response_parts = []

    if ongoing_cases:
        response_parts.append(ongoing_cases)

    if disposed_cases:
        response_parts.append(disposed_cases)

    if response_parts:

        combined_similarity = (
            "\n\n==============================\n\n"
            .join(response_parts)
        )

        final_judgement = generate_ai_final_judgement(
            user_input,
            combined_similarity
        )

        return {
            "response":
                combined_similarity
                + "\n\n==============================\n\n"
                + final_judgement,

            "category":
                "Ongoing + Disposed Similarity + Judgement",

            "urgent":
                False
        }


    # =========================================================
    # FINAL AI FALLBACK
    # =========================================================

    ai_answer = fallback_legal_analysis(
        user_input,
        show_related_laws=False
    )

    return {
        "response":
            "⚠️ Law section not found in Indian_Laws.xlsx.\n\n"
            "The question was analyzed using the AIDA AI "
            "evidence-based analysis system.\n\n"
            + ai_answer,

        "category":
            "AI Law Explanation",

        "urgent":
            False
    }
# =========================
# ROUTES
# =========================

@app.errorhandler(400)
def bad_request(error):
    message = getattr(error, "description", "Bad request.")
    if request.path.startswith("/api/"):
        return jsonify({"error": message}), 400
    return render_template("home.html"), 400


@app.errorhandler(401)
def unauthorized(error):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Authentication required."}), 401
    return redirect(url_for("accounts.signin"))


@app.errorhandler(403)
def forbidden(error):
    if request.path.startswith("/api/"):
        return jsonify({"error": "You are not authorized to access this resource."}), 403
    return render_template("home.html"), 403


@app.errorhandler(404)
def not_found(error):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Resource not found."}), 404
    return render_template("home.html"), 404


@app.errorhandler(429)
def too_many_requests(error):
    message = "Too many requests. Please try again later."
    if request.path.startswith("/api/"):
        return jsonify({"error": message}), 429
    return message, 429


@app.errorhandler(Exception)
def unhandled_error(error):
    # Do not expose stack traces, SQL, secrets or provider responses.
    app.logger.exception("Unhandled application error: %s", type(error).__name__)
    if request.path.startswith("/api/"):
        return jsonify({"error": "An unexpected error occurred. Please try again."}), 500
    return render_template("home.html"), 500


@app.errorhandler(RequestEntityTooLarge)
def too_large(error):
    return jsonify({"error": "File exceeds the 10 MB limit"}), 413


@app.route("/public")
@public_required
def public_home():
    return render_template("public.html", account_csrf=account_csrf())


@app.route("/api/public/chat", methods=["POST"])
@public_required
@rate_limit(30, 60, "public-chat")
def public_chat():
    data = request.get_json(silent=True) or {}
    message = re.sub(r"\s+", " ", str(data.get("message", "")).strip())
    language = data.get("language", "en")
    allowed_languages = {"en", "hi", "kn", "ta", "te", "ml", "mr", "bn", "gu", "pa", "or", "ur"}
    if not message or len(message) > 1000 or language not in allowed_languages:
        return jsonify({"error": "Enter a question under 1000 characters and select a supported language."}), 400
    try:
        started = time.perf_counter()
        result = bounded_call(assistant_modes.answer, message, language, "public", seconds=55)
        save_public_conversation(
            message,
            result["response"],
            result["category"],
            result.get("source_type"),
            result.get("dataset_used"),
        )
        app.logger.info(
            "Public answer source=%s dataset=%s elapsed=%.2fs",
            result.get("source_type"),
            result.get("dataset_used"),
            time.perf_counter() - started,
        )
        return jsonify(result)
    except WorkTimeout as error:
        return jsonify({"error": str(error)}), 504
    except TranslationUnavailable as error:
        return jsonify({"error": str(error)}), 503
    except Exception:
        app.logger.exception("Public question failed")
        return jsonify({"error": "Could not process the question. Please try again."}), 503


@app.route('/api/speech', methods=['POST'])
@public_required
@rate_limit(20, 60, 'speech')
def speech_audio():
    data=request.get_json(silent=True) or {}
    text=str(data.get('text','')).strip()
    language=data.get('language','en')
    if not text or len(text)>6000:
        return jsonify({'error':'Speech requires an answer under 6000 characters.'}),400
    try:
        audio=bounded_call(synthesize,text,language,seconds=25)
        response=Response(audio,mimetype='audio/mpeg')
        response.headers['Cache-Control']='no-store'
        return response
    except ValueError as error:
        return jsonify({'error':str(error)}),503
    except WorkTimeout as error:
        return jsonify({'error':str(error)}),504
    except Exception:
        return jsonify({'error':'The speech provider could not generate audio. Check internet access and the selected speech backend.'}),503


@app.route("/login", methods=["GET", "POST"])
@rate_limit(20, 900, "judge-login")
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()[:150]
        password = request.form.get("password", "")
        now = time.time()
        with sqlite3.connect(DB_PATH) as conn:
            row = conn.execute("""
                SELECT id,password_hash,role,is_active,failed_login_attempts,locked_until
                FROM users WHERE username=? AND role IN ('judge','admin')
            """, (username,)).fetchone()
            valid = False
            if row:
                user_id, password_hash, role, active, failures, locked_until = row
                if active and (not locked_until or float(locked_until) <= now):
                    valid = bool(password_hash) and check_password_hash(password_hash, password)
                    if valid:
                        conn.execute(
                            "UPDATE users SET failed_login_attempts=0,locked_until=NULL,last_login=CURRENT_TIMESTAMP WHERE id=?",
                            (user_id,),
                        )
                    else:
                        failures = int(failures or 0) + 1
                        lock = now + 900 if failures >= 5 else None
                        conn.execute(
                            "UPDATE users SET failed_login_attempts=?,locked_until=? WHERE id=?",
                            (failures, lock, user_id),
                        )
        if valid:
            # Rebuild the authenticated session after credential verification.
            # Preserve no pre-login state except a fresh CSRF token.
            session.clear()
            login_user(User(user_id, role), remember=False, fresh=True)
            rotate_csrf()
            session.modified = True

            # Defensive check: if Flask-Login could not establish the session,
            # fail here rather than redirecting the user into a login loop.
            if not current_user.is_authenticated or str(current_user.id) != str(user_id):
                app.logger.error("AIDA login session could not be established for user id=%s", user_id)
                return render_template(
                    "login.html",
                    csrf=csrf_token(),
                    error="Login session could not be established. Please enable cookies and try again.",
                ), 500

            try:
                audit_event("login_success", user_id)
            except Exception:
                pass

            return redirect(url_for("admin_home" if role == "admin" else "judge_home"))
        try:
            audit_event("login_failure", None, "Invalid credentials or locked/inactive account")
        except Exception:
            pass
        return render_template("login.html",csrf=csrf_token(), error="Invalid username or password."), 401
    return render_template("login.html", csrf=csrf_token())


@app.route("/api/csrf", methods=["GET"])
def get_csrf():
    return jsonify({"csrf_token": csrf_token()})


@app.route("/")
def home():
    return render_template("home.html")


@app.route("/judge")
@judge_required
def judge_home():
    return render_template("index.html", csrf_token=csrf_token())

@app.route("/api/sessions", methods=["GET"])
@judge_required
def list_sessions():
    return jsonify(get_user_sessions())


@app.route("/api/sessions", methods=["POST"])
@judge_required
@rate_limit(20, 60, "session-create")
def create_session():

    data = request.get_json(silent=True) or {}

    title = str(
        data.get("title", "New Judicial Case")
    ).strip()

    if not title:
        title = "New Judicial Case"

    if len(title) > 150:
        title = title[:150]

    session_id = create_chat_session(title)

    return jsonify({
        "id": session_id,
        "title": title
    })


@app.route("/api/sessions/<session_id>", methods=["GET"])
@judge_required
def get_session(session_id):

    if not session_belongs_to_user(session_id):
        return jsonify({
            "error": "Session not found."
        }), 404

    with sqlite3.connect(DB_PATH) as conn:

        messages = conn.execute("""
            SELECT
                user_message,
                bot_response,
                category,
                timestamp
            FROM conversations
            WHERE session_id=?
              AND owner_id=?
            ORDER BY id ASC
        """, (
            session_id,
            int(current_user.id)
        )).fetchall()

    documents = get_session_documents(session_id)

    return jsonify({
        "session_id": session_id,

        "messages": [
            {
                "user": row[0],
                "bot": row[1],
                "category": row[2],
                "time": row[3]
            }
            for row in messages
        ],

        "documents": [
            {
                "id": doc["id"],
                "filename": doc["filename"],
                "uploaded_at": doc["uploaded_at"]
            }
            for doc in documents
        ]
    })


@app.route("/api/sessions/<session_id>/rename", methods=["POST"])
@judge_required
@rate_limit(20, 60, "session-rename")
def rename_session_api(session_id):

    data = request.get_json(silent=True) or {}
    title = str(data.get("title", "")).strip()

    if not title:
        return jsonify({"error": "Case title is required."}), 400

    if len(title) > 150:
        return jsonify({"error": "Case title must be under 150 characters."}), 400

    if not session_belongs_to_user(session_id):
        return jsonify({"error": "Judicial case not found."}), 404

    try:
        update_session_title(session_id, title)

        audit_event(
            "judicial_case_renamed",
            int(current_user.id),
            f"session_id={session_id}"
        )

        return jsonify({
            "success": True,
            "message": "Judicial case renamed successfully.",
            "title": title
        })

    except Exception:
        app.logger.exception("CASE RENAME ERROR")
        return jsonify({"error": "Could not rename judicial case."}), 500


@app.route("/api/sessions/<session_id>", methods=["DELETE"])
@judge_required
@rate_limit(10, 60, "session-delete")
def delete_session_api(session_id):

    user_id = int(current_user.id)

    # Only the owner can delete the case.
    if not session_belongs_to_user(session_id):
        return jsonify({"error": "Judicial case not found."}), 404

    document_paths = []

    try:
        with sqlite3.connect(DB_PATH) as conn:

            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN IMMEDIATE")

            # Confirm ownership again inside the transaction.
            case = conn.execute("""
                SELECT id FROM chat_sessions
                WHERE id=? AND owner_id=?
            """, (session_id, user_id)).fetchone()

            if not case:
                return jsonify({
                    "error": "Judicial case not found."
                }), 404

            # Collect uploaded document paths.
            rows = conn.execute("""
                SELECT file_path FROM documents
                WHERE session_id=? AND owner_id=?
            """, (session_id, user_id)).fetchall()

            document_paths = [row[0] for row in rows if row[0]]

            # Delete conversations.
            conn.execute("""
                DELETE FROM conversations
                WHERE session_id=? AND owner_id=?
            """, (session_id, user_id))

            # Delete document records.
            conn.execute("""
                DELETE FROM documents
                WHERE session_id=? AND owner_id=?
            """, (session_id, user_id))

            # Delete the judicial case itself.
            conn.execute("""
                DELETE FROM chat_sessions
                WHERE id=? AND owner_id=?
            """, (session_id, user_id))

            conn.commit()

        # Remove physical uploaded files safely.
        session_folder = (
            Path(UPLOAD_FOLDER) / str(user_id) / session_id
        ).resolve()

        for file_path in document_paths:
            try:
                target = Path(file_path).resolve()

                # Never delete files outside this case's upload folder.
                target.relative_to(session_folder)

                if target.is_file():
                    target.unlink()

            except (ValueError, OSError):
                app.logger.warning(
                    "Could not safely remove case document."
                )

        # Remove the empty case upload folder.
        try:
            session_folder.rmdir()
        except OSError:
            pass

        audit_event(
            "judicial_case_deleted",
            user_id,
            f"session_id={session_id}"
        )

        return jsonify({
            "success": True,
            "message": "Judicial case deleted successfully."
        })

    except Exception:
        app.logger.exception("CASE DELETE ERROR")

        return jsonify({
            "error": "Could not delete judicial case."
        }), 500

@app.route("/api/chat", methods=["POST"])
@judge_required
@rate_limit(30, 60, "judge-chat")
def chat():
    data = request.get_json(silent=True) or {}

    user_msg = str(data.get("message", "")).strip()
    if not user_msg or len(user_msg) > 3500:
        return jsonify({"error": "Enter a message under 3500 characters."}), 400

    session_id = data.get("session_id")

    if not session_id:
        return jsonify({
            "error": "No judicial session selected."
        }), 400

    if not session_belongs_to_user(session_id):
        return jsonify({
            "error": "Invalid judicial session."
        }), 403
    
    selected_language = data.get("language", "auto") 

    if selected_language not in {"auto", "en", "hi", "kn", "ta", "te", "ml", "mr", "bn", "gu", "pa", "or", "ur"}:
        return jsonify({"error": "Choose a supported language."}), 400

    if selected_language == "auto":
         detected = detect_language(user_msg)
         # Short English greetings are often misidentified as another language.
         language = "en" if user_msg.isascii() or detected not in {"en", "hi", "kn", "ta", "te", "ml", "mr", "bn", "gu", "pa", "or", "ur"} else detected
    else:
        language = selected_language

    try:
        english_message = translate_to_english(user_msg, language)
    except TranslationUnavailable as error:
        return jsonify({'error': str(error)}), 503
    document_context = get_session_document_context(
    session_id
)

    try:
        result = bounded_call(assistant_modes.answer, english_message, language, 'judge', document_context, seconds=55)
    except WorkTimeout as error:
        return jsonify({'error':str(error)}),504
    except TranslationUnavailable as error:
        return jsonify({'error':str(error)}),503
    language=result['language']

    save_conversation(
        session_id,
        user_msg,
        result["response"],
        result["category"],
        source_type=result.get("source_type"),
        dataset_used=result.get("dataset_used"),
    )
    audit_event(
        "chatbot_request",
        int(current_user.id),
        f"source_type={result.get('source_type')};dataset={result.get('dataset_used') or ''}",
    )

    return jsonify({
        "response": result["response"],
        "sources": result.get("sources", []),
        "elapsed_seconds": result.get("elapsed_seconds"),
        "category": result["category"],
        "urgent": result["urgent"],
        "language": language,
        "timestamp": datetime.now().strftime("%I:%M %p")
    })

@app.route("/api/upload-document", methods=["POST"])
@judge_required
@rate_limit(10, 300, "document-upload")
def upload_document():

    session_id = request.form.get("session_id")

    if not session_id:
        return jsonify({
            "error": "No judicial session selected."
        }), 400

    if not session_belongs_to_user(session_id):
        return jsonify({
            "error": "Invalid judicial session."
        }), 403

    if "document" not in request.files:
        return jsonify({
            "error": "No document uploaded"
        }), 400

    file = request.files["document"]

    if file.filename == "":
        return jsonify({
            "error": "No selected file"
        }), 400

    allowed_extensions = [
        ".pdf",
        ".docx",
        ".txt"
    ]

    if not any(
        file.filename.lower().endswith(ext)
        for ext in allowed_extensions
    ):
        return jsonify({
            "error": "Only PDF, DOCX and TXT files are allowed"
        }), 400

    # ---------------------------------------
    # CLEAN ORIGINAL FILENAME + CONTENT CHECK
    # ---------------------------------------

    filename = secure_filename(file.filename)
    extension = Path(filename).suffix.lower()
    if extension not in {".pdf", ".docx", ".txt"}:
        return jsonify({"error": "Unsupported file type."}), 400

    # Inspect a small prefix before saving. This is not a malware scanner, but
    # blocks obvious executable/content mismatches.
    prefix = file.stream.read(8)
    file.stream.seek(0)
    if extension == ".pdf" and not prefix.startswith(b"%PDF"):
        return jsonify({"error": "The uploaded file is not a valid PDF."}), 400
    if extension == ".docx" and not prefix.startswith(b"PK"):
        return jsonify({"error": "The uploaded file is not a valid DOCX container."}), 400

    if not filename:
        return jsonify({
            "error": "Invalid filename."
        }), 400

    # ---------------------------------------
    # CREATE SESSION UPLOAD FOLDER
    # ---------------------------------------

    session_upload_folder = os.path.join(
        UPLOAD_FOLDER,
        str(current_user.id),
        session_id
    )

    os.makedirs(
        session_upload_folder,
        exist_ok=True
    )

    # ---------------------------------------
    # CREATE UNIQUE STORED FILENAME
    # ---------------------------------------

    stored_filename = (
        uuid.uuid4().hex
        + "_"
        + filename
    )

    file_path = os.path.join(
        session_upload_folder,
        stored_filename
    )

    # ---------------------------------------
    # SAVE PHYSICAL FILE
    # ---------------------------------------

    file.save(file_path)

    # ---------------------------------------
    # AUTOMATICALLY NAME NEW CASE
    # ---------------------------------------

    current_title = None

    with sqlite3.connect(DB_PATH) as conn:

        row = conn.execute("""
            SELECT title
            FROM chat_sessions
            WHERE id=?
              AND owner_id=?
        """, (
            session_id,
            int(current_user.id)
        )).fetchone()

    if row:
        current_title = row[0]

    if (
        not current_title
        or current_title == "New Judicial Case"
    ):
        update_session_title(
            session_id,
            filename
        )

    # ---------------------------------------
    # EXTRACT DOCUMENT TEXT
    # ---------------------------------------

    extracted_text = extract_document_text(
        file_path
    )

    if (
        not extracted_text
        or not extracted_text.strip()
    ):
        return jsonify({
            "error": "Could not extract text from document"
        }), 400

    # ---------------------------------------
    # SAVE DOCUMENT INTO DATABASE
    # ---------------------------------------

    with sqlite3.connect(DB_PATH) as conn:

        cursor = conn.execute("""
            INSERT INTO documents (
                session_id,
                owner_id,
                original_filename,
                stored_filename,
                file_path,
                mime_type,
                extracted_text
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            session_id,
            int(current_user.id),
            filename,
            stored_filename,
            file_path,
            file.mimetype,
            extracted_text
        ))

        document_id = cursor.lastrowid

    audit_event("document_upload", int(current_user.id), f"document_id={document_id};filename={filename}")

    # ---------------------------------------
    # COMPARE WITH DISPOSED CASES
    # ---------------------------------------

    similar_cases = find_similar_disposed_cases(
        extracted_text,
        threshold=DOCUMENT_SIMILARITY_THRESHOLD,
        include_judgement=False
    )

    # ---------------------------------------
    # GENERATE AI ANALYSIS
    # ---------------------------------------

    if similar_cases:

        final_judgement = generate_ai_final_judgement(
            extracted_text,
            similar_cases
        )

        final_response = (
            "📄 Document Scanned Successfully\n\n"
            "I extracted the text from your document "
            "and compared it with disposed cases.\n\n"
            + similar_cases
            + "\n\n==============================\n\n"
            + final_judgement
        )

        category = (
            "Document Similarity + Final Judgement"
        )

    else:

        ai_analysis = fallback_legal_analysis(
            extracted_text
        )

        final_judgement = generate_ai_final_judgement(
            extracted_text,
            "No strong similar disposed case found."
        )

        final_response = (
            "📄 Document Scanned Successfully\n\n"
            "No strong similar disposed case was found.\n\n"
            + ai_analysis
            + "\n\n==============================\n\n"
            + final_judgement
        )

        category = (
            "Document Analysis + Final Judgement"
        )

    # ---------------------------------------
    # SAVE DOCUMENT ANALYSIS INTO CHAT
    # ---------------------------------------

    save_conversation(
        session_id=session_id,
        user_msg=(
            f"Uploaded document: {filename}"
        ),
        bot_response=final_response,
        category=category,
        document_id=document_id
    )

    # ---------------------------------------
    # UPDATE SESSION TIMESTAMP
    # ---------------------------------------

    update_session_timestamp(
        session_id
    )

    # ---------------------------------------
    # RETURN RESPONSE TO FRONTEND
    # ---------------------------------------

    return jsonify({
        "success": True,
        "message": "Document uploaded successfully.",
        "document_id": document_id,
        "filename": filename,
        "session_id": session_id,
        "response": final_response,
        "category": category
    })

@app.route("/api/history/<session_id>")
@judge_required
def history(session_id):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()

    c.execute("""
        SELECT user_message, bot_response, category, timestamp
        FROM conversations
        WHERE session_id=? AND owner_id=?
        ORDER BY id DESC
        LIMIT 20
    """, (session_id, int(current_user.id)))

    rows = [
        {
            "user": r[0],
            "bot": r[1],
            "category": r[2],
            "time": r[3]
        }
        for r in c.fetchall()
    ]

    conn.close()
    return jsonify(rows)


@app.route("/api/reload-data", methods=["POST"])
@judge_required
@rate_limit(5, 300, "reload-data")
def reload_data():
    kb.load_data()

    return jsonify({
        "status": "reloaded",
        "entries": len(kb.qa_df)
    })


@app.route("/api/stats")
@judge_required
def stats():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()

    c.execute("SELECT COUNT(*) FROM conversations WHERE owner_id=?", (int(current_user.id),))
    total = c.fetchone()[0]

    c.execute("""
        SELECT category, COUNT(*) as cnt
        FROM conversations
        WHERE owner_id=?
        GROUP BY category
        ORDER BY cnt DESC
        LIMIT 5
    """, (int(current_user.id),))

    top_cats = [
        {
            "category": r[0],
            "count": r[1]
        }
        for r in c.fetchall()
    ]

    conn.close()

    return jsonify({
        "total_conversations": total,
        "top_categories": top_cats
    })


@app.route("/public/history", methods=["GET"])
@public_required
def public_history_page():
    return render_template("public.html", account_csrf=account_csrf())

@app.route("/api/history", methods=["GET"])
@login_required
def list_history():
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute("""
            SELECT id,session_id,user_message,bot_response,category,source_type,dataset_used,timestamp
            FROM conversations
            WHERE owner_id=?
            ORDER BY id DESC
            LIMIT 100
        """, (int(current_user.id),)).fetchall()
    return jsonify([
        {"id": r[0], "session_id": r[1], "user": r[2], "assistant": r[3],
         "category": r[4], "source_type": r[5], "dataset_used": r[6], "timestamp": r[7]}
        for r in rows
    ])


@app.route("/api/public/history", methods=["GET"])
@public_required
def public_history():
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute("""
            SELECT id,user_message,bot_response,category,source_type,dataset_used,timestamp
            FROM conversations
            WHERE owner_id=?
            ORDER BY id DESC
            LIMIT 50
        """, (int(current_user.id),)).fetchall()
    return jsonify([
        {
            "id": r[0], "user": r[1], "assistant": r[2], "category": r[3],
            "source_type": r[4], "dataset_used": r[5], "timestamp": r[6]
        }
        for r in rows
    ])


@app.route("/api/documents", methods=["GET"])
@login_required
def list_documents():
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute("""
            SELECT id,session_id,original_filename,uploaded_at
            FROM documents
            WHERE owner_id=?
            ORDER BY id DESC
            LIMIT 100
        """, (int(current_user.id),)).fetchall()
    return jsonify([
        {"id": r[0], "session_id": r[1], "filename": r[2], "uploaded_at": r[3]}
        for r in rows
    ])


@app.route("/api/public/documents", methods=["GET"])
@public_required
def public_documents():
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute("""
            SELECT id,original_filename,uploaded_at
            FROM documents
            WHERE owner_id=?
            ORDER BY id DESC
            LIMIT 100
        """, (int(current_user.id),)).fetchall()
    return jsonify([
        {"id": r[0], "filename": r[1], "uploaded_at": r[2]} for r in rows
    ])


@app.route("/admin")
@admin_required
def admin_home():
    return render_template("admin.html", csrf=csrf_token())


@app.route("/api/users", methods=["GET"])
@admin_required
def users_api():
    return admin_users()

@app.route("/api/admin/users", methods=["GET"])
@admin_required
def admin_users():
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute("""
            SELECT id,full_name,email,username,role,is_active,created_at,last_login,
                   failed_login_attempts,locked_until
            FROM users ORDER BY id
        """).fetchall()
    return jsonify([
        {
            "id": r[0], "full_name": r[1], "email": r[2], "username": r[3],
            "role": r[4], "is_active": bool(r[5]), "created_at": r[6],
            "last_login": r[7], "failed_login_attempts": r[8],
            "locked_until": r[9],
        } for r in rows
    ])


@app.route("/api/admin/users/<int:user_id>/status", methods=["POST"])
@admin_required
def admin_user_status(user_id):
    data = request.get_json(silent=True) or {}
    active = bool(data.get("is_active"))
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute("SELECT role FROM users WHERE id=?", (user_id,)).fetchone()
        if not row:
            return jsonify({"error": "User not found."}), 404
        if user_id == int(current_user.id):
            return jsonify({"error": "You cannot disable your own account."}), 400
        conn.execute(
            "UPDATE users SET is_active=?,locked_until=NULL WHERE id=?",
            (1 if active else 0, user_id),
        )
    audit_event("admin_user_status_change", int(current_user.id), f"user_id={user_id};active={active}")
    return jsonify({"success": True})


@app.route("/api/admin/audit", methods=["GET"])
@admin_required
def admin_audit():
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute("""
            SELECT id,user_id,event_type,ip_address,details,created_at
            FROM audit_logs ORDER BY id DESC LIMIT 200
        """).fetchall()
    return jsonify([
        {"id": r[0], "user_id": r[1], "event_type": r[2],
         "ip_address": r[3], "details": r[4], "created_at": r[5]}
        for r in rows
    ])


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    user_id = int(current_user.id)
    logout_user()
    session.clear()
    rotate_csrf()
    try:
        audit_event("logout", user_id)
    except Exception:
        pass
    return redirect("/")


init_db()
configure_accounts(app, DB_PATH, User)
try:
    export_users_excel()
except Exception as exc:
    app.logger.warning('Could not refresh users.xlsx: %s', type(exc).__name__)
assistant_modes = AssistantModes(Indian_df,kb.qa_df,disposed_df,ongoing_df)

if __name__ == "__main__":
    print("⚖️ AIDA Server starting at http://127.0.0.1:5000")
    app.run(debug=False, port=5000)
    
