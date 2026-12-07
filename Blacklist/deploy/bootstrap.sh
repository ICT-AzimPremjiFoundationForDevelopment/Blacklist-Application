#!/usr/bin/env bash
# One-time setup of the GCP project. Safe to re-run: every step skips what
# already exists. Run from the Blacklist/ folder:  bash deploy/bootstrap.sh
set -euo pipefail
cd "$(dirname "$0")/.."
source deploy/config.sh

gcloud config set project "$PROJECT_ID" >/dev/null
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')

exists() { "$@" >/dev/null 2>&1; }

echo "== 1. APIs"
gcloud services enable \
  run.googleapis.com sqladmin.googleapis.com artifactregistry.googleapis.com \
  cloudbuild.googleapis.com secretmanager.googleapis.com storage.googleapis.com \
  iam.googleapis.com

echo "== 2. Artifact Registry"
exists gcloud artifacts repositories describe "$AR_REPO" --location "$REGION" ||
  gcloud artifacts repositories create "$AR_REPO" \
    --repository-format docker --location "$REGION" \
    --description "Applicant screening images"

echo "== 3. Runtime service account"
exists gcloud iam service-accounts describe "$RUN_SA" ||
  gcloud iam service-accounts create "$RUN_SA_NAME" \
    --display-name "Applicant screening (Cloud Run runtime)"
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member "serviceAccount:$RUN_SA" --role roles/cloudsql.client \
  --condition None >/dev/null

# Cloud Build in newer projects runs as the Compute default service account,
# which no longer gets write access to Artifact Registry automatically.
BUILD_SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
for role in roles/artifactregistry.writer roles/logging.logWriter roles/storage.objectViewer; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member "serviceAccount:$BUILD_SA" --role "$role" --condition None >/dev/null
done

echo "== 4. Upload bucket"
exists gcloud storage buckets describe "gs://$BUCKET" ||
  gcloud storage buckets create "gs://$BUCKET" --location "$REGION" \
    --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" \
  --member "serviceAccount:$RUN_SA" --role roles/storage.objectAdmin >/dev/null

echo "== 5. Cloud SQL (this step takes ~10 minutes the first time)"
if ! exists gcloud sql instances describe "$SQL_INSTANCE"; then
  # --edition enterprise: Postgres 16 otherwise defaults to Enterprise Plus,
  # which does not offer small tiers. No authorized networks are added, so the
  # public IP accepts only IAM-authenticated connector traffic (Cloud Run's
  # socket, Cloud SQL Auth Proxy).
  gcloud sql instances create "$SQL_INSTANCE" \
    --database-version POSTGRES_16 --edition enterprise \
    --tier "$SQL_TIER" --region "$REGION" --availability-type zonal \
    --storage-type SSD --storage-size 10 --storage-auto-increase \
    --backup-start-time 20:30 --enable-point-in-time-recovery \
    --retained-backups-count 14 --deletion-protection \
    --ssl-mode ENCRYPTED_ONLY
fi
exists gcloud sql databases describe "$SQL_DB" --instance "$SQL_INSTANCE" ||
  gcloud sql databases create "$SQL_DB" --instance "$SQL_INSTANCE"

secret_exists() { exists gcloud secrets describe "$1"; }
grant_secret() {
  gcloud secrets add-iam-policy-binding "$1" \
    --member "serviceAccount:$RUN_SA" --role roles/secretmanager.secretAccessor >/dev/null
}

echo "== 6. Database user + connection-URL secret"
if ! secret_exists "$SECRET_DB_URL"; then
  # Hex, so it needs no URL-escaping inside the connection string.
  DB_PASSWORD=$(openssl rand -hex 24)
  if exists gcloud sql users describe "$SQL_USER" --instance "$SQL_INSTANCE"; then
    gcloud sql users set-password "$SQL_USER" --instance "$SQL_INSTANCE" --password "$DB_PASSWORD"
  else
    gcloud sql users create "$SQL_USER" --instance "$SQL_INSTANCE" --password "$DB_PASSWORD"
  fi
  printf 'postgresql+psycopg://%s:%s@/%s?host=/cloudsql/%s' \
    "$SQL_USER" "$DB_PASSWORD" "$SQL_DB" "$SQL_CONN" |
    gcloud secrets create "$SECRET_DB_URL" --replication-policy automatic --data-file -
  unset DB_PASSWORD
fi
grant_secret "$SECRET_DB_URL"

echo "== 7. Session secret"
secret_exists "$SECRET_SESSION" ||
  openssl rand -hex 32 | tr -d '\n' |
    gcloud secrets create "$SECRET_SESSION" --replication-policy automatic --data-file -
grant_secret "$SECRET_SESSION"

echo "== 8. Entra client secret"
if ! secret_exists "$SECRET_ENTRA"; then
  read -r -s -p "Paste the Entra client secret VALUE (input hidden): " ENTRA_SECRET; echo
  [ -n "$ENTRA_SECRET" ] || { echo "empty secret; aborting" >&2; exit 1; }
  printf '%s' "$ENTRA_SECRET" |
    gcloud secrets create "$SECRET_ENTRA" --replication-policy automatic --data-file -
  unset ENTRA_SECRET
fi
grant_secret "$SECRET_ENTRA"

echo
echo "Bootstrap done. Next: fill the ENTRA_* values in deploy/config.sh, then"
echo "  bash deploy/deploy.sh"
echo "The app URL will be: https://${SERVICE}-${PROJECT_NUMBER}.${REGION}.run.app"
echo "Register this redirect URI in Entra (Web platform):"
echo "  https://${SERVICE}-${PROJECT_NUMBER}.${REGION}.run.app/api/auth/callback"
