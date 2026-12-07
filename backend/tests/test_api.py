import io
import re
import zipfile

import pytest
from conftest import PASSWORD, SAMPLES, make_institution, make_user
from openpyxl import Workbook
from sqlalchemy import text

from app.models import AuditEntry, Certificate, Institution, Verification, now
from app.routers.verifications import purge_expired

GENUINE = SAMPLES / "genuine" / "PRIYA SINGH CERTIFICATE.pdf"
FORGED = SAMPLES / "forged" / "RAJESH KUMAR(FAKE).pdf"
NEW = {"serial": "CI2024-100", "holder_name": "Meera Iyer", "course": "M.A. Economics", "award_year": 2024}


def upload(client, path, url="/api/verifications"):
    return client.post(url, files={"file": (path.name, path.read_bytes())})


# --- accounts -----------------------------------------------------------------------------------------


def test_everything_private_needs_a_sign_in(anonymous):
    for url in (
        "/api/auth/me",
        "/api/verifications",
        "/api/registry/certificates",
        "/api/admin/users",
        "/api/insights",
        "/api/audit",
    ):
        assert anonymous.get(url).status_code == 401, url


def test_wrong_password_and_unknown_email_look_the_same(anonymous, db):
    make_user(db, "a@example.test", "verifier")
    wrong = anonymous.post("/api/auth/login", json={"email": "a@example.test", "password": "nope"})
    unknown = anonymous.post("/api/auth/login", json={"email": "b@example.test", "password": "nope"})
    assert (wrong.status_code, wrong.json()) == (unknown.status_code, unknown.json()) == (401, wrong.json())


def test_password_guessing_is_throttled(anonymous, db):
    make_user(db, "a@example.test", "verifier")
    codes = [anonymous.post("/api/auth/login", json={"email": "a@example.test", "password": "x"}).status_code for _ in range(8)]
    assert codes[-1] == 429


def test_cross_site_requests_are_blocked(sign_in):
    client = sign_in("verifier")
    assert client.post("/api/auth/keys", json={"name": "x"}, headers={"X-Requested-With": ""}).status_code == 403


def test_request_approve_and_sign_in(anonymous, sign_in, crescent):
    body = {
        "kind": "registrar",
        "name": "New Person",
        "email": "New@Example.test",
        "password": PASSWORD,
        "organisation": "Crescent",
    }
    assert anonymous.post("/api/auth/request-access", json=body).status_code == 202
    assert anonymous.post("/api/auth/request-access", json=body).status_code == 202  # doesn't reveal the account exists
    creds = {"email": "new@example.test", "password": PASSWORD}
    assert anonymous.post("/api/auth/login", json=creds).status_code == 403
    admin = sign_in("admin")
    [pending] = admin.get("/api/admin/users?status=pending").json()["items"]
    update = {"role": "registrar", "status": "active"}
    assert admin.put(f"/api/admin/users/{pending['id']}", json=update).status_code == 422  # needs an institution
    update["institution_id"] = crescent.id
    assert admin.put(f"/api/admin/users/{pending['id']}", json=update).status_code == 200
    assert anonymous.post("/api/auth/login", json=creds).json()["institution"]["id"] == crescent.id


def test_nobody_can_request_admin(anonymous):
    body = {"kind": "admin", "name": "Eve", "email": "e@example.test", "password": PASSWORD, "organisation": "X"}
    assert anonymous.post("/api/auth/request-access", json=body).status_code == 422


def test_invite_link_works_once_and_disabling_ends_sessions(anonymous, sign_in):
    admin = sign_in("admin")
    made = admin.post("/api/admin/users", json={"email": "v@example.test", "name": "Vee", "role": "verifier"}).json()
    token = made["link"].split("#")[1]
    assert anonymous.post("/api/auth/reset", json={"token": token, "password": PASSWORD}).status_code == 204
    assert anonymous.post("/api/auth/reset", json={"token": token, "password": PASSWORD}).status_code == 400
    assert anonymous.post("/api/auth/login", json={"email": "v@example.test", "password": PASSWORD}).status_code == 200
    assert anonymous.get("/api/auth/me").status_code == 200
    admin.put(f"/api/admin/users/{made['user']['id']}", json={"role": "verifier", "status": "disabled"})
    assert anonymous.get("/api/auth/me").status_code == 401


