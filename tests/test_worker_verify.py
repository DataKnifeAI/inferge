from __future__ import annotations

from pathlib import Path

from slashbay.worker.verify import resolve_verify_command, run_verify


def test_resolve_make_verify(tmp_path: Path) -> None:
    (tmp_path / "Makefile").write_text("verify:\n\t@echo ok\n")
    assert resolve_verify_command(tmp_path, "make verify") == ["make", "verify"]


def test_run_verify_ok(tmp_path: Path) -> None:
    (tmp_path / "Makefile").write_text("verify:\n\t@true\n")
    result = run_verify(tmp_path)
    assert result.ok is True
    assert result.returncode == 0
