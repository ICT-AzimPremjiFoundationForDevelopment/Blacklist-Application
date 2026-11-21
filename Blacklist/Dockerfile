# One image, three uses on Cloud Run -- only the command differs:
#
#   API + web app (service)   default CMD below
#   scoring worker            python -m api.worker
#   migrations (job)          alembic upgrade head
#
# Build:  docker build -t namematch \
#           --build-arg VITE_FEATURE_RUNS=0 \
#           --build-arg VITE_FEATURE_BULK_PASS_BLACKLIST=1 .

# --- 1. the React app ------------------------------------------------------
FROM node:20-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
# Vite bakes VITE_* into the bundle at build time; they cannot be changed by
# Cloud Run env vars later. Keep VITE_FEATURE_BULK_PASS_BLACKLIST in step
# with NAMEMATCH_BULK_PASS_BLACKLIST on the API, which enforces it.
ARG VITE_FEATURE_RUNS=0
ARG VITE_FEATURE_BULK_PASS_BLACKLIST=1
ENV VITE_API_MOCK=0 \
    VITE_FEATURE_RUNS=${VITE_FEATURE_RUNS} \
    VITE_FEATURE_BULK_PASS_BLACKLIST=${VITE_FEATURE_BULK_PASS_BLACKLIST}
RUN rm -f tsconfig.tsbuildinfo && npm run build

# --- 2. the API ------------------------------------------------------------
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY pyproject.toml alembic.ini ./
COPY namematch ./namematch
COPY api ./api
# Editable, so the code runs from /app rather than site-packages and the
# built web app below is found at its project-relative path (web/dist).
RUN pip install -e ".[api,gcp,postgres]"
COPY --from=web /web/dist ./web/dist

# Never run as root. NAMEMATCH_ROOT is where the engine writes its working
# files (Results/): it is the only writable directory, and on Cloud Run it does
# NOT survive a restart. Deployed, NAMEMATCH_DATABASE_URL must point at
# Postgres -- the default SQLite file would live here and be lost with it.
RUN useradd --system --uid 10001 --home-dir /app app \
    && mkdir -p /app/data \
    && chown app /app/data
USER app

ENV NAMEMATCH_ROOT=/app/data \
    NAMEMATCH_SESSION_COOKIE_SECURE=1 \
    PORT=8080
EXPOSE 8080

# --proxy-headers: Cloud Run terminates TLS and forwards plain http with
# X-Forwarded-Proto: https. Without trusting that header the app believes it
# is on http, and the Entra redirect URI it builds (/api/auth/callback) comes
# out as http:// -- which Entra refuses. Only Cloud Run's front end can reach
# the container, so trusting all forwarders is safe here.
CMD exec uvicorn api.main:app --host 0.0.0.0 --port "${PORT}" \
    --proxy-headers --forwarded-allow-ips="*"
