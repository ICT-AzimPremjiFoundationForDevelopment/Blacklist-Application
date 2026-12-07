# Shared settings for bootstrap.sh and deploy.sh. Edit the first block, then
# leave the rest alone. Nothing in this file is secret: passwords and the Entra
# client secret go to Secret Manager, never here.

# --- fill these in ----------------------------------------------------------
PROJECT_ID="${PROJECT_ID:-CHANGE-ME}"
# Mumbai. Keeps applicant data in India and latency low for an IST team.
REGION="${REGION:-asia-south1}"

# From the Entra app registration (Overview page). Not secret.
ENTRA_TENANT_ID="${ENTRA_TENANT_ID:-}"
ENTRA_CLIENT_ID="${ENTRA_CLIENT_ID:-}"
# Security group OBJECT IDS, not display names.
ENTRA_GROUP_BLACKLIST_OWNER="${ENTRA_GROUP_BLACKLIST_OWNER:-}"
ENTRA_GROUP_ADMISSION_TEAM="${ENTRA_GROUP_ADMISSION_TEAM:-}"

# --- derived names (change only if you need different ones) -----------------
APP=namematch
AR_REPO=namematch                       # Artifact Registry repository
SQL_INSTANCE=namematch-pg
SQL_DB=namematch
SQL_USER=namematch
# db-custom-1-3840 = 1 vCPU / 3.75 GB, dedicated core. Enough for a team-sized
# review app; db-g1-small is cheaper but shared-core and not SLA-covered.
SQL_TIER=db-custom-1-3840
BUCKET="${PROJECT_ID}-namematch-uploads"
RUN_SA_NAME=namematch-run
RUN_SA="${RUN_SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

SERVICE=namematch                       # API + web app
WORKER=namematch-worker                 # scoring worker pool
MIGRATE_JOB=namematch-migrate           # alembic upgrade head
CYCLE_JOB=namematch-cycle               # new review round (run on request)

SECRET_DB_URL=namematch-database-url
SECRET_SESSION=namematch-session-secret
SECRET_ENTRA=namematch-entra-client-secret

SQL_CONN="${PROJECT_ID}:${REGION}:${SQL_INSTANCE}"
IMAGE_BASE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${AR_REPO}/app"

if [ "$PROJECT_ID" = "CHANGE-ME" ]; then
  echo "Set PROJECT_ID in deploy/config.sh (or export it) first." >&2
  exit 2
fi
