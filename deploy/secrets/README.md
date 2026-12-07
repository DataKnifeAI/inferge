# Inferge secrets

Create these in namespace `inferge` on **prd-apps** before flipping `INFERGE_DRY_RUN` to `false`. Never commit filled secrets.

## 1. `inferge-secrets`

Required keys (same names as [`.env.example`](../../.env.example)):

Preferred workflow: keep keys in repo-root **`.env`** (gitignored; start from `.env.example`), then:

```bash
./deploy/secrets/sync-from-env.sh --restart
```

| Key | Purpose |
|-----|---------|
| `OPENROUTER_API_KEY` | Preferred LLM key (OpenRouter). Empty → try `OPENAI_API_KEY` |
| `OPENAI_API_KEY` | Fallback LLM key. Both empty → heuristic classifier |
| `INFERGE_WORKER_TOKEN` | Pool secret for warm `dkai-agent` pullers (`Authorization: Bearer`) |
| `CURSOR_API_KEY` | Unused by the API; set `cursor_api_key` on warm workspaces instead |
| `CODER_TOKEN` | Optional. List/health of warm workspaces only (no create/start) |
| `GITHUB_WEBHOOK_SECRET` | HMAC for `X-Hub-Signature-256` |
| `GITHUB_TOKEN` | Comments/labels on GitHub issues |
| `GITLAB_WEBHOOK_TOKEN` | Shared token for `X-Gitlab-Token` |
| `GITLAB_TOKEN` | Notes/labels on GitLab issues |

```bash
kubectl create namespace inferge --dry-run=client -o yaml | kubectl apply -f -

kubectl create secret generic inferge-secrets -n inferge \
  --from-literal=OPENAI_API_KEY='...' \
  --from-literal=INFERGE_WORKER_TOKEN='...' \
  --from-literal=CURSOR_API_KEY='...' \
  --from-literal=CODER_TOKEN='...' \
  --from-literal=GITHUB_WEBHOOK_SECRET='...' \
  --from-literal=GITHUB_TOKEN='...' \
  --from-literal=GITLAB_WEBHOOK_TOKEN='...' \
  --from-literal=GITLAB_TOKEN='...'
```

Or: copy `inferge-secrets.yaml.example`, fill `stringData`, `kubectl apply -f` (keep the file out of git).

## 2. `harbor-registry-secret`

Pulls `harbor.dataknife.net/library/inferge`. Same name as high-command / MCP deployments. Create per namespace:

```bash
kubectl create secret docker-registry harbor-registry-secret \
  --docker-server=harbor.dataknife.net \
  --docker-username='robot$library+ci-builder' \
  --docker-password='...' \
  --namespace=inferge
```

Use the org Harbor robot account (see [gitops-tools Harbor docs](https://github.com/DataKnifeAI/gitops-tools/blob/main/docs/HARBOR.md)).

## Order

1. Namespace + both secrets
2. Apply `deploy/overlays/prd-apps` (or the copy in gitops-dev)
3. Set `INFERGE_DRY_RUN=false` on ConfigMap `inferge-config` when secrets and 2–5 warm `dkai-agent` pullers are ready
