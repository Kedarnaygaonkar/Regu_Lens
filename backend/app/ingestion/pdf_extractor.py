"""
PDF & Image Poster Extractor for ReguLens.
Uses PyMuPDF (fitz) as primary parser, pdfplumber as secondary table/text fallback,
and Tesseract OCR (pytesseract + Pillow) as OCR fallback for scanned / image-heavy
RBI brochures, booklets, and posters.
"""
from __future__ import annotations

import io
import logging
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
PDF_EXTENSIONS = {".pdf"}

_WINDOWS_TESSERACT_PATHS = [
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
]


@dataclass
class PageContent:
    page_num: int  # 1-indexed
    text: str
    tables: List[Dict[str, Any]] = field(default_factory=list)
    images: List[Dict[str, Any]] = field(default_factory=list)
    width: float = 0.0
    height: float = 0.0
    is_scanned: bool = False  # True if text is very sparse (may need OCR)
    used_ocr: bool = False


@dataclass
class ExtractedDocument:
    filename: str
    total_pages: int
    metadata: Dict[str, Any]
    pages: List[PageContent]
    full_text: str
    extraction_method: str  # "pymupdf" | "pdfplumber" | "ocr" | "pymupdf+ocr" | "text"
    ocr_pages: List[int] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not self.full_text.strip()


