from __future__ import annotations

import sys
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path

from sam.models.microservice import Microservice
from sam.util.time_window import TimeWindow as SamTimeWindow

from loggrep.config import AppConfig, FilterSpec
from loggrep.dates import parse_flexible_datetime
from loggrep.infrastructure import HostTarget, find_microservice, hosts_for_microservice
from loggrep.remote_fetch import (
    FetchedFile,
    _needs_local_filter,
    apply_local_filters,
    fetch_parallel,
)
from loggrep.scp_upload import ScpError, upload_via_scp
from loggrep.time_spec import TimeWindow, resolve_time_window


@dataclass
class RemoteJobResult:
    ok: bool
    service: Microservice | None = None
    day: date | None = None
    files: list[FetchedFile] = field(default_factory=list)
    download_dir: Path | None = None
    errors: list[str] = field(default_factory=list)
    scp_remote: str | None = None


def _parse_day(value: str) -> date:
    text = value.strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Не удалось разобрать дату: {value!r}")


def _remote_grep_needle(
    cfg: AppConfig,
    *,
    full: bool,
    grep: str | None,
) -> str | None:
    if full:
        return None
    if grep:
        return grep.strip()
    if cfg.filters.trace_ids:
        if len(cfg.filters.trace_ids) == 1:
            return cfg.filters.trace_ids[0]
        return None  # несколько trace — качаем full и фильтруем локально
    if cfg.filters.terminal:
        return None  # terminal надёжнее фильтровать локально (prefix)
    return None


def _build_sam_time_window(day: date, cfg: AppConfig) -> SamTimeWindow | None:
    """SAM filter_log_bytes для remote stream (если задано время внутри дня)."""
    if cfg.time.disable or cfg.time.last:
        return None
    if not (cfg.time.time_from or cfg.time.time_to):
        return None
    start = (
        parse_flexible_datetime(cfg.time.time_from, default_time=time.min)
        if cfg.time.time_from
        else datetime.combine(day, time.min)
    )
    end = (
        parse_flexible_datetime(cfg.time.time_to, default_time=time.max.replace(microsecond=0))
        if cfg.time.time_to
        else datetime.combine(day, time.max)
    )
    return SamTimeWindow(start=start, end=end)


def _loggrep_window_for_day(day: date, cfg: AppConfig) -> tuple[TimeWindow, bool]:
    if cfg.time.disable:
        return TimeWindow(
            start=datetime.combine(day, time.min),
            end=datetime.combine(day, time.max),
        ), False
    if cfg.time.last:
        w = resolve_time_window(cfg.time)
        return w, True
    if cfg.time.time_from or cfg.time.time_to:
        start = (
            parse_flexible_datetime(cfg.time.time_from, default_time=time.min)
            if cfg.time.time_from
            else datetime.combine(day, time.min)
        )
        end = (
            parse_flexible_datetime(cfg.time.time_to, default_time=time.max.replace(microsecond=0))
            if cfg.time.time_to
            else datetime.combine(day, time.max)
        )
        return TimeWindow(start=start, end=end), True
    return TimeWindow(
        start=datetime.combine(day, time.min),
        end=datetime.combine(day, time.max),
    ), False


def run_remote_job(
    cfg: AppConfig,
    infra: dict,
    service_query: str,
    day_str: str,
    *,
    host_filter: tuple[str, ...] = (),
    full: bool = False,
    grep: str | None = None,
    do_scp: bool = True,
    quiet: bool = False,
) -> RemoteJobResult:
    def log(msg: str) -> None:
        if not quiet:
            print(msg, file=sys.stderr)

    svc = find_microservice(infra, service_query)
    day = _parse_day(day_str)
    targets = hosts_for_microservice(
        infra,
        svc,
        host_filter=host_filter,
        ssh_timeout_sec=cfg.remote.ssh_timeout_sec,
    )

    download_dir = Path(cfg.remote.download_dir).expanduser()
    download_dir.mkdir(parents=True, exist_ok=True)

    remote_grep = _remote_grep_needle(cfg, full=full, grep=grep)
    sam_tw = _build_sam_time_window(day, cfg)
    lg_window, has_time = _loggrep_window_for_day(day, cfg)

    log(f"service: {svc.display_name} ({svc.id})")
    log(f"date:    {day.isoformat()}")
    log(f"hosts:   {', '.join(t.host_id for t in targets)}")
    if remote_grep:
        log(f"remote grep: {remote_grep}")
    elif full or not (cfg.filters.terminal or cfg.filters.trace_ids or has_time):
        log("mode: full log за день")
    else:
        log("mode: full + local filter")

    fetch_result = fetch_parallel(
        svc,
        targets,
        day,
        download_dir,
        remote_grep=remote_grep,
        command_timeout_sec=cfg.remote.command_timeout_sec,
        parallel_hosts=cfg.remote.parallel_hosts,
        sam_time_window=sam_tw,
        log=log,
    )

    files = fetch_result.files
    if _needs_local_filter(cfg.filters, lg_window, has_time_filter=has_time):
        log("local post-filter…")
        files = apply_local_filters(
            files,
            cfg.filters,
            lg_window,
            encoding=cfg.output.encoding,
            extra_ts_patterns=cfg.line_timestamp_patterns,
            has_time_filter=has_time,
            log=log,
        )

    total_lines = sum(f.lines for f in files)
    log(f"files: {len(files)}  lines: {total_lines}")
    for f in files:
        log(f"  → {f.path}")

    errors = list(fetch_result.errors)
    ok = bool(files)
    if errors:
        for e in errors:
            log(f"  ! {e}")
    if not files and not errors:
        log("ничего не найдено")

    scp_remote = None
    if do_scp and cfg.scp.enabled and files:
        try:
            for f in files:
                upload_via_scp(f.path, cfg.scp)
            scp_remote = cfg.scp.remote_dir or cfg.scp.host
            log(f"scp: {len(files)} file(s) → {scp_remote}")
        except ScpError as exc:
            log(f"scp failed: {exc}")
            return RemoteJobResult(
                ok=False,
                service=svc,
                day=day,
                files=files,
                download_dir=download_dir,
                errors=[*errors, str(exc)],
            )

    return RemoteJobResult(
        ok=ok,
        service=svc,
        day=day,
        files=files,
        download_dir=download_dir,
        errors=errors,
        scp_remote=scp_remote,
    )
