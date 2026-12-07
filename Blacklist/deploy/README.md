# Deploying to Google Cloud

Cloud Run (web app + API service, scoring worker pool, migration job),
Cloud SQL for PostgreSQL 16, a GCS bucket for uploads, and Secret Manager.
Region `asia-south1` (Mumbai) by default.

| Piece | Resource | Notes |
|---|---|---|
| Web app + API | Cloud Run service `namematch` | scales 0–4; Entra sign-in is enforced by the app |
| Scoring worker | Cloud Run worker pool `namematch-worker` | 1 instance, always on |
| Migrations | Cloud Run job `namematch-migrate` | run by `deploy.sh` before each rollout |
| New review round | Cloud Run job `namematch-cycle` | run only when the Admission Team asks |
| Database | Cloud SQL `namematch-pg` | private to IAM-authorised connectors; daily backups + PITR, 14 kept |
| Uploads | `gs://<project>-namematch-uploads` | uniform access, public access blocked |
| Secrets | `namematch-database-url`, `namematch-session-secret`, `namematch-entra-client-secret` | readable only by the runtime service account |

## Prerequisites

1. A GCP project with billing, and an account with Owner (or Editor +
   Security Admin) on it.
2. The Google Cloud CLI. On Windows: `winget install Google.CloudSDK`, then
   open a new **Git Bash** and run `gcloud auth login`.
3. The Entra app registration: tenant id, client id, a client secret, and the
   object ids of the two security groups.

## First deployment

From the `Blacklist/` folder, in Git Bash:

```bash
# 1. Set PROJECT_ID (and REGION if not Mumbai) in deploy/config.sh
bash deploy/bootstrap.sh        # ~15 min; asks for the Entra client secret once

# 2. Put the four ENTRA_* values in deploy/config.sh
# 3. In Entra > App registration > Authentication > Web, add the redirect URI
#    bootstrap.sh printed: https://namematch-<number>.<region>.run.app/api/auth/callback
bash deploy/deploy.sh           # build, migrate, deploy service + worker
```

Then open the printed URL, sign in with a Blacklist Owner account and with an
Admission Team account, and check `<url>/api/health` reports
`"auth_provider": "entra", "storage_backend": "gcs"`. This is the first time
the Entra path runs against a real tenant: confirm both roles arrive, and test
a user who is in neither group (should be refused with `no_role`).

## Every release

```bash
bash deploy/deploy.sh                        # build + migrate + roll out
IMAGE=<previous tag> bash deploy/deploy.sh   # roll back to an earlier image
```

Deploy when no screening is running (see the worker note in `deploy.sh`).
A migration that is not backward compatible makes a rollback need a database
restore too; Cloud SQL point-in-time recovery covers 7 days.

## Operations

```bash
# Logs
gcloud run services logs read namematch --region asia-south1 --limit 100
gcloud beta run worker-pools logs read namematch-worker --region asia-south1 --limit 100

# Start a new review round (IT; same checks as api/cycle.py)
gcloud run jobs execute namematch-cycle --region asia-south1 --wait \
  --args=-m,api.cycle,start,--reason,"2027 admissions",--email,it.person@example.org,--yes

# Rotate the Entra client secret
printf '%s' 'NEW-VALUE' | gcloud secrets versions add namematch-entra-client-secret --data-file -
bash deploy/deploy.sh   # or redeploy service + worker so they pick up :latest
```

## Limits worth knowing

- **Uploads are capped at 30 MB.** Cloud Run rejects request bodies over
  32 MiB before the app sees them, so `NAMEMATCH_MAX_UPLOAD_MB=30`.
- **`VITE_*` flags are baked in at build time.** `deploy.sh` builds with the
  Dockerfile defaults. To change one, build with a `cloudbuild.yaml` passing
  `--build-arg`.
- **Custom domain.** The run.app URL works as-is. For a friendly hostname, put
  a global external Application Load Balancer in front (Cloud Run domain
  mapping is not available in asia-south1), then update the Entra redirect URI.
