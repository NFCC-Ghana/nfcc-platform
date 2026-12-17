#!/usr/bin/env bash
# Build and deploy the API without losing writes.
#
# Why: the databases are SQLite files restored from the Litestream replica
# when an instance starts. During a rollout the new revision restores while
# the old one is still serving, so anything the old one writes in that
# window is lost (17 Dec 2026: three outcome corrections). This script
# freezes writes first (src/api/maintenance.py), deploys, then lifts the
# freeze and checks the data survived.
#
# Usage (from the repository root, signed in with gcloud as an owner):
#   bash scripts/deploy.sh            # build from this checkout, then deploy
#   bash scripts/deploy.sh --no-build # redeploy the last built image
#   bash scripts/deploy.sh --flags "--min-instances=1"   # config change only
set -euo pipefail

PROJECT=nfcc-earth-engine-2026
REGION=europe-west1
SERVICE=nfcc-platform
IMAGE="gcr.io/$PROJECT/$SERVICE:latest"
FLAG="gs://$PROJECT-sqlite-backup/maintenance/write-freeze"
URL="https://nfcc-platform-355353600602.europe-west1.run.app"

BUILD=1
EXTRA_FLAGS=""
while [ $# -gt 0 ]; do
  case "$1" in
    --no-build) BUILD=0 ;;
    --flags) EXTRA_FLAGS="$2"; shift ;;
    *) echo "unknown option $1"; exit 2 ;;
  esac
  shift
done

lift_freeze() { gcloud storage rm --quiet "$FLAG" >/dev/null 2>&1 || true; }

count_predictions() {
  local key
  key=$(gcloud secrets versions access latest --secret=nfcc-api-key --project=$PROJECT)
  curl -sf --max-time 180 -H "X-API-Key: $key" "$URL/v1/predictions?limit=100000" \
    | python -c "import json,sys; print(len(json.load(sys.stdin)['predictions']))"
}

if command -v gh >/dev/null && [ -n "$(gh run list --status in_progress --limit 5 --json name -q '.[].name' 2>/dev/null)" ]; then
  echo "A GitHub workflow is running; wait for it to finish, then deploy."
  gh run list --status in_progress --limit 5
  exit 1
fi

if [ "$BUILD" = 1 ]; then
  echo "== Building $IMAGE"
  gcloud builds submit --config=cloudbuild.yaml --project=$PROJECT .
fi

echo "== Waking the service and counting predictions"
curl -s -o /dev/null --max-time 180 "$URL/health" || true
before=$(count_predictions)
echo "   $before predictions"

echo "== Freezing writes"
echo "deploy started $(date -u +%FT%TZ)" | gcloud storage cp - "$FLAG"
trap lift_freeze EXIT
# Instances re-read the flag every 5 s. Keep the instance busy for 30 s so
# Litestream gets CPU to replicate the last writes (CPU is throttled
# between requests).
for _ in $(seq 1 15); do curl -s -o /dev/null --max-time 10 "$URL/health" || true; sleep 2; done

echo "== Deploying"
# shellcheck disable=SC2086
gcloud run deploy $SERVICE --image="$IMAGE" --region=$REGION --project=$PROJECT --quiet $EXTRA_FLAGS

echo "== Lifting the freeze"
lift_freeze
trap - EXIT

after=$(count_predictions)
echo "   $after predictions (before: $before)"
if [ "$after" -lt "$before" ]; then
  echo "DATA LOSS: fewer predictions after the deploy. Do not deploy again; investigate."
  exit 1
fi
echo "== Done: no data lost."
