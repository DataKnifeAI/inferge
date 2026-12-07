"""Warm lightweight inferge-worker — claim, verify-gated complete."""

__all__ = ["main"]


def main() -> None:
    from inferge.worker.cli import main as cli_main

    cli_main()
