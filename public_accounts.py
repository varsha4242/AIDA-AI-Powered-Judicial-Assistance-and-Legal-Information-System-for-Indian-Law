"""Secure public accounts for AIDA.

SQLite is authoritative. Passwords are stored only as secure hashes.
Registration metadata is mirrored to data/users.xlsx without password fields.
"""
import hashlib
import os
import re
import secrets
import smtplib
import tempfile
import time
from email.message import EmailMessage
from functools import wraps
from pathlib import Path

import openpyxl
import sqlite3
from flask import Blueprint, request, session, render_template, redirect, url_for, abort, jsonify
from flask_login import current_user, login_user, logout_user
from werkzeug.security import generate_password_hash, check_password_hash

from security import csrf_token, rotate_csrf, rate_limit

bp = Blueprint("accounts", __name__)
DB = None
User = None


def strong_password(password):
    return (
        isinstance(password, str)
        and 12 <= len(password) <= 128
        and re.search(r"[A-Z]", password)
        and re.search(r"[a-z]", password)
        and re.search(r"\d", password)
        and re.search(r"[^A-Za-z0-9]", password)
    )


def csrf():
    return csrf_token()


def check_csrf():
    expected = csrf_token()
    provided = request.form.get("csrf") or request.headers.get("X-CSRFToken")
    if not provided or not secrets.compare_digest(expected, provided):
        abort(400, description="Invalid or missing CSRF token.")


def public_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            if request.path.startswith("/api/"):
                return jsonify({"error": "Please sign in to the public assistant."}), 401
            return redirect(url_for("accounts.signin"))
        if current_user.role not in {"user", "public", "judge", "admin"}:
            abort(403)
        return fn(*args, **kwargs)
    return wrapper


def configure(app, db, user):
    global DB, User
    DB = db
    User = user
    with sqlite3.connect(DB) as conn:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
        for name, definition in {
            "first_name": "TEXT",
            "last_name": "TEXT",
            "phone": "TEXT",
            "email": "TEXT",
            "full_name": "TEXT",
            "password_hash": "TEXT",
            "is_active": "INTEGER NOT NULL DEFAULT 1",
            "created_at": "DATETIME",
            "last_login": "DATETIME",
            "failed_login_attempts": "INTEGER NOT NULL DEFAULT 0",
            "locked_until": "REAL",
        }.items():
            if name not in columns:
                conn.execute(f"ALTER TABLE users ADD COLUMN {name} {definition}")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS public_email_unique ON users(email) WHERE email IS NOT NULL")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS password_resets "
            "(digest TEXT PRIMARY KEY,user_id INTEGER NOT NULL,expires REAL NOT NULL)"
        )
    app.register_blueprint(bp)


def page(view, **kw):
    return render_template("public_account.html", view=view, csrf=csrf(), **kw)


def _user_excel_path():
    return Path(DB).resolve().parent / "users.xlsx"


def export_users_excel():
    """Export only non-secret user metadata, atomically."""
    path = _user_excel_path()
    lock_path = path.with_suffix(".xlsx.lock")
    deadline = time.time() + 8
    fd = None
    while fd is None:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if time.time() > deadline:
                raise TimeoutError("Could not acquire users.xlsx export lock.")
            time.sleep(0.05)
    try:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Users"
        headers = [
            "User ID", "Full Name", "Email", "Role", "Account Status",
            "Registration Date", "Last Login",
        ]
        ws.append(headers)
        with sqlite3.connect(DB) as conn:
            rows = conn.execute("""
                SELECT id,
                       COALESCE(NULLIF(full_name,''), TRIM(COALESCE(first_name,'') || ' ' || COALESCE(last_name,''))),
                       email, role, is_active, created_at, last_login
                FROM users
                ORDER BY id
            """).fetchall()
        for row in rows:
            ws.append([
                row[0], row[1] or "", row[2] or "", row[3],
                "Active" if row[4] else "Disabled", row[5] or "", row[6] or "",
            ])
        for cell in ws[1]:
            cell.font = openpyxl.styles.Font(bold=True)
        fd_tmp, tmp_path = tempfile.mkstemp(prefix=".users-", suffix=".xlsx", dir=str(path.parent))
        os.close(fd_tmp)
        wb.save(tmp_path)
        os.replace(tmp_path, path)
    finally:
        if fd is not None:
            os.close(fd)
        try:
            os.remove(lock_path)
        except FileNotFoundError:
            pass


def _safe_login_user(user_id, role):
    session.clear()
    login_user(User(user_id, role), fresh=True)
    rotate_csrf()
    session.modified = True


@bp.route("/public/login", methods=["GET", "POST"])
@rate_limit(20, 900, "public-login")
def signin():
    if request.method == "POST":
        check_csrf()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        now = time.time()
        with sqlite3.connect(DB) as conn:
            row = conn.execute("""
                SELECT id,password_hash,role,is_active,failed_login_attempts,locked_until
                FROM users WHERE email=? AND role IN ('user','public')
            """, (email,)).fetchone()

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
                _safe_login_user(user_id, role)
                return redirect("/public")
        return page("login", error="Invalid email or password."), 401
    return page("login")


