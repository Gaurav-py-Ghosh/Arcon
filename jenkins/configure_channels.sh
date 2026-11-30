#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
ENV_FILE="$REPO_ROOT/.env"
RG="archon-app-rg"
APP_NAME="archon-api"
API_BASE="https://archon-api.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io"

echo "======================================================================"
echo "Archon CI/CD — Discord & WhatsApp Interactive Channel Setup"
echo "======================================================================"
echo "Leave any prompt blank to skip that field."
echo ""

read -r -s -p "Discord Bot Token (DISCORD_BOT_TOKEN): " DISCORD_BOT_TOKEN
echo ""
read -r -p "Discord Channel ID (DISCORD_CHANNEL_ID): " DISCORD_CHANNEL_ID
read -r -p "Discord Public Key (DISCORD_PUBLIC_KEY): " DISCORD_PUBLIC_KEY
read -r -p "Discord Approver User IDs, comma-separated (optional DISCORD_APPROVER_IDS): " DISCORD_APPROVER_IDS
read -r -s -p "Discord Webhook URL fallback (optional DISCORD_WEBHOOK_URL): " DISCORD_WEBHOOK_URL
echo ""
echo ""

read -r -s -p "Meta WhatsApp Access Token (WHATSAPP_ACCESS_TOKEN): " WHATSAPP_ACCESS_TOKEN
echo ""
read -r -p "Meta WhatsApp Phone Number ID (WHATSAPP_PHONE_NUMBER_ID): " WHATSAPP_PHONE_NUMBER_ID
read -r -p "Your WhatsApp Number with country code, digits (WHATSAPP_TO / WHATSAPP_APPROVER_PHONE): " WHATSAPP_TO
read -r -s -p "Meta App Secret (WHATSAPP_APP_SECRET): " WHATSAPP_APP_SECRET
echo ""
read -r -p "Meta Webhook Verify Token (leave blank to auto-generate if WhatsApp is set): " WHATSAPP_VERIFY_TOKEN

if [[ -n "$WHATSAPP_ACCESS_TOKEN$WHATSAPP_PHONE_NUMBER_ID$WHATSAPP_TO$WHATSAPP_APP_SECRET" && -z "$WHATSAPP_VERIFY_TOKEN" ]]; then
    WHATSAPP_VERIFY_TOKEN="$(python3 -c 'import secrets; print("archon-" + secrets.token_hex(12))')"
    echo "Generated WHATSAPP_VERIFY_TOKEN automatically."
fi

export ARCHON_ENV_FILE="$ENV_FILE"
export VAL_DISCORD_BOT_TOKEN="$DISCORD_BOT_TOKEN"
export VAL_DISCORD_CHANNEL_ID="$DISCORD_CHANNEL_ID"
export VAL_DISCORD_WEBHOOK_URL="$DISCORD_WEBHOOK_URL"
export VAL_WHATSAPP_ACCESS_TOKEN="$WHATSAPP_ACCESS_TOKEN"
export VAL_WHATSAPP_PHONE_NUMBER_ID="$WHATSAPP_PHONE_NUMBER_ID"
export VAL_WHATSAPP_TO="$WHATSAPP_TO"

python3 - <<'PY'
import os
from pathlib import Path

env_path = Path(os.environ["ARCHON_ENV_FILE"])
updates = {
    "DISCORD_BOT_TOKEN": os.environ.get("VAL_DISCORD_BOT_TOKEN", "").strip(),
    "DISCORD_CHANNEL_ID": os.environ.get("VAL_DISCORD_CHANNEL_ID", "").strip(),
    "DISCORD_WEBHOOK_URL": os.environ.get("VAL_DISCORD_WEBHOOK_URL", "").strip(),
    "WHATSAPP_ACCESS_TOKEN": os.environ.get("VAL_WHATSAPP_ACCESS_TOKEN", "").strip(),
    "WHATSAPP_PHONE_NUMBER_ID": os.environ.get("VAL_WHATSAPP_PHONE_NUMBER_ID", "").strip(),
    "WHATSAPP_TO": os.environ.get("VAL_WHATSAPP_TO", "").strip(),
}
updates = {k: v for k, v in updates.items() if v}

if not updates:
    print("No Jenkins .env updates provided.")
    raise SystemExit(0)

existing_lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.is_file() else []
seen = set()
new_lines = []

def _fmt(val: str) -> str:
    if any(ch in val for ch in (' ', '#', '"', "'", '$')):
        escaped = val.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return val

for line in existing_lines:
    stripped = line.strip()
    if stripped and not stripped.startswith("#") and "=" in line:
        key = line.split("=", 1)[0].strip()
        if key in updates:
            new_lines.append(f"{key}={_fmt(updates[key])}")
            seen.add(key)
            continue
    new_lines.append(line)

for key, val in updates.items():
    if key not in seen:
        new_lines.append(f"{key}={_fmt(val)}")

env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
print(f"Updated {len(updates)} key(s) in {env_path}")
PY

AZ_ENV_ARGS=()
[[ -n "$DISCORD_PUBLIC_KEY" ]] && AZ_ENV_ARGS+=("DISCORD_PUBLIC_KEY=$DISCORD_PUBLIC_KEY")
[[ -n "$DISCORD_APPROVER_IDS" ]] && AZ_ENV_ARGS+=("DISCORD_APPROVER_IDS=$DISCORD_APPROVER_IDS")
[[ -n "$WHATSAPP_VERIFY_TOKEN" ]] && AZ_ENV_ARGS+=("WHATSAPP_VERIFY_TOKEN=$WHATSAPP_VERIFY_TOKEN")
[[ -n "$WHATSAPP_APP_SECRET" ]] && AZ_ENV_ARGS+=("WHATSAPP_APP_SECRET=$WHATSAPP_APP_SECRET")
[[ -n "$WHATSAPP_TO" ]] && AZ_ENV_ARGS+=("WHATSAPP_APPROVER_PHONE=$WHATSAPP_TO")

if [[ ${#AZ_ENV_ARGS[@]} -gt 0 ]]; then
    echo ""
    echo "Updating Azure Container App ($APP_NAME) webhook environment variables..."
    az containerapp update \
        --name "$APP_NAME" \
        --resource-group "$RG" \
        --set-env-vars "${AZ_ENV_ARGS[@]}" \
        --output none
    echo "Azure Container App updated."
fi

echo ""
echo "Reloading local Jenkins container with updated .env..."
docker compose -f "$SCRIPT_DIR/docker-compose.jenkins.yml" up -d

echo ""
echo "======================================================================"
echo "Paste these URLs into your Developer Portals:"
echo "  Discord Interactions URL: $API_BASE/api/ci/approvals/discord/interactions"
echo "  WhatsApp Callback URL:    $API_BASE/api/ci/approvals/whatsapp/webhook"
if [[ -n "$WHATSAPP_VERIFY_TOKEN" ]]; then
    echo "  WhatsApp Verify Token:    $WHATSAPP_VERIFY_TOKEN"
fi
echo "Jenkins UI:                 http://127.0.0.1:8088/job/archon-audit-heal/"
echo "======================================================================"