def test_only_admins_administer(sign_in, crescent):
    for client in (sign_in("verifier"), sign_in("registrar", crescent)):
        assert client.get("/api/admin/users").status_code == 403
        assert client.post("/api/admin/institutions", json={"name": "Evil Uni", "code": "EVIL"}).status_code == 403


# --- registry -----------------------------------------------------------------------------------------


def test_institutions_are_isolated(sign_in, db, crescent):
    other = make_institution(db, "Other College", "OTHER")
    outsider = sign_in("registrar", other)
    cert = db.query(Certificate).first()
    base = f"/api/registry/certificates/{cert.id}"
    assert outsider.get("/api/registry/certificates").json()["total"] == 0
    assert outsider.get(f"/api/registry/certificates?institution_id={crescent.id}").status_code == 403
    for response in (
        outsider.get(base),
        outsider.get(f"{base}/certificate.pdf"),
        outsider.get(f"{base}/qr.png"),
        outsider.post(f"{base}/revoke", json={"reason": "malicious"}),
        outsider.put(base, json=NEW | {"reason": "malicious"}),
    ):
        assert response.status_code == 404
    assert sign_in("verifier").get("/api/registry/certificates").status_code == 403


def test_record_life_cycle(sign_in, crescent):
    client = sign_in("registrar", crescent)
    made = client.post("/api/registry/certificates", json=NEW)
    assert made.status_code == 201
    url = f"/api/registry/certificates/{made.json()['id']}"
    assert client.post("/api/registry/certificates", json=NEW).status_code == 409
    assert client.post("/api/registry/certificates", json=NEW | {"holder_name": "Someone Else"}).status_code == 422
    assert client.put(url, json=NEW | {"holder_name": "Meera Iyengar", "reason": "Spelling"}).status_code == 200
    assert client.post(f"{url}/revoke", json={"reason": "Issued in error"}).json()["status"] == "revoked"
    assert client.get(f"{url}/certificate.pdf").status_code == 409
    assert client.post(f"{url}/reinstate", json={"reason": "Cleared on appeal"}).json()["status"] == "active"
    detail = client.get(url).json()
    assert [h["action"] for h in detail["history"]] == ["reinstate", "revoke", "amend", "add"]
    assert detail["intact"] is True
    assert client.get(f"{url}/certificate.pdf").content.startswith(b"%PDF")
    assert client.post("/api/registry/integrity-check").json()["ok"] is True


CSV = (
    "Student Name,Certificate No,Degree,Year of Passing,CGPA\n"
    "Meera Iyer,CI2024-100,M.A. Economics,2024,8.1\n"
    "Joel Fernandes,CI2024-101,B.Com.,2024,7.9\n"
)


def send_csv(client, content, **form):
    return client.post("/api/registry/import", files={"file": ("r.csv", content)}, data=form)


def test_csv_import(sign_in, crescent):
    client = sign_in("registrar", crescent)
    preview = send_csv(client, CSV).json()
    assert (preview["new"], preview["error_count"], preview["batch_id"]) == (2, 0, None)
    assert client.get("/api/registry/certificates?q=CI2024").json()["total"] == 0  # a preview saves nothing
    batch = send_csv(client, CSV, commit="true").json()["batch_id"]
    assert client.get(f"/api/registry/certificates?batch={batch}").json()["total"] == 2
    assert send_csv(client, CSV).json()["unchanged"] == 2
    archive = zipfile.ZipFile(io.BytesIO(client.get(f"/api/registry/batches/{batch}/certificates.zip").content))
    assert len(archive.namelist()) == 2
    assert client.post("/api/registry/integrity-check").json()["ok"] is True


def test_import_reports_each_bad_row(sign_in, crescent):
    client = sign_in("registrar", crescent)
    bad = (
        CSV
        + ",CI2024-102,B.A.,2024,\nX Y,CI2024-101,B.A.,2024,\nA B,CI2024-103,B.A.,24,\nMallory,CI2025-4849,B.Sc. History,2025,\n"
    )
    result = send_csv(client, bad).json()
    assert [e["row"] for e in result["errors"]] == [4, 5, 6, 7]
    assert "different details" in result["errors"][3]["problems"][0]  # imports can't overwrite a record
    assert send_csv(client, bad, commit="true").status_code == 422
    assert send_csv(client, bad, commit="true", skip_errors="true").json()["new"] == 2


