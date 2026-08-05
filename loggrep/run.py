from __future__ import annotations

import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from loggrep.config import AppConfig
from loggrep.discover import CandidateFile
from loggrep.filter import FilterStats, scan_file, scan_file_multi_terminal
from loggrep.scp_upload import ScpError, upload_via_scp
from loggrep.terminals import TerminalJob, resolve_terminal_job, union_time_window
from loggrep.time_spec import TimeWindow


@dataclass
class JobResult:
    ok: bool
    output_path: Path | None = None
    output_paths: dict[str, Path] = field(default_factory=dict)
    stats: FilterStats = field(default_factory=FilterStats)
    scp_remote: str | None = None
    error: str | None = None


def _terminal_output_path(cfg: AppConfig, terminal: str) -> Path:
    name = cfg.output.terminal_path_template.format(terminal=terminal)
    return Path(cfg.output.dir).expanduser() / name


def _write_header(
    out,
    *,
    cfg: AppConfig,
    window: TimeWindow | None = None,
    terminal: str | None = None,
    label: str | None = None,
    files_count: int | None = None,
) -> None:
    if not cfg.output.header:
        return
    out.write("# loggrep result\n")
    out.write(f"# generated: {datetime.now().isoformat(timespec='seconds')}\n")
    if terminal:
        out.write(f"# terminal: {terminal}\n")
    if label and label != terminal:
        out.write(f"# label: {label}\n")
    if window:
        out.write(f"# window: {window.start.isoformat()} .. {window.end.isoformat()}\n")
    if cfg.filters.trace_ids:
        out.write(f"# trace_ids: {', '.join(cfg.filters.trace_ids)}\n")
    if files_count is not None:
        out.write(f"# files_planned: {files_count}\n")
    out.write("#\n")


def _build_terminal_jobs(cfg: AppConfig) -> tuple[TerminalJob, ...]:
    return tuple(
        TerminalJob(terminal=j.terminal, time=j.time, label=j.label)
        for j in cfg.terminals
    )


def _resolve_windows(jobs: tuple[TerminalJob, ...]) -> dict[str, TimeWindow]:
    return {j.terminal: resolve_terminal_job(j) for j in jobs}


