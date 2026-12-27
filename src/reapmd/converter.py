# Required Notice: Copyright 2027 Viktar Hryhoryeu
"""Offline, LLM-optimized PDF-to-Markdown conversion engine.

Design goals:
- 100% offline execution (HF_HUB_OFFLINE=1, local model cache only).
- Zero omitted images, graphs, or equations (high-DPI vector/raster cropping,
  CodeFormulaV2 LaTeX extraction with visual crop fallback on degenerate output,
  and automatic RapidOCR fallback on scanned pages).
- Automatic cross-page repeatable PDF header and footer omission (spatial band
  and repetition frequency detection for both text lines and repeated logos).
- Minimal disk writes to reduce SSD/HDD wear (strictly in-memory rendering,
  SHA-256 content-hash skip on unchanged PDFs, image deduplication, and
  write-if-changed single-pass writes).
"""

from __future__ import annotations

import gc
import hashlib
import importlib.util
import io
import json
import multiprocessing
import os
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Enforce 100% offline execution before importing HuggingFace / Docling stacks
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("HF_DATASETS_OFFLINE", "1")
os.environ.setdefault("DO_NOT_TRACK", "1")

import pypdfium2 as pdfium
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import (
    AcceleratorDevice,
    AcceleratorOptions,
    PdfPipelineOptions,
    RapidOcrOptions,
    TableFormerMode,
)
from docling.document_converter import DocumentConverter, PdfFormatOption

CONVERTER_VERSION = "reapmd/1.2.3"
PAGE_TOKEN = "<!-- REAPMD_PAGE_BREAK -->"

# Boilerplate figure classification thresholds (docling-project--DocumentFigureClassifier-v2.0)
_FIGURE_CLASSIFIER_DIRNAME = "docling-project--DocumentFigureClassifier-v2.0"
_HF_BAND_RATIO = 0.14
_ALWAYS_BOILERPLATE_THRESHOLDS: dict[str, float] = {
    "logo": 0.65,
    "qr_code": 0.65,
    "bar_code": 0.65,
    "stamp": 0.70,
    "signature": 0.70,
}
_HF_ONLY_BOILERPLATE_THRESHOLDS: dict[str, float] = {
    "icon": 0.60,
}
_TECHNICAL_FIGURE_LABELS: frozenset[str] = frozenset(
    {
        "engineering_drawing",
        "line_chart",
        "bar_chart",
        "scatter_plot",
        "pie_chart",
        "box_plot",
        "flow_chart",
        "chemistry_structure",
    }
)
_BOILERPLATE_HEADING_RE = re.compile(
    r"\b(?:"
    r"important\s+notice"
    r"|legal\s+disclaimer"
    r"|additional\s+information"
    r"|trademarks"
    r"|worldwide\s+sales"
    r"|terms\s+and\s+conditions"
    r"|notice\s+of\s+disclaimer"
    r"|contact\s+information"
    r")\b",
    re.I,
)

# Private Use Area (Symbol / Wingdings) normalization
_PUA_MAP = str.maketrans(
    {
        "\uf0b0": "°",
        "\uf0b1": "±",
        "\uf06d": "µ",
        "\uf057": "Ω",
        "\uf0a3": "≤",
        "\uf0b3": "≥",
        "\uf0b4": "×",
        "\uf0d7": "×",
        "\uf02d": "−",
        "\uf0b8": "÷",
        "\uf061": "α",
        "\uf062": "β",
        "\uf044": "Δ",
        "\uf064": "δ",
        "\uf066": "φ",
        "\uf070": "π",
        "\uf073": "σ",
        "\uf074": "τ",
        "\uf077": "ω",
        "\uf07e": "~",
        "\uf0ae": "→",
        "\uf020": " ",
        "\uf0a7": "§",
        "\u00a0": " ",
        "\u00ad": "",
        "\u2011": "-",
    }
)
_STRAY_PUA_RE = re.compile(r"[\ue000-\uf8ff]")

# Docling-parse /Cxxxx glyph escape table (Symbol / FrameMaker / Unicode decimal escapes)
_GLYPH_CODE_MAP: dict[int, str] = {
    32: "×",
    41: "+",
    42: "−",
    43: "=",
    53: "°",
    68: "Δ",
    69: "©",
    71: "•",
    87: "Ω",
    97: "α",
    98: "β",
    100: "δ",
    102: "φ",
    109: "µ",
    112: "π",
    113: "θ",
    115: "σ",
    116: "τ",
    119: "ω",
    176: "°",
    177: "±",
    181: "µ",
    215: "×",
    247: "÷",
    8209: "-",
    8211: "–",
    8212: "—",
    8226: "•",
}
_GLYPH_ESCAPE_RE = re.compile(r"/C(\d{4,5})")

# Standalone page-number patterns in header/footer bands
_PAGE_NUM_RE = re.compile(
    r"^(?:"
    r"(?:page|p\.?|pg\.?)\s*\d+(?:\s*(?:of|/)\s*\d+)?"
    r"|\d+\s*(?:of|/)\s*\d+"
    r"|[-–—|•·]*\s*\d{1,4}\s*[-–—|•·]*"
    r")$",
    re.I,
)


@dataclass
class DiskWriteStats:
    bytes_written: int = 0
    write_ops: int = 0
    files_skipped_unchanged: int = 0
    images_deduplicated: int = 0


def _log(msg: str) -> None:
    print(f"[reapmd] {msg}", file=sys.stderr, flush=True)


def _debug_log(context: str, exc: BaseException) -> None:
    if os.environ.get("REAPMD_DEBUG") == "1":
        _log(f"DEBUG [{context}]: {type(exc).__name__}: {exc}")


def _format_duration(seconds: float) -> str:
    """Format a duration in seconds as a compact human-readable string."""
    secs = max(0, int(round(seconds)))
    if secs < 60:
        return f"{secs}s"
    mins, secs = divmod(secs, 60)
    if mins < 60:
        return f"{mins}m {secs:02d}s"
    hours, mins = divmod(mins, 60)
    return f"{hours}h {mins:02d}m {secs:02d}s"


class _BatchProgress:
    """Track batch page/PDF progress and log throughput + ETA."""

    def __init__(self, total_pages: int, total_pdfs: int) -> None:
        self.total_pages = max(0, int(total_pages))
        self.total_pdfs = max(0, int(total_pdfs))
        self.done_pages = 0
        self.done_pdfs = 0
        self.start_time = time.time()

    def add_extra_pages(self, pages: int) -> None:
        if pages > 0:
            self.total_pages += int(pages)

    def _emit(self) -> None:
        elapsed = max(0.001, time.time() - self.start_time)
        if self.total_pages > 0:
            pct = min(100.0, (self.done_pages / self.total_pages) * 100.0)
            rem_pages = max(0, self.total_pages - self.done_pages)
        else:
            pct = 100.0 if self.done_pdfs >= self.total_pdfs else 0.0
            rem_pages = 0

        if self.done_pages > 0:
            rate = self.done_pages / elapsed
            if rem_pages == 0:
                eta_part = "ETA 0s"
            else:
                eta_sec = rem_pages / rate
                finish_at = time.strftime("%H:%M:%S", time.localtime(time.time() + eta_sec))
                eta_part = f"ETA {_format_duration(eta_sec)} (~{finish_at})"
            rate_part = f"{rate:.2f} p/s"
        else:
            rate_part = "0.00 p/s"
            eta_part = "ETA estimating..."

        _log(
            f"Progress: {pct:5.1f}% ({self.done_pages}/{self.total_pages}p, "
            f"{self.done_pdfs}/{self.total_pdfs} PDFs) | {rate_part} | "
            f"elapsed {_format_duration(elapsed)} | {eta_part}"
        )

    def record_chunk(self, pages: int) -> None:
        if pages > 0:
            self.done_pages += int(pages)
        self._emit()

    def record_pdf_done(self, pages: int = 0) -> None:
        if pages > 0:
            self.done_pages += int(pages)
        self.done_pdfs = min(self.total_pdfs, self.done_pdfs + 1)
        self._emit()

    def mark_pdf_done(self) -> None:
        self.done_pdfs = min(self.total_pdfs, self.done_pdfs + 1)
        self._emit()


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _write_bytes_if_changed(path: Path, data: bytes, stats: DiskWriteStats) -> bool:
    """Write *data* only if *path* does not exist or has different bytes."""
    if path.is_file():
        try:
            if path.stat().st_size == len(data) and path.read_bytes() == data:
                stats.files_skipped_unchanged += 1
                return False
        except OSError:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    stats.bytes_written += len(data)
    stats.write_ops += 1
    return True


def _check_existing_md_hash(out_md: Path, expected_sha256: str, dpi: int, image_format: str) -> bool:
    """Return True if *out_md* already exists for the exact same PDF hash and settings."""
    if not out_md.is_file():
        return False
    try:
        with out_md.open("r", encoding="utf-8", errors="ignore") as f:
            head = f.read(2048)
    except OSError:
        return False
    if not head.startswith("---\n"):
        return False
    # All cache-key fields are written before the `toc:` list in the first ~400 bytes
    toc_idx = head.find("\ntoc:\n", 4)
    end_idx = head.find("\n---", 4)
    if toc_idx != -1:
        fm = head[4:toc_idx]
    elif end_idx != -1:
        fm = head[4:end_idx]
    else:
        return False
    has_sha = f'source_sha256: "{expected_sha256}"' in fm
    has_ver = f'converter: "{CONVERTER_VERSION}"' in fm
    has_dpi = f"render_dpi: {dpi}" in fm
    has_fmt = f'image_format: "{image_format}"' in fm
    return has_sha and has_ver and has_dpi and has_fmt


def _decode_glyph_escape(match: re.Match[str]) -> str:
    code = int(match.group(1))
    if code in _GLYPH_CODE_MAP:
        return _GLYPH_CODE_MAP[code]
    if 160 <= code <= 0x10FFFF:
        ch = chr(code)
        if ch.isprintable():
            return ch
    return ""


def normalize_symbols(text: str) -> str:
    text = text.replace("&amp;", "&").replace("&nbsp;", " ")
    text = _GLYPH_ESCAPE_RE.sub(_decode_glyph_escape, text)
    text = text.translate(_PUA_MAP)
    text = _STRAY_PUA_RE.sub("", text)
    # Clean up spacing around unit symbols introduced by glyph substitution (e.g. "25 ° C" -> "25 °C", "2.1 µ m" -> "2.1 µm")
    text = re.sub(r"(\d)\s*°\s*([CF])\b", r"\1 °\2", text)
    text = re.sub(r"(\d)\s*µ\s*([smAFHVW])\b", r"\1 µ\2", text)
    text = re.sub(r"\b([kMGmµnp]?)\s*Ω\b", r"\1Ω", text)
    return text


_MATH_ONLY_IN_TEXT_RE = re.compile(
    r"\\(?:frac|sum|prod|int|sqrt|alpha|beta|gamma|delta|epsilon|theta|lambda|mu|nu|pi|rho|sigma|tau|phi|psi|omega|"
    r"leq|leqslant|geq|geqslant|neq|approx|equiv|sim|subset|subseteq|in|notin|cup|cap|times|cdot|pm|mp|to|"
    r"rightarrow|leftarrow|infty|partial|nabla|forall|exists|mathbb|mathcal|mathrm|mathbf|left|right|S)\b"
)

