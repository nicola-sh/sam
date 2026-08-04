from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

from sam.models.microservice import Microservice
from sam.services.remote_commands import commands_for_output
from sam.services.ssh_client import SshEndpoint, connect, stream_command
from sam.services.time_filter import filter_log_bytes
from sam.util.dates import formats_for_day
from sam.util.time_window import TimeWindow

from loggrep.config import FilterSpec
from loggrep.filter import scan_file
from loggrep.infrastructure import HostTarget
from loggrep.time_spec import TimeWindow as LoggrepWindow

LogFn = Callable[[str], None]
_UNSAFE = re.compile(r"[^\w.\-]+", re.ASCII)


def _safe(text: str) -> str:
    return (_UNSAFE.sub("_", text.strip()) or "x")[:60]


@dataclass
class FetchedFile:
    path: Path
    host_id: str
    output_id: str
    lines: int
    remote_grep: str | None = None


@dataclass
class RemoteFetchResult:
    service_id: str
    day: date
    files: list[FetchedFile] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def remote_output_path(
    root: Path,
    service_id: str,
    day: date,
    host_id: str,
    output_id: str,
    *,
    suffix: str = "full",
) -> Path:
    return (
        root
        / _safe(service_id)
        / day.isoformat()
        / _safe(host_id)
        / f"{_safe(output_id)}_{suffix}.txt"
    )


def _needs_local_filter(
    filters: FilterSpec,
    time_window: LoggrepWindow | None,
    *,
    has_time_filter: bool,
) -> bool:
    if filters.terminal:
        return True
    if len(filters.trace_ids) > 1:
        return True
    if has_time_filter and time_window is not None:
        return True
    return False


def _collect_remote_bytes(
    endpoint: SshEndpoint,
    service: Microservice,
    day: date,
    remote_grep: str | None,
    *,
    command_timeout_sec: float,
    time_window: TimeWindow | None = None,
    log: LogFn | None = None,
) -> bytes:
    formats = formats_for_day(day)
    chunks: list[bytes] = []
    client = connect(endpoint)
    try:
        for output in service.outputs:
            steps = commands_for_output(service, output, formats, remote_grep)
            for step_label, cmd in steps:
                if log:
                    log(f"      {output.id} ({step_label})")
                code, data, err = stream_command(
                    client,
                    cmd,
                    timeout_sec=command_timeout_sec,
                )
                if err:
                    text = err.decode("utf-8", errors="replace").strip()
                    if text and "No such file" not in text:
                        if log:
                            log(f"        stderr: {text[:200]}")
                if code not in (0, 1) and log:
                    log(f"        exit: {code}")
                if data:
                    if time_window is not None:
                        data = filter_log_bytes(data, time_window)
                    if data:
                        chunks.append(data)
                        if not data.endswith(b"\n"):
                            chunks.append(b"\n")
    finally:
        client.close()
    return b"".join(chunks)


def fetch_host_day(
    service: Microservice,
    target: HostTarget,
    day: date,
    dest_root: Path,
    *,
    remote_grep: str | None,
    command_timeout_sec: float,
    sam_time_window: TimeWindow | None = None,
    log: LogFn | None = None,
) -> list[FetchedFile]:
    """Скачать все outputs микросервиса с одного хоста за день."""
    if log:
        log(f"  [{target.host_id}] {target.endpoint.username}@{target.endpoint.host}")

    results: list[FetchedFile] = []

    formats = formats_for_day(day)
    client = connect(target.endpoint)
    try:
        for output in service.outputs:
            out_path = remote_output_path(
                dest_root,
                service.id,
                day,
                target.host_id,
                output.id,
                suffix="grep" if remote_grep else "full",
            )
            out_path.parent.mkdir(parents=True, exist_ok=True)
            total_lines = 0
            steps = commands_for_output(service, output, formats, remote_grep)
            with out_path.open("ab") as out_fh:
                for step_label, cmd in steps:
                    if log:
                        log(f"    {output.id} ({step_label})")
                    code, data, err = stream_command(
                        client,
                        cmd,
                        timeout_sec=command_timeout_sec,
                    )
                    if err:
                        text = err.decode("utf-8", errors="replace").strip()
                        if text and "No such file" not in text and log:
                            log(f"      stderr: {text[:200]}")
                    if data:
                        if sam_time_window is not None:
                            data = filter_log_bytes(data, sam_time_window)
                        if data:
                            out_fh.write(data)
                            if not data.endswith(b"\n"):
                                out_fh.write(b"\n")
                            total_lines += data.count(b"\n")
            if total_lines > 0:
                results.append(
                    FetchedFile(
                        path=out_path,
                        host_id=target.host_id,
                        output_id=output.id,
                        lines=total_lines,
                        remote_grep=remote_grep,
                    )
                )
            else:
                out_path.unlink(missing_ok=True)
                if log:
                    log(f"    {output.id}: пусто")
    finally:
        client.close()
    return results


def apply_local_filters(
    files: list[FetchedFile],
    filters: FilterSpec,
    window: LoggrepWindow,
    *,
    encoding: str = "utf-8",
    extra_ts_patterns: tuple[str, ...] = (),
    has_time_filter: bool = True,
    log: LogFn | None = None,
) -> list[FetchedFile]:
    """Пост-фильтр (terminal, несколько trace, уточнение времени)."""
    out: list[FetchedFile] = []
    for item in files:
        filtered_path = item.path.with_name(
            item.path.stem.replace("_full", "").replace("_grep", "") + "_filtered.txt"
        )
        kept, stats = scan_file(
            item.path,
            window,
            filters,
            encoding=encoding,
            extra_ts_patterns=extra_ts_patterns,
            has_time_filter=has_time_filter,
        )
        if not kept:
            if log:
                log(f"  filter {item.path.name}: 0 строк")
            continue
        filtered_path.write_text("".join(kept), encoding=encoding)
        out.append(
            FetchedFile(
                path=filtered_path,
                host_id=item.host_id,
                output_id=item.output_id,
                lines=stats.lines_kept,
                remote_grep=item.remote_grep,
            )
        )
        if log:
            log(f"  filter {item.path.name} → {filtered_path.name}: {stats.lines_kept} строк")
    return out


def fetch_parallel(
    service: Microservice,
    targets: list[HostTarget],
    day: date,
    dest_root: Path,
    *,
    remote_grep: str | None,
    command_timeout_sec: float,
    parallel_hosts: int = 4,
    sam_time_window: TimeWindow | None = None,
    log: LogFn | None = None,
) -> RemoteFetchResult:
    result = RemoteFetchResult(service_id=service.id, day=day)
    if not targets:
        result.errors.append("Нет хостов для скачивания")
        return result

    workers = min(max(1, parallel_hosts), len(targets))
    if log:
        log(f"хостов: {len(targets)}, parallel={workers}")

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(
                fetch_host_day,
                service,
                target,
                day,
                dest_root,
                remote_grep=remote_grep,
                command_timeout_sec=command_timeout_sec,
                sam_time_window=sam_time_window,
                log=log,
            ): target
            for target in targets
        }
        for fut in as_completed(futures):
            target = futures[fut]
            try:
                files = fut.result()
                result.files.extend(files)
            except Exception as exc:
                msg = f"{target.host_id}: {exc}"
                result.errors.append(msg)
                if log:
                    log(f"  ! {msg}")
    return result
