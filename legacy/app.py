import os, re, sqlite3
from flask import Flask, request, jsonify
from anomaly_detector import TextAnomalyDetector
from PyPDF2 import PdfReader
from pdf2image import convert_from_path
from PIL import Image, ImageEnhance
import pytesseract
from rapidfuzz import fuzz

# ---------------- Config ---------------- #
UPLOAD_FOLDER = "uploads"
VALID_FOLDER = "valid_certificates"
DB_PATH = "certificates.sqlite"
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(VALID_FOLDER, exist_ok=True)

app = Flask(__name__)
detector = TextAnomalyDetector()
valid_texts = {}
known_ids = set()
valid_fields_by_id = {}

# ---------------- OCR ---------------- #
def preprocess_image(img):
    img = img.convert('L')
    img = ImageEnhance.Contrast(img).enhance(2)
    img = img.point(lambda x: 0 if x < 140 else 255, '1')
    return img

def extract_text_with_ocr(pdf_path):
    try:
        images = convert_from_path(pdf_path)
        text = ""
        for img in images:
            img = preprocess_image(img)
            text += pytesseract.image_to_string(img, lang='eng', config='--psm 6')
        return text
    except Exception as e:
        print(f"OCR failed: {e}")
        return ""

# ---------------- Field Extraction ---------------- #
def extract_fields(text):
    text = re.sub(r"\s+", " ", text).strip()
    name_match = re.search(r"certifies that\s+([A-Z\s]{5,})\s+has", text, re.IGNORECASE)
    course_match = re.search(r"completed\s+(.*?)\s+(DATE|May|20\d{2})", text, re.IGNORECASE)
    if not course_match:
        course_match = re.search(r"(B\.Sc [A-Za-z]+ \d{4}|Bachelor of [A-Za-z &]+)", text)
    year_match = re.search(r"\b(20\d{2})\b", text)
    institution_match = re.search(r"(Crescent\s+(Institute|College|Academy)|The\s+[A-Z][a-z]+\s+University|Dr\.?\s+[A-Z][a-z]+\s+[A-Z][a-z]+)", text)
    cert_id_match = re.search(
        r"(Certificate\s*ID[:\s]*([A-Z0-9\-]+)|\b(CI\d{4}-\d{5}|C1\d{4}-\d{4}|[A-Z]{2,}-\d{4}-\d{2}-\d{2}-\d{3}-[A-Z0-9]{2})\b)",
        text, re.IGNORECASE
    )
    cert_id = cert_id_match.group(2) or cert_id_match.group(3) if cert_id_match else "Unknown"
    return {
        "certificate_id": cert_id,
        "name": name_match.group(1).strip().title() if name_match else "Unknown",
        "course": course_match.group(1).strip() if course_match else "Unknown",
        "year": year_match.group(1) if year_match else "Unknown",
        "institution": institution_match.group(1).strip() if institution_match else "Unknown"
    }

# ---------------- Fuzzy Matching ---------------- #
def match_certificate_fuzzy(text, threshold=85):
    best_score = 0
    best_file = None
    for fname, valid_text in valid_texts.items():
        score = fuzz.token_set_ratio(text, valid_text)
        if score > best_score:
            best_score = score
            best_file = fname
    return (best_score >= threshold), best_file

# ---------------- Suspicious Field Check ---------------- #
def is_field_suspicious(fields):
    suspicious_keywords = ["fake", "hacking", "imposter", "unknown university"]
    return any(word in fields.get(k, "").lower() for k in fields for word in suspicious_keywords)

