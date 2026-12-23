#!/usr/bin/env bash
# One-time: let this repository's "Backend" GitHub workflow deploy to your Google Cloud project, with no stored key.
#   backend/connect-github.sh [PROJECT_ID]      after backend/setup.sh has worked; safe to run again
# Google will accept only: this repository (by its permanent number), the file .github/workflows/backend.yml, and pushes
# or manual runs on main or claude/ branches. Pull requests, so other people's code, are refused. What it gets can
# replace the backend's program and read its logs; it can't touch billing, other projects or who has access.
# To undo: gcloud iam service-accounts delete tide-backend-deploy@PROJECT_ID.iam.gserviceaccount.com --project PROJECT_ID
set -euo pipefail
REPO=zekesarosi/tide REPO_ID=1442387711 R="${REGION:-us-west1}"
P="${1:-}"
if [ -z "$P" ]; then
    P="$(gcloud projects list --filter 'projectId:tide-backend-*' --format 'value(projectId)')"
    [ -n "$P" ] && [ "$(wc -l <<<"$P")" -eq 1 ] || { echo "Say which project: backend/connect-github.sh PROJECT_ID"; echo "$P"; exit 1; }
fi
g() { gcloud --quiet --project "$P" "$@"; }
retry() {
    for i in 1 2 3 4 5 6; do
        if "$@" >/tmp/tide-connect.log 2>&1; then return 0; fi
        echo "  not ready yet, trying again ($i)"; sleep 15
    done
    cat /tmp/tide-connect.log >&2; return 1
}
g run jobs describe tide-backend --region "$R" >/dev/null 2>&1 || { echo "There is no backend in $P yet. Run: backend/setup.sh $P"; exit 1; }
NUM="$(gcloud projects describe "$P" --format 'value(projectNumber)')"
D="tide-backend-deploy@$P.iam.gserviceaccount.com"
echo "Connecting github.com/$REPO to the project $P"

echo "1/3 An account for deploys"
g services enable iam.googleapis.com iamcredentials.googleapis.com sts.googleapis.com logging.googleapis.com
g iam service-accounts describe "$D" >/dev/null 2>&1 || retry g iam service-accounts create tide-backend-deploy
for role in roles/run.developer roles/logging.viewer; do
    retry g projects add-iam-policy-binding "$P" --member "serviceAccount:$D" --role "$role" --condition None
done
retry g artifacts repositories add-iam-policy-binding backend --location "$R" --member "serviceAccount:$D" --role roles/artifactregistry.writer
retry g iam service-accounts add-iam-policy-binding "tide-backend@$P.iam.gserviceaccount.com" --member "serviceAccount:$D" --role roles/iam.serviceAccountUser

echo "2/3 Trust in this repository's workflow"
W=(--location global)
g iam workload-identity-pools describe github "${W[@]}" >/dev/null 2>&1 || retry g iam workload-identity-pools create github "${W[@]}" --display-name GitHub
W+=(--workload-identity-pool github)
rule="assertion.repository_id == '$REPO_ID' && assertion.workflow_ref.startsWith('$REPO/.github/workflows/backend.yml@')"
rule="$rule && assertion.event_name in ['push', 'workflow_dispatch']"
rule="$rule && (assertion.ref == 'refs/heads/main' || assertion.ref.startsWith('refs/heads/claude/'))"
verb=create-oidc; g iam workload-identity-pools providers describe tide "${W[@]}" >/dev/null 2>&1 && verb=update-oidc
retry g iam workload-identity-pools providers "$verb" tide "${W[@]}" --issuer-uri https://token.actions.githubusercontent.com \
    --attribute-mapping "google.subject=assertion.sub,attribute.repository_id=assertion.repository_id" --attribute-condition "$rule"
POOL="projects/$NUM/locations/global/workloadIdentityPools/github"
retry g iam service-accounts add-iam-policy-binding "$D" --role roles/iam.workloadIdentityUser \
    --member "principalSet://iam.googleapis.com/$POOL/attribute.repository_id/$REPO_ID"

# keep the last few images only: each is about 200 MB
pol="$(mktemp)"; trap 'rm -f "$pol"' EXIT
echo '[{"name":"keep","action":{"type":"Keep"},"mostRecentVersions":{"keepCount":3}},
{"name":"old","action":{"type":"Delete"},"condition":{"tagState":"any","olderThan":"2d"}}]' >"$pol"
retry g artifacts repositories set-cleanup-policies backend --location "$R" --policy "$pol" --no-dry-run

echo "3/3 Telling GitHub where to deploy"
vars="GCP_PROJECT=$P GCP_REGION=$R GCP_IDENTITY_PROVIDER=$POOL/providers/tide"
set_all() { for v in $vars; do gh variable set "${v%%=*}" --repo "$REPO" --body "${v#*=}" || return 1; done; }
if command -v gh >/dev/null && set_all; then
    echo "Done. The next push that touches the backend deploys it."
else
    echo "Couldn't set them for you. Add these three variables (not secrets) at"
    echo "  https://github.com/$REPO/settings/variables/actions"
    for v in $vars; do echo "  ${v%%=*}   ${v#*=}"; done
fi
