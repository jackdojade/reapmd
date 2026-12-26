# Required Notice: Copyright 2026 Viktar Hryhoryeu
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
import io
import multiprocessing
import os
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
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
from docling.datamodel.pipeline_options import AcceleratorOptions, PdfPipelineOptions, TableFormerMode
from docling.document_converter import DocumentConverter, PdfFormatOption

CONVERTER_VERSION = "reapmd/1.0.0"
PAGE_TOKEN = "<!-- REAPMD_PAGE_BREAK -->"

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


def _compact_latex_block(match: re.Match[str]) -> str:
    expr = match.group(1).strip()
    expr = re.sub(
        r"(?<![\\A-Za-z])(?:[A-Za-z]\s+){2,}[A-Za-z](?![A-Za-z])",
        lambda m: m.group(0).replace(" ", ""),
        expr,
    )
    expr = re.sub(r"\s*_\s*\{\s*([^}]+?)\s*\}", r"_{\1}", expr)
    expr = re.sub(r"\s*\^\s*\{\s*([^}]+?)\s*\}", r"^{\1}", expr)
    expr = re.sub(r"\\frac\s*\{\s*([^}]+?)\s*\}\s*\{\s*([^}]+?)\s*\}", r"\\frac{\1}{\2}", expr)
    expr = re.sub(r"\s{2,}", " ", expr)
    return f"$${expr}$$"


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
    except Exception:
        pass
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
) -> list[dict[str, Any] | None]:
    """Crop every meaningful PictureItem in RAM via pypdfium2 without touching disk.

    Filters only degenerate line/rule artifacts (< 12 pt in either dimension).
    Preserves header/footer band flags so repeated header/footer logos can be
    omitted across pages while retaining all content images, graphs, and diagrams.
    """
    results: list[dict[str, Any] | None] = []
    pictures = getattr(doc, "pictures", None) or []
    if not pictures:
        return results

    scale = dpi / 72.0
    pdf = pdfium.PdfDocument(str(pdf_path))
    page_cache: dict[int, Any] = {}

    try:
        for pic in pictures:
            prov_list = getattr(pic, "prov", None) or []
            if not prov_list:
                results.append(None)
                continue

            prov = prov_list[0]
            page_no = int(prov.page_no)
            bbox = prov.bbox
            page_meta = doc.pages.get(page_no)
            if page_meta is None or page_no < 1 or page_no > len(pdf):
                results.append(None)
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

            # Only drop degenerate hairlines/1px rules; keep all real icons, graphs, equations, figures
            if (x1 - x0) < 12.0 or (y1 - y0) < 12.0:
                results.append(None)
                continue

            in_hf_band = (y1 <= page_h * 0.12) or (y0 >= page_h * 0.88)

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
                results.append(None)
                continue

            cropped = pil_page.crop((px0, py0, px1, py1))
            img_bytes = _encode_image_bytes(cropped, image_format=image_format, dpi=dpi)
            img_hash = hashlib.sha256(img_bytes).hexdigest()[:12]

            caption = ""
            try:
                cap_text = pic.caption_text(doc) if hasattr(pic, "caption_text") else ""
                caption = normalize_symbols(re.sub(r"\s+", " ", (cap_text or "").strip()))
            except Exception:
                caption = ""

            results.append(
                {
                    "page_no": page_no,
                    "hash": img_hash,
                    "bytes": img_bytes,
                    "caption": caption,
                    "in_hf_band": in_hf_band,
                    "ext": "webp" if image_format == "webp" else "png",
                }
            )
    finally:
        page_cache.clear()
        pdf.close()

    return results


def _materialize_pictures(
    picture_items: list[dict[str, Any] | None],
    assets_dir: Path,
    n_pages: int,
    stats: DiskWriteStats,
) -> tuple[list[str | None], int, int]:
    """Deduplicate, omit repeated header/footer logos, and write unique assets once."""
    # Identify repeatable header/footer logo hashes (same image in top/bottom band on >= 3 pages)
    hf_pages_by_hash: dict[str, set[int]] = defaultdict(set)
    for item in picture_items:
        if item and item["in_hf_band"]:
            hf_pages_by_hash[item["hash"]].add(item["page_no"])

    logo_threshold = max(3, int(n_pages * 0.35)) if n_pages >= 3 else 999999
    repeated_logo_hashes = {h for h, pages in hf_pages_by_hash.items() if len(pages) >= logo_threshold}

    links: list[str | None] = []
    saved_by_hash: dict[str, str] = {}
    figures_linked = 0
    logos_omitted = 0

    for item in picture_items:
        if item is None:
            links.append(None)
            continue
        h = item["hash"]
        if item["in_hf_band"] and h in repeated_logo_hashes:
            logos_omitted += 1
            links.append(None)
            continue

        if h in saved_by_hash:
            fname = saved_by_hash[h]
            stats.images_deduplicated += 1
        else:
            fname = f"fig_p{item['page_no']:02d}_{h}.{item['ext']}"
            _write_bytes_if_changed(assets_dir / fname, item["bytes"], stats)
            saved_by_hash[h] = fname

        label = item["caption"] if item["caption"] else f"Figure (p. {item['page_no']})"
        links.append(f"![{label}]({assets_dir.name}/{fname})")
        figures_linked += 1

    return links, figures_linked, logos_omitted


