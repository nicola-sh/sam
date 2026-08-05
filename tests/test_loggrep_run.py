from __future__ import annotations

from datetime import datetime
from pathlib import Path

import yaml

from loggrep.config import load_config
from loggrep.discover import discover_files
from loggrep.run import run_job
from loggrep.time_spec import TimeWindow


def test_discover_and_run(tmp_path: Path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "svc.2026-08-04.log").write_text(
        "2026-08-04 09:00:00 old\n"
        "2026-08-04 10:30:00 hit TRACE99\n"
        "2026-08-04 12:00:00 late TRACE99\n",
        encoding="utf-8",
    )
    (logs / "svc.2026-08-03.log").write_text(
        "2026-08-03 10:30:00 other day TRACE99\n",
        encoding="utf-8",
    )
    (logs / "current.log").write_text(
        "2026-08-04 10:45:00 undated-name TRACE99\n",
        encoding="utf-8",
    )

    out = tmp_path / "out.txt"
    cfg_path = tmp_path / "cfg.yaml"
    cfg_path.write_text(
        yaml.dump(
            {
                "sources": [{"glob": str(logs / "*.log")}],
                "time": {"from": "2026-08-04 10:00", "to": "2026-08-04 11:00"},
                "filters": {"trace_id": "TRACE99"},
                "output": {"path": str(out), "header": True, "annotate_source": True},
                "scp": {"enabled": False},
                "discovery": {"include_undated": True},
            }
        ),
        encoding="utf-8",
    )

    cfg = load_config(cfg_path)
    window = TimeWindow(
        start=datetime(2026, 8, 4, 10, 0),
        end=datetime(2026, 8, 4, 11, 0),
    )
    files = discover_files(cfg.sources, window, cfg.discovery)
    names = {c.path.name for c in files}
    assert "svc.2026-08-04.log" in names
    assert "svc.2026-08-03.log" not in names
    assert "current.log" in names

    result = run_job(cfg, window, files, do_scp=False, quiet=True)
    assert result.ok
    text = out.read_text(encoding="utf-8")
    assert "hit TRACE99" in text
    assert "undated-name" in text
    assert "other day" not in text
    assert "late TRACE99" not in text
