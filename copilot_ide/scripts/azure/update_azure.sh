#!/usr/bin/env bash
# ==============================================================================
# Archon Azure Quick Update Script
# Easily rebuild and roll out changes to Azure Container Apps from your terminal.
# Usage:
#   ./update_azure.sh frontend       (or ui)
#   ./update_azure.sh arcgen
#   ./update_azure.sh api            (or orchestrator)
#   ./update_azure.sh all
# ==============================================================================

set -euo pipefail

CYAN='\033[0;36m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

TARGET="${1:-}"

if [[ -z "$TARGET" ]]; then
    echo -e "${CYAN}======================================================================${NC}"
    echo -e "${CYAN}🚀 Archon Azure Service Updater${NC}"
    echo -e "${CYAN}======================================================================${NC}"
    echo "Usage: $0 <service>"
    echo ""
    echo "Available services:"
    echo "  frontend    - Next.js UI container (archon-ui)"
    echo "  arcgen      - Architecture Generation microservice (archon-arcgen)"
    echo "  api         - Orchestrator / Gateway microservice (archon-api)"
    echo "  all         - Rebuild and update all 3 services"
    echo ""
    exit 1
fi

RG="archon-app-rg"
ENV_NAME="archon-env"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
cd "$REPO_ROOT"

echo -e "${CYAN}🔍 Detecting Azure environment details...${NC}"
ACR_NAME=$(az acr list --resource-group "$RG" --query "[0].name" -o tsv 2>/dev/null || true)
if [[ -z "$ACR_NAME" ]]; then
    echo -e "${RED}❌ Could not find ACR in resource group $RG. Are you logged in with 'az login'?${NC}"
    exit 1
fi

ACR_SERVER=$(az acr show --name "$ACR_NAME" --query loginServer -o tsv)
echo -e "${CYAN}🔑 Authenticating with ACR ($ACR_NAME)...${NC}"
az acr login --name "$ACR_NAME"
DEFAULT_DOMAIN=$(az containerapp env show --name "$ENV_NAME" --resource-group "$RG" --query "properties.defaultDomain" -o tsv)

API_FQDN="archon-api.$DEFAULT_DOMAIN"
ARCGEN_FQDN="archon-arcgen.$DEFAULT_DOMAIN"
UI_FQDN="archon-ui.$DEFAULT_DOMAIN"

TAG="rev-$(date +%Y%m%d-%H%M%S)"

echo -e "${GREEN}• Registry:${NC}  $ACR_SERVER"
echo -e "${GREEN}• Revision:${NC}  $TAG"
echo ""

_read_env_var() {
    local var_name="$1"
    local val="${!var_name:-}"
    if [[ -n "$val" ]]; then
        printf '%s' "$val"
        return 0
    fi
    for env_file in "$REPO_ROOT/.env" "$REPO_ROOT/copilot_ide/.env"; do
        if [[ -f "$env_file" ]]; then
            local line
            line=$(grep -E "^${var_name}=" "$env_file" | tail -n 1 | cut -d '=' -f2- || true)
            line="${line%$'\r'}"
            line="${line#\"}"
            line="${line%\"}"
            line="${line#\'}"
            line="${line%\'}"
            if [[ -n "$line" ]]; then
                printf '%s' "$line"
                return 0
            fi
        fi
    done
    return 0
}

