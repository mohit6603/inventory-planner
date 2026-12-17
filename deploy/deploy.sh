#!/usr/bin/env bash
# Puts the app on Azure, or updates it if it is already there. Safe to run again.
#
#   ./deploy/deploy.sh
#
# The agent's key comes from AGENT_API_KEY or from the .env file. Azure keeps it as a secret and reuses it next time.
# Without a key the built-in rules decide.
#
# Needs: az (signed in with `az login`) and Docker running.
set -euo pipefail
cd "$(dirname "$0")/.."

GROUP=${GROUP:-inventory-planner}
LOCATION=${LOCATION:-centralindia}
APP=inventory-planner

if [ -z "${AGENT_API_KEY:-}" ] && [ -f .env ]; then
  AGENT_API_KEY=$(sed -n 's/^AGENT_API_KEY=//p' .env)
fi

az account show >/dev/null || { echo "Sign in first: az login"; exit 1; }
docker info >/dev/null 2>&1 || { echo "Start Docker first."; exit 1; }

echo "1/4  Preparing your subscription and the environment"
for provider in Microsoft.App Microsoft.ContainerRegistry Microsoft.ManagedIdentity Microsoft.Storage; do
  az provider register --namespace "$provider" --wait --only-show-errors
done
az group create --name "$GROUP" --location "$LOCATION" --output none

# The Express environment is made here and not in main.bicep. Azure checks templates against the limit for
# standard environments, which is 1 per region on a free trial, and wrongly counts Express ones too.
ENVIRONMENT="https://management.azure.com/subscriptions/$(az account show --query id --output tsv)/resourceGroups/$GROUP\
/providers/Microsoft.App/managedEnvironments/$APP?api-version=2025-10-02-preview"
if ! az rest --url "$ENVIRONMENT" --output none 2>/dev/null; then
  az rest --method put --url "$ENVIRONMENT" --output none \
    --body "{\"location\": \"$LOCATION\", \"properties\": {\"environmentMode\": \"Express\"}}"
fi
for _ in $(seq 1 60); do
  STATE=$(az rest --url "$ENVIRONMENT" --query properties.provisioningState --output tsv)
  [ "$STATE" = Succeeded ] && break
  [ "$STATE" = Failed ] && { echo "Azure could not create the environment."; exit 1; }
  sleep 5
done

# Keep what is already running: the key from last time, and the current image while the new one is built.
if az containerapp show --resource-group "$GROUP" --name "$APP" >/dev/null 2>&1; then
  AGENT_API_KEY=${AGENT_API_KEY:-$(az containerapp secret show --resource-group "$GROUP" --name "$APP" \
    --secret-name agent-api-key --query value --output tsv 2>/dev/null || true)}
  IMAGE=$(az containerapp show --resource-group "$GROUP" --name "$APP" \
    --query "properties.template.containers[0].image" --output tsv)
fi
export AGENT_API_KEY=${AGENT_API_KEY:-} IMAGE=${IMAGE:-}

apply() {
  az deployment group create --resource-group "$GROUP" --name planner --parameters deploy/main.bicepparam \
    --query "properties.outputs.$1.value" --output tsv --only-show-errors
}

echo "2/4  Creating the registry, storage and permissions"
SERVER=$(apply loginServer)

echo "3/4  Building the app and uploading it"
IMAGE="$SERVER/planner:$(date +%Y%m%d%H%M%S)"
az acr login --name "${SERVER%%.*}" --only-show-errors
docker build --platform linux/amd64 --provenance=false --tag "$IMAGE" --push --quiet .

echo "4/4  Starting the app"
for attempt in 1 2 3 4; do
  URL=$(apply url) && break
  # New permissions can take a few minutes to reach every part of Azure.
  [ "$attempt" = 4 ] && exit 1
  echo "     Not ready yet, trying again in a minute"
  sleep 60
done

for _ in $(seq 1 30); do
  curl --silent --fail --max-time 10 "$URL/healthz" >/dev/null && { echo "Running at $URL"; exit 0; }
  sleep 3
done
echo "Deployed to $URL, but it is not answering yet. Check: az containerapp logs show -g $GROUP -n $APP"
exit 1