@bp.route("/public/register", methods=["GET", "POST"])
@rate_limit(10, 900, "public-register")
def register():
    if request.method == "POST":
        check_csrf()
        full_name = re.sub(r"\s+", " ", request.form.get("full_name", "").strip())
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        if (
            not 2 <= len(full_name) <= 120
            or not re.fullmatch(r"[A-Za-zÀ-ÖØ-öø-ÿ.' -]{2,120}", full_name)
            or not re.fullmatch(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$", email)
            or len(email) > 254
        ):
            return page("register", error="Enter a valid full name and email address."), 400
        if not strong_password(password) or password != confirm:
            return page(
                "register",
                error="Password must be 12–128 characters and include uppercase, lowercase, a number and a special character; both passwords must match.",
            ), 400

        parts = full_name.split()
        first_name, last_name = parts[0], " ".join(parts[1:]) if len(parts) > 1 else ""
        password_hash = generate_password_hash(password)

        try:
            with sqlite3.connect(DB) as conn:
                conn.execute("""
                    INSERT INTO users(
                        username,password,password_hash,role,full_name,first_name,last_name,
                        email,is_active,created_at,failed_login_attempts
                    )
                    VALUES(?,NULL,?,'user',?,?,?,?,1,CURRENT_TIMESTAMP,0)
                """, (
                    "user:" + email,
                    password_hash,
                    full_name,
                    first_name,
                    last_name,
                    email,
                ))
            export_users_excel()
        except sqlite3.IntegrityError:
            return page("register", error="This email is already registered. Sign in instead."), 409
        except Exception:
            # The database registration remains authoritative. Do not expose file errors.
            return page("register", error="Account creation could not be completed. Please try again."), 500

        return redirect(url_for("accounts.signin", registered="1"))
    return page("register")


@bp.route("/public/account", methods=["GET"])
@public_required
def account():
    with sqlite3.connect(DB) as conn:
        row = conn.execute(
            "SELECT id,full_name,email,role,is_active,created_at,last_login FROM users WHERE id=?",
            (int(current_user.id),),
        ).fetchone()
    return render_template("public_account.html", view="account", account=row, csrf=csrf())


@bp.route("/public/forgot-password", methods=["GET", "POST"])
@rate_limit(8, 900, "public-reset")
def forgot():
    if request.method == "POST":
        check_csrf()
        email = request.form.get("email", "").strip().lower()
        host = os.getenv("SMTP_HOST", "")
        sender = os.getenv("SMTP_FROM", "")
        base = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
        if host and sender and base:
            with sqlite3.connect(DB) as conn:
                row = conn.execute(
                    "SELECT id FROM users WHERE email=? AND role IN ('user','public')",
                    (email,),
                ).fetchone()
            if row:
                token = secrets.token_urlsafe(32)
                digest = hashlib.sha256(token.encode()).hexdigest()
                with sqlite3.connect(DB) as conn:
                    conn.execute("DELETE FROM password_resets WHERE user_id=? OR expires<?", (row[0], time.time()))
                    conn.execute(
                        "INSERT INTO password_resets VALUES(?,?,?)",
                        (digest, row[0], time.time() + 1800),
                    )
                msg = EmailMessage()
                msg["From"], msg["To"], msg["Subject"] = sender, email, "AIDA password reset"
                msg.set_content(
                    "Reset your AIDA password within 30 minutes: "
                    + base + "/public/reset-password/" + token
                    + "\nIgnore this email if you did not request it."
                )
                try:
                    with smtplib.SMTP(host, int(os.getenv("SMTP_PORT", "587")), timeout=10) as smtp:
                        smtp.starttls()
                        if os.getenv("SMTP_USERNAME"):
                            smtp.login(os.getenv("SMTP_USERNAME"), os.getenv("SMTP_PASSWORD", ""))
                        smtp.send_message(msg)
                except Exception:
                    with sqlite3.connect(DB) as conn:
                        conn.execute("DELETE FROM password_resets WHERE digest=?", (digest,))
        return page("forgot", notice="If the account exists, a reset message will arrive if email delivery is configured.")
    return page("forgot")


@bp.route("/public/reset-password/<token>", methods=["GET", "POST"])
@rate_limit(8, 900, "public-password-reset")
def reset(token):
    digest = hashlib.sha256(token.encode()).hexdigest()
    with sqlite3.connect(DB) as conn:
        row = conn.execute(
            "SELECT user_id FROM password_resets WHERE digest=? AND expires>?",
            (digest, time.time()),
        ).fetchone()
    if not row:
        return page("forgot", error="This reset link is invalid or expired."), 400

    if request.method == "POST":
        check_csrf()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        if not strong_password(password) or password != confirm:
            return page(
                "reset",
                error="Password must be 12–128 characters and include uppercase, lowercase, a number and a special character; both passwords must match.",
            ), 400
        with sqlite3.connect(DB) as conn:
            conn.execute("BEGIN IMMEDIATE")
            valid = conn.execute(
                "SELECT user_id FROM password_resets WHERE digest=? AND expires>?",
                (digest, time.time()),
            ).fetchone()
            if not valid:
                abort(400)
            conn.execute(
                "UPDATE users SET password_hash=?,password=NULL,failed_login_attempts=0,locked_until=NULL WHERE id=? AND role IN ('user','public')",
                (generate_password_hash(password), valid[0]),
            )
            conn.execute("DELETE FROM password_resets WHERE user_id=?", (valid[0],))
        export_users_excel()
        logout_user()
        rotate_csrf()
        return redirect(url_for("accounts.signin"))
    return page("reset")


@bp.route("/public/logout", methods=["POST"])
def signout():
    check_csrf()
    user_id = int(current_user.id) if current_user.is_authenticated else None
    logout_user()
    session.clear()
    rotate_csrf()
    if user_id:
        try:
            from app import audit_event
            audit_event("logout", user_id)
        except Exception:
            pass
    return redirect("/")