def test_excel_import(sign_in, crescent):
    from datetime import datetime

    book = Workbook()
    book.active.append(["Certificate No", "Name", "Roll No", "Course", "Date of Issue"])
    book.active.append(["CI2024-200", "Meera Iyer", 20210045.0, "M.A. Economics", datetime(2024, 6, 1)])
    out = io.BytesIO()
    book.save(out)
    client = sign_in("registrar", crescent)
    [row] = send_csv(client, out.getvalue()).json()["preview"]
    assert (row["roll_number"], row["issue_date"], row["award_year"]) == ("20210045", "2024-06-01", 2024)


@pytest.mark.parametrize(
    "content", [b"", b"a,b\n1,2\n", b"\x00\x01\x02binary", b"PK\x03\x04broken", b"Name,Certificate No,Course,Year\n"]
)
def test_unusable_spreadsheets(sign_in, crescent, content):
    assert send_csv(sign_in("registrar", crescent), content).status_code == 422


def test_api_key_sync_is_repeatable(sign_in, anonymous, crescent):
    client = sign_in("registrar", crescent)
    key = client.post("/api/auth/keys", json={"name": "ERP"}).json()
    headers = {"X-API-Key": key["secret"]}
    send = lambda: anonymous.post("/api/registry/records", json={"records": [NEW]}, headers=headers).json()  # noqa: E731
    assert send()["added"] == 1
    assert send()["unchanged"] == 1
    assert anonymous.get("/api/auth/keys", headers=headers).status_code == 401  # a key can't manage accounts
    client.delete(f"/api/auth/keys/{key['id']}")
    assert anonymous.post("/api/registry/records", json={"records": [NEW]}, headers=headers).status_code == 401


@pytest.mark.parametrize(
    "attack, complaint",
    [
        ("UPDATE certificates SET grade='9.9' WHERE serial='CI2025-4849'", "changed outside"),
        ("UPDATE ledger SET note='x' WHERE seq=2", "contents changed"),
        ("DELETE FROM ledger WHERE seq=2", "chain is broken"),
        ("DELETE FROM ledger WHERE seq=5", "most recent entries"),
    ],
)
def test_ledger_exposes_database_tampering(sign_in, db, crescent, attack, complaint):
    db.execute(text(attack))
    db.commit()
    result = sign_in("registrar", crescent).post("/api/registry/integrity-check").json()
    assert not result["ok"]
    assert any(complaint in p for p in result["problems"]), result["problems"]


def test_tampered_record_cannot_be_laundered_by_editing_it(sign_in, db, crescent):
    cert = db.query(Certificate).filter_by(serial="CI2025-4849").one()
    db.execute(text("UPDATE certificates SET holder_name='Rajesh Kumar' WHERE serial='CI2025-4849'"))
    db.commit()
    client = sign_in("registrar", crescent)
    assert client.put(f"/api/registry/certificates/{cert.id}", json=NEW | {"reason": "routine"}).status_code == 409
    assert client.get(f"/api/registry/certificates/{cert.id}/certificate.pdf").status_code == 409


# --- verification and privacy ---------------------------------------------------------------------------


def test_verifier_learns_the_answer_but_not_the_record(sign_in, crescent):
    verifier, registrar = sign_in("verifier"), sign_in("registrar", crescent)
    made = upload(verifier, FORGED).json()
    assert made["verdict"] == "mismatch"
    assert "priya" not in str(made).lower()
    assert "priya" not in str(verifier.get(f"/api/verifications/{made['id']}").json()).lower()
    seen = registrar.get(f"/api/verifications/{made['id']}").json()
    assert any(c["expected"] == "Priya Singh" for c in seen["checks"])
    assert seen["requested_by"] == ""  # the employer stays anonymous until they ask for a review
    assert verifier.get(f"/api/verifications/{made['id']}/report.pdf").content.startswith(b"%PDF")
    assert verifier.get(f"/api/verifications/{made['id']}/pages/0").headers["content-type"] == "image/jpeg"


def test_verifications_are_private_to_their_owner(sign_in, db, crescent):
    made = upload(sign_in("verifier"), GENUINE).json()
    other = make_institution(db, "Other College", "OTHER")
    for client in (sign_in("verifier"), sign_in("registrar", other)):
        for suffix in ("", "/pages/0", "/report.pdf"):
            assert client.get(f"/api/verifications/{made['id']}{suffix}").status_code == 404
        assert client.get("/api/verifications").json()["total"] == 0


