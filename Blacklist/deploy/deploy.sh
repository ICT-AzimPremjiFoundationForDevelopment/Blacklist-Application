#!/usr/bin/env bash
# Build the image, migrate the database, then roll out the web service and the
# scoring worker. Run from the Blacklist/ folder:  bash deploy/deploy.sh
#
# Re-run for every release. Optional: IMAGE=<existing tag> bash deploy/deploy.sh
# skips the build and deploys that image (e.g. to roll back).
set -euo pipefail
cd "$(dirname "$0")/.."
source deploy/config.sh

for v in ENTRA_TENANT_ID ENTRA_CLIENT_ID ENTRA_GROUP_BLACKLIST_OWNER ENTRA_GROUP_ADMISSION_TEAM; do
  [ -n "${!v}" ] || { echo "Set $v in deploy/config.sh first." >&2; exit 2; }
done
gcloud config set project "$PROJECT_ID" >/dev/null

# --- 1. build ---------------------------------------------------------------
# Cloud Build, so no local Docker is needed. .gcloudignore keeps workbooks and
# databases out of the uploaded source. VITE_* flags use the Dockerfile
# defaults (runs screen off, bulk pass on Blacklist matches on).
if [ -z "${IMAGE:-}" ]; then
  IMAGE="${IMAGE_BASE}:$(date +%Y%m%d-%H%M%S)"
  echo "== Building $IMAGE"
  gcloud builds submit --region "$REGION" --tag "$IMAGE" .
fi

# --- shared runtime configuration --------------------------------------------
ENV_FILE=$(mktemp)
trap 'rm -f "$ENV_FILE"' EXIT
cat >"$ENV_FILE" <<EOF
NAMEMATCH_DEBUG: "0"
NAMEMATCH_AUTH_PROVIDER: "entra"
NAMEMATCH_SESSION_COOKIE_SECURE: "1"
NAMEMATCH_ENTRA_TENANT_ID: "${ENTRA_TENANT_ID}"
NAMEMATCH_ENTRA_CLIENT_ID: "${ENTRA_CLIENT_ID}"
NAMEMATCH_ENTRA_GROUP_BLACKLIST_OWNER: "${ENTRA_GROUP_BLACKLIST_OWNER}"
NAMEMATCH_ENTRA_GROUP_ADMISSION_TEAM: "${ENTRA_GROUP_ADMISSION_TEAM}"
NAMEMATCH_STORAGE_BACKEND: "gcs"
NAMEMATCH_STORAGE_GCS_BUCKET: "${BUCKET}"
NAMEMATCH_STORAGE_GCS_PREFIX: "uploads"
NAMEMATCH_BULK_PASS_BLACKLIST: "1"
NAMEMATCH_TIMEZONE: "Asia/Kolkata"
# Cloud Run refuses HTTP/1 request bodies over 32 MiB before the app sees
# them. Capping below that gives users the app's own "file too large" message.
NAMEMATCH_MAX_UPLOAD_MB: "30"
EOF
SECRETS="NAMEMATCH_DATABASE_URL=${SECRET_DB_URL}:latest,NAMEMATCH_SESSION_SECRET=${SECRET_SESSION}:latest,NAMEMATCH_ENTRA_CLIENT_SECRET=${SECRET_ENTRA}:latest"
COMMON=(--image "$IMAGE" --region "$REGION" --service-account "$RUN_SA"
        --env-vars-file "$ENV_FILE" --set-secrets "$SECRETS")

# --- 2. migrate ---------------------------------------------------------------
echo "== Migrating database"
gcloud run jobs deploy "$MIGRATE_JOB" "${COMMON[@]}" \
  --set-cloudsql-instances "$SQL_CONN" \
  --command alembic --args upgrade,head \
  --max-retries 0 --task-timeout 15m --memory 1Gi
gcloud run jobs execute "$MIGRATE_JOB" --region "$REGION" --wait

# --- 3. web service -----------------------------------------------------------
# --no-invoker-iam-check: anyone can reach the page, and the app itself
# demands Entra sign-in for everything under /api. It avoids an allUsers IAM
# binding, which domain-restricted-sharing org policies usually forbid.
# 2 GiB: GCS downloads land in /tmp, which on Cloud Run is memory.
echo "== Deploying web service"
gcloud run deploy "$SERVICE" "${COMMON[@]}" \
  --add-cloudsql-instances "$SQL_CONN" \
  --no-invoker-iam-check --ingress all \
  --port 8080 --cpu 1 --memory 2Gi --timeout 300 \
  --min-instances 0 --max-instances 4 --concurrency 40

# --- 4. scoring worker --------------------------------------------------------
# Exactly one always-on instance polling the jobs table. Replacing it stops the
# old one. A run in progress at that moment is NOT finished: it stays
# 'running' until worker.py's 6-hour stale cutoff, blocking a resubmit of that
# file and a new review round meanwhile. Deploy when nobody is scoring.
echo "== Deploying scoring worker"
gcloud run worker-pools deploy "$WORKER" "${COMMON[@]}" \
  --add-cloudsql-instances "$SQL_CONN" \
  --command python --args=-m,api.worker \
  --instances 1 --cpu 2 --memory 4Gi

# --- 5. review-round job (defined, not run) -----------------------------------
gcloud run jobs deploy "$CYCLE_JOB" "${COMMON[@]}" \
  --set-cloudsql-instances "$SQL_CONN" \
  --command python --args=-m,api.cycle,status \
  --max-retries 0 --task-timeout 10m --memory 1Gi >/dev/null

URL=$(gcloud run services describe "$SERVICE" --region "$REGION" --format 'value(status.url)')
echo
echo "Deployed $IMAGE"
echo "  App:     $URL"
echo "  Health:  $URL/api/health"
echo "  Entra redirect URI must be: $URL/api/auth/callback"
