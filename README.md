# Slashbay

**Slashbay** — DataKnifeAI’s RSI plane: issue herald, **internal work board**, and warm-worker pull queue.

Humans and agents share one board (Ideas → Ready → … → Done). Warm lightweight **`slashbay-worker`** processes claim Ready/queued work, must pass **`make verify`**, then report. Cursor and Coder are **not** on the critical path.

| Sibling | Role vs Slashbay |
|---------|------------------|
| **[tang](https://github.com/DataKnifeAI/tang)** | Verify contract (`make verify` / packs) |
| **[fleetshade](https://github.com/DataKnifeAI/fleetshade)** | Observe-only fleet health (does not steer) |
| **[coldberth](https://github.com/DataKnifeAI/coldberth)** | Local vLLM later (`OPENAI_BASE_URL`) |
| **[helmrail](https://github.com/DataKnifeAI/helmrail)** | Future k8s fleet control (not required yet) |

## What it does

1. Receive GitHub / GitLab **issue** webhooks
2. Cheap-LLM triage over OpenAI-compatible **`/v1`** (OpenRouter now → Coldberth/vLLM later)
3. If actionable: **enqueue** a job, comment “queued for a warm worker”, label `slashbay:queued`
4. Warm **`slashbay-worker`** processes **claim** the job (`GET /v1/jobs/claim?worker=…`)
5. Workers run a coding turn, then **`make verify` / `tang verify`** — `complete ok=true` requires `verify_ok=true`
6. Work board API for Ideas / Ready / Claimed / Verify / Review / Learn / Done

```mermaid
flowchart TD
    GH[GitHub issue webhook] --> SB[Slashbay FastAPI]
    GL[GitLab issue webhook] --> SB
    H[Human / scout] -->|POST /v1/board/cards| BOARD[Work board]
    SB --> V[Verify signature / token]
    V --> A[Allowlist org/repo]
    A --> T[Triage OpenRouter /v1]
    T --> D{action}
    D -->|skip / needs_info| C[Comment + label]
    D -->|actionable| Q[Enqueue job]
    Q --> C
    BOARD -->|promote Ready| READY[Ready cards]
    W1[Warm slashbay-worker] -->|GET /v1/jobs/claim| Q
    W2[Warm slashbay-worker] -->|GET /v1/board/claim| READY
    W1 -->|verify + complete| SB
    W2 -->|act / verify| SB
```

## Warm workers

Run 2–N always-on workers (k8s Deployment or host process). They are **not** Coder workspaces.

```bash
export SLASHBAY_URL=https://slashbay.dataknife.net
export SLASHBAY_WORKER_TOKEN=…
export SLASHBAY_WORKER_NAME=worker-1
# Optional LLM for future coding turns:
export OPENAI_BASE_URL=https://openrouter.ai/api/v1
export OPENROUTER_API_KEY=…

slashbay-worker run
# or one-shot:
slashbay-worker run --once
```

Dispatch command in the job payload:

```text
slashbay-worker run --run-id <id>
```

## Work board

| Method | Path | Result |
|--------|------|--------|
| `GET` | `/v1/board/cards` | List cards (`?column=Ready`) |
| `POST` | `/v1/board/cards` | Create Idea |
| `POST` | `/v1/board/cards/{id}/promote` | Ideas → Ready (needs acceptance, repo, verify_path) |
| `POST` | `/v1/board/cards/{id}/hold` | Back to Ideas |
| `POST` | `/v1/board/cards/{id}/cancel` | Mark Done/cancelled |
| `GET` | `/v1/board/claim?worker=` | Claim next Ready card **and** enqueue a job (`{card, job}`) |

Columns: **Ideas → Ready → Claimed → Verify → Review → Learn → Done**.

Scouts post Ideas only. A steerer (human or agent) promotes to Ready when acceptance + repo + verify path exist.

## Jobs API

Bearer `SLASHBAY_WORKER_TOKEN`.

| Method | Path | Result |
|--------|------|--------|
| `GET` | `/v1/jobs/claim?worker=<name>` | **200** job or **204** |
| `POST` | `/v1/jobs/{id}/progress` | `{status, detail?, mr_url?, worker?}` |
| `POST` | `/v1/jobs/{id}/complete` | `{ok, summary?, mr_url?, error?, verify_ok?, verify_output?}` |

Legacy `?workspace=` still accepted as an alias for `worker`.

Successful complete **requires** `verify_ok: true` when `SLASHBAY_REQUIRE_VERIFY_ON_COMPLETE=true` (default).

## Configure

Copy [`.env.example`](.env.example) to `.env`.

| Variable | Purpose |
|----------|---------|
| `OPENROUTER_API_KEY` / `OPENAI_API_KEY` | Triage LLM key (OpenRouter preferred) |
| `OPENAI_BASE_URL` | Default `https://openrouter.ai/api/v1` — point at Coldberth later |
| `SLASHBAY_TRIAGE_MODEL` | Default `openrouter/auto` |
| `SLASHBAY_REQUIRE_VERIFY_ON_COMPLETE` | Default `true` |
| `SLASHBAY_VERIFY_COMMAND` | Default `make verify` |
| `SLASHBAY_WORKER_TOKEN` | Bearer for jobs + board claim |
| `SLASHBAY_DRY_RUN` | Default `true`: no issue API writes |

Unset LLM keys → heuristic triage (local/tests).

## Local run

```bash
python3 -m venv .venv
source .venv/bin/activate
make install
cp .env.example .env
make test
make run               # http://127.0.0.1:8080/healthz
```

## Deploy

GitHub is source of truth. GitLab is the Harbor build mirror only.

```mermaid
flowchart LR
    GH[GitHub DataKnifeAI/slashbay] -->|mirror push| GL[GitLab dk-raas/dkai/agents/slashbay]
    GL -->|BuildKit| H[Harbor library/slashbay]
    H --> GO[gitops-dev slashbay/overlays/prd-apps]
    GO -->|Fleet| K[prd-apps ns/slashbay]
```

Keep **replicas=1** while state is SQLite. Coder remains optional human tooling — not required for RSI workers.

## Layout

```
src/slashbay/
  app.py           # FastAPI: health + webhooks + jobs + board
  board/           # Ideas→Done steer surface
  worker/          # slashbay-worker claim/verify loop
  jobs/            # claim / progress / complete queue
  triage/          # OpenRouter-compatible classifier
  dispatch/        # warm-worker job payload
  webhooks/        # signature checks + event parse
  comments/        # GitHub/GitLab write-back
  coder/           # optional list/health only
```

## Board UI + MCP

- UI: `GET /board` (static kanban over the board API)
- MCP stdio: `slashbay-mcp` (tools: `board_list`, `board_create_idea`, `board_promote`, `board_hold`)

## Worker image

```bash
docker build -f Dockerfile.worker -t harbor.dataknife.net/library/slashbay-worker:latest .
```

Deploy overlay includes `worker-deployment.yaml` (2 replicas). Set `OPENROUTER_API_KEY` + `SLASHBAY_WORKER_TOKEN` in `slashbay-secrets`.

## Status vs plan

| Phase | Status |
|-------|--------|
| P0 OpenRouter base_url + verify gate + worker dispatch | **in tree** |
| P1 board API + UI + MCP + coding turn + worker Deployment | **in tree** |
| P1 Idea scouts (forge → Ideas) | **in tree** |
| P2 learner → Learn cards + harden job enqueue (budgeted) | **in tree** (worker opens the check PR) |
| P1 scouts API (`/v1/scouts/{ci,pulseblade,tang}/ideas`) | **in tree** |
| P3 Postgres DSN + self-host `/v1` | config-ready (`postgresql://…`, `OPENAI_BASE_URL`) |

## License

Apache License 2.0. See [LICENSE](LICENSE).