# ---------------- DB Helper ---------------- #
def save_record(certificate_id, filename, student_name, course, year, institution, status):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    try:
        cursor.execute("""
            INSERT INTO certificates (certificate_id, filename, student_name, course, year, institution, status)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (certificate_id, filename, student_name, course, year, institution, status))
        conn.commit()
    except sqlite3.IntegrityError:
        print(f"⚠️ Duplicate certificate ID: {certificate_id} already exists.")
    finally:
        conn.close()

# ---------------- Load Valid Certificates ---------------- #
print("🔍 Loading valid certificates and training model...")
for fname in os.listdir(VALID_FOLDER):
    if fname.endswith(".pdf"):
        path = os.path.join(VALID_FOLDER, fname)
        try:
            reader = PdfReader(path)
            text = " ".join([page.extract_text() for page in reader.pages if page.extract_text()])
            if not text:
                text = extract_text_with_ocr(path)
            if text:
                valid_texts[fname] = text.strip()
                fields = extract_fields(text)
                cert_id = fields.get("certificate_id", "")
                if cert_id and cert_id != "Unknown":
                    known_ids.add(cert_id)
                    valid_fields_by_id[cert_id] = fields
        except Exception as e:
            print(f"❌ Error reading {fname}: {e}")

if valid_texts:
    detector.train(list(valid_texts.values()))
    print(f"✅ Model trained with {len(valid_texts)} valid certificates")
else:
    print("⚠️ No valid certificates found or readable!")

# ---------------- Routes ---------------- #
@app.route("/verify", methods=["POST"])
def verify_certificate():
    if "file" not in request.files:
        return jsonify({"error": "No file uploaded"}), 400
    file = request.files["file"]
    filepath = os.path.join(UPLOAD_FOLDER, file.filename)
    file.save(filepath)

    try:
        reader = PdfReader(filepath)
        text = " ".join([page.extract_text() for page in reader.pages if page.extract_text()])
        if not text:
            text = extract_text_with_ocr(filepath)
    except Exception as e:
        print(f"Error reading PDF: {e}")
        return jsonify({"error": "Could not read certificate"}), 500

    if not text.strip():
        return jsonify({"error": "No text extracted from certificate"}), 400

    fields = extract_fields(text)
    certificate_id = fields.get("certificate_id", "Unknown")

    # ID conflict check
    if certificate_id in valid_fields_by_id:
        ref = valid_fields_by_id[certificate_id]
        mismatches = [k for k in ["name", "course", "year"] if fields.get(k, "").lower() != ref.get(k, "").lower()]
        if mismatches:
            status = "fake"
            label = "id_conflict"
            score = 0.0
            confidence = "No Confidence"
            save_record(certificate_id, file.filename, fields["name"], fields["course"], fields["year"], fields["institution"], status)
            return jsonify({
                "certificate_id": certificate_id,
                "status": status,
                "ml_label": label,
                "ml_score": score,
                "fields": fields,
                "mismatches": mismatches
            })

    # ML layout scoring
    score, label = detector.score(text)
    confidence = "High" if score >= 0.7 else "Moderate" if score >= 0.5 else "Low"
    is_known, matched_file = match_certificate_fuzzy(text)

    # Final decision
    if is_field_suspicious(fields):
        status = "fake"
        confidence = "No confidence"

    elif is_known:
        status = "real"
        label = "matched"
        score = 1.0
        confidence = "High"

    elif label == "normal":
        status = "real"
    else:
        status = "fake"
        confidence = "No Confidence"
        if certificate_id == "Unknown":
            certificate_id = matched_file if matched_file else "Unrecognized"

    # Auto-add high confidence real certificates
    if status == "real" and confidence == "High" and certificate_id not in known_ids:
        file.stream.seek(0)
        save_path = os.path.join(VALID_FOLDER, file.filename)
        with open(save_path, "wb") as f_out:
            f_out.write(file.read())
        valid_texts[file.filename] = text.strip()
        detector.train(list(valid_texts.values()))
        known_ids.add(certificate_id)
        valid_fields_by_id[certificate_id] = fields
        print(f"✅ Added new real certificate to training folder: {file.filename}")

    save_record(certificate_id, file.filename, fields["name"], fields["course"], fields["year"], fields["institution"], status)

    return jsonify({
        "certificate_id": certificate_id,
        "status": status,
        "ml_label": label,
        "ml_score": score,
        "confidence": confidence,
        "fields": fields
    })

@app.route("/records", methods=["GET"])
def records():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM certificates ORDER BY id DESC")
    rows = cursor.fetchall()
    conn.close()
    return jsonify({"records": rows})

if __name__ == "__main__":
    app.run(debug=True)