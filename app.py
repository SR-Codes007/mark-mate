import os
import json
import sqlite3
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, session, jsonify
from google import genai
from google.genai import types

app = Flask(__name__)
app.secret_key = "super_secret_key_change_this"

# Paste your API key from Google AI Studio below
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "AIzaSyDAWRxsMPqqRT-8-4h9TG2ujyqmC0tQ9Bw")
client = genai.Client(api_key=GEMINI_API_KEY)

VALID_ID = "admin"
VALID_PASSWORD = "1234"
DB_PATH = "/tmp/markmate.db" if os.environ.get("VERCEL") else "Answer_Grader_Google/markmate.db"

def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS grades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_name TEXT NOT NULL,
                topic TEXT NOT NULL,
                awarded_marks REAL NOT NULL,
                max_marks REAL NOT NULL,
                weak_areas TEXT,
                details_json TEXT,
                created_at TEXT NOT NULL
            )
        """)

init_db()

@app.route("/", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        entered_id = request.form.get("user_id", "").strip()
        entered_password = request.form.get("password", "")
        if entered_id == VALID_ID and entered_password == VALID_PASSWORD:
            session["logged_in"] = True
            session["user_id"] = entered_id
            return redirect(url_for("home"))
        else:
            error = "Invalid ID or Password. Try again."
    return render_template("login.html", error=error)

@app.route("/home")
def home():
    if not session.get("logged_in"):
        return redirect(url_for("login"))
    return render_template("home.html", user_id=session.get("user_id"))

@app.route("/grade", methods=["POST"])
def grade():
    if not session.get("logged_in"):
        return jsonify({"error": "Unauthorized. Please log in again."}), 401

    student_file = request.files.get("student_sheet")
    student_name = request.form.get("student_name", "").strip() or "Unnamed Student"
    topic = request.form.get("topic", "").strip() or "General Assessment"
    answer_key_text = request.form.get("answer_key_text", "").strip()
    answer_key_file = request.files.get("answer_key_file")

    if not student_file or student_file.filename == "":
        return jsonify({"error": "Please upload or snap a Student Answer Sheet."}), 400

    try:
        prompt = (
            "You are MarkMate, an expert teacher's grading assistant capable of reading messy student handwriting. "
            "Grade the Student Answer Sheet strictly according to the provided Answer Key / Rubric (or standard academic accuracy if none is provided). "
            "Return ONLY valid JSON matching this exact schema (no markdown formatting):\n"
            "{\n"
            '  "questions": [\n'
            '    {"q_num": "Q1", "awarded": 2.0, "max": 2.0, "feedback": "Clear explanation of why marks were awarded or lost"}\n'
            "  ],\n"
            '  "weak_topics": ["Topic 1", "Topic 2"],\n'
            '  "overall_summary": "summary of performance"\n'
            "}"
        )

        contents = [prompt]
        student_bytes = student_file.read()
        student_mime = student_file.mimetype or "image/jpeg"
        contents.append("Student Answer Sheet:")
        contents.append(types.Part.from_bytes(data=student_bytes, mime_type=student_mime))

        if answer_key_text:
            contents.append(f"Answer Key / Marking Rubric:\n{answer_key_text}")

        if answer_key_file and answer_key_file.filename != "":
            key_bytes = answer_key_file.read()
            key_mime = answer_key_file.mimetype or "image/jpeg"
            contents.append("Answer Key / Rubric Document:")
            contents.append(types.Part.from_bytes(data=key_bytes, mime_type=key_mime))

        models_to_try = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash"]
        response = None
        last_error = None

        for model_name in models_to_try:
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json"
                    )
                )
                break
            except Exception as model_err:
                last_error = model_err
                if "503" in str(model_err) or "UNAVAILABLE" in str(model_err):
                    continue
                raise model_err

        if response is None:
            raise last_error

        parsed = json.loads(response.text)
        parsed["student_name"] = student_name
        parsed["topic"] = topic
        return jsonify(parsed)

    except Exception as e:
        return jsonify({"error": f"Grading failed: {str(e)}"}), 500

@app.route("/approve", methods=["POST"])
def approve():
    if not session.get("logged_in"):
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json()
    student_name = data.get("student_name", "Unnamed Student")
    topic = data.get("topic", "General")
    questions = data.get("questions", [])
    weak_topics = ", ".join(data.get("weak_topics", []))

    awarded_total = sum(float(q.get("awarded", 0)) for q in questions)
    max_total = sum(float(q.get("max", 0)) for q in questions)

    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO grades (student_name, topic, awarded_marks, max_marks, weak_areas, details_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (student_name, topic, awarded_total, max_total, weak_topics, json.dumps(questions), datetime.now().strftime("%Y-%m-%d %H:%M"))
        )

    return jsonify({"status": "saved"})

@app.route("/progress", methods=["GET"])
def progress():
    if not session.get("logged_in"):
        return jsonify({"error": "Unauthorized"}), 401

    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM grades ORDER BY id DESC LIMIT 20").fetchall()

    records = [dict(r) for r in rows]
    avg_pct = 0
    if records:
        percentages = [(r["awarded_marks"] / r["max_marks"] * 100) for r in records if r["max_marks"] > 0]
        avg_pct = round(sum(percentages) / len(percentages), 1) if percentages else 0

    return jsonify({"records": records, "class_average": avg_pct, "total_graded": len(records)})

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

if __name__ == "__main__":
    app.run(debug=True)
