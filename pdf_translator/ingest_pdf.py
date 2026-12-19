"""Ingest a PDF with PyMuPDF into the Document model (fallback path when
no LaTeX source is available). Equations/figures are approximate here."""

from __future__ import annotations

import re
import statistics
from pathlib import Path

from .models import Block, Document, Figure, Section

try:  # PyMuPDF >= 1.24 renamed fitz -> pymupdf
    import pymupdf as fitz
except ImportError:  # pragma: no cover
    import fitz  # type: ignore[no-redef]

_HEADING_RE = re.compile(r"^(\d+(?:\.\d+)*\.?)\s+\S")
_NUMBER_RE = re.compile(r"^\d+(\.\d+)*")


def _block_text(block: dict) -> tuple[str, float, float]:
    """Return (merged text, max font size, char-weighted median size)."""
    lines: list[str] = []
    sizes: list[float] = []
    for line in block["lines"]:
        parts: list[str] = []
        for span in line["spans"]:
            parts.append(span["text"])
            sizes.extend([span["size"]] * max(1, len(span["text"])))
        text = "".join(parts).strip()
        if text:
            lines.append(text)
    merged = ""
    for line in lines:
        if merged.endswith("-"):
            merged = merged[:-1] + line
        elif merged:
            merged += " " + line
        else:
            merged = line
    max_size = max(sizes) if sizes else 0.0
    median = statistics.median(sizes) if sizes else 0.0
    return merged.strip(), max_size, median


def ingest_pdf(
    pdf_path: str | Path,
    assets_dir: str | Path | None = None,
    max_pages: int | None = None,
) -> Document:
    path = Path(pdf_path)
    if assets_dir is not None:
        Path(assets_dir).mkdir(parents=True, exist_ok=True)
    doc = fitz.open(path)
    meta = doc.metadata or {}
    document = Document(
        title=meta.get("title") or "",
        authors=meta.get("author") or "",
    )

    # Collect running header/footer texts (repeated on >=3 pages).
    header_counts: dict[str, int] = {}
    page_count = min(doc.page_count, max_pages or doc.page_count)
    raw_pages: list[dict] = []
    for pno in range(page_count):
        page = doc[pno]
        info = page.get_text("dict")
        raw_pages.append(info)
        seen_on_page: set[str] = set()
        for block in info["blocks"]:
            x0, y0, _x1, y1 = block["bbox"]
            if y0 < 60 or y1 > page.rect.height - 60:
                if block["type"] == 0:
                    text, _mx, _med = _block_text(block)
                    norm = re.sub(r"\d+", "#", text).strip()
                    if norm and norm not in seen_on_page:
                        header_counts[norm] = header_counts.get(norm, 0) + 1
                        seen_on_page.add(norm)
    headers = {t for t, c in header_counts.items() if c >= 3}

    body_sizes: list[float] = []
    parsed_pages: list[tuple] = []
    for pno, info in enumerate(raw_pages):
        page = doc[pno]
        width = page.rect.width
        items = []
        for block in info["blocks"]:
            x0, y0, x1, y1 = block["bbox"]
            wide = (x1 - x0) > 0.55 * width
            column = 0 if wide else (0 if (x0 + x1) / 2 < width / 2 else 1)
            sort_key = (0 if wide else 1 + column, y0, x0)
            if block["type"] == 1:  # image
                items.append((sort_key, "image", block))
                continue
            text, max_size, median = _block_text(block)
            if not text:
                continue
            body_sizes.append(median)
            items.append((sort_key, "text", (text, max_size)))
        items.sort(key=lambda t: t[0])
        parsed_pages.append((pno, items))

    doc_body = statistics.median(body_sizes) if body_sizes else 10.0

    current = Section(title="", level=1)
    document.sections.append(current)
    seen_xrefs: set[int] = set()

    for pno, items in parsed_pages:
        for _key, kind, payload in items:
            if kind == "image":
                if assets_dir is None:
                    continue
                block = payload
                xref = block.get("xref", 0)
                img_w, img_h = block.get("width", 0), block.get("height", 0)
                if xref in seen_xrefs or img_w < 48 or img_h < 48:
                    continue
                seen_xrefs.add(xref)
                try:
                    pix = fitz.Pixmap(doc, xref)
                except Exception:
                    continue
                if pix.n > 4:
                    pix = fitz.Pixmap(fitz.csRGB, pix)
                name = f"page{pno + 1}_xref{xref}.png"
                pix.save(str(Path(assets_dir) / name))
                current.blocks.append(
                    Block(kind="figure", figure=Figure(path=f"assets/{name}"))
                )
                continue
            text, max_size = payload
            norm = re.sub(r"\d+", "#", text).strip()
            if norm in headers and pno != 0:
                continue
            if document.title and text.strip() == document.title.strip():
                continue
            if (
                pno == 0
                and not document.abstract
                and text.lower().startswith("abstract")
            ):
                document.abstract = text[len("abstract"):].strip(" :")
                continue
            is_heading = max_size >= doc_body + 1.5 and (
                _HEADING_RE.match(text) or max_size >= doc_body + 3
            )
            if is_heading:
                level = 2 if _NUMBER_RE.match(text) and text.count(".") >= 1 and _NUMBER_RE.match(text).group(0).count(".") >= 1 else 1
                title = _NUMBER_RE.sub("", text).strip(" .") or text
                current = Section(title=title, level=level)
                document.sections.append(current)
                continue
            current.blocks.append(Block(kind="paragraph", text=text))
    if not document.sections or (
        len(document.sections) == 1 and not document.sections[0].blocks
    ):
        document.sections = [current]
    return document
