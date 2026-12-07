"""Physical evidence about the file itself.

Nothing here can prove a certificate genuine, and nothing here is allowed to decide a verdict alone.
benchmarks/forgery_benchmark.py measures how often the pixel check is right.
"""

import io
import re
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image
from rapidfuzz.distance import Levenshtein

from .documents import Page
from .ocr import Line

EDIT_Z_THRESHOLD = 5.5
MARK_MATCH = 0.70
MARK_ABSENT = 0.35

_EDITORS = re.compile(
    r"photoshop|gimp|illustrator|coreldraw|canva|inkscape|affinity|pixlr|photopea|picsart|paint\.net|sejda|"
    r"ilovepdf|smallpdf|pdfescape|foxit.*edit|nitro|snapseed",
    re.I,
)


def editing_software(metadata: dict) -> str | None:
    for key in ("software", "creator", "producer"):
        value = metadata.get(key) or ""
        if _EDITORS.search(value):
            return value
    return None


# --- Edited text -----------------------------------------------------------------------------


@dataclass
class EditedRegion:
    line: Line
    score: float


def find_edited_text(page: Page, lines: list[Line]) -> list[EditedRegion] | None:
    """Text added after a scan was saved has been through fewer rounds of JPEG compression than the
    text around it, so its edges lose more when the image is compressed once more.

    Returns None when the page can't be tested (not a scan, or too little text to compare).
    """
    if page.native is None:
        return None
    image = page.native
    if max(image.size) > 4000:
        return None  # compression traces sit at native scale; resizing to save time would erase them
    rgb = np.asarray(image).astype(np.float32)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=90)
    again = np.asarray(Image.open(io.BytesIO(buffer.getvalue())).convert("RGB")).astype(np.float32)
    loss = np.abs(again - rgb).mean(axis=2)
    gray = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2GRAY).astype(np.float32)
    gradient = cv2.magnitude(cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1))

    h, w = gray.shape
    ax0, ay0, ax1, ay1 = page.native_area
    measured: list[tuple[Line, float]] = []
    for line in lines:
        x0 = int((line.box[0] - ax0) / (ax1 - ax0) * w)
        x1 = int((line.box[2] - ax0) / (ax1 - ax0) * w)
        y0 = int((line.box[1] - ay0) / (ay1 - ay0) * h)
        y1 = int((line.box[3] - ay0) / (ay1 - ay0) * h)
        x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, w), min(y1, h)
        if y1 - y0 < 10 or x1 - x0 < 20:
            continue
        g = gradient[y0:y1, x0:x1]
        edges = g > np.percentile(g, 70)
        if not edges.any():
            continue
        measured.append((line, float(loss[y0:y1, x0:x1][edges].mean() / (g[edges].mean() + 1) * 100)))
    if len(measured) < 5:
        return None
    values = np.array([v for _, v in measured])
    centre = np.median(values)
    spread = 1.4826 * np.median(np.abs(values - centre)) + 0.08 * abs(centre) + 1e-3
    return [
        EditedRegion(line, round(float((v - centre) / spread), 1))
        for line, v in measured
        if (v - centre) / spread > EDIT_Z_THRESHOLD
    ]


# --- Seals, signatures and logos ---------------------------------------------------------------


@dataclass
class MarkResult:
    label: str
    state: str  # match | different | absent
    score: float
    box: tuple[float, float, float, float]


def _gray(image: Image.Image, long_side: int = 1400) -> np.ndarray:
    scale = long_side / max(image.size)
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    return cv2.cvtColor(np.asarray(image.convert("RGB").resize(size, Image.Resampling.LANCZOS)), cv2.COLOR_RGB2GRAY)


