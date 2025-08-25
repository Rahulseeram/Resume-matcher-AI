import io
import re
from typing import List, Dict, Any, Tuple

from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from PyPDF2 import PdfReader
from docx import Document

from sentence_transformers import SentenceTransformer, util

# ---------------------------
# App & Model
# ---------------------------
app = Flask(__name__, static_url_path="", static_folder=".")
CORS(app)

# Load SBERT once
MODEL = SentenceTransformer("all-MiniLM-L6-v2")

# A compact skill bank tuned to the JD themes; add more as you like
SKILL_BANK = [
    "Python","TensorFlow","PyTorch","NLP","Natural Language Processing","Computer Vision",
    "Recommendation Systems","Transformers","HuggingFace","Docker","FastAPI","Flask",
    "REST APIs","SQL","NoSQL","AWS","GCP","Azure","Kubernetes","Git","Linux","Pandas",
    "NumPy","Scikit-learn","OpenCV","Streamlit","Microservices","CI/CD","Data Structures",
    "Algorithms","Prompt Engineering","Fine-tuning","Sentence-BERT","BERT","LLM","CLIP"
]

# ---------------------------
# Utilities
# ---------------------------
def read_pdf_bytes(file_bytes: bytes) -> str:
    text = []
    with io.BytesIO(file_bytes) as f:
        reader = PdfReader(f)
        for page in reader.pages:
            t = page.extract_text() or ""
            text.append(t)
    return "\n".join(text)

def read_docx_bytes(file_bytes: bytes) -> str:
    with io.BytesIO(file_bytes) as f:
        doc = Document(f)
    return "\n".join(p.text for p in doc.paragraphs)

def read_txt_bytes(file_bytes: bytes) -> str:
    try:
        return file_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return file_bytes.decode("latin-1", errors="ignore")

def extract_text(file_storage) -> str:
    if not file_storage:
        return ""
    name = (file_storage.filename or "").lower()
    data = file_storage.read()
    if name.endswith(".pdf"):
        return read_pdf_bytes(data)
    if name.endswith(".docx") or name.endswith(".doc"):
        # python-docx reads .docx; basic .doc may fail – recommend .docx
        return read_docx_bytes(data)
    if name.endswith(".txt"):
        return read_txt_bytes(data)
    # fallback: try text
    return read_txt_bytes(data)

def clean_text(s: str) -> str:
    s = s or ""
    s = re.sub(r"\s+", " ", s).strip()
    return s

def embed(text: str):
    return MODEL.encode(clean_text(text), convert_to_tensor=True)

def compute_match(resume_text: str, jd_text: str) -> float:
    r, j = embed(resume_text), embed(jd_text)
    score = util.cos_sim(r, j).item()
    return round(score * 100, 2)

def find_missing_skills(resume_text: str, jd_text: str) -> List[str]:
    r, j = resume_text.lower(), jd_text.lower()
    missing = []
    for s in SKILL_BANK:
        sl = s.lower()
        if sl in j and sl not in r:
            missing.append(s)
    return missing

def keyword_match_percent(resume_text: str, jd_text: str) -> float:
    # crude "keyword" match over SKILL_BANK to power your progress bar
    jd_keys = [s for s in SKILL_BANK if s.lower() in jd_text.lower()]
    if not jd_keys:
        return 0.0
    hit = sum(1 for k in jd_keys if k.lower() in resume_text.lower())
    return round(100.0 * hit / len(jd_keys), 2)

def education_score(resume_text: str, jd_text: str) -> float:
    # simple heuristic: does resume meet jd’s education hints
    edu_levels = [
        ("phd", 100),
        ("doctorate", 100),
        ("master", 85),
        ("m.tech", 85),
        ("mtech", 85),
        ("m.sc", 85),
        ("msc", 85),
        ("bachelor", 70),
        ("b.tech", 70),
        ("btech", 70),
        ("b.sc", 70),
        ("bsc", 70),
    ]
    resume_l = resume_text.lower()
    jd_l = jd_text.lower()

    # target level hinted in JD
    target = 60
    for k, sc in edu_levels:
        if k in jd_l:
            target = sc
            break

    # actual in resume
    actual = 0
    for k, sc in edu_levels:
        if k in resume_l:
            actual = max(actual, sc)

    # scale vs target
    if target == 0:
        return float(actual)
    return round(min(100.0, (actual / target) * 100), 2) if target else float(actual)

