#!/usr/bin/env bash
# Set up or update the backend in your Google Cloud project. Safe to run again: it updates what is there.
#   backend/deploy.sh PROJECT_ID [REGION]          needs gcloud, signed in, and billing on for the project
# Makes: a public-read bucket PROJECT_ID-feeds, a container job "tide-backend", a scheduler entry that starts it every
# 15 minutes, and three service accounts: one may write to the bucket, one may only start the job, one builds the image.
# To keep another service's forecasts for comparison (jobs/compare.py), set COMPARE_URL to its API when running this: it makes a
# second, private bucket PROJECT_ID-private. Once on, later runs of this script keep it on.
# Commercial Open-Meteo use: put the key in Secret Manager as OPEN_METEO_API_KEY first, and it is passed to the job.
set -euo pipefail
P="${1:?project id}" R="${2:-us-west1}" HERE="$(cd "$(dirname "$0")" && pwd)"
B="$P-feeds" IMG="$R-docker.pkg.dev/$P/backend/tide-backend:$(date +%Y%m%d-%H%M%S)"
RUNNER="tide-backend@$P.iam.gserviceaccount.com" STARTER="tide-backend-start@$P.iam.gserviceaccount.com"
BUILDER="tide-backend-build@$P.iam.gserviceaccount.com"
g() { gcloud --quiet --project "$P" "$@"; }
retry() {       # a new API or account takes up to a minute or two to be known everywhere
    for i in 1 2 3 4 5 6; do
        if "$@" >/tmp/tide-deploy.log 2>&1; then return 0; fi
        echo "  not ready yet, trying again ($i)"; sleep 15
    done
    cat /tmp/tide-deploy.log >&2; return 1
}

echo "1/5 Turning on the services"
g services enable run.googleapis.com cloudbuild.googleapis.com cloudscheduler.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com
echo "2/5 Storage and accounts"
g artifacts repositories describe backend --location "$R" >/dev/null 2>&1 || retry g artifacts repositories create backend --repository-format docker --location "$R"
g storage buckets describe "gs://$B" >/dev/null 2>&1 || retry g storage buckets create "gs://$B" --location "$R" --uniform-bucket-level-access
for a in tide-backend tide-backend-start tide-backend-build; do
    g iam service-accounts describe "$a@$P.iam.gserviceaccount.com" >/dev/null 2>&1 || retry g iam service-accounts create "$a"
done
retry g storage buckets add-iam-policy-binding "gs://$B" --member "serviceAccount:$RUNNER" --role roles/storage.objectAdmin
retry g storage buckets add-iam-policy-binding "gs://$B" --member allUsers --role roles/storage.legacyObjectReader   # read a file, not list them
retry g projects add-iam-policy-binding "$P" --member "serviceAccount:$BUILDER" --role roles/cloudbuild.builds.builder --condition None

env="STORE=gs://$B"
COMPARE_URL="${COMPARE_URL:-$(g run jobs describe tide-backend --region "$R" --format json 2>/dev/null | python3 -c '
import json, sys
c = json.load(sys.stdin)["spec"]["template"]["spec"]["template"]["spec"]["containers"][0]
print(next((e["value"] for e in c.get("env", []) if e["name"] == "COMPARE_URL"), ""))' 2>/dev/null || true)}"
if [ -n "$COMPARE_URL" ]; then
    V="$P-private"
    g storage buckets describe "gs://$V" >/dev/null 2>&1 || retry g storage buckets create "gs://$V" --location "$R" --uniform-bucket-level-access --public-access-prevention
    retry g storage buckets add-iam-policy-binding "gs://$V" --member "serviceAccount:$RUNNER" --role roles/storage.objectAdmin
    env="$env,PRIVATE_STORE=gs://$V,COMPARE_URL=$COMPARE_URL"
fi

echo "3/5 Building the container (5 to 10 minutes)"
ctx="$(mktemp -d)"; trap 'rm -rf "$ctx" "${log:-}"' EXIT
"$HERE/context.sh" "$ctx"
cat >"$ctx/cloudbuild.yaml" <<Y
steps: [{name: gcr.io/cloud-builders/docker, args: [build, -t, "$IMG", .]}]
images: ["$IMG"]
serviceAccount: projects/$P/serviceAccounts/$BUILDER
options: {logging: CLOUD_LOGGING_ONLY}
timeout: 1800s
Y
log="$(mktemp)" built=
for i in 1 2 3 4 5 6; do
    if g builds submit "$ctx" --config "$ctx/cloudbuild.yaml" 2>&1 | tee "$log"; then built=1; break; fi
    # Refused before it started: usually accounts made a minute ago that Google doesn't know everywhere yet. A build that
    # ran and failed is a real error.
    grep -qE "PERMISSION_DENIED|NOT_FOUND|does not have permission|does not exist" "$log" || exit 1
    [ "$i" = 6 ] || { echo "Google isn't ready to build yet. Trying again in 40 seconds ($i of 5)"; sleep 40; }
done
if [ -z "$built" ]; then
    echo "Google still refuses to build here. Setting up everything else; GitHub will build it instead."
    IMG=us-docker.pkg.dev/cloudrun/container/job       # Google's sample job, until GitHub deploys ours
    if old="$(g run jobs describe tide-backend --region "$R" --format 'value(spec.template.spec.template.spec.containers[0].image)' 2>/dev/null)" && [ -n "$old" ]; then IMG="$old"; fi
fi
echo "4/5 The job and its schedule"

secret=()
if g secrets describe OPEN_METEO_API_KEY >/dev/null 2>&1; then
    g secrets add-iam-policy-binding OPEN_METEO_API_KEY --member "serviceAccount:$RUNNER" --role roles/secretmanager.secretAccessor >/dev/null
    secret=(--set-secrets OPEN_METEO_API_KEY=OPEN_METEO_API_KEY:latest)
fi
# No retries, and a limit just under the 15 minutes between ticks: two never run at once, and the next tick is the retry.
g run jobs deploy tide-backend --image "$IMG" --region "$R" --service-account "$RUNNER" --cpu 1 --memory 2Gi \
    --task-timeout 14m --max-retries 0 --set-env-vars "$env" ${secret[@]+"${secret[@]}"}
retry g run jobs add-iam-policy-binding tide-backend --region "$R" --member "serviceAccount:$STARTER" --role roles/run.invoker
s=(--location "$R" --schedule "*/15 * * * *" --http-method POST --oauth-service-account-email "$STARTER"
   --uri "https://run.googleapis.com/v2/projects/$P/locations/$R/jobs/tide-backend:run")
if g scheduler jobs describe tide-backend-tick --location "$R" >/dev/null 2>&1; then g scheduler jobs update http tide-backend-tick "${s[@]}"
else g scheduler jobs create http tide-backend-tick "${s[@]}"; fi
if [ -z "$built" ]; then
    echo
    echo "Everything is ready except the program itself. Now run: backend/connect-github.sh $P"
    exit 0
fi
echo "5/5 First run (up to 5 minutes)"
g run jobs execute tide-backend --region "$R" --wait || echo "The first run reported a problem; the table below shows which feed."
U="https://storage.googleapis.com/$B"
curl -fsS "$U/v1/status.json" | python3 -c '
import json, sys
print()
for name, j in json.load(sys.stdin)["jobs"].items():
    print("  %-9s %s" % (name, "ok, data from " + j["data"] if j["made"] and not j["late"] else "NOT PUBLISHED YET"))'
echo
echo "Feeds are at $U/v1/   (status: $U/v1/status.json)"
