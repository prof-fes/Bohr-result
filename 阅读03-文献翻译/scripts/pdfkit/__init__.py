"""pdfkit -- a dependency-free PDF reader used by the skill.

Public surface:

    from pdfkit import load, extract_page
    doc = load(path_bytes)
    page = doc.pages()[0]
    content = extract_page(doc, page)

The engine is intentionally defensive: every stage records diagnostics in
``doc.notes`` instead of raising, so the caller can always produce an honest
partial result.
"""

from __future__ import annotations

from .content import Glyph, PageContent, interpret_page
from .document import PDFDocument, Page
from .fonts import PDFFont, glyph_to_unicode, parse_tounicode
from .objects import Name, PdfDict, PdfString, Ref, Stream

__all__ = [
    "PDFDocument",
    "Page",
    "Glyph",
    "PageContent",
    "PDFFont",
    "interpret_page",
    "load",
    "VERSION",
]

VERSION = "1.0.0"


def load(source):
    """Load a document from a path, bytes, or file object."""
    path = None
    if isinstance(source, (bytes, bytearray)):
        data = bytes(source)
    elif hasattr(source, "read"):
        data = source.read()
        path = getattr(source, "name", None)
    else:
        path = str(source)
        with open(path, "rb") as fh:
            data = fh.read()
    if data[:4] != b"%PDF":
        head = data[:1024]
        pos = head.find(b"%PDF")
        if pos < 0:
            raise ValueError("not a PDF file: missing %PDF header")
    return PDFDocument(data, path=path)


def extract_page(doc, page, fonts_cache=None):
    return interpret_page(doc, page, fonts_cache)