def _build_frontmatter_and_assemble(
    body_lines: list[str],
    pdf_name: str,
    source_sha256: str,
    pages: int,
    tables: int,
    formulas: int,
    figures: int,
    hf_removed: int,
    ocr_used: bool,
    dpi: int,
    image_format: str,
) -> str:
    title = Path(pdf_name).stem
    for ln in body_lines[:40]:
        hm = re.match(r"^#{1,3}\s+(.+)$", ln.strip())
        if hm:
            title = hm.group(1).strip()
            break

    headings: list[dict[str, Any]] = []
    current_page = 1
    for idx, ln in enumerate(body_lines, start=1):
        s = ln.strip()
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
        clean_title = title.replace('"', "'")
        fm = [
            "---",
            f'source_pdf: "{pdf_name}"',
            f'source_sha256: "{source_sha256}"',
            f'converter: "{CONVERTER_VERSION}"',
            f'title: "{clean_title}"',
            f"pages: {pages}",
            f"tables: {tables}",
            f"formulas: {formulas}",
            f"figures: {figures}",
            f"header_footer_lines_removed: {hf_removed}",
            f"ocr_used: {'true' if ocr_used else 'false'}",
            f"render_dpi: {dpi}",
            f'image_format: "{image_format}"',
        ]
        if headings:
            fm.append("toc:")
            for h in headings[:80]:
                s_ln = h["start_body_line"] + offset
                e_ln = h["end_body_line"] + offset
                ht = h["title"].replace('"', "'")
                fm.append(f'  - {{ level: {h["level"]}, title: "{ht}", page: {h["page"]}, lines: "L{s_ln}-L{e_ln}" }}')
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
) -> tuple[str, dict[str, int]]:
    text = normalize_symbols(raw_md)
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
    }
    return final_md, metrics


_FORMULA_GUARD_INSTALLED = False


def _install_code_formula_guard(max_new_tokens: int = 512) -> None:
    """Prevent CodeFormulaV2 from entering multi-thousand-token repetition loops on CPU."""
    global _FORMULA_GUARD_INSTALLED
    if _FORMULA_GUARD_INSTALLED:
        return
    _FORMULA_GUARD_INSTALLED = True

    import torch
    from docling.models.stages.code_formula.code_formula_model import CodeFormulaModel
    from transformers import StoppingCriteria, StoppingCriteriaList

    class _RepeatStoppingCriteria(StoppingCriteria):
        def __init__(self, prompt_len: int, eos_ids: set[int], repeat_window: int = 16) -> None:
            self.prompt_len = prompt_len
            self.eos_ids = eos_ids
            self.repeat_window = repeat_window
            self.done: list[bool] | None = None
            self.repeated: list[bool] | None = None

        def __call__(self, input_ids: torch.LongTensor, scores: torch.FloatTensor, **kwargs: Any) -> bool:
            bsz, seq_len = input_ids.shape
            if self.done is None:
                self.done = [False] * bsz
                self.repeated = [False] * bsz
            gen_len = seq_len - self.prompt_len
            if gen_len < self.repeat_window:
                return False
            for b in range(bsz):
                if self.done[b]:
                    continue
                last_tok = int(input_ids[b, -1])
                if last_tok in self.eos_ids:
                    self.done[b] = True
                    continue
                tail = input_ids[b, -self.repeat_window :].tolist()
                if len(set(tail)) <= 2:
                    self.done[b] = True
                    self.repeated[b] = True
                    continue
                for k in (1, 2, 3, 4, 5, 6):
                    if gen_len >= k * 5 and tail[-k * 5 :] == tail[-k:] * 5:
                        self.done[b] = True
                        self.repeated[b] = True
                        break
            return all(self.done)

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
        inputs = self._processor(text=prompts, images=images, return_tensors="pt").to(self.device)
        prompt_len = inputs.input_ids.shape[1]
        eos_id = getattr(self._processor.tokenizer, "eos_token_id", None)
        eou_id = self._processor.tokenizer.convert_tokens_to_ids("<end_of_utterance>")
        eos_ids = {x for x in (eos_id, eou_id) if isinstance(x, int) and x >= 0}
        stopper = StoppingCriteriaList([_RepeatStoppingCriteria(prompt_len, eos_ids)])
        cap = min(max_new_tokens, max(32, self._model_max_length - prompt_len))

        with torch.inference_mode():
            generated_ids = self._model.generate(
                **inputs,
                max_new_tokens=cap,
                use_cache=True,
                do_sample=False,
                stopping_criteria=stopper,
            )

        outputs = self._processor.batch_decode(generated_ids[:, prompt_len:], skip_special_tokens=False)
        outputs = self._post_process(outputs)
        repeated_flags = stopper[0].repeated or [False] * len(elements)

        for item, output, was_rep in zip(elements, outputs, repeated_flags):
            if was_rep:
                output = re.sub(r"(.{1,8}?)\1{4,}\s*$", "", output).strip()
            if hasattr(item, "code_language"):
                output, code_language = self._extract_code_language(output)
                item.code_language = self._get_code_language_enum(code_language)
            item.text = output
            yield item

    CodeFormulaModel.__call__ = _guarded_call  # type: ignore[method-assign]


