from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from loggrep.config import ScpSpec


class ScpError(RuntimeError):
    pass


def upload_via_scp(local_path: Path, spec: ScpSpec) -> str:
    if not spec.enabled:
        raise ScpError("scp.enabled=false")
    if not spec.host:
        raise ScpError("scp.host не задан")
    if not shutil.which("scp"):
        raise ScpError("команда scp не найдена в PATH")

    remote = f"{spec.host}:{spec.remote_dir}/" if spec.remote_dir else f"{spec.host}:"
    cmd = ["scp", *spec.extra_args, str(local_path), remote]
    try:
        proc = subprocess.run(
            cmd,
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        raise ScpError(f"не удалось запустить scp: {exc}") from exc
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise ScpError(f"scp exit {proc.returncode}: {err}")
    return remote
