from __future__ import annotations

import gzip
import io
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterator, TextIO

from loggrep.config import FilterSpec
from loggrep.dates import compile_extra_line_patterns, parse_line_timestamp
from loggrep.time_spec import TimeWindow


@dataclass
class FilterStats:
    lines_read: int = 0
    lines_kept: int = 0
    files_scanned: int = 0
    files_with_hits: int = 0


def _open_text(path: Path, encoding: str) -> TextIO:
    if path.suffix == ".gz" or path.name.endswith(".log.gz"):
        raw = gzip.open(path, "rb")
        return io.TextIOWrapper(raw, encoding=encoding, errors="replace")
    return path.open("r", encoding=encoding, errors="replace")


def terminal_matches(line: str, terminal: str, mode: str, separators: str) -> bool:
    if not terminal:
        return True
    stripped = line.lstrip()
    if mode == "prefix":
        return stripped.startswith(terminal)
    # field: first token
    end = len(stripped)
    for i, ch in enumerate(stripped):
        if ch in separators:
            end = i
            break
    return stripped[:end] == terminal


def trace_matches(line: str, traces: tuple[str, ...]) -> bool:
    if not traces:
        return True
    return any(t in line for t in traces)


def line_passes(
    line: str,
    *,
    window: TimeWindow | None,
    sticky_ts: datetime | None,
    filters: FilterSpec,
    has_time_filter: bool,
) -> bool:
    if filters.terminal and not terminal_matches(
        line,
        filters.terminal,
        filters.terminal_mode,
        filters.terminal_field_separators,
    ):
        return False
    if filters.trace_ids and not trace_matches(line, filters.trace_ids):
        return False

    if not has_time_filter:
        return True

    assert window is not None
    if sticky_ts is not None:
        return window.contains(sticky_ts)

    # нет timestamp — пускаем только если есть текстовый матч и так разрешено
    text_filter = bool(filters.terminal or filters.trace_ids)
    if text_filter and filters.keep_untimed_with_text_match:
        return True
    return False


def iter_filtered_lines(
    path: Path,
    window: TimeWindow,
    filters: FilterSpec,
    *,
    encoding: str = "utf-8",
    extra_ts_patterns: tuple[str, ...] = (),
    has_time_filter: bool = True,
) -> Iterator[str]:
    extra = compile_extra_line_patterns(extra_ts_patterns)
    sticky: datetime | None = None
    with _open_text(path, encoding) as fh:
        for line in fh:
            ts = parse_line_timestamp(line, extra=extra)
            if ts is not None:
                sticky = ts
            if line_passes(
                line,
                window=window,
                sticky_ts=sticky,
                filters=filters,
                has_time_filter=has_time_filter,
            ):
                yield line if line.endswith("\n") else line + "\n"


def scan_file(
    path: Path,
    window: TimeWindow,
    filters: FilterSpec,
    *,
    encoding: str = "utf-8",
    extra_ts_patterns: tuple[str, ...] = (),
    has_time_filter: bool = True,
) -> tuple[list[str], FilterStats]:
    stats = FilterStats(files_scanned=1)
    kept: list[str] = []
    extra = compile_extra_line_patterns(extra_ts_patterns)
    sticky: datetime | None = None
    with _open_text(path, encoding) as fh:
        for line in fh:
            stats.lines_read += 1
            ts = parse_line_timestamp(line, extra=extra)
            if ts is not None:
                sticky = ts
            if line_passes(
                line,
                window=window,
                sticky_ts=sticky,
                filters=filters,
                has_time_filter=has_time_filter,
            ):
                stats.lines_kept += 1
                kept.append(line if line.endswith("\n") else line + "\n")
    if stats.lines_kept:
        stats.files_with_hits = 1
    return kept, stats
