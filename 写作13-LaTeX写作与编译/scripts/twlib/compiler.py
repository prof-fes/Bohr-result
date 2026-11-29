"""Run the real TeX engine and keep its evidence.

Nothing in this module decides *what* to fix; it only answers "what did the
compiler actually do".  The build record it returns is what the report and
``verify`` quote, so every field here is copied from a file or a process exit
code rather than inferred.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import time

from . import texlog

ENGINES = ("latexmk", "pdflatex", "xelatex", "lualatex", "tectonic")
TOOLS = ("bibtex", "biber", "kpsewhich", "makeindex", "pdftoppm", "pdftotext")

UNICODE_PACKAGES = ("fontspec", "unicode-math", "ctex", "xeCJK", "polyglossia",
                    "luatexja", "luaotfload")

TEX_ENV = {
    "max_print_line": "1000",
    "error_line": "254",
    "half_error_line": "238",
    "TEXMFVAR": "",
}


def _exe(name):
    path = shutil.which(name)
    if path:
        return path
    path = shutil.which(name + ".exe")
    if path:
        return path
    return None


def _version_of(path, args=("--version",)):
    if not path:
        return None
    try:
        r = subprocess.run([path] + list(args), capture_output=True, timeout=25)
        text = (r.stdout or b"").decode("utf-8", "replace")
        if not text:
            text = (r.stderr or b"").decode("utf-8", "replace")
        for line in text.splitlines():
            line = line.strip()
            if line and not line.lower().startswith(("this is", "kpathsea", "restricted")):
                return line[:160]
        return text.strip().splitlines()[0][:160] if text.strip() else None
    except Exception:
        return None


def probe(extra_dirs=None):
    """Locate engines and tools; report versions and the TeX distribution."""
    for d in (extra_dirs or []):
        if d and os.path.isdir(d) and d not in os.environ.get("PATH", ""):
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
    engines = {}
    for name in ENGINES:
        path = _exe(name)
        if path:
            engines[name] = {"path": path, "version": _version_of(path)}
    tools = {}
    for name in TOOLS:
        path = _exe(name)
        if path:
            tools[name] = path
    distribution = None
    texmfdist = None
    kpse = tools.get("kpsewhich")
    if kpse:
        try:
            r = subprocess.run([kpse, "--var-value=TEXMFDIST"], capture_output=True, timeout=25)
            texmfdist = (r.stdout or b"").decode("utf-8", "replace").strip() or None
        except Exception:
            pass
    if texmfdist:
        m = re.search(r"texlive[/\\](\d{4})", texmfdist.replace("\\", "/"), re.I)
        if m:
            distribution = "TeX Live %s" % m.group(1)
        else:
            m = re.search(r"(miktex|texlive|tectonic)", texmfdist, re.I)
            distribution = m.group(1) if m else None
    if distribution is None:
        for name in ("pdflatex", "xelatex", "lualatex"):
            info = engines.get(name)
            if info and info.get("version"):
                m = re.search(r"TeX Live (\d{4})", info["version"])
                if m:
                    distribution = "TeX Live " + m.group(1)
                    break
    return {"engines": engines, "tools": tools, "distribution": distribution,
            "texmfdist": texmfdist, "python": _python_version()}


def _python_version():
    import sys
    return "%d.%d.%d" % sys.version_info[:3]


def has_any_engine(tex):
    return any(k in tex["engines"] for k in ENGINES)


def choose_engine(tex, documentclass=None, packages=None, override=None):
    """Pick an engine and return (name, reason)."""
    available = [k for k in ENGINES if k in tex["engines"]]
    if override:
        return (override if override in available else None,
                "requested by --engine" if override in available else
                "requested engine %s is not installed" % override)
    if not available:
        return None, "no TeX engine on PATH"
    pkgs = set(p.lower() for p in (packages or []))
    needs_unicode = bool(pkgs & set(UNICODE_PACKAGES))
    if needs_unicode:
        for candidate in ("xelatex", "lualatex"):
            if candidate in available:
                return candidate, "project loads %s, which needs a Unicode engine" % \
                    ", ".join(sorted(pkgs & set(UNICODE_PACKAGES)))
        return None, "project needs XeLaTeX/LuaLaTeX for %s but neither is installed" % \
            ", ".join(sorted(pkgs & set(UNICODE_PACKAGES)))
    for candidate in ("pdflatex", "lualatex", "xelatex"):
        if candidate in available:
            return candidate, "pdfLaTeX-compatible project"
    if "tectonic" in available:
        return "tectonic", "only tectonic is installed"
    return None, "no usable engine"


def file_sha256(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
    except (OSError, IOError):
        return None
    return h.hexdigest()


def copy_tree(src, dst, skip_dirs=()):
    """Copy a project into a build directory, never following links."""
    skip = {"build", "out", "output", "outputs", "work", "__pycache__", ".git",
            ".texcache", ".pytest_cache"}
    skip.update(d.lower() for d in skip_dirs)
    os.makedirs(dst, exist_ok=True)
    copied = []
    for name in sorted(os.listdir(src)):
        s = os.path.join(src, name)
        d = os.path.join(dst, name)
        if os.path.islink(s):
            continue
        if os.path.isdir(s):
            if name.lower() in skip or name.startswith("."):
                continue
            copied.extend(copy_tree(s, d, skip_dirs))
            continue
        if name.lower().endswith((".aux", ".log", ".out", ".toc", ".synctex.gz",
                                  ".fdb_latexmk", ".fls", ".blg", ".bbl", ".run.xml")):
            continue
        try:
            shutil.copy2(s, d)
            copied.append(os.path.relpath(d, dst).replace("\\", "/"))
        except (OSError, IOError):
            continue
    return copied


def _run(cmd, cwd, timeout, env_extra=None):
    env = dict(os.environ)
    env.update({k: v for k, v in TEX_ENV.items() if v})
    env["PYTHONIOENCODING"] = "utf-8"
    if env_extra:
        env.update(env_extra)
    t0 = time.time()
    try:
        r = subprocess.run(cmd, cwd=cwd, timeout=timeout, env=env,
                           capture_output=True)
        rc = r.returncode
        out = (r.stdout or b"") + (r.stderr or b"")
    except subprocess.TimeoutExpired as exc:
        rc = 124
        out = (exc.stdout or b"") + (exc.stderr or b"") + b"\n[timeout]\n"
    except OSError as exc:
        rc = 127
        out = str(exc).encode("utf-8", "replace")
    return {"rc": rc, "seconds": round(time.time() - t0, 2),
            "output": out.decode("utf-8", "replace")}


def _has_pdf_header(path):
    try:
        with open(path, "rb") as fh:
            return fh.read(5) == b"%PDF-"
    except (OSError, IOError):
        return False


def _pages(pdf_path):
    """Page count from the PDF itself, not from the log."""
    try:
        with open(pdf_path, "rb") as fh:
            data = fh.read()
    except (OSError, IOError):
        return None
    if not data.startswith(b"%PDF"):
        return None
    counts = [int(m.group(1)) for m in re.finditer(rb"/Count\s+(\d+)", data)]
    if counts:
        return max(counts)
    return len(re.findall(rb"/Type\s*/Page[^s]", data)) or None


def build(project_dir, main_rel, engine, opts=None):
    """Compile in project_dir.  Return a build record with every pass."""
    opts = opts or {}
    main_path = os.path.join(project_dir, main_rel)
    cwd = os.path.dirname(main_path) or project_dir
    main_name = os.path.basename(main_path)
    stem = os.path.splitext(main_name)[0]
    pdf_path = os.path.join(cwd, stem + ".pdf")
    timeout = int(opts.get("timeout", 180))
    max_passes = int(opts.get("max_passes", 4))
    use_latexmk = bool(opts.get("latexmk", True)) and engine != "tectonic" and \
        shutil.which("latexmk") is not None

    record = {"engine": engine, "main": main_rel, "cwd": cwd,
              "command": None, "passes": [], "rc": None, "pdf": None,
              "pdf_pages": None, "pdf_sha256": None, "log": os.path.join(cwd, stem + ".log"),
              "driver": "latexmk" if use_latexmk else engine,
              "timed_out": False, "error": None}

    for stale in (os.path.join(cwd, stem + ".pdf"),):
        if os.path.exists(stale):
            os.remove(stale)

    if use_latexmk:
        # Note: max_print_line is an environment variable (set in _run), not a
        # latexmk/pdflatex option; passing it as an option makes latexmk forward
        # it to the engine, which rejects it.
        cmd = ["latexmk", "-pdf", "-interaction=nonstopmode", "-file-line-error",
               "-synctex=0", main_name]
        record["command"] = " ".join(cmd)
        res = _run(cmd, cwd, timeout)
        record["rc"] = res["rc"]
        record["timed_out"] = res["rc"] == 124
        record["passes"].append({"index": 1, "tool": "latexmk", "command": record["command"],
                                 "rc": res["rc"], "seconds": res["seconds"],
                                 "output": res["output"][-4000:]})
        # A latexmk wrapper that cannot find its Perl script is a broken
        # driver, not a broken document.  Fall back to direct engine passes
        # instead of reporting the document as failing.
        if not os.path.isfile(pdf_path) and _driver_broken(res["output"]):
            record["driver"] = engine + " (latexmk unavailable)"
            record["passes"][-1]["fallback"] = True
            _direct_passes(cwd, engine, main_name, stem, record, timeout, max_passes)
    elif engine == "tectonic":
        cmd = ["tectonic", "--keep-logs", main_name]
        res = _run(cmd, cwd, timeout)
        record["rc"] = res["rc"]
        record["command"] = " ".join(cmd)
        record["passes"].append({"index": 1, "tool": "tectonic", "command": record["command"],
                                 "rc": res["rc"], "seconds": res["seconds"],
                                 "output": res["output"][-4000:]})
    else:
        _direct_passes(cwd, engine, main_name, stem, record, timeout, max_passes)

    if os.path.isfile(pdf_path):
        # pdflatex writes a zero-byte file when a document has no pages; an
        # empty file is not a compiled artifact.
        if os.path.getsize(pdf_path) >= 64 and _has_pdf_header(pdf_path):
            record["pdf"] = pdf_path
            record["pdf_pages"] = _pages(pdf_path)
            record["pdf_sha256"] = file_sha256(pdf_path)
        else:
            os.remove(pdf_path)
    log_text = texlog.read_text(os.path.join(cwd, stem + ".log"))
    record["log_facts"] = texlog.parse_tex_log(log_text, main_name)
    if record["pdf_pages"] is None:
        record["pdf_pages"] = record["log_facts"].get("pages")
    if not os.path.isfile(pdf_path):
        record["error"] = "no PDF produced"
    return record


def _driver_broken(output):
    text = (output or "").lower()
    markers = ("no appropriate script", "can't locate", "command not found",
               "is not recognized", "the perl", "perl.exe", "runscript.tlu")
    return any(m in text for m in markers)


def _direct_passes(cwd, engine, main_name, stem, record, timeout, max_passes):
    """Run the engine pass by pass, with BibTeX/Biber between passes."""
    cmd = [engine, "-interaction=nonstopmode", "-file-line-error",
           "-synctex=0", main_name]
    record["command"] = " ".join(cmd)
    last_sig = None
    for i in range(1, max_passes + 1):
        res = _run(cmd, cwd, timeout)
        log_text = texlog.read_text(os.path.join(cwd, stem + ".log"))
        facts = texlog.parse_tex_log(log_text, main_name)
        sig = _log_signature(facts)
        record["passes"].append({
            "index": len(record["passes"]) + 1, "tool": engine,
            "command": record["command"], "rc": res["rc"],
            "seconds": res["seconds"], "pages": facts.get("pages"),
            "log_bytes": len(log_text),
            "errors": len([e for e in facts["errors"] if not e["cascade"]]),
            "output": res["output"][-2500:],
        })
        record["rc"] = res["rc"]
        if res["rc"] == 124:
            record["timed_out"] = True
            break
        if res["rc"] != 0:
            break
        needs = _needs_rerun(facts)
        if i == 1 and _has_citations(cwd, stem):
            _run_bib(cwd, stem, timeout, record)
            needs = True
        if not needs or sig == last_sig:
            break
        last_sig = sig


def _has_citations(cwd, stem):
    aux = texlog.read_text(os.path.join(cwd, stem + ".aux"))
    return "\\citation{" in aux


def _run_bib(cwd, stem, timeout, record):
    biber = shutil.which("biber")
    bibtex = shutil.which("bibtex")
    if biber and os.path.isfile(os.path.join(cwd, stem + ".bcf")):
        res = _run([biber, stem], cwd, timeout)
        record["passes"].append({"index": len(record["passes"]) + 1, "tool": "biber",
                                 "command": "biber " + stem, "rc": res["rc"],
                                 "seconds": res["seconds"], "output": res["output"][-2500:]})
        return res["rc"]
    if bibtex:
        res = _run([bibtex, stem], cwd, timeout)
        record["passes"].append({"index": len(record["passes"]) + 1, "tool": "bibtex",
                                 "command": "bibtex " + stem, "rc": res["rc"],
                                 "seconds": res["seconds"], "output": res["output"][-2500:]})
        return res["rc"]
    return None


def _needs_rerun(facts):
    if facts.get("rerun"):
        return True
    for w in facts.get("warnings", []):
        if w["kind"] in ("undefined_reference", "undefined_citation", "rerun_required"):
            return True
    return False


def _log_signature(facts):
    parts = []
    for e in facts.get("errors", []):
        parts.append(texlog.error_signature(e))
    for w in facts.get("warnings", []):
        if w["kind"] in ("undefined_reference", "undefined_citation", "rerun_required"):
            parts.append(w["kind"] + ":" + ",".join(str(x) for x in w.get("detail", [])))
    return "|".join(sorted(parts))


def placeholder_pdf(text, path):
    """Write a one-page PDF that says the figure is missing.

    Hand-rolled so the skill keeps zero third-party dependencies; the PDF is
    valid (xref table included) and every page carries a visible label.
    """
    safe = "".join(c if 32 <= ord(c) < 127 else "?" for c in text)[:70]
    safe = safe.replace("\\", "/").replace("(", "[").replace(")", "]")
    stream = ("BT /F1 11 Tf 72 720 Td (missing figure: %s) Tj ET\n"
              "0.8 w 60 660 480 60 re S\n" % safe).encode("latin-1", "replace")
    objs = []
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>")
    objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"endstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n" % (len(objs) + 1)
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(out)
    return path
