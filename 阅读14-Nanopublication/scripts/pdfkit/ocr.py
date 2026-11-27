"""OCR escalation for pages that carry no text layer.

Order of preference mirrors what a scientific workstation is likely to have:

1. PyMuPDF (``fitz``) or pdfplumber rasterisers;
2. poppler (``pdftoppm`` / ``pdftocairo``);
3. the ``pdf-render-tool`` wrapper used by the harness image.

and for recognition: ``tesseract`` (or the ``ocr-tool`` wrapper).

If no rasteriser or no engine is present the caller gets a precise report of
what was probed, never a silently empty page.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time

__all__ = ["Capabilities", "detect", "ocr_page", "SPAWN_TIMEOUT"]

SPAWN_TIMEOUT = 120


class Capabilities:
    __slots__ = ("rasterizers", "engines", "notes")

    def __init__(self):
        self.rasterizers = []
        self.engines = []
        self.notes = []

    @property
    def available(self):
        return bool(self.rasterizers) and bool(self.engines)

    def to_dict(self):
        return {
            "ocr_available": self.available,
            "rasterizers": list(self.rasterizers),
            "engines": list(self.engines),
            "notes": list(self.notes),
        }


def _which(*names):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def detect():
    cap = Capabilities()
    try:
        import fitz  # noqa: F401

        cap.rasterizers.append("pymupdf")
    except Exception:
        cap.notes.append("pymupdf not importable")
    for exe in ("pdftoppm", "pdftocairo"):
        p = _which(exe)
        if p:
            cap.rasterizers.append(f"{exe}:{p}")
    for exe in ("pdf-render-tool", "pdf_render_tool", "pdfrender"):
        p = _which(exe)
        if p:
            cap.rasterizers.append(f"{exe}:{p}")
    p = _which("tesseract")
    if p:
        cap.engines.append(f"tesseract:{p}")
    for exe in ("ocr-tool", "ocr_tool"):
        p = _which(exe)
        if p:
            cap.engines.append(f"{exe}:{p}")
    if not cap.rasterizers:
        cap.notes.append(
            "no PDF rasteriser found (looked for pymupdf, pdftoppm, pdftocairo, pdf-render-tool)"
        )
    if not cap.engines:
        cap.notes.append("no OCR engine found (looked for tesseract, ocr-tool)")
    return cap


def _run(cmd, timeout=SPAWN_TIMEOUT):
    try:
        proc = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, b"", b"executable not found"
    except subprocess.TimeoutExpired:
        return 124, b"", b"timeout"
    except Exception as exc:  # pragma: no cover - defensive
        return 1, b"", str(exc).encode()


def _rasterize(doc_path, page_number, out_base, cap):
    """Write a PNG for one page; return (path, method) or (None, reason)."""
    for r in cap.rasterizers:
        name = r.split(":", 1)[0]
        if name == "pymupdf":
            try:
                import fitz

                d = fitz.open(doc_path)
                pg = d[page_number - 1]
                pix = pg.get_pixmap(dpi=300)
                path = out_base + ".png"
                pix.save(path)
                d.close()
                return path, "pymupdf rasteriser"
            except Exception as exc:
                cap.notes.append(f"pymupdf rasterisation failed: {exc}")
                continue
        if name in ("pdftoppm", "pdftocairo"):
            exe = r.split(":", 1)[1] if ":" in r else _which(name)
            path = out_base
            rc, so, se = _run([exe, "-png", "-r", "300", "-f", str(page_number),
                               "-l", str(page_number), "-singlefile", doc_path, path])
            if rc == 0 and os.path.exists(path + ".png"):
                return path + ".png", f"{name} rasteriser"
            cap.notes.append(f"{name} failed (rc={rc}): {se[:200]!r}")
            continue
        if name in ("pdf-render-tool", "pdf_render_tool", "pdfrender"):
            exe = r.split(":", 1)[1] if ":" in r else _which(name)
            for args in (
                [exe, "--input", doc_path, "--page", str(page_number), "--out", out_base + ".png"],
                [exe, doc_path, str(page_number), out_base + ".png"],
            ):
                rc, so, se = _run(args)
                if rc == 0 and os.path.exists(out_base + ".png"):
                    return out_base + ".png", f"{name} rasteriser"
            cap.notes.append(f"{name} did not produce an image")
    return None, "no rasteriser succeeded"


def _recognise(image_path, cap, lang="eng"):
    for e in cap.engines:
        name = e.split(":", 1)[0]
        exe = e.split(":", 1)[1] if ":" in e else _which(name)
        if name == "tesseract":
            stem = os.path.splitext(image_path)[0]
            rc, so, se = _run([exe, image_path, stem, "-l", lang, "--psm", "3"])
            txt_path = stem + ".txt"
            if rc == 0 and os.path.exists(txt_path):
                try:
                    with open(txt_path, "r", encoding="utf-8", errors="replace") as fh:
                        text = fh.read()
                finally:
                    try:
                        os.unlink(txt_path)
                    except OSError:
                        pass
                return text, "tesseract"
            cap.notes.append(f"tesseract failed (rc={rc}): {se[:200]!r}")
            continue
        for args in (
            [exe, "--input", image_path, "--lang", lang],
            [exe, image_path],
        ):
            rc, so, se = _run(args)
            if rc == 0 and so:
                return so.decode("utf-8", "replace"), name
        cap.notes.append(f"{name} produced no text")
    return None, "no OCR engine succeeded"


def _scratch_dir(base=None):
    """Create a unique writable scratch directory.

    ``tempfile.mkdtemp`` is avoided on purpose: some sandboxes create the
    directory with a private mode and then refuse writes inside it, which
    turns a recoverable OCR step into a hard failure.
    """
    base = base or os.environ.get("PDFKIT_SCRATCH") or os.getcwd()
    unique = f"pdfkit-ocr-{os.getpid()}-{int(time.time() * 1000) % 1000000}"
    path = os.path.join(base, unique)
    os.makedirs(path, exist_ok=True)
    return path


def ocr_page(doc_path, page_number, cap=None, lang="eng", workdir=None):
    """OCR a single page.  Returns a dict describing the attempt and outcome."""
    cap = cap or detect()
    info = {
        "page": page_number,
        "attempted": False,
        "ok": False,
        "engine": None,
        "rasterizer": None,
        "text": "",
        "chars": 0,
        "notes": [],
        "status": "not_attempted",
    }
    if not cap.available:
        info["status"] = "unavailable"
        info["notes"] = list(cap.notes)
        return info
    try:
        tmpdir = workdir or _scratch_dir()
        os.makedirs(tmpdir, exist_ok=True)
    except Exception as exc:
        info["status"] = "no_writable_scratch"
        info["notes"] = [f"could not create a scratch directory: {exc}"]
        return info
    base = os.path.join(tmpdir, f"page_{page_number:04d}")
    info["attempted"] = True
    image, why = _rasterize(doc_path, page_number, base, cap)
    if image is None:
        info["status"] = "render_failed"
        info["notes"] = [why] + list(cap.notes)
        return info
    info["rasterizer"] = why
    text, engine = _recognise(image, cap, lang)
    if text is None:
        info["status"] = "ocr_failed"
        info["notes"] = [engine] + list(cap.notes)
        return info
    text = text.strip()
    info["ok"] = bool(text)
    info["engine"] = engine
    info["text"] = text
    info["chars"] = len(text)
    info["status"] = "ok" if text else "empty_result"
    return info