def test_review_desk(sign_in, crescent):
    verifier, registrar = sign_in("verifier"), sign_in("registrar", crescent)
    made = upload(verifier, FORGED).json()
    url = f"/api/verifications/{made['id']}"
    assert verifier.post(f"{url}/decision", json={"decision": "genuine", "note": "trust me"}).status_code == 403
    assert verifier.post(f"{url}/request-review", json={"message": "Is this one of yours?"}).json()["review_status"] == "open"
    [item] = registrar.get("/api/verifications?review=open").json()["items"]
    assert item["id"] == made["id"]
    decided = registrar.post(f"{url}/decision", json={"decision": "forged", "note": "Not our student", "block_file": True})
    assert decided.json()["review_status"] == "forged"
    assert verifier.get(url).json()["review_note"] == "Not our student"
    assert upload(verifier, FORGED).json()["title"] == "Known forgery"


def test_public_check_keeps_nothing_personal(anonymous, db, crescent):
    result = upload(anonymous, FORGED, "/api/public/verify").json()
    assert result["verdict"] == "mismatch"
    assert "priya" not in str({k: v for k, v in result.items() if k != "preview"}).lower()
    stored = db.query(Verification).one()
    assert (stored.fields, stored.file_keys, stored.filename) == ({}, [], "")
    assert "RAJESH" not in str(stored.checks)


def test_public_lookup_needs_number_and_name(anonymous, crescent):
    ask = lambda serial, name: anonymous.post(  # noqa: E731
        "/api/public/lookup", json={"institution_id": crescent.id, "serial": serial, "holder_name": name}
    ).json()["result"]
    assert ask("CI2025-4849", "priya singh") == "valid"
    assert ask("CI2025-4849", "Rajesh Kumar") == ask("CI9999-0000", "Priya Singh") == "no_match"


def test_public_endpoints_are_rate_limited(anonymous, crescent):
    body = {"institution_id": crescent.id, "serial": "CI2025-0001", "holder_name": "Guess"}
    codes = {anonymous.post("/api/public/lookup", json=body).status_code for _ in range(21)}
    assert 429 in codes


def test_qr_scan(anonymous, sign_in, db, crescent):
    from app.services.registry import make_token

    client = sign_in("registrar", crescent)
    cert = db.query(Certificate).filter_by(serial="CI2025-4849").one()
    token = make_token(crescent, cert)
    scan = lambda t: anonymous.post("/api/public/scan", json={"token": t}).json()  # noqa: E731
    assert scan(token)["result"] == "valid"
    assert scan(token)["details"]["holder_name"] == "Priya Singh"
    assert scan(token[:-6] + "AAAAAA")["result"] == "forged"
    assert scan("AV1.e30.x")["result"] == scan("garbage")["result"] == "forged"
    edit = {
        "serial": cert.serial,
        "holder_name": "Priya Sinha",
        "course": cert.course,
        "award_year": 2025,
        "reason": "Name change",
    }
    assert client.put(f"/api/registry/certificates/{cert.id}", json=edit).status_code == 200
    assert scan(token)["result"] == "superseded"
    client.post(f"/api/registry/certificates/{cert.id}/revoke", json={"reason": "Rescinded"})
    assert scan(token)["result"] == "revoked"


def test_upload_limits(sign_in, crescent):
    client = sign_in("verifier")
    assert client.post("/api/verifications", files={"file": ("x.pdf", b"not a pdf")}).status_code == 422
    assert client.post("/api/verifications", files={"file": ("x.pdf", b"%PDF-" + b"0" * 16 * 1024 * 1024)}).status_code == 413


def test_stored_pages_are_encrypted_and_expire(sign_in, db, crescent):
    from datetime import timedelta

    from app.config import get_settings

    upload(sign_in("verifier"), GENUINE)
    record = db.query(Verification).one()
    key = record.file_keys[0]
    path = get_settings().data_dir / "files" / key[:2] / key
    assert not path.read_bytes().startswith(b"\xff\xd8")
    record.created_at = now() - timedelta(days=91)
    db.commit()
    assert purge_expired(db) == 1
    assert not path.exists()


# --- blocklist, insight, oversight ------------------------------------------------------------------------