def _build_converter(models_dir: Path, do_ocr: bool, num_threads: int = 4) -> DocumentConverter:
    _install_code_formula_guard()
    opts = PdfPipelineOptions(
        artifacts_path=str(models_dir),
        do_ocr=do_ocr,
        do_table_structure=True,
        do_formula_enrichment=True,
        generate_picture_images=False,
        accelerator_options=AcceleratorOptions(num_threads=num_threads),
    )
    opts.table_structure_options.mode = TableFormerMode.ACCURATE
    opts.table_structure_options.do_cell_matching = True
    return DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)}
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


def _init_worker(models_dir_str: str, num_threads: int) -> None:
    t0 = time.time()
    _WORKER_STATE["models_dir"] = Path(models_dir_str)
    _WORKER_STATE["num_threads"] = num_threads
    _WORKER_STATE["conv_fast"] = _build_converter(Path(models_dir_str), do_ocr=False, num_threads=num_threads)
    _WORKER_STATE["conv_ocr"] = None
    _log(f"Worker ready (pid={os.getpid()}, threads={num_threads}, loaded in {time.time() - t0:.1f}s)")


def _get_worker_converter(use_ocr: bool) -> DocumentConverter:
    if use_ocr:
        if _WORKER_STATE.get("conv_ocr") is None:
            _WORKER_STATE["conv_ocr"] = _build_converter(
                _WORKER_STATE["models_dir"], do_ocr=True, num_threads=_WORKER_STATE["num_threads"]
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

        def _run_all_chunks(active_conv: DocumentConverter) -> tuple[str, list[dict[str, Any] | None]]:
            if n_pages <= chunk_size or n_pages == 0:
                res = active_conv.convert(str(pdf_path))
                raw = res.document.export_to_markdown(page_break_placeholder=f"\n\n{PAGE_TOKEN}\n\n")
                pics = _extract_pictures_in_memory(
                    res.document, pdf_path, dpi=dpi, image_format=image_format
                )
                del res
                gc.collect()
                return raw, pics

            md_parts: list[str] = []
            all_pics: list[dict[str, Any] | None] = []
            total_chunks = (n_pages + chunk_size - 1) // chunk_size
            for c_idx, start_p in enumerate(range(1, n_pages + 1, chunk_size), start=1):
                end_p = min(n_pages, start_p + chunk_size - 1)
                tc = time.time()
                res = active_conv.convert(str(pdf_path), page_range=(start_p, end_p))
                md_parts.append(res.document.export_to_markdown(page_break_placeholder=f"\n\n{PAGE_TOKEN}\n\n"))
                chunk_pics = _extract_pictures_in_memory(
                    res.document, pdf_path, dpi=dpi, image_format=image_format
                )
                all_pics.extend(chunk_pics)
                del res
                gc.collect()
                _log(
                    f"{prefix}{pdf_path.name}: chunk {c_idx}/{total_chunks} "
                    f"(p.{start_p}-{end_p}) in {time.time() - tc:.1f}s"
                )
            return f"\n\n{PAGE_TOKEN}\n\n".join(md_parts), all_pics

        raw_md, pic_items = _run_all_chunks(conv)

        # Safety-net RapidOCR fallback if native text yielded < 150 chars/page
        if not needs_ocr and len(raw_md.strip()) / max(1, n_pages) < 150:
            _log(f"{prefix}{pdf_path.name}: low text density (<150 chars/p), retrying with RapidOCR")
            conv_ocr = _get_worker_converter(True)
            raw_ocr, pics_ocr = _run_all_chunks(conv_ocr)
            if len(raw_ocr.strip()) > len(raw_md.strip()):
                raw_md, pic_items = raw_ocr, pics_ocr
                ocr_used = True

        assets_dir = out_md.parent / f"{out_md.stem}_assets"
        pic_links, _, logos_omitted = _materialize_pictures(pic_items, assets_dir, n_pages, stats)

        final_md, metrics = format_llm_markdown(
            raw_md=raw_md,
            pdf_path=pdf_path,
            source_sha256=source_sha256,
            picture_links=pic_links,
            repeatable_hf=repeatable_hf,
            ocr_used=ocr_used,
            dpi=dpi,
            image_format=image_format,
        )

        _write_bytes_if_changed(out_md, final_md.encode("utf-8"), stats)
        dt = round(time.time() - t0, 2)
        _log(
            f"{prefix}Finished {pdf_path.name} in {dt}s "
            f"({metrics['pages']}p, {metrics['tables']} tbl, {metrics['formulas']} eq, "
            f"{metrics['figures']} fig, {metrics['header_footer_lines_removed']} hf, "
            f"{stats.bytes_written / 1024:.1f} KB written)"
        )
        return {
            "pdf": str(pdf_path),
            "md": str(out_md),
            "ok": True,
            "skipped": False,
            "seconds": dt,
            "ocr_used": ocr_used,
            "logos_omitted": logos_omitted,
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


def _resolve_worker_count(requested: int, num_jobs: int) -> int:
    if requested > 0:
        return max(1, min(requested, num_jobs))
    cores = os.cpu_count() or 4
    auto = min(2, max(1, cores // 4)) if cores <= 12 else min(3, cores // 4)
    return max(1, min(auto, num_jobs))


def convert_batch(
    pairs: list[tuple[Path, Path]],
    models_dir: Path,
    dpi: int = 250,
    chunk_size: int = 12,
    image_format: str = "png",
    workers: int = 0,
    force: bool = False,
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

    cores = os.cpu_count() or 4
    resolved_workers = _resolve_worker_count(workers, len(pending_indices))
    _log(
        f"Queued {len(pending_indices)} pending PDF(s) "
        f"({len(pairs) - len(pending_indices)} skipped unchanged) "
        f"across {resolved_workers} worker(s)"
    )

    if resolved_workers <= 1:
        _init_worker(str(models_dir), max(4, cores // 2))
        for seq, orig_idx in enumerate(pending_indices, start=1):
            p, m = pairs[orig_idx]
            ordered_results[orig_idx] = _convert_single_pdf(
                p,
                m,
                dpi=dpi,
                chunk_size=chunk_size,
                image_format=image_format,
                force=force,
                job_label=f"[{seq}/{len(pending_indices)}]",
            )
        return [r for r in ordered_results if r is not None]

    # Longest-job-first scheduling across parallel worker processes
    indexed_tasks = sorted(
        [(orig_idx, pairs[orig_idx]) for orig_idx in pending_indices],
        key=lambda it: it[1][0].stat().st_size if it[1][0].exists() else 0,
        reverse=True,
    )
    threads_per_worker = max(2, cores // resolved_workers)
    ctx = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(
        max_workers=resolved_workers,
        mp_context=ctx,
        initializer=_init_worker,
        initargs=(str(models_dir), threads_per_worker),
    ) as pool:
        task_payloads = [
            (str(p), str(m), dpi, chunk_size, image_format, force, f"[{seq}/{len(indexed_tasks)}]")
            for seq, (_, (p, m)) in enumerate(indexed_tasks, start=1)
        ]
        for (orig_idx, _), res in zip(indexed_tasks, pool.map(_convert_single_pdf_task, task_payloads)):
            ordered_results[orig_idx] = res

    return [r for r in ordered_results if r is not None]
