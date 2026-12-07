"""Do bad photos cause wrong answers?

    python -m benchmarks.photo_benchmark

Takes the sample certificates, abuses them the way phones and messaging apps do, and counts verdicts.
A genuine certificate must never come back as "mismatch", and a forged one never as "authentic".
"""

import os
import tempfile
from collections import Counter

os.environ.update(AV_ENV="test", AV_DATA_DIR=tempfile.mkdtemp(), AV_DATABASE_URL="", AV_MASTER_KEY="b" * 40)

import cv2
import numpy as np
from PIL import Image

from app import crypto
from app.config import PROJECT_DIR
from app.db import Base, SessionLocal, engine
from app.demo import record_rows
from app.models import Institution
from app.services import issuance, registry
from app.services.documents import encode_jpeg, load_document
from app.services.verify import verify


def tilt(image: Image.Image) -> Image.Image:
    a = np.asarray(image)
    h, w = a.shape[:2]
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    dst = np.float32([[0.06 * w, 0.03 * h], [0.97 * w, 0.08 * h], [0.92 * w, 0.95 * h], [0.02 * w, 0.9 * h]])
    out = cv2.warpPerspective(a, cv2.getPerspectiveTransform(src, dst), (w, h), borderValue=(90, 80, 70))
    shade = np.linspace(0.55, 1.05, w)[None, :, None]
    return Image.fromarray((out * shade).clip(0, 255).astype("uint8"))


def shrink(image: Image.Image, side: int) -> Image.Image:
    scale = side / max(image.size)
    return image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.BILINEAR)


def blur(image: Image.Image, sigma: float) -> Image.Image:
    return Image.fromarray(cv2.GaussianBlur(np.asarray(image), (0, 0), sigma))


ABUSE = {
    "as received": lambda i: (i, 90),
    "tilted phone photo": lambda i: (tilt(i), 80),
    "turned sideways": lambda i: (i.rotate(90, expand=True), 85),
    "sideways, other way": lambda i: (i.rotate(270, expand=True), 85),
    "upside down": lambda i: (i.rotate(180), 85),
    "rotated 4 degrees": lambda i: (i.rotate(4, fillcolor="white"), 85),
    "messaging app (900 px, q50)": lambda i: (shrink(i, 900), 50),
    "thumbnail (600 px, q40)": lambda i: (shrink(i, 600), 40),
    "out of focus": lambda i: (blur(i, 3.0), 80),
    "badly out of focus": lambda i: (blur(i, 5.0), 80),
}


def main() -> int:
    Base.metadata.create_all(engine)
    folder = PROJECT_DIR / "samples"
    with SessionLocal() as db:
        public, private = crypto.new_keypair()
        school = Institution(name="Crescent Institute", code="CRESCENT", aliases=[], public_key=public, private_key_enc=private)
        school.complete_from_year = 2020
        db.add(school)
        db.flush()
        certs = registry.add_records(db, school, record_rows(), "benchmark")
        db.commit()
        sources = {
            "genuine": [p.read_bytes() for p in sorted((folder / "genuine").iterdir())],
            "issued with QR": [issuance.certificate_pdf(school, c) for c in certs],
            "forged": [p.read_bytes() for p in sorted((folder / "forged").iterdir()) if "FAKE" in p.name],
        }
        wrong = 0
        for kind, files in sources.items():
            print(f"\n{kind}")
            for name, abuse in ABUSE.items():
                verdicts = Counter()
                for data in files:
                    image, quality = abuse(load_document(data).pages[0].image)
                    verdicts[verify(db, encode_jpeg(image, quality)).verdict] += 1
                bad = verdicts["authentic"] if kind == "forged" else verdicts["mismatch"] + verdicts["not_on_record"]
                wrong += bad
                print(f"  {name:30} {dict(verdicts)}{'   <-- WRONG' if bad else ''}")
    print(f"\n{wrong} wrong verdicts")
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())
