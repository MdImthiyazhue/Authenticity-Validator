"""How often does the edited-text check catch a pasted-over name, and how often does it cry wolf?

    python -m benchmarks.forgery_benchmark [count] [seed]

Draws certificates, degrades them like a scanner would, replaces one line the way an image editor would,
and saves the result at several qualities. Needs no real personal data.
"""

import io
import random
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app.services.documents import Page, _fit
from app.services.forensics import find_edited_text
from app.services.ocr import Line, read_lines

FONT_NAMES = ["times.ttf", "georgia.ttf", "arial.ttf", "cambria.ttc", "calibri.ttf", "DejaVuSerif.ttf", "DejaVuSans.ttf"]
NAMES = ["RAHUL MENON", "SNEHA PATIL", "VIKRAM RAO", "KAVYA IYER", "IMRAN KHAN", "DEEPA NAIR", "JOEL FERNANDES"]
COURSES = ["B.Sc. Chemistry 2024", "B.Com. Finance 2023", "M.A. Economics 2022", "B.Tech Civil 2021"]


def fonts() -> list[str]:
    usable = []
    for name in FONT_NAMES:
        try:
            ImageFont.truetype(name, 20)
            usable.append(name)
        except OSError:
            continue
    return usable


def resave(image: Image.Image, quality: int) -> Image.Image:
    out = io.BytesIO()
    image.save(out, "JPEG", quality=quality)
    return Image.open(io.BytesIO(out.getvalue())).convert("RGB")


def draw(rng: random.Random, font: str) -> Image.Image:
    w, h = rng.choice([(1600, 1130), (1280, 905), (1754, 1240)])
    s = w / 1600
    image = Image.new("RGB", (w, h), rng.choice([(250, 247, 235), (255, 255, 255), (240, 245, 250)]))
    pen = ImageDraw.Draw(image)
    pen.rectangle((30 * s, 30 * s, w - 30 * s, h - 30 * s), outline=(30, 50, 90), width=6)
    for y, text, size in (
        (90, "Northfield University", 64),
        (200, "CERTIFICATE OF COMPLETION", 44),
        (330, "This is to certify that", 30),
        (400, rng.choice(NAMES), 58),
        (510, "has successfully completed", 30),
        (580, rng.choice(COURSES), 48),
        (690, rng.choice(["with First Class", "with Second Class", "CGPA: 8.21"]), 30),
        (850, f"Certificate No: NU2024-{rng.randint(0, 99999):05d}", 30),
        (950, "June 12, 2024", 30),
    ):
        face = ImageFont.truetype(font, int(size * s))
        pen.text(((w - pen.textlength(text, font=face)) / 2, y * s), text, font=face, fill=(25, 35, 60))
    noise = np.random.default_rng(rng.randint(0, 10**9)).normal(0, rng.uniform(1.5, 4), (h, w, 3))
    pixels = np.asarray(image.filter(ImageFilter.GaussianBlur(rng.uniform(0.5, 1.1)))).astype(float) + noise
    return resave(Image.fromarray(pixels.clip(0, 255).astype("uint8")), rng.choice([70, 80, 88]))


def forge(rng: random.Random, image: Image.Image, target: Line, font: str) -> Image.Image:
    image = image.copy()
    w, h = image.size
    x0, y0, x1, y1 = (int(v * s) for v, s in zip(target.box, (w, h, w, h), strict=True))
    pixels = np.asarray(image)
    paper = tuple(int(v) for v in np.median(pixels[max(0, y0 - 6) : y0, x0:x1].reshape(-1, 3), axis=0))
    ink = tuple(int(v) for v in np.percentile(pixels[y0:y1, x0:x1].reshape(-1, 3), 3, axis=0))
    pen = ImageDraw.Draw(image)
    pen.rectangle((x0 - 4, y0 - 2, x1 + 4, y1 + 2), fill=paper)
    pen.text((x0, y0), rng.choice(NAMES), font=ImageFont.truetype(font, int((y1 - y0) * 0.85)), fill=ink)
    return image


def run(count: int = 60, seed: int = 2026) -> dict[str, tuple[int, int]]:
    rng, usable = random.Random(seed), fonts()
    tally: dict[str, list[int]] = {}
    for _ in range(count):
        font = rng.choice(usable)
        original = draw(rng, font)
        lines = read_lines([Page(_fit(original))])
        target = max((ln for ln in lines if 0.3 < ln.box[1] < 0.6), key=lambda ln: ln.height)
        edited = forge(rng, original, target, font)
        for name, image, is_forged in (
            ("clean scan", original, False),
            ("clean scan, forwarded (re-saved at 75)", resave(original, 75), False),
            ("edited, saved as PNG", edited, True),
            ("edited, saved at quality 95", resave(edited, 95), True),
            ("edited, saved at quality 85", resave(edited, 85), True),
            ("edited, saved at quality 75", resave(edited, 75), True),
        ):
            hits = find_edited_text(Page(_fit(image), image), lines) or []
            flagged = any(hit.line is target for hit in hits) if is_forged else bool(hits)
            tally.setdefault(name, []).append(int(flagged))
    return {name: (sum(v), len(v)) for name, v in tally.items()}


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    args = [int(a) for a in sys.argv[1:3]]
    for label, (hits, total) in run(*args).items():
        print(f"{label:42} flagged {hits:3}/{total}  ({100 * hits / total:.0f}%)")
