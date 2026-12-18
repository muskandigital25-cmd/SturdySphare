import os
import re
import sqlite3
import uuid
from datetime import datetime
from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS
from werkzeug.utils import secure_filename

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR", BASE_DIR)
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
DB_PATH = os.path.join(DATA_DIR, "studysphare.db")

os.makedirs(UPLOAD_DIR, exist_ok=True)

ADMIN_KEY = (os.environ.get("ADMIN_KEY") or "admin123").strip()

app = Flask(__name__)
CORS(app, resources={r"/api/*": {"origins": "*"}})
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024  # 25 MB


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject TEXT NOT NULL,
                title TEXT NOT NULL,
                url TEXT NOT NULL,
                category TEXT DEFAULT 'notes',
                source_type TEXT DEFAULT 'link',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                identifier TEXT UNIQUE NOT NULL,
                role TEXT DEFAULT 'student',
                last_login TEXT NOT NULL
            )
            """
        )
        count = conn.execute("SELECT COUNT(*) AS c FROM notes").fetchone()["c"]
        if count == 0:
            samples = [
                (
                    "English",
                    "52 Voice Change PYQs & Active-Passive Rules PDF",
                    "https://muskandigital25-cmd.github.io/SturdySphare/pdfs/voice-change-pyqs.pdf",
                    "pyqs",
                    "link",
                ),
                (
                    "English",
                    "Nelson Mandela: Long Walk to Freedom Notes PDF",
                    "https://muskandigital25-cmd.github.io/SturdySphare/pdfs/nelson-mandela-notes.pdf",
                    "notes",
                    "link",
                ),
                (
                    "Science",
                    "Light: Reflection & Refraction Quick Notes PDF",
                    "https://muskandigital25-cmd.github.io/SturdySphare/pdfs/light-reflection-refraction.pdf",
                    "notes",
                    "link",
                ),
            ]
            now = datetime.utcnow().isoformat()
            for subj, title, url, cat, stype in samples:
                conn.execute(
                    """
                    INSERT INTO notes (subject, title, url, category, source_type, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (subj, title, url, cat, stype, now),
                )
        conn.commit()


def is_admin_authorized():
    provided = (
        request.headers.get("X-Admin-Key")
        or request.args.get("admin_key")
        or ""
    ).strip()
    if not provided and request.is_json:
        provided = str((request.get_json(silent=True) or {}).get("admin_key") or "").strip()
    return provided == ADMIN_KEY


def normalize_drive_url(url: str) -> str:
    url = (url or "").strip()
    match = re.search(r"drive\.google\.com/file/d/([a-zA-Z0-9_-]+)", url)
    if match:
        file_id = match.group(1)
        return f"https://drive.google.com/file/d/{file_id}/preview"
    return url


