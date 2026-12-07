"""Sample data matching the certificates in samples/. Refuses to run in production.

The accounts below are for trying the app on your own machine only.
"""

from datetime import date

from sqlalchemy import select

from . import crypto
from .config import PROJECT_DIR, get_settings
from .db import SessionLocal
from .models import BlockEntry, Institution, Specimen, User
from .services import registry, storage
from .services.documents import encode_jpeg, load_document
from .services.textmatch import compact

DEMO_PASSWORD = "demo-only-password"
DEMO_ACCOUNTS = [
    ("admin@demo.test", "Asha Platform", "admin", "Platform team"),
    ("registrar@demo.test", "Ravi Registrar", "registrar", "Crescent Institute"),
    ("verifier@demo.test", "Vera Verifier", "verifier", "Example Employer Ltd"),
]
# The people whose certificates in samples/genuine are real. The forged samples reuse these numbers.
RECORDS = [
    ("CI2025-5692", "Aman Kumar", "B.A. English", date(2025, 9, 21)),
    ("CI2025-7124", "Anjali Mehta", "B.Com.", date(2025, 10, 10)),
    ("CI2025-4849", "Priya Singh", "B.Sc. History", date(2025, 8, 18)),
    ("CI2025-3478", "Rajesh Verma", "B.A. History", date(2025, 7, 12)),
    ("CI2025-89551", "Suresh Nair", "B.Sc. Physics", date(2025, 11, 15)),
]


def record_rows() -> list[dict]:
    return [
        {"serial": s, "holder_name": n, "course": c, "issue_date": d, "award_year": d.year, "roll_number": "", "grade": ""}
        for s, n, c, d in RECORDS
    ]


def load_demo() -> int:
    if get_settings().is_production:
        print("Demo data can't be loaded in production.")
        return 1
    with SessionLocal() as db:
        if db.scalar(select(Institution.id).where(Institution.code == "CRESCENT")):
            print("Demo data is already loaded.")
            return 0
        public, private = crypto.new_keypair()
        crescent = Institution(
            name="Crescent Institute", code="CRESCENT", aliases=[], public_key=public, private_key_enc=private,
            complete_from_year=2020,
        )  # fmt: skip
        db.add(crescent)
        db.flush()
        registry.add_records(db, crescent, record_rows(), "registrar@demo.test")
        sample = PROJECT_DIR / "samples" / "genuine" / "AMAN KUMAR CERTIFICATE.pdf"
        if sample.exists():
            page = load_document(sample.read_bytes()).pages[0]
            marks = [{"label": "Director's signature", "x": 0.67, "y": 0.65, "w": 0.32, "h": 0.06}]
            key = storage.save(encode_jpeg(page.image, 92))
            db.add(Specimen(institution_id=crescent.id, name="2025 certificate", from_year=2025, marks=marks, file_key=key))
        db.add(
            BlockEntry(
                kind="issuer", key=compact("Unknown University"), label="Unknown University", added_by="admin@demo.test",
                reason="Not a recognised university.",
            )
        )  # fmt: skip
        for email, name, role, organisation in DEMO_ACCOUNTS:
            db.add(
                User(
                    email=email, name=name, role=role, organisation=organisation, status="active",
                    password_hash=crypto.hash_password(DEMO_PASSWORD),
                    institution_id=crescent.id if role == "registrar" else None,
                )
            )  # fmt: skip
        db.commit()
    print("Demo data loaded. Sign-in details are at the top of backend/app/demo.py.")
    return 0
