from __future__ import annotations

from datetime import datetime
from pathlib import Path

import yaml

from loggrep.config import load_config
from loggrep.discover import discover_files
from loggrep.run import run_batch_job
from loggrep.terminals import TerminalJob, union_time_window


def test_batch_terminals_different_windows(tmp_path: Path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "svc.2026-06-10.log").write_text(
        "41111111 2026-06-10 10:00:00 june A\n"
        "42222222 2026-07-10 10:00:00 july B\n",
        encoding="utf-8",
    )
    (logs / "svc.2026-07-10.log").write_text(
        "41111111 2026-07-10 11:00:00 july stray A\n"
        "42222222 2026-07-10 11:00:00 july B\n",
        encoding="utf-8",
    )

    out_dir = tmp_path / "out"
    cfg_path = tmp_path / "cfg.yaml"
    cfg_path.write_text(
        yaml.dump(
            {
                "sources": [{"glob": str(logs / "*.log")}],
                "time": {"disable": True},
                "terminals": [
                    {
                        "terminal": "41111111",
                        "from": "2026-06-01",
                        "to": "2026-06-30",
                    },
                    {
                        "terminal": "42222222",
                        "from": "2026-07-01",
                        "to": "2026-07-31",
                    },
                ],
                "output": {
                    "mode": "per_terminal",
                    "dir": str(out_dir),
                },
                "scp": {"enabled": False},
                "discovery": {"include_undated": False},
            }
        ),
        encoding="utf-8",
    )

    cfg = load_config(cfg_path)
    jobs = tuple(
        TerminalJob(terminal=j.terminal, time=j.time, label=j.label)
        for j in cfg.terminals
    )
    window = union_time_window(jobs)
    files = discover_files(cfg.sources, window, cfg.discovery)
    names = {c.path.name for c in files}
    assert "svc.2026-06-10.log" in names
    assert "svc.2026-07-10.log" in names

    result = run_batch_job(cfg, files, do_scp=False, quiet=True)
    assert result.ok

    t1 = (out_dir / "41111111.txt").read_text(encoding="utf-8")
    t2 = (out_dir / "42222222.txt").read_text(encoding="utf-8")
    assert "june A" in t1
    assert "july stray A" not in t1
    assert "july B" in t2
    assert "june" not in t2


def test_terminals_file_loading(tmp_path: Path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "a.2026-08-01.log").write_text(
        "55555555 2026-08-01 12:00:00 hit\n",
        encoding="utf-8",
    )

    terminals_file = tmp_path / "terminals.yaml"
    terminals_file.write_text(
        yaml.dump(
            {
                "terminals": [
                    {"terminal": "55555555", "from": "2026-08-01", "to": "2026-08-02"},
                ]
            }
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "out"
    cfg_path = tmp_path / "cfg.yaml"
    cfg_path.write_text(
        yaml.dump(
            {
                "sources": [{"glob": str(logs / "*.log")}],
                "terminals_file": str(terminals_file),
                "output": {"mode": "per_terminal", "dir": str(out_dir)},
                "scp": {"enabled": False},
            }
        ),
        encoding="utf-8",
    )

    cfg = load_config(cfg_path)
    assert len(cfg.terminals) == 1
    jobs = tuple(
        TerminalJob(terminal=j.terminal, time=j.time, label=j.label)
        for j in cfg.terminals
    )
    files = discover_files(
        cfg.sources,
        union_time_window(jobs),
        cfg.discovery,
    )
    result = run_batch_job(cfg, files, do_scp=False, quiet=True)
    assert result.ok
    assert "hit" in (out_dir / "55555555.txt").read_text(encoding="utf-8")


def test_batch_combined_output_mode(tmp_path: Path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "x.2026-01-15.log").write_text(
        "T1 2026-01-15 09:00:00 one\n"
        "T2 2026-02-15 09:00:00 two\n",
        encoding="utf-8",
    )

    combined = tmp_path / "all.txt"
    out_dir = tmp_path / "parts"
    cfg_path = tmp_path / "cfg.yaml"
    cfg_path.write_text(
        yaml.dump(
            {
                "sources": [{"glob": str(logs / "*.log")}],
                "terminals": [
                    {"terminal": "T1", "from": "2026-01-01", "to": "2026-01-31"},
                    {"terminal": "T2", "from": "2026-02-01", "to": "2026-02-28"},
                ],
                "output": {
                    "mode": "both",
                    "path": str(combined),
                    "dir": str(out_dir),
                },
                "scp": {"enabled": False},
            }
        ),
        encoding="utf-8",
    )

    cfg = load_config(cfg_path)
    jobs = tuple(
        TerminalJob(terminal=j.terminal, time=j.time, label=j.label)
        for j in cfg.terminals
    )
    files = discover_files(cfg.sources, union_time_window(jobs), cfg.discovery)
    result = run_batch_job(cfg, files, do_scp=False, quiet=True)
    assert result.ok

    all_text = combined.read_text(encoding="utf-8")
    assert "TERMINAL: T1" in all_text
    assert "one" in all_text
    assert "two" in all_text
    assert "one" in (out_dir / "T1.txt").read_text(encoding="utf-8")
    assert "two" in (out_dir / "T2.txt").read_text(encoding="utf-8")
