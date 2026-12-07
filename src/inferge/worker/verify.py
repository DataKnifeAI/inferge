from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class VerifyResult:
    ok: bool
    command: str
    output: str
    returncode: int


def resolve_verify_command(repo: Path, preferred: str) -> list[str]:
    """Prefer tang verify when available, else make verify / preferred shell command."""
    tang = repo / "bin" / "tang"
    if tang.is_file() and (repo / ".tang").exists():
        return [str(tang), "verify"]
    if shutil.which("tang") and (repo / ".tang").exists():
        return ["tang", "verify"]
    if (repo / "Makefile").exists() or preferred.strip() == "make verify":
        return ["make", "verify"]
    return ["bash", "-lc", preferred]


def run_verify(repo: Path, preferred: str = "make verify", timeout: int = 1800) -> VerifyResult:
    cmd = resolve_verify_command(repo, preferred)
    display = " ".join(cmd)
    try:
        proc = subprocess.run(
            cmd,
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        return VerifyResult(ok=False, command=display, output=str(exc), returncode=127)
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "") + (exc.stderr or "")
        return VerifyResult(
            ok=False,
            command=display,
            output=out or "verify timed out",
            returncode=124,
        )
    output = (proc.stdout or "") + (proc.stderr or "")
    return VerifyResult(
        ok=proc.returncode == 0,
        command=display,
        output=output[-8000:],
        returncode=proc.returncode,
    )
