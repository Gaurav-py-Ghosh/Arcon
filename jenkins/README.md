# Archon Jenkins CI/CD — Dual Discord + WhatsApp Interactive Approvals

This setup runs an end-to-end Jenkins pipeline ([Jenkinsfile](../Jenkinsfile)) that:
1. Audits any codebase with `archon check`.
2. Pauses at **Gate 1 (Control Self-Heal)** when architectural drift is found — dispatching interactive approvals simultaneously to **Discord** and **WhatsApp** (plus a live Mobile Diff & Violation Picker UI). Whichever button you tap first resolves the gate:
   - `Self-Heal All` (`heal_all`)
   - `Pick 1 Violation` (`heal_single` via mobile UI)
   - `Override & Pass` (`override_pass`)
   - `Skip & Fail` (`skip_fail`)
3. Runs LangGraph self-healing inside an isolated sandbox (`archon heal`) without touching the workspace.
4. Pauses at **Gate 2 (Review Diff & Accept Changes)** — sending an inline diff preview + interactive buttons to **Discord** and **WhatsApp** (plus full color-coded unified diff link):
   - `Accept & Apply` (`accept_apply`)
   - `Accept & Push` (`accept_push` → commits to branch `archon/heal-build-<N>`)
   - `Reject Changes` (`reject`)
5. Applies verified patches (`archon apply-heal`), re-runs strict conformance + pytest checks, and optionally deploys to Azure Container Apps.

---

## 1. Live Azure Webhook Endpoints (`archon-api`)

Both interactive callback webhooks are hosted in `archon-api` (`copilot_ide/services/orchestrator_service/app/ci_approval_router.py`):

- **Discord Interactions Endpoint URL:**
  `https://archon-api.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io/api/ci/approvals/discord/interactions`
- **Meta WhatsApp Webhook URL:**
  `https://archon-api.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io/api/ci/approvals/whatsapp/webhook`

---

## 2. Configure Discord (Interactive Bot Buttons + Inline Diffs)

1. Go to the [Discord Developer Portal](https://discord.com/developers/applications) → **New Application** (`Archon CI`).
2. Under **General Information**, copy the **Public Key** (`DISCORD_PUBLIC_KEY`).
3. Set **Interactions Endpoint URL** to:
   `https://archon-api.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io/api/ci/approvals/discord/interactions`
4. Under **Bot**, reset/copy the **Bot Token** (`DISCORD_BOT_TOKEN`), then invite the bot to your server (`OAuth2 → URL Generator → bot` with `Send Messages` + `Embed Links` permissions) and copy the target channel ID (`DISCORD_CHANNEL_ID`).
5. Set on Azure Container App `archon-api`:
   ```bash
   az containerapp update --name archon-api --resource-group archon-app-rg \
     --set-env-vars \
       "DISCORD_PUBLIC_KEY=<your-discord-public-key>" \
       "DISCORD_APPROVER_IDS=<optional-comma-separated-discord-user-ids>"
   ```
6. Set in repo root `.env` (for Jenkins):
   ```env
   DISCORD_BOT_TOKEN=<your-discord-bot-token>
   DISCORD_CHANNEL_ID=<your-discord-channel-id>
   ```
   *(If you only want read-only embeds with a link to the mobile diff viewer instead of native Discord buttons, set `DISCORD_WEBHOOK_URL=...` instead of `DISCORD_BOT_TOKEN`/`DISCORD_CHANNEL_ID`.)*

---

## 3. Configure WhatsApp (Meta Cloud API Interactive Buttons)

1. In the [Meta Developer Portal](https://developers.facebook.com/apps/), create an app with **WhatsApp** enabled (free tier includes test number & free monthly service conversations).
2. Set on Azure Container App `archon-api`:
   ```bash
   az containerapp update --name archon-api --resource-group archon-app-rg \
     --set-env-vars \
       "WHATSAPP_VERIFY_TOKEN=<your-verify-token>" \
       "WHATSAPP_APP_SECRET=<your-meta-app-secret>" \
       "WHATSAPP_APPROVER_PHONE=<digits-with-country-code-e.g-9198XXXXXXXX>"
   ```
3. In Meta App → **WhatsApp → Configuration**, set:
   - **Callback URL:** `https://archon-api.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io/api/ci/approvals/whatsapp/webhook`
   - **Verify Token:** `<your-verify-token>`
   - Subscribe to webhook field: **`messages`**.
4. Set in repo root `.env` (for Jenkins):
   ```env
   WHATSAPP_ACCESS_TOKEN=<meta-cloud-api-token>
   WHATSAPP_PHONE_NUMBER_ID=<meta-phone-number-id>
   WHATSAPP_TO=<your-whatsapp-number-with-country-code>
   ```

*(Optional: you can also enable `NTFY_TOPIC` for extra phone push buttons; if no remote channel is set, Jenkins automatically falls back to its built-in UI `input` prompt.)*

---

## 4. Start Local Docker Jenkins

```bash
docker compose -f jenkins/docker-compose.jenkins.yml up -d --build
```

Open **http://127.0.0.1:8088** (job `archon-audit-heal` is auto-configured via JCasC).

---

## 5. Test the Full Dual-Channel Demo

In Jenkins (`archon-audit-heal` → **Build with Parameters**):
- `TARGET_PATH`: `test_codebases/ecommerce_platform`
- `RULESET`: `clean`
- `APPROVAL_CHANNEL`: `auto`
- `HEAL_PROVIDER`: `groq` (ensure `GROQ_API_KEY` is in `.env`)

You will receive interactive approval buttons on **both Discord and WhatsApp** at Gate 1 (Self-Heal Control) and Gate 2 (Diff Review & Accept/Push).
