"""Warm lightweight slashbay-worker — claim, verify-gated complete."""

__all__ = ["main"]


def main() -> None:
    from slashbay.worker.cli import main as cli_main

    cli_main()
