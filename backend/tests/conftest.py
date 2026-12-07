import os
import tempfile
from pathlib import Path

# Must be set before the app is imported: settings and the engine are created at import time.
_dir = tempfile.mkdtemp(prefix="av-test-")
os.environ.update(AV_ENV="test", AV_DATA_DIR=_dir, AV_DATABASE_URL="", AV_MASTER_KEY="t" * 40, AV_BASE_URL="http://testserver")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import crypto  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.demo import record_rows  # noqa: E402
from app.deps import limiter  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Institution, User  # noqa: E402
from app.services import registry  # noqa: E402

SAMPLES = Path(__file__).resolve().parents[2] / "samples"
PASSWORD = "correct-horse-battery"
PASSWORD_HASH = crypto.hash_password(PASSWORD)


@pytest.fixture(autouse=True)
def clean_database():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    limiter.reset()


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


def make_institution(db, name="Crescent Institute", code="CRESCENT", **extra) -> Institution:
    public, private = crypto.new_keypair()
    institution = Institution(name=name, code=code, aliases=[], public_key=public, private_key_enc=private, **extra)
    db.add(institution)
    db.commit()
    return institution


def make_user(db, email, role, institution=None, status="active") -> User:
    user = User(
        email=email, name=email.split("@")[0], role=role, status=status, password_hash=PASSWORD_HASH,
        organisation="Org", institution_id=institution.id if institution else None,
    )  # fmt: skip
    db.add(user)
    db.commit()
    return user


@pytest.fixture
def crescent(db):
    institution = make_institution(db, complete_from_year=2020)
    registry.add_records(db, institution, record_rows(), "setup")
    db.commit()
    return institution


@pytest.fixture
def sign_in(db):
    """sign_in(role) returns a browser-like client for a new user with that role."""

    def make(role, institution=None, email=None):
        email = email or f"{role}{os.urandom(3).hex()}@example.test"
        make_user(db, email, role, institution)
        client = TestClient(app, headers={"X-Requested-With": "validator"})
        assert client.post("/api/auth/login", json={"email": email, "password": PASSWORD}).status_code == 200
        client.email = email
        return client

    return make


@pytest.fixture
def anonymous():
    return TestClient(app, headers={"X-Requested-With": "validator"})
