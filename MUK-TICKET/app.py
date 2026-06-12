import os
import uuid
from datetime import datetime

from flask import Flask, jsonify, render_template, request, send_file

from data_processor import apply_filters, compute_stats, df_to_preview, get_filter_options, load_csv
from pdf_generator import generate_report

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # 50 MB

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
REPORT_DIR = os.path.join(BASE_DIR, "reports")
LOGO_DIR = os.path.join(BASE_DIR, "static", "logos")

for d in (UPLOAD_DIR, REPORT_DIR, LOGO_DIR):
    os.makedirs(d, exist_ok=True)

_loaded_data: dict = {}


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/upload", methods=["POST"])
def upload_csv():
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files["file"]
    if not file.filename or not file.filename.lower().endswith(".csv"):
        return jsonify({"error": "Please upload a CSV file"}), 400

    file_id = str(uuid.uuid4())[:8]
    filename = f"{file_id}_{file.filename}"
    filepath = os.path.join(UPLOAD_DIR, filename)
    file.save(filepath)

    try:
        df = load_csv(filepath)
    except Exception as e:
        os.unlink(filepath)
        return jsonify({"error": f"Failed to parse CSV: {e}"}), 400

    _loaded_data[file_id] = {"df": df, "filepath": filepath, "original_name": file.filename}

    options = get_filter_options(df)
    stats = compute_stats(df)
    preview = df_to_preview(df)

    return jsonify({
        "file_id": file_id,
        "filename": file.filename,
        "total_rows": len(df),
        "options": options,
        "stats": stats,
        "preview": preview,
    })


@app.route("/filter", methods=["POST"])
def filter_data():
    body = request.get_json(silent=True) or {}
    file_id = body.get("file_id")

    if not file_id or file_id not in _loaded_data:
        return jsonify({"error": "No data loaded. Upload a CSV first."}), 400

    df = _loaded_data[file_id]["df"]

    filtered = apply_filters(
        df,
        tags=body.get("tags"),
        types=body.get("types"),
        groups=body.get("groups"),
        email_domains=body.get("email_domains"),
        subject_contains=body.get("subject_contains"),
        tags_mode=body.get("tags_mode", "exclude"),
        types_mode=body.get("types_mode", "exclude"),
        groups_mode=body.get("groups_mode", "exclude"),
        email_domains_mode=body.get("email_domains_mode", "exclude"),
        subject_contains_mode=body.get("subject_contains_mode", "exclude"),
    )

    stats = compute_stats(filtered)
    preview = df_to_preview(filtered)

    return jsonify({
        "total_rows": len(filtered),
        "stats": stats,
        "preview": preview,
    })


@app.route("/upload-logo", methods=["POST"])
def upload_logo():
    if "logo" not in request.files:
        return jsonify({"error": "No logo provided"}), 400

    logo = request.files["logo"]
    if not logo.filename:
        return jsonify({"error": "Empty filename"}), 400

    ext = os.path.splitext(logo.filename)[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".gif", ".svg"):
        return jsonify({"error": "Unsupported image format"}), 400

    logo_filename = f"logo{ext}"
    logo_path = os.path.join(LOGO_DIR, logo_filename)
    logo.save(logo_path)

    return jsonify({"logo_path": logo_path, "logo_filename": logo_filename})


@app.route("/generate-pdf", methods=["POST"])
def generate_pdf():
    body = request.get_json(silent=True) or {}
    file_id = body.get("file_id")

    if not file_id or file_id not in _loaded_data:
        return jsonify({"error": "No data loaded. Upload a CSV first."}), 400

    df = _loaded_data[file_id]["df"]

    filtered = apply_filters(
        df,
        tags=body.get("tags"),
        types=body.get("types"),
        groups=body.get("groups"),
        email_domains=body.get("email_domains"),
        subject_contains=body.get("subject_contains"),
        tags_mode=body.get("tags_mode", "exclude"),
        types_mode=body.get("types_mode", "exclude"),
        groups_mode=body.get("groups_mode", "exclude"),
        email_domains_mode=body.get("email_domains_mode", "exclude"),
        subject_contains_mode=body.get("subject_contains_mode", "exclude"),
    )

    if len(filtered) == 0:
        return jsonify({"error": "No tickets match the selected filters."}), 400

    stats = compute_stats(filtered)

    logo_files = [
        f for f in os.listdir(LOGO_DIR)
        if f.startswith("logo") and os.path.splitext(f)[1].lower() in (".png", ".jpg", ".jpeg", ".gif")
    ]
    logo_path = os.path.join(LOGO_DIR, logo_files[0]) if logo_files else None

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    original = _loaded_data[file_id].get("original_name", "report")
    base_name = os.path.splitext(original)[0]
    pdf_filename = f"{base_name}_report_{timestamp}.pdf"
    pdf_path = os.path.join(REPORT_DIR, pdf_filename)

    generate_report(
        df=filtered,
        stats=stats,
        output_path=pdf_path,
        logo_path=logo_path,
    )

    return send_file(pdf_path, as_attachment=True, download_name=pdf_filename)


if __name__ == "__main__":
    app.run(debug=True, port=5000)
