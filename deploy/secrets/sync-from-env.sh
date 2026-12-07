#!/usr/bin/env bash
# Apply inferge-secrets from repo-root .env (gitignored). Usage:
#   ./deploy/secrets/sync-from-env.sh
#   ./deploy/secrets/sync-from-env.sh --restart
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${INFERGE_ENV_FILE:-$ROOT/.env}"
NS="${INFERGE_NAMESPACE:-inferge}"
SECRET_NAME="${INFERGE_SECRET_NAME:-inferge-secrets}"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "missing $ENV_FILE — copy .env.example to .env and fill OPENROUTER_API_KEY" >&2
  exit 1
fi

KEYS=(
  OPENROUTER_API_KEY
  OPENAI_API_KEY
  INFERGE_WORKER_TOKEN
  CURSOR_API_KEY
  CODER_TOKEN
  GITHUB_WEBHOOK_SECRET
  GITHUB_TOKEN
  GITLAB_WEBHOOK_TOKEN
  GITLAB_TOKEN
)

# Parse KEY=value lines without sourcing (avoids executing values like "make verify").
declare -A ENV_VALS=()
while IFS= read -r line || [[ -n "$line" ]]; do
  [[ -z "$line" || "$line" =~ ^[[:space:]]*# ]] && continue
  if [[ "$line" =~ ^([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]]; then
    key="${BASH_REMATCH[1]}"
    val="${BASH_REMATCH[2]}"
    # Strip matching single/double quotes
    if [[ "$val" =~ ^\"(.*)\"$ ]]; then
      val="${BASH_REMATCH[1]}"
      val="${val//\\\"/\"}"
      val="${val//\\\\/\\}"
    elif [[ "$val" =~ ^\'(.*)\'$ ]]; then
      val="${BASH_REMATCH[1]}"
    fi
    ENV_VALS["$key"]="$val"
  fi
done < "$ENV_FILE"

args=(create secret generic "$SECRET_NAME" -n "$NS")
# Legacy Slashbay .env keys
if [[ -z "${ENV_VALS[INFERGE_WORKER_TOKEN]:-}" && -n "${ENV_VALS[SLASHBAY_WORKER_TOKEN]:-}" ]]; then
  ENV_VALS[INFERGE_WORKER_TOKEN]="${ENV_VALS[SLASHBAY_WORKER_TOKEN]}"
fi
# Also publish legacy key name for rolling cutover
ENV_VALS[SLASHBAY_WORKER_TOKEN]="${ENV_VALS[INFERGE_WORKER_TOKEN]:-}"

KEYS+=(SLASHBAY_WORKER_TOKEN)

for k in "${KEYS[@]}"; do
  args+=(--from-literal="${k}=${ENV_VALS[$k]:-}")
done

kubectl "${args[@]}" --dry-run=client -o yaml | kubectl apply -f -
echo "applied $NS/$SECRET_NAME from $ENV_FILE"

if [[ "${1:-}" == "--restart" ]]; then
  kubectl -n "$NS" rollout restart deploy/inferge deploy/inferge-worker
  kubectl -n "$NS" rollout status deploy/inferge --timeout=120s
  kubectl -n "$NS" rollout status deploy/inferge-worker --timeout=120s
fi
