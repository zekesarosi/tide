#!/usr/bin/env bash
# First-time setup: make a Google Cloud project, connect billing, deploy. Run it in Cloud Shell: https://shell.cloud.google.com
#   backend/setup.sh [PROJECT_ID]       an id you own already, or leave it out to make a new project
# It shows what it will do and asks before making anything.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
who="$(gcloud config get-value account 2>/dev/null || true)"
[ -n "$who" ] && [ "$who" != "(unset)" ] || { echo "Not signed in. Run: gcloud auth login"; exit 1; }

echo "Signed in. Looking for a billing account..."
if ! list="$(gcloud billing accounts list --filter open=true --format 'value(name.basename(),displayName)')"; then
    echo "Couldn't read your billing accounts (see above)."; exit 1
fi
if [ -z "$list" ]; then
    echo "You don't have an active billing account yet. Make one here, then run this again:"
    echo "  https://console.cloud.google.com/billing/create"
    exit 1
fi
if [ "$(wc -l <<<"$list")" -gt 1 ]; then
    echo "Your billing accounts:"; nl <<<"$list"
    read -rp "Which number? " n
    list="$(sed -n "${n}p" <<<"$list")"
    [ -n "$list" ] || { echo "No such number."; exit 1; }
fi
BILL="${list%%$'\t'*}" BNAME="${list#*$'\t'}"

P="${1:-}" new=
if [ -z "$P" ]; then P="tide-backend-$(python3 -c 'import secrets; print(secrets.token_hex(3))')"; new=1; fi
[[ "$P" =~ ^[a-z][a-z0-9-]{4,28}[a-z0-9]$ ]] || { echo "Not a valid project id: $P"; exit 1; }
echo
echo "This will:"
[ -z "$new" ] || echo "  - create the project $P"
echo "  - bill it to \"$BNAME\""
echo "  - put the backend in it, running every 15 minutes"
echo "  - make its feed files readable by anyone with the link (they hold only weather and tide data)"
read -rp "Go ahead? [y/N] " ok
[[ "$ok" == [yY]* ]] || { echo "Nothing was made."; exit 0; }

[ -z "$new" ] || gcloud projects create "$P" --name "Tide backend"
gcloud billing projects link "$P" --billing-account "$BILL" >/dev/null
"$HERE/deploy.sh" "$P"
echo "Project: $P (you need this name to update or remove it)"