_KATEX_SAFE_MACROS: frozenset[str] = frozenset({
    # Greek
    "alpha", "beta", "gamma", "delta", "epsilon", "varepsilon", "zeta", "eta", "theta", "vartheta",
    "iota", "kappa", "varkappa", "lambda", "mu", "nu", "xi", "pi", "varpi", "rho", "varrho",
    "sigma", "varsigma", "tau", "upsilon", "phi", "varphi", "chi", "psi", "omega",
    "Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma", "Upsilon", "Phi", "Psi", "Omega",
    # Operators & functions
    "sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh", "coth",
    "exp", "log", "ln", "lg", "lim", "limsup", "liminf", "sup", "inf", "max", "min", "arg", "deg", "det",
    "dim", "gcd", "hom", "ker", "Pr", "mod", "bmod", "pmod", "pod", "operatorname", "limits", "nolimits",
    # Big ops, fractions, roots
    "frac", "dfrac", "tfrac", "cfrac", "binom", "dbinom", "tbinom", "sqrt", "sum", "prod", "coprod",
    "int", "iint", "iiint", "oint", "bigcup", "bigcap", "bigsqcup", "bigvee", "bigwedge", "bigoplus",
    "bigotimes", "bigodot", "biguplus",
    # Relations & arrows
    "leq", "le", "leqslant", "geq", "ge", "geqslant", "neq", "ne", "equiv", "approx", "sim", "simeq", "cong",
    "propto", "ll", "gg", "subset", "supset", "subseteq", "supseteq", "nsubseteq", "nsupseteq", "subsetneq",
    "supsetneq", "in", "notin", "ni", "owns", "prec", "succ", "preceq", "succeq", "vdash", "dashv", "models",
    "perp", "parallel", "mid", "nmid", "asymp", "doteq", "triangleq", "lesssim", "gtrsim", "lessgtr", "gtrless",
    "to", "rightarrow", "leftarrow", "leftrightarrow", "Rightarrow", "Leftarrow", "Leftrightarrow",
    "longrightarrow", "longleftarrow", "longleftrightarrow", "Longrightarrow", "Longleftarrow",
    "Longleftrightarrow", "mapsto", "longmapsto", "hookrightarrow", "hookleftarrow", "uparrow", "downarrow",
    "updownarrow", "Uparrow", "Downarrow", "nearrow", "searrow", "swarrow", "nwarrow", "iff", "implies",
    "impliedby", "rightleftharpoons", "rightharpoonup", "rightharpoondown", "leftharpoonup", "leftharpoondown",
    "xrightarrow", "xleftarrow", "xleftrightarrow", "xRightarrow", "xLeftarrow", "xLeftrightarrow",
    "xhookrightarrow", "xhookleftarrow", "xmapsto", "xrightleftharpoons", "xleftrightharpoons",
    "leadsto", "rightsquigarrow", "twoheadrightarrow", "twoheadleftarrow", "rightarrowtail", "leftarrowtail",
    "looparrowright", "looparrowleft", "curvearrowleft", "curvearrowright", "circlearrowleft", "circlearrowright",
    "multimap", "upharpoonleft", "upharpoonright", "downharpoonleft", "downharpoonright", "restriction",
    "upuparrows", "downdownarrows", "rightrightarrows", "leftleftarrows", "leftrightarrows", "rightleftarrows",
    "Lleftarrow", "Rrightarrow", "nrightarrow", "nleftarrow", "nleftrightarrow", "nRightarrow", "nLeftarrow",
    "nLeftrightarrow", "nless", "ngtr", "nleq", "ngeq", "nleqslant", "ngeqslant", "lneq", "gneq", "lneqq",
    "gneqq", "lvertneqq", "gvertneqq", "lnapprox", "gnapprox", "lnsim", "gnsim", "leqq", "geqq",
    "eqslantless", "eqslantgtr", "lll", "ggg", "lessdot", "gtrdot", "lesseqgtr", "gtreqless", "lesseqqgtr",
    "gtreqqless", "preccurlyeq", "succcurlyeq", "curlyeqprec", "curlyeqsucc", "precsim", "succsim",
    "precnsim", "succnsim", "precapprox", "succapprox", "precnapprox", "succnapprox", "nprec", "nsucc",
    "npreceq", "nsucceq", "precneqq", "succneqq", "subseteqq", "supseteqq", "subsetneqq", "supsetneqq",
    "varsubsetneq", "varsupsetneq", "varsubsetneqq", "varsupsetneqq", "nsubseteqq", "nsupseteqq",
    "between", "pitchfork", "backepsilon", "shortmid", "shortparallel", "nshortmid", "nshortparallel",
    "nparallel", "nvdash", "nvDash", "nVdash", "nVDash", "vDash", "Vdash", "Vvdash", "therefore", "because",
    "bumpeq", "Bumpeq", "circeq", "eqcirc", "fallingdotseq", "risingdotseq", "approxeq", "backsim",
    "backsimeq", "thicksim", "thickapprox", "nsim", "ncong", "sqsubset", "sqsupset", "sqsubseteq", "sqsupseteq",
    "Subset", "Supset",
    # Binary ops & symbols
    "times", "cdot", "cdots", "ldots", "vdots", "ddots", "dots", "pm", "mp", "div", "ast", "star", "circ",
    "bullet", "cup", "cap", "uplus", "sqcap", "sqcup", "vee", "wedge", "setminus", "smallsetminus", "wr",
    "diamond", "oplus", "ominus", "otimes", "oslash", "odot", "dagger", "ddagger", "amalg", "land", "lor",
    "lnot", "neg", "forall", "exists", "nexists", "emptyset", "varnothing", "infty", "nabla", "partial",
    "ell", "hbar", "imath", "jmath", "wp", "Re", "Im", "aleph", "beth", "angle", "measuredangle",
    "sphericalangle", "triangle", "square", "blacksquare", "Box", "Diamond", "lozenge", "clubsuit",
    "diamondsuit", "heartsuit", "spadesuit", "flat", "natural", "sharp", "prime", "backprime", "surd",
    "top", "bot", "checkmark", "degree", "colon", "quad", "qquad", "enspace", "thinspace", "medspace",
    "thickspace", "negthinspace", "hspace", "vspace", "phantom", "hphantom", "vphantom", "smash", "strut",
    "mathstrut", "ltimes", "rtimes", "leftthreetimes", "rightthreetimes", "curlywedge", "curlyvee",
    "barwedge", "veebar", "doublebarwedge", "boxplus", "boxminus", "boxtimes", "boxdot", "circledast",
    "circledcirc", "circleddash", "dotplus", "divideontimes", "intercal", "centerdot", "Cup", "Cap",
    "triangleleft", "triangleright", "trianglelefteq", "trianglerighteq", "ntriangleleft", "ntriangleright",
    "ntrianglelefteq", "ntrianglerighteq", "unlhd", "unrhd", "lhd", "rhd", "bowtie", "Join", "frown",
    "smile", "smallsmile", "smallfrown", "complement", "eth", "mho", "Finv", "Game", "diagup", "diagdown",
    "Bbbk", "circledS", "blacktriangle", "blacktriangledown", "blacktriangleleft", "blacktriangleright",
    "triangledown", "vartriangle", "bigstar", "maltese", "yen", "circledR",
    # Fonts, text, accents, layout
    "text", "textbf", "textit", "textrm", "textsf", "texttt", "textnormal", "textup", "textsl", "textsc",
    "mathrm", "mathbf", "mathit", "mathsf", "mathtt", "mathcal", "mathbb", "mathfrak", "mathscr", "boldsymbol",
    "bm", "rm", "bf", "it", "sf", "tt", "cal", "Bbb", "frak", "displaystyle", "textstyle", "scriptstyle",
    "scriptscriptstyle", "hat", "widehat", "check", "tilde", "widetilde", "acute", "grave", "dot", "ddot",
    "breve", "bar", "overline", "underline", "overbrace", "underbrace", "vec", "overrightarrow",
    "overleftarrow", "mathring", "stackrel", "overset", "underset", "substack", "boxed", "cancel", "bcancel",
    "xcancel", "color", "textcolor", "colorbox", "fbox", "rule", "raisebox", "mathrel", "mathbin",
    "mathord", "mathop", "mathopen", "mathclose", "mathpunct", "mathinner", "mathclap", "mathllap",
    "mathrlap", "notag", "nonumber", "tag", "label", "eqref", "ref",
    # Delimiters & environments
    "left", "right", "big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr", "biggl", "biggr",
    "Biggl", "Biggr", "bigm", "Bigm", "biggm", "Biggm", "middle", "langle", "rangle", "lfloor", "rfloor",
    "lceil", "rceil", "lvert", "rvert", "lVert", "rVert", "vert", "Vert", "backslash", "begin", "end",
    "hline", "hdashline", "cline", "multicolumn", "newline", "cr", "not", "choose", "atop", "over", "above",
    "ulcorner", "urcorner", "llcorner", "lrcorner", "lmoustache", "rmoustache", "lgroup", "rgroup",
    "arrowvert", "Arrowvert", "bracevert", "S", "P", "dag", "ddag", "copyright", "pounds",
    "l", "L", "o", "O", "oe", "OE", "ae", "AE", "aa", "AA", "ss", "i", "j", "c", "v", "u", "H", "k", "r", "d", "b",
})

_INNER_MATRIX_ENVS: frozenset[str] = frozenset({
    "matrix", "pmatrix", "bmatrix", "Bmatrix", "vmatrix", "Vmatrix",
    "smallmatrix", "array", "cases", "dcases", "rcases", "drcases", "subarray",
})


def _replace_intertext(expr: str) -> str:
    """Replace unsupported `\\intertext{...}` / `\\shortintertext{...}` with KaTeX-safe lines."""
    out: list[str] = []
    i = 0
    n = len(expr)
    cmd_re = re.compile(r"\\(?:short)?intertext\s*\{")
    while i < n:
        m = cmd_re.search(expr, i)
        if not m:
            out.append(expr[i:])
            break
        out.append(expr[i : m.start()])
        j = m.end()
        depth = 1
        while j < n and depth > 0:
            if expr[j] == "\\" and j + 1 < n:
                j += 2
                continue
            if expr[j] == "{":
                depth += 1
            elif expr[j] == "}":
                depth -= 1
            j += 1
        inner = expr[m.end() : j - 1 if depth == 0 else j].strip()
        if inner:
            if _MATH_ONLY_IN_TEXT_RE.search(inner) or any(ch in inner for ch in ("_", "^", "=", "&", "\\")):
                out.append(f" \\\\ {inner} \\\\ ")
            else:
                out.append(f" \\\\ \\text{{{inner}}} \\\\ ")
        i = j
    return "".join(out)


def _replace_unsupported_macros(expr: str) -> str:
    """Replace KaTeX/MathJax-incompatible or VLM-hallucinated control sequences."""
    # Portable replacements for mathtools / LaTeX-only macros
    expr = re.sub(r"\\coloneqq\b", ":=", expr)
    expr = re.sub(r"\\eqqcolon\b", "=:", expr)
    expr = re.sub(r"\\Coloneqq\b", "::=", expr)
    expr = re.sub(r"\\vcentcolon\b", ":", expr)
    expr = re.sub(r"\\slash\b", "/", expr)
    # Normalize `\begin { env }` / `\end { env }` and drop bare `\begin`/`\end` missing `{...}`
    expr = re.sub(r"\\(begin|end)\s*\{\s*([^}\s]+)\s*\}", r"\\\1{\2}", expr)
    expr = re.sub(r"\\(?:begin|end)\b(?!\s*\{)", "", expr)

    def _fix_macro(m: re.Match[str]) -> str:
        cmd = m.group(1)
        if cmd in _KATEX_SAFE_MACROS:
            return m.group(0)
        if cmd[0].isupper():
            return f"\\text{{{cmd}}}"
        return f"\\operatorname{{{cmd}}}"

    return re.sub(r"\\([A-Za-z]+)", _fix_macro, expr)


def _split_lr_across_alignment(expr: str) -> str:
    """Close/reopen `\\left`/`\\right` across `aligned` row (`\\\\`) or column (`&`) breaks."""
    token_re = re.compile(r"\\begin\{([^}]+)\}|\\end\{([^}]+)\}|\\left\b|\\right\b|\\\\|(?<!\\)&")
    out: list[str] = []
    last = 0
    inner_env_depth = 0
    lr_depth = 0
    for m in token_re.finditer(expr):
        tok = m.group(0)
        out.append(expr[last : m.start()])
        if m.group(1):
            if m.group(1) in _INNER_MATRIX_ENVS:
                inner_env_depth += 1
            out.append(tok)
        elif m.group(2):
            if m.group(2) in _INNER_MATRIX_ENVS:
                inner_env_depth = max(0, inner_env_depth - 1)
            out.append(tok)
        elif tok == "\\left":
            if inner_env_depth == 0:
                lr_depth += 1
            out.append(tok)
        elif tok == "\\right":
            if inner_env_depth == 0:
                lr_depth = max(0, lr_depth - 1)
            out.append(tok)
        elif tok in ("\\\\", "&") and inner_env_depth == 0 and lr_depth > 0:
            closers = " ".join(["\\right."] * lr_depth)
            openers = " ".join(["\\left."] * lr_depth)
            out.append(f" {closers} {tok} {openers} ")
        else:
            out.append(tok)
        last = m.end()
    out.append(expr[last:])
    return "".join(out)


def _sanitize_text_commands(expr: str) -> str:
    """Fix math-mode-only tokens and nested `$` inside `\\text{...}` blocks."""
    out: list[str] = []
    i = 0
    n = len(expr)
    cmd_re = re.compile(r"\\text(?:bf|it|rm|sf|tt)?\s*\{")
    while i < n:
        m = cmd_re.search(expr, i)
        if not m:
            out.append(expr[i:])
            break
        out.append(expr[i : m.start()])
        cmd_prefix = expr[m.start() : m.end() - 1].rstrip()
        j = m.end()
        depth = 1
        while j < n and depth > 0:
            if expr[j] == "\\" and j + 1 < n:
                j += 2
                continue
            if expr[j] == "{":
                depth += 1
            elif expr[j] == "}":
                depth -= 1
            j += 1
        inner = expr[m.end() : j - 1 if depth == 0 else j]
        if "$" in inner:
            # Split inline `$...$` out of `\text{...}` so `$` never appears inside `$$...$$`
            parts = re.split(r"(?<!\\)\$", inner)
            rebuilt: list[str] = []
            for p_idx, part in enumerate(parts):
                if p_idx % 2 == 0:
                    if part:
                        if _MATH_ONLY_IN_TEXT_RE.search(part) or "\\text" in part:
                            rebuilt.append(part)
                        else:
                            safe_part = re.sub(r"(?<!\\)([_^])", r"\\\1", part)
                            rebuilt.append(f"{cmd_prefix}{{{safe_part}}}")
                else:
                    if part.strip():
                        rebuilt.append(part.strip())
            out.append(" ".join(rebuilt))
        elif _MATH_ONLY_IN_TEXT_RE.search(inner):
            # Unwrap `\text{...}` containing math-only commands to prevent "allowed only in math mode"
            out.append(inner)
        else:
            # Escape bare `_` and `^` in text-mode identifiers (e.g. `\text{null_mean}`)
            safe_inner = re.sub(r"(?<!\\)([_^])", r"\\\1", inner)
            out.append(f"{cmd_prefix}{{{safe_inner}}}")
        i = j
    return "".join(out)


