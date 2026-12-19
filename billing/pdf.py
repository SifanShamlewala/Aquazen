import io

from django.template.loader import render_to_string
from xhtml2pdf import pisa


def render_pdf(template, context):
    """HTML template -> PDF bytes via xhtml2pdf. Raises RuntimeError on failure."""
    html = render_to_string(template, context)
    buf = io.BytesIO()
    result = pisa.CreatePDF(html, dest=buf, encoding="utf-8")
    if result.err:
        raise RuntimeError("PDF generation failed")
    return buf.getvalue()
