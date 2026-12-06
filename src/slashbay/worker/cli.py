from __future__ import annotations

import argparse
import logging
import os
import sys


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="slashbay-worker")
    sub = parser.add_subparsers(dest="cmd", required=True)

    run_p = sub.add_parser("run", help="poll Slashbay and process jobs")
    run_p.add_argument("--once", action="store_true", help="process at most one job then exit")
    run_p.add_argument("--run-id", default="", help="ignored; reserved for dispatch payloads")
    run_p.add_argument(
        "--url",
        default=os.environ.get("SLASHBAY_URL", "http://127.0.0.1:8080"),
        help="Slashbay base URL",
    )
    run_p.add_argument(
        "--token",
        default=os.environ.get("SLASHBAY_WORKER_TOKEN", ""),
        help="Bearer SLASHBAY_WORKER_TOKEN",
    )
    run_p.add_argument(
        "--worker",
        default=os.environ.get("SLASHBAY_WORKER_NAME", os.environ.get("HOSTNAME", "worker-1")),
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
            print("SLASHBAY_WORKER_TOKEN / --token required", file=sys.stderr)
            raise SystemExit(2)
        from slashbay.worker.client import SlashbayClient
        from slashbay.worker.loop import poll_forever, run_once

        client = SlashbayClient(args.url, args.token, worker=args.worker)
        if args.once:
            run_once(client)
        else:
            poll_forever(client, idle_sleep=args.idle_sleep)
        return

    raise SystemExit(2)


if __name__ == "__main__":
    main()