def _balance_latex_delimiters(expr: str) -> str:
    """Balance `{`/`}`, `\\begin`/`\\end`, and `\\left`/`\\right` in truncated VLM formulas."""
    # 1. Strip dangling `_` or `^` with no argument (e.g. truncated `d _` before `}` or `\end`)
    expr = re.sub(r"(?<!\\)[_^]\s*(?=$|[},;)\]]|\\end\b|\\right\b)", "", expr)

    # 2. Balance braces (ignoring escaped \{ and \}) and escape bare `&` trapped inside `{...}`
    chars: list[str] = []
    depth = 0
    i = 0
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch == "\\" and i + 1 < n:
            chars.append(ch)
            chars.append(expr[i + 1])
            i += 2
            continue
        if ch == "{":
            depth += 1
            chars.append(ch)
        elif ch == "}":
            if depth > 0:
                depth -= 1
                chars.append(ch)
        elif ch == "&" and depth > 0:
            chars.append("\\&")
        else:
            chars.append(ch)
        i += 1
    if depth > 0:
        chars.append("}" * depth)
    expr = "".join(chars)

    # 2. Close unclosed \begin{env} environments
    env_stack: list[str] = []
    for m in re.finditer(r"\\(begin|end)\s*\{([^}]+)\}", expr):
        kind, env_name = m.group(1), m.group(2).strip()
        if kind == "begin":
            env_stack.append(env_name)
        elif env_stack and env_stack[-1] == env_name:
            env_stack.pop()
    while env_stack:
        expr = f"{expr} \\end{{{env_stack.pop()}}}"

    # 3. Balance \left and \right with invisible `.` delimiters
    n_left = len(re.findall(r"\\left\b", expr))
    n_right = len(re.findall(r"\\right\b", expr))
    if n_left > n_right:
        expr = f"{expr} " + " ".join(["\\right."] * (n_left - n_right))
    elif n_right > n_left:
        expr = " ".join(["\\left."] * (n_right - n_left)) + f" {expr}"

    # 4. Split any \left...\right that crosses aligned `\\` or `&` boundaries
    expr = _split_lr_across_alignment(expr)

    return expr


def _compact_latex_block(match: re.Match[str]) -> str:
    expr = match.group(1).strip()
    # Drop degenerate truncated `\begin{array}{cccc...}` VLM repetition loops
    if re.search(r"\\begin\{array\}\s*\{\s*[clr|]{20,}", expr) and "\\end{array}" not in expr:
        expr = re.sub(r"\\begin\{array\}\s*\{\s*[clr|]{20,}[\s\S]*$", "", expr).strip()
    # Strip VLM repetition loops of empty \begin{matrix}...\end{matrix} blocks
    expr = re.sub(
        r"(?:\\quad\s*)*\\begin\{matrix\}(?:\s|\\text\s*\{\s*\}|&|\\\\|\\quad|\\,)+\\end\{matrix\}",
        "",
        expr,
    )
    expr = re.sub(
        r"(?<![\\A-Za-z])(?:[A-Za-z]\s+){2,}[A-Za-z](?![A-Za-z])",
        lambda m: m.group(0).replace(" ", ""),
        expr,
    )
    expr = re.sub(r"\s*_\s*\{\s*([^}]+?)\s*\}", r"_{\1}", expr)
    expr = re.sub(r"\s*\^\s*\{\s*([^}]+?)\s*\}", r"^{\1}", expr)
    expr = re.sub(r"\\frac\s*\{\s*([^}]+?)\s*\}\s*\{\s*([^}]+?)\s*\}", r"\\frac{\1}{\2}", expr)
    expr = _replace_intertext(expr)
    expr = _sanitize_text_commands(expr)
    expr = _replace_unsupported_macros(expr)
    # Remove any stray unescaped `$` remaining inside display math
    expr = re.sub(r"(?<!\\)\$", "", expr)
    expr = re.sub(r"\s{2,}", " ", expr)
    # Strip trailing empty spacing commands (including `\ ` escaped spaces, trailing `\\`,
    # and any dangling `\` that would escape the closing `$$`)
    expr = re.sub(r"(?:\\quad|\\,|\\;|\\:|\\!|\\\\|\\\s|\\(?=$)|\s)+$", "", expr)
    if not expr:
        return ""
    expr = _balance_latex_delimiters(expr)
    # Wrap bare `&` alignment tabs outside explicit environments in `\begin{aligned}...\end{aligned}`
    no_env = re.sub(r"\\begin\{([^}]+)\}[\s\S]*?\\end\{\1\}", "", expr)
    if re.search(r"(?<!\\)&", no_env):
        expr = f"\\begin{{aligned}} {expr} \\end{{aligned}}"
    return f"$${expr}$$"


def _unescape_markdown_entities(text: str) -> str:
    """Unescape HTML entities (`&gt;`, `&amp;`, safe `&lt;`) outside fenced code blocks."""
    out_lines: list[str] = []
    in_fence = False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("```") or s.startswith("~~~"):
            # Toggle only for multi-line fence delimiters, not single-line inline ```code```
            if len(s) == 3 or not (s.endswith("```") or s.endswith("~~~")):
                in_fence = not in_fence
            out_lines.append(line)
            continue
        if not in_fence and "&" in line:
            line = line.replace("&gt;", ">").replace("&amp;", "&")
            line = re.sub(r"&lt;(?![A-Za-z/!])", "<", line)
        out_lines.append(line)
    return "\n".join(out_lines)


def _normalize_hf_key(line: str) -> str:
    s = normalize_symbols(line).strip()
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\d+", "#", s)
    return s.lower()


def detect_repeatable_headers_footers(pdf_path: Path, band_ratio: float = 0.11) -> set[str]:
    """Detect repeatable header/footer text signatures across pages using pypdfium2.

    Inspects top and bottom page bands without writing anything to disk.
    Any normalized line appearing in the top or bottom band across >= 35% of pages
    (minimum 3 pages) is classified as repeatable header/footer data.
    """
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        n_pages = len(doc)
        if n_pages < 3:
            return set()

        top_counts: Counter[str] = Counter()
        bot_counts: Counter[str] = Counter()

        for p_idx in range(n_pages):
            page = doc[p_idx]
            page_h = float(page.get_height())
            if page_h <= 0:
                continue
            tp = page.get_textpage()
            try:
                n_rects = tp.count_rects()
                page_top_keys: set[str] = set()
                page_bot_keys: set[str] = set()
                for r_idx in range(n_rects):
                    left, bottom, right, top = tp.get_rect(r_idx)
                    # PDF coordinates have origin at bottom-left
                    in_top = bottom >= page_h * (1.0 - band_ratio)
                    in_bot = top <= page_h * band_ratio
                    if not (in_top or in_bot):
                        continue
                    txt = tp.get_text_bounded(left - 1, bottom - 1, right + 1, top + 1)
                    for raw_ln in txt.splitlines():
                        cleaned = raw_ln.strip()
                        if not cleaned:
                            continue
                        key = _normalize_hf_key(cleaned)
                        if not key:
                            continue
                        if in_top:
                            page_top_keys.add(key)
                        if in_bot:
                            page_bot_keys.add(key)
                for k in page_top_keys:
                    top_counts[k] += 1
                for k in page_bot_keys:
                    bot_counts[k] += 1
            finally:
                tp.close()

        threshold = max(3, int(n_pages * 0.35))
        repeatable: set[str] = set()
        for k, cnt in top_counts.items():
            if cnt >= threshold:
                repeatable.add(k)
        for k, cnt in bot_counts.items():
            if cnt >= threshold:
                repeatable.add(k)
        return repeatable
    finally:
        doc.close()


def _extract_pdf_outline(pdf_path: Path) -> dict[str, int]:
    outline: dict[str, int] = {}
    try:
        doc = pdfium.PdfDocument(str(pdf_path))
        for item in doc.get_toc():
            title = (item.get_title() if hasattr(item, "get_title") else getattr(item, "title", "") or "").strip()
            if not title:
                continue
            level = max(1, min(4, int(item.level) + 1))
            key = re.sub(r"\s+", " ", title).lower()
            outline.setdefault(key, level)
            stripped = re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", key)
            if stripped:
                outline.setdefault(stripped, level)
        doc.close()
    except Exception as exc:
        _debug_log("extract_pdf_outline", exc)
    return outline


def _is_table_row(line: str) -> bool:
    s = line.strip()
    return s.startswith("|") and s.endswith("|") and s.count("|") >= 2


def _is_sep_row(line: str) -> bool:
    s = line.strip()
    if not _is_table_row(s):
        return False
    inner = s.strip("|").replace("|", "").replace("-", "").replace(":", "").replace(" ", "")
    return len(inner) == 0


def _split_cells(line: str) -> list[str]:
    return [re.sub(r"\s{2,}", " ", c.strip()) for c in line.strip().strip("|").split("|")]


def _is_dotted_toc_table(header_cells: list[str], body_rows: list[list[str]]) -> bool:
    all_cells = header_cells + [c for row in body_rows for c in row]
    non_empty = [c for c in all_cells if c]
    if not non_empty:
        return False
    dotted = sum(1 for c in non_empty if re.search(r"\.{4,}\s*\d+\s*$", c))
    return dotted >= max(3, int(len(non_empty) * 0.45))


def _clean_table_block(header_cells: list[str], body_rows: list[list[str]]) -> list[str]:
    if _is_dotted_toc_table(header_cells, body_rows):
        return []

    ncols = len(header_cells)
    if body_rows and len(body_rows[0]) == ncols:
        first_row = body_rows[0]
        if (
            header_cells[0] == first_row[0]
            and len(set(header_cells[1:])) == 1
            and len(set(first_row[1:])) > 1
        ):
            parent = header_cells[1]
            header_cells = [header_cells[0]] + [f"{c} ({parent})" if c else parent for c in first_row[1:]]
            body_rows = body_rows[1:]

    out = [
        "| " + " | ".join(header_cells) + " |",
        "|" + "|".join(["---"] * ncols) + "|",
    ]
    for row in body_rows:
        if len(row) < ncols:
            row = row + [""] * (ncols - len(row))
        elif len(row) > ncols:
            row = row[: ncols - 1] + [" ".join(row[ncols - 1 :])]

        non_empty = [c for c in row if c]
        if len(non_empty) >= 3 and len(set(non_empty)) == 1 and len(non_empty) == ncols:
            row = [f"**{non_empty[0]}**"] + [""] * (ncols - 1)

        out.append("| " + " | ".join(row) + " |")
    return out


def _resolve_accelerator_device(device: str) -> AcceleratorDevice:
    key = (device or "auto").strip().lower()
    mapping = {
        "auto": AcceleratorDevice.AUTO,
        "cpu": AcceleratorDevice.CPU,
        "cuda": AcceleratorDevice.CUDA,
        "mps": AcceleratorDevice.MPS,
        "xpu": AcceleratorDevice.XPU,
    }
    return mapping.get(key, AcceleratorDevice.AUTO)


def _resolve_torch_device(device: str = "auto") -> str:
    import torch

    key = (device or "auto").strip().lower()
    if key == "cpu":
        return "cpu"
    if key == "cuda":
        return "cuda" if torch.cuda.is_available() else "cpu"
    if key == "mps":
        mps = getattr(torch.backends, "mps", None)
        return "mps" if (mps is not None and mps.is_available()) else "cpu"
    if torch.cuda.is_available():
        return "cuda"
    mps = getattr(torch.backends, "mps", None)
    if mps is not None and mps.is_available():
        return "mps"
    return "cpu"


def _preferred_gpu_dtype(torch_mod: Any, run_device: str) -> Any:
    if run_device == "cuda":
        if hasattr(torch_mod.cuda, "is_bf16_supported") and torch_mod.cuda.is_bf16_supported():
            return torch_mod.bfloat16
        return torch_mod.float16
    if run_device == "mps":
        return torch_mod.float16
    return torch_mod.float32


def _empty_gpu_cache(torch_mod: Any, run_device: str) -> None:
    try:
        if run_device == "mps" and hasattr(torch_mod, "mps") and hasattr(torch_mod.mps, "empty_cache"):
            torch_mod.mps.empty_cache()
        elif run_device == "cuda" and hasattr(torch_mod, "cuda") and hasattr(torch_mod.cuda, "empty_cache"):
            torch_mod.cuda.empty_cache()
    except Exception as exc:
        _debug_log("empty_gpu_cache", exc)


