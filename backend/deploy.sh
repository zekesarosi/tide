#!/usr/bin/env bash
# Set up or update the backend in your Google Cloud project. Safe to run again: it updates what is there.
#   backend/deploy.sh PROJECT_ID [REGION]          needs gcloud, signed in, and billing on for the project
# Makes: a public-read bucket PROJECT_ID-feeds, a container job "tide-backend", a scheduler entry that starts it every
# 15 minutes, and two service accounts: one may write to the bucket, the other may only start the job.
# Commercial Open-Meteo use: put the key in Secret Manager as OPEN_METEO_API_KEY first, and it is passed to the job.
set -euo pipefail
P="${1:?project id}" R="${2:-us-west1}" HERE="$(cd "$(dirname "$0")" && pwd)"
B="$P-feeds" IMG="$R-docker.pkg.dev/$P/backend/tide-backend:$(date +%Y%m%d-%H%M%S)"
RUNNER="tide-backend@$P.iam.gserviceaccount.com" STARTER="tide-backend-start@$P.iam.gserviceaccount.com"
g() { gcloud --quiet --project "$P" "$@"; }

g services enable run.googleapis.com cloudbuild.googleapis.com cloudscheduler.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com
g artifacts repositories describe backend --location "$R" >/dev/null 2>&1 || g artifacts repositories create backend --repository-format docker --location "$R"
g storage buckets describe "gs://$B" >/dev/null 2>&1 || g storage buckets create "gs://$B" --location "$R" --uniform-bucket-level-access
for a in tide-backend tide-backend-start; do
    g iam service-accounts describe "$a@$P.iam.gserviceaccount.com" >/dev/null 2>&1 || { g iam service-accounts create "$a"; sleep 10; }
done
g storage buckets add-iam-policy-binding "gs://$B" --member "serviceAccount:$RUNNER" --role roles/storage.objectAdmin >/dev/null
g storage buckets add-iam-policy-binding "gs://$B" --member allUsers --role roles/storage.legacyObjectReader >/dev/null   # read a file, not list them

ctx="$(mktemp -d)"; trap 'rm -rf "$ctx"' EXIT
"$HERE/context.sh" "$ctx"
g builds submit "$ctx" --tag "$IMG" --timeout 30m

secret=()
if g secrets describe OPEN_METEO_API_KEY >/dev/null 2>&1; then
    g secrets add-iam-policy-binding OPEN_METEO_API_KEY --member "serviceAccount:$RUNNER" --role roles/secretmanager.secretAccessor >/dev/null
    secret=(--set-secrets OPEN_METEO_API_KEY=OPEN_METEO_API_KEY:latest)
fi
# No retries, and a limit just under the 15 minutes between ticks: two never run at once, and the next tick is the retry.
g run jobs deploy tide-backend --image "$IMG" --region "$R" --service-account "$RUNNER" --cpu 1 --memory 2Gi \
    --task-timeout 14m --max-retries 0 --set-env-vars "STORE=gs://$B" ${secret[@]+"${secret[@]}"}
g run jobs add-iam-policy-binding tide-backend --region "$R" --member "serviceAccount:$STARTER" --role roles/run.invoker >/dev/null
s=(--location "$R" --schedule "*/15 * * * *" --http-method POST --oauth-service-account-email "$STARTER"
   --uri "https://run.googleapis.com/v2/projects/$P/locations/$R/jobs/tide-backend:run")
if g scheduler jobs describe tide-backend-tick --location "$R" >/dev/null 2>&1; then g scheduler jobs update http tide-backend-tick "${s[@]}"
else g scheduler jobs create http tide-backend-tick "${s[@]}"; fi
g run jobs execute tide-backend --region "$R"
echo "Feeds: https://storage.googleapis.com/$B/v1/status.json"