def compare_marks(page: Image.Image, specimen: Image.Image, marks: list[dict]) -> list[MarkResult] | None:
    """Align the upload to a genuine specimen and compare each marked region.

    Returns None when the two can't be aligned, which means a different design or a poor photo.
    """
    ref, doc = _gray(specimen), _gray(page)
    orb = cv2.ORB_create(nfeatures=5000, fastThreshold=8)
    k1, d1 = orb.detectAndCompute(ref, None)
    k2, d2 = orb.detectAndCompute(doc, None)
    if d1 is None or d2 is None:
        return None
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(d2, d1, k=2)
    good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < 0.78 * p[1].distance]
    if len(good) < 25:
        return None
    src = np.float32([k2[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    dst = np.float32([k1[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    matrix, inliers = cv2.findHomography(src, dst, cv2.RANSAC, 5.0)
    if matrix is None or int(inliers.sum()) < 20:
        return None
    corners = cv2.perspectiveTransform(
        np.float32([[0, 0], [doc.shape[1], 0], [doc.shape[1], doc.shape[0]], [0, doc.shape[0]]]).reshape(-1, 1, 2), matrix
    )
    area = cv2.contourArea(corners) / (ref.shape[0] * ref.shape[1])
    if not cv2.isContourConvex(corners) or not 0.2 < area < 5:
        return None

    h, w = ref.shape
    aligned = cv2.warpPerspective(doc, matrix, (w, h), borderValue=255)
    inverse = np.linalg.inv(matrix)
    results = []
    for mark in marks:
        x0, y0 = int(mark["x"] * w), int(mark["y"] * h)
        x1, y1 = int((mark["x"] + mark["w"]) * w), int((mark["y"] + mark["h"]) * h)
        patch = cv2.GaussianBlur(ref[y0:y1, x0:x1], (0, 0), 1.5)
        if min(patch.shape[:2], default=0) < 12 or patch.std() < 2:
            continue
        # Print and alignment drift move a mark by a few percent, so search around its expected place.
        pad = round(0.035 * max(w, h))
        window = aligned[max(0, y0 - pad) : y1 + pad, max(0, x0 - pad) : x1 + pad]
        window = cv2.GaussianBlur(window, (0, 0), 1.5)
        score = 0.0
        for zoom in (0.94, 0.97, 1.0, 1.03, 1.06):
            sized = cv2.resize(patch, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_AREA)
            if sized.shape[0] <= window.shape[0] and sized.shape[1] <= window.shape[1]:
                score = max(score, float(cv2.matchTemplate(window, sized, cv2.TM_CCOEFF_NORMED).max()))
        empty = window.std() < 0.25 * patch.std()
        state = "match" if score >= MARK_MATCH and not empty else "absent" if empty or score < MARK_ABSENT else "different"
        quad = np.float32([[x0, y0], [x1, y0], [x1, y1], [x0, y1]]).reshape(-1, 1, 2)
        back = cv2.perspectiveTransform(quad, inverse).reshape(-1, 2)
        box = (
            back[:, 0].min() / doc.shape[1],
            back[:, 1].min() / doc.shape[0],
            back[:, 0].max() / doc.shape[1],
            back[:, 1].max() / doc.shape[0],
        )
        results.append(MarkResult(mark["label"], state, round(score, 2), tuple(round(float(min(max(v, 0), 1)), 4) for v in box)))
    return results


# --- Wording ------------------------------------------------------------------------------------

_VOCABULARY = set(
    """academic academy administration advanced applications arts awarded bachelor board certificate certifies certify
    chancellor college commerce completed completion computer concentration conferred controller course dean degree
    department diploma director distinction division doctor education engineering examination examinations faculty
    fulfilled hereby honours humanities institute institution management master mathematics philosophy physics
    prescribed president principal programme registrar requirements satisfactorily science sciences semester signature
    studies successfully technology university vice robotics commonwealth""".split()
)
_VARIANTS = {
    "program",
    "honors",
    "completes",
    "certified",
    "universities",
    "colleges",
    "degrees",
    "courses",
    "sciences",
    "master's",
}


def misspelled_words(lines: list[Line]) -> list[tuple[str, str, Line]]:
    """Garbled stock phrases ("Doctor of Philsophy") are typical of mock-ups. Only confidently read text counts."""
    found = []
    for line in lines:
        if line.score < 0.97:
            continue
        for word in re.findall(r"[A-Za-z]{7,}", line.text):
            lower = word.lower()
            if lower in _VOCABULARY or lower in _VARIANTS:
                continue
            limit = 1 if len(lower) < 10 else 2
            for known in _VOCABULARY:
                if known[0] == lower[0] and 0 < Levenshtein.distance(lower, known, score_cutoff=limit) <= limit:
                    # A plural or other suffix is a different word, not a misspelling.
                    if not (lower.startswith(known) or known.startswith(lower)):
                        found.append((word, known, line))
                    break
    return found
