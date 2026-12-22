#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT=${1:?usage: server/deploy.sh PROJECT_ID [staging]}
STAGE=${2:-production}
if [ -n "${SCAN_READER:-}" ] && [ "$SCAN_READER" != homr ]; then
  echo "SCAN_READER is homr or empty, not $SCAN_READER" >&2
  exit 1
fi
REGION=us-central1
SERVICE=sheet-music-analysis
BUCKET=$PROJECT-data
IMAGE=$REGION-docker.pkg.dev/$PROJECT/$SERVICE/server
RUN_SERVICE=$SERVICE
ACCESS=(--allow-unauthenticated)
LIMITS=""
APP_NAME=""
if [ "$STAGE" = staging ]; then
  BUCKET=$PROJECT-staging-data
  IMAGE=$IMAGE:staging
  RUN_SERVICE=$SERVICE-staging
  ACCESS=(--no-allow-unauthenticated)
  LIMITS='@DAILY_LIMITS={"score": 100000, "draft": 100000, "render": 100000, "pdf_page": 100000}@PERSON_SCORE_LIMIT=100000'
  APP_NAME=@CHATGPT_APP_NAME=sheet-music-staging
elif [ "$STAGE" != production ]; then
  echo "unknown stage: $STAGE" >&2
  exit 1
else
  if [ -z "${CAREFUL_READING+set}" ]; then
    echo "production deploys name where the careful reading is offered: CAREFUL_READING=chatgpt,claude server/deploy.sh $PROJECT (CAREFUL_READING= offers it nowhere)" >&2
    exit 1
  fi
  if [ -z "${SCAN_READER+set}" ]; then
    echo "production deploys name the reader of scans: SCAN_READER=homr, or SCAN_READER= for our reader" >&2
    exit 1
  fi
  if [ -z "${ASK_FOR_FEEDBACK+set}" ]; then
    echo "production deploys say whether returning users are asked for feedback: ASK_FOR_FEEDBACK=yes, or ASK_FOR_FEEDBACK= for no question" >&2
    exit 1
  fi
  git fetch -q origin main
  if [ -n "$(git status --porcelain -- Dockerfile Dockerfile.base cloudbuild.yaml pyproject.toml uv.lock engine server skill kit)" ] \
    || [ "$(git rev-parse HEAD)" != "$(git rev-parse origin/main)" ]; then
    echo "production deploys only from a clean checkout of origin/main; commit, push and let CI pass first" >&2
    exit 1
  fi
  gate=0
  server/ci-passed.sh HEAD > /dev/null || gate=$?
  if [ "$gate" = 2 ]; then
    exit 1
  elif [ "$gate" != 0 ]; then
    echo "production deploys only what the full suite passed: no full run of the tests succeeded on the files of $(git rev-parse --short HEAD). If main differs from the last fully tested files only in text, run the tests workflow in full on main (GitHub, Actions, tests, Run workflow) and deploy after it succeeds; deploy before merging text-only changes to avoid this" >&2
    exit 1
  fi
fi
SCAN_READER=${SCAN_READER:-}
echo "Deploying to $STAGE: scans will be read by ${SCAN_READER:-our reader}"
ACCOUNT=$RUN_SERVICE@$PROJECT.iam.gserviceaccount.com
PROXY_KEY=()

gcloud config set project "$PROJECT"
if [ "$STAGE" = staging ] && gcloud run services describe "$RUN_SERVICE" --region="$REGION" >/dev/null 2>&1; then
  ACCESS=()
fi
SOURCE=https://github.com/Vedat-Ozkan/sheet-music-analysis/tree/$(git rev-parse HEAD)
KIT_ELSEWHERE=https://raw.githubusercontent.com/Vedat-Ozkan/sheet-music-analysis/$(git rev-parse HEAD)/kit
if [ -n "${CAREFUL_READING:-}" ] && ! curl -sfI --max-time 15 "$KIT_ELSEWHERE/notetool.py" >/dev/null; then
  echo "the careful reading's kit is not on GitHub at $(git rev-parse --short HEAD): push this commit first ($KIT_ELSEWHERE)" >&2
  exit 1
fi
if [ "$STAGE" = production ]; then
  KEY_VERSION=$(gcloud secrets versions list proxy-key --filter=state:enabled --sort-by=~createTime --limit=1 --format='value(name)' 2>/dev/null || true)
  if [ -z "$KEY_VERSION" ]; then
    echo "production has no proxy key yet: run proxy/set-key.sh $PROJECT first (docs/runbook.md, Only the proxy may call production)" >&2
    exit 1
  fi
  PROXY_KEY=(--set-secrets="PROXY_KEY=proxy-key:$KEY_VERSION")
fi
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com storage.googleapis.com

if ! gcloud storage buckets describe "gs://$BUCKET" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://$BUCKET" --location="$REGION" --uniform-bucket-level-access
fi
cat > /tmp/$SERVICE-lifecycle.json <<'EOF'
{"rule": [{"action": {"type": "Delete"}, "condition": {"age": 90, "matchesPrefix": ["scores/", "files/", "keys/", "chats/", "failed/"]}}, {"action": {"type": "Delete"}, "condition": {"age": 2, "matchesPrefix": ["limits/"]}}]}
EOF
gcloud storage buckets update "gs://$BUCKET" --lifecycle-file=/tmp/$SERVICE-lifecycle.json --clear-soft-delete