def _load_figure_classifier(models_dir: Path, device: str = "auto") -> dict[str, Any] | None:
    """Lazily load cached DocumentFigureClassifier-v2.0 for offline boilerplate detection."""
    cls_dir = models_dir / _FIGURE_CLASSIFIER_DIRNAME
    if not cls_dir.is_dir():
        _log(
            f"Figure classifier not found at {cls_dir}; "
            "falling back to spatial and section boilerplate rules."
        )
        return None
    try:
        import torch
        from transformers import AutoImageProcessor, AutoModelForImageClassification

        # Offline load only (local_files_only=True + HF_HUB_OFFLINE=1); no Hub download occurs.
        processor = AutoImageProcessor.from_pretrained(str(cls_dir), local_files_only=True)  # nosec B615
        model = AutoModelForImageClassification.from_pretrained(str(cls_dir), local_files_only=True)  # nosec B615
        model.eval()
        run_device = _resolve_torch_device(device)
        run_dtype = torch.float32
        if run_device in ("cuda", "mps"):
            try:
                model = model.to(device=run_device, dtype=torch.float32)
            except RuntimeError as exc:
                _log(f"Figure classifier GPU init failed on {run_device} ({exc}); using CPU.")
                run_device = "cpu"
                model = model.to(device="cpu", dtype=torch.float32)
        id2label = {int(k): str(v) for k, v in model.config.id2label.items()}
        _log(f"Loaded figure classifier ({_FIGURE_CLASSIFIER_DIRNAME}) on {run_device}")
        return {
            "processor": processor,
            "model": model,
            "id2label": id2label,
            "device": run_device,
            "dtype": run_dtype,
        }
    except Exception as exc:
        _log(f"Failed to load figure classifier ({exc}); falling back to spatial/section rules.")
        return None


def _get_worker_figure_classifier() -> dict[str, Any] | None:
    if not _WORKER_STATE.get("fig_cls_loaded"):
        _WORKER_STATE["fig_cls_loaded"] = True
        models_dir = _WORKER_STATE.get("models_dir")
        device = _WORKER_STATE.get("device", "auto")
        _WORKER_STATE["fig_cls"] = _load_figure_classifier(models_dir, device) if models_dir else None
    return _WORKER_STATE.get("fig_cls")


def _classify_figure_batch(
    pil_images: list[Any],
    classifier: dict[str, Any] | None,
    batch_size: int = 16,
) -> list[tuple[str | None, float]]:
    """Classify PIL crops in batches using the offline DocumentFigureClassifier-v2.0."""
    if not pil_images or classifier is None:
        return [(None, 0.0)] * len(pil_images)

    import torch

    processor = classifier["processor"]
    model = classifier["model"]
    id2label: dict[int, str] = classifier["id2label"]
    run_device: str = classifier["device"]
    bs = max(1, int(batch_size))
    results: list[tuple[str | None, float]] = []

    for start in range(0, len(pil_images), bs):
        chunk = pil_images[start : start + bs]
        try:
            inputs = processor(images=chunk, return_tensors="pt").to(run_device)
            with torch.inference_mode():
                logits = model(**inputs).logits
                probs = torch.softmax(logits, dim=-1)
                confs, idxs = torch.max(probs, dim=-1)
        except RuntimeError as exc:
            if run_device != "cpu":
                _log(f"Figure classifier runtime error on {run_device} ({exc}); falling back to CPU.")
                run_device = "cpu"
                classifier["device"] = "cpu"
                model = model.to(device="cpu", dtype=torch.float32)
                inputs = processor(images=chunk, return_tensors="pt").to("cpu")
                with torch.inference_mode():
                    logits = model(**inputs).logits
                    probs = torch.softmax(logits, dim=-1)
                    confs, idxs = torch.max(probs, dim=-1)
            else:
                raise
        for idx_val, conf_val in zip(idxs.tolist(), confs.tolist()):
            results.append((id2label.get(int(idx_val)), float(conf_val)))

    if run_device in ("cuda", "mps"):
        _empty_gpu_cache(torch, run_device)
    return results


def _is_classifier_boilerplate(label: str | None, conf: float, in_hf_band: bool) -> bool:
    if not label:
        return False
    thresh = _ALWAYS_BOILERPLATE_THRESHOLDS.get(label)
    if thresh is not None and conf >= thresh:
        return True
    if in_hf_band:
        hf_thresh = _HF_ONLY_BOILERPLATE_THRESHOLDS.get(label)
        if hf_thresh is not None and conf >= hf_thresh:
            return True
    return False


def _find_boilerplate_section_image_indices(raw_md: str) -> set[int]:
    """Return 0-based `<!-- image -->` indices appearing inside legal/boilerplate sections."""
    indices: set[int] = set()
    img_idx = 0
    boilerplate_level: int | None = None

    for line in raw_md.splitlines():
        stripped = line.strip()
        hm = re.match(r"^(#{1,6})\s+(.+?)\s*$", stripped)
        if hm:
            level = len(hm.group(1))
            title = hm.group(2).strip()
            if _BOILERPLATE_HEADING_RE.search(title):
                if boilerplate_level is None or level < boilerplate_level:
                    boilerplate_level = level
            elif boilerplate_level is not None and level <= boilerplate_level:
                boilerplate_level = None

        count_in_line = len(re.findall(r"<!--\s*image\s*-->", line))
        if count_in_line:
            if boilerplate_level is not None:
                for offset in range(count_in_line):
                    indices.add(img_idx + offset)
            img_idx += count_in_line

    return indices


def _encode_image_bytes(pil_img: Any, image_format: str, dpi: int) -> bytes:
    buf = io.BytesIO()
    if image_format == "webp":
        pil_img.save(buf, format="WEBP", quality=88, method=4)
    else:
        pil_img.save(buf, format="PNG", optimize=True, compress_level=6, dpi=(dpi, dpi))
    return buf.getvalue()


def _extract_pictures_in_memory(
    doc: Any,
    pdf_path: Path,
    dpi: int = 250,
    pad_pt: float = 4.0,
    image_format: str = "png",
    classifier: dict[str, Any] | None = None,
    batch_size: int = 16,
) -> tuple[list[dict[str, Any] | None], int]:
    """Crop PictureItems in RAM via pypdfium2 and classify boilerplate BEFORE PNG encoding.

    Omitted degenerate hairlines (< 12 pt) and classifier-flagged boilerplate images
    are never encoded or written to disk. Surviving items keep their RGB PIL crop
    only until cross-page repetition and boilerplate-section checks run, after which
    unique surviving assets are encoded once.
    """
    pictures = getattr(doc, "pictures", None) or []
    if not pictures:
        return [], 0

    results: list[dict[str, Any] | None] = [None] * len(pictures)
    candidates: list[dict[str, Any]] = []
    scale = dpi / 72.0
    pdf = pdfium.PdfDocument(str(pdf_path))
    page_cache: dict[int, Any] = {}

    try:
        for pic_idx, pic in enumerate(pictures):
            prov_list = getattr(pic, "prov", None) or []
            if not prov_list:
                continue

            prov = prov_list[0]
            page_no = int(prov.page_no)
            bbox = prov.bbox
            page_meta = doc.pages.get(page_no)
            if page_meta is None or page_no < 1 or page_no > len(pdf):
                continue

            page_w = float(page_meta.size.width)
            page_h = float(page_meta.size.height)

            if hasattr(bbox, "to_top_left_origin"):
                tl = bbox.to_top_left_origin(page_h)
                x0, y0, x1, y1 = float(tl.l), float(tl.t), float(tl.r), float(tl.b)
            else:
                x0, x1 = float(bbox.l), float(bbox.r)
                y0, y1 = page_h - float(bbox.t), page_h - float(bbox.b)

            if x1 < x0:
                x0, x1 = x1, x0
            if y1 < y0:
                y0, y1 = y1, y0

            # Rule (a): drop degenerate hairlines / rules before rendering or encoding
            if (x1 - x0) < 12.0 or (y1 - y0) < 12.0:
                continue

            in_hf_band = (y1 <= page_h * _HF_BAND_RATIO) or (y0 >= page_h * (1.0 - _HF_BAND_RATIO))

            if page_no not in page_cache:
                page_cache[page_no] = pdf[page_no - 1].render(scale=scale).to_pil()

            pil_page = page_cache[page_no]
            img_w, img_h = pil_page.size
            sx = img_w / page_w
            sy = img_h / page_h
            px0 = max(0, int((x0 - pad_pt) * sx))
            py0 = max(0, int((y0 - pad_pt) * sy))
            px1 = min(img_w, int((x1 + pad_pt) * sx))
            py1 = min(img_h, int((y1 + pad_pt) * sy))

            if px1 <= px0 or py1 <= py0:
                continue

            cropped = pil_page.crop((px0, py0, px1, py1))
            if cropped.mode != "RGB":
                cropped = cropped.convert("RGB")

            img_hash = hashlib.sha256(
                f"{cropped.size[0]}x{cropped.size[1]}:".encode() + cropped.tobytes()
            ).hexdigest()[:12]

            caption = ""
            try:
                cap_text = pic.caption_text(doc) if hasattr(pic, "caption_text") else ""
                caption = normalize_symbols(re.sub(r"\s+", " ", (cap_text or "").strip()))
            except Exception as exc:
                _debug_log("caption_text", exc)
                caption = ""

            candidates.append(
                {
                    "pic_idx": pic_idx,
                    "page_no": page_no,
                    "hash": img_hash,
                    "pil_img": cropped,
                    "caption": caption,
                    "in_hf_band": in_hf_band,
                    "ext": "webp" if image_format == "webp" else "png",
                }
            )
    finally:
        page_cache.clear()
        pdf.close()

    # Batch-classify in-memory crops before any PNG/WEBP encoding
    cls_preds = _classify_figure_batch(
        [c["pil_img"] for c in candidates],
        classifier=classifier,
        batch_size=min(16, max(1, batch_size)),
    )
    boilerplate_omitted = 0
    for item, (cls_label, cls_conf) in zip(candidates, cls_preds):
        if _is_classifier_boilerplate(cls_label, cls_conf, item["in_hf_band"]):
            boilerplate_omitted += 1
            item["pil_img"] = None
            continue
        item["cls_label"] = cls_label
        item["cls_conf"] = cls_conf
        results[item["pic_idx"]] = item

    return results, boilerplate_omitted


def _materialize_pictures(
    picture_items: list[dict[str, Any] | None],
    assets_dir: Path,
    n_pages: int,
    dpi: int,
    image_format: str,
    stats: DiskWriteStats,
    boilerplate_section_indices: set[int] | None = None,
) -> tuple[list[str | None], int, int, int]:
    """Deduplicate, omit repeated header/footer and boilerplate-section images, and write surviving assets."""
    # Rule (d): repeated image in top/bottom 14% header/footer band across >= 2 pages
    hf_pages_by_hash: dict[str, set[int]] = defaultdict(set)
    for item in picture_items:
        if item and item["in_hf_band"]:
            hf_pages_by_hash[item["hash"]].add(item["page_no"])

    repeated_logo_hashes = {h for h, pages in hf_pages_by_hash.items() if len(pages) >= 2}
    bp_indices = boilerplate_section_indices or set()

    links: list[str | None] = []
    saved_by_hash: dict[str, str] = {}
    figures_linked = 0
    logos_omitted = 0
    boilerplate_omitted_here = 0

    for idx, item in enumerate(picture_items):
        if item is None:
            links.append(None)
            continue
        h = item["hash"]
        if item["in_hf_band"] and h in repeated_logo_hashes:
            logos_omitted += 1
            boilerplate_omitted_here += 1
            item["pil_img"] = None
            links.append(None)
            continue

        # Rule (e): inside a boilerplate/legal/disclaimer section (preserve high-conf technical figures)
        if idx in bp_indices:
            cls_label = item.get("cls_label")
            cls_conf = float(item.get("cls_conf", 0.0))
            is_tech_figure = cls_label in _TECHNICAL_FIGURE_LABELS and cls_conf >= 0.65
            if not is_tech_figure:
                boilerplate_omitted_here += 1
                item["pil_img"] = None
                links.append(None)
                continue

        if h in saved_by_hash:
            fname = saved_by_hash[h]
            stats.images_deduplicated += 1
        else:
            fname = f"fig_p{item['page_no']:02d}_{h}.{item['ext']}"
            img_bytes = item.get("bytes")
            if img_bytes is None:
                pil_img = item.get("pil_img")
                if pil_img is None:
                    links.append(None)
                    continue
                img_bytes = _encode_image_bytes(pil_img, image_format=image_format, dpi=dpi)
            _write_bytes_if_changed(assets_dir / fname, img_bytes, stats)
            saved_by_hash[h] = fname

        item["pil_img"] = None
        label = item["caption"] if item["caption"] else f"Figure (p. {item['page_no']})"
        rel_target = f"{assets_dir.name}/{fname}"
        if any(ch in rel_target for ch in (" ", "(", ")")):
            rel_target = f"<{rel_target}>"
        links.append(f"![{label}]({rel_target})")
        figures_linked += 1

    return links, figures_linked, logos_omitted, boilerplate_omitted_here


