"""Engine discovery and the compile driver.

Two rules shape this module:

1. **The build always happens in a scratch copy.**  The case's own directory is
   read-only evidence; a repair that rewrites it in place destroys the thing the
   reviewer needs to diff against.  Every pass runs in ``<work>/build/``.
2. **Nothing is assumed about the TeX installation.**  The driver probes for
   latexmk / pdflatex / xelatex / lualatex / tectonic on PATH and in the usual
   TeX Live and MiKTeX locations, and records which one it used and why.  When
   none exists the build result says so and the pipeline degrades honestly.
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import sys
import time

from . import logparse, textutil

ENGINE_ORDER = ("latexmk", "pdflatex", "xelatex", "lualatex", "tectonic")

SEARCH_DIRS = (
    r"C:\texlive\*\bin\windows",
    r"C:\texlive\*\bin\win32",
    r"C:\Program Files\MiKTeX\miktex\bin\x64",
    r"C:\Program Files\MiKTeX\miktex\bin",
    r"C:\Program Files (x86)\MiKTeX\miktex\bin",
    os.path.expanduser(r"~\AppData\Local\Programs\MiKTeX\miktex\bin\x64"),
    os.path.expanduser(r"~\AppData\Local\Programs\MiKTeX\miktex\bin"),
    "/usr/local/texlive/*/bin/*",
    "/usr/texbin",
    "/Library/TeX/texbin",
    "/opt/texlive/*/bin/*",
)

XETEX_HINTS = ("fontspec", "unicode-math", "xeCJK", "ctex", "polyglossia", "arabxetex")
SHELL_ESCAPE_HINTS = ("minted", "svg", "gnuplottex", "pythontex", "shellesc")


def _candidate_dirs():
    dirs = []
    for pat in SEARCH_DIRS:
        if any(ch in pat for ch in "*?["):
            dirs.extend(sorted(glob.glob(pat)))
        elif os.path.isdir(pat):
            dirs.append(pat)
    return dirs


def find_tool(name, extra_dirs=None):
    found = shutil.which(name)
    if found:
        return found
    exts = [""] if os.name != "nt" else [".exe", ".bat", ".cmd", ""]
    for d in list(extra_dirs or []) + _candidate_dirs():
        for e in exts:
            p = os.path.join(d, name + e)
            if os.path.isfile(p):
                return p
    return None


def probe(extra_dirs=None):
    """Report which TeX tools exist, with versions where cheap to obtain."""
    out = {"engines": {}, "tools": {}, "distribution": None, "kpathsea": None}
    for name in ENGINE_ORDER:
        path = find_tool(name, extra_dirs)
        if path:
            out["engines"][name] = {"path": path, "version": _version(path)}
    for name in ("bibtex", "biber", "kpsewhich", "makeindex", "dvips"):
        path = find_tool(name, extra_dirs)
        if path:
            out["tools"][name] = path
    if "kpsewhich" in out["tools"]:
        try:
            r = subprocess.run([out["tools"]["kpsewhich"], "-var-value", "TEXMFDIST"],
                               capture_output=True, text=True, timeout=25)
            out["kpathsea"] = (r.stdout or "").strip() or None
        except Exception:
            pass
    # distribution name from pdflatex --version if present
    for name in ("pdflatex", "xelatex", "lualatex", "tectonic"):
        if name in out["engines"]:
            v = out["engines"][name].get("version") or ""
            m = re.search(r"(TeX Live \d{4}|MiKTeX[^\s,)]*|tectonic [\d.]+)", v)
            if m:
                out["distribution"] = m.group(1)
                break
    return out


def _version(path):
    for flag in ("--version", "-version"):
        try:
            r = subprocess.run([path, flag], capture_output=True, text=True, timeout=25)
            txt = (r.stdout or "") + (r.stderr or "")
            txt = txt.strip()
            if txt:
                return txt.splitlines()[0][:200]
        except Exception:
            continue
    return None


def choose_engine(available, docclass=None, packages=(), forced=None):
    """Pick an engine and explain the choice."""
    pkgs = {p.lower() for p in packages}
    reasons = []
    want_xetex = bool(pkgs & set(XETEX_HINTS)) or (docclass or "") in ("ctexart", "ctexrep", "ctexbook")
    if forced:
        if forced in available:
            return forced, ["调用方指定 --engine %s" % forced]
        reasons.append("指定的 %s 不可用" % forced)
    order = list(ENGINE_ORDER)
    if want_xetex:
        order = ["xelatex", "lualatex", "latexmk", "tectonic", "pdflatex"]
        reasons.append("工程使用 fontspec/ctex 类需要 Unicode 引擎")
    for name in order:
        if name in available:
            reasons.append("按优先级选中 %s" % name)
            return name, reasons
    return None, reasons + ["未找到任何 TeX 引擎"]


class BuildResult(object):
    def __init__(self):
        self.ok = False
        self.engine = None
        self.engine_path = None
        self.command = []
        self.cwd = None
        self.passes = []
        self.log = None
        self.blg = None
        self.aux = None
        self.pdf = None
        self.pages = None
        self.duration_s = 0.0
        self.returncode = None
        self.stdout = ""
        self.stderr = ""
        self.error = None
        self.toolchain = {}

    def to_dict(self):
        return {
            "ok": self.ok, "engine": self.engine,
            "engine_path": self.engine_path, "command": self.command,
            "cwd": self.cwd, "passes": self.passes,
            "log": self.log, "blg": self.blg, "aux": self.aux, "pdf": self.pdf,
            "pages": self.pages, "duration_s": round(self.duration_s, 2),
            "returncode": self.returncode, "error": self.error,
            "toolchain": self.toolchain,
        }


def write_listfiles(tex_path):
    """Insert \\listfiles into the *build copy* so the log records versions."""
    text, enc = textutil.read_text(tex_path)
    if not text or "\\listfiles" in text:
        return False
    m = re.search(r"\\documentclass\s*(?:\[[^\]]*\])?\s*\{[^}]*\}", text)
    if not m:
        return False
    patched = text[: m.end()] + "\n\\listfiles" + text[m.end():]
    textutil.write_text(tex_path, patched)
    return True


def _prepare_env(build_dir):
    env = dict(os.environ)
    cache = os.path.join(build_dir, ".texcache")
    try:
        os.makedirs(cache, exist_ok=True)
    except OSError:
        cache = build_dir
    env.update({
        "max_print_line": "1000",
        "error_line": "254",
        "half_error_line": "238",
        "TEXMFVAR": cache,
        "TEXMFCACHE": cache,
        "TEXMFCONFIG": cache,
        "SOURCE_DATE_EPOCH": "1700000000",
        "FORCE_SOURCE_DATE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    # recursive search from the build root: a template that keeps its .sty/.cls
    # in a subdirectory is otherwise invisible to kpathsea.
    sep = ";" if os.name == "nt" else ":"
    root = os.path.abspath(build_dir).replace("\\", "/") + "//"
    env["TEXINPUTS"] = root + sep + (env.get("TEXINPUTS") or "")
    env["BIBINPUTS"] = root + sep + (env.get("BIBINPUTS") or "")
    env["BSTINPUTS"] = root + sep + (env.get("BSTINPUTS") or "")
    return env


def compile_project(build_dir, main_name, engine, opts=None):
    """Run the engine until the log stops changing, up to ``max_passes``.

    ``main_name`` may contain a subdirectory (``paper/main.tex``); the engine is
    started in that directory, because TeX resolves ``\\input`` and
    ``\\includegraphics`` relative to the current working directory.
    """
    opts = opts or {}
    max_passes = int(opts.get("max_passes", 4))
    timeout = int(opts.get("timeout", 180))
    shell_escape = bool(opts.get("shell_escape"))
    use_bib = opts.get("use_bib", True)
    toolchain = opts.get("toolchain") or {}

    res = BuildResult()
    res.engine = engine
    main_name = main_name.replace("\\", "/")
    work_dir = os.path.dirname(os.path.join(build_dir, main_name))
    base_name = os.path.basename(main_name)
    res.cwd = work_dir
    res.toolchain = toolchain
    stem = os.path.splitext(base_name)[0]
    log_path = os.path.join(work_dir, stem + ".log")
    aux_path = os.path.join(work_dir, stem + ".aux")
    blg_path = os.path.join(work_dir, stem + ".blg")
    pdf_path = os.path.join(work_dir, stem + ".pdf")
    env = _prepare_env(build_dir)

    if engine is None:
        res.error = "no_tex_engine"
        return res

    started = time.time()
    last_log_size = -1
    stable = 0
    bib_done = False
    for p in range(1, max_passes + 1):
        cmd, res.engine_path = _command(engine, toolchain, base_name, shell_escape)
        res.command = cmd
        t0 = time.time()
        try:
            proc = subprocess.run(cmd, cwd=work_dir, env=env, capture_output=True,
                                  text=True, encoding="utf-8", errors="replace",
                                  timeout=timeout)
            rc = proc.returncode
            out, err = proc.stdout or "", proc.stderr or ""
        except subprocess.TimeoutExpired:
            rc, out, err = 124, "", "timeout after %ss" % timeout
        except OSError as exc:
            res.error = "exec_failed: %s" % exc
            return res
        res.returncode = rc
        res.stdout += out
        res.stderr += err
        log_text = logparse.read_log(log_path)
        parsed = logparse.parse_tex_log(log_text, base_name)
        res.passes.append({
            "pass": p, "engine": engine, "returncode": rc,
            "duration_s": round(time.time() - t0, 2),
            "pages": parsed["pages"],
            "errors": len(parsed["errors"]), "warnings": len(parsed["warnings"]),
            "rerun": parsed["rerun"],
            "log_bytes": len(log_text or ""),
        })
        res.log = log_path if os.path.exists(log_path) else res.log
        # BibTeX between the first and second pass, when the aux asks for it.
        # latexmk and tectonic already schedule bibtex themselves.
        if use_bib and not bib_done and engine not in ("latexmk", "tectonic") \
                and os.path.exists(aux_path):
            aux = logparse.parse_aux(aux_path)
            if aux["bibdata"] and ("bibtex" in toolchain or "biber" in toolchain):
                _run_bib(work_dir, stem, aux, toolchain, env, timeout)
                bib_done = True
                continue
        size = len(log_text or "")
        # Converged: nothing left to resolve and the log stopped changing.  Two
        # passes are the minimum because the first pass writes the .aux.
        if p >= 2 and rc == 0 and not parsed["rerun"] and not parsed["errors"] \
                and not _has_pending_refs(parsed):
            break
        if size == last_log_size and not parsed["rerun"]:
            stable += 1
            if stable >= 1 and not _has_pending_refs(parsed):
                break
        else:
            stable = 0
        last_log_size = size
        if rc != 0 and p >= max_passes:
            break

    res.duration_s = time.time() - started
    parsed = logparse.parse_tex_log(logparse.read_log(log_path), main_name)
    res.log_parsed = parsed
    res.pages = parsed["pages"]
    res.aux = aux_path if os.path.exists(aux_path) else None
    res.blg = blg_path if os.path.exists(blg_path) else None
    res.pdf = pdf_path if os.path.exists(pdf_path) else None
    if res.pdf:
        res.pdf_sha256 = textutil.sha256_file(res.pdf)
    es = parsed["errors"]
    hard = [e for e in es
            if not any(s.lower() in e["message"].lower() for s in logparse.CASCADE_ONLY)]
    res.ok = bool(res.pdf) and len(hard) == 0 and (res.returncode in (0, None))
    if not res.ok and not res.error:
        if not res.pdf:
            res.error = "no_pdf"
        elif hard:
            res.error = "tex_errors:%d" % len(hard)
        else:
            res.error = "nonzero_exit:%s" % res.returncode
    return res


def _has_pending_refs(parsed):
    for w in parsed["warnings"]:
        if w.get("kind") in ("undefined_reference", "undefined_citation"):
            return True
    return parsed["rerun"]


def _run_bib(build_dir, stem, aux, toolchain, env, timeout):
    if "biber" in toolchain and _looks_biblatex(build_dir, stem):
        tool = toolchain["biber"]
        args = [tool, stem]
    elif "bibtex" in toolchain:
        tool = toolchain["bibtex"]
        args = [tool, stem]
    else:
        return None
    try:
        return subprocess.run(args, cwd=build_dir, env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except Exception:
        return None


def _looks_biblatex(build_dir, stem):
    try:
        with open(os.path.join(build_dir, stem + ".aux"), "r", encoding="utf-8",
                  errors="replace") as fh:
            text = fh.read().lower()
    except (OSError, IOError):
        text = ""
    if "biblatex" in text or "bcf" in text:
        return True
    return os.path.exists(os.path.join(build_dir, stem + ".bcf"))


def _command(engine, toolchain, main_name, shell_escape):
    if engine == "latexmk":
        path = toolchain.get("latexmk") or "latexmk"
        args = [path, "-pdf", "-interaction=nonstopmode", "-file-line-error"]
        if shell_escape:
            args.append("-shell-escape")
        args.append(main_name)
        return args, path
    if engine == "tectonic":
        path = toolchain.get("tectonic") or "tectonic"
        args = [path, "-X", "compile", main_name, "--keep-logs",
                "--outdir", ".", "--chatter", "minimal"]
        if shell_escape:
            args.append("--shell-escape")
        return args, path
    path = toolchain.get(engine) or engine
    args = [path, "-interaction=nonstopmode", "-file-line-error", "-recorder",
            "-synctex=0"]
    if shell_escape:
        args.append("-shell-escape")
    args.append(main_name)
    return args, path


def needs_shell_escape(packages):
    return bool({p.lower() for p in packages} & set(SHELL_ESCAPE_HINTS))


def needs_xetex(packages, docclass=None):
    return bool({p.lower() for p in packages} & set(XETEX_HINTS)) or \
        (docclass or "") in ("ctexart", "ctexrep", "ctexbook")


def copy_tree(src, dst, extra_skip=None):
    """Copy a source tree into a scratch build dir (no .git, no caches)."""
    skip = {"__pycache__", ".git", ".pytest_cache", ".texcache"}
    if extra_skip:
        skip |= set(extra_skip)
    if os.path.isdir(dst):
        shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(*skip))
    return dst
