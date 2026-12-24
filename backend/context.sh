#!/usr/bin/env bash
# Copy the files the container needs into an empty folder: backend/context.sh DIR
# Tracked files only, so local secrets, data and builds can't get into the image.
set -euo pipefail
export COPYFILE_DISABLE=1       # macOS tar: no ._ files
cd "$(dirname "$0")/.."
git ls-files -z backend TideKit integrations/presto scripts/sfbay App/Resources/Bay/sfbay.tidemesh research/tide-models/scripts research/tide-models/feed \
    | tar --null -T - -cf - | tar -xf - -C "$1"
cp "$1/backend/Dockerfile" "$1/Dockerfile"