def _clean_page_text(text: str) -> str:
    """Clean page text extracted from PDF or OCR."""
    text = re.sub(r"\x00", "", text)
    text = re.sub(r"-\n(\w)", r"\1", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _configure_tesseract() -> Optional[str]:
    """Locate and configure pytesseract binary path."""
    try:
        import pytesseract
    except ImportError:
        return None

    env_cmd = os.getenv("TESSERACT_CMD", "").strip()
    if not env_cmd:
        try:
            from app.config import get_settings
            env_cmd = get_settings().tesseract_cmd.strip()
        except Exception:
            pass

    if env_cmd and os.path.exists(env_cmd):
        pytesseract.pytesseract.tesseract_cmd = env_cmd
        return env_cmd

    on_path = shutil.which("tesseract")
    if on_path:
        pytesseract.pytesseract.tesseract_cmd = on_path
        return on_path

    for win_path in _WINDOWS_TESSERACT_PATHS:
        if os.path.exists(win_path):
            pytesseract.pytesseract.tesseract_cmd = win_path
            return win_path

    return None


def _ocr_pil_image(img, lang: str = "eng") -> str:
    """Run Tesseract OCR on a PIL Image."""
    cmd = _configure_tesseract()
    if not cmd:
        logger.warning("Tesseract binary not found; skipping OCR fallback.")
        return ""
    import pytesseract

    try:
        gray = img.convert("L")
        text = pytesseract.image_to_string(gray, lang=lang, config="--psm 6")
        return _clean_page_text(text)
    except Exception as exc:
        logger.warning(f"OCR failed: {exc}")
        return ""


def _ocr_pdf_page(page, dpi: int = 220) -> str:
    """Render a PyMuPDF page to an image and run Tesseract OCR."""
    try:
        from PIL import Image
    except ImportError:
        logger.warning("Pillow not installed; cannot OCR PDF page.")
        return ""

    try:
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        img = Image.open(io.BytesIO(pix.tobytes("png")))
        return _ocr_pil_image(img)
    except Exception as exc:
        logger.warning(f"Failed rendering PDF page for OCR: {exc}")
        return ""


def _extract_with_pymupdf(pdf_path: str, enable_ocr: bool = True) -> ExtractedDocument:
    """Primary extraction using PyMuPDF with automatic per-page OCR fallback."""
    import pymupdf as fitz  # PyMuPDF

    doc = fitz.open(pdf_path)
    filename = Path(pdf_path).name

    meta = doc.metadata or {}
    metadata = {
        "title": meta.get("title", ""),
        "author": meta.get("author", ""),
        "subject": meta.get("subject", ""),
        "creator": meta.get("creator", ""),
        "producer": meta.get("producer", ""),
        "creation_date": meta.get("creationDate", ""),
        "mod_date": meta.get("modDate", ""),
        "page_count": doc.page_count,
    }

    pages: List[PageContent] = []
    full_text_parts: List[str] = []
    ocr_pages: List[int] = []

    for page_idx in range(doc.page_count):
        page = doc[page_idx]
        page_num = page_idx + 1

        text = _clean_page_text(page.get_text("text"))
        words = page.get_text("words")
        is_scanned = len(words) < 15 and len(text) < 120
        used_ocr = False

        # OCR fallback for scanned / image-heavy brochure or poster pages
        if is_scanned and enable_ocr:
            ocr_text = _ocr_pdf_page(page)
            if len(ocr_text) > len(text):
                text = ocr_text
                used_ocr = True
                ocr_pages.append(page_num)
                logger.info(f"OCR extracted {len(text)} chars on page {page_num} of {filename}")

        # Extract tables using PyMuPDF's table finder (only on text pages or when supported)
        tables = []
        if not is_scanned:
            try:
                tab_finder = page.find_tables()
                for tab in tab_finder.tables:
                    extracted = tab.extract()
                    if extracted:
                        tables.append({
                            "bbox": list(tab.bbox),
                            "rows": extracted,
                            "page": page_num,
                        })
            except Exception as e:
                logger.debug(f"Table extraction failed on page {page_num}: {e}")

        rect = page.rect
        pc = PageContent(
            page_num=page_num,
            text=text,
            tables=tables,
            width=rect.width,
            height=rect.height,
            is_scanned=is_scanned,
            used_ocr=used_ocr,
        )
        pages.append(pc)

        if text:
            full_text_parts.append(f"[PAGE {page_num}]\n{text}")

    doc.close()

    if ocr_pages and len(ocr_pages) == len(pages):
        method = "ocr"
    elif ocr_pages:
        method = "pymupdf+ocr"
    else:
        method = "pymupdf"

    return ExtractedDocument(
        filename=filename,
        total_pages=len(pages),
        metadata=metadata,
        pages=pages,
        full_text="\n\n".join(full_text_parts),
        extraction_method=method,
        ocr_pages=ocr_pages,
    )


def _extract_with_pdfplumber(pdf_path: str) -> ExtractedDocument:
    """Fallback extraction using pdfplumber (better for complex tables)."""
    import pdfplumber

    filename = Path(pdf_path).name
    pages: List[PageContent] = []
    full_text_parts: List[str] = []

    with pdfplumber.open(pdf_path) as pdf:
        metadata = dict(pdf.metadata or {})

        for page_idx, page in enumerate(pdf.pages):
            page_num = page_idx + 1
            text = _clean_page_text(page.extract_text() or "")

            tables = []
            for tab in page.extract_tables() or []:
                if tab:
                    tables.append({
                        "rows": tab,
                        "page": page_num,
                    })

            is_scanned = len(text) < 100
            pc = PageContent(
                page_num=page_num,
                text=text,
                tables=tables,
                is_scanned=is_scanned,
            )
            pages.append(pc)
            if text:
                full_text_parts.append(f"[PAGE {page_num}]\n{text}")

    return ExtractedDocument(
        filename=filename,
        total_pages=len(pages),
        metadata=metadata,
        pages=pages,
        full_text="\n\n".join(full_text_parts),
        extraction_method="pdfplumber",
    )


def extract_image_file(image_path: str) -> ExtractedDocument:
    """Extract text from a poster / infographic image using Tesseract OCR."""
    from PIL import Image

    path = Path(image_path)
    if not path.exists():
        raise FileNotFoundError(f"Image not found: {image_path}")

    with Image.open(image_path) as img:
        width, height = img.size
        text = _ocr_pil_image(img)

    pc = PageContent(
        page_num=1,
        text=text,
        width=float(width),
        height=float(height),
        is_scanned=True,
        used_ocr=bool(text),
    )
    return ExtractedDocument(
        filename=path.name,
        total_pages=1,
        metadata={"title": path.stem.replace("_", " "), "format": path.suffix.lower()},
        pages=[pc],
        full_text=f"[PAGE 1]\n{text}" if text else "",
        extraction_method="ocr",
        ocr_pages=[1] if text else [],
    )


def extract_pdf(pdf_path: str, enable_ocr: bool = True) -> ExtractedDocument:
    """
    Extract content from a PDF file.
    Tries PyMuPDF (+ automatic OCR fallback on scanned pages) first;
    falls back to pdfplumber if extraction fails or yields empty text.
    """
    path = Path(pdf_path)
    if not path.exists():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")

    logger.info(f"Extracting PDF: {path.name}")

    try:
        result = _extract_with_pymupdf(pdf_path, enable_ocr=enable_ocr)
        if not result.is_empty:
            logger.info(
                f"Extraction ({result.extraction_method}): {result.total_pages} pages, "
                f"{len(result.full_text)} chars, ocr_pages={result.ocr_pages}"
            )
            return result
        logger.warning("PyMuPDF (+OCR) returned empty text, falling back to pdfplumber")
    except Exception as e:
        logger.warning(f"PyMuPDF failed: {e}, falling back to pdfplumber")

    try:
        result = _extract_with_pdfplumber(pdf_path)
        logger.info(
            f"pdfplumber extraction: {result.total_pages} pages, "
            f"{len(result.full_text)} chars"
        )
        return result
    except Exception as e:
        logger.error(f"pdfplumber also failed: {e}")
        raise RuntimeError(f"Failed to extract PDF {pdf_path}: {e}") from e


def extract_document(file_path: str, enable_ocr: bool = True) -> ExtractedDocument:
    """Unified extractor supporting PDFs, poster images, and plain text."""
    path = Path(file_path)
    ext = path.suffix.lower()
    if ext in PDF_EXTENSIONS:
        return extract_pdf(file_path, enable_ocr=enable_ocr)
    if ext in IMAGE_EXTENSIONS:
        return extract_image_file(file_path)
    if ext in {".txt", ".md"}:
        text = _clean_page_text(path.read_text(encoding="utf-8", errors="ignore"))
        return ExtractedDocument(
            filename=path.name,
            total_pages=1,
            metadata={"title": path.stem.replace("_", " ")},
            pages=[PageContent(page_num=1, text=text)],
            full_text=f"[PAGE 1]\n{text}" if text else "",
            extraction_method="text",
        )
    raise ValueError(f"Unsupported file extension: {ext}. Supported: PDF, PNG, JPG, JPEG, WEBP, TIF, TXT.")