if ! gcloud iam service-accounts describe "$ACCOUNT" >/dev/null 2>&1; then
  gcloud iam service-accounts create "$RUN_SERVICE" --display-name="Sheet Music Analysis server ($STAGE)"
fi
for attempt in 1 2 3 4 5 6; do
  gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" --member="serviceAccount:$ACCOUNT" --role=roles/storage.objectAdmin >/dev/null \
    && gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$ACCOUNT" --role=roles/cloudtrace.agent --condition=None >/dev/null \
    && break
  [ "$attempt" = 6 ] && exit 1
  sleep 10
done

if ! gcloud artifacts repositories describe "$SERVICE" --location="$REGION" >/dev/null 2>&1; then
  gcloud artifacts repositories create "$SERVICE" --repository-format=docker --location="$REGION"
fi
cat > /tmp/$SERVICE-cleanup.json <<'EOF'
[{"name": "untagged", "action": {"type": "Delete"}, "condition": {"tagState": "UNTAGGED"}},
 {"name": "old-bases", "action": {"type": "Delete"}, "condition": {"tagState": "ANY", "packageNamePrefixes": ["base"], "olderThan": "7d"}},
 {"name": "recent-bases", "action": {"type": "Keep"}, "mostRecentVersions": {"packageNamePrefixes": ["base"], "keepCount": 2}},
 {"name": "recent-servers", "action": {"type": "Keep"}, "mostRecentVersions": {"packageNamePrefixes": ["server"], "keepCount": 5}}]
EOF
gcloud artifacts repositories set-cleanup-policies "$SERVICE" --location="$REGION" --policy=/tmp/$SERVICE-cleanup.json --no-dry-run
BASE=$REGION-docker.pkg.dev/$PROJECT/$SERVICE/base:$( (cat Dockerfile.base pyproject.toml uv.lock; [ -z "$SCAN_READER" ] || cat server/homr-requirements.txt server/homr-weights.sha256 server/homr_decoder_in_place.py) | sha256sum | cut -c1-16)
if ! gcloud artifacts docker images describe "$BASE" >/dev/null 2>&1; then
  gcloud builds submit --config=cloudbuild.yaml --substitutions=_DOCKERFILE=Dockerfile.base,_IMAGE="$BASE",_SCAN_READER="$SCAN_READER"
fi
gcloud builds submit --config=cloudbuild.yaml --substitutions=_BASE="$BASE",_IMAGE="$IMAGE",_SCAN_READER="$SCAN_READER"
DIGEST=$(gcloud artifacts docker images describe "$IMAGE" --format='value(image_summary.fully_qualified_digest)')
cat > /tmp/$SERVICE-sources.json <<'EOF'
{"rule": [{"action": {"type": "Delete"}, "condition": {"age": 7, "matchesPrefix": ["source/"]}}]}
EOF
gcloud storage buckets update "gs://${PROJECT}_cloudbuild" --lifecycle-file=/tmp/$SERVICE-sources.json

OWN_ADDRESS=https://$RUN_SERVICE-$(gcloud projects describe "$PROJECT" --format='value(projectNumber)').$REGION.run.app
if [ "$STAGE" = staging ]; then
  PUBLIC_BASE_URL=${PUBLIC_BASE_URL:-$OWN_ADDRESS}
fi
PUBLIC_BASE_URL=${PUBLIC_BASE_URL:-https://mcp.sheetmusicanalysis.com}
gcloud run deploy "$RUN_SERVICE" --image="$DIGEST" --region="$REGION" \
  --service-account="$ACCOUNT" "${ACCESS[@]}" "${PROXY_KEY[@]}" \
  --execution-environment=gen2 --cpu=4 --memory=4Gi --concurrency=12 --min-instances=0 --max-instances=2 --timeout=900 \
  --startup-probe=tcpSocket.port=8080,timeoutSeconds=240,periodSeconds=240,failureThreshold=3 \
  --set-env-vars="^@^BUCKET=$BUCKET@PUBLIC_BASE_URL=$PUBLIC_BASE_URL@CONNECTOR_URL=${CONNECTOR_URL:-$PUBLIC_BASE_URL/mcp}@SOURCE=$SOURCE@KIT_ELSEWHERE=$KIT_ELSEWHERE@CAREFUL_READING=${CAREFUL_READING:-}@OWN_ADDRESS=$OWN_ADDRESS@SCAN_READER=$SCAN_READER@ASK_FOR_FEEDBACK=${ASK_FOR_FEEDBACK:-}$LIMITS$APP_NAME"
if [ "$STAGE" = production ]; then
  REVISION=$(gcloud run services describe "$RUN_SERVICE" --region="$REGION" --format='value(status.latestReadyRevisionName)')
  git tag "prod-${REVISION#$SERVICE-}"
  git push -q origin "prod-${REVISION#$SERVICE-}"
  gcloud artifacts docker tags add "$DIGEST" "$IMAGE:prod-${REVISION#$SERVICE-}"
  gcloud artifacts docker tags list "$IMAGE" --filter='tag~/prod-' --format='value(tag.basename())' \
    | sort -r | tail -n +4 | while read -r old; do gcloud artifacts docker tags delete "$IMAGE:$old" --quiet; done
fi
echo "Scans are read by ${SCAN_READER:-our reader}"
echo "Connector URL: ${CONNECTOR_URL:-$PUBLIC_BASE_URL/mcp}"
