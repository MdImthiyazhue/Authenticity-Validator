# Authenticity Validator

A web app that checks academic certificates against the records of the institution that issued them.

Upload a certificate as a PDF, scan or phone photo. The app reads it, finds the official record, compares every detail, and marks
what it found on the document itself. Institutions keep their records in the app and can issue certificates with a signed QR code.

![A forged certificate. The name is marked in red because it differs from the official record](docs/images/result.jpg)

Originally a Smart India Hackathon 2025 project (problem statement SIH25029, *Authenticity Validator for Academia*), since rebuilt.
The hackathon prototype is in [`legacy/`](legacy).

**Contents:** [Features](#features) · [Getting started](#getting-started) · [How a verdict is reached](#how-a-verdict-is-reached) ·
[Architecture](#architecture) · [Accuracy](#measured-accuracy) · [Limits](#known-limits) · [Security](#security) ·
[Going live](#going-live) · [API](#connecting-other-systems) · [Development](#development)

## Features

- **Verification** of PDFs, scans and photos, one at a time or in bulk, with a downloadable report
- **Official registry** for each institution, with Excel and CSV import, corrections and revocation
- **Certificate issuing** with a QR code that only the institution can sign
- **Seal and signature comparison** against a genuine specimen
- **Review desk** where institutions settle unclear cases
- **Tamper-evident history** that exposes changes made directly in the database
- **Forgery insights**, such as one real certificate number appearing on several fakes
- **API keys** for student information systems and HR software

| Overview | Importing records |
| --- | --- |
| ![Results over time and reused certificate numbers](docs/images/overview.jpg) | ![Import preview listing rows with problems](docs/images/import.jpg) |

<details>
<summary>What someone sees after scanning a certificate's QR code</summary>

<img src="docs/images/scan.jpg" alt="Signed certificate details on a phone" width="300">

</details>

**Built with** Python, FastAPI, SQLAlchemy, RapidOCR, OpenCV, React and TypeScript.

## Getting started

You need [Python](https://www.python.org/downloads/) 3.11 or newer and [Node.js](https://nodejs.org/) 20.19 or newer.

### Windows

```
git clone https://github.com/MdImthiyazhue/Authenticity-Validator.git
cd Authenticity-Validator
.\start.cmd
```

The first run installs everything, then serves the app at http://localhost:8000. Stop it with Ctrl+C.

### macOS and Linux

These steps do the same as `start.cmd`, but have not been tested. Development has been on Windows.

```
python3 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements.txt
(cd frontend && npm ci && npm run build)
cd backend
.venv/bin/python -m app.cli migrate
.venv/bin/python -m uvicorn app.main:app --port 8000
```

The commands below are for Windows. Elsewhere, use `.venv/bin/` in place of `.\.venv\Scripts\`.

### Try it with sample data

```
cd backend
.\.venv\Scripts\python -m app.cli demo
```

Demo sign-in details are at the top of [`backend/app/demo.py`](backend/app/demo.py). Then upload files from [`samples/`](samples):

| Folder | What happens |
| --- | --- |
| `samples/genuine` | Confirmed |
| `samples/forged` | Rejected. Most reuse a real certificate's number with another name |
| `samples/unregistered` | Can't be verified, because the institution isn't registered |

### Or start with your own data

```
cd backend
.\.venv\Scripts\python -m app.cli create-admin
```

Then sign in, add an institution, and add its registrar under People.

## How a verdict is reached

| Verdict | Meaning |
| --- | --- |
| Confirmed | The number is on record, the name matches, and so does everything else that could be read |
| Doesn't match | The number is real but a detail differs, the QR signature is forged, or the file or issuer is blocklisted |
| Not on record | The institution has no such number |
| Revoked | Issued, then withdrawn |
| Needs review | Close but not exact, or a seal, signature or line of text looks altered. Goes to the institution |
| Can't verify | The institution isn't registered, or the file can't be read |

Three rules sit behind this:

1. **Only the registry can confirm a certificate.** There is no "87% genuine" score. The prototype had one, and it ended up
   adding a forged certificate to its own trusted set.
2. **Image analysis can raise doubt, never settle it.** It can send a certificate to a person. It can't approve or reject one.
3. **Verifiers learn whether details match, not what the record says.** Only the issuing institution and platform
   administrators see recorded values.

## Who does what

- **Anyone** can check a file, look up a number together with its holder's name, or scan a QR code. Public uploads aren't stored.
- **Verifiers** (employers, agencies) check files in bulk, keep a history, download reports and ask institutions to confirm.
- **Registrars** import records from Excel or CSV, issue, correct and revoke certificates, mark genuine seals and signatures,
  and decide reviews. They see only their own institution.
- **Administrators** approve people and institutions, maintain the blocklist, and see activity and forgery patterns.

There is no email sending. Administrators pass on password links themselves.

## Architecture

```mermaid
flowchart LR
    U[Uploaded file] --> D[Render pages]
    D --> O[OCR and field extraction]
    D --> Q[QR signature check]
    D --> F[File and image checks]
    O --> V{Verdict rules}
    Q --> V
    F -- doubt only --> V
    R[(Institution's registry)] --> V
    L[(Signed history)] -- is the record intact? --> V
    V --> A[Verdict and evidence]
    V -- unclear --> H[Institution's review desk]
```

```
backend/
  app/
    services/       reading, matching, forensics, registry, PDFs; verify.py holds the verdict rules
    routers/        HTTP API
    models.py       database tables
    cli.py          setup and maintenance commands
  benchmarks/       accuracy measurements
  migrations/       database schema versions
  tests/            automated tests, using the files in samples/
frontend/
  src/              React web app
samples/            genuine, forged and unregistered certificates
docs/images/        screenshots
legacy/             the hackathon prototype
```

## Measured accuracy

Run these yourself from `backend/`:

```
.\.venv\Scripts\python -m benchmarks.photo_benchmark
.\.venv\Scripts\python -m benchmarks.forgery_benchmark
```

**Verdicts on bad photos.** 14 certificates, each damaged 10 ways (tilted, sideways, upside down, shrunk, blurred): 140 checks,
0 wrong verdicts. Badly blurred ones went to review instead of getting a guess. This is a small set that mostly shares one design,
so test with your own certificates before relying on it.

**Edited-text detection.** On 60 generated certificates with one line replaced:

| File | Flagged |
| --- | --- |
| Unedited scans, original and re-saved | 0 of 120 |
| Edited, saved as PNG or high-quality JPEG | 95% |
| Edited, re-saved at JPEG quality 85 | 32% |
| Edited, re-saved at JPEG quality 75 | 20% |

It misses most edits once a file has been compressed again, which messaging apps do. That is why it is only supporting evidence.

## Known limits

- It reads English and other Latin text. Hindi and regional scripts aren't supported yet.
- It only knows institutions that have registered. It isn't connected to DigiLocker, NAD or any government database.
- A genuine certificate presented by the wrong person still passes. Check identity separately.
- Signatures made by hand vary, so only printed marks can be compared.
- Edits to details the institution hasn't recorded (a grade, for example) can't be confirmed. The result says so.

## Security

- Each institution has its own Ed25519 key, which signs its QR codes and its record history.
- Every record change is linked to the one before it. Changes made directly in the database are detected, both at
  verification and by **Check integrity**. Save the "latest seal" elsewhere now and then to detect a fully rewritten history.
- Signing keys and stored uploads are encrypted with the master key. Uploads are deleted after 90 days.
- Passwords use Argon2. Sign-in and public checks are rate limited.
- Documents are read on this machine and never sent to another service.

## Going live

Copy `backend/.env.example` to `backend/.env` and set:

- `AV_ENV=production`
- `AV_MASTER_KEY`: a long random value. **Back it up separately.** Without it, signing keys and uploads can't be recovered.
- `AV_BASE_URL`: the public https address. It is printed inside every QR code, so decide it before issuing certificates.

Put it behind a web server that provides HTTPS, run a single process, and back up the database and `data/` together. A
`Dockerfile` is included, and `AV_DATABASE_URL` accepts PostgreSQL, but neither has been tested yet.

Before handling real student data, get an independent security review and check your duties under India's Digital Personal Data
Protection Act.

## Connecting other systems

Create a key under Account, then send new awards as they happen. Repeating a request is safe.

```
curl -X POST https://your-address/api/registry/records \
  -H "X-API-Key: av_..." -H "Content-Type: application/json" \
  -d '{"records": [{"serial": "CI2026-00001", "holder_name": "Asha Rao", "course": "B.Sc. Physics", "award_year": 2026}]}'
```

`POST /api/verifications` checks a file the same way. The full reference is at `/api/docs`.

## Development

```
cd backend
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\ruff check .
```

For live reloading, run `npm run dev` in `frontend/` while the app is running, and open http://localhost:5173.
After changing a database model, run `.\.venv\Scripts\python -m alembic revision --autogenerate -m "what changed"`.