def run_batch_job(
    cfg: AppConfig,
    files: list[CandidateFile],
    *,
    do_scp: bool = True,
    quiet: bool = False,
) -> JobResult:
    jobs = _build_terminal_jobs(cfg)
    windows = _resolve_windows(jobs)
    union = union_time_window(jobs)

    out_dir = Path(cfg.output.dir).expanduser()
    combined_path = Path(cfg.output.path).expanduser()
    mode = cfg.output.mode

    if mode in ("per_terminal", "both"):
        out_dir.mkdir(parents=True, exist_ok=True)
    if mode in ("single", "both"):
        combined_path.parent.mkdir(parents=True, exist_ok=True)

    stats = FilterStats()
    output_paths: dict[str, Path] = {}
    handles: dict[str, object] = {}
    combined_fh = None

    def log(msg: str) -> None:
        if not quiet:
            print(msg, file=sys.stderr)

    log(f"batch terminals: {len(jobs)}")
    log(f"union window: {union.start} .. {union.end}")
    log(f"files: {len(files)}")
    log(f"output mode: {mode}")

    try:
        if mode in ("per_terminal", "both"):
            for job in jobs:
                path = _terminal_output_path(cfg, job.terminal)
                output_paths[job.terminal] = path
                fh = path.open("w", encoding=cfg.output.encoding, newline="")
                handles[job.terminal] = fh
                _write_header(
                    fh,
                    cfg=cfg,
                    window=windows[job.terminal],
                    terminal=job.terminal,
                    label=job.label,
                    files_count=len(files),
                )

        if mode in ("single", "both"):
            combined_fh = combined_path.open("w", encoding=cfg.output.encoding, newline="")
            _write_header(
                combined_fh,
                cfg=cfg,
                window=union,
                files_count=len(files),
            )
            combined_fh.write(f"# terminals: {len(jobs)}\n#\n")

        per_terminal_kept: dict[str, int] = {j.terminal: 0 for j in jobs}
        per_terminal_file_hits: dict[str, int] = {j.terminal: 0 for j in jobs}

        for cand in files:
            path = cand.path
            log(f"  scan: {path}")
            try:
                result = scan_file_multi_terminal(
                    path,
                    jobs,
                    windows,
                    cfg.filters,
                    encoding=cfg.output.encoding,
                    extra_ts_patterns=cfg.line_timestamp_patterns,
                )
            except OSError as exc:
                log(f"  ! skip {path}: {exc}")
                continue

            stats.files_scanned += result.files_scanned
            stats.lines_read += result.lines_read

            any_hits = False
            for job in jobs:
                bucket = result.by_terminal[job.terminal]
                if not bucket.lines:
                    continue
                any_hits = True
                per_terminal_kept[job.terminal] += bucket.lines_kept
                per_terminal_file_hits[job.terminal] += bucket.files_with_hits
                stats.lines_kept += bucket.lines_kept

                if mode in ("per_terminal", "both"):
                    fh = handles[job.terminal]
                    if cfg.output.annotate_source:
                        fh.write(f"\n##### FILE: {path}\n")  # type: ignore[union-attr]
                    fh.writelines(bucket.lines)  # type: ignore[union-attr]

                if mode in ("single", "both") and combined_fh is not None:
                    combined_fh.write(
                        f"\n===== TERMINAL: {job.terminal} "
                        f"({windows[job.terminal].start} .. {windows[job.terminal].end}) =====\n"
                    )
                    if cfg.output.annotate_source:
                        combined_fh.write(f"##### FILE: {path}\n")
                    combined_fh.writelines(bucket.lines)

            if any_hits:
                stats.files_with_hits += 1

        for job in jobs:
            kept = per_terminal_kept[job.terminal]
            hits = per_terminal_file_hits[job.terminal]
            log(f"  {job.terminal}: kept={kept} files_with_hits={hits}")

        log(
            f"total read={stats.lines_read} kept={stats.lines_kept} "
            f"files_with_hits={stats.files_with_hits}/{stats.files_scanned}"
        )

    finally:
        for fh in handles.values():
            fh.close()  # type: ignore[union-attr]
        if combined_fh is not None:
            combined_fh.close()

    primary = combined_path if mode in ("single", "both") else next(iter(output_paths.values()), combined_path)
    if mode in ("per_terminal", "both"):
        for p in output_paths.values():
            log(f"output: {p}")
    if mode in ("single", "both"):
        log(f"output: {combined_path}")

    scp_remote = None
    if do_scp and cfg.scp.enabled:
        try:
            if mode == "per_terminal":
                for p in output_paths.values():
                    upload_via_scp(p, cfg.scp)
                scp_remote = cfg.scp.remote_dir or cfg.scp.host
            elif mode == "both":
                upload_via_scp(combined_path, cfg.scp)
                for p in output_paths.values():
                    upload_via_scp(p, cfg.scp)
                scp_remote = cfg.scp.remote_dir or cfg.scp.host
            else:
                scp_remote = upload_via_scp(combined_path, cfg.scp)
            log(f"scp: -> {scp_remote}")
        except ScpError as exc:
            log(f"scp failed: {exc}")
            return JobResult(
                ok=False,
                output_path=primary,
                output_paths=output_paths,
                stats=stats,
                error=str(exc),
            )

    return JobResult(
        ok=True,
        output_path=primary,
        output_paths=output_paths,
        stats=stats,
        scp_remote=scp_remote,
    )


def run_job(
    cfg: AppConfig,
    window: TimeWindow,
    files: list[CandidateFile],
    *,
    do_scp: bool = True,
    quiet: bool = False,
) -> JobResult:
    if cfg.is_batch:
        return run_batch_job(cfg, files, do_scp=do_scp, quiet=quiet)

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
        _write_header(
            out,
            cfg=cfg,
            window=window,
            terminal=cfg.filters.terminal,
            files_count=len(files),
        )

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
