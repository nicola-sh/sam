from __future__ import annotations

import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from loggrep.config import AppConfig
from loggrep.discover import CandidateFile
from loggrep.filter import FilterStats, scan_file
from loggrep.scp_upload import ScpError, upload_via_scp
from loggrep.time_spec import TimeWindow


@dataclass
class JobResult:
    ok: bool
    output_path: Path
    stats: FilterStats = field(default_factory=FilterStats)
    scp_remote: str | None = None
    error: str | None = None


def run_job(
    cfg: AppConfig,
    window: TimeWindow,
    files: list[CandidateFile],
    *,
    do_scp: bool = True,
    quiet: bool = False,
) -> JobResult:
    out_path = Path(cfg.output.path).expanduser()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    stats = FilterStats()

    def log(msg: str) -> None:
        if not quiet:
            print(msg, file=sys.stderr)

    log(f"window: {window.start} .. {window.end}")
    log(f"files:  {len(files)}")
    if cfg.filters.terminal:
        log(f"terminal ({cfg.filters.terminal_mode}): {cfg.filters.terminal}")
    if cfg.filters.trace_ids:
        log(f"trace_ids: {', '.join(cfg.filters.trace_ids)}")

    with out_path.open("w", encoding=cfg.output.encoding, newline="") as out:
        if cfg.output.header:
            out.write("# loggrep result\n")
            out.write(f"# generated: {datetime.now().isoformat(timespec='seconds')}\n")
            out.write(f"# window: {window.start.isoformat()} .. {window.end.isoformat()}\n")
            if cfg.filters.terminal:
                out.write(f"# terminal: {cfg.filters.terminal}\n")
            if cfg.filters.trace_ids:
                out.write(f"# trace_ids: {', '.join(cfg.filters.trace_ids)}\n")
            out.write(f"# files_planned: {len(files)}\n")
            out.write("#\n")

        for cand in files:
            path = cand.path
            log(f"  scan: {path}")
            try:
                kept, file_stats = scan_file(
                    path,
                    window,
                    cfg.filters,
                    encoding=cfg.output.encoding,
                    extra_ts_patterns=cfg.line_timestamp_patterns,
                    has_time_filter=not cfg.time.disable,
                )
            except OSError as exc:
                log(f"  ! skip {path}: {exc}")
                continue

            stats.files_scanned += file_stats.files_scanned
            stats.lines_read += file_stats.lines_read
            stats.lines_kept += file_stats.lines_kept
            stats.files_with_hits += file_stats.files_with_hits

            if not kept:
                continue
            if cfg.output.annotate_source:
                out.write(f"\n##### FILE: {path}\n")
            out.writelines(kept)

    log(
        f"read={stats.lines_read} kept={stats.lines_kept} "
        f"hits_in={stats.files_with_hits}/{stats.files_scanned}"
    )
    log(f"output: {out_path}")

    scp_remote = None
    if do_scp and cfg.scp.enabled:
        try:
            scp_remote = upload_via_scp(out_path, cfg.scp)
            log(f"scp: {out_path} -> {scp_remote}")
        except ScpError as exc:
            log(f"scp failed: {exc}")
            return JobResult(
                ok=False,
                output_path=out_path,
                stats=stats,
                error=str(exc),
            )

    return JobResult(ok=True, output_path=out_path, stats=stats, scp_remote=scp_remote)
