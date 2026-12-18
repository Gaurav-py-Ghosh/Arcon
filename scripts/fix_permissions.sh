#!/usr/bin/env bash
set -euo pipefail

REPO_COPILOT="/home/zelvis/Projects/Archon/copilot_ide"
if [[ ! -d "$REPO_COPILOT" ]]; then
  echo "Error: $REPO_COPILOT not found." >&2
  exit 1
fi

TARGETS=(
  "$REPO_COPILOT/conformance_sessions"
  "$REPO_COPILOT/test_codebases"
  "$REPO_COPILOT/services/arcgen_service/output"
  "$REPO_COPILOT/services/rag_service/data"
  "$REPO_COPILOT/.no-ssh"
  "$REPO_COPILOT/conformance"
  "$REPO_COPILOT/shared"
)

EXISTING=()
for p in "${TARGETS[@]}"; do
  if [[ -e "$p" ]]; then
    EXISTING+=("$p")
  fi
done

if [[ ${#EXISTING[@]} -eq 0 ]]; then
  echo "Nothing to repair under $REPO_COPILOT."
  exit 0
fi

OWNER_USER="$(id -un)"
OWNER_GROUP="$(id -gn)"
echo "Repairing ownership to ${OWNER_USER}:${OWNER_GROUP} for ${#EXISTING[@]} path(s)..."
pkexec chown -R "${OWNER_USER}:${OWNER_GROUP}" "${EXISTING[@]}"
echo "Done. All Docker-created files in copilot_ide are now owned by ${OWNER_USER}:${OWNER_GROUP}."
