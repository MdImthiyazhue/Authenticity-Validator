"""Local OCR. Models ship with the package, so no document ever leaves this machine."""

import logging
import threading
from dataclasses import dataclass

from ..config import get_settings
from .documents import Page, to_bgr

_lock = threading.Lock()
_engines: tuple | None = None
_slots = threading.BoundedSemaphore(get_settings().ocr_concurrency)


@dataclass
class Line:
    text: str
    score: float
    page: int
    box: tuple[float, float, float, float]  # x0, y0, x1, y1 as fractions of the page

    @property
    def height(self) -> float:
        return self.box[3] - self.box[1]


def _get_engines() -> tuple:
    """(page reader, single-line reader). Two instances, because the library's per-call switches
    change the instance for every later call, including ones on other threads."""
    global _engines
    with _lock:
        if _engines is None:
            from rapidocr import RapidOCR

            logging.getLogger("RapidOCR").setLevel(logging.WARNING)
            _engines = RapidOCR(), RapidOCR()
        return _engines


def read_lines(pages: list[Page]) -> list[Line]:
    reader, line_reader = _get_engines()
    lines: list[Line] = []
    for number, page in enumerate(pages):
        with _slots:
            result = _read_upright(reader, line_reader, page)
        if result.txts is None:
            continue
        w, h = page.image.size
        found = []
        for text, score, box in zip(result.txts, result.scores, result.boxes, strict=True):
            if not text.strip():
                continue
            xs, ys = [p[0] for p in box], [p[1] for p in box]
            rect = (min(xs) / w, min(ys) / h, max(xs) / w, max(ys) / h)
            found.append(Line(text.strip(), float(score), number, tuple(round(float(v), 4) for v in rect)))
        lines.extend(_reading_order(found))
    return lines


def _read_upright(reader, line_reader, page: Page):
    """The engine reads lines at any angle, but their order only makes sense on an upright page."""
    result = reader(to_bgr(page.image))
    boxes = _long_lines(result)
    if not boxes:
        return result
    if sum(y1 - y0 > x1 - x0 for x0, y0, x1, y1 in boxes) > len(boxes) / 2:
        page.turn(1)
        result = reader(to_bgr(page.image))
        boxes = _long_lines(result)
    if _upside_down(line_reader, page, boxes):
        page.turn(2)
        result = reader(to_bgr(page.image))
    return result


def _long_lines(result) -> list[tuple[int, int, int, int]]:
    if result.txts is None:
        return []
    longest = sorted(zip(result.txts, result.boxes, strict=True), key=lambda pair: -len(pair[0]))[:5]
    return [
        (int(b[:, 0].min()), int(b[:, 1].min()), int(b[:, 0].max()), int(b[:, 1].max()))
        for t, b in longest
        if len(t.strip()) >= 4
    ]


def _upside_down(line_reader, page: Page, boxes: list[tuple[int, int, int, int]]) -> bool:
    """Read a few lines both ways up and see which reads better."""
    votes = 0
    for x0, y0, x1, y1 in boxes:
        crop = to_bgr(page.image.crop((x0, y0, x1, y1)))
        ways = [line_reader(c, use_det=False, use_cls=False, use_rec=True) for c in (crop, crop[::-1, ::-1].copy())]
        up, down = (float(w.scores[0]) if w.txts and w.txts[0] else 0.0 for w in ways)
        votes += (down > up) - (up > down)
    return votes > 0


def _reading_order(lines: list[Line]) -> list[Line]:
    """Top to bottom, then left to right among lines that share a row."""
    rows: list[list[Line]] = []
    for line in sorted(lines, key=lambda ln: (ln.box[1] + ln.box[3]) / 2):
        centre = (line.box[1] + line.box[3]) / 2
        if rows:
            last = rows[-1][-1]
            if abs(centre - (last.box[1] + last.box[3]) / 2) < 0.4 * min(line.height, last.height):
                rows[-1].append(line)
                continue
        rows.append([line])
    return [line for row in rows for line in sorted(row, key=lambda ln: ln.box[0])]