def test_blocklist_rules(sign_in, crescent):
    admin, registrar = sign_in("admin"), sign_in("registrar", crescent)
    issuer = {"kind": "issuer", "value": "Degree Mill International", "reason": "Not recognised"}
    assert registrar.post("/api/blocklist", json=issuer).status_code == 403
    assert admin.post("/api/blocklist", json=issuer).status_code == 201
    assert admin.post("/api/blocklist", json=issuer).status_code == 409
    assert admin.post("/api/blocklist", json=issuer | {"value": "crescent institute"}).status_code == 409
    assert (
        registrar.post("/api/blocklist", json={"kind": "serial", "value": "CI2025-4849", "reason": "Copied widely"}).status_code
        == 201
    )
    assert upload(registrar, GENUINE).json()["verdict"] == "needs_review"


def test_insights_spot_a_stolen_number(sign_in, crescent):
    admin = sign_in("admin")
    for name in ("RAJESH KUMAR(FAKE).pdf", "AMAN VERMA(FAKE).pdf", "ARUN KUMAR(FAKE) rejesh.pdf"):
        upload(admin, SAMPLES / "forged" / name)
    data = admin.get("/api/insights?days=7").json()
    assert data["totals"]["mismatch"] == 3
    assert data["reused_numbers"] == [{"serial": "CI2025-4849", "institution": "Crescent Institute", "forged_copies": 3}]
    assert data["mismatched_fields"][0] == {"field": "holder_name", "count": 3}
    assert sum(d["mismatch"] for d in data["daily"]) == 3
    assert sign_in("verifier").get("/api/insights").json()["totals"]["mismatch"] == 0


def test_activity_log(sign_in, db, crescent):
    registrar = sign_in("registrar", crescent)
    registrar.post("/api/registry/certificates", json=NEW)
    sign_in("verifier")
    actors = {a["actor"] for a in registrar.get("/api/audit").json()["items"]}
    assert actors == {registrar.email}
    assert db.query(AuditEntry).filter_by(action="certificate.added").count() == 1


def test_institution_code_is_fixed_once_printed(sign_in, db, crescent):
    admin = sign_in("admin")
    body = {"name": "Crescent Institute", "code": "CHANGED", "status": "active"}
    assert admin.put(f"/api/admin/institutions/{crescent.id}", json=body).status_code == 409
    assert "private" not in str(admin.get("/api/admin/institutions").json())
    assert db.query(Institution).one().code == "CRESCENT"


def test_errors_are_readable(sign_in):
    detail = sign_in("admin").post("/api/admin/institutions", json={"name": "X", "code": "lower"}).json()["detail"]
    assert isinstance(detail, str) and re.match(r"Name: ", detail)


def test_production_refuses_weak_settings():
    from pydantic import ValidationError

    from app.config import Settings

    with pytest.raises(ValidationError):
        Settings(env="production", master_key="short", base_url="https://x.test")
    with pytest.raises(ValidationError):
        Settings(env="production", master_key="k" * 40, base_url="http://x.test")


def test_saved_seal_exposes_a_rewritten_history(sign_in, db, crescent):
    client = sign_in("registrar", crescent)
    seal = client.post("/api/registry/integrity-check").json()["head"]
    client.post("/api/registry/certificates", json=NEW)
    assert client.post("/api/registry/integrity-check", json={"seal": seal}).json()["ok"] is True
    assert client.post("/api/registry/integrity-check", json={"seal": "0" * 63 + "1"}).json()["ok"] is False


def test_simultaneous_changes_keep_one_unbroken_history(sign_in, crescent):
    from concurrent.futures import ThreadPoolExecutor

    client = sign_in("registrar", crescent)
    add = lambda i: client.post("/api/registry/certificates", json=NEW | {"serial": f"CI2024-9{i:03}"}).status_code  # noqa: E731
    with ThreadPoolExecutor(8) as pool:
        assert set(pool.map(add, range(40))) == {201}
    result = client.post("/api/registry/integrity-check").json()
    assert (result["ok"], result["entries"]) == (True, 45)


def test_simultaneous_verifications_do_not_mix(sign_in, crescent):
    from concurrent.futures import ThreadPoolExecutor

    client = sign_in("verifier")
    files = [GENUINE, FORGED] * 4
    with ThreadPoolExecutor(8) as pool:
        verdicts = [r.json()["verdict"] for r in pool.map(lambda f: upload(client, f), files)]
    assert verdicts == ["authentic", "mismatch"] * 4
