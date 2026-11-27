import codecs
import io
import os
import re
from urllib.parse import quote, urlsplit, urlunsplit
from flask import Flask, Request, render_template, request, send_file
from fpdf import FPDF


class UnlimitedRequest(Request):
    """Allow arbitrarily large non-file form fields on older/newer Werkzeug versions."""
    max_form_memory_size = None


# Mengarahkan folder templates secara absolut ke root project
template_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'templates'))
app = Flask(__name__, template_folder=template_dir)
app.request_class = UnlimitedRequest
app.config['MAX_CONTENT_LENGTH'] = None
app.config['MAX_FORM_MEMORY_SIZE'] = None

CHUNK_BYTES = 262144  # 256 KB per streaming chunk
CHUNK_CHARS = 262144
MAX_LINK_CARRY_CHARS = 65536

INVISIBLE_CHARS_RE = re.compile(r'[\u200B-\u200D\uFEFF\u2060\u00A0]')
INVISIBLE_CHAR_SET = frozenset('\u200B\u200C\u200D\uFEFF\u2060\u00A0')
URL_PATTERN = re.compile(r'https?://[^\s<>"\'`{}|\\^]+', re.IGNORECASE)
TRAILING_JUNK = " \t\n\r*.,;:!?"


def clean_url(url: str) -> str:
    """Clean invisible characters and unbalanced trailing punctuation from a URL candidate."""
    cleaned = INVISIBLE_CHARS_RE.sub('', url).strip()
    while cleaned:
        prev = cleaned
        cleaned = cleaned.rstrip(TRAILING_JUNK)
        while cleaned.endswith(')') and cleaned.count(')') > cleaned.count('('):
            cleaned = cleaned[:-1]
        while cleaned.endswith(']') and cleaned.count(']') > cleaned.count('['):
            cleaned = cleaned[:-1]
        if cleaned == prev:
            break

    if not cleaned:
        return ""

    lower_prefix = cleaned[:8].lower()
    if lower_prefix.startswith("https://"):
        cleaned = "https://" + cleaned[8:]
    elif lower_prefix.startswith("http://"):
        cleaned = "http://" + cleaned[7:]
    else:
        return ""

    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return ""

    if not parts.netloc or not re.search(r'[A-Za-z0-9]', parts.netloc):
        return ""

    return cleaned


def prepare_pdf_url(url: str) -> str:
    """Convert a cleaned URL to an ASCII-safe RFC URI so Helvetica renders and links stay valid."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = f":{parts.port}" if parts.port else ""
        userinfo = ""
        if parts.username is not None:
            userinfo = quote(parts.username, safe="")
            if parts.password is not None:
                userinfo += ":" + quote(parts.password, safe="")
            userinfo += "@"

        try:
            ascii_host = host.encode("idna").decode("ascii") if host else ""
        except UnicodeError:
            ascii_host = host.encode("ascii", errors="ignore").decode("ascii")

        if ":" in ascii_host and not ascii_host.startswith("["):
            ascii_host = f"[{ascii_host}]"

        netloc = f"{userinfo}{ascii_host}{port}"
        path = quote(parts.path, safe="/:@!$&'()*+,;=-._~%")
        query = quote(parts.query, safe="=/:@!$&'()*+,;=-._~?%")
        fragment = quote(parts.fragment, safe="/:@!$&'()*+,;=-._~?%")
        return urlunsplit((parts.scheme, netloc, path, query, fragment))
    except Exception:
        return url.encode("ascii", errors="ignore").decode("ascii")


def _find_last_split(text: str) -> int:
    """Find the last whitespace split point so URLs across chunk boundaries are not truncated."""
    for idx in range(len(text) - 1, -1, -1):
        ch = text[idx]
        if ch.isspace() or ch in INVISIBLE_CHAR_SET:
            if len(text) - (idx + 1) <= MAX_LINK_CARRY_CHARS:
                return idx + 1
            break
    return max(0, len(text) - 4096)


def _extract_from_segment(segment: str, links: list) -> None:
    normalized = INVISIBLE_CHARS_RE.sub(' ', segment)
    for match in URL_PATTERN.finditer(normalized):
        cleaned = clean_url(match.group(0))
        if cleaned:
            links.append(cleaned)


def extract_links_from_chunks(chunk_iter) -> list:
    """Stream-extract URLs from an iterable of text chunks using bounded memory."""
    links = []
    carry = ""

    for chunk in chunk_iter:
        if not chunk:
            continue
        combined = carry + chunk
        split_at = _find_last_split(combined)
        segment = combined[:split_at]
        carry = combined[split_at:]
        if segment:
            _extract_from_segment(segment, links)

    if carry:
        _extract_from_segment(carry, links)

    return links


def _iter_binary_stream_chunks(stream, chunk_size: int = CHUNK_BYTES):
    decoder = codecs.getincrementaldecoder("utf-8")(errors="ignore")
    while True:
        raw = stream.read(chunk_size)
        if not raw:
            tail = decoder.decode(b"", final=True)
            if tail:
                yield tail
            break
        decoded = decoder.decode(raw, final=False)
        if decoded:
            yield decoded


def _iter_text_chunks(text: str, chunk_size: int = CHUNK_CHARS):
    for i in range(0, len(text), chunk_size):
        yield text[i:i + chunk_size]


def extract_links_from_binary_stream(stream) -> list:
    return extract_links_from_chunks(_iter_binary_stream_chunks(stream))


def extract_links_from_text(text: str) -> list:
    if not text:
        return []
    return extract_links_from_chunks(_iter_text_chunks(text))


def sanitize_provided_links(raw_links) -> list:
    """Validate links supplied by the client worker."""
    links = []
    for item in raw_links:
        if not isinstance(item, str):
            continue
        cleaned = clean_url(item)
        if cleaned:
            links.append(cleaned)
    return links


def generate_pdf_bytes(links: list) -> io.BytesIO:
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    pdf.set_font("Helvetica", size=9)
    if not links:
        pdf.set_text_color(180, 0, 0)
        pdf.cell(0, 8, text="Tidak ada tautan (URL) yang ditemukan.", new_x="LMARGIN", new_y="NEXT")
    else:
        pdf.set_text_color(0, 102, 204)
        epw = pdf.epw
        for link in links:
            safe_link = prepare_pdf_url(link)
            if not safe_link:
                continue
            if pdf.get_string_width(safe_link) <= epw:
                pdf.cell(0, 5, text=safe_link, link=safe_link, new_x="LMARGIN", new_y="NEXT")
            else:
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
        if request.is_json:
            payload = request.get_json(silent=True) or {}
            raw_links = payload.get("links", [])
            if isinstance(raw_links, list):
                cleaned_links = sanitize_provided_links(raw_links)
            else:
                cleaned_links = []
        else:
            cleaned_links = []

            uploaded_file = request.files.get("file_upload")
            if uploaded_file and uploaded_file.filename:
                cleaned_links.extend(extract_links_from_binary_stream(uploaded_file.stream))

            raw_text = request.form.get("raw_text", "")
            if raw_text:
                cleaned_links.extend(extract_links_from_text(raw_text))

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
