@echo off
rem Sets everything up the first time, then runs the app at http://localhost:8000
setlocal
cd /d "%~dp0"

if not exist backend\.venv\Scripts\python.exe (
  echo Setting up Python packages. This takes a few minutes the first time.
  python -m venv backend\.venv || goto :failed
  backend\.venv\Scripts\python -m pip install --disable-pip-version-check -q -r backend\requirements.txt || goto :failed
)
if not exist frontend\dist\index.html (
  echo Building the web app.
  pushd frontend
  call npm ci --no-fund --no-audit || (popd & goto :failed)
  call npm run build || (popd & goto :failed)
  popd
)

cd backend
.venv\Scripts\python -m app.cli migrate || goto :failed
echo.
echo Open http://localhost:8000   (press Ctrl+C here to stop)
.venv\Scripts\python -m uvicorn app.main:app --port 8000
exit /b 0

:failed
echo.
echo Setup stopped because of the error above. Python 3.11 or newer and Node 20.19 or newer are required.
exit /b 1
