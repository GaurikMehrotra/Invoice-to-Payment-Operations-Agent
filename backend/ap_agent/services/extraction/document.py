"""Document → normalized pages of lines with word boxes. Real PDF text extraction (pdfplumber) and real OCR
(Tesseract via the OCREngine interface). Every line gets a stable evidence id `p<page>:l<line>`."""

from __future__ import annotations

import io
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Protocol

import pdfplumber
import pypdfium2
from PIL import Image, ImageOps

from ...config import get_settings

MIN_TEXT_CHARS = 25  # below this a PDF page is treated as scanned and OCR'd


@dataclass
class Word:
    text: str
    x0: float
    top: float
    x1: float
    bottom: float
    conf: float = 1.0


@dataclass
class Line:
    idx: int
    text: str
    bbox: tuple[float, float, float, float]
    conf: float = 1.0


@dataclass
class Page:
    page_no: int
    width: float
    height: float
    method: str  # pdf_text | ocr_tesseract | none
    words: list[Word] = field(default_factory=list)
    lines: list[Line] = field(default_factory=list)
    ocr_confidence: float | None = None

    @property
    def text(self) -> str:
        return "\n".join(ln.text for ln in self.lines)


@dataclass
class NormalizedDocument:
    pages: list[Page]
    mime: str

    @property
    def methods(self) -> list[str]:
        return sorted({p.method for p in self.pages})

    @property
    def char_count(self) -> int:
        return sum(len(p.text) for p in self.pages)

    def line(self, ref: str) -> tuple[Page, Line] | None:
        m = re.fullmatch(r"p(\d+):l(\d+)", ref or "")
        if not m:
            return None
        pn, ln = int(m.group(1)), int(m.group(2))
        for p in self.pages:
            if p.page_no == pn and 0 <= ln < len(p.lines):
                return p, p.lines[ln]
        return None

    def tagged_text(self, max_chars: int = 60000) -> str:
        """Line-tagged text for the model: `[p1:l3] Invoice No: 123`."""
        out, n = [], 0
        for p in self.pages:
            out.append(f"--- page {p.page_no} ({p.method}) ---")
            for ln in p.lines:
                s = f"[p{p.page_no}:l{ln.idx}] {ln.text}"
                n += len(s)
                if n > max_chars:
                    out.append("[truncated: document exceeds the configured text budget]")
                    return "\n".join(out)
                out.append(s)
        return "\n".join(out)


class OCREngine(Protocol):
    name: str

    def available(self) -> bool: ...

    def ocr(self, image: Image.Image) -> tuple[list[Word], list[list[int]], float]: ...


class TesseractOCR:
    """Local Tesseract 5 adapter (pytesseract.image_to_data)."""

    name = "ocr_tesseract"

    def __init__(self, cmd: str | None = None):
        import pytesseract

        self._pt = pytesseract
        if cmd:
            pytesseract.pytesseract.tesseract_cmd = cmd

    def available(self) -> bool:
        try:
            self._pt.get_tesseract_version()
            return True
        except Exception:
            return False

    def ocr(self, image: Image.Image) -> tuple[list[Word], list[list[int]], float]:
        img = ImageOps.autocontrast(ImageOps.grayscale(image))
        d = self._pt.image_to_data(img, output_type=self._pt.Output.DICT, config="--psm 4")
        words: list[Word] = []
        groups: dict[tuple, list[int]] = {}
        confs = []
        for i, txt in enumerate(d["text"]):
            t = (txt or "").strip()
            conf = float(d["conf"][i])
            if not t or conf < 0:
                continue
            words.append(Word(t, d["left"][i], d["top"][i], d["left"][i] + d["width"][i], d["top"][i] + d["height"][i],
                              conf / 100.0))
            confs.append(conf / 100.0)
            groups.setdefault((d["block_num"][i], d["par_num"][i], d["line_num"][i]), []).append(len(words) - 1)
        mean = sum(confs) / len(confs) if confs else 0.0
        return words, list(groups.values()), mean


