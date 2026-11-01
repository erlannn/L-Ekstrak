import io
import re
import os
from flask import Flask, render_template, request, send_file
from fpdf import FPDF

# Mengarahkan folder templates secara absolut ke root project
template_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'templates'))
app = Flask(__name__, template_folder=template_dir)
app.config['MAX_CONTENT_LENGTH'] = None

def clean_url(url: str) -> str:
    cleaned = re.sub(r'[\u200B-\u200D\uFEFF\u2060\u00A0]', '', url)
    return cleaned.strip(' \t\n\r*.,;')

def generate_pdf_bytes(links):
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    pdf.set_font("Helvetica", style="B", size=16)
    pdf.set_text_color(20, 20, 20)
    pdf.cell(0, 10, text=" ", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    pdf.set_font("Helvetica", size=9)
    if not links:
        pdf.set_text_color(180, 0, 0)
        pdf.cell(0, 8, text="Tidak ada tautan (URL) yang ditemukan.", new_x="LMARGIN", new_y="NEXT")
    else:
        pdf.set_text_color(0, 102, 204)
        for link in links:
            safe_link = link.encode('ascii', errors='ignore').decode('ascii')
            if safe_link:
                pdf.multi_cell(0, 5, text=safe_link, link=safe_link)
                pdf.ln(1.5)

    buffer = io.BytesIO()
    pdf.output(buffer)
    buffer.seek(0)
    return buffer

# Tangkap semua variasi path yang mungkin dikirim oleh Vercel
@app.route('/', defaults={'path': ''}, methods=['GET', 'POST'])
@app.route('/<path:path>', methods=['GET', 'POST'])
def handle_all_routes(path):
    if request.method == "POST":
        text_content = ""
        uploaded_file = request.files.get("file_upload")
        if uploaded_file and uploaded_file.filename != "":
            try:
                text_content = uploaded_file.read().decode("utf-8", errors="ignore")
            except Exception:
                pass

        if not text_content:
            text_content = request.form.get("raw_text", "")

        text_content = re.sub(r'[\u200B-\u200D\uFEFF\u2060\u00A0]', ' ', text_content)
        url_pattern = r'https?://[A-Za-z0-9\-._~:/?#\[\]@!$&\'()*+,;%=]+'
        raw_links = re.findall(url_pattern, text_content)
        cleaned_links = [clean_url(link) for link in raw_links if clean_url(link)]

        pdf_buffer = generate_pdf_bytes(cleaned_links)
        return send_file(
            pdf_buffer,
            as_attachment=True,
            download_name="daftar_link.pdf",
            mimetype="application/pdf"
        )

    return render_template("index.html")

if __name__ == "__main__":
    app.run(debug=True)