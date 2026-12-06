# Slashbay RSI runbook

Operational path for the DataKnifeAI RSI loop. Delivery stays GitHub → GitLab mirror → Harbor → Fleet.

## Components

| Piece | Image / process | Role |
|-------|-----------------|------|
| API | `harbor.dataknife.net/library/slashbay` | Webhooks, board, jobs, learner |
| Worker | `harbor.dataknife.net/library/slashbay-worker` | Claim → act → verify → complete |
| Board UI | `GET /board` on the API | Human steer surface |
| MCP | `slashbay-mcp` | Agent steer tools |

## Secrets (`slashbay-secrets`)

Required for live loop:

- `OPENROUTER_API_KEY` (or `OPENAI_API_KEY`)
- `SLASHBAY_WORKER_TOKEN`
- `GITHUB_WEBHOOK_SECRET` / `GITHUB_TOKEN`
- `GITLAB_WEBHOOK_TOKEN` / `GITLAB_TOKEN` (if GitLab intake used)

Optional:

- `SLASHBAY_BOARD_GITHUB_PROJECTION=true` + projection repo
- Postgres: set `SLASHBAY_STATE_DSN=postgresql://…` and install `slashbay[postgres]` in the API image if you bump replicas

## ConfigMap highlights

- `OPENAI_BASE_URL=https://openrouter.ai/api/v1` — later Coldberth/vLLM
- `SLASHBAY_REQUIRE_VERIFY_ON_COMPLETE=true`
- `SLASHBAY_DRY_RUN=false` only after secrets + workers are ready
- `SLASHBAY_LEARNER_DAILY_BUDGET=5`

## Deploy

1. Merge Slashbay PR → main (GitHub).
2. Mirror + GitLab CI publishes `slashbay` and `slashbay-worker` to Harbor.
3. In gitops-dev `slashbay/overlays/prd-apps`, pin image tags and ensure `worker-deployment.yaml` is listed in kustomization.
4. Create/update `slashbay-secrets` in namespace `slashbay`.
5. Fleet sync; confirm:
   - `kubectl -n slashbay get deploy`
   - `curl -fsS https://slashbay.dataknife.net/healthz`
   - `curl -fsS https://slashbay.dataknife.net/board`

## Smoke

```bash
# API
curl -fsS "$SLASHBAY_URL/healthz"

# Create Idea
curl -fsS -X POST "$SLASHBAY_URL/v1/board/cards" \
  -H 'content-type: application/json' \
  -d '{"title":"smoke","repo":"DataKnifeAI/slashbay","outcome":"board works"}'

# Promote → Ready
curl -fsS -X POST "$SLASHBAY_URL/v1/board/cards/$ID/promote" \
  -H 'content-type: application/json' \
  -d '{"acceptance":"tests pass","repo":"DataKnifeAI/slashbay","verify_path":"make verify"}'

# Worker claim (pool token)
curl -fsS -H "Authorization: Bearer $SLASHBAY_WORKER_TOKEN" \
  "$SLASHBAY_URL/v1/jobs/claim?worker=smoke-1"
```

## P3 self-host cutover

1. Bring Coldberth/vLLM up (`http://<host>:8000/v1`).
2. Set ConfigMap `OPENAI_BASE_URL` to that URL for API + workers.
3. Keep OpenRouter key only as overflow if you add a second provider later; today one base URL is enough.
4. When API replicas > 1, switch `SLASHBAY_STATE_DSN` to Postgres.

## Out of RSI critical path

Coder, Cursor CLI, Fleetshade (observe-only), Helmrail, Linear, Plane.
