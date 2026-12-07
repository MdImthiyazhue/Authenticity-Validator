FROM node:24-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY frontend/ ./
RUN npm run build

FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends libglib2.0-0 libgomp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /srv/backend
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt "psycopg[binary]"
COPY backend/ ./
COPY --from=web /web/dist /srv/frontend/dist
RUN useradd --create-home app && mkdir /srv/data && chown app /srv/data
USER app
ENV AV_ENV=production AV_DATA_DIR=/srv/data
VOLUME /srv/data
EXPOSE 8000
# One worker: rate limits are held in memory. --proxy-headers needs FORWARDED_ALLOW_IPS set to your proxy's address.
CMD ["sh", "-c", "python -m app.cli migrate && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers"]