def _build_frontmatter_and_assemble(
    body_lines: list[str],
    pdf_name: str,
    source_sha256: str,
    pages: int,
    tables: int,
    formulas: int,
    figures: int,
    hf_removed: int,
    boilerplate_images_omitted: int,
    ocr_used: bool,
    dpi: int,
    image_format: str,
) -> str:
    title = Path(pdf_name).stem
    in_fence = False
    for ln in body_lines[:40]:
        s = ln.strip()
        if s.startswith("```") or s.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        hm = re.match(r"^#{1,3}\s+(.+)$", s)
        if hm:
            title = hm.group(1).strip()
            break

    headings: list[dict[str, Any]] = []
    current_page = 1
    in_fence = False
    for idx, ln in enumerate(body_lines, start=1):
        s = ln.strip()
        if s.startswith("```") or s.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        pm = re.match(r"^<!--\s*Page\s+(\d+)\s*-->$", s)
        if pm:
            current_page = int(pm.group(1))
            continue
        hm = re.match(r"^(#{1,4})\s+(.+)$", s)
        if hm:
            if headings:
                headings[-1]["end_body_line"] = idx - 1
            headings.append(
                {
                    "level": len(hm.group(1)),
                    "title": hm.group(2).strip(),
                    "page": current_page,
                    "start_body_line": idx,
                    "end_body_line": len(body_lines),
                }
            )

    def _render_fm(offset: int) -> list[str]:
        fm = [
            "---",
            f"source_pdf: {json.dumps(pdf_name, ensure_ascii=False)}",
            f'source_sha256: "{source_sha256}"',
            f'converter: "{CONVERTER_VERSION}"',
            f"title: {json.dumps(title, ensure_ascii=False)}",
            f"pages: {pages}",
            f"tables: {tables}",
            f"formulas: {formulas}",
            f"figures: {figures}",
            f"header_footer_lines_removed: {hf_removed}",
            f"boilerplate_images_omitted: {boilerplate_images_omitted}",
            f"ocr_used: {'true' if ocr_used else 'false'}",
            f"render_dpi: {dpi}",
            f'image_format: "{image_format}"',
        ]
        if headings:
            fm.append("toc:")
            for h in headings[:80]:
                s_ln = h["start_body_line"] + offset
                e_ln = h["end_body_line"] + offset
                ht = json.dumps(h["title"], ensure_ascii=False)
                fm.append(f'  - {{ level: {h["level"]}, title: {ht}, page: {h["page"]}, lines: "L{s_ln}-L{e_ln}" }}')
        fm.append("---")
        fm.append("")
        return fm

    probe = _render_fm(0)
    final_fm = _render_fm(len(probe))
    return "\n".join(final_fm + body_lines).strip() + "\n"


def format_llm_markdown(
    raw_md: str,
    pdf_path: Path,
    source_sha256: str,
    picture_links: list[str | None],
    repeatable_hf: set[str],
    ocr_used: bool,
    dpi: int,
    image_format: str,
    boilerplate_images_omitted: int = 0,
) -> tuple[str, dict[str, int]]:
    text = normalize_symbols(raw_md)
    text = _unescape_markdown_entities(text)
    text = re.sub(r"\$\$([\s\S]+?)\$\$", _compact_latex_block, text)

    pic_iter = iter(picture_links)
    figs_linked = 0

    def _replace_img(_m: re.Match[str]) -> str:
        nonlocal figs_linked
        link = next(pic_iter, None)
        if link:
            figs_linked += 1
            return link
        return ""

    text = re.sub(r"<!--\s*image\s*-->", _replace_img, text)

    pages = text.split(PAGE_TOKEN)
    page_count = len(pages)

    # Strip repeatable header/footer lines near the top and bottom of each page, plus globally matched repeatable H/F lines
    hf_removed = 0
    cleaned_pages: list[str] = []
    for p_idx, page_body in enumerate(pages, start=1):
        p_lines = page_body.strip().splitlines()
        kept: list[str] = []
        n_ln = len(p_lines)
        for idx, line in enumerate(p_lines):
            stripped = line.strip()
            if stripped and not _is_table_row(stripped) and not stripped.startswith("![") and not stripped.startswith("$$"):
                norm_k = _normalize_hf_key(re.sub(r"^#{1,6}\s+", "", stripped))
                near_edge = idx < 4 or idx >= n_ln - 4
                if norm_k in repeatable_hf:
                    hf_removed += 1
                    continue
                if near_edge and _PAGE_NUM_RE.match(stripped):
                    hf_removed += 1
                    continue
            kept.append(line)
        cleaned_pages.append(f"<!-- Page {p_idx} -->\n" + "\n".join(kept).strip())

    text = "\n\n".join(cleaned_pages)

    outline = _extract_pdf_outline(pdf_path)
    cleaned: list[str] = []
    for line in text.splitlines():
        hm = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if hm:
            title = re.sub(r"\s{2,}", " ", hm.group(2).strip())
            level = len(hm.group(1))
            if outline:
                key = title.lower()
                stripped = re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", key)
                level = outline.get(key) or outline.get(stripped) or level
            line = f"{'#' * level} {title}"
        elif not _is_table_row(line):
            line = re.sub(r"(?<!^)\s{2,}", " ", line)
        cleaned.append(line)

    out_lines: list[str] = []
    i = 0
    n = len(cleaned)
    last_table_hdr_key: str | None = None
    table_count = 0

    while i < n:
        ln = cleaned[i]
        if _is_table_row(ln) and i + 1 < n and _is_sep_row(cleaned[i + 1]):
            header_cells = _split_cells(ln)
            i += 2
            body_rows: list[list[str]] = []
            while i < n and _is_table_row(cleaned[i]):
                body_rows.append(_split_cells(cleaned[i]))
                i += 1

            hdr_key = "|".join(c.lower() for c in header_cells)
            if last_table_hdr_key and hdr_key == last_table_hdr_key and out_lines:
                k = len(out_lines) - 1
                while k >= 0 and (
                    not out_lines[k].strip()
                    or re.match(r"^<!--\s*Page\s+\d+\s*-->$", out_lines[k].strip())
                    or re.match(r"^(?:#{1,6}\s+)?.*\(continued\)\s*$", out_lines[k].strip(), re.I)
                ):
                    k -= 1
                if k >= 0 and _is_table_row(out_lines[k]):
                    out_lines = out_lines[: k + 1]
                    tbl_lines = _clean_table_block(header_cells, body_rows)
                    out_lines.extend(tbl_lines[2:])
                    continue

            tbl_lines = _clean_table_block(header_cells, body_rows)
            if tbl_lines:
                out_lines.extend(tbl_lines)
                last_table_hdr_key = hdr_key
                table_count += 1
            continue

        if (
            ln.strip()
            and not ln.strip().startswith("<!-- Page ")
            and not re.match(r"^(?:#{1,6}\s+)?.*\(continued\)\s*$", ln.strip(), re.I)
        ):
            last_table_hdr_key = None
        out_lines.append(ln)
        i += 1

    body_text = re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip()
    body_lines = body_text.splitlines()
    formula_count = len(re.findall(r"\$\$[\s\S]+?\$\$", body_text))

    final_md = _build_frontmatter_and_assemble(
        body_lines=body_lines,
        pdf_name=pdf_path.name,
        source_sha256=source_sha256,
        pages=page_count,
        tables=table_count,
        formulas=formula_count,
        figures=figs_linked,
        hf_removed=hf_removed,
        boilerplate_images_omitted=boilerplate_images_omitted,
        ocr_used=ocr_used,
        dpi=dpi,
        image_format=image_format,
    )
    metrics = {
        "pages": page_count,
        "tables": table_count,
        "formulas": formula_count,
        "figures": figs_linked,
        "header_footer_lines_removed": hf_removed,
        "boilerplate_images_omitted": boilerplate_images_omitted,
    }
    return final_md, metrics


_FORMULA_GUARD_INSTALLED = False
_FORMULA_TARGET_DEVICE = "auto"