def experience_score(resume_text: str, jd_text: str) -> float:
    # extract "X years" from resume and JD
    def years(text: str) -> float:
        years_list = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*\+?\s*years?", text.lower())]
        return max(years_list) if years_list else 0.0

    r_y = years(resume_text)
    j_y = years(jd_text)

    if j_y <= 0:
        return 100.0 if r_y > 0 else 60.0
    ratio = r_y / j_y
    if ratio >= 1.0:
        return 100.0
    return round(max(40.0, ratio * 100.0), 2)

def suggestions(total: float, missing: List[str]) -> List[str]:
    s = []
    if total < 70:
        s += [
            "Add more concrete, quantifiable achievements for relevant projects.",
            "Mirror the JD phrasing for key responsibilities and tools.",
            "Move highest-match experience to the top 1–2 bullets."
        ]
    elif total < 85:
        s += [
            "Tailor your summary to highlight JD keywords.",
            "Add a compact skills grid: tools, frameworks, cloud, ML libs."
        ]
    else:
        s += [
            "Great match — apply and mention 1–2 recent, relevant projects in the cover note.",
            "Double-check for any missing JD keywords."
        ]
    if missing:
        s.append("Consider adding these skills: " + ", ".join(missing[:8]) + ("…" if len(missing) > 8 else ""))
    return s

# ---------------------------
# Routes
# ---------------------------
@app.route("/")
def index():
    # Serve your existing index.html at root
    return send_from_directory(".", "index.html")

@app.route("/style.css")
def style():
    return send_from_directory(".", "style.css")

@app.route("/script.js")
def script():
    return send_from_directory(".", "script.js")

@app.route("/analyze", methods=["POST"])
def analyze():
    """
    Accepts:
      - resume (file, required)
      - jd (file, optional)
      - jd_text (text, optional)
    Returns JSON with:
      match_score, skills_score, exp_score, edu_score, keywords_score, suggestions
    """
    if "resume" not in request.files:
        return jsonify({"error": "Resume file is required"}), 400

    resume_f = request.files.get("resume")
    jd_f = request.files.get("jd")
    jd_text = request.form.get("jd_text", "")

    resume_text = extract_text(resume_f)
    jd_text_combined = extract_text(jd_f) if jd_f and jd_f.filename else jd_text

    resume_text = clean_text(resume_text)
    jd_text_combined = clean_text(jd_text_combined)

    if not resume_text or not jd_text_combined:
        return jsonify({"error": "Both resume and job description are required"}), 400

    total = compute_match(resume_text, jd_text_combined)
    missing = find_missing_skills(resume_text, jd_text_combined)
    kw_pct = keyword_match_percent(resume_text, jd_text_combined)
    exp_pct = experience_score(resume_text, jd_text_combined)
    edu_pct = education_score(resume_text, jd_text_combined)

    # For the "Skills Match" bar, use keyword coverage as proxy
    skills_pct = kw_pct

    # For "Keyword Match" bar, reuse kw_pct (or compute a different proxy)
    keywords_pct = kw_pct

    return jsonify({
        "match_score": total,
        "skills_score": round(skills_pct, 2),
        "exp_score": round(exp_pct, 2),
        "edu_score": round(edu_pct, 2),
        "keywords_score": round(keywords_pct, 2),
        "missing_skills": missing[:20],
        "suggestions": suggestions(total, missing)
    })

if __name__ == "__main__":
    # Run: python app.py
    app.run(host="0.0.0.0", port=5000, debug=True)
