#!/usr/bin/env bash
# Apply inferge-secrets from repo-root .env (gitignored). Usage:
#   ./deploy/secrets/sync-from-env.sh
#   ./deploy/secrets/sync-from-env.sh --restart
#
# Only keys present in .env are written. Existing Secret keys omitted from .env
# are retained (no silent blanking).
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
  SLASHBAY_WORKER_TOKEN
)

declare -A ENV_VALS=()
while IFS= read -r line || [[ -n "$line" ]]; do
  line="${line%$'\r'}"
  [[ -z "$line" || "$line" =~ ^[[:space:]]*# ]] && continue
  if [[ "$line" =~ ^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]]; then
    key="${BASH_REMATCH[2]}"
    val="${BASH_REMATCH[3]}"
    if [[ "$val" =~ ^\"(.*)\"[[:space:]]*(#.*)?$ ]]; then
      val="${BASH_REMATCH[1]}"
      val="${val//\\\"/\"}"
      val="${val//\\\\/\\}"
    elif [[ "$val" =~ ^\'(.*)\'[[:space:]]*(#.*)?$ ]]; then
      val="${BASH_REMATCH[1]}"
    else
      val="${val%%#*}"
      val="${val%"${val##*[![:space:]]}"}"
    fi
    ENV_VALS["$key"]="$val"
  fi
done < "$ENV_FILE"

if [[ -z "${ENV_VALS[INFERGE_WORKER_TOKEN]:-}" && -n "${ENV_VALS[SLASHBAY_WORKER_TOKEN]:-}" ]]; then
  ENV_VALS[INFERGE_WORKER_TOKEN]="${ENV_VALS[SLASHBAY_WORKER_TOKEN]}"
fi
if [[ -n "${ENV_VALS[INFERGE_WORKER_TOKEN]:-}" ]]; then
  ENV_VALS[SLASHBAY_WORKER_TOKEN]="${ENV_VALS[INFERGE_WORKER_TOKEN]}"
fi

if [[ -z "${ENV_VALS[INFERGE_WORKER_TOKEN]:-}" ]]; then
  echo "missing required key INFERGE_WORKER_TOKEN (or SLASHBAY_WORKER_TOKEN) in $ENV_FILE" >&2
  exit 1
fi
if [[ -z "${ENV_VALS[OPENROUTER_API_KEY]:-}" && -z "${ENV_VALS[OPENAI_API_KEY]:-}" ]]; then
  echo "warning: OPENROUTER_API_KEY and OPENAI_API_KEY both empty (heuristic triage)" >&2
fi

OVERLAY="$(mktemp)"
{
  echo '{'
  first=1
  for k in "${KEYS[@]}"; do
    if [[ -v ENV_VALS[$k] ]]; then
      [[ $first -eq 1 ]] || echo ','
      first=0
      python3 -c 'import json,sys; print(json.dumps(sys.argv[1]) + ": " + json.dumps(sys.argv[2]), end="")' \
        "$k" "${ENV_VALS[$k]}"
    fi
  done
  echo
  echo '}'
} >"$OVERLAY"

EXISTING="{}"
if kubectl get secret "$SECRET_NAME" -n "$NS" >/dev/null 2>&1; then
  EXISTING="$(kubectl get secret "$SECRET_NAME" -n "$NS" -o json)"
fi

python3 - "$NS" "$SECRET_NAME" "$OVERLAY" "$EXISTING" <<'PY'
import base64, json, subprocess, sys

ns, name, overlay_path, existing_raw = sys.argv[1:5]
overlay = json.load(open(overlay_path))
existing = json.loads(existing_raw or "{}")
data = dict(existing.get("data") or {})
for k, v in overlay.items():
    data[k] = base64.b64encode(v.encode()).decode()
secret = {
    "apiVersion": "v1",
    "kind": "Secret",
    "metadata": {
        "name": name,
        "namespace": ns,
        "labels": {"app": "inferge", "app.kubernetes.io/name": "inferge"},
    },
    "type": "Opaque",
    "data": data,
}
subprocess.run(
    ["kubectl", "apply", "-f", "-"],
    input=json.dumps(secret),
    text=True,
    check=True,
)
print(f"applied {ns}/{name}")
PY
rm -f "$OVERLAY"

if [[ "${1:-}" == "--restart" ]]; then
  kubectl -n "$NS" rollout restart deploy/inferge deploy/inferge-worker
  kubectl -n "$NS" rollout status deploy/inferge --timeout=120s
  kubectl -n "$NS" rollout status deploy/inferge-worker --timeout=120s
fi