def _install_code_formula_guard(max_new_tokens: int = 512, target_device: str = "auto") -> None:
    """Prevent CodeFormulaV2 repetition loops and accelerate generation on GPU with CPU fallback.

    Supports both:
    - Legacy Docling `CodeFormulaModel`
    - Docling 2.156+ `CodeFormulaVlmModel` backed by `TransformersVlmEngine`
    """
    global _FORMULA_GUARD_INSTALLED, _FORMULA_TARGET_DEVICE
    _FORMULA_TARGET_DEVICE = (target_device or "auto").strip().lower()
    if _FORMULA_GUARD_INSTALLED:
        return
    _FORMULA_GUARD_INSTALLED = True

    import torch
    from transformers import StoppingCriteria, StoppingCriteriaList

    class _RepeatStoppingCriteria(StoppingCriteria):
        def __init__(self, prompt_len: int, eos_ids: set[int], repeat_window: int = 36) -> None:
            self.prompt_len = prompt_len
            self.eos_ids = eos_ids
            self.repeat_window = max(30, int(repeat_window))
            self.done: list[bool] | None = None
            self.repeated: list[bool] | None = None

        def __call__(self, input_ids: torch.LongTensor, scores: torch.FloatTensor, **kwargs: Any) -> bool:
            bsz, seq_len = input_ids.shape
            if self.done is None:
                self.done = [False] * bsz
                self.repeated = [False] * bsz
            gen_len = seq_len - self.prompt_len
            if gen_len < 16:
                return False
            for b in range(bsz):
                if self.done[b]:
                    continue
                last_tok = int(input_ids[b, -1])
                if last_tok in self.eos_ids:
                    self.done[b] = True
                    continue
                tail16 = input_ids[b, -16:].tolist()
                if len(set(tail16)) <= 2:
                    self.done[b] = True
                    self.repeated[b] = True
                    continue
                win = min(gen_len, self.repeat_window)
                tail = input_ids[b, -win:].tolist()
                for k in (1, 2, 3, 4, 5, 6):
                    if win >= k * 5 and tail[-k * 5 :] == tail[-k:] * 5:
                        self.done[b] = True
                        self.repeated[b] = True
                        break
            return all(self.done)

    def _collect_eos_ids(tokenizer: Any) -> set[int]:
        eos_ids: set[int] = set()
        if tokenizer is None:
            return eos_ids
        raw_eos = getattr(tokenizer, "eos_token_id", None)
        if isinstance(raw_eos, int) and raw_eos >= 0:
            eos_ids.add(raw_eos)
        elif isinstance(raw_eos, (list, tuple, set)):
            for x in raw_eos:
                if isinstance(x, int) and x >= 0:
                    eos_ids.add(x)
        try:
            eou_id = tokenizer.convert_tokens_to_ids("<end_of_utterance>")
            if isinstance(eou_id, int) and eou_id >= 0:
                eos_ids.add(eou_id)
        except Exception as exc:
            _debug_log("collect_eos_ids", exc)
        return eos_ids

    # 1. Patch Docling 2.156+ TransformersVlmEngine (used by CodeFormulaVlmModel)
    try:
        from docling.models.inference_engines.vlm.transformers_engine import TransformersVlmEngine

        orig_vlm_init = TransformersVlmEngine.initialize
        orig_vlm_predict_batch = TransformersVlmEngine.predict_batch

        def _guarded_vlm_init(self: Any) -> None:
            orig_vlm_init(self)
            if self.vlm_model is None or getattr(self, "_reapmd_vlm_device_ready", False):
                return
            self._reapmd_vlm_device_ready = True
            target_dev = _resolve_torch_device(_FORMULA_TARGET_DEVICE)
            if target_dev in ("cuda", "mps"):
                target_dtype = _preferred_gpu_dtype(torch, target_dev)
                try:
                    self.vlm_model = self.vlm_model.to(device=target_dev, dtype=target_dtype)
                    self.device = target_dev
                    _log(f"Accelerated CodeFormulaV2 (TransformersVlmEngine) on {target_dev} ({target_dtype})")
                except RuntimeError as exc:
                    _log(
                        f"CodeFormulaV2 GPU move failed on {target_dev} ({exc}); "
                        "falling back to CPU float32."
                    )
                    self.vlm_model = self.vlm_model.to(device="cpu", dtype=torch.float32)
                    self.device = "cpu"
                    _empty_gpu_cache(torch, target_dev)

        def _guarded_vlm_predict_batch(self: Any, input_batch: Any) -> Any:
            if not self._initialized:
                self.initialize()
            model = getattr(self, "vlm_model", None)
            if model is None or not input_batch:
                return orig_vlm_predict_batch(self, input_batch)

            had_instance_gen = "generate" in getattr(model, "__dict__", {})
            orig_instance_gen = model.__dict__.get("generate") if had_instance_gen else None
            orig_generate = model.generate
            active_dev = str(getattr(self, "device", "cpu"))

            tokenizer = None
            if hasattr(self, "_get_tokenizer"):
                try:
                    tokenizer = self._get_tokenizer()
                except Exception as exc:
                    _debug_log("vlm_get_tokenizer", exc)
                    tokenizer = None
            if tokenizer is None:
                tokenizer = getattr(getattr(self, "processor", None), "tokenizer", None)
            eos_ids = _collect_eos_ids(tokenizer)

            def _wrapped_generate(*args: Any, **gen_kwargs: Any) -> Any:
                nonlocal active_dev
                active_dev = str(getattr(self, "device", "cpu"))
                try:
                    model_dtype = next(model.parameters()).dtype
                except StopIteration:
                    model_dtype = torch.float32

                if "pixel_values" in gen_kwargs and torch.is_tensor(gen_kwargs["pixel_values"]):
                    pv = gen_kwargs["pixel_values"]
                    if pv.is_floating_point() and pv.dtype != model_dtype:
                        gen_kwargs["pixel_values"] = pv.to(dtype=model_dtype)

                # Enforce max_new_tokens cap to prevent runaway generation
                gen_cfg = gen_kwargs.get("generation_config")
                if gen_cfg is not None:
                    cur_max = getattr(gen_cfg, "max_new_tokens", None)
                    if cur_max is None or cur_max > max_new_tokens:
                        gen_cfg.max_new_tokens = max_new_tokens
                elif gen_kwargs.get("max_new_tokens", max_new_tokens + 1) > max_new_tokens:
                    gen_kwargs["max_new_tokens"] = max_new_tokens

                # Attach repetition-loop stopping criteria
                input_ids = gen_kwargs.get("input_ids")
                if torch.is_tensor(input_ids) and input_ids.ndim == 2:
                    stopper = _RepeatStoppingCriteria(int(input_ids.shape[1]), eos_ids)
                    sc_list = gen_kwargs.get("stopping_criteria")
                    if sc_list is None:
                        gen_kwargs["stopping_criteria"] = StoppingCriteriaList([stopper])
                    else:
                        gen_kwargs["stopping_criteria"] = StoppingCriteriaList([*sc_list, stopper])

                try:
                    return orig_generate(*args, **gen_kwargs)
                except RuntimeError as exc:
                    if active_dev != "cpu":
                        prev_dev = active_dev
                        _log(
                            f"CodeFormulaV2 (TransformersVlmEngine) failed on {prev_dev} ({exc}); "
                            "falling back to CPU float32."
                        )
                        self.vlm_model = model.to(device="cpu", dtype=torch.float32)
                        self.device = "cpu"
                        active_dev = "cpu"
                        _empty_gpu_cache(torch, prev_dev)

                        cpu_kwargs = {}
                        for k, v in gen_kwargs.items():
                            if torch.is_tensor(v):
                                if k == "pixel_values" and v.is_floating_point():
                                    cpu_kwargs[k] = v.to(device="cpu", dtype=torch.float32)
                                else:
                                    cpu_kwargs[k] = v.to(device="cpu")
                            else:
                                cpu_kwargs[k] = v
                        return orig_generate(*args, **cpu_kwargs)
                    raise

            model.generate = _wrapped_generate
            try:
                return orig_vlm_predict_batch(self, input_batch)
            finally:
                if had_instance_gen:
                    model.__dict__["generate"] = orig_instance_gen
                else:
                    model.__dict__.pop("generate", None)
                if active_dev in ("cuda", "mps"):
                    _empty_gpu_cache(torch, active_dev)

        TransformersVlmEngine.initialize = _guarded_vlm_init  # type: ignore[method-assign]
        TransformersVlmEngine.predict_batch = _guarded_vlm_predict_batch  # type: ignore[method-assign]
    except ImportError:
        pass

    # 2. Patch legacy Docling CodeFormulaModel (for older Docling versions)
    try:
        from docling.models.stages.code_formula.code_formula_model import CodeFormulaModel
    except ImportError:
        return

    def _prepare_formula_device(model_stage: Any) -> tuple[str, Any]:
        if getattr(model_stage, "_reapmd_force_cpu", False):
            return "cpu", torch.float32

        if getattr(model_stage, "_reapmd_device_ready", False):
            return model_stage._reapmd_run_device, model_stage._reapmd_run_dtype

        run_device = _resolve_torch_device(_FORMULA_TARGET_DEVICE)
        run_dtype = _preferred_gpu_dtype(torch, run_device)
        if run_device in ("cuda", "mps"):
            try:
                model_stage._model = model_stage._model.to(device=run_device, dtype=run_dtype)
                _log(f"CodeFormulaModel moved to {run_device} ({run_dtype})")
            except RuntimeError as exc:
                _log(f"CodeFormulaModel GPU move failed on {run_device} ({exc}); falling back to CPU float32.")
                run_device = "cpu"
                run_dtype = torch.float32
                model_stage._reapmd_force_cpu = True
                model_stage._model = model_stage._model.to(device="cpu", dtype=torch.float32)
        else:
            try:
                first_param = next(model_stage._model.parameters())
                if first_param.device.type != "cpu" or first_param.dtype != torch.float32:
                    model_stage._model = model_stage._model.to(device="cpu", dtype=torch.float32)
            except StopIteration:
                pass

        model_stage._reapmd_device_ready = True
        model_stage._reapmd_run_device = run_device
        model_stage._reapmd_run_dtype = run_dtype
        return run_device, run_dtype

    def _run_generate(
        model_stage: Any,
        prompts: list[str],
        images: list[Any],
        run_device: str,
        run_dtype: Any,
        eos_ids: set[int],
    ) -> tuple[Any, int, list[bool] | None]:
        inputs = model_stage._processor(text=prompts, images=images, return_tensors="pt").to(run_device)
        if run_dtype != torch.float32 and "pixel_values" in inputs:
            inputs["pixel_values"] = inputs["pixel_values"].to(dtype=run_dtype)
        prompt_len = inputs.input_ids.shape[1]
        stopper = StoppingCriteriaList([_RepeatStoppingCriteria(prompt_len, eos_ids)])
        cap = min(max_new_tokens, max(32, model_stage._model_max_length - prompt_len))
        with torch.inference_mode():
            generated_ids = model_stage._model.generate(
                **inputs,
                max_new_tokens=cap,
                use_cache=True,
                do_sample=False,
                stopping_criteria=stopper,
            )
        return generated_ids, prompt_len, stopper[0].repeated

    def _guarded_call(self: Any, doc: Any, element_batch: Any) -> Any:
        if not self.enabled:
            for el in element_batch:
                yield el.item
            return

        elements: list[Any] = []
        labels: list[str] = []
        images: list[Any] = []
        for el in element_batch:
            elements.append(el.item)
            labels.append(el.item.label)
            images.append(el.image)

        prompts = [self._get_prompt(lbl) for lbl in labels]
        eos_ids = _collect_eos_ids(getattr(self._processor, "tokenizer", None))

        run_device, run_dtype = _prepare_formula_device(self)
        try:
            generated_ids, prompt_len, repeated_raw = _run_generate(
                self, prompts, images, run_device, run_dtype, eos_ids
            )
            if run_device in ("cuda", "mps"):
                _empty_gpu_cache(torch, run_device)
        except RuntimeError as exc:
            if run_device != "cpu":
                _log(f"CodeFormulaModel failed on {run_device} ({exc}); retrying on CPU float32.")
                self._reapmd_force_cpu = True
                self._reapmd_run_device = "cpu"
                self._reapmd_run_dtype = torch.float32
                self._reapmd_device_ready = True
                self._model = self._model.to(device="cpu", dtype=torch.float32)
                _empty_gpu_cache(torch, run_device)
                generated_ids, prompt_len, repeated_raw = _run_generate(
                    self, prompts, images, "cpu", torch.float32, eos_ids
                )
            else:
                raise

        outputs = self._processor.batch_decode(generated_ids[:, prompt_len:], skip_special_tokens=False)
        outputs = self._post_process(outputs)
        repeated_flags = repeated_raw or [False] * len(elements)

        for item, output, was_rep in zip(elements, outputs, repeated_flags):
            if was_rep:
                output = re.sub(r"(.{1,8}?)\1{4,}\s*$", "", output).strip()
            if hasattr(item, "code_language"):
                output, code_language = self._extract_code_language(output)
                item.code_language = self._get_code_language_enum(code_language)
            item.text = output
            yield item

    CodeFormulaModel.__call__ = _guarded_call  # type: ignore[method-assign]


def _build_converter(
    models_dir: Path,
    do_ocr: bool,
    num_threads: int = 4,
    device: str = "auto",
    batch_size: int = 16,
) -> DocumentConverter:
    _install_code_formula_guard(target_device=device)
    acc_device = _resolve_accelerator_device(device)
    bs = max(1, int(batch_size))
    opts = PdfPipelineOptions(
        artifacts_path=str(models_dir),
        do_ocr=do_ocr,
        do_table_structure=True,
        do_formula_enrichment=True,
        generate_picture_images=False,
        layout_batch_size=bs,
        table_batch_size=bs,
        ocr_batch_size=bs,
        accelerator_options=AcceleratorOptions(num_threads=num_threads, device=acc_device),
    )
    opts.table_structure_options.mode = TableFormerMode.ACCURATE
    opts.table_structure_options.do_cell_matching = True
    if do_ocr:
        ocr_kwargs: dict[str, Any] = {}
        if "backend" in getattr(RapidOcrOptions, "model_fields", {}):
            ocr_kwargs["backend"] = "onnxruntime" if importlib.util.find_spec("onnxruntime") else "torch"
        opts.ocr_options = RapidOcrOptions(**ocr_kwargs)
    return DocumentConverter(
        allowed_formats=[InputFormat.PDF],
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)},
    )