def get_ocr_engine() -> OCREngine | None:
    s = get_settings()
    if s.ocr_engine == "tesseract":
        eng = TesseractOCR(s.tesseract_cmd)
        return eng if eng.available() else None
    return None


def _norm(s: str) -> str:
    return unicodedata.normalize("NFKC", s).replace(" ", " ")


def _lines_from_words(words: list[Word], groups: list[list[int]] | None = None) -> list[Line]:
    if groups is None:  # PDF: group by vertical position
        groups, current, last_top = [], [], None
        order = sorted(range(len(words)), key=lambda i: (round(words[i].top / 3), words[i].x0))
        for i in order:
            w = words[i]
            if last_top is not None and abs(w.top - last_top) > 3:
                groups.append(current)
                current = []
            current.append(i)
            last_top = w.top if last_top is None or abs(w.top - last_top) > 3 else last_top
        if current:
            groups.append(current)
    lines = []
    for g in sorted(groups, key=lambda g: (min(words[i].top for i in g), min(words[i].x0 for i in g))):
        ws = sorted((words[i] for i in g), key=lambda w: w.x0)
        parts, prev = [], None
        for w in ws:
            if prev is not None and w.x0 - prev.x1 > 12:
                parts.append("  ")  # keep column gaps visible
            elif prev is not None:
                parts.append(" ")
            parts.append(w.text)
            prev = w
        text = _norm("".join(parts)).strip()
        if not text:
            continue
        lines.append(Line(len(lines), text, (min(w.x0 for w in ws), min(w.top for w in ws), max(w.x1 for w in ws),
                                             max(w.bottom for w in ws)), sum(w.conf for w in ws) / len(ws)))
    return lines


def _ocr_page(engine: OCREngine | None, image: Image.Image, page_no: int) -> Page:
    if engine is None:
        return Page(page_no, image.width, image.height, "none")
    words, groups, mean = engine.ocr(image)
    page = Page(page_no, image.width, image.height, engine.name, words, [], mean)
    page.lines = _lines_from_words(words, groups)
    return page


def normalize_document(data: bytes, mime: str) -> NormalizedDocument:
    s = get_settings()
    engine = get_ocr_engine()
    pages: list[Page] = []
    if mime == "application/pdf":
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for i, p in enumerate(pdf.pages, start=1):
                raw = p.extract_words(keep_blank_chars=False, x_tolerance=1.5, y_tolerance=3) or []
                words = [Word(_norm(w["text"]), w["x0"], w["top"], w["x1"], w["bottom"]) for w in raw]
                if sum(len(w.text) for w in words) >= MIN_TEXT_CHARS:
                    page = Page(i, float(p.width), float(p.height), "pdf_text", words)
                    page.lines = _lines_from_words(words)
                    pages.append(page)
                else:  # scanned page: render and OCR; boxes are in rendered pixels at ocr_dpi
                    pdfdoc = pypdfium2.PdfDocument(data)
                    img = pdfdoc[i - 1].render(scale=s.ocr_dpi / 72).to_pil()
                    pages.append(_ocr_page(engine, img, i))
    else:
        img = Image.open(io.BytesIO(data))
        n = getattr(img, "n_frames", 1)
        for i in range(n):
            img.seek(i)
            pages.append(_ocr_page(engine, img.convert("RGB"), i + 1))
    return NormalizedDocument(pages, mime)


def render_page_png(data: bytes, mime: str, page_no: int, scale: float = 1.5) -> tuple[bytes, float, float]:
    """Render one page for the document viewer. Returns (png, page_width_units, page_height_units)."""
    if mime == "application/pdf":
        pdf = pypdfium2.PdfDocument(data)
        page = pdf[page_no - 1]
        w, h = page.get_size()
        img = page.render(scale=scale).to_pil()
    else:
        img = Image.open(io.BytesIO(data))
        img.seek(page_no - 1)
        img = img.convert("RGB")
        w, h = img.width, img.height
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue(), float(w), float(h)
