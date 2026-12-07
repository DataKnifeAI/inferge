# Inferge RSI runbook

Operational path for the DataKnifeAI RSI loop. Delivery stays GitHub → GitLab mirror → Harbor → Fleet.

## Components

| Piece | Image / process | Role |
|-------|-----------------|------|
| API | `harbor.dataknife.net/library/inferge` | Webhooks, board, jobs, learner |
| Worker | `harbor.dataknife.net/library/inferge-worker` | Claim → act → verify → complete |
| Board UI | `GET /board` on the API | Human steer surface |
| MCP | `inferge-mcp` Deploy + `https://inferge.dataknife.net/mcp` | Agent steer tools (Streamable HTTP; stdio locally) |

## Secrets (`inferge-secrets`)

Required for live loop:

- `OPENROUTER_API_KEY` (or `OPENAI_API_KEY`)
- `INFERGE_WORKER_TOKEN`
- `GITHUB_WEBHOOK_SECRET` / `GITHUB_TOKEN`
- `GITLAB_WEBHOOK_TOKEN` / `GITLAB_TOKEN` (if GitLab intake used)

Optional:

- `INFERGE_BOARD_GITHUB_PROJECTION=true` + projection repo
- Postgres: set `INFERGE_STATE_DSN=postgresql://…` and install `inferge[postgres]` in the API image if you bump replicas

## ConfigMap highlights

- `OPENAI_BASE_URL=https://openrouter.ai/api/v1` — later Billet/vLLM
- `INFERGE_REQUIRE_VERIFY_ON_COMPLETE=true`
- `INFERGE_DRY_RUN=false` only after secrets + workers are ready
- `INFERGE_LEARNER_DAILY_BUDGET=5`

## Deploy

1. Merge Inferge PR → main (GitHub).
2. Mirror + GitLab CI publishes `inferge` and `inferge-worker` to Harbor.
3. In gitops-dev `inferge/overlays/prd-apps`, pin image tags and ensure `worker-deployment.yaml` is listed in kustomization.
4. Create/update `inferge-secrets` in namespace `inferge`.
5. Fleet sync; confirm:
   - `kubectl -n inferge get deploy`
   - `curl -fsS https://inferge.dataknife.net/healthz`
   - `curl -fsS https://inferge.dataknife.net/board`

## Slashbay → Inferge state cutover

PVC / Compose volume rename creates an **empty** volume. Copy SQLite files before starting Inferge writers.

**Cluster (stop old API first):**

```bash
# Scale down old Slashbay API/workers
kubectl -n slashbay scale deploy/slashbay deploy/slashbay-worker --replicas=0

# Copy while volumes are idle (example: debug pod mounts both PVCs)
# slashbay-data: /data/slashbay.db + /data/slashbay.board.db
# inferge-data:  /data/inferge.db + /data/inferge.board.db
kubectl -n inferge apply -f - <<'EOF'
# use a one-shot pod that mounts both claims, then:
#   cp /old/slashbay.db /new/inferge.db
#   cp /old/slashbay.board.db /new/inferge.board.db
EOF
```

**Compose:** stop stack, copy from the old volume into `inferge-data` as `inferge.db` / `inferge.board.db`, then `docker compose up`.

## Smoke

```bash
# API
curl -fsS "$INFERGE_URL/healthz"

# Create Idea
curl -fsS -X POST "$INFERGE_URL/v1/board/cards" \
  -H 'content-type: application/json' \
  -d '{"title":"smoke","repo":"DataKnifeAI/inferge","outcome":"board works"}'

# Promote → Ready
curl -fsS -X POST "$INFERGE_URL/v1/board/cards/$ID/promote" \
  -H 'content-type: application/json' \
  -d '{"acceptance":"tests pass","repo":"DataKnifeAI/inferge","verify_path":"make verify"}'

# Worker claim (pool token)
curl -fsS -H "Authorization: Bearer $INFERGE_WORKER_TOKEN" \
  "$INFERGE_URL/v1/jobs/claim?worker=smoke-1"
```

## P3 self-host cutover

1. Bring Billet/vLLM up (`http://<host>:8000/v1`).
2. Set ConfigMap `OPENAI_BASE_URL` to that URL for API + workers.
3. Keep OpenRouter key only as overflow if you add a second provider later; today one base URL is enough.
4. When API replicas > 1, switch `INFERGE_STATE_DSN` to Postgres.

## Out of RSI critical path

Coder, Cursor CLI, Hamon (observe-only), Bolster, Linear, Plane.