def _pdf_page_count_and_needs_ocr(pdf_path: Path, sample_limit: int = 10) -> tuple[int, bool]:
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        n_pages = len(doc)
        if n_pages == 0:
            return 0, False
        step = max(1, n_pages // sample_limit)
        indices = list(range(0, n_pages, step))[:sample_limit]
        total_chars = 0
        for idx in indices:
            tp = doc[idx].get_textpage()
            try:
                txt = tp.get_text_range()
                total_chars += len(re.sub(r"\s+", "", txt))
            finally:
                tp.close()
        avg_chars = total_chars / max(1, len(indices))
        return n_pages, avg_chars < 150
    finally:
        doc.close()


_WORKER_STATE: dict[str, Any] = {}


def _init_worker(models_dir_str: str, num_threads: int, device: str = "auto", batch_size: int = 16) -> None:
    t0 = time.time()
    _WORKER_STATE["models_dir"] = Path(models_dir_str)
    _WORKER_STATE["num_threads"] = num_threads
    _WORKER_STATE["device"] = device
    _WORKER_STATE["batch_size"] = max(1, int(batch_size))
    _WORKER_STATE["fig_cls_loaded"] = False
    _WORKER_STATE["fig_cls"] = None
    _WORKER_STATE["conv_fast"] = _build_converter(
        Path(models_dir_str),
        do_ocr=False,
        num_threads=num_threads,
        device=device,
        batch_size=batch_size,
    )
    _WORKER_STATE["conv_ocr"] = None
    _log(
        f"Worker ready (pid={os.getpid()}, device={device}, batch={batch_size}, "
        f"threads={num_threads}, loaded in {time.time() - t0:.1f}s)"
    )


def _get_worker_converter(use_ocr: bool) -> DocumentConverter:
    if use_ocr:
        if _WORKER_STATE.get("conv_ocr") is None:
            _WORKER_STATE["conv_ocr"] = _build_converter(
                _WORKER_STATE["models_dir"],
                do_ocr=True,
                num_threads=_WORKER_STATE["num_threads"],
                device=_WORKER_STATE.get("device", "auto"),
                batch_size=_WORKER_STATE.get("batch_size", 16),
            )
        return _WORKER_STATE["conv_ocr"]
    return _WORKER_STATE["conv_fast"]


def _convert_single_pdf(
    pdf_path: Path,
    out_md: Path,
    dpi: int,
    chunk_size: int,
    image_format: str,
    force: bool,
    job_label: str = "",
    progress: _BatchProgress | None = None,
) -> dict[str, Any]:
    t0 = time.time()
    prefix = f"{job_label} " if job_label else ""
    stats = DiskWriteStats()

    try:
        source_sha256 = compute_file_sha256(pdf_path)
        if not force and _check_existing_md_hash(out_md, source_sha256, dpi, image_format):
            dt = round(time.time() - t0, 3)
            _log(f"{prefix}Skipped unchanged {pdf_path.name} (0 bytes written)")
            return {
                "pdf": str(pdf_path),
                "md": str(out_md),
                "ok": True,
                "skipped": True,
                "seconds": dt,
                "bytes_written": 0,
                "write_ops": 0,
            }

        n_pages, needs_ocr = _pdf_page_count_and_needs_ocr(pdf_path)
        repeatable_hf = detect_repeatable_headers_footers(pdf_path)
        _log(
            f"{prefix}Starting {pdf_path.name} "
            f"({n_pages}p, ocr={needs_ocr}, hf_sigs={len(repeatable_hf)})"
        )

        ocr_used = needs_ocr
        conv = _get_worker_converter(needs_ocr)
        fig_cls = _get_worker_figure_classifier()
        cls_batch_size = int(_WORKER_STATE.get("batch_size", 16))

        def _run_all_chunks(active_conv: DocumentConverter) -> tuple[str, list[dict[str, Any] | None], int]:
            if n_pages <= chunk_size or n_pages == 0:
                res = active_conv.convert(str(pdf_path))
                raw = res.document.export_to_markdown(page_break_placeholder=f"\n\n{PAGE_TOKEN}\n\n")
                pics, bp_omitted = _extract_pictures_in_memory(
                    res.document,
                    pdf_path,
                    dpi=dpi,
                    image_format=image_format,
                    classifier=fig_cls,
                    batch_size=cls_batch_size,
                )
                del res
                gc.collect()
                if progress is not None and n_pages > 0:
                    progress.record_chunk(n_pages)
                return raw, pics, bp_omitted

            md_parts: list[str] = []
            all_pics: list[dict[str, Any] | None] = []
            total_bp_omitted = 0
            chunks = _plan_balanced_chunks(n_pages, chunk_size)
            total_chunks = len(chunks)
            for c_idx, (start_p, end_p) in enumerate(chunks, start=1):
                tc = time.time()
                res = active_conv.convert(str(pdf_path), page_range=(start_p, end_p))
                md_parts.append(res.document.export_to_markdown(page_break_placeholder=f"\n\n{PAGE_TOKEN}\n\n"))
                chunk_pics, chunk_bp = _extract_pictures_in_memory(
                    res.document,
                    pdf_path,
                    dpi=dpi,
                    image_format=image_format,
                    classifier=fig_cls,
                    batch_size=cls_batch_size,
                )
                all_pics.extend(chunk_pics)
                total_bp_omitted += chunk_bp
                del res
                gc.collect()
                _log(
                    f"{prefix}{pdf_path.name}: chunk {c_idx}/{total_chunks} "
                    f"(p.{start_p}-{end_p}) in {time.time() - tc:.1f}s"
                )
                if progress is not None:
                    progress.record_chunk(end_p - start_p + 1)
            return f"\n\n{PAGE_TOKEN}\n\n".join(md_parts), all_pics, total_bp_omitted

        raw_md, pic_items, cls_bp_omitted = _run_all_chunks(conv)

        # Safety-net RapidOCR fallback if native text yielded < 150 chars/page
        if not needs_ocr and len(raw_md.strip()) / max(1, n_pages) < 150:
            _log(f"{prefix}{pdf_path.name}: low text density (<150 chars/p), retrying with RapidOCR")
            if progress is not None and n_pages > 0:
                progress.add_extra_pages(n_pages)
            conv_ocr = _get_worker_converter(True)
            raw_ocr, pics_ocr, cls_bp_ocr = _run_all_chunks(conv_ocr)
            if len(raw_ocr.strip()) > len(raw_md.strip()):
                raw_md, pic_items, cls_bp_omitted = raw_ocr, pics_ocr, cls_bp_ocr
                ocr_used = True

        bp_section_indices = _find_boilerplate_section_image_indices(raw_md)
        assets_dir = out_md.parent / f"{out_md.stem}_assets"
        pic_links, _, logos_omitted, post_bp_omitted = _materialize_pictures(
            pic_items,
            assets_dir,
            n_pages,
            dpi=dpi,
            image_format=image_format,
            stats=stats,
            boilerplate_section_indices=bp_section_indices,
        )
        total_boilerplate_omitted = cls_bp_omitted + post_bp_omitted

        final_md, metrics = format_llm_markdown(
            raw_md=raw_md,
            pdf_path=pdf_path,
            source_sha256=source_sha256,
            picture_links=pic_links,
            repeatable_hf=repeatable_hf,
            ocr_used=ocr_used,
            dpi=dpi,
            image_format=image_format,
            boilerplate_images_omitted=total_boilerplate_omitted,
        )

        _write_bytes_if_changed(out_md, final_md.encode("utf-8"), stats)
        dt = round(time.time() - t0, 2)
        _log(
            f"{prefix}Finished {pdf_path.name} in {dt}s "
            f"({metrics['pages']}p, {metrics['tables']} tbl, {metrics['formulas']} eq, "
            f"{metrics['figures']} fig, {metrics['header_footer_lines_removed']} hf, "
            f"{total_boilerplate_omitted} bp_img, {stats.bytes_written / 1024:.1f} KB written)"
        )
        return {
            "pdf": str(pdf_path),
            "md": str(out_md),
            "ok": True,
            "skipped": False,
            "seconds": dt,
            "ocr_used": ocr_used,
            "logos_omitted": logos_omitted,
            "boilerplate_images_omitted": total_boilerplate_omitted,
            "bytes_written": stats.bytes_written,
            "write_ops": stats.write_ops,
            "files_skipped_unchanged": stats.files_skipped_unchanged,
            "images_deduplicated": stats.images_deduplicated,
            **metrics,
        }
    except Exception as exc:
        _log(f"{prefix}FAILED {pdf_path.name}: {exc}")
        return {
            "pdf": str(pdf_path),
            "md": str(out_md),
            "ok": False,
            "skipped": False,
            "error": str(exc),
            "bytes_written": stats.bytes_written,
            "write_ops": stats.write_ops,
        }


def _convert_single_pdf_task(args_tuple: tuple[str, str, int, int, str, bool, str]) -> dict[str, Any]:
    pdf_str, md_str, dpi, chunk_size, image_format, force, job_label = args_tuple
    return _convert_single_pdf(
        Path(pdf_str),
        Path(md_str),
        dpi=dpi,
        chunk_size=chunk_size,
        image_format=image_format,
        force=force,
        job_label=job_label,
    )


def _get_total_ram_gb() -> float | None:
    """Return total physical system RAM in GiB across macOS, Linux, and Windows."""
    try:
        if os.name == "nt":
            import ctypes

            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MemoryStatusEx()
            stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return stat.ullTotalPhys / (1024.0**3)
            return None
        if hasattr(os, "sysconf"):
            page_size = os.sysconf("SC_PAGE_SIZE")
            phys_pages = os.sysconf("SC_PHYS_PAGES")
            if isinstance(page_size, int) and isinstance(phys_pages, int) and page_size > 0 and phys_pages > 0:
                return (page_size * phys_pages) / (1024.0**3)
    except Exception as exc:
        _debug_log("get_total_ram_gb", exc)
        return None
    return None


def _is_single_gpu_device(device: str) -> bool:
    """Return True when conversion shares one physical GPU (MPS or single CUDA)."""
    try:
        run_dev = _resolve_torch_device(device)
        if run_dev == "mps":
            return True
        if run_dev == "cuda":
            import torch

            return int(torch.cuda.device_count()) <= 1
        return False
    except Exception as exc:
        _debug_log("is_single_gpu_device", exc)
        return False


def _get_cuda_vram_gb(device: str) -> float | None:
    """Return VRAM in GiB for CUDA device 0, or None when unavailable/not CUDA."""
    try:
        if _resolve_torch_device(device) != "cuda":
            return None
        import torch

        props = torch.cuda.get_device_properties(0)
        return float(props.total_memory) / (1024.0**3)
    except Exception as exc:
        _debug_log("get_cuda_vram_gb", exc)
        return None


def _fast_page_count(pdf_path: Path) -> int:
    """Return page count quickly via pypdfium2 without full layout parsing."""
    doc = None
    try:
        doc = pdfium.PdfDocument(str(pdf_path))
        return len(doc)
    except Exception as exc:
        _debug_log("fast_page_count", exc)
        return 0
    finally:
        if doc is not None:
            doc.close()


def _plan_balanced_chunks(n_pages: int, chunk_size: int) -> list[tuple[int, int]]:
    """Split 1..n_pages into balanced contiguous inclusive (start_p, end_p) ranges."""
    if n_pages <= 0:
        return []
    cs = max(1, int(chunk_size))
    if n_pages <= cs:
        return [(1, n_pages)]
    num_chunks = (n_pages + cs - 1) // cs
    base, rem = divmod(n_pages, num_chunks)
    ranges: list[tuple[int, int]] = []
    start_p = 1
    for i in range(num_chunks):
        span = base + (1 if i < rem else 0)
        end_p = start_p + span - 1
        ranges.append((start_p, end_p))
        start_p = end_p + 1
    return ranges


def _convert_pdf_chunk_task(
    args_tuple: tuple[str, int, int, bool, int, str, str],
) -> dict[str, Any]:
    """Convert one PDF page range inside a worker process and compress surviving images in RAM."""
    pdf_str, start_p, end_p, use_ocr, dpi, image_format, chunk_label = args_tuple
    pdf_path = Path(pdf_str)
    t0 = time.time()
    try:
        conv = _get_worker_converter(use_ocr)
        fig_cls = _get_worker_figure_classifier()
        cls_batch_size = int(_WORKER_STATE.get("batch_size", 16))
        res = conv.convert(pdf_str, page_range=(start_p, end_p))
        raw_md = res.document.export_to_markdown(page_break_placeholder=f"\n\n{PAGE_TOKEN}\n\n")
        chunk_pics, chunk_bp = _extract_pictures_in_memory(
            res.document,
            pdf_path,
            dpi=dpi,
            image_format=image_format,
            classifier=fig_cls,
            batch_size=cls_batch_size,
        )
        del res

        chunk_image_bytes: dict[str, bytes] = {}
        for item in chunk_pics:
            if item is None:
                continue
            h = item["hash"]
            pil_img = item.pop("pil_img", None)
            if pil_img is not None and h not in chunk_image_bytes:
                chunk_image_bytes[h] = _encode_image_bytes(pil_img, image_format=image_format, dpi=dpi)
            item["pil_img"] = None

        gc.collect()
        dt = round(time.time() - t0, 2)
        _log(f"{chunk_label} {pdf_path.name} (p.{start_p}-{end_p}) in {dt:.1f}s")
        return {
            "ok": True,
            "raw_md": raw_md,
            "pics": chunk_pics,
            "image_bytes": chunk_image_bytes,
            "cls_bp_omitted": chunk_bp,
            "seconds": dt,
        }
    except Exception as exc:
        dt = round(time.time() - t0, 2)
        _log(f"{chunk_label} FAILED {pdf_path.name} (p.{start_p}-{end_p}): {exc}")
        return {
            "ok": False,
            "error": str(exc),
            "seconds": dt,
        }


def _resolve_worker_count(
    requested: int,
    num_units: int,
    total_pages: int = 0,
    device: str = "auto",
    total_ram_gb: float | None = None,
    single_gpu: bool | None = None,
    cores: int | None = None,
    cuda_vram_gb: float | None = None,
) -> int:
    if num_units <= 1:
        return 1
    if requested > 0:
        return max(1, min(requested, num_units))
    if total_pages > 0 and total_pages <= 16:
        return 1

    eff_cores = cores if cores is not None else (os.cpu_count() or 4)
    eff_ram = total_ram_gb if total_ram_gb is not None else _get_total_ram_gb()
    eff_single_gpu = single_gpu if single_gpu is not None else _is_single_gpu_device(device)
    eff_vram = cuda_vram_gb if cuda_vram_gb is not None else _get_cuda_vram_gb(device)

    if eff_ram is None:
        ram_cap = 2
    elif eff_ram < 12.0:
        ram_cap = 1
    elif eff_ram <= 20.0:
        ram_cap = 2
    else:
        ram_cap = max(2, int((eff_ram - 2.0) // 4.0))

    vram_cap = 1 if (eff_vram is not None and eff_vram < 6.0) else 4
    cores_cap = max(1, eff_cores // 4)
    device_cap = 2 if eff_single_gpu else min(4, cores_cap)
    auto = min(cores_cap, ram_cap, vram_cap, device_cap)
    return max(1, min(auto, num_units))


def _finalize_chunked_pdf(
    state: dict[str, Any],
    raw_md: str,
    all_pics: list[dict[str, Any] | None],
    all_image_bytes: dict[str, bytes],
    cls_bp_omitted: int,
    final_ocr_used: bool,
    dpi: int,
    image_format: str,
) -> dict[str, Any]:
    """Assemble cross-page chunks, filter boilerplate, write changed files, and return metrics."""
    pdf_path: Path = state["pdf_path"]
    out_md: Path = state["out_md"]
    n_pages: int = state["n_pages"]
    source_sha256: str = state["source_sha256"]
    repeatable_hf: set[str] = state["repeatable_hf"]
    prefix: str = state["prefix"]
    t0: float = state["t0"]
    stats = DiskWriteStats()

    try:
        for item in all_pics:
            if item is not None:
                img_bytes = all_image_bytes.get(item["hash"])
                if img_bytes is not None:
                    item["bytes"] = img_bytes

        bp_section_indices = _find_boilerplate_section_image_indices(raw_md)
        assets_dir = out_md.parent / f"{out_md.stem}_assets"
        pic_links, _, logos_omitted, post_bp_omitted = _materialize_pictures(
            all_pics,
            assets_dir,
            n_pages,
            dpi=dpi,
            image_format=image_format,
            stats=stats,
            boilerplate_section_indices=bp_section_indices,
        )
        total_boilerplate_omitted = cls_bp_omitted + post_bp_omitted

        final_md, metrics = format_llm_markdown(
            raw_md=raw_md,
            pdf_path=pdf_path,
            source_sha256=source_sha256,
            picture_links=pic_links,
            repeatable_hf=repeatable_hf,
            ocr_used=final_ocr_used,
            dpi=dpi,
            image_format=image_format,
            boilerplate_images_omitted=total_boilerplate_omitted,
        )

        _write_bytes_if_changed(out_md, final_md.encode("utf-8"), stats)
        dt = round(time.time() - t0, 2)
        _log(
            f"{prefix}Finished {pdf_path.name} in {dt}s "
            f"({metrics['pages']}p, {metrics['tables']} tbl, {metrics['formulas']} eq, "
            f"{metrics['figures']} fig, {metrics['header_footer_lines_removed']} hf, "
            f"{total_boilerplate_omitted} bp_img, {stats.bytes_written / 1024:.1f} KB written)"
        )
        return {
            "pdf": str(pdf_path),
            "md": str(out_md),
            "ok": True,
            "skipped": False,
            "seconds": dt,
            "ocr_used": final_ocr_used,
            "logos_omitted": logos_omitted,
            "boilerplate_images_omitted": total_boilerplate_omitted,
            "bytes_written": stats.bytes_written,
            "write_ops": stats.write_ops,
            "files_skipped_unchanged": stats.files_skipped_unchanged,
            "images_deduplicated": stats.images_deduplicated,
            **metrics,
        }
    except Exception as exc:
        _log(f"{prefix}FAILED {pdf_path.name}: {exc}")
        return {
            "pdf": str(pdf_path),
            "md": str(out_md),
            "ok": False,
            "skipped": False,
            "error": str(exc),
            "bytes_written": stats.bytes_written,
            "write_ops": stats.write_ops,
        }


def convert_batch(
    pairs: list[tuple[Path, Path]],
    models_dir: Path,
    dpi: int = 250,
    chunk_size: int = 24,
    image_format: str = "png",
    workers: int = 0,
    force: bool = False,
    device: str = "auto",
    batch_size: int = 16,
) -> list[dict[str, Any]]:
    """Convert a batch of (pdf_path, out_md_path) pairs offline."""
    if not pairs:
        return []

    # Fast pre-filter: skip unchanged files before even loading heavy ML models!
    pending_indices: list[int] = []
    ordered_results: list[dict[str, Any] | None] = [None] * len(pairs)
    for idx, (pdf_path, out_md) in enumerate(pairs):
        if not force:
            sha = compute_file_sha256(pdf_path)
            if _check_existing_md_hash(out_md, sha, dpi, image_format):
                ordered_results[idx] = {
                    "pdf": str(pdf_path),
                    "md": str(out_md),
                    "ok": True,
                    "skipped": True,
                    "seconds": 0.0,
                    "bytes_written": 0,
                    "write_ops": 0,
                }
                continue
        pending_indices.append(idx)

    if not pending_indices:
        _log(f"All {len(pairs)} PDF(s) are already up to date (0 bytes written).")
        return [r for r in ordered_results if r is not None]

    # Longest-job-first scheduling by page count (file size tie-breaker)
    pending_items: list[tuple[int, Path, Path, int, int]] = []
    for orig_idx in pending_indices:
        pdf_path, out_md = pairs[orig_idx]
        n_pages = _fast_page_count(pdf_path)
        file_size = pdf_path.stat().st_size if pdf_path.exists() else 0
        pending_items.append((orig_idx, pdf_path, out_md, n_pages, file_size))
    pending_items.sort(key=lambda it: (it[3], it[4]), reverse=True)

    min_parallel_pages = max(int(chunk_size) + 8, 32)
    total_pages = sum(it[3] for it in pending_items)
    total_units = sum(
        len(_plan_balanced_chunks(it[3], chunk_size)) if it[3] >= min_parallel_pages else 1
        for it in pending_items
    )

    cores = os.cpu_count() or 4
    resolved_workers = _resolve_worker_count(
        workers,
        total_units,
        total_pages=total_pages,
        device=device,
        cores=cores,
    )
    _log(
        f"Queued {len(pending_items)} pending PDF(s) "
        f"({total_units} work unit(s), {total_pages}p, "
        f"{len(pairs) - len(pending_items)} skipped unchanged) "
        f"across {resolved_workers} worker(s) (device={device}, batch={batch_size}, chunk={chunk_size})"
    )

    progress = _BatchProgress(total_pages=total_pages, total_pdfs=len(pending_items))

    if resolved_workers <= 1:
        _init_worker(str(models_dir), max(4, cores // 2), device=device, batch_size=batch_size)
        for seq, (orig_idx, pdf_path, out_md, _, _) in enumerate(pending_items, start=1):
            ordered_results[orig_idx] = _convert_single_pdf(
                pdf_path,
                out_md,
                dpi=dpi,
                chunk_size=chunk_size,
                image_format=image_format,
                force=force,
                job_label=f"[{seq}/{len(pending_items)}]",
                progress=progress,
            )
            progress.mark_pdf_done()
        return [r for r in ordered_results if r is not None]

    threads_per_worker = max(2, cores // resolved_workers)
    ctx = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(
        max_workers=resolved_workers,
        mp_context=ctx,
        initializer=_init_worker,
        initargs=(str(models_dir), threads_per_worker, device, batch_size),
    ) as pool:
        future_meta: dict[Any, tuple[str, int, int | None, int]] = {}
        chunk_states: dict[int, dict[str, Any]] = {}
        pending_futures: set[Any] = set()

        for seq, (orig_idx, pdf_path, out_md, n_pages, _) in enumerate(pending_items, start=1):
            prefix = f"[{seq}/{len(pending_items)}] "
            if n_pages >= min_parallel_pages:
                try:
                    source_sha256 = compute_file_sha256(pdf_path)
                    _, needs_ocr = _pdf_page_count_and_needs_ocr(pdf_path)
                    repeatable_hf = detect_repeatable_headers_footers(pdf_path)
                    chunks = _plan_balanced_chunks(n_pages, chunk_size)
                except Exception as exc:
                    _log(f"{prefix}FAILED {pdf_path.name}: {exc}")
                    ordered_results[orig_idx] = {
                        "pdf": str(pdf_path),
                        "md": str(out_md),
                        "ok": False,
                        "skipped": False,
                        "error": str(exc),
                        "bytes_written": 0,
                        "write_ops": 0,
                    }
                    progress.record_pdf_done(pages=n_pages)
                    continue

                _log(
                    f"{prefix}Starting {pdf_path.name} "
                    f"({n_pages}p, {len(chunks)} chunks, ocr={needs_ocr}, hf_sigs={len(repeatable_hf)})"
                )
                chunk_states[orig_idx] = {
                    "pdf_path": pdf_path,
                    "out_md": out_md,
                    "n_pages": n_pages,
                    "source_sha256": source_sha256,
                    "repeatable_hf": repeatable_hf,
                    "chunks": chunks,
                    "ocr_used": needs_ocr,
                    "ocr_retried": False,
                    "prev_attempt": None,
                    "results": {},
                    "prefix": prefix,
                    "t0": time.time(),
                }
                for c_idx, (start_p, end_p) in enumerate(chunks):
                    fut = pool.submit(
                        _convert_pdf_chunk_task,
                        (
                            str(pdf_path),
                            start_p,
                            end_p,
                            needs_ocr,
                            dpi,
                            image_format,
                            f"{prefix}chunk {c_idx + 1}/{len(chunks)}",
                        ),
                    )
                    future_meta[fut] = ("chunk", orig_idx, c_idx, end_p - start_p + 1)
                    pending_futures.add(fut)
            else:
                fut = pool.submit(
                    _convert_single_pdf_task,
                    (str(pdf_path), str(out_md), dpi, chunk_size, image_format, force, f"[{seq}/{len(pending_items)}]"),
                )
                future_meta[fut] = ("whole", orig_idx, None, n_pages)
                pending_futures.add(fut)

        while pending_futures:
            done, _ = wait(pending_futures, return_when=FIRST_COMPLETED)
            for fut in done:
                pending_futures.remove(fut)
                kind, orig_idx, chunk_idx, unit_pages = future_meta.pop(fut)
                if kind == "whole":
                    pdf_path, out_md = pairs[orig_idx]
                    try:
                        ordered_results[orig_idx] = fut.result()
                    except Exception as exc:
                        _log(f"FAILED {pdf_path.name}: {exc}")
                        ordered_results[orig_idx] = {
                            "pdf": str(pdf_path),
                            "md": str(out_md),
                            "ok": False,
                            "skipped": False,
                            "error": str(exc),
                            "bytes_written": 0,
                            "write_ops": 0,
                        }
                    progress.record_pdf_done(pages=unit_pages)
                    continue

                state = chunk_states.get(orig_idx)
                if state is None:
                    continue
                try:
                    res = fut.result()
                except Exception as exc:
                    res = {"ok": False, "error": str(exc)}
                assert chunk_idx is not None
                state["results"][chunk_idx] = res

                n_chunks = len(state["chunks"])
                if len(state["results"]) < n_chunks:
                    progress.record_chunk(unit_pages)
                    continue

                chunk_results = [state["results"][i] for i in range(n_chunks)]
                failed_chunks = [r for r in chunk_results if not r.get("ok")]
                if failed_chunks:
                    err = failed_chunks[0].get("error", "chunk conversion failed")
                    _log(f"{state['prefix']}FAILED {state['pdf_path'].name}: {err}")
                    ordered_results[orig_idx] = {
                        "pdf": str(state["pdf_path"]),
                        "md": str(state["out_md"]),
                        "ok": False,
                        "skipped": False,
                        "error": err,
                        "bytes_written": 0,
                        "write_ops": 0,
                    }
                    chunk_states.pop(orig_idx, None)
                    progress.record_pdf_done(pages=unit_pages)
                    continue

                raw_md = f"\n\n{PAGE_TOKEN}\n\n".join(r["raw_md"] for r in chunk_results)
                all_pics: list[dict[str, Any] | None] = []
                all_image_bytes: dict[str, bytes] = {}
                cls_bp_omitted = 0
                for r in chunk_results:
                    all_pics.extend(r["pics"])
                    all_image_bytes.update(r["image_bytes"])
                    cls_bp_omitted += int(r["cls_bp_omitted"])
                state["results"].clear()

                # Safety-net RapidOCR fallback if native text yielded < 150 chars/page
                if (
                    not state["ocr_used"]
                    and not state["ocr_retried"]
                    and len(raw_md.strip()) / max(1, state["n_pages"]) < 150
                ):
                    _log(
                        f"{state['prefix']}{state['pdf_path'].name}: "
                        "low text density (<150 chars/p), retrying with RapidOCR"
                    )
                    progress.add_extra_pages(state["n_pages"])
                    progress.record_chunk(unit_pages)
                    state["prev_attempt"] = (raw_md, all_pics, all_image_bytes, cls_bp_omitted)
                    state["ocr_retried"] = True
                    for c_idx, (start_p, end_p) in enumerate(state["chunks"]):
                        ocr_fut = pool.submit(
                            _convert_pdf_chunk_task,
                            (
                                str(state["pdf_path"]),
                                start_p,
                                end_p,
                                True,
                                dpi,
                                image_format,
                                f"{state['prefix']}OCR chunk {c_idx + 1}/{n_chunks}",
                            ),
                        )
                        future_meta[ocr_fut] = ("chunk", orig_idx, c_idx, end_p - start_p + 1)
                        pending_futures.add(ocr_fut)
                    continue

                final_ocr_used = bool(state["ocr_used"])
                if state["prev_attempt"] is not None:
                    prev_raw, prev_pics, prev_bytes, prev_bp = state["prev_attempt"]
                    if len(raw_md.strip()) > len(prev_raw.strip()):
                        final_ocr_used = True
                    else:
                        raw_md, all_pics, all_image_bytes, cls_bp_omitted = (
                            prev_raw,
                            prev_pics,
                            prev_bytes,
                            prev_bp,
                        )
                        final_ocr_used = False
                    state["prev_attempt"] = None

                ordered_results[orig_idx] = _finalize_chunked_pdf(
                    state=state,
                    raw_md=raw_md,
                    all_pics=all_pics,
                    all_image_bytes=all_image_bytes,
                    cls_bp_omitted=cls_bp_omitted,
                    final_ocr_used=final_ocr_used,
                    dpi=dpi,
                    image_format=image_format,
                )
                all_image_bytes.clear()
                chunk_states.pop(orig_idx, None)
                progress.record_pdf_done(pages=unit_pages)

    return [r for r in ordered_results if r is not None]
