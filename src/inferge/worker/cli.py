from __future__ import annotations

import argparse
import logging
import os
import sys


def main(argv: list[str] | None = None) -> None:
    from inferge.config import _bridge_legacy_env

    _bridge_legacy_env()
    parser = argparse.ArgumentParser(prog="inferge-worker")
    sub = parser.add_subparsers(dest="cmd", required=True)

    run_p = sub.add_parser("run", help="poll Inferge and process jobs")
    run_p.add_argument("--once", action="store_true", help="process at most one job then exit")
    run_p.add_argument("--run-id", default="", help="ignored; reserved for dispatch payloads")
    run_p.add_argument(
        "--url",
        default=(
            os.environ.get("INFERGE_URL")
            or os.environ.get("SLASHBAY_URL")
            or "http://127.0.0.1:8080"
        ),
        help="Inferge base URL",
    )
    run_p.add_argument(
        "--token",
        default=(
            os.environ.get("INFERGE_WORKER_TOKEN")
            or os.environ.get("SLASHBAY_WORKER_TOKEN")
            or ""
        ),
        help="Bearer INFERGE_WORKER_TOKEN",
    )
    run_p.add_argument(
        "--worker",
        default=(
            os.environ.get("INFERGE_WORKER_NAME")
            or os.environ.get("SLASHBAY_WORKER_NAME")
            or os.environ.get("HOSTNAME", "worker-1")
        ),
        help="Worker identity for claims",
    )
    run_p.add_argument("--idle-sleep", type=float, default=5.0)

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if args.cmd == "run":
        if not args.token:
            print("INFERGE_WORKER_TOKEN / --token required", file=sys.stderr)
            raise SystemExit(2)
        from inferge.worker.client import InfergeClient
        from inferge.worker.loop import poll_forever, run_once

        client = InfergeClient(args.url, args.token, worker=args.worker)
        if args.once:
            run_once(client)
        else:
            poll_forever(client, idle_sleep=args.idle_sleep)
        return

    raise SystemExit(2)


if __name__ == "__main__":
    main()
