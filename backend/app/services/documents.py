"""Turning an untrusted upload into page images, without trusting its name or declared type."""

import io
import re
from dataclasses import dataclass, field

import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from PIL import Image, ImageOps, UnidentifiedImageError
from pypdf import PdfReader

Image.MAX_IMAGE_PIXELS = 60_000_000
OCR_LONG_SIDE = 1800


class DocumentError(ValueError):
    """The upload can't be processed. The message is safe to show to the user."""


@dataclass
class Page:
    image: Image.Image  # normalised RGB page, the coordinate space used for every box
    # The scan exactly as embedded in the file, when there is one, and where it sits on the page
    # (left, top, right, bottom as fractions). Resampling destroys compression traces.
    native: Image.Image | None = None
    native_area: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)

    def turn(self, quarters: int) -> None:
        """Rotate counter-clockwise in place, keeping the embedded scan aligned with the page."""
        for _ in range(quarters % 4):
            self.image = self.image.transpose(Image.Transpose.ROTATE_90)
            if self.native is not None:
                self.native = self.native.transpose(Image.Transpose.ROTATE_90)
            x0, y0, x1, y1 = self.native_area
            self.native_area = (y0, 1 - x1, y1, 1 - x0)


@dataclass
class Document:
    kind: str  # pdf | image
    pages: list[Page]
    page_count: int
    metadata: dict = field(default_factory=dict)


def load_document(data: bytes, max_pages: int = 5) -> Document:
    if not data:
        raise DocumentError("The file is empty.")
    if b"%PDF-" in data[:1024]:
        return _load_pdf(data, max_pages)
    return _load_image(data)


def _fit(image: Image.Image) -> Image.Image:
    scale = OCR_LONG_SIDE / max(image.size)
    # Enlarging small phone images helps OCR; beyond 3x it only invents detail.
    scale = min(scale, 3.0)
    if abs(scale - 1) < 0.02:
        return image
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    return image.resize(size, Image.Resampling.LANCZOS)


def _flatten(image: Image.Image) -> Image.Image:
    if image.mode in ("RGBA", "LA", "P"):
        image = image.convert("RGBA")
        white = Image.new("RGBA", image.size, "white")
        image = Image.alpha_composite(white, image)
    return image.convert("RGB")


def _load_image(data: bytes) -> Document:
    try:
        with Image.open(io.BytesIO(data)) as probe:
            fmt = probe.format
            if fmt not in {"JPEG", "PNG", "WEBP", "TIFF", "BMP"}:
                raise DocumentError("Unsupported file type. Upload a PDF, JPG, PNG, WEBP or TIFF.")
            exif = probe.getexif()
            software = str(exif.get(0x0131, "") or probe.info.get("Software", "") or "")
            native = _flatten(ImageOps.exif_transpose(probe))
    except DocumentError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise DocumentError("This file isn't a readable PDF or image.") from exc
    if min(native.size) < 200:
        raise DocumentError("The image is too small to read. Upload a clearer scan or photo.")
    return Document("image", [Page(_fit(native), native)], 1, {"format": fmt, "software": software.strip("\x00 ")[:120]})


def _load_pdf(data: bytes, max_pages: int) -> Document:
    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        if "password" in str(exc).lower():
            raise DocumentError("This PDF is password protected. Remove the password and try again.") from exc
        raise DocumentError("This PDF is damaged and can't be opened.") from exc
    try:
        count = len(pdf)
        if count == 0:
            raise DocumentError("This PDF has no pages.")
        pdf.init_forms()  # so that filled form fields and annotations are drawn as a reader would see them
        pages = []
        for index in range(min(count, max_pages)):
            page = pdf[index]
            width, height = page.get_size()
            if min(width, height) < 36 or max(width, height) / min(width, height) > 12:
                raise DocumentError("This PDF has an unusual page size and can't be processed.")
            image = page.render(scale=OCR_LONG_SIDE / max(width, height)).to_pil().convert("RGB")
            native, area = _embedded_scan(page, width, height)
            pages.append(Page(image, native, area))
            page.close()
    except pdfium.PdfiumError as exc:
        raise DocumentError("This PDF is damaged and can't be opened.") from exc
    finally:
        pdf.close()
    return Document("pdf", pages, count, _pdf_metadata(data))


def _embedded_scan(page, width, height):
    """The single image that makes up a scanned page, or None for anything more complicated."""
    full = (0.0, 0.0, 1.0, 1.0)
    try:
        if page.get_rotation():
            return None, full
        images = list(page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE], max_depth=3))
        if len(images) != 1:
            return None, full
        left, bottom, right, top = images[0].get_bounds()
        if (right - left) * (top - bottom) < 0.4 * width * height:
            return None, full
        px_w, px_h = images[0].get_px_size()
        if px_w * px_h > Image.MAX_IMAGE_PIXELS:
            return None, full
        native = images[0].get_bitmap(render=False).to_pil().convert("RGB")
        return native, (left / width, 1 - top / height, right / width, 1 - bottom / height)
    except (pdfium.PdfiumError, ValueError, AttributeError):
        return None, full


def _pdf_metadata(data: bytes) -> dict:
    meta = {"format": "PDF", "revisions": len(re.findall(rb"%%EOF", data))}
    try:
        reader = PdfReader(io.BytesIO(data))
        info = reader.metadata or {}
        for key, name in (
            ("/Producer", "producer"),
            ("/Creator", "creator"),
            ("/CreationDate", "created"),
            ("/ModDate", "modified"),
        ):
            if info.get(key):
                meta[name] = str(info.get(key))[:120]
        meta["annotations"] = sum(
            1
            for p in reader.pages[:5]
            for a in (p.get("/Annots") or [])
            if a.get_object().get("/Subtype") in ("/FreeText", "/Stamp", "/Ink", "/Square", "/Redact")
        )
    except Exception:
        meta["metadata_unreadable"] = True
    return meta


def to_bgr(image: Image.Image) -> np.ndarray:
    return np.asarray(image)[:, :, ::-1].copy()


def encode_jpeg(image: Image.Image, quality: int = 85) -> bytes:
    out = io.BytesIO()
    image.save(out, "JPEG", quality=quality)
    return out.getvalue()