@app.route("/api/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "service": "StudySphare API", "online": True})


@app.route("/api/admin/verify", methods=["POST"])
def verify_admin():
    if not is_admin_authorized():
        return jsonify({"ok": False, "error": "Unauthorized admin key"}), 401
    return jsonify({"ok": True, "role": "admin"})


@app.route("/api/auth/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or {}
    identifier = (data.get("identifier") or "").strip()
    if not identifier:
        return jsonify({"ok": False, "error": "Username or email is required"}), 400

    admin_key = (data.get("admin_key") or "").strip()
    role = "admin" if (admin_key and admin_key == ADMIN_KEY) else "student"
    now = datetime.utcnow().isoformat()

    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO users (identifier, role, last_login)
            VALUES (?, ?, ?)
            ON CONFLICT(identifier) DO UPDATE SET
                role = CASE WHEN excluded.role = 'admin' THEN 'admin' ELSE users.role END,
                last_login = excluded.last_login
            """,
            (identifier, role, now),
        )
        conn.commit()

    return jsonify({"ok": True, "identifier": identifier, "role": role})


@app.route("/api/notes", methods=["GET"])
def get_notes():
    subject = (request.args.get("subject") or "").strip()
    category = (request.args.get("category") or "").strip().lower()
    query = "SELECT * FROM notes WHERE 1=1"
    params = []

    if subject and subject.lower() != "all":
        query += " AND LOWER(subject) = LOWER(?)"
        params.append(subject)

    if category and category != "all":
        query += " AND LOWER(category) = ?"
        params.append(category)

    query += " ORDER BY id DESC"

    with get_db() as conn:
        rows = conn.execute(query, params).fetchall()

    return jsonify({"ok": True, "notes": [dict(r) for r in rows]})


@app.route("/api/notes", methods=["POST"])
def add_note():
    if not is_admin_authorized():
        return jsonify({"ok": False, "error": "Unauthorized admin key"}), 401

    data = request.get_json(silent=True) or {}
    subject = (data.get("subject") or "General").strip()
    title = (data.get("title") or "").strip()
    category = (data.get("category") or "notes").strip().lower()
    if category not in ("notes", "pyqs"):
        category = "notes"
    url = normalize_drive_url(data.get("url") or "")
    source_type = (data.get("source_type") or "link").strip()

    if not title or not url:
        return jsonify({"ok": False, "error": "Title and PDF URL are required"}), 400

    now = datetime.utcnow().isoformat()
    with get_db() as conn:
        cur = conn.execute(
            """
            INSERT INTO notes (subject, title, url, category, source_type, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (subject, title, url, category, source_type, now),
        )
        note_id = cur.lastrowid
        conn.commit()
        row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()

    return jsonify({"ok": True, "note": dict(row)}), 201


@app.route("/api/upload-pdf", methods=["POST"])
def upload_pdf():
    if not is_admin_authorized():
        return jsonify({"ok": False, "error": "Unauthorized admin key"}), 401

    if "file" not in request.files:
        return jsonify({"ok": False, "error": "No PDF file provided"}), 400

    file = request.files["file"]
    if not file.filename:
        return jsonify({"ok": False, "error": "Empty filename"}), 400

    safe_name = secure_filename(file.filename)
    if not safe_name.lower().endswith(".pdf"):
        return jsonify({"ok": False, "error": "Only PDF files are allowed"}), 400

    stored_name = f"{uuid.uuid4().hex[:10]}_{safe_name}"
    save_path = os.path.join(UPLOAD_DIR, stored_name)
    file.save(save_path)

    subject = (request.form.get("subject") or "General").strip()
    category = (request.form.get("category") or "notes").strip().lower()
    if category not in ("notes", "pyqs"):
        category = "notes"
    title = (request.form.get("title") or safe_name.replace(".pdf", "")).strip()
    file_url = request.host_url.rstrip("/") + f"/api/files/{stored_name}"
    now = datetime.utcnow().isoformat()

    with get_db() as conn:
        cur = conn.execute(
            """
            INSERT INTO notes (subject, title, url, category, source_type, created_at)
            VALUES (?, ?, ?, ?, 'upload', ?)
            """,
            (subject, title, file_url, category, now),
        )
        note_id = cur.lastrowid
        conn.commit()
        row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()

    return jsonify({"ok": True, "url": file_url, "note": dict(row)}), 201


@app.route("/api/files/<path:filename>", methods=["GET"])
def serve_uploaded_pdf(filename):
    return send_from_directory(UPLOAD_DIR, filename, as_attachment=False)


@app.route("/api/notes/<int:note_id>", methods=["DELETE"])
def delete_note(note_id):
    if not is_admin_authorized():
        return jsonify({"ok": False, "error": "Unauthorized admin key"}), 401
    with get_db() as conn:
        conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        conn.commit()
    return jsonify({"ok": True})


@app.route("/api/admin/overview", methods=["GET"])
def admin_overview():
    if not is_admin_authorized():
        return jsonify({"ok": False, "error": "Unauthorized admin key"}), 401
    with get_db() as conn:
        notes_count = conn.execute("SELECT COUNT(*) AS c FROM notes").fetchone()["c"]
        users_count = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
        users = conn.execute(
            "SELECT identifier, role, last_login FROM users ORDER BY id DESC LIMIT 20"
        ).fetchall()
    return jsonify(
        {
            "ok": True,
            "stats": {"notes": notes_count, "users": users_count},
            "users": [dict(u) for u in users],
        }
    )


init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
