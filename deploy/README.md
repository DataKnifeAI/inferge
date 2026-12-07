# Inferge Kubernetes manifests

Kustomize tree matching [gitops-dev](https://github.com/DataKnifeAI/gitops-dev) (Coder) and [gitops-mcp](https://github.com/DataKnifeAI/gitops-mcp) (HTTP services).

## Live GitOps path

Inferge is an **nprd-apps development tool**, not a prd app. Fleet applies **gitops-dev**, not this repo.

| Item | Value |
|------|--------|
| Cluster | `nprd-apps` |
| Namespace | `inferge` |
| Harbor images | `harbor.dataknife.net/library/inferge` + `…/inferge-worker` |
| Fleet path | `inferge/overlays/nprd-apps` in [DataKnifeAI/gitops-dev](https://github.com/DataKnifeAI/gitops-dev) |
| In-cluster URL | `http://inferge.inferge.svc.cluster.local` |
| Webhook host | `https://inferge.dataknife.net` (Traefik Ingress) |

`overlays/prd-apps` is kept only as a local template — do not Fleet-sync it to prd.

## Render / apply

```bash
kubectl kustomize deploy/overlays/nprd-apps
kubectl config use-context nprd-apps
# secrets first — see secrets/README.md
kubectl apply -k deploy/overlays/nprd-apps
```

`overlays/nprd-apps` is self-contained (no `../../base`) so Fleet can use that directory as the GitRepo path.