sync_env_vars() {
    local app="$1"
    local omnikey_key ls_key ls_project ls_tracing
    omnikey_key="$(_read_env_var OMNIKEY_API_KEY)"
    ls_key="$(_read_env_var LANGSMITH_API_KEY)"
    ls_project="$(_read_env_var LANGSMITH_PROJECT)"
    ls_project="${ls_project:-archon}"
    ls_tracing="$(_read_env_var LANGSMITH_TRACING_V2)"
    if [[ -n "$ls_key" && -z "$ls_tracing" ]]; then
        ls_tracing="true"
    fi

    local secrets=()
    local env_pairs=()
    if [[ -n "$omnikey_key" ]]; then
        secrets+=("omnikey-api-key=$omnikey_key")
        env_pairs+=("OMNIKEY_API_KEY=secretref:omnikey-api-key")
    fi
    if [[ -n "$ls_key" ]]; then
        secrets+=("langsmith-api-key=$ls_key")
        env_pairs+=("LANGSMITH_API_KEY=secretref:langsmith-api-key")
        env_pairs+=("LANGSMITH_PROJECT=$ls_project")
        env_pairs+=("LANGSMITH_TRACING_V2=${ls_tracing:-true}")
    fi

    if [[ ${#secrets[@]} -gt 0 ]]; then
        echo -e "${CYAN}🔐 Syncing secrets on $app...${NC}"
        az containerapp secret set --name "$app" --resource-group "$RG" --secrets "${secrets[@]}" --output none
    fi
    if [[ ${#env_pairs[@]} -gt 0 ]]; then
        echo -e "${CYAN}⚙️  Syncing OmniKey / LangSmith env vars on $app...${NC}"
        az containerapp update --name "$app" --resource-group "$RG" --set-env-vars "${env_pairs[@]}" --output none
    fi
}

update_frontend() {
    echo -e "${CYAN}🔨 [1/3] Building Next.js Frontend (archon-ui)...${NC}"
    docker build -t "$ACR_SERVER/archon-ui:$TAG" -t "$ACR_SERVER/archon-ui:latest" \
        --build-arg "NEXT_PUBLIC_API_URL=https://$API_FQDN" \
        --build-arg "NEXT_PUBLIC_ARCGEN_API_URL=https://$ARCGEN_FQDN" \
        -f copilot_ide/frontend/Dockerfile copilot_ide/frontend
    
    echo -e "${CYAN}📤 [2/3] Pushing to ACR...${NC}"
    docker push "$ACR_SERVER/archon-ui:$TAG"
    docker push "$ACR_SERVER/archon-ui:latest"
    
    echo -e "${CYAN}🔄 [3/3] Deploying to Azure Container Apps (archon-ui)...${NC}"
    az containerapp update --name "archon-ui" --resource-group "$RG" --image "$ACR_SERVER/archon-ui:$TAG"
    echo -e "${GREEN}✅ archon-ui updated: https://$UI_FQDN${NC}\n"
}

update_arcgen() {
    echo -e "${CYAN}🔨 [1/3] Building ArcGen Service (archon-arcgen)...${NC}"
    docker build -t "$ACR_SERVER/archon-arcgen:$TAG" -t "$ACR_SERVER/archon-arcgen:latest" \
        -f copilot_ide/services/arcgen_service/Dockerfile copilot_ide/services/arcgen_service
    
    echo -e "${CYAN}📤 [2/3] Pushing to ACR...${NC}"
    docker push "$ACR_SERVER/archon-arcgen:$TAG"
    docker push "$ACR_SERVER/archon-arcgen:latest"
    
    echo -e "${CYAN}🔄 [3/3] Deploying to Azure Container Apps (archon-arcgen)...${NC}"
    az containerapp update --name "archon-arcgen" --resource-group "$RG" --image "$ACR_SERVER/archon-arcgen:$TAG"
    sync_env_vars "archon-arcgen"
    echo -e "${GREEN}✅ archon-arcgen updated: https://$ARCGEN_FQDN${NC}\n"
}

ensure_api_storage() {
    local storage_name="archondata"
    local share_name="archon-data"
    local mount_path="/app/data"
    local vol_name="archon-data-vol"

    if ! az containerapp env storage show --name "$ENV_NAME" --resource-group "$RG" --storage-name "$storage_name" >/dev/null 2>&1; then
        echo -e "${CYAN}💾 Provisioning Azure Files persistent storage for SQLite memory...${NC}"
        local sa_name
        sa_name=$(az storage account list --resource-group "$RG" --query "[0].name" -o tsv 2>/dev/null || true)
        if [[ -z "$sa_name" ]]; then
            local location
            location=$(az group show --name "$RG" --query "location" -o tsv 2>/dev/null || echo "uaenorth")
            sa_name="archondata$(date +%s | tail -c 7)"
            az storage account create \
                --name "$sa_name" \
                --resource-group "$RG" \
                --location "$location" \
                --sku Standard_LRS \
                --kind StorageV2 \
                --output none
        fi
        local sa_key
        sa_key=$(az storage account keys list --resource-group "$RG" --account-name "$sa_name" --query "[0].value" -o tsv)
        az storage share-rm create \
            --resource-group "$RG" \
            --storage-account "$sa_name" \
            --name "$share_name" \
            --quota 5 \
            --output none
        az containerapp env storage set \
            --name "$ENV_NAME" \
            --resource-group "$RG" \
            --storage-name "$storage_name" \
            --azure-file-account-name "$sa_name" \
            --azure-file-account-key "$sa_key" \
            --azure-file-share-name "$share_name" \
            --access-mode ReadWrite \
            --output none
    fi

    local existing_mount
    existing_mount=$(az containerapp show --name "archon-api" --resource-group "$RG" \
        --query "properties.template.containers[0].volumeMounts[?mountPath=='$mount_path'].volumeName | [0]" -o tsv 2>/dev/null || true)
    if [[ -z "$existing_mount" || "$existing_mount" == "None" ]]; then
        echo -e "${CYAN}🔗 Mounting Azure Files volume ($mount_path) on archon-api...${NC}"
        local tmp_yaml
        tmp_yaml="$(mktemp /tmp/archon-api-XXXXXX.yaml)"
        az containerapp show --name "archon-api" --resource-group "$RG" -o yaml > "$tmp_yaml"
        python3 - "$tmp_yaml" "$vol_name" "$storage_name" "$mount_path" <<'PY'
import sys, yaml
path, vol_name, storage_name, mount_path = sys.argv[1:5]
with open(path, "r", encoding="utf-8") as fh:
    doc = yaml.safe_load(fh)
tpl = doc.setdefault("properties", {}).setdefault("template", {})
volumes = tpl.get("volumes") or []
if not any(v.get("name") == vol_name for v in volumes):
    volumes.append({"name": vol_name, "storageType": "AzureFile", "storageName": storage_name})
tpl["volumes"] = volumes
containers = tpl.get("containers") or []
if containers:
    mounts = containers[0].get("volumeMounts") or []
    if not any(m.get("mountPath") == mount_path for m in mounts):
        mounts.append({"volumeName": vol_name, "mountPath": mount_path})
    containers[0]["volumeMounts"] = mounts
with open(path, "w", encoding="utf-8") as fh:
    yaml.safe_dump(doc, fh, sort_keys=False)
PY
        az containerapp update --name "archon-api" --resource-group "$RG" --yaml "$tmp_yaml" --output none
        rm -f "$tmp_yaml"
    fi
}

update_api() {
    echo -e "${CYAN}🔨 [1/3] Building Orchestrator API (archon-api)...${NC}"
    docker build -t "$ACR_SERVER/archon-api:$TAG" -t "$ACR_SERVER/archon-api:latest" \
        -f copilot_ide/services/orchestrator_service/Dockerfile.azure .
    
    echo -e "${CYAN}📤 [2/3] Pushing to ACR...${NC}"
    docker push "$ACR_SERVER/archon-api:$TAG"
    docker push "$ACR_SERVER/archon-api:latest"
    
    echo -e "${CYAN}🔄 [3/3] Deploying to Azure Container Apps (archon-api)...${NC}"
    az containerapp update --name "archon-api" --resource-group "$RG" \
        --image "$ACR_SERVER/archon-api:$TAG" \
        --set-env-vars \
            "ARCHON_AUTH_REQUIRED=1" \
            "ARCHON_DB_PATH=/app/data/archon_memory.db" \
            "ARCHON_SQLITE_JOURNAL_MODE=DELETE"
    ensure_api_storage
    sync_env_vars "archon-api"
    echo -e "${GREEN}✅ archon-api updated: https://$API_FQDN${NC}\n"
}

case "$TARGET" in
    frontend|ui)
        update_frontend
        ;;
    arcgen)
        update_arcgen
        ;;
    api|orchestrator)
        update_api
        ;;
    all)
        update_frontend
        update_arcgen
        update_api
        ;;
    *)
        echo -e "${RED}Unknown target: $TARGET${NC}"
        echo "Valid targets: frontend, arcgen, api, all"
        exit 1
        ;;
esac

echo -e "${GREEN}======================================================================${NC}"
echo -e "${GREEN}🎉 Deployment complete!${NC}"
echo -e "🌐 UI:      https://$UI_FQDN"
echo -e "🌐 ArcGen:  https://$ARCGEN_FQDN"
echo -e "🌐 API:     https://$API_FQDN"
echo -e "${GREEN}======================================================================${NC}"
