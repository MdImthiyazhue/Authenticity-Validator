"""Setup and maintenance.

python -m app.cli migrate        create or update the database
python -m app.cli create-admin   add a platform administrator (asks for a password)
python -m app.cli demo           load the sample institution, records and accounts
python -m app.cli check-ledger   verify every institution's record history
"""

import argparse
import getpass
import sys

from alembic import command
from alembic.config import Config
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select

from . import crypto
from .config import BACKEND_DIR, get_settings
from .db import SessionLocal
from .models import Institution, User


def migrate() -> None:
    get_settings().data_dir.mkdir(parents=True, exist_ok=True)
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    command.upgrade(config, "head")


def create_admin() -> int:
    from .routers.auth import Email, NewPassword

    try:
        email = TypeAdapter(Email).validate_python(input("Email: "))
        name = input("Name: ").strip() or email
        password = TypeAdapter(NewPassword).validate_python(getpass.getpass("Password (12 characters or more): "))
    except ValidationError as exc:
        print(exc.errors()[0]["msg"].removeprefix("Value error, "))
        return 1
    if getpass.getpass("Repeat password: ") != password:
        print("The passwords don't match.")
        return 1
    with SessionLocal() as db:
        if db.scalar(select(User.id).where(User.email == email)):
            print("Someone with this email already has an account.")
            return 1
        db.add(User(email=email, name=name, role="admin", status="active", password_hash=crypto.hash_password(password)))
        db.commit()
    print(f"Administrator {email} created. Sign in at {get_settings().base_url}/login")
    return 0


def check_ledger() -> int:
    from .services.registry import audit_ledger

    failed = 0
    with SessionLocal() as db:
        for institution in db.scalars(select(Institution).order_by(Institution.name)):
            result = audit_ledger(db, institution)
            state = "ok" if result["ok"] else "PROBLEMS FOUND"
            print(f"{institution.name}: {state} ({result['records']} records, {result['entries']} entries)")
            for problem in result["problems"]:
                print(f"  {problem}")
            failed += not result["ok"]
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["migrate", "create-admin", "demo", "check-ledger"])
    choice = parser.parse_args().command
    if choice == "migrate":
        migrate()
        return 0
    migrate()
    if choice == "create-admin":
        return create_admin()
    if choice == "demo":
        from .demo import load_demo

        return load_demo()
    return check_ledger()


if __name__ == "__main__":
    sys.exit(main())
