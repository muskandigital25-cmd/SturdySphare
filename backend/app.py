import os
import sqlite3
from datetime import datetime
from flask import Flask, request, jsonify
from flask_cors import CORS
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
CORS(app)

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "studysphare.db")
ADMIN_PASSCODE = os.environ.get("STUDYSPHARE_ADMIN_KEY", "admin123")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                class_name TEXT DEFAULT 'Class 10',
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS test_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL,
                test_title TEXT NOT NULL,
                score_text TEXT NOT NULL,
                accuracy INTEGER NOT NULL,
                correct_count INTEGER NOT NULL,
                wrong_count INTEGER NOT NULL,
                skipped_count INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (student_id) REFERENCES students (id)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS notes_pdfs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject TEXT NOT NULL,
                title TEXT NOT NULL,
                pdf_url TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        existing = conn.execute("SELECT COUNT(*) AS cnt FROM notes_pdfs").fetchone()["cnt"]
        if existing == 0:
            conn.execute(
                "INSERT INTO notes_pdfs (subject, title, pdf_url, created_at) VALUES (?, ?, ?, ?)",
                (
                    "English",
                    "Nelson Mandela: Long Walk to Freedom • Notes PDF",
                    "pdfs/nelson-mandela-notes.pdf",
                    datetime.utcnow().isoformat(),
                ),
            )
        conn.commit()


@app.get("/api/health")
def health():
    return jsonify({"status": "ok", "phase": "Phase 4 Backend"})


@app.post("/api/auth/register")
def register():
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    class_name = (data.get("class_name") or "Class 10").strip()

    if not name or not email or len(password) < 4:
        return jsonify({"error": "Name, valid email, and password (min 4 chars) required."}), 400

    pw_hash = generate_password_hash(password)
    now = datetime.utcnow().isoformat()

    try:
        with get_db() as conn:
            cur = conn.execute(
                "INSERT INTO students (name, email, password_hash, class_name, created_at) VALUES (?, ?, ?, ?, ?)",
                (name, email, pw_hash, class_name, now),
            )
            conn.commit()
            student_id = cur.lastrowid
        return jsonify({
            "message": "Registration successful",
            "student": {
                "id": student_id,
                "name": name,
                "email": email,
                "class_name": class_name,
            },
        }), 201
    except sqlite3.IntegrityError:
        return jsonify({"error": "Email already registered."}), 409


@app.post("/api/auth/login")
def login():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    with get_db() as conn:
        row = conn.execute(
            "SELECT id, name, email, password_hash, class_name FROM students WHERE email = ?",
            (email,),
        ).fetchone()

    if not row or not check_password_hash(row["password_hash"], password):
        return jsonify({"error": "Invalid email or password."}), 401

    return jsonify({
        "message": "Login successful",
        "student": {
            "id": row["id"],
            "name": row["name"],
            "email": row["email"],
            "class_name": row["class_name"],
        },
    })


@app.post("/api/tests/submit")
def submit_test():
    data = request.get_json(silent=True) or {}
    student_id = data.get("student_id")
    test_title = (data.get("test_title") or "MCQ Exam").strip()
    score_text = (data.get("score_text") or "0/0").strip()
    accuracy = int(data.get("accuracy") or 0)
    correct_count = int(data.get("correct_count") or 0)
    wrong_count = int(data.get("wrong_count") or 0)
    skipped_count = int(data.get("skipped_count") or 0)

    if not student_id:
        return jsonify({"error": "student_id is required."}), 400

    now = datetime.utcnow().isoformat()
    with get_db() as conn:
        cur = conn.execute(
            """INSERT INTO test_history
               (student_id, test_title, score_text, accuracy, correct_count, wrong_count, skipped_count, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (student_id, test_title, score_text, accuracy, correct_count, wrong_count, skipped_count, now),
        )
        conn.commit()
        attempt_id = cur.lastrowid

    return jsonify({"message": "Test history saved", "id": attempt_id}), 201


@app.get("/api/tests/history/<int:student_id>")
def get_test_history(student_id):
    with get_db() as conn:
        rows = conn.execute(
            """SELECT id, test_title, score_text, accuracy, correct_count, wrong_count, skipped_count, created_at
               FROM test_history WHERE student_id = ? ORDER BY id DESC""",
            (student_id,),
        ).fetchall()
    return jsonify({"history": [dict(r) for r in rows]})


@app.get("/api/notes")
def list_notes():
    subject = request.args.get("subject")
    with get_db() as conn:
        if subject:
            rows = conn.execute(
                "SELECT id, subject, title, pdf_url, created_at FROM notes_pdfs WHERE subject = ? ORDER BY id DESC",
                (subject,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, subject, title, pdf_url, created_at FROM notes_pdfs ORDER BY id DESC"
            ).fetchall()
    return jsonify({"notes": [dict(r) for r in rows]})


@app.get("/api/admin/overview")
def admin_overview():
    key = request.headers.get("X-Admin-Key") or request.args.get("key") or ""
    if key != ADMIN_PASSCODE:
        return jsonify({"error": "Unauthorized admin key."}), 403

    with get_db() as conn:
        students = [dict(r) for r in conn.execute(
            "SELECT id, name, email, class_name, created_at FROM students ORDER BY id DESC"
        ).fetchall()]
        attempts = [dict(r) for r in conn.execute(
            """SELECT th.id, s.name AS student_name, s.email, th.test_title, th.score_text, th.accuracy, th.created_at
               FROM test_history th JOIN students s ON s.id = th.student_id ORDER BY th.id DESC"""
        ).fetchall()]
        notes = [dict(r) for r in conn.execute(
            "SELECT id, subject, title, pdf_url, created_at FROM notes_pdfs ORDER BY id DESC"
        ).fetchall()]

    return jsonify({
        "counts": {
            "students": len(students),
            "attempts": len(attempts),
            "notes": len(notes),
        },
        "students": students,
        "attempts": attempts,
        "notes": notes,
    })


@app.post("/api/admin/notes")
def admin_add_note():
    key = request.headers.get("X-Admin-Key") or ""
    if key != ADMIN_PASSCODE:
        return jsonify({"error": "Unauthorized admin key."}), 403

    data = request.get_json(silent=True) or {}
    subject = (data.get("subject") or "").strip()
    title = (data.get("title") or "").strip()
    pdf_url = (data.get("pdf_url") or "").strip()

    if not subject or not title or not pdf_url:
        return jsonify({"error": "subject, title, and pdf_url are required."}), 400

    now = datetime.utcnow().isoformat()
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO notes_pdfs (subject, title, pdf_url, created_at) VALUES (?, ?, ?, ?)",
            (subject, title, pdf_url, now),
        )
        conn.commit()
        note_id = cur.lastrowid

    return jsonify({"message": "Note PDF added", "id": note_id}), 201


@app.delete("/api/admin/notes/<int:note_id>")
def admin_delete_note(note_id):
    key = request.headers.get("X-Admin-Key") or ""
    if key != ADMIN_PASSCODE:
        return jsonify({"error": "Unauthorized admin key."}), 403

    with get_db() as conn:
        conn.execute("DELETE FROM notes_pdfs WHERE id = ?", (note_id,))
        conn.commit()

    return jsonify({"message": "Note deleted"})


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
